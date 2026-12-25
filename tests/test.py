#!/usr/bin/env python3
import os
import tempfile
import unittest
import cairo
import io

os.environ["GSETTINGS_BACKEND"] = "memory"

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
		self.osm = OsmGpsMap.Map(user_agent="test/0.1", auto_download=False, tile_cache="none://")
		
	def _pump_until(self, predicate, timeout=4.0):
		deadline = GLib.get_monotonic_time() + int(timeout * 1000000)
		while GLib.get_monotonic_time() < deadline:
			Gtk.main_iteration_do(False)
			if predicate():
				return True
		return predicate()

	def _pump(self, timeout=0.5):
		deadline = GLib.get_monotonic_time() + int(timeout * 1000000)
		while GLib.get_monotonic_time() < deadline:
			Gtk.main_iteration_do(False)

	def _visible_tile_count(self, osm):
		width = osm.get_allocated_width()
		height = osm.get_allocated_height()
		tile_x0 = osm.get_property("map-x") // 256
		tile_y0 = osm.get_property("map-y") // 256
		offset_x = tile_x0 * 256 - osm.get_property("map-x")
		offset_y = tile_y0 * 256 - osm.get_property("map-y")
		tiles_nx = (width - offset_x) // 256 + 1
		tiles_ny = (height - offset_y) // 256 + 1
		return tiles_nx * tiles_ny

	def _visible_tile_paths(self, osm, zoom_offset=0):
		# Mirrors osm_gps_map_fill_tiles_pixel and osm_gps_map_load_tile,
		# including the effective (clamped) tile zoom offset.
		width = osm.get_allocated_width()
		height = osm.get_allocated_height()
		map_x = osm.get_property("map-x")
		map_y = osm.get_property("map-y")
		zoom = osm.get_property("zoom")
		tile_x0 = map_x // 256
		tile_y0 = map_y // 256
		offset_x = tile_x0 * 256 - map_x
		offset_y = tile_y0 * 256 - map_y
		tiles_nx = (width - offset_x) // 256 + 1
		tiles_ny = (height - offset_y) // 256 + 1
		offset = max(0, min(zoom_offset, zoom))
		paths = set()
		for i in range(tile_x0, tile_x0 + tiles_nx):
			for j in range(tile_y0, tile_y0 + tiles_ny):
				if 0 <= i < (1 << zoom) and 0 <= j < (1 << zoom):
					paths.add("/%d/%d/%d.png" %
						  (zoom - offset, i >> offset, j >> offset))
		return paths

	def test_90_viewport_cancel_stale_redraw_tiles(self):
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		cache = cache_dir.name
		requested = []
		messages = {}
		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(1, 0, 0)
		cr.paint()
		buffer = io.BytesIO()
		tile.write_to_png(buffer)
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			path = message.get_uri().get_path()
			requested.append(path)
			messages[path] = message
			message.set_status(Soup.Status.OK, None)
			message.set_response("image/png", Soup.MemoryUse.COPY, buffer.getvalue())
			message.pause()
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#Z/#X/#Y.png",
				    tile_cache=cache)
		window = Gtk.OffscreenWindow()
		window.set_default_size(512, 512)
		window.add(osm)
		self.addCleanup(window.destroy)
		window.show_all()

		osm.set_center_and_zoom(50.0, 13.0, 5)
		self.assertTrue(self._pump_until(
			lambda: any(p.startswith("/5/") for p in requested)
			and osm.get_property("tiles-queued") == self._visible_tile_count(osm)))
		queued_z5 = osm.get_property("tiles-queued")
		self.assertEqual(queued_z5, self._visible_tile_count(osm))
		self.assertTrue(any(p.startswith("/5/") for p in requested))

		pt1 = OsmGpsMap.MapPoint.new_degrees(10.0, 10.0)
		pt2 = OsmGpsMap.MapPoint.new_degrees(11.0, 11.0)
		osm.download_maps(pt1, pt2, 7, 7)
		self.assertEqual(osm.get_property("tiles-queued"), queued_z5 + 1)
		self.assertFalse(any(p.startswith("/7/") for p in requested))

		osm.set_zoom(6)
		queued_z6 = self._visible_tile_count(osm)
		self.assertTrue(self._pump_until(
			lambda: osm.get_property("tiles-queued") == queued_z6 + 1
			and any(p.startswith("/6/") for p in requested)
			and any(p.startswith("/7/") for p in requested)))
		self.assertEqual(osm.get_property("tiles-queued"), queued_z6 + 1)

		old_z6 = set(p for p in requested if p.startswith("/6/"))
		osm.set_center_and_zoom(50.0, 90.0, 6)
		queued_pan = self._visible_tile_count(osm)
		self.assertTrue(self._pump_until(
			lambda: osm.get_property("tiles-queued") == queued_pan + 1
			and any(p.startswith("/6/") and p not in old_z6
				for p in requested)))
		self.assertEqual(osm.get_property("tiles-queued"), queued_pan + 1)

		path = next(p for p in requested if p.startswith("/7/"))
		osm.set_center_and_zoom(10.5, 10.5, 7)
		osm.map_redraw()
		messages[path].unpause()

		def center_is_red():
			pixbuf = window.get_pixbuf()
			if pixbuf is None:
				return False
			i = (pixbuf.get_height() // 2 * pixbuf.get_rowstride() +
			     pixbuf.get_width() // 2 * pixbuf.get_n_channels())
			return pixbuf.get_pixels()[i:i + 3] == b"\xff\x00\x00"

		self.assertTrue(self._pump_until(center_is_red))

	def test_90_tile_zoom_offset_keeps_new_tiles(self):
		requested = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			requested.append(message.get_uri().get_path())
			message.pause()
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#Z/#X/#Y.png",
				    tile_cache="none://",
				    tile_zoom_offset=1)
		window = Gtk.OffscreenWindow()
		window.set_default_size(256, 256)
		window.add(osm)
		self.addCleanup(window.destroy)
		window.show_all()

		osm.set_center_and_zoom(50.0, 13.0, 5)
		expected_z4 = self._visible_tile_paths(osm, 1)
		self.assertTrue(expected_z4)
		self.assertTrue(self._pump_until(
			lambda: any(p.startswith("/4/") for p in requested)
			and osm.get_property("tiles-queued") == len(expected_z4)))

		osm.set_zoom(6)
		expected_z5 = self._visible_tile_paths(osm, 1)
		self.assertTrue(expected_z5)
		self.assertTrue(self._pump_until(
			lambda: any(p.startswith("/5/") for p in requested)
			and osm.get_property("tiles-queued") == len(expected_z5)))

		# After the stale zoom-4 downloads are cancelled, exactly the new
		# zoom-5 viewport tiles survive. A synchronous redraw must not add
		# a download: every visible tile is already queued and no stale
		# entry was kept.
		self.assertEqual(osm.get_property("tiles-queued"), len(expected_z5))
		osm.map_redraw()
		self.assertEqual(osm.get_property("tiles-queued"), len(expected_z5))

	def test_90_pan_back_before_stale_cancel_reloads_tiles(self):
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		cache = cache_dir.name
		class BusyLayer(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self):
				GObject.GObject.__init__(self)
				self.busy = False

			def do_draw(self, gpsmap, cr):
				pass

			def do_render(self, gpsmap):
				pass

			def do_busy(self):
				return self.busy

			def do_button_press(self, gpsmap, event):
				return False

		GObject.type_register(BusyLayer)
		layer = BusyLayer()

		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(1, 0, 0)
		cr.paint()
		buffer = io.BytesIO()
		tile.write_to_png(buffer)

		requested = []
		pending = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			requested.append(message.get_uri().get_path())
			pending.append(message)
			message.set_status(Soup.Status.OK, None)
			message.set_response("image/png", Soup.MemoryUse.COPY,
					     buffer.getvalue())
			message.pause()
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#Z/#X/#Y.png",
				    tile_cache=cache,
				    tile_zoom_offset=1)
		osm.layer_add(layer)
		window = Gtk.OffscreenWindow()
		window.set_default_size(256, 256)
		window.add(osm)
		self.addCleanup(window.destroy)
		window.show_all()

		osm.set_center_and_zoom(50.0, 13.0, 5)
		home = self._visible_tile_paths(osm, 1)
		self.assertTrue(home)
		self.assertTrue(self._pump_until(
			lambda: home <= set(requested)
			and osm.get_property("tiles-queued") == len(home)))
		self._pump(0.2)
		before = dict((p, requested.count(p)) for p in home)

		# Pan away and back before the stale entries are removed. The
		# pan-back redraw sees the old entries still queued and cannot
		# request them; only a redraw scheduled after the cancellations
		# can reload them.
		osm.set_center(50.0, 90.0)
		osm.map_redraw()
		osm.set_center(50.0, 13.0)
		osm.map_redraw()
		self.assertGreater(osm.get_property("tiles-queued"), len(home))

		# Swallow the already queued redraws so only a redraw scheduled
		# after the stale cancellations can reload the tiles.
		layer.busy = True
		GLib.idle_add(lambda: setattr(layer, "busy", False) or False)

		self.assertTrue(self._pump_until(
			lambda: all(requested.count(p) > before[p] for p in home)
			and osm.get_property("tiles-queued") == len(home)))
		self.assertFalse(layer.busy)
		self.assertEqual(osm.get_property("tiles-queued"), len(home))

		osm.set_center(50.0, 90.0)
		osm.map_redraw()
		osm.set_center(50.0, 13.0)
		osm.map_redraw()
		layer.busy = True
		GLib.idle_add(lambda: setattr(layer, "busy", False) or False)
		osm.download_cancel_all()
		self.assertTrue(self._pump_until(lambda: osm.get_property("tiles-queued") == 0))
		self._pump(0.2)
		self.assertEqual(osm.get_property("tiles-queued"), 0)

		before = dict((p, requested.count(p)) for p in home)
		osm.map_redraw()
		self.assertTrue(self._pump_until(
			lambda: all(requested.count(p) > before[p] for p in home)
			and osm.get_property("tiles-queued") == len(home)))

		path = "/4/8/5.png"
		self.assertIn(path, home)
		before = requested.count(path)
		osm.set_center(50.0, 90.0)
		osm.map_redraw()
		point = OsmGpsMap.MapPoint.new_degrees(50.0, 13.0)
		osm.download_maps(point, point, 4, 4)

		def tile_retried():
			# The session opens at most two connections per host. Free the
			# paused responses so the queued explicit retry is not stuck
			# behind unrelated paused tile requests.
			while pending:
				pending.pop().unpause()
			return requested.count(path) > before

		self.assertTrue(self._pump_until(tile_retried))

	def test_90_pan_back_busy_layer_retries_after_unblock(self):
		class PanBusyLayer(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self):
				GObject.GObject.__init__(self)
				self.busy = False
				self.busy_checks = 0
				self.renders = 0

			def do_draw(self, gpsmap, cr):
				pass

			def do_render(self, gpsmap):
				self.renders += 1

			def do_busy(self):
				if self.busy:
					self.busy_checks += 1
				return self.busy

			def do_button_press(self, gpsmap, event):
				return False

		GObject.type_register(PanBusyLayer)
		layer = PanBusyLayer()

		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(1, 0, 0)
		cr.paint()
		buffer = io.BytesIO()
		tile.write_to_png(buffer)

		requested = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			requested.append(message.get_uri().get_path())
			message.set_status(Soup.Status.OK, None)
			message.set_response("image/png", Soup.MemoryUse.COPY,
					     buffer.getvalue())
			message.pause()
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#Z/#X/#Y.png",
				    tile_cache="none://",
				    tile_zoom_offset=1)
		osm.layer_add(layer)
		window = Gtk.OffscreenWindow()
		window.set_default_size(256, 256)
		window.add(osm)
		self.addCleanup(window.destroy)
		window.show_all()

		osm.set_center_and_zoom(50.0, 13.0, 5)
		home = self._visible_tile_paths(osm, 1)
		self.assertTrue(home)
		self.assertTrue(self._pump_until(
			lambda: home <= set(requested)
			and osm.get_property("tiles-queued") == len(home)))
		self._pump(0.2)
		before = dict((p, requested.count(p)) for p in home)

		osm.set_center(50.0, 90.0)
		osm.map_redraw()
		osm.set_center(50.0, 13.0)
		osm.map_redraw()
		self.assertGreater(osm.get_property("tiles-queued"), len(home))

		layer.busy = True
		checks = layer.busy_checks
		self.assertTrue(self._pump_until(
			lambda: osm.get_property("tiles-queued") == 0
			and layer.busy_checks > checks))
		self._pump(0.1)
		self.assertEqual(osm.get_property("tiles-queued"), 0)
		renders = layer.renders

		layer.busy = False
		self.assertTrue(self._pump_until(
			lambda: layer.renders > renders
			and all(requested.count(p) > before[p] for p in home)
			and osm.get_property("tiles-queued") == len(home)))

	def test_90_hidden_busy_layer_stops_retry_and_redraws_on_remap(self):
		class HiddenRetryLayer(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self):
				GObject.GObject.__init__(self)
				self.blocked = True
				self.checks = 0
				self.renders = 0

			def do_draw(self, gpsmap, cr):
				pass

			def do_render(self, gpsmap):
				self.renders += 1

			def do_busy(self):
				self.checks += 1
				return self.blocked

			def do_button_press(self, gpsmap, event):
				return False

		GObject.type_register(HiddenRetryLayer)
		osm = OsmGpsMap.Map(user_agent="test/0.1", repo_uri="none://",
				    tile_cache="none://", auto_download=False)
		layer = HiddenRetryLayer()
		osm.layer_add(layer)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		window.show_all()
		self._pump(0.1)

		osm.map_redraw()
		checks = layer.checks
		self.assertTrue(self._pump_until(
			lambda: layer.checks > checks, timeout=1.5))

		window.hide()
		self.assertTrue(self._pump_until(lambda: not osm.get_mapped()))
		checks = layer.checks
		self._pump(1.1)
		self.assertEqual(layer.checks, checks)

		layer.blocked = False
		self._pump(0.1)
		self.assertEqual(layer.renders, 0)

		window.show_all()
		self.assertTrue(self._pump_until(
			lambda: osm.get_mapped() and layer.renders > 0, timeout=1.0))

	def test_90_explicit_retry_survives_viewport_cancel(self):
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		cache = cache_dir.name
		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(1, 0, 0)
		cr.paint()
		buffer = io.BytesIO()
		tile.write_to_png(buffer)
		png = buffer.getvalue()

		path = "/4/8/5.png"
		requested = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			requested.append(message.get_uri().get_path())
			message.set_status(Soup.Status.OK, None)
			message.set_response("image/png", Soup.MemoryUse.COPY, png)
			# Keep the shared background tile in flight so its entry can
			# be inspected after the viewport moves away.
			if requested[-1] == path:
				message.pause()
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#Z/#X/#Y.png",
				    tile_cache=cache,
				    tile_zoom_offset=1)
		window = Gtk.OffscreenWindow()
		window.set_default_size(256, 256)
		window.add(osm)
		self.addCleanup(window.destroy)
		window.show_all()

		osm.set_center_and_zoom(50.0, 13.0, 5)
		self.assertIn(path, self._visible_tile_paths(osm, 1))
		self.assertTrue(self._pump_until(
			lambda: path in requested
			and osm.get_property("tiles-queued") == 1))
		before = requested.count(path)

		# The viewport cancels the in-flight background tile, then an
		# explicit request finds the cancelled entry and retries it.
		osm.set_center(50.0, 90.0)
		osm.map_redraw()
		point = OsmGpsMap.MapPoint.new_degrees(50.0, 13.0)
		osm.download_maps(point, point, 4, 4)
		osm.set_property("auto-download", False)

		self.assertTrue(self._pump_until(
			lambda: requested.count(path) > before
			and osm.get_property("tiles-queued") <= 1))
		self.assertEqual(osm.get_property("tiles-queued"), 1)

		# A later viewport move must not cancel the explicit retry.
		osm.set_center(50.0, 120.0)
		osm.map_redraw()
		self._pump(0.5)
		self.assertEqual(osm.get_property("tiles-queued"), 1)

	def test_90_cancel_all_then_redraw_requeues_visible_tile(self):
		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(1, 0, 0)
		cr.paint()
		buffer = io.BytesIO()
		tile.write_to_png(buffer)
		png = buffer.getvalue()

		requested = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			requested.append(message.get_uri().get_path())
			message.set_status(Soup.Status.OK, None)
			message.set_response("image/png", Soup.MemoryUse.COPY, png)
			message.pause()
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#Z/#X/#Y.png",
				    tile_cache="none://",
				    auto_download=True)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(256, 256)
		window.add(osm)
		window.show_all()

		path = "/5/16/10.png"
		osm.set_center_and_zoom(50.0, 13.0, 5)
		visible = self._visible_tile_count(osm)
		self.assertIn(path, self._visible_tile_paths(osm))
		self.assertTrue(self._pump_until(
			lambda: path in requested
			and osm.get_property("tiles-queued") == visible,
			timeout=2.0))
		before = requested.count(path)
		self.assertEqual(before, 1)

		osm.download_cancel_all()
		osm.map_redraw()
		self.assertTrue(self._pump_until(
			lambda: requested.count(path) > before
			and osm.get_property("tiles-queued") == visible,
			timeout=2.0))
		self.assertEqual(osm.get_property("tiles-queued"), visible)

		osm.download_cancel_all()
		self.assertTrue(self._pump_until(
			lambda: osm.get_property("tiles-queued") == 0, timeout=2.0))
		self._pump(0.2)
		self.assertEqual(osm.get_property("tiles-queued"), 0)
		self.assertEqual(requested.count(path), before + 1)

	def test_90_cancel_all_clears_explicit_before_future_cancel(self):
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		cache = cache_dir.name
		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(1, 0, 0)
		cr.paint()
		buffer = io.BytesIO()
		tile.write_to_png(buffer)
		png = buffer.getvalue()

		requested = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			requested.append(message.get_uri().get_path())
			message.set_status(Soup.Status.OK, None)
			message.set_response("image/png", Soup.MemoryUse.COPY, png)
			message.pause()
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#Z/#X/#Y.png",
				    tile_cache=cache,
				    tile_zoom_offset=1,
				    auto_download=False)
		window = Gtk.OffscreenWindow()
		window.set_default_size(256, 256)
		window.add(osm)
		self.addCleanup(window.destroy)
		window.show_all()

		osm.set_center_and_zoom(50.0, 13.0, 5)
		home = self._visible_tile_paths(osm, 1)
		self.assertTrue(home)
		path = next(iter(home))
		point = OsmGpsMap.MapPoint.new_degrees(50.0, 13.0)
		osm.download_maps(point, point, 4, 4)
		self.assertEqual(osm.get_property("tiles-queued"), 1)
		self.assertTrue(self._pump_until(
			lambda: requested.count(path) == 1
			and osm.get_property("tiles-queued") == 1, timeout=2.0))

		osm.download_cancel_all()
		osm.set_property("auto-download", True)
		osm.map_redraw()
		self.assertTrue(self._pump_until(
			lambda: requested.count(path) > 1
			and osm.get_property("tiles-queued") == 1, timeout=2.0))

		osm.set_center_and_zoom(50.0, 120.0, 5)
		away = self._visible_tile_paths(osm, 1)
		self.assertEqual(len(away), 1)
		osm.map_redraw()
		self.assertTrue(self._pump_until(
			lambda: osm.get_property("tiles-queued") == len(away)
			and bool(away & set(requested)), timeout=2.0))
		self.assertEqual(osm.get_property("tiles-queued"), len(away))

		away_path = next(iter(away))
		away_point = OsmGpsMap.MapPoint.new_degrees(50.0, 120.0)
		osm.download_maps(away_point, away_point, 4, 4)
		self.assertEqual(osm.get_property("tiles-queued"), 1)
		before = requested.count(away_path)
		osm.download_cancel_all()
		osm.map_redraw()
		osm.download_maps(away_point, away_point, 4, 4)
		self.assertTrue(self._pump_until(
			lambda: requested.count(away_path) > before
			and osm.get_property("tiles-queued") == 1, timeout=2.0))

		osm.set_center_and_zoom(10.0, 10.0, 5)
		third = self._visible_tile_paths(osm, 1)
		self.assertEqual(len(third), 1)
		self.assertFalse(away & third)
		osm.map_redraw()
		self._pump(0.2)
		self.assertEqual(osm.get_property("tiles-queued"), 1 + len(third))

	def test_90_stale_cancel_clears_pending_requeue(self):
		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(1, 0, 0)
		cr.paint()
		buffer = io.BytesIO()
		tile.write_to_png(buffer)
		png = buffer.getvalue()

		requested = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			requested.append(message.get_uri().get_path())
			message.set_status(Soup.Status.OK, None)
			message.set_response("image/png", Soup.MemoryUse.COPY, png)
			message.pause()
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#Z/#X/#Y.png",
				    tile_cache="none://",
				    tile_zoom_offset=1,
				    auto_download=False)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(256, 256)
		window.add(osm)
		window.show_all()

		path = "/4/8/5.png"
		osm.set_center_and_zoom(50.0, 13.0, 5)
		self.assertEqual(self._visible_tile_paths(osm, 1), {path})
		self._pump(0.1)
		self.assertEqual(osm.get_property("tiles-queued"), 0)

		osm.set_property("auto-download", True)
		osm.map_redraw()
		self.assertTrue(self._pump_until(
			lambda: requested.count(path) == 1
			and osm.get_property("tiles-queued") == 1, timeout=2.0))

		osm.download_cancel_all()
		osm.map_redraw()
		self.assertEqual(osm.get_property("tiles-queued"), 1)

		osm.set_center_and_zoom(50.0, 120.0, 5)
		away = self._visible_tile_paths(osm, 1)
		self.assertEqual(away, {"/4/13/5.png"})
		osm.map_redraw()
		self.assertEqual(osm.get_property("tiles-queued"), 2)
		self.assertTrue(self._pump_until(
			lambda: away <= set(requested)
			and osm.get_property("tiles-queued") == len(away),
			timeout=2.0))
		self._pump(0.2)
		self.assertEqual(osm.get_property("tiles-queued"), len(away))
		self.assertEqual(requested.count(path), 1)

	def test_90_random_shard_redraw_reuses_queued_tile(self):
		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(1, 0, 0)
		cr.paint()
		buffer = io.BytesIO()
		tile.write_to_png(buffer)
		png = buffer.getvalue()

		requested = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			requested.append(message.get_uri().get_path())
			message.set_status(Soup.Status.OK, None)
			message.set_response("image/png", Soup.MemoryUse.COPY, png)
			message.pause()
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#R/#Z/#X/#Y.png",
				    tile_cache="none://",
				    tile_zoom_offset=1,
				    auto_download=False)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(256, 256)
		window.add(osm)
		window.show_all()

		osm.set_center_and_zoom(50.0, 13.0, 5)
		self._pump(0.1)
		self.assertEqual(osm.get_property("tiles-queued"), 0)

		osm.set_property("auto-download", True)
		GLib.random_set_seed(1)
		osm.map_redraw()
		GLib.random_set_seed(2)
		osm.map_redraw()
		GLib.random_set_seed(3)
		osm.map_redraw()
		self.assertEqual(osm.get_property("tiles-queued"), 1)
		self.assertTrue(self._pump_until(
			lambda: requested == ["/1/4/8/5.png"], timeout=2.0))

		osm.set_center_and_zoom(50.0, 120.0, 5)
		GLib.random_set_seed(2)
		osm.map_redraw()
		self.assertEqual(osm.get_property("tiles-queued"), 2)
		self.assertTrue(self._pump_until(
			lambda: "/0/4/13/5.png" in requested
			and osm.get_property("tiles-queued") == 1, timeout=2.0))
		self.assertEqual(requested.count("/1/4/8/5.png"), 1)

	def test_90_download_maps_promotes_random_shard_tile(self):
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		cache = cache_dir.name
		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(1, 0, 0)
		cr.paint()
		buffer = io.BytesIO()
		tile.write_to_png(buffer)
		png = buffer.getvalue()

		requested = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			requested.append(message.get_uri().get_path())
			message.set_status(Soup.Status.OK, None)
			message.set_response("image/png", Soup.MemoryUse.COPY, png)
			message.pause()
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#R/#Z/#X/#Y.png",
				    tile_cache=cache,
				    tile_zoom_offset=1,
				    auto_download=False)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(256, 256)
		window.add(osm)
		window.show_all()

		osm.set_center_and_zoom(50.0, 13.0, 5)
		self._pump(0.1)
		self.assertEqual(osm.get_property("tiles-queued"), 0)

		osm.set_property("auto-download", True)
		GLib.random_set_seed(1)
		osm.map_redraw()
		self.assertEqual(osm.get_property("tiles-queued"), 1)
		self.assertTrue(self._pump_until(
			lambda: requested == ["/1/4/8/5.png"], timeout=2.0))

		point = OsmGpsMap.MapPoint.new_degrees(50.0, 13.0)
		GLib.random_set_seed(2)
		osm.download_maps(point, point, 4, 4)
		self.assertEqual(osm.get_property("tiles-queued"), 1)
		self._pump(0.2)
		self.assertEqual(osm.get_property("tiles-queued"), 1)
		self.assertEqual(requested, ["/1/4/8/5.png"])

		GLib.random_set_seed(2)
		osm.set_center_and_zoom(50.0, 120.0, 5)
		osm.map_redraw()
		self._pump(0.2)
		self.assertEqual(osm.get_property("tiles-queued"), 2)
		self.assertEqual(requested.count("/1/4/8/5.png"), 1)

	def test_90_missing_tile_retries_different_random_shard(self):
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		cache = cache_dir.name
		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(1, 0, 0)
		cr.paint()
		buffer = io.BytesIO()
		tile.write_to_png(buffer)
		png = buffer.getvalue()

		requests = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			uri = message.get_uri().to_string()
			requests.append(uri)
			if uri.endswith("/0.png"):
				message.set_status(Soup.Status.NOT_FOUND, None)
			else:
				message.set_status(Soup.Status.OK, None)
				message.set_response("image/png", Soup.MemoryUse.COPY, png)
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#Z/#X/#Y/#R.png",
				    tile_cache=cache,
				    auto_download=False)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(256, 256)
		window.add(osm)
		window.show_all()

		point = OsmGpsMap.MapPoint.new_degrees(50.0, 13.0)
		GLib.random_set_seed(2)
		osm.download_maps(point, point, 4, 4)
		self.assertTrue(self._pump_until(
			lambda: len(requests) == 1
			and osm.get_property("tiles-queued") == 0, timeout=2.0))
		self.assertTrue(requests[0].endswith("/4/8/5/0.png"))

		GLib.random_set_seed(2)
		osm.download_maps(point, point, 4, 4)
		self._pump(0.2)
		self.assertEqual(osm.get_property("tiles-queued"), 0)
		self.assertEqual(len(requests), 1)

		GLib.random_set_seed(1)
		osm.download_maps(point, point, 4, 4)
		self.assertEqual(osm.get_property("tiles-queued"), 1)
		self.assertTrue(self._pump_until(
			lambda: len(requests) == 2
			and osm.get_property("tiles-queued") == 0, timeout=2.0))
		self.assertTrue(requests[1].endswith("/4/8/5/1.png"))

	def test_90_download_maps_disposed_from_notify_stops_cleanly(self):
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		cache = cache_dir.name
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			message.pause()
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#Z/#X/#Y.png",
				    tile_cache=cache,
				    auto_download=False)
		self.addCleanup(osm.run_dispose)
		criticals = []
		def on_critical(_domain, _level, message, _data):
			criticals.append(message)
		for domain in ("GLib", "GLib-GObject", "Gtk", "OsmGpsMap"):
			hid = GLib.log_set_handler(domain, GLib.LogLevelFlags.LEVEL_CRITICAL,
						   on_critical, None)
			self.addCleanup(GLib.log_remove_handler, domain, hid)
		disposed = []
		def on_notify(_map, _pspec):
			if not disposed:
				disposed.append(True)
				osm.run_dispose()
		osm.connect("notify::tiles-queued", on_notify)
		pt1 = OsmGpsMap.MapPoint.new_degrees(60.0, -10.0)
		pt2 = OsmGpsMap.MapPoint.new_degrees(40.0, 60.0)
		osm.download_maps(pt1, pt2, 3, 3)
		self.assertTrue(disposed)
		self.assertEqual(criticals, [])
		self._pump(0.2)
		self.assertEqual(criticals, [])

	def test_90_source_switch_drops_pending_requeue(self):
		from gi.repository import Gio
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		cache = cache_dir.name
		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(1, 0, 0)
		cr.paint()
		buffer = io.BytesIO()
		tile.write_to_png(buffer)
		png = buffer.getvalue()

		old_requests = []
		new_requests = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			if message.get_uri().get_host() == "b.tile.opencyclemap.org":
				new_requests.append(message.get_uri().to_string())
				message.set_status(Soup.Status.NOT_FOUND, None)
				return
			old_requests.append(message.get_uri().get_path())
			message.set_status(Soup.Status.OK, None)
			message.set_response("image/png", Soup.MemoryUse.COPY, png)
			message.pause()
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")
		host, port = base.split("//", 1)[1].rsplit(":", 1)

		proxy = Gio.Settings.new("org.gnome.system.proxy")
		old_mode = proxy.get_string("mode")
		old_ignore = proxy.get_strv("ignore-hosts")
		def restore_proxy():
			proxy.set_string("mode", old_mode)
			proxy.set_strv("ignore-hosts", old_ignore)
		self.addCleanup(restore_proxy)
		proxy.set_string("mode", "manual")
		proxy.set_strv("ignore-hosts", ["127.0.0.1", "localhost"])
		for schema in ("org.gnome.system.proxy.http",
			       "org.gnome.system.proxy.https"):
			sub = Gio.Settings.new(schema)
			sub.set_string("host", host)
			sub.set_int("port", int(port))

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#Z/#X/#Y.png",
				    tile_cache=cache,
				    tile_zoom_offset=1,
				    auto_download=False)
		window = Gtk.OffscreenWindow()
		window.set_default_size(256, 256)
		window.add(osm)
		self.addCleanup(window.destroy)
		window.show_all()

		osm.set_center_and_zoom(50.0, 13.0, 5)
		home = self._visible_tile_paths(osm, 1)
		self.assertTrue(home)
		path = next(iter(home))
		point = OsmGpsMap.MapPoint.new_degrees(50.0, 13.0)
		osm.download_maps(point, point, 4, 4)
		self.assertEqual(osm.get_property("tiles-queued"), 1)
		self.assertTrue(self._pump_until(
			lambda: path in old_requests
			and osm.get_property("tiles-queued") == 1, timeout=2.0))

		osm.download_cancel_all()
		osm.download_maps(point, point, 4, 4)
		prefetch = OsmGpsMap.MapPoint.new_degrees(0.0, 90.0)
		osm.download_maps(prefetch, prefetch, 5, 5)
		self.assertEqual(osm.get_property("tiles-queued"), 2)

		osm.set_property("map-source", OsmGpsMap.MapSource_t.OPENCYCLEMAP)
		self.assertTrue(self._pump_until(
			lambda: osm.get_property("tiles-queued") == 1, timeout=2.0))
		self._pump(0.2)
		self.assertEqual(osm.get_property("tiles-queued"), 1)
		self.assertEqual(new_requests, [])

	def test_90_source_switch_cancels_old_viewport_tiles(self):
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		cache = cache_dir.name
		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(1, 0, 0)
		cr.paint()
		buffer = io.BytesIO()
		tile.write_to_png(buffer)
		png = buffer.getvalue()

		requested = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			requested.append(message.get_uri().get_path())
			message.set_status(Soup.Status.OK, None)
			message.set_response("image/png", Soup.MemoryUse.COPY, png)
			message.pause()
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#R/#Z/#X/#Y.png",
				    tile_cache=cache,
				    auto_download=False)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(256, 256)
		window.add(osm)
		window.show_all()

		osm.set_center_and_zoom(50.0, 13.0, 5)
		visible = self._visible_tile_count(osm)
		self.assertEqual(visible, 4)
		self._pump(0.2)
		self.assertEqual(osm.get_property("tiles-queued"), 0)

		osm.set_property("auto-download", True)
		osm.map_redraw()
		self.assertEqual(osm.get_property("tiles-queued"), visible)
		self.assertTrue(self._pump_until(
			lambda: bool(requested), timeout=2.0))

		point = OsmGpsMap.MapPoint.new_degrees(0.0, 90.0)
		osm.download_maps(point, point, 5, 5)
		self.assertEqual(osm.get_property("tiles-queued"), visible + 1)

		osm.set_property("auto-download", False)
		osm.set_property("map-source", OsmGpsMap.MapSource_t.MAPS_FOR_FREE)
		self.assertTrue(self._pump_until(
			lambda: osm.get_property("tiles-queued") == 1, timeout=2.0))
		self._pump(0.2)
		self.assertEqual(osm.get_property("tiles-queued"), 1)

	def test_missing_tiles_404_is_safe(self):
		requests = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			requests.append(message.get_uri().get_path())
			message.set_status(Soup.Status.NOT_FOUND, None)
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#Z/#X/#Y.png",
				    tile_cache="none://")
		window = Gtk.OffscreenWindow()
		window.set_default_size(256, 256)
		window.add(osm)
		self.addCleanup(window.destroy)
		window.show_all()

		osm.set_center_and_zoom(50.0, 13.0, 5)
		self.assertTrue(self._pump_until(
			lambda: any(p.startswith("/5/") for p in requests)
			and osm.get_property("tiles-queued") == 0))
		self._pump(0.2)
		first = len(requests)

		osm.set_center(50.0, 13.0)
		self._pump(0.5)
		self.assertEqual(len(requests), first)
		self.assertEqual(osm.get_property("tiles-queued"), 0)

	def test_queued_tiles_and_cancel_all_after_dispose(self):
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			message.pause()
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		base = server.get_uris()[0].to_string().rstrip("/")

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=base + "/#Z/#X/#Y.png",
				    tile_cache="none://")
		window = Gtk.OffscreenWindow()
		window.set_default_size(256, 256)
		window.add(osm)
		window.show_all()
		destroyed = False
		try:
			osm.set_center_and_zoom(50.0, 13.0, 5)
			self.assertTrue(self._pump_until(
				lambda: osm.get_property("tiles-queued") > 0))
			window.destroy()
			destroyed = True
			self.assertEqual(osm.get_property("tiles-queued"), 0)
			osm.download_cancel_all()
			self._pump(0.5)
		finally:
			if not destroyed:
				window.destroy()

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
		self.assertAlmostEqual(track.get_length(), 522318.175858659, places=3)
		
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

if __name__ == "__main__":
	unittest.main()
