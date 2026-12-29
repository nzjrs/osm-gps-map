#!/usr/bin/env python3
import os
import tempfile
import unittest

if os.name == "nt":
	os.environ.setdefault("GIO_USE_PROXY_RESOLVER", "dummy")

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('Soup', '3.0')
gi.require_version('OsmGpsMap', '1.0')

from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Soup, OsmGpsMap


def _solid_pixbuf(rgba, size=16):
	pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, size, size)
	pixbuf.fill(rgba)
	return pixbuf


def _png_bytes(rgba, size=256):
	ok, data = _solid_pixbuf(rgba, size=size).save_to_bufferv("png", [], [])
	assert ok
	return data


def _quad_png_bytes(tl_rgba, tr_rgba, bl_rgba, br_rgba, size=256):
	half = size // 2
	pb = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, size, size)
	for rgba, dx, dy in (
		(tl_rgba, 0, 0),
		(tr_rgba, half, 0),
		(bl_rgba, 0, half),
		(br_rgba, half, half),
	):
		q = _solid_pixbuf(rgba, size=half)
		q.copy_area(0, 0, half, half, pb, dx, dy)
	ok, data = pb.save_to_bufferv("png", [], [])
	assert ok
	return data


def _pixel_rgb(pixbuf, x, y):
	n_channels = pixbuf.get_n_channels()
	rowstride = pixbuf.get_rowstride()
	pixels = pixbuf.get_pixels()
	offset = y * rowstride + x * n_channels
	return (pixels[offset], pixels[offset + 1], pixels[offset + 2])


class TestWorldWrap(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.grey_png = _png_bytes(0x808080FF)

	def setUp(self):
		self.windows = []
		self.servers = []
		self.tmpdirs = []

	def tearDown(self):
		for win in self.windows:
			win.destroy()
		self._flush(30)
		for srv in self.servers:
			srv.disconnect()
		for td in self.tmpdirs:
			td.cleanup()

	def _flush(self, limit=100):
		ctx = GLib.MainContext.default()
		for _ in range(limit):
			if not ctx.pending():
				break
			ctx.iteration(False)

	def _spin_until(self, pred, timeout_us=1500000):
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

	def _make_window(self, osm, width=800, height=400, lat=0.0, lon=0.0, zoom=4):
		win = Gtk.OffscreenWindow()
		win.set_default_size(width, height)
		win.add(osm)
		osm.set_center_and_zoom(lat, lon, zoom)
		win.show_all()
		self.windows.append(win)
		self._flush()
		self._spin_until(
			lambda: osm.get_allocation().width == width and osm.get_allocation().height == height,
			timeout_us=500000,
		)
		osm.set_center_and_zoom(lat, lon, zoom)
		self._flush()
		return win

	def _sample_pixbuf(self, win, osm, width, height, pred=None, timeout_us=1500000):
		pixbuf = None
		deadline = GLib.get_monotonic_time() + timeout_us
		while GLib.get_monotonic_time() < deadline:
			self._flush()
			osm.queue_draw()
			self._flush()
			pb = win.get_pixbuf()
			if pb is not None and pb.get_width() >= width and pb.get_height() >= height:
				pixbuf = pb
				if pred is None or pred(pb):
					return pb
			GLib.usleep(5000)
		return pixbuf

	def _start_server(self, handler):
		server = Soup.Server()
		server.add_handler("/", handler)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.servers.append(server)
		return server, server.get_uris()[0].get_port()

	def test_convert_screen_and_geo_wrap_east_and_west(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		self._make_window(osm, 800, 400, -44.39, 171.25, 4)

		# Pixel east of +180 deg must wrap to west longitude, not > 180.
		pt_east = osm.convert_screen_to_geographic(750, 200)
		_, lon_east = pt_east.get_degrees()
		self.assertGreaterEqual(lon_east, -180.0)
		self.assertLess(lon_east, 0.0)

		# Round-trip back to screen must land near x=750 on the visible repeated world.
		sx, sy = osm.convert_geographic_to_screen(pt_east)
		self.assertAlmostEqual(sx, 750, delta=2)
		self.assertAlmostEqual(sy, 200, delta=2)

		# Centered near -171.25 deg: pixel west of -180 deg must wrap to east longitude.
		osm.set_center_and_zoom(-44.39, -171.25, 4)
		self._flush()
		pt_west = osm.convert_screen_to_geographic(50, 200)
		_, lon_west = pt_west.get_degrees()
		self.assertGreater(lon_west, 0.0)
		self.assertLessEqual(lon_west, 180.0)
		sx_w, sy_w = osm.convert_geographic_to_screen(pt_west)
		self.assertAlmostEqual(sx_w, 50, delta=2)
		self.assertAlmostEqual(sy_w, 200, delta=2)

	def test_get_bbox_normal_antimeridian_and_full_world(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		self._make_window(osm, 400, 300, 45.0, 10.0, 5)

		# Non-crossing viewport: lon1 < lon2 and matches corners.
		pt1, pt2 = osm.get_bbox()
		_, lon1 = pt1.get_degrees()
		_, lon2 = pt2.get_degrees()
		self.assertLess(lon1, lon2)
		self.assertGreaterEqual(lon1, -180.0)
		self.assertLessEqual(lon2, 180.0)
		_, corner1_lon = osm.convert_screen_to_geographic(0, 0).get_degrees()
		_, corner2_lon = osm.convert_screen_to_geographic(400, 300).get_degrees()
		self.assertAlmostEqual(lon1, corner1_lon, delta=0.01)
		self.assertAlmostEqual(lon2, corner2_lon, delta=0.01)

		# Panning multiple full worlds east/west must keep get_bbox() center normalized.
		world_px = 256 << 5
		osm.scroll(world_px * 3, 0)
		self._flush()
		pt1_p, pt2_p = osm.get_bbox()
		self.assertAlmostEqual(pt1_p.get_degrees()[1], lon1, delta=0.01)
		self.assertAlmostEqual(pt2_p.get_degrees()[1], lon2, delta=0.01)

		# Antimeridian-crossing viewports keep lon1 <= lon2 (monotonic for SQL BETWEEN queries).
		osm.set_center_and_zoom(-44.39, 171.25, 4)
		self._flush()
		pt1, pt2 = osm.get_bbox()
		_, lon1 = pt1.get_degrees()
		_, lon2 = pt2.get_degrees()
		self.assertLess(lon1, lon2)
		self.assertGreater(lon1, 140.0)
		self.assertGreater(lon2, 180.0)

		# West-crossing viewport centered near -171.25 deg stays monotonic around -180.
		osm.set_center_and_zoom(-44.39, -171.25, 4)
		self._flush()
		pt1, pt2 = osm.get_bbox()
		_, lon1 = pt1.get_degrees()
		_, lon2 = pt2.get_degrees()
		self.assertLess(lon1, lon2)
		self.assertLess(lon1, -180.0)
		self.assertLess(lon2, -140.0)

		# Exact +180 and -180 centers must stay centered on their respective meridian.
		osm.set_center_and_zoom(0.0, 180.0, 4)
		self._flush()
		pt1, pt2 = osm.get_bbox()
		self.assertAlmostEqual((pt1.get_degrees()[1] + pt2.get_degrees()[1]) / 2.0, 180.0, delta=0.5)

		osm.set_center_and_zoom(0.0, -180.0, 4)
		self._flush()
		pt1, pt2 = osm.get_bbox()
		self.assertAlmostEqual((pt1.get_degrees()[1] + pt2.get_degrees()[1]) / 2.0, -180.0, delta=0.5)

		# Full-world viewport (zoom 1, world_px=512 <= width=800): [-180, 180].
		osm_wide = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		self._make_window(osm_wide, 800, 400, 0.0, 0.0, 1)
		pt1, pt2 = osm_wide.get_bbox()
		_, lon1 = pt1.get_degrees()
		_, lon2 = pt2.get_degrees()
		self.assertAlmostEqual(lon1, -180.0, delta=0.01)
		self.assertAlmostEqual(lon2, 180.0, delta=0.01)

	def test_tiles_wrap_in_x_not_y_and_survive_cancel_stale(self):
		# Test with tile_zoom_offset=1 crossing both +180 and -180 (negative tile_x0).
		requests = []
		completed = []

		def handler(srv, msg, path, query):
			requests.append(path)
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("image/png", Soup.MemoryUse.COPY, self.grey_png)
			completed.append(path)

		_, port = self._start_server(handler)
		td = tempfile.TemporaryDirectory()
		self.tmpdirs.append(td)

		# zoom=3, tile_zoom_offset=1 => actual_zoom=2 (4x4 tiles: x,y in 0..3).
		# Centered at -175 deg on 800px window makes tile_x0 negative and wraps x=3 beside x=0.
		osm = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=td.name,
			tile_zoom_offset=1,
			auto_download=True,
		)
		win = self._make_window(osm, 800, 600, 80.0, -175.0, 3)
		self.assertTrue(self._spin_until(lambda: len(completed) > 0 and osm.get_property("tiles-queued") == 0))

		# Must have loaded wrapped tile x=3 (west of -180) and x=0 (east of -180) at z=2.
		z2_coords = set()
		for p in requests:
			parts = p.strip("/").split("/")
			z, x, y = int(parts[0]), int(parts[1]), int(parts[2].split(".")[0])
			self.assertEqual(z, 2)
			self.assertTrue(0 <= x < 4, f"out-of-range wrapped x: {p}")
			self.assertTrue(0 <= y < 4, f"Y must never wrap or go out of range: {p}")
			z2_coords.add((x, y))

		xs = {x for x, _ in z2_coords}
		self.assertIn(0, xs)
		self.assertIn(3, xs)

		# Verify wrapped column (x=100, west of -180 -> tile 2/3/*) AND center painted grey,
		# while north of the north pole (y=5) stays white (Y does not wrap).
		pb = self._sample_pixbuf(
			win, osm, 800, 600,
			pred=lambda p: (
				_pixel_rgb(p, 100, 300) == (128, 128, 128)
				and _pixel_rgb(p, 400, 300) == (128, 128, 128)
				and _pixel_rgb(p, 400, 5) == (255, 255, 255)
			),
		)
		self.assertEqual(_pixel_rgb(pb, 100, 300), (128, 128, 128))
		self.assertEqual(_pixel_rgb(pb, 400, 300), (128, 128, 128))
		self.assertEqual(_pixel_rgb(pb, 400, 5), (255, 255, 255))

	def test_overlays_render_on_wrapped_world_copies(self):
		osm = OsmGpsMap.Map(
			repo_uri="none://",
			tile_cache="none://",
			auto_download=False,
			show_gps_point=True,
		)
		win = self._make_window(osm, 800, 400, -44.39, 171.25, 4)

		# Green image marker east of +180 deg at (-44.39, -175.0).
		marker_pt = OsmGpsMap.MapPoint.new_degrees(-44.39, -175.0)
		osm.image_add(-44.39, -175.0, _solid_pixbuf(0x00FF00FF, size=18))

		# Red track crossing the date line from +176 to -176 at lat -35.
		track = OsmGpsMap.MapTrack()
		track.set_property("line-width", 8.0)
		track.set_property("color", Gdk.RGBA(1, 0, 0, 1))
		track.set_property("alpha", 1.0)
		track.add_point(OsmGpsMap.MapPoint.new_degrees(-35.0, 176.0))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(-35.0, -176.0))
		osm.track_add(track)

		# Shaded blue polygon on the repeated world copy around (-50, -170).
		poly = OsmGpsMap.MapPolygon.new()
		poly.set_property("shaded", True)
		poly.set_property("shade-alpha", 1.0)
		poly_track = poly.get_track()
		poly_track.set_property("color", Gdk.RGBA(0, 0, 1, 1))
		poly_track.set_property("alpha", 1.0)
		for lat, lon in ((-48.0, -173.0), (-48.0, -167.0), (-53.0, -167.0), (-53.0, -173.0)):
			poly_track.add_point(OsmGpsMap.MapPoint.new_degrees(lat, lon))
		osm.polygon_add(poly)

		# GPS point on the repeated world copy at (-38.0, -168.0).
		gps_pt = OsmGpsMap.MapPoint.new_degrees(-38.0, -168.0)
		osm.gps_add(-38.0, -168.0, float("nan"))

		mx, my = osm.convert_geographic_to_screen(marker_pt)
		tx_west, ty_t = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(-35.0, 178.0))
		tx_east, _ = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(-35.0, -178.0))
		px, py = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(-50.5, -170.0))
		gx, gy = osm.convert_geographic_to_screen(gps_pt)

		self.assertGreater(mx, 400)
		self.assertGreater(tx_east, tx_west)
		self.assertGreater(px, 400)
		self.assertGreater(gx, 400)

		pb = self._sample_pixbuf(
			win, osm, 800, 400,
			pred=lambda p: _pixel_rgb(p, int(mx), int(my)) == (0, 255, 0),
		)
		self.assertEqual(_pixel_rgb(pb, int(mx), int(my)), (0, 255, 0))
		# Track pixels visible on both sides of the date line.
		r_w, g_w, b_w = _pixel_rgb(pb, int(tx_west), int(ty_t))
		r_e, g_e, b_e = _pixel_rgb(pb, int(tx_east), int(ty_t))
		self.assertTrue(r_w > 200 and g_w < 50 and b_w < 50, f"west track pixel: {(r_w, g_w, b_w)}")
		self.assertTrue(r_e > 200 and g_e < 50 and b_e < 50, f"east track pixel: {(r_e, g_e, b_e)}")
		# Polygon pixel visible on wrapped copy.
		r_p, g_p, b_p = _pixel_rgb(pb, int(px), int(py))
		self.assertTrue(b_p > 200 and r_p < 50 and g_p < 50, f"polygon pixel: {(r_p, g_p, b_p)}")
		# GPS ball is not grey background (0xcc, 0xcc, 0xcc).
		self.assertNotEqual(_pixel_rgb(pb, int(gx), int(gy)), (0xCC, 0xCC, 0xCC))

	def test_scroll_zoom_and_pan_across_dateline(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		self._make_window(osm, 800, 400, 0.0, 175.0, 4)

		# Scroll-zoom in with cursor over -175 deg (east of +180): must zoom toward 180, not jump to 0.
		sx, sy = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(0.0, -175.0))
		event = Gdk.Event.new(Gdk.EventType.SCROLL)
		event.scroll.direction = Gdk.ScrollDirection.UP
		event.scroll.x = sx
		event.scroll.y = sy
		event.scroll.window = osm.get_window()
		osm.emit("scroll-event", event)
		self._flush()

		self.assertEqual(osm.get_property("zoom"), 5)
		lon_after = osm.get_property("longitude")
		self.assertGreater(abs(lon_after), 170.0)

		# Scroll east past +180 and west past -180: crosses hemispheres and stays normalized in [-180, 180].
		osm.scroll(600, 0)
		self._flush()
		lon_east = osm.get_property("longitude")
		self.assertTrue(-180.0 <= lon_east < 0.0, f"expected western hemisphere after east pan, got {lon_east}")

		osm.scroll(-1200, 0)
		self._flush()
		lon_west = osm.get_property("longitude")
		self.assertTrue(0.0 < lon_west <= 180.0, f"expected eastern hemisphere after west pan, got {lon_west}")

		# Auto-center with GPS fix near viewport center on a panned world copy must not snap.
		osm_gps = OsmGpsMap.Map(
			repo_uri="none://", tile_cache="none://",
			auto_download=False, auto_center=True,
		)
		self._make_window(osm_gps, 800, 400, 0.0, 10.0, 4)
		osm_gps.scroll(256 << 4, 0)  # Pan 1 full world east, still centered at 10 deg.
		self._flush()
		map_x_before = osm_gps.get_property("map-x")
		osm_gps.set_property("auto-center", True)
		osm_gps.gps_add(0.0, 10.0, float("nan"))
		self._flush()
		self.assertEqual(osm_gps.get_property("map-x"), map_x_before)

	def test_editable_track_hit_on_wrapped_copy(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		track = OsmGpsMap.MapTrack()
		track.set_property("editable", True)
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, -175.0))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, -170.0))
		osm.track_add(track)
		self._make_window(osm, 800, 400, 0.0, 175.0, 4)

		# Click the wrapped copy of the midpoint breaker between -175 and -170 (-172.5).
		mid_x, mid_y = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(0.0, -172.5))
		self.assertGreater(mid_x, 400)
		for etype, sig in (
			(Gdk.EventType.BUTTON_PRESS, "button-press-event"),
			(Gdk.EventType.BUTTON_RELEASE, "button-release-event"),
		):
			ev = Gdk.Event.new(etype)
			ev.button.button = 1
			ev.button.x = mid_x
			ev.button.y = mid_y
			ev.button.window = osm.get_window()
			osm.emit(sig, ev)
		self._flush()
		self.assertEqual(track.n_points(), 3)
		_, new_lon = track.get_point(1).get_degrees()
		self.assertAlmostEqual(new_lon, -172.5, delta=1.0)

		# Track from 0 deg to +180 deg must place its breaker at +90 deg, not -90 deg.
		osm2 = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		t2 = OsmGpsMap.MapTrack()
		t2.set_property("editable", True)
		t2.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 0.0))
		t2.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 180.0))
		osm2.track_add(t2)
		self._make_window(osm2, 800, 400, 0.0, 90.0, 2)
		bx, by = osm2.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(0.0, 90.0))
		for etype, sig in (
			(Gdk.EventType.BUTTON_PRESS, "button-press-event"),
			(Gdk.EventType.BUTTON_RELEASE, "button-release-event"),
		):
			ev = Gdk.Event.new(etype)
			ev.button.button = 1
			ev.button.x = bx
			ev.button.y = by
			ev.button.window = osm2.get_window()
			osm2.emit(sig, ev)
		self._flush()
		self.assertEqual(t2.n_points(), 3)
		self.assertAlmostEqual(t2.get_point(1).get_degrees()[1], 90.0, delta=1.0)

	def test_get_bbox_download_maps_and_zoom_fit_preserve_monotonic_consumers(self):
		requests = []

		def handler(srv, msg, path, query):
			requests.append(path)
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("image/png", Soup.MemoryUse.COPY, self.grey_png)

		_, port = self._start_server(handler)
		td = tempfile.TemporaryDirectory()
		self.tmpdirs.append(td)

		osm = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=td.name,
			auto_download=False,
		)
		self._make_window(osm, 400, 300, -44.39, 171.25, 4)

		pt1, pt2 = osm.get_bbox()
		lat1, lon1 = pt1.get_degrees()
		lat2, lon2 = pt2.get_degrees()
		self.assertLess(lon1, lon2)

		# download_maps(*get_bbox()) clamps cleanly without downloading the complementary globe.
		osm.download_maps(pt1, pt2, 4, 4)
		self.assertTrue(self._spin_until(lambda: osm.get_property("tiles-queued") == 0))
		xs = {int(p.strip("/").split("/")[1]) for p in requests}
		self.assertTrue(xs.issubset({14, 15}), f"unexpected columns fetched: {xs}")
		self.assertIn(15, xs)

		# zoom_fit_bbox(*get_bbox()) stays centered near 171.25 deg instead of jumping to Greenwich.
		osm.zoom_fit_bbox(lat1, lat2, lon1, lon2)
		self._flush()
		self.assertAlmostEqual(osm.get_property("longitude"), 171.25, delta=2.0)
		self.assertGreaterEqual(osm.get_property("zoom"), 3)

	def test_dateline_crossing_polygon_draw_shade_and_breaker(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		poly = OsmGpsMap.MapPolygon.new()
		poly.set_property("editable", True)
		poly.set_property("breakable", True)
		poly.set_property("shaded", True)
		poly.set_property("shade-alpha", 1.0)
		track = poly.get_track()
		track.set_property("color", Gdk.RGBA(0, 0, 1, 1))
		track.set_property("alpha", 1.0)
		for lat, lon in ((10.0, 176.0), (10.0, -176.0), (-10.0, -176.0), (-10.0, 176.0)):
			track.add_point(OsmGpsMap.MapPoint.new_degrees(lat, lon))
		osm.polygon_add(poly)

		# Centered at 180 deg: polygon must be shaded blue at (0, 180).
		win = self._make_window(osm, 800, 400, 0.0, 180.0, 3)
		sx, sy = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(0.0, 180.0))
		pb = self._sample_pixbuf(
			win, osm, 800, 400,
			pred=lambda p: (lambda r, g, b: b > 200 and r < 50 and g < 50)(*_pixel_rgb(p, int(sx), int(sy))),
		)
		r, g, b = _pixel_rgb(pb, int(sx), int(sy))
		self.assertTrue(b > 200 and r < 50 and g < 50, f"dateline polygon center: {(r, g, b)}")

		# Click top dateline edge breaker at (10, 180) -> inserts near +-180, not 0.
		bx, by = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(10.0, 180.0))
		for etype, sig in (
			(Gdk.EventType.BUTTON_PRESS, "button-press-event"),
			(Gdk.EventType.BUTTON_RELEASE, "button-release-event"),
		):
			ev = Gdk.Event.new(etype)
			ev.button.button = 1
			ev.button.x = bx
			ev.button.y = by
			ev.button.window = osm.get_window()
			osm.emit(sig, ev)
		self._flush()
		self.assertEqual(track.n_points(), 5)
		ins_lat, ins_lon = track.get_point(1).get_degrees()
		self.assertAlmostEqual(ins_lat, 10.0, delta=1.5)
		self.assertGreater(abs(ins_lon), 178.0)

		# Centered at Greenwich (0, 0): polygon must NOT shade across the long arc.
		osm.set_center_and_zoom(0.0, 0.0, 3)
		pb0 = self._sample_pixbuf(
			win, osm, 800, 400,
			pred=lambda p: _pixel_rgb(p, 400, 200) == (0xCC, 0xCC, 0xCC),
		)
		self.assertEqual(_pixel_rgb(pb0, 400, 200), (0xCC, 0xCC, 0xCC))

	def test_wide_zoomed_out_view_renders_single_nearest_overlay_copy(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		# Zoom 1 -> world_px = 512. On 900px window centered at 0 deg (map_x = -194),
		# lon=+135 (px=448) must draw ONCE at x=642 (nearest center 450) and NOT repeat at x=130.
		win = self._make_window(osm, 900, 300, 0.0, 0.0, 1)
		osm.image_add(0.0, 135.0, _solid_pixbuf(0x00FF00FF, size=20))

		pb = self._sample_pixbuf(
			win, osm, 900, 300,
			pred=lambda p: _pixel_rgb(p, 642, 150) == (0, 255, 0),
		)
		self.assertEqual(_pixel_rgb(pb, 642, 150), (0, 255, 0))
		self.assertEqual(_pixel_rgb(pb, 130, 150), (0xCC, 0xCC, 0xCC))

		# Whole world centered on antimeridian (180 deg): both +135 (west of 180) and
		# -135 (east of 180) appear once around center, without duplicate copies.
		osm.image_add(0.0, -135.0, _solid_pixbuf(0xFF0000FF, size=20))
		osm.set_center_and_zoom(0.0, 180.0, 1)
		gx, gy = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(0.0, 135.0))
		rx, ry = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(0.0, -135.0))
		self.assertLess(gx, 450)
		self.assertGreater(rx, 450)
		pb2 = self._sample_pixbuf(
			win, osm, 900, 300,
			pred=lambda p: _pixel_rgb(p, int(gx), int(gy)) == (0, 255, 0) and _pixel_rgb(p, int(rx), int(ry)) == (255, 0, 0),
		)
		self.assertEqual(_pixel_rgb(pb2, int(gx), int(gy)), (0, 255, 0))
		self.assertEqual(_pixel_rgb(pb2, int(rx), int(ry)), (255, 0, 0))
		# Neither marker duplicates +-512 px away.
		self.assertEqual(_pixel_rgb(pb2, int(gx) + 512, int(gy)), (0xCC, 0xCC, 0xCC))
		self.assertEqual(_pixel_rgb(pb2, int(rx) - 512, int(ry)), (0xCC, 0xCC, 0xCC))

		# Anti-center track split: track (-10 -> +10) when centered at 180 deg must split
		# at the 0 deg anti-center seam and NOT draw across the Pacific center (x=450).
		anti_track = OsmGpsMap.MapTrack()
		anti_track.set_property("line-width", 8.0)
		anti_track.set_property("color", Gdk.RGBA(1, 0, 0, 1))
		anti_track.set_property("alpha", 1.0)
		anti_track.add_point(OsmGpsMap.MapPoint.new_degrees(20.0, -10.0))
		anti_track.add_point(OsmGpsMap.MapPoint.new_degrees(20.0, 10.0))
		osm.track_add(anti_track)
		tx_edge, ty_edge = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(20.0, -5.0))
		tx, ty = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(20.0, 180.0))
		pb3 = self._sample_pixbuf(
			win, osm, 900, 300,
			pred=lambda p: (lambda r, g, b: r > 200 and g < 50 and b < 50)(*_pixel_rgb(p, int(tx_edge), int(ty_edge))),
		)
		r_e, g_e, b_e = _pixel_rgb(pb3, int(tx_edge), int(ty_edge))
		self.assertTrue(r_e > 200 and g_e < 50 and b_e < 50, f"expected red track at -5 deg: {(r_e, g_e, b_e)}")
		self.assertEqual(_pixel_rgb(pb3, int(tx), int(ty)), (0xCC, 0xCC, 0xCC))

	def test_patterned_tile_zoom_offset_and_high_offset_no_critical(self):
		# 4-quadrant tile: TL=red, TR=blue, BL=green, BR=yellow.
		quad_png = _quad_png_bytes(0xFF0000FF, 0x0000FFFF, 0x00FF00FF, 0xFFFF00FF)

		def handler(srv, msg, path, query):
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("image/png", Soup.MemoryUse.COPY, quad_png)

		_, port = self._start_server(handler)
		td = tempfile.TemporaryDirectory()
		self.tmpdirs.append(td)

		# zoom=3, tile_zoom_offset=1 => actual_zoom=2 (4x4 tiles).
		# Centered on corner of 4 virtual sub-tiles of actual tile 2/3/2 (px=1792, py=1280):
		# TL=(6,4)=red, TR=(7,4)=blue, BL=(6,5)=green, BR=(7,5)=yellow.
		osm = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=td.name,
			tile_zoom_offset=1,
			auto_download=True,
		)
		# lat for py=1280 at zoom 3 (world=2048): pixel2lat -> ~-40.9799 deg.
		win = self._make_window(osm, 800, 600, -40.9799, 135.0, 3)
		self.assertTrue(self._spin_until(lambda: osm.get_property("tiles-queued") == 0))

		pb = self._sample_pixbuf(
			win, osm, 800, 600,
			pred=lambda p: (
				_pixel_rgb(p, 270, 170) == (255, 0, 0)
				and _pixel_rgb(p, 530, 170) == (0, 0, 255)
				and _pixel_rgb(p, 270, 430) == (0, 255, 0)
				and _pixel_rgb(p, 530, 430) == (255, 255, 0)
			),
		)
		self.assertEqual(_pixel_rgb(pb, 270, 170), (255, 0, 0))
		self.assertEqual(_pixel_rgb(pb, 530, 170), (0, 0, 255))
		self.assertEqual(_pixel_rgb(pb, 270, 430), (0, 255, 0))
		self.assertEqual(_pixel_rgb(pb, 530, 430), (255, 255, 0))

		# High zoom_offset (10 > 8) must sample the right 1x1 quadrant pixel without criticals.
		# Center in the BR quadrant of actual tile 2/3/2 (lon=160, lat=-55) -> yellow.
		osm.set_zoom_offset(10)
		osm.set_center_and_zoom(-55.0, 160.0, 12)
		self.assertTrue(self._spin_until(lambda: osm.get_property("tiles-queued") == 0))
		pb_hi = self._sample_pixbuf(
			win, osm, 800, 600,
			pred=lambda p: _pixel_rgb(p, 400, 300) == (255, 255, 0),
		)
		self.assertEqual(_pixel_rgb(pb_hi, 400, 300), (255, 255, 0))

	def test_high_zoom_repeated_scroll_bounds_map_x(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		self._make_window(osm, 400, 300, 0.0, 0.0, 20)
		for _ in range(10):
			osm.scroll(300_000_000, 0)
		self._flush()
		map_x = osm.get_property("map-x")
		self.assertLess(abs(map_x), 1_500_000_000)
		lon = osm.get_property("longitude")
		self.assertTrue(-180.0 <= lon <= 180.0)

	def test_wide_viewport_scroll_zoom_pins_cursor_copy(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		# Zoom 1 (world_px=512) on 1000px window centered at 0 deg: x=900 is +400px east
		# on the next world copy (lon ~ -78.75 deg).
		self._make_window(osm, 1000, 400, 0.0, 0.0, 1)
		_, lon_before = osm.convert_screen_to_geographic(900, 200).get_degrees()

		event = Gdk.Event.new(Gdk.EventType.SCROLL)
		event.scroll.direction = Gdk.ScrollDirection.UP
		event.scroll.x = 900
		event.scroll.y = 200
		event.scroll.window = osm.get_window()
		osm.emit("scroll-event", event)
		self._flush()

		self.assertEqual(osm.get_property("zoom"), 2)
		_, lon_after = osm.convert_screen_to_geographic(900, 200).get_degrees()
		self.assertAlmostEqual(lon_after, lon_before, delta=1.0)

	def test_exact_antimeridian_endpoints(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		# Zoom 1 (world_px=512), 800px window centered at 0 (map_x = -144):
		# x=144 -> pixel 0 -> -180 deg; x=656 -> pixel 512 -> +180 deg.
		self._make_window(osm, 800, 400, 0.0, 0.0, 1)
		_, lon_west_edge = osm.convert_screen_to_geographic(144, 200).get_degrees()
		_, lon_east_edge = osm.convert_screen_to_geographic(656, 200).get_degrees()
		self.assertAlmostEqual(lon_west_edge, -180.0, delta=0.01)
		self.assertAlmostEqual(lon_east_edge, 180.0, delta=0.01)

		# At zoom 20, set_center(+-180) must round-trip without overshooting world_px.
		osm.set_center_and_zoom(0.0, 180.0, 20)
		self._flush()
		_, lon_z20_e = osm.convert_screen_to_geographic(400, 200).get_degrees()
		self.assertAlmostEqual(lon_z20_e, 180.0, delta=1e-5)

		osm.set_center_and_zoom(0.0, -180.0, 20)
		self._flush()
		_, lon_z20_w = osm.convert_screen_to_geographic(400, 200).get_degrees()
		self.assertAlmostEqual(lon_z20_w, -180.0, delta=1e-5)


if __name__ == '__main__':
	unittest.main()
