#!/usr/bin/env python3
import ctypes
from fractions import Fraction
import math
import os
import shutil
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
_HAS_HYPOTHESIS = True
try:
	os.environ.setdefault("HYPOTHESIS_STORAGE_DIRECTORY", os.path.join(tempfile.gettempdir(), "osm-gps-map-hypothesis"))
	from hypothesis import HealthCheck, given, settings, strategies as st
	from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule, run_state_machine_as_test
except ModuleNotFoundError as exc:
	if exc.name != "hypothesis" or os.environ.get("CI", "").strip().lower() not in ("", "0", "false", "no"):
		raise
	_HAS_HYPOTHESIS = False
	_noop = lambda *_a, **_kw: (lambda fn: fn)
	class _DummySt:
		def __getattr__(self, _name):
			return lambda *_a, **_kw: self
	class HealthCheck:
		too_slow = function_scoped_fixture = None
	st = _DummySt()
	settings = invariant = precondition = rule = _noop
	given = lambda *_a, **_kw: unittest.skip("hypothesis not installed")
	RuleBasedStateMachine = object

_PROP_SETTINGS = settings(database=None, deadline=None, derandomize=(os.environ.get("OSM_PROP_FUZZ") != "1"), suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture])
_LATS = st.one_of(
	st.sampled_from([-90.0, -85.0511, -45.0, -0.01, 0.0, 0.01, 45.0, 85.0511, 90.0]),
	st.floats(-90.0, 90.0, allow_nan=False, allow_infinity=False),
)
_LONS = st.one_of(
	st.sampled_from([-180.0, -179.99, -90.0, -0.01, 0.0, 0.01, 90.0, 179.99, 180.0]),
	st.floats(-180.0, 180.0, allow_nan=False, allow_infinity=False),
)
_ROTATIONS = st.one_of(
	st.sampled_from([
		-720.0, -540.0, -360.0, -270.0, -180.0, -180.0001, -179.9999, -90.0, -0.0,
		0.0, 90.0, 179.9999, 180.0, 180.0001, 270.0, 360.0, 540.0, 720.0,
		struct.unpack("f", struct.pack("I", 0x7f7fffff))[0],
		-struct.unpack("f", struct.pack("I", 0x7f7fffff))[0],
	]),
	st.floats(-3600.0, 3600.0, allow_nan=False, allow_infinity=False, width=32),
	st.floats(allow_nan=False, allow_infinity=False, width=32),
)
_WIDTHS = st.floats(0.0, 100.0, allow_nan=False, allow_infinity=False, width=32)
_TEXT_NO_NUL = st.text(alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"), max_size=36)
_F32_NONFINITE = st.sampled_from([float("nan"), float("inf"), float("-inf")])
_IDX = st.integers(0, 64)
_VALID_PROXY_URIS = st.builds(
	lambda scheme, auth, host, port: f"{scheme}://{auth}{host}:{port}",
	st.sampled_from(["http", "https", "socks5"]),
	st.sampled_from(["", "user:pass@", "alice@"]),
	st.sampled_from(["127.0.0.1", "proxy.example.org", "[::1]"]),
	st.integers(1, 65535),
)
_INVALID_PROXY_URIS = st.sampled_from([
	"127.0.0.1:8080",
	"not a uri",
	"http://user:TOPSECRET99@[::1",
	"http://user:TOPSECRET99@proxy.example.org:badport",
	"123://user:TOPSECRET99@proxy.example.org:8080",
	"   ",
	"://missing-scheme",
])


def _sphere_chord_oracle(pts):
	"""Independent 3D unit-sphere great-circle distance oracle (cross/dot product)."""
	earth_r = 6371109.0
	total = 0.0
	prev = None
	for pt in pts:
		rlat, rlon = pt.get_radians()
		cl = math.cos(rlat)
		vec = (cl * math.cos(rlon), cl * math.sin(rlon), math.sin(rlat))
		if prev is not None:
			dot = max(-1.0, min(1.0, prev[0] * vec[0] + prev[1] * vec[1] + prev[2] * vec[2]))
			cx = prev[1] * vec[2] - prev[2] * vec[1]
			cy = prev[2] * vec[0] - prev[0] * vec[2]
			cz = prev[0] * vec[1] - prev[1] * vec[0]
			total += earth_r * math.atan2(math.sqrt(cx * cx + cy * cy + cz * cz), dot)
		prev = vec
	return total


def _mercator_world_xy_rad(rlat, rlon, zoom):
	"""Independent float64 Web Mercator world pixel coordinates from radians."""
	world = float(256 << zoom)
	wx = world * (rlon + math.pi) / (2.0 * math.pi)
	max_rlat = math.radians(85.05112878)
	clamped = max(-max_rlat, min(max_rlat, rlat))
	wy = world * (1.0 - math.log(math.tan(math.pi / 4.0 + clamped / 2.0)) / math.pi) / 2.0
	return wx, wy


def _mercator_world_xy(lat_deg, lon_deg, zoom):
	"""Independent float64 Web Mercator world pixel coordinates from degrees."""
	return _mercator_world_xy_rad(math.radians(lat_deg), math.radians(lon_deg), zoom)


def _mercator_inv_lat_lon(wx, wy, zoom):
	"""Independent float64 inverse Web Mercator projection."""
	world = float(256 << zoom)
	lon = ((wx % world) / world) * 360.0 - 180.0
	lat = math.degrees(2.0 * math.atan(math.exp(math.pi * (1.0 - 2.0 * wy / world))) - math.pi / 2.0)
	return lat, lon


def _g_object_set_pointer(obj, prop_name, target):
	libname = (shutil.which("libgobject-2.0-0.dll") or "libgobject-2.0-0.dll") if os.name == "nt" else "libgobject-2.0.so.0"
	gobj = ctypes.CDLL(libname)
	gobj.g_object_set.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p]
	gobj.g_object_ref.argtypes = [ctypes.c_void_p]
	gobj.g_object_ref.restype = ctypes.c_void_p
	ptr = hash(target) if target is not None else 0
	if target is not None:
		gobj.g_object_ref(ptr)
	gobj.g_object_set(hash(obj), prop_name.encode("ascii"), ptr, None)


def _make_sm_map(size=128, **kw):
	osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL, tile_cache="none://", auto_download=False, **kw)
	osm.set_center_and_zoom(0.0, 0.0, 4)
	win = Gtk.OffscreenWindow()
	win.set_default_size(size, size)
	win.add(osm)
	win.show_all()
	layer = _CountingLayer()
	osm.layer_add(layer)
	_flush()
	return osm, win, layer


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
		for obj in getattr(self, "_cleanup_objs", ()):
			obj.destroy()
		_flush(50)
		for srv in self.servers:
			for psrv, msg in getattr(self, "_paused_msgs", ()):
				if psrv is srv:
					srv.unpause_message(msg)
			srv.disconnect()
		self._paused_msgs = []
		self._tmpdir.cleanup()

	def _shared_map(self, attr, size=None, **kwargs):
		osm = getattr(self, attr, None)
		if osm is None:
			osm = OsmGpsMap.Map(
				map_source=OsmGpsMap.MapSource_t.NULL,
				tile_cache="none://",
				auto_download=False,
				**kwargs,
			)
			if size is not None:
				w, h = size
				osm.set_size_request(w, h)
				win = Gtk.OffscreenWindow()
				win.set_default_size(w, h)
				win.add(osm)
				win.show_all()
				self.windows.append(win)
				_flush()
			else:
				self._cleanup_objs = getattr(self, "_cleanup_objs", []) + [osm]
			setattr(self, attr, osm)
		return osm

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

	@settings(_PROP_SETTINGS, max_examples=60)
	@given(st.lists(st.tuples(_LATS, _LONS), max_size=10), _LATS, _LONS)
	def test_prop_track_length_axioms(self, coords, lat, lon):
		def _len(pts):
			t = OsmGpsMap.MapTrack()
			for p in pts:
				t.add_point(p)
			return t.get_length()
		p = OsmGpsMap.MapPoint.new_degrees(lat, lon)
		self.assertEqual(_len([p, p]), 0.0)
		d_anti = _len([p, OsmGpsMap.MapPoint.new_degrees(-lat, lon - 180.0 if lon >= 0.0 else lon + 180.0)])
		self.assertTrue(math.isfinite(d_anti))
		self.assertAlmostEqual(d_anti, math.pi * 6371109.0, delta=10.0)
		pts = [OsmGpsMap.MapPoint.new_degrees(a, b) for a, b in coords]
		d_fwd = _len(pts)
		self.assertTrue(math.isfinite(d_fwd) and d_fwd >= 0.0)
		# Independent 3D unit-sphere cross/dot product oracle catches wrong metrics
		# (e.g., scaled chord distance or missing cos(lat) factor).
		oracle = _sphere_chord_oracle(pts)
		self.assertLessEqual(abs(d_fwd - oracle), max(1e-2, 1e-6 * oracle))
		tol = max(1e-4, 1e-7 * d_fwd)
		self.assertLessEqual(abs(d_fwd - _len(pts[::-1])), tol)
		if pts:
			i = len(pts) // 2
			self.assertLessEqual(abs(d_fwd - _len(pts[:i] + [pts[i]] + pts[i:])), tol)
		if len(pts) >= 3:
			self.assertLessEqual(_len([pts[0], pts[-1]]), d_fwd + max(1.0, 1e-6 * d_fwd))

	@settings(_PROP_SETTINGS, max_examples=80)
	@given(_ROTATIONS)
	def test_prop_image_rotation_normalization(self, raw):
		im, events = OsmGpsMap.MapImage(), []
		im.connect("notify::rotation", lambda *_: events.append(im.props.rotation))
		im.set_rotation(raw)
		rot = im.get_rotation()
		self.assertTrue(math.isfinite(rot) and -180.0 <= rot <= 180.0)
		if rot == 0.0:
			self.assertGreater(math.copysign(1.0, rot), 0.0)
		self.assertEqual((im.props.rotation, events), (rot, [rot]))

		# Independent exact rational oracle: every binary32 float is an exact Fraction,
		# and normalizing modulo 360 must satisfy (raw - rot) == 360 * k for integer k.
		f_raw = Fraction(raw)
		q = f_raw / 360
		k_trunc = q.numerator // q.denominator if q >= 0 else -((-q.numerator) // q.denominator)
		rem = f_raw - 360 * k_trunc
		if rem > 180:
			rem -= 360
		elif rem < -180:
			rem += 360
		exp = struct.unpack("f", struct.pack("f", float(rem)))[0]
		if exp == 0.0:
			exp = 0.0
		self.assertEqual(rot, exp)
		if float(rem) == exp:
			self.assertEqual((f_raw - Fraction(rot)) % 360, 0)

		# Idempotence: normalizing an already-normalized angle returns the exact same value.
		im.set_rotation(rot)
		self.assertEqual(im.get_rotation(), rot)

		# Periodicity: shifting by +360 degrees (when representable without losing exactness)
		# yields the same normalized angle (modulo +-180 sign convention).
		if abs(raw) <= 1e4 and abs(rot) < 179.5:
			shifted = struct.unpack("f", struct.pack("f", raw + 360.0))[0]
			if Fraction(shifted) - f_raw == 360:
				im2 = OsmGpsMap.MapImage()
				im2.set_rotation(shifted)
				self.assertAlmostEqual(im2.get_rotation(), rot, delta=1e-4)

	@settings(_PROP_SETTINGS, max_examples=45)
	@given(
		st.floats(-75.0, 75.0, allow_nan=False, allow_infinity=False),
		_LONS,
		st.floats(-75.0, 75.0, allow_nan=False, allow_infinity=False),
		_LONS,
		st.one_of(st.sampled_from([0, 1, 2, 18, 19]), st.integers(0, 22)),
		st.integers(-5000, 5000),
		st.integers(0, 319),
		st.integers(0, 219),
		st.integers(0, 10),
	)
	def test_prop_projection_bbox_wrap_and_zoom(self, lat1, lon1, lat2, lon2, zoom, dx, sx, sy, zoff):
		# min_zoom=0 so zoom=0 has world_px=256 <= width=320, exercising full-world wrap branches.
		osm = self._shared_map("_proj_map", size=(320, 220), min_zoom=0, max_zoom=19)
		min_z, max_z, alloc = osm.props.min_zoom, osm.props.max_zoom, osm.get_allocation()
		self.assertEqual((alloc.width, alloc.height), (320, 220))

		# Degenerate point bbox must clamp to max_zoom and center on (lat1, lon1).
		osm.zoom_fit_bbox(lat1, lat1, lon1, lon1)
		self.assertEqual(osm.props.zoom, max_z)
		self.assertAlmostEqual(osm.props.latitude, lat1, delta=0.05)

		# Non-degenerate Mercator-safe bbox must center on midpoint and fit tightly.
		b_lon1 = max(-170.0, min(170.0, lon1))
		b_lon2 = max(-170.0, min(170.0, lon2))
		osm.zoom_fit_bbox(lat1, lat2, b_lon1, b_lon2)
		fit_z = osm.props.zoom
		self.assertTrue(math.isfinite(osm.props.latitude) and math.isfinite(osm.props.longitude))
		self.assertTrue(min_z <= fit_z <= max_z)
		if abs(lat2 - lat1) >= 0.1 or abs(b_lon2 - b_lon1) >= 0.1:
			fit_world = float(256 << fit_z)
			lon_tol = max(0.5, 360.0 / fit_world * 3.0)
			lat_tol = max(0.5, 180.0 / fit_world * 4.0)
			self.assertAlmostEqual(osm.props.latitude, (lat1 + lat2) / 2.0, delta=lat_tol)
			self.assertAlmostEqual(osm.props.longitude, (b_lon1 + b_lon2) / 2.0, delta=lon_tol)
			if fit_z > min_z:
				p1x, p1y = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(lat1, b_lon1))
				p2x, p2y = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(lat2, b_lon2))
				# Longitude is linear in Web Mercator, so both X corners must lie onscreen;
				# latitude centers on arithmetic (lat1+lat2)/2, so check Mercator Y span.
				self.assertTrue(-4 <= p1x <= alloc.width + 4 and -4 <= p2x <= alloc.width + 4, (p1x, p2x))
				self.assertLessEqual(abs(p2y - p1y), alloc.height + 4)
			if fit_z < max_z:
				wx1, wy1 = _mercator_world_xy(lat1, b_lon1, fit_z + 1)
				wx2, wy2 = _mercator_world_xy(lat2, b_lon2, fit_z + 1)
				self.assertTrue(abs(wx2 - wx1) >= alloc.width - 2 or abs(wy2 - wy1) >= alloc.height - 2)

		z = max(min_z, min(max_z, zoom))
		osm.set_center_and_zoom(lat1, lon1, z)
		pos = (osm.props.map_x, osm.props.map_y)
		osm.map_redraw()
		self.assertEqual((osm.props.map_x, osm.props.map_y), pos)

		# Independent Web Mercator scale oracle: cos(lat) * 2*pi*R_eq / (256 * 2^z).
		exp_scale = math.cos(math.radians(osm.props.latitude)) * 2.0 * math.pi * 6378137.0 / float(256 << z)
		self.assertAlmostEqual(osm.get_scale(), exp_scale, delta=max(1e-3, abs(exp_scale) * 0.01))

		osm.scroll(dx, 0)
		p1, p2 = osm.get_bbox()
		blat1, blon1 = p1.get_degrees()
		blat2, blon2 = p2.get_degrees()
		self.assertTrue(all(math.isfinite(v) for v in (blat1, blon1, blat2, blon2)))
		self.assertTrue(blat1 >= blat2 - 1e-4 and blon1 <= blon2)
		world_px = 256 << z
		if alloc.width >= world_px:
			self.assertAlmostEqual(blon1, -180.0, delta=1e-3)
			self.assertAlmostEqual(blon2, 180.0, delta=1e-3)
		else:
			# Non-full-world bbox longitude span must match viewport width in degrees.
			exp_dlon = (alloc.width / float(world_px)) * 360.0
			self.assertAlmostEqual(blon2 - blon1, exp_dlon, delta=max(0.05, 360.0 / world_px * 3.0))

		pt = osm.convert_screen_to_geographic(sx, sy)
		glat, glon = pt.get_degrees()
		self.assertTrue(math.isfinite(glat) and -90.0 <= glat <= 90.0)
		self.assertTrue(math.isfinite(glon) and -180.001 <= glon <= 180.001)
		# Independent Web Mercator inverse oracle (catches symmetric bugs that round-trip misses).
		wx = osm.props.map_x + sx
		wy = osm.props.map_y + sy
		if 0 < wy < world_px:
			o_lat, o_lon = _mercator_inv_lat_lon(wx, wy, z)
			d_lon = abs(((glon - o_lon + 180.0) % 360.0) - 180.0)
			self.assertLessEqual(d_lon, max(0.05, 360.0 / world_px * 2.0))
			self.assertLessEqual(abs(glat - o_lat), max(0.05, 180.0 / world_px * 4.0))

		rx, ry = osm.convert_geographic_to_screen(pt)
		dx_rt = abs(rx - sx)
		if world_px <= alloc.width:
			dx_rt = min(dx_rt, abs(dx_rt - world_px))
		self.assertLessEqual(dx_rt, 10)
		if 0 < wy < world_px:
			y_tol = 10 + int(math.ceil(world_px * 4e-8 / max(0.02, math.cos(math.radians(glat)))))
			self.assertLessEqual(abs(ry - sy), y_tol)
		osm.set_zoom_offset(zoff)
		osm.map_redraw()
		osm.set_zoom_offset(0)

	@settings(_PROP_SETTINGS, max_examples=40)
	@given(
		st.one_of(
			st.tuples(_VALID_PROXY_URIS, st.just("valid")),
			st.tuples(st.sampled_from([None, ""]), st.just("empty")),
			st.tuples(_INVALID_PROXY_URIS, st.just("invalid")),
			st.tuples(_TEXT_NO_NUL, st.just("fuzz")),
		),
		st.one_of(st.none(), _TEXT_NO_NUL),
	)
	def test_prop_proxy_uri_and_user_agent(self, proxy_case, user_agent):
		proxy_uri, kind = proxy_case
		# Capture stderr (fd 2) because osm_gps_map_init() installs my_log_handler
		# which writes directly to g_log_default_handler during construct-only proxy-uri.
		sys.stderr.flush()
		with tempfile.TemporaryFile() as cap:
			saved_fd = os.dup(2)
			try:
				os.dup2(cap.fileno(), 2)
				osm = OsmGpsMap.Map(
					map_source=OsmGpsMap.MapSource_t.NULL,
					proxy_uri=proxy_uri,
					tile_cache="none://",
					auto_download=False,
				)
			finally:
				try:
					os.dup2(saved_fd, 2)
				finally:
					os.close(saved_fd)
			cap.seek(0)
			stderr_text = cap.read().decode("utf-8", errors="replace")
		try:
			warn_lines = [line.rstrip() for line in stderr_text.splitlines() if "Invalid proxy-uri" in line]
			if kind == "valid":
				self.assertEqual(osm.props.proxy_uri, proxy_uri)
				self.assertEqual(warn_lines, [])
			elif kind == "empty":
				self.assertIsNone(osm.props.proxy_uri)
				self.assertEqual(warn_lines, [])
			elif kind == "invalid":
				self.assertIsNone(osm.props.proxy_uri)
				self.assertTrue(warn_lines, stderr_text)
				for line in warn_lines:
					self.assertTrue(line.endswith("Invalid proxy-uri"), line)
					self.assertNotIn("TOPSECRET99", line)
			else:
				self.assertIn(osm.props.proxy_uri, (None, proxy_uri))
				for line in warn_lines:
					self.assertTrue(line.endswith("Invalid proxy-uri"), line)
			osm.props.user_agent = user_agent
			self.assertEqual(osm.props.user_agent, user_agent)
			osm.props.user_agent = None
			self.assertIsNone(osm.props.user_agent)
		finally:
			osm.destroy()

	@settings(_PROP_SETTINGS, max_examples=35)
	@given(
		st.one_of(
			st.tuples(
				st.just("valid"),
				st.floats(-80.0, 80.0, allow_nan=False, allow_infinity=False, width=32),
				st.floats(-179.0, 179.0, allow_nan=False, allow_infinity=False, width=32),
				st.floats(-80.0, 80.0, allow_nan=False, allow_infinity=False, width=32),
				st.floats(-179.0, 179.0, allow_nan=False, allow_infinity=False, width=32),
				st.integers(1, 4),
				st.integers(1, 4),
			),
			st.tuples(
				st.just("nonfinite"),
				st.one_of(_F32_NONFINITE, st.floats(-80.0, 80.0, allow_nan=False, allow_infinity=False, width=32)),
				st.one_of(_F32_NONFINITE, st.floats(-179.0, 179.0, allow_nan=False, allow_infinity=False, width=32)),
				_F32_NONFINITE,
				st.floats(-179.0, 179.0, allow_nan=False, allow_infinity=False, width=32),
				st.integers(-5, 30),
				st.integers(-5, 30),
			),
		)
	)
	def test_prop_download_maps_guards(self, case):
		kind, lat1, lon1, lat2, lon2, z1, z2 = case
		null_osm = self._shared_map("_dl_null_map")
		null_osm.download_maps(OsmGpsMap.MapPoint.new_degrees(lat1, lon1), OsmGpsMap.MapPoint.new_degrees(lat2, lon2), z1, z2)
		self.assertEqual(null_osm.props.tiles_queued, 0)

		osm = getattr(self, "_dl_map", None)
		if osm is None:
			self._paused_msgs = []
			def handler(srv, msg, _path, _query):
				msg.set_status(Soup.Status.NO_CONTENT, None)
				srv.pause_message(msg)
				self._paused_msgs.append((srv, msg))
			_, port = self._start_server(handler)
			repo_uri = f"http://127.0.0.1:{port}/#Z/#X/#Y.png"
			# Isolate each prefetch guard: nx > 128, ny > 128, and nx*ny > 10000
			hi_osm = OsmGpsMap.Map(repo_uri=repo_uri, tile_cache=self.cache_dir, auto_download=False, max_zoom=18)
			try:
				for (la1, lo1), (la2, lo2), zs, ze in (
					((0.0, -180.0), (0.0, 180.0), 8, 8),
					((-80.0, 0.0), (80.0, 0.0), 8, 8),
					((-85.0, -180.0), (85.0, 180.0), 7, 7),
				):
					hi_osm.download_maps(OsmGpsMap.MapPoint.new_degrees(la1, lo1), OsmGpsMap.MapPoint.new_degrees(la2, lo2), zs, ze)
					self.assertEqual(hi_osm.props.tiles_queued, 0)
			finally:
				hi_osm.destroy()
			# Cap fuzz map at max_zoom=4 (<=341 tiles) to avoid libsoup3 O(n^2) cancel drain
			osm = OsmGpsMap.Map(repo_uri=repo_uri, tile_cache=self.cache_dir, auto_download=False, max_zoom=4)
			self._cleanup_objs = getattr(self, "_cleanup_objs", []) + [osm]
			self._dl_map = osm

		pt1 = OsmGpsMap.MapPoint.new_degrees(lat1, lon1)
		pt2 = OsmGpsMap.MapPoint.new_degrees(lat2, lon2)
		osm.download_maps(pt1, pt2, z1, z2)
		if kind == "nonfinite":
			self.assertEqual(osm.props.tiles_queued, 0)
		else:
			# Independent lower bound from stored float32 radians: every zoom in
			# [min(z1,z2), max(z1,z2)] must queue at least the interior tile span.
			rlat1, rlon1 = pt1.get_radians()
			rlat2, rlon2 = pt2.get_radians()
			zs, ze = sorted((z1, z2))
			min_tiles = 0
			for z in range(zs, ze + 1):
				n = 1 << z
				wx1, wy1 = _mercator_world_xy_rad(rlat1, rlon1, z)
				wx2, wy2 = _mercator_world_xy_rad(rlat2, rlon2, z)
				# Shrink inward by 1e-6 px so sub-ulp tile-seam discrepancies never over-count.
				lo_x, hi_x = sorted((wx1, wx2))
				lo_y, hi_y = sorted((wy1, wy2))
				tx1 = max(0, min(n - 1, int((lo_x + 1e-6) // 256)))
				tx2 = max(tx1, min(n - 1, int((hi_x - 1e-6) // 256)))
				ty1 = max(0, min(n - 1, int((lo_y + 1e-6) // 256)))
				ty2 = max(ty1, min(n - 1, int((hi_y - 1e-6) // 256)))
				min_tiles += (tx2 - tx1 + 1) * (ty2 - ty1 + 1)
			max_tiles = sum(1 << (2 * z) for z in range(zs, ze + 1))
			self.assertGreaterEqual(osm.props.tiles_queued, min_tiles)
			self.assertLessEqual(osm.props.tiles_queued, max_tiles)
			osm.download_cancel_all()
			self.assertTrue(_spin_until(lambda: osm.props.tiles_queued == 0, timeout_us=5000000))
			self.assertEqual(osm.props.tiles_queued, 0)

	@unittest.skipUnless(_HAS_HYPOTHESIS, "hypothesis not installed")
	def test_state_track_ring_buffer(self):
		run_state_machine_as_test(_TrackStateMachine, settings=settings(_PROP_SETTINGS, max_examples=15, stateful_step_count=35))

	@unittest.skipUnless(_HAS_HYPOTHESIS, "hypothesis not installed")
	def test_state_overlay_and_gps(self):
		run_state_machine_as_test(_OverlayStateMachine, settings=settings(_PROP_SETTINGS, max_examples=12, stateful_step_count=25))


class _TrackStateMachine(RuleBasedStateMachine):
	def __init__(self):
		super().__init__()
		self.osm, self.win, self.layer = _make_sm_map()
		self.track = OsmGpsMap.MapTrack()
		self.osm.track_add(self.track)
		self.model, self.hl, self.counts, self.exp = [], None, [0, 0, 0], [0, 0, 0]
		for i, sig in enumerate(("point-added", "point-inserted", "point-removed")):
			self.track.connect(sig, lambda *_a, idx=i: self.counts.__setitem__(idx, self.counts[idx] + 1))

	@rule(lat=_LATS, lon=_LONS, pos=st.one_of(st.none(), st.sampled_from([-1, 0, 1]), st.integers(-2, 35)))
	def put_point(self, lat, lon, pos):
		pt, before = OsmGpsMap.MapPoint.new_degrees(lat, lon), self.layer.render_calls
		orig = pt.get_radians()
		if pos is None:
			self.track.add_point(pt)
			self.model.append(orig)
			self.exp[0] += 1
		else:
			self.track.insert_point(pt, pos)
			idx = len(self.model) if (pos < 0 or pos > len(self.model)) else pos
			self.model.insert(idx, orig)
			if self.hl is not None and idx <= self.hl:
				self.hl += 1
			self.exp[1] += 1
		_flush()
		assert pt.get_radians() == orig and self.layer.render_calls > before

	@rule(coords=st.lists(st.tuples(_LATS, _LONS), min_size=4, max_size=8))
	def append_batch(self, coords):
		# Ensures tracks routinely grow past initial ring capacity (16) and exercise wrap+resize.
		before = self.layer.render_calls
		for lat, lon in coords:
			pt = OsmGpsMap.MapPoint.new_degrees(lat, lon)
			self.track.add_point(pt)
			self.model.append(pt.get_radians())
			self.exp[0] += 1
		_flush()
		assert self.layer.render_calls > before

	@precondition(lambda self: bool(self.model))
	@rule(mode=st.sampled_from(["head", "tail", "mid"]), idx=_IDX)
	def remove_valid_point(self, mode, idx):
		n = len(self.model)
		pos = 0 if mode == "head" else (n - 1 if mode == "tail" else idx % n)
		before = self.layer.render_calls
		self.track.remove_point(pos)
		_flush()
		assert self.layer.render_calls > before
		self.model.pop(pos)
		self.hl = None if self.hl == pos else (self.hl - 1 if self.hl is not None and pos < self.hl else self.hl)
		self.exp[2] += 1

	@rule(neg=st.booleans(), delta=st.integers(0, 5))
	def remove_oob_point(self, neg, delta):
		pos = -(delta + 1) if neg else len(self.model) + delta
		_flush()
		before = self.layer.render_calls
		self.track.remove_point(pos)
		_flush()
		assert self.layer.render_calls == before

	@rule(idx=st.one_of(st.none(), _IDX))
	def set_highlight(self, idx):
		if idx is None or not self.model:
			self.track.set_highlight_point(None)
			self.hl = None
		else:
			i = idx % len(self.model)
			self.track.set_highlight_point(self.track.get_point(i))
			self.hl = next(j for j, xy in enumerate(self.model) if xy == self.model[i])
		_flush()

	@invariant()
	def check_model(self):
		pts = self.track.get_points()
		assert self.track.n_points() == len(self.model) == len(pts) and self.counts == self.exp
		assert self.track.get_point(-1) is None and self.track.get_point(len(self.model)) is None
		for i, exp in enumerate(self.model):
			assert self.track.get_point(i).get_radians() == exp and pts[i].get_radians() == exp
		hl = self.track.get_highlight_point()
		assert (hl is None) if self.hl is None else (hl is not None and hl.get_radians() == self.model[self.hl])

	def teardown(self):
		try:
			assert self.osm.track_remove(self.track)
			_flush()
			base, pt = self.layer.render_calls, OsmGpsMap.MapPoint.new_degrees(1.0, 2.0)
			for fn in (lambda: self.track.add_point(pt), lambda: self.track.insert_point(pt, 0), lambda: self.track.remove_point(0)):
				fn()
			_flush()
			assert self.layer.render_calls == base
		finally:
			self.win.destroy()
			_flush(20)


class _OverlayStateMachine(RuleBasedStateMachine):
	def __init__(self):
		super().__init__()
		self.osm, self.win, self.layer = _make_sm_map(record_trip_history=True)
		self.pb = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 8, 8)
		self.pb.fill(0x00FF00FF)
		self.images, self.tracks, self.polys, self.all_tracks, self.w_ev = [], [], [], [], []
		self.osm.connect("notify::gps-track-width", lambda *_: self.w_ev.append(self.osm.props.gps_track_width))

	def _rm(self, lst, idx, fn):
		item = lst.pop(idx % len(lst))
		assert fn(item) is True and (item in lst or fn(item) is False)

	def _active(self):
		return set(self.tracks) | {t for p in self.polys if (t := p.get_track()) is not None}

	@rule(lat=_LATS, lon=_LONS, heading=st.floats(0.0, 360.0, allow_nan=False, allow_infinity=False, width=32))
	def gps_add(self, lat, lon, heading):
		t = self.osm.gps_get_track()
		before_n = t.n_points()
		self.osm.gps_add(lat, lon, heading)
		assert t.n_points() == before_n + 1
		pt = t.get_point(t.n_points() - 1)
		assert pt.get_user_data() in (None, 0)
		glat, glon = pt.get_degrees()
		assert abs(glat - lat) < 1e-3 and abs(glon - lon) < 1e-3

	@rule()
	def gps_clear(self):
		w = self.osm.props.gps_track_width
		self.w_ev.clear()
		self.osm.gps_clear()
		assert self.osm.gps_get_track().n_points() == 0
		assert self.osm.props.gps_track_width == w and self.w_ev == []

	@rule(w=_WIDTHS, on_map=st.booleans(), freeze_clear=st.booleans())
	def set_width(self, w, on_map, freeze_clear):
		if freeze_clear:
			old = self.osm.gps_get_track()
			old.freeze_notify()
			old.props.line_width = w
			self.osm.gps_clear()
			old.thaw_notify()
			assert self.osm.props.gps_track_width == struct.unpack("f", struct.pack("f", w))[0]
		elif on_map:
			self.osm.props.gps_track_width = w
		else:
			self.osm.gps_get_track().props.line_width = w

	@rule(lat=_LATS, lon=_LONS, z=st.integers(-100, 100))
	def add_image(self, lat, lon, z):
		self.images.append(self.osm.image_add_z(lat, lon, self.pb, z))

	@precondition(lambda self: bool(self.images))
	@rule(idx=_IDX, z=st.integers(-100, 100))
	def mutate_zorder(self, idx, z):
		im = self.images[idx % len(self.images)]
		_flush()
		before = self.layer.render_calls
		im.props.z_order = z
		_flush()
		assert im.props.z_order == z and self.layer.render_calls > before

	@rule(kind=st.sampled_from(["track", "poly"]), dup=st.booleans(), idx=_IDX)
	def add_or_dup(self, kind, dup, idx):
		lst, add = (self.tracks, self.osm.track_add) if kind == "track" else (self.polys, self.osm.polygon_add)
		obj = lst[idx % len(lst)] if (dup and lst) else (OsmGpsMap.MapTrack() if kind == "track" else OsmGpsMap.MapPolygon())
		add(obj)
		lst.append(obj)
		t = obj if kind == "track" else obj.get_track()
		if t is not None and t not in self.all_tracks:
			self.all_tracks.append(t)

	@rule(kind=st.sampled_from(["image", "track", "poly"]), idx=_IDX)
	def remove_overlay(self, kind, idx):
		lst, rm = {"image": (self.images, self.osm.image_remove), "track": (self.tracks, self.osm.track_remove), "poly": (self.polys, self.osm.polygon_remove)}[kind]
		if lst:
			self._rm(lst, idx, rm)

	@precondition(lambda self: bool(self.polys))
	@rule(idx=_IDX, mode=st.sampled_from(["new", "shared", "none"]), freeze=st.booleans(), tidx=_IDX)
	def swap_poly_track(self, idx, mode, freeze, tidx):
		p = self.polys[idx % len(self.polys)]
		new_t = OsmGpsMap.MapTrack() if mode == "new" else (self.all_tracks[tidx % len(self.all_tracks)] if (mode == "shared" and self.all_tracks) else None)
		if mode == "new":
			self.all_tracks.append(new_t)
		if freeze:
			p.freeze_notify()
		_g_object_set_pointer(p, "track", new_t)
		if freeze:
			p.thaw_notify()
		assert p.get_track() is new_t

	@precondition(lambda self: bool(self.all_tracks))
	@rule(idx=_IDX)
	def probe_track_redraw(self, idx):
		t = self.all_tracks[idx % len(self.all_tracks)]
		_flush()
		before = self.layer.render_calls
		t.add_point(OsmGpsMap.MapPoint.new_degrees(1.0, 2.0))
		_flush()
		assert (self.layer.render_calls > before) if t in self._active() else (self.layer.render_calls == before)

	@invariant()
	def check_width_sync(self):
		w = self.osm.props.gps_track_width
		assert 0.0 <= w <= 100.0 and w == self.osm.gps_get_track().props.line_width

	def teardown(self):
		try:
			for lst, rm in ((self.tracks, self.osm.track_remove), (self.polys, self.osm.polygon_remove), (self.images, self.osm.image_remove)):
				for x in lst:
					assert rm(x) is True
				lst.clear()
			_flush()
			base = self.layer.render_calls
			for t in self.all_tracks:
				t.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 0.0))
			_flush()
			assert self.layer.render_calls == base
		finally:
			self.win.destroy()
			_flush(20)


if __name__ == "__main__":
	unittest.main()
