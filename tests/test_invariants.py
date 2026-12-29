#!/usr/bin/env python3
import ctypes
import math
import os
import struct
import subprocess
import sys
import tempfile
import time
import unittest

if os.name == "nt":
	os.environ.setdefault("GIO_USE_PROXY_RESOLVER", "dummy")

import gi
gi.require_version('Gdk', '3.0')
gi.require_version('Gtk', '3.0')
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('Soup', '3.0')
gi.require_version('OsmGpsMap', '1.0')
gi.require_foreign('cairo')

from gi.repository import Gdk, GdkPixbuf, GLib, GObject, Gtk, Soup, OsmGpsMap


def _png_bytes(rgba, size=256):
	pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, size, size)
	pixbuf.fill(rgba)
	ok, data = pixbuf.save_to_bufferv("png", [], [])
	assert ok
	return data


def _pixel_rgb(pixbuf, x, y):
	ch = pixbuf.get_n_channels()
	stride = pixbuf.get_rowstride()
	raw = pixbuf.get_pixels()
	off = y * stride + x * ch
	return (raw[off], raw[off + 1], raw[off + 2])


def _write_cached_tile(cache_dir, zoom, x, y, png_bytes, age_seconds):
	folder = os.path.join(cache_dir, str(zoom), str(x))
	os.makedirs(folder, exist_ok=True)
	path = os.path.join(folder, f"{y}.png")
	with open(path, "wb") as f:
		f.write(png_bytes)
	mtime = time.time() - age_seconds
	os.utime(path, (mtime, mtime))
	return path


def _flush(limit=200):
	ctx = GLib.MainContext.default()
	for _ in range(limit):
		if not ctx.pending():
			break
		ctx.iteration(False)


def _spin_until(pred, timeout_us=1500000):
	ctx = GLib.MainContext.default()
	deadline = GLib.get_monotonic_time() + timeout_us
	while GLib.get_monotonic_time() < deadline:
		if pred():
			return True
		if ctx.pending():
			ctx.iteration(False)
		else:
			GLib.usleep(5000)
	return pred()


def _capture_pixbuf(osm, win):
	drawn = [False]
	hid = osm.connect_after("draw", lambda *_a: drawn.__setitem__(0, True))
	try:
		osm.map_redraw()
		osm.queue_draw()
		ctx = GLib.MainContext.default()
		deadline = GLib.get_monotonic_time() + 500000
		while not drawn[0] and GLib.get_monotonic_time() < deadline:
			if ctx.pending():
				ctx.iteration(False)
			else:
				GLib.usleep(1000)
		assert drawn[0], "offscreen draw did not complete before timeout"
		_flush()
		return win.get_pixbuf()
	finally:
		osm.disconnect(hid)


class _CountingLayer(GObject.GObject, OsmGpsMap.MapLayer):
	def __init__(self):
		GObject.GObject.__init__(self)
		self.render_calls = 0

	def do_draw(self, _map, _cr):
		pass

	def do_render(self, _map):
		self.render_calls += 1

	def do_busy(self):
		return False

	def do_button_press(self, _map, _event):
		return False


class TestInvariants(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.red_256 = _png_bytes(0xFF0000FF, size=256)
		cls.green_256 = _png_bytes(0x00FF00FF, size=256)
		cls.blue_64 = _png_bytes(0x0000FFFF, size=64)
		cls.blue_512 = _png_bytes(0x0000FFFF, size=512)

	def setUp(self):
		self._tmpdir = tempfile.TemporaryDirectory()
		self.cache_dir = self._tmpdir.name
		self.windows = []
		self.servers = []

	def tearDown(self):
		for win in self.windows:
			win.destroy()
		_flush(50)
		for srv in self.servers:
			srv.disconnect()
		self._tmpdir.cleanup()

	def _start_server(self, handler):
		server = Soup.Server()
		server.add_handler("/", handler)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.servers.append(server)
		return server, server.get_uris()[0].get_port()

	def _make_window(self, osm, zoom=4, lat=0.0, lon=0.0, size=256):
		osm.set_center_and_zoom(lat, lon, zoom)
		win = Gtk.OffscreenWindow()
		win.set_default_size(size, size)
		win.add(osm)
		win.show_all()
		self.windows.append(win)
		_flush()
		return win

	def test_wrong_size_tile_refresh_preserves_valid_cache(self):
		for bad_png in (self.blue_64, self.blue_512):
			with self.subTest(bad_len=len(bad_png)):
				td = tempfile.TemporaryDirectory()
				self.addCleanup(td.cleanup)
				paths = []
				for x in (0, 1):
					for y in (0, 1):
						paths.append(_write_cached_tile(td.name, 1, x, y, self.red_256, age_seconds=120))

				hits = []
				def handler(_srv, msg, path, _query, payload=bad_png):
					hits.append(path)
					msg.set_status(Soup.Status.OK, None)
					msg.set_response("image/png", Soup.MemoryUse.COPY, payload)

				_, port = self._start_server(handler)
				osm = OsmGpsMap.Map(
					repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
					tile_cache=td.name,
					tile_cache_expiry=60,
					auto_download=True,
				)
				win = self._make_window(osm, zoom=1)
				self.assertTrue(_spin_until(lambda: len(hits) >= 1 and osm.props.tiles_queued == 0))
				for p in paths:
					with open(p, "rb") as f:
						self.assertEqual(f.read(), self.red_256)

				pb = _capture_pixbuf(osm, win)
				self.assertEqual(_pixel_rgb(pb, 128, 128), (255, 0, 0))

				# Upscaling the surviving 256x256 tile via zoom_offset must work cleanly
				osm.props.auto_download = False
				osm.set_zoom_offset(1)
				osm.set_zoom(2)
				pb_up = _capture_pixbuf(osm, win)
				self.assertEqual(_pixel_rgb(pb_up, 128, 128), (255, 0, 0))

				# Refresh throttle stays active so redraw does not spam the server
				hits_before = len(hits)
				osm.set_zoom_offset(0)
				osm.set_zoom(1)
				osm.props.auto_download = True
				_capture_pixbuf(osm, win)
				self.assertEqual(len(hits), hits_before)

	def test_undersized_cached_tiles_render_safely(self):
		# Seed undersized 64x64 tiles at z=1 and a valid 256x256 grandparent at z=0
		for x in (0, 1):
			for y in (0, 1):
				_write_cached_tile(self.cache_dir, 1, x, y, self.blue_64, age_seconds=10)
		_write_cached_tile(self.cache_dir, 0, 0, 0, self.green_256, age_seconds=10)

		osm = OsmGpsMap.Map(
			repo_uri="http://127.0.0.1:9/#Z/#X/#Y.png",
			tile_cache=self.cache_dir,
			auto_download=False,
		)
		win = self._make_window(osm, zoom=2)
		# Missing-tile upscaler skips bad z=1 parent and uses valid z=0 green tile
		pb = _capture_pixbuf(osm, win)
		self.assertEqual(_pixel_rgb(pb, 128, 128), (0, 255, 0))

		# Zoom 2 with zoom_offset=1 requests z=1 directly, rejects 64x64, and falls back to z=0
		osm.set_zoom_offset(1)
		pb_off = _capture_pixbuf(osm, win)
		self.assertEqual(_pixel_rgb(pb_off, 128, 128), (0, 255, 0))

		# With no valid grandparent either, renders white fallback with no criticals
		td2 = tempfile.TemporaryDirectory()
		self.addCleanup(td2.cleanup)
		for x in (0, 1):
			for y in (0, 1):
				_write_cached_tile(td2.name, 1, x, y, self.blue_64, age_seconds=10)
		osm2 = OsmGpsMap.Map(
			repo_uri="http://127.0.0.1:9/#Z/#X/#Y.png",
			tile_cache=td2.name,
			auto_download=False,
		)
		win2 = self._make_window(osm2, zoom=2)
		osm2.set_zoom_offset(1)
		pb_white = _capture_pixbuf(osm2, win2)
		self.assertEqual(_pixel_rgb(pb_white, 128, 128), (255, 255, 255))

	def test_wrong_size_initial_download_not_cached_or_retried(self):
		hits = []
		def handler(_srv, msg, path, _query):
			hits.append(path)
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("image/png", Soup.MemoryUse.COPY, self.blue_64)

		_, port = self._start_server(handler)
		osm = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=self.cache_dir,
			auto_download=True,
		)
		win = self._make_window(osm, zoom=1)
		self.assertTrue(_spin_until(lambda: len(hits) >= 1 and osm.props.tiles_queued == 0))
		for x in (0, 1):
			for y in (0, 1):
				self.assertFalse(os.path.exists(os.path.join(self.cache_dir, "1", str(x), f"{y}.png")))
		hits_after_first = len(hits)
		_capture_pixbuf(osm, win)
		_flush()
		self.assertEqual(len(hits), hits_after_first)

	def test_gps_history_metadata_initialized_and_setters_preserve(self):
		osm = OsmGpsMap.Map(
			repo_uri="none://",
			tile_cache="none://",
			auto_download=False,
			record_trip_history=True,
		)
		self.addCleanup(osm.destroy)
		for i in range(10):
			osm.gps_add(10.0 + i * 0.1, 20.0 + i * 0.2, float(i * 15))
		track = osm.gps_get_track()
		self.assertEqual(track.n_points(), 10)
		for i in range(10):
			pt = track.get_point(i)
			self.assertIn(pt.get_user_data(), (None, 0))
			self.assertFalse(pt.get_user_data())

		# Coordinate setters must preserve existing user_data
		sentinel = ctypes.c_void_p(0x123456)
		p = OsmGpsMap.MapPoint.new_degrees_with_user_data(1.0, 2.0, sentinel.value)
		self.assertEqual(p.get_user_data(), sentinel.value)
		p.set_degrees(3.0, 4.0)
		self.assertEqual(p.get_user_data(), sentinel.value)
		p.set_radians(0.1, 0.2)
		self.assertEqual(p.get_user_data(), sentinel.value)

	def test_track_length_duplicates_and_antipodes(self):
		# Exact finite zero for duplicate points across latitudes/longitudes
		samples = [
			(0.08, 0.0), (0.01, 0.0), (0.0, 0.0),
			(-45.123, 123.456), (90.0, 0.0), (-90.0, 180.0),
		]
		samples.extend((i / 10.0, (i * 3 - 180) % 360 - 180) for i in range(0, 900, 17))
		for lat, lon in samples:
			t = OsmGpsMap.MapTrack()
			p = OsmGpsMap.MapPoint.new_degrees(lat, lon)
			t.add_point(p)
			t.add_point(p)
			d = t.get_length()
			self.assertTrue(math.isfinite(d), f"non-finite length for ({lat}, {lon}): {d}")
			self.assertEqual(d, 0.0, f"non-zero duplicate length for ({lat}, {lon}): {d}")

		# Antipodal pairs must be finite and equal to half circumference
		half_circ = math.pi * 6371109.0
		for a, b in [
			(OsmGpsMap.MapPoint.new_degrees(0.0, 0.0), OsmGpsMap.MapPoint.new_degrees(0.0, 180.0)),
			(OsmGpsMap.MapPoint.new_degrees(45.0, 10.0), OsmGpsMap.MapPoint.new_degrees(-45.0, -170.0)),
			(OsmGpsMap.MapPoint.new_degrees(90.0, 0.0), OsmGpsMap.MapPoint.new_degrees(-90.0, 0.0)),
			(OsmGpsMap.MapPoint.new_radians(0.0, 0.0), OsmGpsMap.MapPoint.new_radians(0.0, math.pi)),
		]:
			t = OsmGpsMap.MapTrack()
			t.add_point(a)
			t.add_point(b)
			d = t.get_length()
			self.assertTrue(math.isfinite(d))
			self.assertAlmostEqual(d, half_circ, delta=5.0)

	def test_point_inserted_redraws_and_disconnects(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		self._make_window(osm, zoom=4)
		layer = _CountingLayer()
		osm.layer_add(layer)

		track = OsmGpsMap.MapTrack()
		osm.track_add(track)
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, -5.0))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 5.0))
		_flush()

		before_insert = layer.render_calls
		track.insert_point(OsmGpsMap.MapPoint.new_degrees(4.0, 0.0), 1)
		_flush()
		after_insert = layer.render_calls
		self.assertGreater(after_insert, before_insert)

		track.remove_point(1)
		_flush()
		after_remove = layer.render_calls
		self.assertGreater(after_remove, after_insert)

		# After detaching, point-inserted must not trigger map redraws
		self.assertTrue(osm.track_remove(track))
		_flush()
		after_detach = layer.render_calls
		track.insert_point(OsmGpsMap.MapPoint.new_degrees(2.0, 0.0), 1)
		_flush()
		self.assertEqual(layer.render_calls, after_detach)

		# Polygon's internal track also redraws on insert and disconnects on remove
		poly = OsmGpsMap.MapPolygon()
		ptrack = poly.get_track()
		ptrack.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, -5.0))
		ptrack.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 5.0))
		osm.polygon_add(poly)
		_flush()
		before_poly_insert = layer.render_calls
		ptrack.insert_point(OsmGpsMap.MapPoint.new_degrees(3.0, 0.0), 1)
		_flush()
		self.assertGreater(layer.render_calls, before_poly_insert)
		self.assertTrue(osm.polygon_remove(poly))
		_flush()
		after_poly_detach = layer.render_calls
		ptrack.insert_point(OsmGpsMap.MapPoint.new_degrees(1.0, 0.0), 1)
		_flush()
		self.assertEqual(layer.render_calls, after_poly_detach)

	def test_image_set_rotation_notifies_invalidates_and_checks_range(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		self._make_window(osm, zoom=4)
		layer = _CountingLayer()
		osm.layer_add(layer)

		pb = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 16, 16)
		pb.fill(0xFF0000FF)
		im = osm.image_add(0.0, 0.0, pb)
		_flush()

		events = []
		im.connect("notify::rotation", lambda *_: events.append(im.props.rotation))
		before = layer.render_calls
		im.set_rotation(90.0)
		_flush()
		self.assertEqual(im.props.rotation, 90.0)
		self.assertEqual(im.get_rotation(), 90.0)
		self.assertEqual(events, [90.0])
		self.assertGreater(layer.render_calls, before)

		for boundary in (-180.0, 180.0):
			im.set_rotation(boundary)
			self.assertEqual(im.props.rotation, boundary)
		self.assertEqual(events, [90.0, -180.0, 180.0])

		for raw, expected in (
			(270.0, -90.0),
			(-270.0, 90.0),
			(360.0, 0.0),
			(-360.0, 0.0),
			(540.0, 180.0),
			(-540.0, -180.0),
			(765.0, 45.0),
			(-200.0, 160.0),
			(-0.0, 0.0),
		):
			im.set_rotation(raw)
			self.assertEqual(im.props.rotation, expected)
			self.assertEqual(im.get_rotation(), expected)
			self.assertEqual(events[-1], expected)
			if expected == 0.0:
				self.assertGreater(math.copysign(1.0, im.get_rotation()), 0.0)

		flt_max = struct.unpack("f", struct.pack("I", 0x7f7fffff))[0]
		for raw, expected in (
			(flt_max, 0.0),
			(-flt_max, 0.0),
			(1e30, 120.0),
			(-1e30, -120.0),
		):
			im.set_rotation(raw)
			rot = im.get_rotation()
			self.assertTrue(math.isfinite(rot))
			self.assertGreaterEqual(rot, -180.0)
			self.assertLessEqual(rot, 180.0)
			self.assertEqual(im.props.rotation, expected)
			self.assertEqual(rot, expected)
			self.assertEqual(events[-1], expected)
			if expected == 0.0:
				self.assertGreater(math.copysign(1.0, rot), 0.0)

		# Non-finite values via set_rotation and out-of-range direct property
		# assignment must be rejected without modifying state
		# (GLib still emits notify::rotation without G_PARAM_EXPLICIT_NOTIFY)
		env = os.environ.copy()
		env.pop("G_DEBUG", None)
		code = (
			"import gi\n"
			"gi.require_version('OsmGpsMap', '1.0')\n"
			"from gi.repository import OsmGpsMap as O\n"
			"im = O.MapImage()\n"
			"im.set_rotation(45.0)\n"
			"for bad in (float('nan'), float('inf'), float('-inf')):\n"
			"    im.set_rotation(bad)\n"
			"    assert im.props.rotation == 45.0, im.props.rotation\n"
			"    assert im.get_rotation() == 45.0, im.get_rotation()\n"
			"im.props.rotation = 270.0\n"
			"assert im.props.rotation == 45.0, im.props.rotation\n"
			"assert im.get_rotation() == 45.0, im.get_rotation()\n"
		)
		res = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
		self.assertEqual(res.returncode, 0, res.stderr)
		self.assertIn("invalid or out of range", res.stderr)

	def test_gps_track_width_preserved_synced_and_reconciled(self):
		osm = OsmGpsMap.Map(
			repo_uri="none://",
			tile_cache="none://",
			auto_download=False,
			gps_track_width=9.0,
			record_trip_history=True,
		)
		self.addCleanup(osm.destroy)

		changes = []
		osm.connect("notify::gps-track-width", lambda *_: changes.append(osm.props.gps_track_width))
		self.assertEqual(osm.props.gps_track_width, 9.0)
		self.assertEqual(osm.gps_get_track().props.line_width, 9.0)

		# Clearing history preserves width with no spurious notification
		osm.gps_add(10.0, 20.0, 0.0)
		osm.gps_clear()
		self.assertEqual(osm.gps_get_track().n_points(), 0)
		self.assertEqual(osm.props.gps_track_width, 9.0)
		self.assertEqual(osm.gps_get_track().props.line_width, 9.0)
		self.assertEqual(changes, [])

		# Setting map property syncs track and emits notify exactly once
		osm.props.gps_track_width = 7.0
		self.assertEqual(osm.gps_get_track().props.line_width, 7.0)
		self.assertEqual(changes, [7.0])

		# Setting internal track's legal 0.0 notifies map and stays within map's [0, 100] range
		osm.gps_get_track().props.line_width = 0.0
		self.assertEqual(osm.props.gps_track_width, 0.0)
		self.assertEqual(changes, [7.0, 0.0])

		# Zero width also survives gps_clear
		osm.gps_clear()
		self.assertEqual(osm.props.gps_track_width, 0.0)
		self.assertEqual(osm.gps_get_track().props.line_width, 0.0)
		self.assertEqual(changes, [7.0, 0.0])

		# Setting map property to 0.0 directly is also accepted
		osm.props.gps_track_width = 5.0
		osm.props.gps_track_width = 0.0
		self.assertEqual(osm.props.gps_track_width, 0.0)
		self.assertEqual(osm.gps_get_track().props.line_width, 0.0)
		self.assertEqual(changes, [7.0, 0.0, 5.0, 0.0])

		# Old gps_track also attached as a regular track must not notify map width after clear
		old_gps = osm.gps_get_track()
		osm.track_add(old_gps)
		osm.gps_clear()
		changes.clear()
		old_gps.props.line_width = 15.0
		self.assertEqual(osm.props.gps_track_width, 0.0)
		self.assertEqual(changes, [])

		# Cross-object sync callbacks writing back the same width must not bounce or recurse
		osm_cb = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		self.addCleanup(osm_cb.destroy)
		map_hits = []
		def on_map_width(_m, _pspec):
			w = osm_cb.props.gps_track_width
			map_hits.append(w)
			osm_cb.gps_get_track().props.line_width = w
		map_hid = osm_cb.connect("notify::gps-track-width", on_map_width)
		osm_cb.props.gps_track_width = 13.0
		osm_cb.gps_get_track().props.line_width = 17.0
		osm_cb.disconnect(map_hid)
		self.assertEqual(map_hits, [13.0, 17.0])
		self.assertEqual(osm_cb.props.gps_track_width, 17.0)
		self.assertEqual(osm_cb.gps_get_track().props.line_width, 17.0)

		track_hits = []
		def on_track_width(t, _pspec):
			w = t.props.line_width
			track_hits.append(w)
			osm_cb.props.gps_track_width = w
		track_hid = osm_cb.gps_get_track().connect("notify::line-width", on_track_width)
		osm_cb.props.gps_track_width = 19.0
		osm_cb.gps_get_track().props.line_width = 23.0
		osm_cb.gps_get_track().disconnect(track_hid)
		self.assertEqual(track_hits, [19.0, 23.0])
		self.assertEqual(osm_cb.props.gps_track_width, 23.0)
		self.assertEqual(osm_cb.gps_get_track().props.line_width, 23.0)

		# Reentrant map destruction inside notify::gps-track-width must stay safe
		osm2 = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		win2 = self._make_window(osm2, zoom=2)
		fired = []
		def on_width(_m, _pspec):
			fired.append(osm2.props.gps_track_width)
			win2.destroy()
		osm2.connect("notify::gps-track-width", on_width)
		osm2.gps_get_track().props.line_width = 11.0
		_flush()
		self.assertEqual(fired, [11.0])

		# Frozen old track width change reconciled by gps_clear still notifies once
		old = osm.gps_get_track()
		changes.clear()
		old.freeze_notify()
		old.props.line_width = 12.0
		osm.gps_clear()
		old.thaw_notify()
		self.assertEqual(osm.props.gps_track_width, 12.0)
		self.assertEqual(osm.gps_get_track().props.line_width, 12.0)
		self.assertEqual(changes, [12.0])

		# Reentrant map destruction inside gps_clear() notify::gps-track-width must stay safe
		osm3 = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		win3 = self._make_window(osm3, zoom=2)
		old3 = osm3.gps_get_track()
		fired3 = []
		def on_width3(_m, _pspec):
			fired3.append(osm3.props.gps_track_width)
			win3.destroy()
		osm3.connect("notify::gps-track-width", on_width3)
		old3.freeze_notify()
		old3.props.line_width = 14.0
		osm3.gps_clear()
		old3.thaw_notify()
		_flush()
		self.assertEqual(fired3, [14.0])


if __name__ == "__main__":
	unittest.main()
