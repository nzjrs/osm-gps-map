#!/usr/bin/env python3
import ctypes
import gc
import hashlib
import os
import shutil
import sys
import tempfile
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


def _g_object_set_pointer(obj, prop_name, target):
	libname = (shutil.which("libgobject-2.0-0.dll") or "libgobject-2.0-0.dll") if os.name == "nt" else "libgobject-2.0.so.0"
	gobject = ctypes.CDLL(libname)
	gobject.g_object_set.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p]
	gobject.g_object_ref.argtypes = [ctypes.c_void_p]
	gobject.g_object_ref.restype = ctypes.c_void_p
	ptr = hash(target) if target is not None else 0
	if target is not None:
		gobject.g_object_ref(ptr)
	gobject.g_object_set(hash(obj), prop_name.encode("ascii"), ptr, None)


def _solid_pixbuf(rgba, size=16):
	pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, size, size)
	pixbuf.fill(rgba)
	return pixbuf


def _png_bytes(rgba, size=256):
	ok, data = _solid_pixbuf(rgba, size=size).save_to_bufferv("png", [], [])
	assert ok
	return data


def _flush(limit=200):
	ctx = GLib.MainContext.default()
	for _ in range(limit):
		if not ctx.pending():
			break
		ctx.iteration(False)


def _pixbuf_digest(pixbuf):
	w, h, ch = pixbuf.get_width(), pixbuf.get_height(), pixbuf.get_n_channels()
	stride, raw = pixbuf.get_rowstride(), pixbuf.get_pixels()
	row_bytes = w * ch
	hasher = hashlib.sha256()
	for y in range(h):
		start = y * stride
		hasher.update(raw[start:start + row_bytes])
	return hasher.hexdigest()


def _pixel_rgb(pixbuf, x, y):
	ch, stride, raw = pixbuf.get_n_channels(), pixbuf.get_rowstride(), pixbuf.get_pixels()
	off = y * stride + x * ch
	return (raw[off], raw[off + 1], raw[off + 2])


def _make_offscreen_map(zoom=10, lat=0.0, lon=0.0, size=200):
	osm = OsmGpsMap.Map(
		map_source=OsmGpsMap.MapSource_t.NULL,
		repo_uri="none://",
		tile_cache="none://",
		auto_download=False,
	)
	osm.set_center_and_zoom(lat, lon, zoom)
	win = Gtk.OffscreenWindow()
	win.set_default_size(size, size)
	win.add(osm)
	win.show_all()
	_flush()
	return osm, win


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
	def __init__(self, idx, order_log=None):
		GObject.GObject.__init__(self)
		self.idx = idx
		self.order_log = order_log
		self.render_calls = 0

	def do_render(self, osm):
		self.render_calls += 1
		if self.order_log is not None:
			self.order_log.append(self.idx)

	def do_draw(self, osm, cr):
		pass

	def do_busy(self):
		return False

	def do_button_press(self, osm, event):
		return False


GObject.type_register(_CountingLayer)


class TestContainersAndCulling(unittest.TestCase):
	def test_track_indexed_point_ops(self):
		track = OsmGpsMap.MapTrack()
		added, inserted, removed = [0], [], []
		track.connect("point-added", lambda _t, _p: added.__setitem__(0, added[0] + 1))
		track.connect("point-inserted", lambda _t, pos: inserted.append(pos))
		track.connect("point-removed", lambda _t, pos: removed.append(pos))

		pts = [OsmGpsMap.MapPoint.new_degrees(i * 0.1, i * 0.2) for i in range(20)]
		for p in pts:
			track.add_point(p)

		self.assertEqual(added[0], 20)
		self.assertEqual(track.n_points(), 20)
		self.assertIsNone(track.get_point(-1))
		self.assertIsNone(track.get_point(20))
		self.assertEqual(len(track.get_points()), 20)
		self.assertAlmostEqual(track.get_point(19).rlat, pts[19].rlat, places=6)

		track.set_highlight_point(track.get_point(19))
		p_head = OsmGpsMap.MapPoint.new_degrees(-1.0, -2.0)
		p_mid = OsmGpsMap.MapPoint.new_degrees(3.0, 4.0)
		p_tail = OsmGpsMap.MapPoint.new_degrees(5.0, 6.0)
		track.insert_point(p_head, 0)
		track.insert_point(p_mid, 10)
		track.insert_point(p_tail, -1)
		self.assertEqual(inserted, [0, 10, -1])
		self.assertEqual(track.n_points(), 23)
		self.assertAlmostEqual(track.get_point(0).rlat, p_head.rlat, places=6)
		self.assertAlmostEqual(track.get_point(10).rlat, p_mid.rlat, places=6)
		self.assertAlmostEqual(track.get_point(22).rlat, p_tail.rlat, places=6)

		# Pop tail including highlighted point (now at index 21)
		track.remove_point(22)
		track.remove_point(21)
		track.remove_point(-1)
		track.remove_point(21)
		self.assertEqual(removed, [22, 21])
		self.assertEqual(track.n_points(), 21)
		self.assertIsNone(track.get_highlight_point())

		# Sliding-window ring wraparound: prepend, pop-front, middle insert/remove across growth
		ring = OsmGpsMap.MapTrack()
		model = []
		for i in range(40):
			p = OsmGpsMap.MapPoint.new_degrees(float(i), -float(i))
			ring.add_point(p)
			model.append(p.rlat)
			if len(model) > 10:
				ring.remove_point(0)
				model.pop(0)
		for i in range(100, 112):
			p = OsmGpsMap.MapPoint.new_degrees(float(i), 0.0)
			ring.insert_point(p, 0)
			model.insert(0, p.rlat)
		for idx, val in [(3, 200.0), (len(model) - 2, 201.0)]:
			p = OsmGpsMap.MapPoint.new_degrees(val, 0.0)
			ring.insert_point(p, idx)
			model.insert(idx, p.rlat)
		for idx in [2, len(model) - 3]:
			ring.remove_point(idx)
			model.pop(idx)
		self.assertEqual(ring.n_points(), len(model))
		slist = ring.get_points()
		self.assertEqual(len(slist), len(model))
		for i, exp in enumerate(model):
			self.assertAlmostEqual(ring.get_point(i).rlat, exp, places=6)
			self.assertAlmostEqual(slist[i].rlat, exp, places=6)

	def test_image_remove_after_sort_and_duplicate_overlay_lifecycle(self):
		osm, win = _make_offscreen_map(zoom=4)
		try:
			bg_digest = _pixbuf_digest(_capture_pixbuf(osm, win))
			red = _solid_pixbuf(0xFF0000FF, size=8)
			images = [osm.image_add_z(0.0, 0.0, red, (20 - i) % 5 - 2) for i in range(20)]
			_capture_pixbuf(osm, win)

			for im in reversed(images):
				self.assertTrue(osm.image_remove(im))
			self.assertFalse(osm.image_remove(images[0]))
			self.assertEqual(_pixbuf_digest(_capture_pixbuf(osm, win)), bg_digest)

			order_log = []
			layers = [_CountingLayer(i, order_log) for i in range(10)]
			for lyr in layers:
				osm.layer_add(lyr)
			osm.map_redraw()
			self.assertEqual(order_log, list(range(10)))

			# Duplicate track add keeps signals alive until second remove
			tr = OsmGpsMap.MapTrack()
			osm.track_add(tr)
			osm.track_add(tr)
			self.assertTrue(osm.track_remove(tr))
			_flush()
			before = layers[0].render_calls
			tr.set_property("line-width", 5.0)
			_flush()
			self.assertGreater(layers[0].render_calls, before)

			self.assertTrue(osm.track_remove(tr))
			self.assertFalse(osm.track_remove(tr))
			_flush()
			before = layers[0].render_calls
			tr.set_property("line-width", 6.0)
			_flush()
			self.assertEqual(layers[0].render_calls, before)

			poly = OsmGpsMap.MapPolygon()
			osm.polygon_add(poly)
			osm.polygon_add(poly)
			self.assertTrue(osm.polygon_remove(poly))
			self.assertTrue(osm.polygon_remove(poly))
			self.assertFalse(osm.polygon_remove(poly))
			_flush()
			before = layers[0].render_calls
			poly.set_property("shaded", False)
			poly.get_track().set_property("line-width", 7.0)
			_flush()
			self.assertEqual(layers[0].render_calls, before)

			self.assertTrue(osm.layer_remove(layers[0]))
			self.assertFalse(osm.layer_remove(layers[0]))
			osm.layer_remove_all()

			# Duplicate layer order: removing A from [A, B, A, A] pops first A each time
			dup_order = []
			la = _CountingLayer("A", dup_order)
			lb = _CountingLayer("B", dup_order)
			osm.layer_add(la)
			osm.layer_add(lb)
			osm.layer_add(la)
			osm.layer_add(la)
			self.assertTrue(osm.layer_remove(la))
			dup_order.clear()
			osm.map_redraw()
			self.assertEqual(dup_order, ["B", "A", "A"])
			self.assertTrue(osm.layer_remove(la))
			dup_order.clear()
			osm.map_redraw()
			self.assertEqual(dup_order, ["B", "A"])
			self.assertTrue(osm.layer_remove(la))
			self.assertFalse(osm.layer_remove(la))
			dup_order.clear()
			osm.map_redraw()
			self.assertEqual(dup_order, ["B"])
			osm.layer_remove_all()
		finally:
			win.destroy()
			_flush()

	def test_offscreen_image_and_track_culling_pixel_exact(self):
		# Track-only diagonal crossing: both endpoints outside viewport, no image overlap
		osm_bg, win_bg = _make_offscreen_map(zoom=10, lat=0.0, lon=0.0, size=200)
		osm_ref, win_ref = _make_offscreen_map(zoom=10, lat=0.0, lon=0.0, size=200)
		osm_big, win_big = _make_offscreen_map(zoom=10, lat=0.0, lon=0.0, size=200)
		try:
			bg_pb = _capture_pixbuf(osm_bg, win_bg)

			def _build_diag_track():
				tr = OsmGpsMap.MapTrack()
				tr.set_property("editable", True)
				tr.set_property("line-width", 8.0)
				for lat, lon in [(0.5, -0.5), (-0.5, 0.5), (0.0, 0.0), (0.04, 0.04)]:
					tr.add_point(OsmGpsMap.MapPoint.new_degrees(lat, lon))
				tr.set_highlight_point(tr.get_point(2))
				return tr

			osm_ref.track_add(_build_diag_track())
			osm_big.track_add(_build_diag_track())
			tr_far = OsmGpsMap.MapTrack()
			tr_far.set_property("editable", True)
			for i in range(50):
				tr_far.add_point(OsmGpsMap.MapPoint.new_degrees(35.0 + i * 0.02, 40.0 + i * 0.02))
			osm_big.track_add(tr_far)

			ref_track_pb = _capture_pixbuf(osm_ref, win_ref)
			# Verify diagonal track actually painted pixels distinct from background
			self.assertNotEqual(_pixel_rgb(ref_track_pb, 100, 100), _pixel_rgb(bg_pb, 100, 100))
			self.assertNotEqual(_pixel_rgb(ref_track_pb, 40, 40), _pixel_rgb(bg_pb, 40, 40))
			self.assertEqual(_pixbuf_digest(_capture_pixbuf(osm_big, win_big)), _pixbuf_digest(ref_track_pb))

			# Add onscreen rotated/aligned markers + offscreen markers
			red = _solid_pixbuf(0xFF0000FF, size=16)
			green = _solid_pixbuf(0x00FF00FF, size=16)
			blue = _solid_pixbuf(0x0000FFFF, size=20)
			for lat, lon, pb, xa, ya, z, rot in [
				(0.0, 0.0, red, 0.5, 0.5, 0, 0.0),
				(0.0, 0.0, green, 0.5, 0.5, 2, 35.0),
				(0.05, 0.05, blue, 0.0, 1.0, 1, -45.0),
				(0.13, 0.0, blue, 1.0, 0.0, 3, 20.0),
			]:
				im1 = osm_ref.image_add_with_alignment_z(lat, lon, pb, xa, ya, z)
				im2 = osm_big.image_add_with_alignment_z(lat, lon, pb, xa, ya, z)
				if rot:
					im1.set_rotation(rot)
					im2.set_rotation(rot)
			for i in range(50):
				im = osm_big.image_add_with_alignment_z(25.0 + i * 0.2, 25.0 + i * 0.2, red, 0.5, 0.5, i % 3)
				if i % 5 == 0:
					im.set_rotation(45.0)
			ref_img_pb = _capture_pixbuf(osm_ref, win_ref)
			big_img_pb = _capture_pixbuf(osm_big, win_big)
			# Verify onscreen z-ordered markers painted (z=2 green over z=0 red at center)
			self.assertEqual(_pixel_rgb(big_img_pb, 100, 100), (0, 255, 0))
			self.assertEqual(_pixbuf_digest(big_img_pb), _pixbuf_digest(ref_img_pb))
		finally:
			win_bg.destroy()
			win_ref.destroy()
			win_big.destroy()
			_flush()

		# Custom draw_gps_point subclass must observe the trailing culled image source (not earlier onscreen image)
		seen_rgb = []

		class _SourceCheckingMap(OsmGpsMap.Map):
			def do_draw_gps_point(self, cr):
				src = cr.get_source()
				surf = src.get_surface()
				surf.flush()
				px = int.from_bytes(surf.get_data()[:4], byteorder=sys.byteorder)
				seen_rgb.append(((px >> 16) & 0xFF, (px >> 8) & 0xFF, px & 0xFF))

		GObject.type_register(_SourceCheckingMap)
		sub = _SourceCheckingMap(
			map_source=OsmGpsMap.MapSource_t.NULL,
			repo_uri="none://",
			tile_cache="none://",
			auto_download=False,
		)
		sub.set_center_and_zoom(0.0, 0.0, 10)
		win_sub = Gtk.OffscreenWindow()
		win_sub.set_default_size(200, 200)
		win_sub.add(sub)
		win_sub.show_all()
		_flush()
		try:
			sub.image_add(0.0, 0.0, _solid_pixbuf(0xFF0000FF, size=16))
			sub.image_add(45.0, 45.0, _solid_pixbuf(0x0000FFFF, size=16))
			sub.gps_add(0.0, 0.0, 0.0)
			sub.map_redraw()
			self.assertTrue(seen_rgb)
			self.assertEqual(seen_rgb[-1], (0, 0, 255))
		finally:
			win_sub.destroy()
			_flush()

	def test_high_zoom_and_dateline_edge_culling(self):
		# Zoom 20 near high latitude (where pixel2lat float ulp is largest), dateline wrap,
		# and polar viewports entirely beyond the Mercator tile grid (y < 0 and y > world_px)
		for zoom, clat, clon in [(20, 60.0, 10.0), (19, -55.0, 179.99), (6, 0.0, 180.0), (10, 86.0, 0.0), (10, -86.0, 0.0)]:
			osm_bg, win_bg = _make_offscreen_map(zoom=zoom, lat=clat, lon=clon, size=200)
			osm_ref, win_ref = _make_offscreen_map(zoom=zoom, lat=clat, lon=clon, size=200)
			osm_big, win_big = _make_offscreen_map(zoom=zoom, lat=clat, lon=clon, size=200)
			try:
				bg_pb = _capture_pixbuf(osm_bg, win_bg)
				red = _solid_pixbuf(0xFF0000FF, size=10)
				# Place markers 2px inside all four viewport edges
				edge_coords = []
				for px, py in [(100, 2), (100, 197), (2, 100), (197, 100)]:
					pt = osm_ref.convert_screen_to_geographic(px, py)
					lat, lon = pt.get_degrees()
					sx, sy = osm_ref.convert_geographic_to_screen(pt)
					edge_coords.append((max(0, min(199, int(sx))), max(0, min(199, int(sy))), lat, lon))
					osm_ref.image_add_with_alignment_z(lat, lon, red, 0.5, 0.5, 0)
					osm_big.image_add_with_alignment_z(lat, lon, red, 0.5, 0.5, 0)

				# North-to-south track crossing top and bottom edges (endpoints outside view)
				pt_top = osm_ref.convert_screen_to_geographic(60, -80)
				pt_bot = osm_ref.convert_screen_to_geographic(60, 280)
				for target in (osm_ref, osm_big):
					tr = OsmGpsMap.MapTrack()
					tr.set_property("line-width", 4.0)
					tr.add_point(pt_top)
					tr.add_point(pt_bot)
					target.track_add(tr)

				for i in range(20):
					osm_big.image_add(clat - 20.0 + i * 0.1, 0.0, red)

				ref_pb = _capture_pixbuf(osm_ref, win_ref)
				big_pb = _capture_pixbuf(osm_big, win_big)
				# Confirm every edge marker and crossing track actually drew
				for px, py, _, _ in edge_coords:
					self.assertNotEqual(_pixel_rgb(big_pb, px, py), _pixel_rgb(bg_pb, px, py))
				self.assertNotEqual(_pixel_rgb(big_pb, 60, 100), _pixel_rgb(bg_pb, 60, 100))
				self.assertEqual(_pixbuf_digest(big_pb), _pixbuf_digest(ref_pb))
			finally:
				win_bg.destroy()
				win_ref.destroy()
				win_big.destroy()
				_flush()

	def test_reentrant_dispose_and_frozen_notify_edge_cases(self):
		# Re-entrant remove_all from object finalizers during map dispose must not double-unref
		osm_d = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL, repo_uri="none://", tile_cache="none://", auto_download=False)
		lyr = _CountingLayer(0)
		tr = OsmGpsMap.MapTrack()
		poly = OsmGpsMap.MapPolygon()
		osm_d.layer_add(lyr)
		osm_d.track_add(tr)
		osm_d.polygon_add(poly)
		fired = []
		def _on_gone(tag, fn):
			fired.append(tag)
			fn()

		lyr.weak_ref(lambda: _on_gone("lyr", osm_d.layer_remove_all))
		tr.weak_ref(lambda: _on_gone("tr", osm_d.track_remove_all))
		poly.weak_ref(lambda: _on_gone("poly", osm_d.polygon_remove_all))
		del lyr, tr, poly
		osm_d.run_dispose()
		self.assertEqual(sorted(fired), ["lyr", "poly", "tr"])

		# Frozen-notify polygon track swap must not disconnect live polygon B's track
		osm, win = _make_offscreen_map(zoom=6)
		try:
			counter = _CountingLayer(0)
			osm.layer_add(counter)
			poly_a = OsmGpsMap.MapPolygon()
			poly_b = OsmGpsMap.MapPolygon()
			track_b = poly_b.get_track()
			osm.polygon_add(poly_a)
			osm.polygon_add(poly_b)
			_capture_pixbuf(osm, win)

			poly_a.freeze_notify()
			_g_object_set_pointer(poly_a, "track", track_b)
			self.assertTrue(osm.polygon_remove(poly_a))
			poly_a.thaw_notify()
			_flush()

			before = counter.render_calls
			track_b.set_property("line-width", 9.0)
			_flush()
			self.assertGreater(counter.render_calls, before)

			# Reverse order: freeze poly_c -> track_d, then remove poly_d BEFORE poly_c thaws
			poly_c = OsmGpsMap.MapPolygon()
			poly_d = OsmGpsMap.MapPolygon()
			track_d = poly_d.get_track()
			osm.polygon_add(poly_c)
			osm.polygon_add(poly_d)
			poly_c.freeze_notify()
			_g_object_set_pointer(poly_c, "track", track_d)
			self.assertTrue(osm.polygon_remove(poly_d))
			_flush()
			before = counter.render_calls
			track_d.set_property("line-width", 8.0)
			_flush()
			self.assertGreater(counter.render_calls, before)
			poly_c.thaw_notify()

			# Frozen swap to fresh unconnected track + intervening polygon_add sync + thaw must connect track
			poly_e = OsmGpsMap.MapPolygon()
			osm.polygon_add(poly_e)
			poly_e.freeze_notify()
			fresh_track = OsmGpsMap.MapTrack()
			_g_object_set_pointer(poly_e, "track", fresh_track)
			osm.polygon_add(OsmGpsMap.MapPolygon())
			poly_e.thaw_notify()
			_flush()
			before = counter.render_calls
			fresh_track.set_property("line-width", 4.5)
			_flush()
			self.assertGreater(counter.render_calls, before)

			# Disposing an attached polygon clears its track and stops redraws from that detached track
			poly_disp = OsmGpsMap.MapPolygon()
			disp_track = poly_disp.get_track()
			osm.polygon_add(poly_disp)
			_flush()
			poly_disp.run_dispose()
			_flush()
			before = counter.render_calls
			disp_track.set_property("line-width", 5.5)
			_flush()
			self.assertEqual(counter.render_calls, before)

			# gps_clear must not disconnect a track also added via track_add
			gps_tr = osm.gps_get_track()
			osm.track_add(gps_tr)
			osm.gps_clear()
			_flush()
			before = counter.render_calls
			gps_tr.set_property("line-width", 6.0)
			_flush()
			self.assertGreater(counter.render_calls, before)

			# Active drag on editable polygon point + frozen track swap dropping old track must free old track and cancel drag without UAF
			poly_drag = OsmGpsMap.MapPolygon()
			poly_drag.set_property("editable", True)
			old_gone = []
			old_drag_track = poly_drag.get_track()
			old_drag_track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 0.0))
			old_drag_track.weak_ref(lambda: old_gone.append(True))
			del old_drag_track
			osm.polygon_add(poly_drag)
			_capture_pixbuf(osm, win)
			sx, sy = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(0.0, 0.0))
			press = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
			press.button = 1
			press.x, press.y = float(sx), float(sy)
			press.window = osm.get_window()
			osm.emit("button-press-event", press)
			poly_drag.freeze_notify()
			new_drag_track = OsmGpsMap.MapTrack()
			_g_object_set_pointer(poly_drag, "track", new_drag_track)
			gc.collect()
			self.assertEqual(old_gone, [True])
			motion = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
			motion.state = Gdk.ModifierType.BUTTON1_MASK
			motion.x, motion.y = float(sx + 10), float(sy + 10)
			motion.window = osm.get_window()
			osm.emit("motion-notify-event", motion)
			poly_drag.thaw_notify()
			self.assertEqual(new_drag_track.n_points(), 0)

			# Frozen A -> B -> A track swap must keep A's point-removed handler connected during drag
			poly_aba = OsmGpsMap.MapPolygon()
			poly_aba.set_property("editable", True)
			track_a = poly_aba.get_track()
			track_a.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 0.0))
			track_a.add_point(OsmGpsMap.MapPoint.new_degrees(1.0, 1.0))
			osm.polygon_add(poly_aba)
			_capture_pixbuf(osm, win)
			poly_aba.freeze_notify()
			_g_object_set_pointer(poly_aba, "track", OsmGpsMap.MapTrack())
			_g_object_set_pointer(poly_aba, "track", track_a)
			sx, sy = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(0.0, 0.0))
			press2 = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
			press2.button = 1
			press2.x, press2.y = float(sx), float(sy)
			osm.emit("button-press-event", press2)
			motion_start = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
			motion_start.state = Gdk.ModifierType.BUTTON1_MASK
			motion_start.x, motion_start.y = float(sx + 20), float(sy + 20)
			osm.emit("motion-notify-event", motion_start)
			moved = track_a.get_point(0)
			self.assertNotAlmostEqual(moved.rlat, 0.0, places=4)
			self.assertNotAlmostEqual(moved.rlon, 0.0, places=4)
			kept_before = track_a.get_point(1)
			track_a.remove_point(0)
			motion_after = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
			motion_after.state = Gdk.ModifierType.BUTTON1_MASK
			motion_after.x, motion_after.y = float(sx + 40), float(sy + 40)
			osm.emit("motion-notify-event", motion_after)
			kept_after = track_a.get_point(0)
			self.assertAlmostEqual(kept_after.rlat, kept_before.rlat, places=6)
			self.assertAlmostEqual(kept_after.rlon, kept_before.rlon, places=6)
			poly_aba.thaw_notify()

			# Frozen-notify image pixbuf growth outside viewport must still draw overlapping pixels
			bg_pb = _capture_pixbuf(osm, win)
			small = _solid_pixbuf(0x00FF00FF, size=4)
			big = _solid_pixbuf(0xFF0000FF, size=120)
			pt_out = osm.convert_screen_to_geographic(100, -30)
			olat, olon = pt_out.get_degrees()
			im = osm.image_add_with_alignment_z(olat, olon, small, 0.5, 0.5, 0)
			self.assertEqual(_pixbuf_digest(_capture_pixbuf(osm, win)), _pixbuf_digest(bg_pb))

			im.freeze_notify()
			im.set_property("pixbuf", big)
			# Centered at y=-30 with h=120 covers y=[-90, 30), so (100, 10) must be red even while frozen
			pb_frozen = _capture_pixbuf(osm, win)
			self.assertEqual(_pixel_rgb(pb_frozen, 100, 10), (255, 0, 0))
			im.thaw_notify()

			# Independent maps: mutating polygon Q on map_b must not disturb polygon P on map_a
			osm_b, win_b = _make_offscreen_map(zoom=6)
			try:
				counter_b = _CountingLayer(1)
				osm_b.layer_add(counter_b)
				poly_p = OsmGpsMap.MapPolygon()
				track_p = poly_p.get_track()
				osm.polygon_add(poly_p)
				osm.polygon_add(poly_p)
				poly_q = OsmGpsMap.MapPolygon()
				osm_b.polygon_add(poly_q)
				_capture_pixbuf(osm_b, win_b)

				new_q_track = OsmGpsMap.MapTrack()
				_g_object_set_pointer(poly_q, "track", new_q_track)
				self.assertTrue(osm.polygon_remove(poly_p))
				_flush()
				before_a = counter.render_calls
				before_b = counter_b.render_calls
				track_p.set_property("line-width", 3.5)
				new_q_track.set_property("line-width", 4.5)
				_flush()
				self.assertGreater(counter.render_calls, before_a)
				self.assertGreater(counter_b.render_calls, before_b)
				self.assertTrue(osm.polygon_remove(poly_p))
			finally:
				win_b.destroy()
				_flush()
		finally:
			win.destroy()
			_flush()

	def test_uri_markers_all_and_repeated(self):
		tile_png = _png_bytes(0x336699FF)
		servers = []
		tmpdir = tempfile.TemporaryDirectory()
		try:
			def _start_server(paths):
				def _handler(_srv, msg, path, _query):
					paths.append(path)
					msg.set_status(200, "OK")
					msg.set_response("image/png", Soup.MemoryUse.COPY, tile_png)

				srv = Soup.Server()
				srv.add_handler("/", _handler)
				srv.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
				servers.append(srv)
				return srv.get_uris()[0].get_port()

			def _spin_until(pred, timeout_us=2000000):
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

			paths_a, paths_b = [], []
			port_a, port_b = _start_server(paths_a), _start_server(paths_b)
			pt = OsmGpsMap.MapPoint.new_degrees(10.0, 10.0)

			osm_a = OsmGpsMap.Map(
				repo_uri=f"http://127.0.0.1:{port_a}/z#Z/x#X/y#Y/s#S/#Z_#X-#Y_#S.png",
				tile_cache=os.path.join(tmpdir.name, "a"),
				auto_download=False,
				max_zoom=18,
			)
			osm_a.download_maps(pt, pt, 3, 3)
			self.assertTrue(_spin_until(lambda: osm_a.get_property("tiles-queued") == 0 and len(paths_a) >= 1))
			self.assertEqual(paths_a, ["/z3/x4/y3/s15/3_4-3_15.png"])
			osm_a.run_dispose()

			osm_b = OsmGpsMap.Map(
				repo_uri=f"http://127.0.0.1:{port_b}/r#R/q#Q/w#W/#Q_#W.png",
				tile_cache=os.path.join(tmpdir.name, "b"),
				auto_download=False,
			)
			osm_b.download_maps(pt, pt, 2, 2)
			self.assertTrue(_spin_until(lambda: osm_b.get_property("tiles-queued") == 0 and len(paths_b) >= 1))
			self.assertEqual(len(paths_b), 1)
			self.assertRegex(paths_b[0], r"^/r[0-3]/qtrt/w12/trt_12\.png$")
			osm_b.run_dispose()
		finally:
			_flush(100)
			for srv in servers:
				srv.disconnect()
			tmpdir.cleanup()


if __name__ == '__main__':
	unittest.main()
