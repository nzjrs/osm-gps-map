#!/usr/bin/env python3
import os
import tempfile
import unittest
import cairo
import io

import gi
gi.require_version('OsmGpsMap', '1.0')
gi.require_version('Soup', '3.0')
gi.require_foreign('cairo')

from gi.repository import OsmGpsMap
from gi.repository import Gdk, GdkPixbuf, GLib, GObject, Gtk, Soup

class TestOsmGpsMap(unittest.TestCase):
	def setUp(self):
		self.lat = 50
		self.lon = 13
		self.zoom = 15
		self.osm = OsmGpsMap.Map(user_agent="test/0.1")
		
	def test_map(self):
		test_window = Gtk.Window()
		test_window.set_title("OsmGpsMap")
		test_window.connect("destroy", Gtk.main_quit)
		test_window.show()
		test_window.set_size_request(640, 480)
		test_window.add(self.osm)
		test_window.show_all()
		
		self.osm.set_zoom(self.zoom)
		self.assertEqual(self.osm.get_property('zoom'), self.zoom)
		self.osm.zoom_in()
		self.assertEqual(self.osm.get_property('zoom'), self.zoom+1)
		self.osm.zoom_out()
		self.assertEqual(self.osm.get_property('zoom'), self.zoom)
		
		self.osm.set_center_and_zoom(self.lat, self.lon, self.zoom)
		self.assertEqual(self.osm.get_property("latitude"), self.lat)
		self.assertEqual(self.osm.get_property("longitude"), self.lon)
		
		self.lat += 1
		self.lon += 1
		self.osm.set_center(self.lat, self.lon)
		self.assertEqual(self.osm.get_property("latitude"), self.lat)
		self.assertEqual(self.osm.get_property("longitude"), self.lon)
		
		self.osm.set_property("map-source", OsmGpsMap.MapSource_t.OPENCYCLEMAP)
		self.osm.set_property("map-source", OsmGpsMap.MapSource_t.OPENSTREETMAP)
		
		self.osm.set_property("auto-center", False)
		self.osm.set_property("auto-center", True)

		self.osm.set_property("user-agent", "test/0.2")
		self.assertEqual(self.osm.get_property("user-agent"), "test/0.2")
		self.osm.set_property("user-agent", None)
		self.assertEqual(self.osm.get_property("user-agent"), None)
		
		self.osm.gps_add(self.lat, self.lon, heading=OsmGpsMap.MAP_INVALID);
		track = self.osm.gps_get_track()
		self.assertEqual(type(track), OsmGpsMap.MapTrack)
		self.osm.gps_clear()
		
	def test_layer(self):
		osd = OsmGpsMap.MapOsd(show_zoom=True, show_coordinates=False, show_scale=False, show_dpad=True, show_gps_in_dpad=True)
		self.osm.layer_add(osd)
		self.osm.layer_remove(osd)

	def test_custom_layer_draw(self):
		# MapLayer.do_draw gets the widget cairo_t; convert lat/lon in pixels.
		class Layer(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self):
				GObject.GObject.__init__(self)
				self.drew = False
				self.xy = None

			def do_draw(self, gpsmap, cr):
				pt = OsmGpsMap.MapPoint.new_degrees(50.0, 13.0)
				x, y = gpsmap.convert_geographic_to_screen(pt)
				cr.set_source_rgba(1, 0, 0, 1)
				cr.arc(x, y, 4, 0, 6.28)
				cr.fill()
				self.xy = (x, y)
				self.drew = True

			def do_render(self, gpsmap):
				pass

			def do_busy(self):
				return False

			def do_button_press(self, gpsmap, event):
				return False

		GObject.type_register(Layer)
		layer = Layer()
		window = Gtk.Window()
		window.set_size_request(320, 240)
		window.add(self.osm)
		self.osm.layer_add(layer)
		self.osm.set_center_and_zoom(50.0, 13.0, 10)
		window.show_all()

		deadline = GLib.get_monotonic_time() + 500000
		while GLib.get_monotonic_time() < deadline and not layer.drew:
			Gtk.main_iteration_do(False)

		self.assertTrue(layer.drew)
		self.assertIsNotNone(layer.xy)
		alloc = self.osm.get_allocation()
		self.assertAlmostEqual(layer.xy[0], alloc.width / 2, delta=40)
		self.assertAlmostEqual(layer.xy[1], alloc.height / 2, delta=40)
		self.osm.layer_remove(layer)
		window.remove(self.osm)
		window.destroy()
		
	def test_image(self):
		size = 16
		drawable = cairo.ImageSurface(cairo.FORMAT_RGB24, size, size)
		ctx = cairo.Context(drawable)
		# transparent background
		ctx.set_source_rgba(1, 1, 1, 1)
		ctx.rectangle(0, 0, size, size)
		ctx.fill()
		ctx.stroke()
		# red arc
		ctx.set_source_rgb(1, 0, 0)
		ctx.arc(size/2, size/2, size/2-1, 0, 3.14*2)
		ctx.fill()
		ctx.stroke()
		
		# convert the cairo context to a GdkPixbuf
		buffer = io.BytesIO()
		drawable.write_to_png(buffer)
		loader = GdkPixbuf.PixbufLoader.new_with_type('png')
		loader.write(buffer.getvalue())
		buffer.close()
		loader.close()
		pixbuf = loader.get_pixbuf()
		image = pixbuf.add_alpha(True , 255, 255, 255)
		
		for x in range(0, 5):
			pointer = self.osm.image_add(self.lat+x, self.lon+x, image)
		
		self.osm.image_remove(pointer)
		self.osm.image_remove_all()
		
	def test_track(self):
		track = OsmGpsMap.MapTrack()
		self.osm.track_add(track)
		
		color = Gdk.RGBA(1, 0, 1, 0)
		track.set_property('color', color)
		color2 = track.get_color()
		self.assertEqual(color, color2)
		
		points = []
		for x in range(0, 5):
			point = OsmGpsMap.MapPoint.new_degrees(self.lat+x, self.lon+x)
			track.add_point(point)
			points.append(point)
		
		self.assertEqual(track.n_points(), 5)
		self.assertEqual(track.get_length(), 522318.175858659)
		
		track.remove_point(3)
		self.assertEqual(track.n_points(), 4)
		
		self.assertEqual(type(track.get_point(3)), OsmGpsMap.MapPoint)
		
		returned_points = track.get_points()
		self.assertEqual(len(returned_points), 4)
		
		self.osm.track_remove(track)

	def test_insert_point(self):
		# Issue #45: check insert_point does not double-free.
		track = OsmGpsMap.MapTrack()
		point = OsmGpsMap.MapPoint.new_degrees(self.lat, self.lon)
		track.insert_point(point, 0)
		self.assertEqual(track.n_points(), 1)

	def test_pending_tile_download_survives_map_teardown(self):
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			message.pause()
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		uri = server.get_uris()[0].to_string()
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=uri + "#Z/#X/#Y.png",
				    tile_cache="none://")
		criticals = []
		def on_critical(_domain, _level, message, _data):
			criticals.append(message)
		for domain in ("GLib", "GLib-GObject", "Gtk", "OsmGpsMap"):
			hid = GLib.log_set_handler(domain, GLib.LogLevelFlags.LEVEL_CRITICAL,
						   on_critical, None)
			self.addCleanup(GLib.log_remove_handler, domain, hid)
		window = Gtk.OffscreenWindow()
		window.set_default_size(256, 256)
		queued = []
		osm.connect("notify::tiles-queued", lambda m, _p: queued.append(m.get_property("tiles-queued")))
		window.add(osm)
		window.show_all()
		deadline = GLib.get_monotonic_time() + 1000000
		while not queued and GLib.get_monotonic_time() < deadline:
			Gtk.main_iteration_do(False)
		self.assertTrue(queued)
		released = []
		osm.weak_ref(lambda: released.append(True))
		window.destroy()
		del osm
		deadline = GLib.get_monotonic_time() + 1000000
		while not released and GLib.get_monotonic_time() < deadline:
			Gtk.main_iteration_do(False)
		self.assertTrue(released, "Download callbacks did not release the map")
		self.assertEqual(criticals, [])

	def test_convert_screen_to_geographic(self):
		# GI returns the MapPoint; do not pass one in.
		pt = self.osm.convert_screen_to_geographic(0, 0)
		self.assertEqual(type(pt), OsmGpsMap.MapPoint)
		lat, lon = pt.get_degrees()
		self.assertTrue(-90.0 <= lat <= 90.0)
		self.assertTrue(-180.0 <= lon <= 180.0)

	def test_zoom_fit_bbox_point(self):
		# Degenerate bbox (one geotag). Must not crash; zoom clamps to max.
		self.osm.zoom_fit_bbox(self.lat, self.lat, self.lon, self.lon)
		self.assertEqual(self.osm.get_property('zoom'),
				 self.osm.get_property('max-zoom'))

	def test_negative_map_origin_tiles_align_with_overlay(self):
		# Issue #119: C / truncates toward 0. Negative map-x/map-y must floor so
		# tiles stay locked to overlays. Zoom 1, 800x800 window, center 0,0
		# makes both origins negative. Red cached tiles vs white outside the world.
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		cache = cache_dir.name
		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(1, 0, 0)
		cr.paint()
		for x in (0, 1):
			for y in (0, 1):
				path = os.path.join(cache, "1", str(x), "%d.png" % y)
				os.makedirs(os.path.dirname(path), exist_ok=True)
				tile.write_to_png(path)

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    tile_cache=cache,
				    auto_download=False)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(800, 800)
		window.add(osm)
		self.addCleanup(window.remove, osm)
		window.show_all()
		osm.set_center_and_zoom(0.0, 0.0, 1)

		deadline = GLib.get_monotonic_time() + 1000000
		r = g = b = None
		while GLib.get_monotonic_time() < deadline:
			Gtk.main_iteration_do(False)
			if osm.get_property("map-x") >= 0 or osm.get_property("map-y") >= 0:
				continue
			pixbuf = window.get_pixbuf()
			if pixbuf is None or pixbuf.get_width() < 800 or pixbuf.get_height() < 800:
				continue
			pt = OsmGpsMap.MapPoint.new_degrees(0.0, 0.0)
			sx, sy = osm.convert_geographic_to_screen(pt)
			pixels = pixbuf.get_pixels()
			nch = pixbuf.get_n_channels()
			row = pixbuf.get_rowstride()
			i = int(sy) * row + int(sx) * nch
			r, g, b = pixels[i], pixels[i + 1], pixels[i + 2]
			if r + g + b > 0:
				break

		self.assertLess(osm.get_property("map-x"), 0)
		self.assertNotEqual(osm.get_property("map-x") % 256, 0)
		self.assertLess(osm.get_property("map-y"), 0)
		self.assertNotEqual(osm.get_property("map-y") % 256, 0)
		self.assertIsNotNone(r)
		self.assertGreater(r, 200)
		self.assertLess(g, 50)
		self.assertLess(b, 50)

	def _render_offscreen(self, osm, width, height, setup=None):
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(width, height)
		window.add(osm)
		window.show_all()
		if setup is not None:
			setup()
		deadline = GLib.get_monotonic_time() + 1000000
		result = None
		while GLib.get_monotonic_time() < deadline:
			Gtk.main_iteration_do(False)
			pixbuf = window.get_pixbuf()
			if pixbuf is None or pixbuf.get_width() < width or pixbuf.get_height() < height:
				continue
			pixels = pixbuf.get_pixels()
			i = (height // 2) * pixbuf.get_rowstride() + (width // 2) * pixbuf.get_n_channels()
			if any(pixels[i:i + 3]):
				result = pixbuf
				break
		while Gtk.events_pending():
			Gtk.main_iteration_do(False)
		return result

	def _pixel(self, pixbuf, x, y):
		pixels = pixbuf.get_pixels()
		i = y * pixbuf.get_rowstride() + x * pixbuf.get_n_channels()
		return tuple(pixels[i:i + 3])

	def _wait_for_pixel(self, window, width, height, predicate):
		deadline = GLib.get_monotonic_time() + 1000000
		while GLib.get_monotonic_time() < deadline:
			Gtk.main_iteration_do(False)
			pixbuf = window.get_pixbuf()
			if pixbuf is None or pixbuf.get_width() < width or pixbuf.get_height() < height:
				continue
			if predicate(self._pixel(pixbuf, width // 2, height // 2)):
				return pixbuf
		return None

	def _red_tile_cache(self):
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		cache = cache_dir.name
		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(1, 0, 0)
		cr.paint()
		for x in (0, 1):
			for y in (0, 1):
				path = os.path.join(cache, "1", str(x), "%d.png" % y)
				os.makedirs(os.path.dirname(path), exist_ok=True)
				tile.write_to_png(path)
		return cache

	def test_proxy_uri_construction_has_no_warning(self):
		warnings = []
		def on_warning(_domain, _level, message, _data):
			warnings.append(message)
		handler = GLib.log_set_handler("GLib-GObject", GLib.LogLevelFlags.LEVEL_WARNING,
					       on_warning, None)
		self.addCleanup(GLib.log_remove_handler, "GLib-GObject", handler)
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    proxy_uri="http://127.0.0.1:3128/")
		self.addCleanup(osm.destroy)
		self.assertEqual(osm.get_property("proxy-uri"), "http://127.0.0.1:3128/")
		self.assertEqual(warnings, [])

	def test_default_map_uses_osm_repo(self):
		osm = OsmGpsMap.Map(user_agent="test/0.1", tile_cache="none://",
				    auto_download=False)
		self.addCleanup(osm.destroy)
		self.assertEqual(osm.get_property("repo-uri"),
				 "https://tile.openstreetmap.org/#Z/#X/#Y.png")

	def test_null_source_none_uri_renders_grey(self):
		for source in (None, OsmGpsMap.MapSource_t.OPENSTREETMAP):
			with self.subTest(map_source=source):
				props = dict(user_agent="test/0.1", repo_uri="none://",
					     tile_cache="none://", auto_download=False)
				if source is not None:
					props["map_source"] = source
				osm = OsmGpsMap.Map(**props)
				self.assertEqual(osm.get_property("repo-uri"), "none://")
				pixbuf = self._render_offscreen(osm, 400, 300)
				self.assertIsNotNone(pixbuf)
				for channel in self._pixel(pixbuf, 200, 150):
					self.assertAlmostEqual(channel, 0xcc, delta=8)

	def test_switch_to_null_source_renders_grey(self):
		cache = self._red_tile_cache()
		uri = "http://127.0.0.1:1/#Z/#X/#Y.png"
		osm = OsmGpsMap.Map(user_agent="test/0.1", repo_uri=uri,
				    tile_cache=cache, auto_download=False)
		self.assertEqual(osm.get_property("repo-uri"), uri)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		window.show_all()
		osm.set_center_and_zoom(0.0, 0.0, 1)

		red = self._wait_for_pixel(
			window, 400, 300,
			lambda p: p[0] > 200 and p[1] < 50 and p[2] < 50)
		self.assertIsNotNone(red)

		osm.set_property("map-source", OsmGpsMap.MapSource_t.NULL)
		self.assertEqual(osm.get_property("repo-uri"), "none://")
		grey = self._wait_for_pixel(
			window, 400, 300,
			lambda p: all(abs(c - 0xcc) <= 8 for c in p))
		self.assertIsNotNone(grey)

		osm.set_property("map-source", OsmGpsMap.MapSource_t.OPENSTREETMAP)
		red = self._wait_for_pixel(
			window, 400, 300,
			lambda p: p[0] > 200 and p[1] < 50 and p[2] < 50)
		self.assertIsNotNone(red)
		while Gtk.events_pending():
			Gtk.main_iteration_do(False)

	def test_custom_repo_uri_is_not_null_source(self):
		cache = self._red_tile_cache()
		uri = "http://127.0.0.1:1/#Z/#X/#Y.png"
		osm = OsmGpsMap.Map(user_agent="test/0.1", repo_uri=uri,
				    tile_cache=cache, auto_download=False)
		self.assertEqual(osm.get_property("repo-uri"), uri)
		pixbuf = self._render_offscreen(
			osm, 400, 300, setup=lambda: osm.set_center_and_zoom(0.0, 0.0, 1))
		self.assertIsNotNone(pixbuf)
		r, g, b = self._pixel(pixbuf, 200, 150)
		self.assertGreater(r, 200)
		self.assertLess(g, 50)
		self.assertLess(b, 50)

	def test_user_agent_sent_with_tile_requests(self):
		user_agents = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			user_agents.append(
				message.get_request_headers().get_one("User-Agent"))
			message.set_status(Soup.Status.NOT_FOUND, None)
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		uri = server.get_uris()[0].to_string()
		osm = OsmGpsMap.Map(user_agent="header-test/1.0",
				    repo_uri=uri + "#Z/#X/#Y.png",
				    tile_cache="none://")
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(256, 256)
		window.add(osm)
		window.show_all()
		deadline = GLib.get_monotonic_time() + 2000000
		while not user_agents and GLib.get_monotonic_time() < deadline:
			Gtk.main_iteration_do(False)
		while Gtk.events_pending():
			Gtk.main_iteration_do(False)
		self.assertTrue(user_agents)
		self.assertTrue(user_agents[0].startswith("libosmgpsmap/"))
		self.assertIn("header-test/1.0", user_agents[0])

	def _track_dateline_pixbuf(self, start, end):
		osm = OsmGpsMap.Map(user_agent="test/0.1", repo_uri="none://",
				    tile_cache="none://", auto_download=False)
		track = OsmGpsMap.MapTrack()
		track.set_property("line-width", 6.0)
		track.set_property("color", Gdk.RGBA(1, 0, 0, 1))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(*start))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(*end))
		osm.track_add(track)
		return self._render_offscreen(
			osm, 800, 400, setup=lambda: osm.set_center_and_zoom(0.0, 0.0, 1))

	def _has_track_pixel(self, pixbuf, x0, x1, y0=190, y1=211):
		pixels = pixbuf.get_pixels()
		nch = pixbuf.get_n_channels()
		row = pixbuf.get_rowstride()
		for x in range(x0, x1):
			for y in range(y0, y1):
				i = y * row + x * nch
				if pixels[i] > 200 and pixels[i + 1] < 120 and pixels[i + 2] < 120:
					return True
		return False

	def test_track_across_dateline_is_split(self):
		for start, end in (((10, 179), (-10, -179)),
				   ((-10, -179), (10, 179))):
			with self.subTest(start=start, end=end):
				pixbuf = self._track_dateline_pixbuf(start, end)
				self.assertIsNotNone(pixbuf)
				for channel in self._pixel(pixbuf, 400, 200):
					self.assertAlmostEqual(channel, 0xcc, delta=8)
				self.assertTrue(self._has_track_pixel(pixbuf, 100, 200))
				self.assertTrue(self._has_track_pixel(pixbuf, 600, 700))
				self.assertFalse(self._has_track_pixel(pixbuf, 300, 500))

	def test_track_across_dateline_at_exact_180(self):
		for start, end in (((10, 180), (-10, -180)),
				   ((-10, -180), (10, 180))):
			with self.subTest(start=start, end=end):
				pixbuf = self._track_dateline_pixbuf(start, end)
				self.assertIsNotNone(pixbuf)
				for channel in self._pixel(pixbuf, 400, 200):
					self.assertAlmostEqual(channel, 0xcc, delta=8)
				self.assertTrue(self._has_track_pixel(pixbuf, 100, 200))
				self.assertTrue(self._has_track_pixel(pixbuf, 600, 700))

	def test_editable_dateline_midpoint(self):
		cases = ((170, -170, 180, 0), (-170, 170, 180, 0),
			 (179, -160, -170.5, 0), (-179, 160, 170.5, 0),
			 (180, -180, 180, 0), (-180, 180, 180, 0),
			 (170, -170, -180, -179))
		for start, end, midpoint, center in cases:
			with self.subTest(start=start, end=end, center=center):
				osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://",
						    auto_download=False)
				track = OsmGpsMap.MapTrack()
				track.set_property("editable", True)
				track.set_property("line-width", 6.0)
				track.set_property("color", Gdk.RGBA(1, 0, 0, 1))
				track.add_point(OsmGpsMap.MapPoint.new_degrees(10, start))
				track.add_point(OsmGpsMap.MapPoint.new_degrees(-10, end))
				osm.track_add(track)
				pixbuf = self._render_offscreen(
					osm, 800, 400,
					setup=lambda: osm.set_center_and_zoom(0, center, 1))
				self.assertIsNotNone(pixbuf)

				def click(x, y):
					for event_type, signal in (
						(Gdk.EventType.BUTTON_PRESS, "button-press-event"),
						(Gdk.EventType.BUTTON_RELEASE, "button-release-event")):
						event = Gdk.Event.new(event_type)
						event.button.button = 1
						event.button.x = x
						event.button.y = y
						event.button.window = osm.get_window()
						osm.emit(signal, event)

				if center == 0:
					self.assertFalse(self._has_track_pixel(pixbuf, 300, 500))
					click(400, 200)
					self.assertEqual(track.n_points(), 2)
				point = OsmGpsMap.MapPoint.new_degrees(0, midpoint)
				x, y = osm.convert_geographic_to_screen(point)
				click(x, y)
				self.assertEqual(track.n_points(), 3)
				latitude, longitude = track.get_point(1).get_degrees()
				self.assertAlmostEqual(latitude, 0, delta=1.0)
				self.assertAlmostEqual(longitude, midpoint, delta=1.0)

	def test_redraw_is_preserved_while_layer_busy(self):
		class BusyLayer(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self):
				GObject.GObject.__init__(self)
				self.blocked = False
				self.renders = 0
				self.busy_checks = 0

			def do_render(self, osm):
				self.renders += 1

			def do_draw(self, osm, cr):
				pass

			def do_busy(self):
				if self.blocked:
					self.busy_checks += 1
				return self.blocked

			def do_button_press(self, osm, event):
				return False

		GObject.type_register(BusyLayer)
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		layer = BusyLayer()
		osm.layer_add(layer)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		window.show_all()
		osm.set_center_and_zoom(0.0, 0.0, 3)
		grey = self._wait_for_pixel(
			window, 400, 300,
			lambda p: all(abs(c - 0xcc) <= 8 for c in p))
		self.assertIsNotNone(grey)
		while Gtk.events_pending():
			Gtk.main_iteration_do(False)

		track = OsmGpsMap.MapTrack()
		track.set_property("line-width", 10.0)
		track.set_property("alpha", 1.0)
		track.set_property("color", Gdk.RGBA(1, 0, 0, 1))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, -10.0))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 10.0))
		osm.track_add(track)
		layer.blocked = True
		osm.map_redraw()
		layer.blocked = False
		red = self._wait_for_pixel(
			window, 400, 300,
			lambda p: p[0] > 200 and p[1] < 50 and p[2] < 50)
		self.assertIsNotNone(red)

		def unblock():
			layer.blocked = False
			return GLib.SOURCE_REMOVE

		def unblock_after_redraw_attempt():
			checks = layer.busy_checks
			deadline = GLib.get_monotonic_time() + 1000000
			while layer.busy_checks == checks and GLib.get_monotonic_time() < deadline:
				Gtk.main_iteration_do(False)
			self.assertGreater(layer.busy_checks, checks)
			GLib.timeout_add(20, unblock)

		while Gtk.events_pending():
			Gtk.main_iteration_do(False)
		renders = layer.renders
		layer.blocked = True
		osm.map_redraw()
		unblock_after_redraw_attempt()
		redrawn = self._wait_for_pixel(
			window, 400, 300, lambda p: layer.renders > renders)
		self.assertIsNotNone(redrawn)

		layer.blocked = True
		track.set_property("color", Gdk.RGBA(0, 0, 1, 1))
		unblock_after_redraw_attempt()
		blue = self._wait_for_pixel(
			window, 400, 300,
			lambda p: p[0] < 50 and p[1] < 50 and p[2] > 200)
		self.assertIsNotNone(blue)

if __name__ == "__main__":
	unittest.main()
