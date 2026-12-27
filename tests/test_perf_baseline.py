#!/usr/bin/env python3
import hashlib
import os
import time
import unittest

if os.name == "nt":
	os.environ.setdefault("GIO_USE_PROXY_RESOLVER", "dummy")

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('OsmGpsMap', '1.0')
gi.require_foreign('cairo')

from gi.repository import GdkPixbuf, GLib, GObject, Gtk, OsmGpsMap


def _solid_pixbuf(rgba, size=16):
	pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, size, size)
	pixbuf.fill(rgba)
	return pixbuf


def _flush():
	ctx = GLib.MainContext.default()
	for _ in range(200):
		if not ctx.pending():
			break
		ctx.iteration(False)


def _pixbuf_digest(pixbuf):
	w = pixbuf.get_width()
	h = pixbuf.get_height()
	ch = pixbuf.get_n_channels()
	stride = pixbuf.get_rowstride()
	raw = pixbuf.get_pixels()
	row_bytes = w * ch
	hasher = hashlib.sha256()
	for y in range(h):
		start = y * stride
		hasher.update(raw[start:start + row_bytes])
	return hasher.hexdigest()


def _pixel_rgb(pixbuf, x, y):
	ch = pixbuf.get_n_channels()
	stride = pixbuf.get_rowstride()
	raw = pixbuf.get_pixels()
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
			ctx.iteration(True)
		_flush()
		return win.get_pixbuf()
	finally:
		osm.disconnect(hid)


class _CountingLayer(GObject.GObject, OsmGpsMap.MapLayer):
	def __init__(self, idx, order_log=None):
		GObject.GObject.__init__(self)
		self.idx = idx
		self.order_log = order_log
		self.busy_calls = 0
		self.render_calls = 0
		self.draw_calls = 0

	def do_render(self, osm):
		self.render_calls += 1
		if self.order_log is not None:
			self.order_log.append(self.idx)

	def do_draw(self, osm, cr):
		self.draw_calls += 1

	def do_busy(self):
		self.busy_calls += 1
		return False

	def do_button_press(self, osm, event):
		return False


GObject.type_register(_CountingLayer)


class TestPerfBaseline(unittest.TestCase):
	def test_01_track_point_ops(self):
		# Signal correctness on smaller track
		sig_track = OsmGpsMap.MapTrack()
		added_count = [0]
		inserted_positions = []
		removed_positions = []
		sig_track.connect("point-added", lambda _t, _p: added_count.__setitem__(0, added_count[0] + 1))
		sig_track.connect("point-inserted", lambda _t, pos: inserted_positions.append(pos))
		sig_track.connect("point-removed", lambda _t, pos: removed_positions.append(pos))
		for i in range(50):
			sig_track.add_point(OsmGpsMap.MapPoint.new_degrees(i * 0.01, i * 0.02))
		sig_track.insert_point(OsmGpsMap.MapPoint.new_degrees(-1.0, -2.0), 0)
		sig_track.insert_point(OsmGpsMap.MapPoint.new_degrees(3.0, 4.0), 25)
		sig_track.insert_point(OsmGpsMap.MapPoint.new_degrees(5.0, 6.0), -1)
		sig_track.remove_point(52)
		sig_track.remove_point(0)
		self.assertEqual(added_count[0], 50)
		self.assertEqual(inserted_positions, [0, 25, -1])
		self.assertEqual(removed_positions, [52, 0])
		self.assertEqual(sig_track.n_points(), 51)

		n = 20000
		track = OsmGpsMap.MapTrack()
		pts = [OsmGpsMap.MapPoint.new_degrees(i * 0.0001, i * 0.0002) for i in range(n)]

		t0 = time.perf_counter()
		for p in pts:
			track.add_point(p)
		t_add = (time.perf_counter() - t0) * 1000.0

		self.assertEqual(track.n_points(), n)
		self.assertIsNone(track.get_point(-1))
		self.assertIsNone(track.get_point(n))

		t0 = time.perf_counter()
		sum_lat = 0.0
		sum_lon = 0.0
		for i in range(n):
			pt = track.get_point(i)
			sum_lat += pt.rlat
			sum_lon += pt.rlon
		t_get = (time.perf_counter() - t0) * 1000.0

		expected_lat = sum(p.rlat for p in pts)
		expected_lon = sum(p.rlon for p in pts)
		self.assertAlmostEqual(sum_lat, expected_lat, places=3)
		self.assertAlmostEqual(sum_lon, expected_lon, places=3)

		t0 = time.perf_counter()
		n_checks = 0
		for _ in range(n):
			n_checks += track.n_points()
		t_npts = (time.perf_counter() - t0) * 1000.0
		self.assertEqual(n_checks, n * n)

		# Verify get_points() GSList matches order and length
		slist = track.get_points()
		self.assertEqual(len(slist), n)
		self.assertAlmostEqual(slist[0].rlat, pts[0].rlat, places=6)
		self.assertAlmostEqual(slist[-1].rlat, pts[-1].rlat, places=6)

		# Highlight last point, then pop from tail (verifying highlight clears)
		track.set_highlight_point(track.get_point(n - 1))
		self.assertIsNotNone(track.get_highlight_point())

		# Insert at head, middle, and tail (-1)
		p_head = OsmGpsMap.MapPoint.new_degrees(-1.0, -2.0)
		p_mid = OsmGpsMap.MapPoint.new_degrees(3.0, 4.0)
		p_tail = OsmGpsMap.MapPoint.new_degrees(5.0, 6.0)
		track.insert_point(p_head, 0)
		track.insert_point(p_mid, 100)
		track.insert_point(p_tail, -1)
		self.assertEqual(track.n_points(), n + 3)
		self.assertAlmostEqual(track.get_point(0).rlat, p_head.rlat, places=6)
		self.assertAlmostEqual(track.get_point(100).rlat, p_mid.rlat, places=6)
		self.assertAlmostEqual(track.get_point(n + 2).rlat, p_tail.rlat, places=6)

		# Pop from tail down to 10 points
		t0 = time.perf_counter()
		for pos in range(n + 2, 9, -1):
			track.remove_point(pos)
		t_rem = (time.perf_counter() - t0) * 1000.0

		self.assertEqual(track.n_points(), 10)
		self.assertIsNone(track.get_highlight_point())
		# Out of range remove does nothing
		track.remove_point(-1)
		track.remove_point(10)
		self.assertEqual(track.n_points(), 10)
		self.assertAlmostEqual(track.get_point(0).rlat, p_head.rlat, places=6)
		self.assertAlmostEqual(track.get_point(1).rlat, pts[0].rlat, places=6)

		# Append via insert_point(pt, -1)
		track2 = OsmGpsMap.MapTrack()
		t0 = time.perf_counter()
		for i in range(15000):
			track2.insert_point(pts[i], -1)
		t_ins_tail = (time.perf_counter() - t0) * 1000.0
		self.assertEqual(track2.n_points(), 15000)
		self.assertAlmostEqual(track2.get_point(14999).rlat, pts[14999].rlat, places=6)

		print(
			f"\nPERF track_add_point({n}): {t_add:.2f} ms"
			f"\nPERF track_get_point({n}): {t_get:.2f} ms"
			f"\nPERF track_n_points({n}): {t_npts:.2f} ms"
			f"\nPERF track_remove_tail({n - 7}): {t_rem:.2f} ms"
			f"\nPERF track_insert_tail(15000): {t_ins_tail:.2f} ms"
		)

	def test_02_image_remove_many(self):
		n = 6000
		osm, win = _make_offscreen_map(zoom=4)
		try:
			bg_digest = _pixbuf_digest(_capture_pixbuf(osm, win))
			red = _solid_pixbuf(0xFF0000FF, size=8)
			green = _solid_pixbuf(0x00FF00FF, size=8)

			images = []
			for i in range(n):
				# Force non-monotonic z-order so g_queue_sort runs before removals
				z = (n - i) % 7 - 3
				pb = green if i == n - 1 else red
				lat = 0.0 if i >= n - 2 else 45.0
				lon = 0.0 if i >= n - 2 else 90.0
				images.append(osm.image_add_z(lat, lon, pb, z))

			# Trigger sort + draw
			_capture_pixbuf(osm, win)

			# Remove from tail & middle & head in reverse order
			t0 = time.perf_counter()
			for im in reversed(images):
				self.assertTrue(osm.image_remove(im))
			t_rem = (time.perf_counter() - t0) * 1000.0

			self.assertFalse(osm.image_remove(images[0]))
			self.assertFalse(osm.image_remove(images[-1]))

			after_digest = _pixbuf_digest(_capture_pixbuf(osm, win))
			self.assertEqual(after_digest, bg_digest)

			print(f"\nPERF image_remove({n}): {t_rem:.2f} ms")
		finally:
			win.destroy()
			_flush()

	def test_03_offscreen_image_draw_pixel_exact(self):
		n_offscreen = 8000
		osm_ref, win_ref = _make_offscreen_map(zoom=10, lat=0.0, lon=0.0, size=200)
		osm_big, win_big = _make_offscreen_map(zoom=10, lat=0.0, lon=0.0, size=200)
		try:
			red = _solid_pixbuf(0xFF0000FF, size=16)
			green = _solid_pixbuf(0x00FF00FF, size=16)
			blue = _solid_pixbuf(0x0000FFFF, size=20)
			yellow = _solid_pixbuf(0xFFFF00FF, size=12)

			# Onscreen markers: unrotated, rotated, aligned, overlapping z-order, partially clipped at border
			onscreen_specs = [
				(0.0, 0.0, red, 0.5, 0.5, 0, 0.0),
				(0.0, 0.0, green, 0.5, 0.5, 2, 35.0),
				(0.05, 0.05, blue, 0.0, 1.0, 1, -45.0),
				(-0.08, -0.08, yellow, 1.0, 0.0, -1, 0.0),
				# Near viewport edge (~100px at zoom 10 is ~0.137 deg) so marker is partially clipped
				(0.13, 0.0, blue, 0.5, 0.5, 3, 20.0),
				(0.0, -0.13, red, 0.5, 0.5, 3, 0.0),
			]

			for lat, lon, pb, xa, ya, z, rot in onscreen_specs:
				im1 = osm_ref.image_add_with_alignment_z(lat, lon, pb, xa, ya, z)
				im2 = osm_big.image_add_with_alignment_z(lat, lon, pb, xa, ya, z)
				if rot:
					im1.set_rotation(rot)
					im2.set_rotation(rot)

			# Add 8,000 offscreen markers (both rotated and unrotated) far from viewport
			for i in range(n_offscreen):
				lat = 20.0 + (i % 50) * 0.5
				lon = 20.0 + ((i // 50) % 100) * 0.5
				im = osm_big.image_add_with_alignment_z(lat, lon, red, 0.5, 0.5, i % 5 - 2)
				if i % 10 == 0:
					im.set_rotation(45.0)

			ref_pixbuf = _capture_pixbuf(osm_ref, win_ref)
			ref_digest = _pixbuf_digest(ref_pixbuf)

			# Warmup once (also triggers initial z-sort)
			big_pixbuf = _capture_pixbuf(osm_big, win_big)
			self.assertEqual(_pixbuf_digest(big_pixbuf), ref_digest)

			t0 = time.perf_counter()
			for _ in range(5):
				osm_big.map_redraw()
			t_draw = (time.perf_counter() - t0) * 1000.0

			big_pixbuf2 = _capture_pixbuf(osm_big, win_big)
			self.assertEqual(_pixbuf_digest(big_pixbuf2), ref_digest)

			print(f"\nPERF print_images_offscreen({n_offscreen}x5): {t_draw:.2f} ms")
		finally:
			win_ref.destroy()
			win_big.destroy()
			_flush()

	def test_04_tracks_and_polygons_lifecycle(self):
		n = 2500
		osm, win = _make_offscreen_map(zoom=4)
		try:
			layer = _CountingLayer(0)
			osm.layer_add(layer)
			_capture_pixbuf(osm, win)

			tracks = [OsmGpsMap.MapTrack() for _ in range(n)]
			t0 = time.perf_counter()
			for tr in tracks:
				osm.track_add(tr)
			t_tr_add = (time.perf_counter() - t0) * 1000.0

			# Duplicate add of tracks[0] must keep signals connected until second remove
			osm.track_add(tracks[0])
			self.assertTrue(osm.track_remove(tracks[0]))
			_flush()
			before = layer.render_calls
			tracks[0].set_property("line-width", 5.0)
			_flush()
			self.assertGreater(layer.render_calls, before)

			# Remove half one-by-one, then remove_all for the rest
			t0 = time.perf_counter()
			for tr in tracks[:n // 2]:
				self.assertTrue(osm.track_remove(tr))
			t_tr_rem = (time.perf_counter() - t0) * 1000.0

			self.assertFalse(osm.track_remove(tracks[0]))

			t0 = time.perf_counter()
			osm.track_remove_all()
			t_tr_rem_all = (time.perf_counter() - t0) * 1000.0

			_flush()
			before = layer.render_calls
			tracks[0].set_property("line-width", 6.0)
			tracks[-1].set_property("line-width", 6.0)
			_flush()
			self.assertEqual(layer.render_calls, before)

			# Polygons add / remove / remove_all
			polys = [OsmGpsMap.MapPolygon() for _ in range(n)]
			t0 = time.perf_counter()
			for poly in polys:
				osm.polygon_add(poly)
			t_poly_add = (time.perf_counter() - t0) * 1000.0

			t0 = time.perf_counter()
			for poly in polys[:n // 2]:
				self.assertTrue(osm.polygon_remove(poly))
			t_poly_rem = (time.perf_counter() - t0) * 1000.0

			self.assertFalse(osm.polygon_remove(polys[0]))

			t0 = time.perf_counter()
			osm.polygon_remove_all()
			t_poly_rem_all = (time.perf_counter() - t0) * 1000.0

			_flush()
			before = layer.render_calls
			polys[0].set_property("shaded", False)
			polys[-1].get_track().set_property("line-width", 7.0)
			_flush()
			self.assertEqual(layer.render_calls, before)

			print(
				f"\nPERF track_add({n}): {t_tr_add:.2f} ms"
				f"\nPERF track_remove({n // 2}): {t_tr_rem:.2f} ms"
				f"\nPERF track_remove_all({n - n // 2}): {t_tr_rem_all:.2f} ms"
				f"\nPERF polygon_add({n}): {t_poly_add:.2f} ms"
				f"\nPERF polygon_remove({n // 2}): {t_poly_rem:.2f} ms"
				f"\nPERF polygon_remove_all({n - n // 2}): {t_poly_rem_all:.2f} ms"
			)
		finally:
			win.destroy()
			_flush()

	def test_05_layers_many_redraws(self):
		n = 250
		osm, win = _make_offscreen_map(zoom=4)
		try:
			order_log = []
			layers = [_CountingLayer(i, order_log) for i in range(n)]

			t0 = time.perf_counter()
			for lyr in layers:
				osm.layer_add(lyr)
			t_add = (time.perf_counter() - t0) * 1000.0

			t0 = time.perf_counter()
			for _ in range(10):
				order_log.clear()
				osm.map_redraw()
			t_redraw = (time.perf_counter() - t0) * 1000.0

			self.assertEqual(order_log, list(range(n)))
			self.assertEqual(layers[0].render_calls, 10)
			self.assertEqual(layers[-1].render_calls, 10)
			self.assertEqual(layers[0].busy_calls, 10)
			self.assertEqual(layers[-1].busy_calls, 10)

			self.assertTrue(osm.layer_remove(layers[0]))
			self.assertFalse(osm.layer_remove(layers[0]))
			osm.layer_remove_all()
			_flush()

			print(
				f"\nPERF layer_add({n}): {t_add:.2f} ms"
				f"\nPERF layers_redraw({n}x10): {t_redraw:.2f} ms"
			)
		finally:
			win.destroy()
			_flush()

	def test_06_offscreen_track_draw_pixel_exact(self):
		n_offscreen = 12000
		osm_ref, win_ref = _make_offscreen_map(zoom=10, lat=0.0, lon=0.0, size=200)
		osm_big, win_big = _make_offscreen_map(zoom=10, lat=0.0, lon=0.0, size=200)
		try:
			# Onscreen track includes a segment crossing the viewport whose endpoints
			# are BOTH outside the viewport (diagonal from outside top-left to outside bottom-right),
			# plus onscreen segments and a highlighted point.
			def _build_onscreen():
				tr = OsmGpsMap.MapTrack()
				tr.set_property("line-width", 4.0)
				tr.set_property("alpha", 0.6)
				tr.set_property("editable", True)
				for lat, lon in [
					(0.5, -0.5),   # offscreen top-left
					(-0.5, 0.5),   # offscreen bottom-right (diagonal crosses viewport!)
					(0.0, 0.0),    # onscreen center
					(0.04, 0.04),  # onscreen
					(0.04, -0.04), # onscreen
				]:
					tr.add_point(OsmGpsMap.MapPoint.new_degrees(lat, lon))
				tr.set_highlight_point(tr.get_point(2))
				return tr

			tr_ref = _build_onscreen()
			tr_big = _build_onscreen()
			osm_ref.track_add(tr_ref)
			osm_big.track_add(tr_big)

			# Large offscreen track far away from viewport
			tr_far = OsmGpsMap.MapTrack()
			tr_far.set_property("editable", True)
			for i in range(n_offscreen):
				lat = 35.0 + (i % 100) * 0.01
				lon = 40.0 + (i // 100) * 0.01
				tr_far.add_point(OsmGpsMap.MapPoint.new_degrees(lat, lon))
			osm_big.track_add(tr_far)

			ref_pixbuf = _capture_pixbuf(osm_ref, win_ref)
			ref_digest = _pixbuf_digest(ref_pixbuf)

			# Sanity check: diagonal segment actually drew through center/viewport
			center_rgb = _pixel_rgb(ref_pixbuf, 100, 100)
			self.assertNotEqual(center_rgb, (204, 204, 204))

			big_pixbuf = _capture_pixbuf(osm_big, win_big)
			self.assertEqual(_pixbuf_digest(big_pixbuf), ref_digest)

			t0 = time.perf_counter()
			for _ in range(5):
				osm_big.map_redraw()
			t_draw = (time.perf_counter() - t0) * 1000.0

			big_pixbuf2 = _capture_pixbuf(osm_big, win_big)
			self.assertEqual(_pixbuf_digest(big_pixbuf2), ref_digest)

			print(f"\nPERF print_track_offscreen({n_offscreen}x5): {t_draw:.2f} ms")
		finally:
			win_ref.destroy()
			win_big.destroy()
			_flush()


if __name__ == '__main__':
	unittest.main()
