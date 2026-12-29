#!/usr/bin/env python3
import os
import subprocess
import sys
import tempfile
import unittest
import cairo
import io

os.environ["GSETTINGS_BACKEND"] = "memory"
if os.name == "nt":
	os.environ["GIO_USE_PROXY_RESOLVER"] = "dummy"

import gi
gi.require_version('OsmGpsMap', '1.0')
gi.require_version('Soup', '3.0')
gi.require_foreign('cairo')

from gi.repository import OsmGpsMap
from gi.repository import Gdk, GdkPixbuf, GLib, GObject, Gtk, Soup

class TestDragHandling(unittest.TestCase):
	def setUp(self):
		self.osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
					 repo_uri="none://", tile_cache="none://",
					 auto_download=False, drag_limit=10)
		self.window = Gtk.OffscreenWindow()
		self.addCleanup(self.window.destroy)
		self.window.set_default_size(400, 300)
		self.window.add(self.osm)
		self.osm.set_center_and_zoom(50.0, 13.0, 3)
		self.window.show_all()
		self.flush_idle()

	def flush_idle(self):
		done = []
		GLib.idle_add(done.append, True)
		deadline = GLib.get_monotonic_time() + 2000000
		while not done and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertTrue(done, "idle callbacks did not complete")

	def button(self, press, x, y, osm=None):
		osm = self.osm if osm is None else osm
		type = Gdk.EventType.BUTTON_PRESS if press else Gdk.EventType.BUTTON_RELEASE
		event = Gdk.Event.new(type)
		event.window = osm.get_window()
		event.x, event.y = x, y
		event.button.button = 1
		event.state = Gdk.ModifierType.BUTTON1_MASK
		osm.emit("button-press-event" if press else "button-release-event", event)

	def motion(self, x, y, down=True, osm=None):
		osm = self.osm if osm is None else osm
		event = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
		event.window = osm.get_window()
		event.x, event.y = x, y
		event.state = Gdk.ModifierType.BUTTON1_MASK if down else 0
		osm.emit("motion-notify-event", event)

	def make_map(self, drag_limit=0):
		osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
				     repo_uri="none://", tile_cache="none://",
				     auto_download=False, drag_limit=drag_limit)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		osm.set_center_and_zoom(50.0, 13.0, 3)
		window.show_all()
		self.flush_idle()
		return osm

	def test_drag_redraw_waits_for_hidden_edge(self):
		start_x = self.osm.get_property("map-x")
		self.assertGreater(start_x % 256, 64)
		changes = []
		self.osm.connect("changed", lambda *_: changes.append(True))
		self.button(True, 200, 150)
		self.motion(264, 150)
		self.flush_idle()
		self.assertEqual(self.osm.get_property("map-x"), start_x)
		self.assertEqual(changes, [])

	def test_drag_right_hidden_edge_alignment(self):
		osm = self.make_map()
		map_x = osm.get_property("map-x")
		osm.scroll(112 - map_x % 256, 0)
		self.flush_idle()
		start_x = osm.get_property("map-x")
		self.assertEqual(start_x % 256, 112)
		changes = []
		osm.connect("changed", lambda *_: changes.append(True))
		self.button(True, 300, 150, osm=osm)
		self.motion(299, 150, osm=osm)
		self.flush_idle()
		self.assertEqual(osm.get_property("map-x"), start_x + 1)
		self.assertEqual(changes, [True])
		self.button(False, 299, 150, osm=osm)
		self.flush_idle()
		map_x = osm.get_property("map-x")
		osm.scroll(111 - map_x % 256, 0)
		self.flush_idle()
		start_x = osm.get_property("map-x")
		self.assertEqual(start_x % 256, 111)
		changes.clear()
		self.button(True, 300, 150, osm=osm)
		self.motion(299, 150, osm=osm)
		self.flush_idle()
		self.assertEqual(osm.get_property("map-x"), start_x)
		self.assertEqual(changes, [])
		self.motion(298, 150, osm=osm)
		self.flush_idle()
		self.assertEqual(osm.get_property("map-x"), start_x + 2)
		self.assertEqual(changes, [True])
		self.button(False, 298, 150, osm=osm)

	def test_drag_bottom_hidden_edge_alignment(self):
		osm = self.make_map()
		map_y = osm.get_property("map-y")
		osm.scroll(0, 212 - map_y % 256)
		self.flush_idle()
		start_y = osm.get_property("map-y")
		self.assertEqual(start_y % 256, 212)
		changes = []
		osm.connect("changed", lambda *_: changes.append(True))
		self.button(True, 200, 250, osm=osm)
		self.motion(200, 249, osm=osm)
		self.flush_idle()
		self.assertEqual(osm.get_property("map-y"), start_y + 1)
		self.assertEqual(changes, [True])
		self.button(False, 200, 249, osm=osm)
		self.flush_idle()
		map_y = osm.get_property("map-y")
		osm.scroll(0, 211 - map_y % 256)
		self.flush_idle()
		start_y = osm.get_property("map-y")
		self.assertEqual(start_y % 256, 211)
		changes.clear()
		self.button(True, 200, 250, osm=osm)
		self.motion(200, 249, osm=osm)
		self.flush_idle()
		self.assertEqual(osm.get_property("map-y"), start_y)
		self.assertEqual(changes, [])
		self.motion(200, 248, osm=osm)
		self.flush_idle()
		self.assertEqual(osm.get_property("map-y"), start_y + 2)
		self.assertEqual(changes, [True])
		self.button(False, 200, 248, osm=osm)

	def test_dispose_with_pending_drag_expose_is_silent(self):
		script = """
import gi
gi.require_version('OsmGpsMap', '1.0')
gi.require_foreign('cairo')
from gi.repository import OsmGpsMap, Gdk, GLib, Gtk

osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
		    repo_uri="none://", tile_cache="none://",
		    auto_download=False, drag_limit=0)
window = Gtk.OffscreenWindow()
window.set_default_size(400, 300)
window.add(osm)
osm.set_center_and_zoom(50.0, 13.0, 3)
window.show_all()
done = []
GLib.idle_add(done.append, True)
deadline = GLib.get_monotonic_time() + 1000000
while not done and GLib.get_monotonic_time() < deadline:
	GLib.MainContext.default().iteration(False)
if not done:
	raise SystemExit("initial idle did not drain")
press = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
press.window = osm.get_window()
press.x, press.y = 200, 150
press.button.button = 1
press.state = Gdk.ModifierType.BUTTON1_MASK
osm.emit("button-press-event", press)
motion = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
motion.window = osm.get_window()
motion.x, motion.y = 210, 150
motion.state = Gdk.ModifierType.BUTTON1_MASK
osm.emit("motion-notify-event", motion)
osm.run_dispose()
window.hide()
window.destroy()
while GLib.MainContext.default().iteration(False):
	pass
"""
		env = os.environ.copy()
		env["G_DEBUG"] = "fatal-criticals"
		proc = subprocess.run([sys.executable, "-c", script],
				      capture_output=True, text=True,
				      timeout=10, env=env)
		self.assertEqual(proc.returncode, 0,
				 "stdout:\n%s\nstderr:\n%s" %
				 (proc.stdout, proc.stderr))

	def test_subthreshold_redraw_does_not_fold_drag(self):
		osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
				     repo_uri="none://", tile_cache="none://",
				     auto_download=False, drag_limit=0)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		osm.set_center_and_zoom(50.0, 13.0, 3)
		window.show_all()
		self.flush_idle()
		point = osm.convert_screen_to_geographic(200, 150)
		start_x = osm.get_property("map-x")
		initial = osm.convert_geographic_to_screen(point)
		changes = []
		osm.connect("changed", lambda *_: changes.append(True))
		self.button(True, 200, 150, osm=osm)
		self.motion(202, 150, osm=osm)
		osm.map_redraw_idle()
		self.flush_idle()
		self.assertEqual(osm.get_property("map-x"), start_x)
		self.assertEqual(changes, [])
		self.assertEqual(osm.convert_geographic_to_screen(point),
				 (initial[0] + 2, initial[1]))
		self.button(False, 202, 150, osm=osm)

	def test_drag_threshold_uses_effective_zoom_offset_span(self):
		cases = (
			(0, 3, 1, 256),
			(1, 3, 1, 512),
			(2, 3, 1, 1024),
			(2, 1, 1, 512),
			(2, 0, 0, 256),
		)
		for offset, zoom, min_zoom, span in cases:
			osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
					    repo_uri="none://", tile_cache="none://",
					    auto_download=False, drag_limit=0,
					    tile_zoom_offset=offset,
					    min_zoom=min_zoom)
			window = Gtk.OffscreenWindow()
			self.addCleanup(window.destroy)
			window.set_default_size(span, span)
			window.add(osm)
			osm.set_center_and_zoom(50.0, 13.0, zoom)
			window.show_all()
			self.flush_idle()
			alloc = window.get_allocation()
			self.assertEqual((alloc.width, alloc.height), (span, span))

			def set_origin(tx, ty):
				osm.scroll(tx - osm.get_property("map-x"),
					   ty - osm.get_property("map-y"))
				self.flush_idle()

			def drag_folds(dx, dy, expect_fold):
				before_x = osm.get_property("map-x")
				before_y = osm.get_property("map-y")
				changes = []
				handler = osm.connect(
					"changed", lambda *_: changes.append(True))
				x0 = alloc.width // 2
				y0 = alloc.height // 2
				self.button(True, x0, y0, osm=osm)
				self.motion(x0 + dx, y0 + dy, osm=osm)
				self.flush_idle()
				if expect_fold:
					self.assertTrue(
						changes,
						"no fold offset=%d zoom=%d dx=%d dy=%d" %
						(offset, zoom, dx, dy))
					self.assertEqual(
						osm.get_property("map-x"), before_x - dx)
					self.assertEqual(
						osm.get_property("map-y"), before_y - dy)
				else:
					self.assertEqual(
						changes, [],
						"early fold offset=%d zoom=%d dx=%d dy=%d" %
						(offset, zoom, dx, dy))
					self.assertEqual(
						(osm.get_property("map-x"),
						 osm.get_property("map-y")),
						(before_x, before_y))
				self.button(True, x0, y0, osm=osm)
				self.button(False, x0, y0, osm=osm)
				self.flush_idle()
				osm.disconnect(handler)

			half = span // 2
			for px, py in ((span, span), (-span, -span)):
				for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
					set_origin(px, py)
					drag_folds(dx, dy, True)

			for px, py in ((half, half), (-half, -half)):
				for dx, dy in ((half, 0), (-half, 0),
					       (0, half), (0, -half)):
					set_origin(px, py)
					drag_folds(dx, dy, False)
				for dx, dy in ((half + 1, 0), (-half - 1, 0),
					       (0, half + 1), (0, -half - 1)):
					set_origin(px, py)
					drag_folds(dx, dy, True)

	def test_external_center_and_scroll_during_drag_preserve_offset(self):
		changes = []
		self.osm.connect("changed", lambda *_: changes.append(True))
		start_x = self.osm.get_property("map-x")
		start_y = self.osm.get_property("map-y")
		self.button(True, 200, 150)
		self.motion(220, 150)
		self.assertEqual((self.osm.get_property("map-x"),
				  self.osm.get_property("map-y")),
				 (start_x, start_y))
		self.assertEqual(changes, [])
		self.osm.set_center(40.0, 10.0)
		self.flush_idle()
		center_x = self.osm.get_property("map-x")
		center_y = self.osm.get_property("map-y")
		self.assertEqual(len(changes), 1)
		self.button(False, 220, 150)
		self.flush_idle()
		self.assertEqual(self.osm.get_property("map-x"), center_x - 20)
		self.assertEqual(self.osm.get_property("map-y"), center_y)
		self.assertEqual(len(changes), 2)

		start_x = self.osm.get_property("map-x")
		start_y = self.osm.get_property("map-y")
		self.button(True, 200, 150)
		self.motion(220, 150)
		self.osm.scroll(50, 30)
		self.flush_idle()
		scrolled_x = self.osm.get_property("map-x")
		scrolled_y = self.osm.get_property("map-y")
		self.assertEqual((scrolled_x, scrolled_y),
				 (start_x + 50, start_y + 30))
		self.assertEqual(len(changes), 3)
		self.button(False, 220, 150)
		self.flush_idle()
		self.assertEqual((self.osm.get_property("map-x"),
				  self.osm.get_property("map-y")),
				 (scrolled_x - 20, scrolled_y))
		self.assertEqual(len(changes), 4)

	def test_fresh_press_cancels_stale_map_drag(self):
		point = self.osm.convert_screen_to_geographic(200, 150)
		initial = self.osm.convert_geographic_to_screen(point)
		start_x = self.osm.get_property("map-x")
		changes = []
		self.osm.connect("changed", lambda *_: changes.append(True))
		self.button(True, 200, 150)
		self.motion(220, 150)
		self.assertEqual(self.osm.convert_geographic_to_screen(point),
				 (initial[0] + 20, initial[1]))
		self.button(True, 100, 100)
		self.assertEqual(self.osm.convert_geographic_to_screen(point), initial)
		self.motion(102, 100)
		self.button(False, 102, 100)
		self.flush_idle()
		self.assertEqual(self.osm.get_property("map-x"), start_x)
		self.assertEqual(self.osm.convert_geographic_to_screen(point), initial)
		self.assertEqual(changes, [])

	def test_map_drag_button_loss_cancels_preview(self):
		point = self.osm.convert_screen_to_geographic(200, 150)
		initial = self.osm.convert_geographic_to_screen(point)
		start_x = self.osm.get_property("map-x")
		changes = []
		self.osm.connect("changed", lambda *_: changes.append(True))
		self.button(True, 200, 150)
		self.motion(220, 150)
		self.assertEqual(self.osm.convert_geographic_to_screen(point),
				 (initial[0] + 20, initial[1]))
		self.motion(260, 150, down=False)
		self.flush_idle()
		self.assertEqual(self.osm.get_property("map-x"), start_x)
		self.assertEqual(self.osm.convert_geographic_to_screen(point), initial)
		self.button(True, 200, 150)
		self.motion(205, 150)
		self.button(False, 205, 150)
		self.flush_idle()
		self.assertEqual(self.osm.get_property("map-x"), start_x)
		self.assertEqual(self.osm.convert_geographic_to_screen(point), initial)
		self.assertEqual(changes, [])

	def test_hide_show_cancels_pending_drag_preview(self):
		point = self.osm.convert_screen_to_geographic(200, 150)
		initial = self.osm.convert_geographic_to_screen(point)
		start_x = self.osm.get_property("map-x")
		changes = []
		self.osm.connect("changed", lambda *_: changes.append(True))
		self.button(True, 200, 150)
		self.motion(220, 150)
		self.flush_idle()
		self.assertEqual(self.osm.get_property("map-x"), start_x)
		self.assertEqual(self.osm.convert_geographic_to_screen(point),
				 (initial[0] + 20, initial[1]))
		self.window.hide()
		self.window.show_all()
		self.flush_idle()
		self.assertEqual(self.osm.convert_geographic_to_screen(point), initial)
		self.button(True, 200, 150)
		self.motion(205, 150)
		self.button(False, 205, 150)
		self.flush_idle()
		self.assertEqual(self.osm.get_property("map-x"), start_x)
		self.assertEqual(self.osm.convert_geographic_to_screen(point), initial)
		self.assertEqual(changes, [])

	def test_drag_redraw_retries_after_busy_layer_clears(self):
		class BusyDragLayer(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self):
				GObject.GObject.__init__(self)
				self.blocked = False
				self.checks = 0

			def do_render(self, osm):
				pass

			def do_draw(self, osm, cr):
				pass

			def do_busy(self):
				self.checks += 1
				return self.blocked

			def do_button_press(self, osm, event):
				return False

		GObject.type_register(BusyDragLayer)
		layer = BusyDragLayer()
		self.osm.layer_add(layer)
		self.flush_idle()
		start_x = self.osm.get_property("map-x")
		layer.blocked = True
		checks = layer.checks
		self.button(True, 200, 150)
		self.motion(360, 150)
		self.flush_idle()
		self.assertGreater(layer.checks, checks)
		self.assertEqual(self.osm.get_property("map-x"), start_x)
		layer.blocked = False
		deadline = GLib.get_monotonic_time() + 1500000
		while (self.osm.get_property("map-x") == start_x and
		       GLib.get_monotonic_time() < deadline):
			GLib.MainContext.default().iteration(False)
		self.assertEqual(self.osm.get_property("map-x"), start_x - 160)

	def test_layer_can_remove_itself_during_redraw(self):
		class RemovingLayer(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self, osm, stage):
				GObject.GObject.__init__(self)
				self.osm = osm
				self.stage = stage
				self.armed = False
				self.removed = False

			def remove(self, stage):
				if self.armed and self.stage == stage:
					self.armed = False
					self.removed = self.osm.layer_remove(self)

			def do_render(self, osm):
				self.remove("render")

			def do_draw(self, osm, cr):
				pass

			def do_busy(self):
				self.remove("busy")
				return False

			def do_button_press(self, osm, event):
				return False

		GObject.type_register(RemovingLayer)
		for stage in ("busy", "render"):
			for idle in (False, True):
				with self.subTest(stage=stage, idle=idle):
					layer = RemovingLayer(self.osm, stage)
					self.osm.layer_add(layer)
					self.flush_idle()
					layer.armed = True
					if idle:
						self.osm.map_redraw_idle()
						self.flush_idle()
					else:
						self.osm.map_redraw()
					self.assertTrue(layer.removed)

	def test_release_at_reanchor_clears_preview_offset(self):
		point = self.osm.convert_screen_to_geographic(200, 150)
		changes = []
		self.osm.connect("changed", lambda *_: changes.append(True))
		start_x = self.osm.get_property("map-x")
		self.button(True, 200, 150)
		self.motion(360, 150)
		self.flush_idle()
		self.assertEqual(self.osm.get_property("map-x"), start_x - 160)
		self.assertEqual(len(changes), 1)
		anchored = self.osm.convert_geographic_to_screen(point)
		self.motion(380, 165)
		self.button(False, 360, 150)
		self.flush_idle()
		self.assertEqual(self.osm.convert_geographic_to_screen(point), anchored)
		self.assertEqual(len(changes), 1)

	def test_release_clears_preview_before_changed_signal(self):
		point = self.osm.convert_screen_to_geographic(200, 150)
		self.button(True, 200, 150)
		self.motion(360, 150)
		self.flush_idle()
		self.motion(380, 165)
		preview = self.osm.convert_geographic_to_screen(point)
		changed = []
		self.osm.connect("changed", lambda *_: changed.append(
			self.osm.convert_geographic_to_screen(point)))
		self.button(False, 380, 165)
		self.assertEqual(changed, [preview])
		self.assertEqual(self.osm.convert_geographic_to_screen(point), preview)

	def test_cancelled_drag_does_not_contaminate_next_click(self):
		point = self.osm.convert_screen_to_geographic(200, 150)
		initial = self.osm.convert_geographic_to_screen(point)
		self.button(True, 200, 150)
		self.motion(220, 150)
		self.window.hide()
		self.window.show_all()
		self.motion(220, 150, down=False)
		self.button(True, 200, 150)
		self.motion(205, 150)
		self.button(False, 205, 150)
		self.flush_idle()
		self.assertEqual(self.osm.convert_geographic_to_screen(point), initial)

	def test_destroy_from_release_changed_handler(self):
		self.button(True, 200, 150)
		self.motion(300, 150)
		destroyed = []
		def on_changed(*_):
			destroyed.append(True)
			self.window.destroy()
		self.osm.connect("changed", on_changed)
		self.button(False, 300, 150)
		self.flush_idle()
		self.assertEqual(destroyed, [True])

	def test_destroy_from_drag_changed_handler(self):
		destroyed = []
		def on_changed(*_):
			destroyed.append(True)
			self.window.destroy()
		self.osm.connect("changed", on_changed)
		self.button(True, 200, 150)
		self.motion(360, 150)
		self.flush_idle()
		self.assertEqual(destroyed, [True])

	def test_zoom_while_drag_offset_pending(self):
		changes = []
		self.osm.connect("changed", lambda *_: changes.append(True))
		self.button(True, 200, 150)
		self.motion(220, 165)
		self.osm.set_zoom(4)
		zoom_x = self.osm.get_property("map-x")
		zoom_y = self.osm.get_property("map-y")
		self.flush_idle()
		self.assertEqual(self.osm.get_property("map-x"), zoom_x)
		self.assertEqual(self.osm.get_property("map-y"), zoom_y)
		self.assertEqual(len(changes), 1)
		self.button(False, 220, 165)
		self.flush_idle()
		self.assertEqual(self.osm.get_property("map-x"), zoom_x - 20)
		self.assertEqual(self.osm.get_property("map-y"), zoom_y - 15)
		self.assertEqual(len(changes), 2)

	def test_release_before_zoom_redraw_keeps_new_origin(self):
		self.button(True, 200, 150)
		self.motion(360, 150)
		self.flush_idle()
		self.osm.set_zoom(4)
		zoom_x = self.osm.get_property("map-x")
		zoom_y = self.osm.get_property("map-y")
		self.button(False, 360, 150)
		self.flush_idle()
		self.assertEqual(self.osm.get_property("map-x"), zoom_x)
		self.assertEqual(self.osm.get_property("map-y"), zoom_y)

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
		# Keep visible tiles within libsoup3's default max-conns-per-host (2)
		# so paused requeued tiles cannot starve `path` from reaching the server.
		window.set_default_size(128, 128)
		window.add(osm)
		window.show_all()

		path = "/5/16/10.png"
		osm.set_center_and_zoom(52.48278, 5.625, 5)
		visible = self._visible_tile_count(osm)
		self.assertEqual(visible, 1)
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
		test_window = Gtk.OffscreenWindow()
		self.addCleanup(test_window.destroy)
		test_window.set_default_size(640, 480)
		test_window.add(self.osm)
		test_window.show_all()
		self._pump(0.1)

		min_z = self.osm.get_property("min-zoom")
		max_z = self.osm.get_property("max-zoom")
		self.osm.set_zoom(min_z - 5)
		self.assertEqual(self.osm.get_property("zoom"), min_z)
		self.osm.zoom_out()
		self.assertEqual(self.osm.get_property("zoom"), min_z)
		self.osm.set_zoom(max_z + 5)
		self.assertEqual(self.osm.get_property("zoom"), max_z)
		self.osm.zoom_in()
		self.assertEqual(self.osm.get_property("zoom"), max_z)

		self.osm.set_zoom(self.zoom)
		self.assertEqual(self.osm.get_property('zoom'), self.zoom)
		self.osm.zoom_in()
		self.assertEqual(self.osm.get_property('zoom'), self.zoom+1)
		self.osm.zoom_out()
		self.assertEqual(self.osm.get_property('zoom'), self.zoom)

		self.osm.set_center_and_zoom(self.lat, self.lon, self.zoom)
		self.assertAlmostEqual(self.osm.get_property("latitude"), self.lat, places=3)
		self.assertAlmostEqual(self.osm.get_property("longitude"), self.lon, places=3)
		cx, cy = self.osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(self.lat, self.lon))
		alloc = self.osm.get_allocation()
		self.assertAlmostEqual(cx, alloc.width / 2, delta=2)
		self.assertAlmostEqual(cy, alloc.height / 2, delta=2)

		self.lat += 1
		self.lon += 1
		self.osm.set_center(self.lat, self.lon)
		self.assertAlmostEqual(self.osm.get_property("latitude"), self.lat, places=3)
		self.assertAlmostEqual(self.osm.get_property("longitude"), self.lon, places=3)

		self.osm.set_property("map-source", OsmGpsMap.MapSource_t.OPENCYCLEMAP)
		self.assertEqual(self.osm.get_property("map-source"), OsmGpsMap.MapSource_t.OPENCYCLEMAP)
		self.assertEqual(self.osm.get_property("repo-uri"), "http://b.tile.opencyclemap.org/cycle/#Z/#X/#Y.png")
		self.assertEqual(self.osm.get_property("max-zoom"), 18)
		self.osm.set_property("map-source", OsmGpsMap.MapSource_t.OPENSTREETMAP)
		self.assertEqual(self.osm.get_property("map-source"), OsmGpsMap.MapSource_t.OPENSTREETMAP)
		self.assertEqual(self.osm.get_property("repo-uri"), "https://tile.openstreetmap.org/#Z/#X/#Y.png")
		self.assertEqual(self.osm.get_property("max-zoom"), 19)

		self.osm.set_property("auto-center", False)
		self.assertFalse(self.osm.get_property("auto-center"))
		self.osm.gps_add(0.0, 0.0, heading=OsmGpsMap.MAP_INVALID)
		self.assertAlmostEqual(self.osm.get_property("latitude"), self.lat, places=2)
		self.assertAlmostEqual(self.osm.get_property("longitude"), self.lon, places=2)

		self.osm.set_property("auto-center", True)
		self.assertTrue(self.osm.get_property("auto-center"))
		self.osm.gps_add(10.0, 20.0, heading=OsmGpsMap.MAP_INVALID)
		self.assertAlmostEqual(self.osm.get_property("latitude"), 10.0, delta=0.1)
		self.assertAlmostEqual(self.osm.get_property("longitude"), 20.0, delta=0.1)

		self.osm.set_property("user-agent", "test/0.2")
		self.assertEqual(self.osm.get_property("user-agent"), "test/0.2")
		self.osm.set_property("user-agent", None)
		self.assertIsNone(self.osm.get_property("user-agent"))

		track = self.osm.gps_get_track()
		self.assertEqual(track.n_points(), 2)
		glat, glon = track.get_point(1).get_degrees()
		self.assertAlmostEqual(glat, 10.0, places=3)
		self.assertAlmostEqual(glon, 20.0, places=3)
		self.osm.gps_clear()
		self.assertEqual(self.osm.gps_get_track().n_points(), 0)

	def test_layer(self):
		osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
				    repo_uri="none://", tile_cache="none://",
				    auto_download=False)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		osm.set_center_and_zoom(50.0, 13.0, 5)
		window.show_all()

		def region_has_non_grey(pixbuf, x0, y0, x1, y1):
			for y in range(y0, y1):
				for x in range(x0, x1):
					if any(abs(c - 0xcc) > 8 for c in self._pixel(pixbuf, x, y)):
						return True
			return False

		def region_has_dark(pixbuf, x0, y0, x1, y1):
			for y in range(y0, y1):
				for x in range(x0, x1):
					if all(c < 60 for c in self._pixel(pixbuf, x, y)):
						return True
			return False

		def region_bytes(pixbuf, x0, y0, x1, y1):
			raw = pixbuf.get_pixels()
			stride = pixbuf.get_rowstride()
			ch = pixbuf.get_n_channels()
			return b"".join(raw[y * stride + x0 * ch:y * stride + x1 * ch] for y in range(y0, y1))

		def click_osd(x, y):
			ev = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
			ev.button.button = 1
			ev.button.x = float(x)
			ev.button.y = float(y)
			ev.button.window = osm.get_window()
			osm.emit("button-press-event", ev)
			while Gtk.events_pending():
				Gtk.main_iteration_do(False)

		def capture_osd(redraw=True):
			drawn = [False]
			hid = osm.connect_after("draw", lambda *_a: drawn.__setitem__(0, True))
			try:
				if redraw:
					osm.map_redraw()
				osm.queue_draw()
				ctx = GLib.MainContext.default()
				deadline = GLib.get_monotonic_time() + 1000000
				while not drawn[0] and GLib.get_monotonic_time() < deadline:
					if ctx.pending():
						ctx.iteration(False)
					else:
						GLib.usleep(1000)
				self.assertTrue(drawn[0], "offscreen draw did not complete")
				while ctx.pending():
					ctx.iteration(False)
				return window.get_pixbuf()
			finally:
				osm.disconnect(hid)

		base_pb = capture_osd()
		self.assertIsNotNone(base_pb)
		self.assertFalse(region_has_non_grey(base_pb, 10, 10, 130, 110))

		gtk_warnings = []
		warn_hid = GLib.log_set_handler(
			"Gtk", GLib.LogLevelFlags.LEVEL_WARNING,
			lambda _d, _l, msg, _u: gtk_warnings.append(msg), None)
		self.addCleanup(GLib.log_remove_handler, "Gtk", warn_hid)

		osd = OsmGpsMap.MapOsd(osd_x=10, osd_y=10, dpad_radius=30,
				       show_zoom=True, show_coordinates=True,
				       show_scale=True, show_crosshair=True,
				       show_dpad=True, show_gps_in_dpad=True,
				       show_copyright=True)
		osm.layer_add(osd)
		drawn_pb = capture_osd()
		self.assertEqual(gtk_warnings, [], f"unexpected Gtk warnings: {gtk_warnings}")
		self.assertTrue(region_has_non_grey(drawn_pb, 10, 10, 130, 110), "OSD controls did not render onto map")
		self.assertTrue(region_has_non_grey(drawn_pb, 10, 250, 140, 295), "OSD scale did not render")
		self.assertFalse(region_has_dark(drawn_pb, 140, 275, 260, 295), "NULL source should have no copyright text")

		# Switching map-source re-renders copyright surface cleanly (cairo_surface_destroy, not g_free);
		# check dark text pixels since non-NULL missing-tile background is white (0xff), not grey.
		osm.set_property("map-source", OsmGpsMap.MapSource_t.OPENSTREETMAP)
		osm_pb = capture_osd()
		self.assertEqual(gtk_warnings, [])
		self.assertTrue(region_has_dark(osm_pb, 140, 275, 260, 295), "OSD copyright text did not render for OSM")
		osm.set_property("map-source", OsmGpsMap.MapSource_t.OPENCYCLEMAP)
		cycle_pb = capture_osd()
		self.assertEqual(gtk_warnings, [])
		self.assertTrue(region_has_dark(cycle_pb, 140, 275, 260, 295), "OSD copyright text did not render for OpenCycleMap")
		self.assertNotEqual(
			region_bytes(osm_pb, 140, 275, 260, 295),
			region_bytes(cycle_pb, 140, 275, 260, 295),
			"OSD copyright did not update when switching map-source",
		)
		osm.set_property("map-source", OsmGpsMap.MapSource_t.NULL)
		null_pb = capture_osd()
		self.assertEqual(gtk_warnings, [])
		self.assertFalse(region_has_dark(null_pb, 140, 275, 260, 295), "OSD copyright remained on NULL source")

		# Toggling show-copyright from False -> True before render must not pass NULL surface to Cairo
		osd_late = OsmGpsMap.MapOsd(show_scale=False, show_coordinates=False,
					    show_dpad=False, show_zoom=False,
					    show_crosshair=False, show_copyright=False)
		osm.layer_add(osd_late)
		capture_osd()
		osd_late.set_property("show-copyright", True)
		capture_osd(redraw=False)
		self.assertEqual(gtk_warnings, [])
		self.assertTrue(osm.layer_remove(osd_late))

		# Click D-pad right (x=55, y=40) and down (x=40, y=55): scrolls +5px each
		mx0, my0 = osm.get_property("map-x"), osm.get_property("map-y")
		click_osd(55, 40)
		self.assertEqual(osm.get_property("map-x"), mx0 + 5)
		click_osd(40, 55)
		self.assertEqual(osm.get_property("map-y"), my0 + 5)

		# Click zoom-out (-) at (25, 92) and zoom-in (+) at (55, 92)
		click_osd(25, 92)
		self.assertEqual(osm.get_property("zoom"), 4)
		click_osd(55, 92)
		self.assertEqual(osm.get_property("zoom"), 5)

		# Removing OSD clears its controls and disables its click handler
		self.assertTrue(osm.layer_remove(osd))
		self.assertFalse(osm.layer_remove(osd))
		click_osd(55, 92)
		self.assertEqual(osm.get_property("zoom"), 5)
		cleared_pb = capture_osd()
		self.assertFalse(region_has_non_grey(cleared_pb, 10, 10, 130, 110), "OSD controls remained visible after layer_remove")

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

	def test_drag_requests_tiles_before_release(self):
		# Issue #49: dragging must load newly exposed tiles while the button is
		# still held down, without spamming requests for tiny movements.
		png = io.BytesIO()
		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(0.5, 0.5, 0.5)
		cr.paint()
		tile.write_to_png(png)
		png = png.getvalue()

		requested = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			requested.append(message.get_uri().to_string())
			message.set_status(Soup.Status.OK, None)
			message.set_response("image/png", Soup.MemoryUse.COPY, png)
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		uri = server.get_uris()[0].to_string()

		def pump(seconds):
			deadline = GLib.get_monotonic_time() + int(seconds * 1000000)
			while GLib.get_monotonic_time() < deadline:
				Gtk.main_iteration_do(False)

		def make_map(drag_limit):
			osm = OsmGpsMap.Map(user_agent="test/0.1",
					    repo_uri=uri + "/#Z/#X/#Y.png",
					    tile_cache="none://",
					    drag_limit=drag_limit)
			window = Gtk.OffscreenWindow()
			self.addCleanup(window.destroy)
			window.set_default_size(400, 300)
			window.add(osm)
			self.addCleanup(window.remove, osm)
			osm.set_center_and_zoom(50.0, 13.0, 3)
			window.show_all()
			return osm

		initial_tiles = ("/3/3/2.png", "/3/3/3.png",
				 "/3/4/2.png", "/3/4/3.png",
				 "/3/5/2.png", "/3/5/3.png")

		def settle(osm, base):
			deadline = GLib.get_monotonic_time() + 5000000
			while GLib.get_monotonic_time() < deadline:
				Gtk.main_iteration_do(False)
				seen = requested[base:]
				if (osm.get_property("tiles-queued") == 0 and
				    all(any(u.endswith(t) for u in seen)
					for t in initial_tiles)):
					break
			pump(0.3)
			return len(requested)

		def button_press(osm, x, y):
			ev = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
			ev.window = osm.get_window()
			ev.x = x
			ev.y = y
			ev.button.button = 1
			ev.state = Gdk.ModifierType.BUTTON1_MASK
			ev.send_event = 1
			ev.time = Gtk.get_current_event_time()
			osm.emit("button-press-event", ev)

		def motion(osm, x, y):
			ev = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
			ev.window = osm.get_window()
			ev.x = x
			ev.y = y
			ev.state = Gdk.ModifierType.BUTTON1_MASK
			ev.is_hint = 0
			ev.send_event = 1
			ev.time = Gtk.get_current_event_time()
			osm.emit("motion-notify-event", ev)

		osm = make_map(0)
		base = settle(osm, 0)
		alloc = osm.get_allocation()
		x, y = alloc.width // 2, alloc.height // 2
		button_press(osm, x, y)
		motion(osm, x + 300, y)
		motion(osm, x + 301, y)
		deadline = GLib.get_monotonic_time() + 2000000
		while (not any(u.endswith("/3/2/2.png") for u in requested[base:]) and
		       GLib.get_monotonic_time() < deadline):
			Gtk.main_iteration_do(False)
		self.assertTrue(
			any(u.endswith("/3/2/2.png") for u in requested[base:]),
			"dragging did not request newly exposed tile /3/2/2.png")

		tiny = make_map(0)
		before = len(requested)
		base = settle(tiny, before)
		changes = []
		tiny.connect("changed", lambda *_: changes.append(True))
		alloc = tiny.get_allocation()
		x, y = alloc.width // 2, alloc.height // 2
		button_press(tiny, x, y)
		motion(tiny, x + 1, y)
		motion(tiny, x + 2, y)
		pump(0.8)
		self.assertEqual(requested[base:], [],
				 "tiny drag unexpectedly requested tiles")
		self.assertEqual(changes, [], "tiny drag unexpectedly redrew map")

		edge = make_map(0)
		base = settle(edge, len(requested))
		map_x = edge.get_property("map-x")
		edge.scroll(11 - (map_x % 256), 0)
		pump(0.2)
		base = len(requested)
		alloc = edge.get_allocation()
		x, y = alloc.width // 2, alloc.height // 2
		button_press(edge, x, y)
		motion(edge, x + 20, y)
		deadline = GLib.get_monotonic_time() + 2000000
		while (not any(u.endswith("/3/2/2.png") for u in requested[base:]) and
		       GLib.get_monotonic_time() < deadline):
			Gtk.main_iteration_do(False)
		self.assertTrue(
			any(u.endswith("/3/2/2.png") for u in requested[base:]),
			"drag past 11px hidden edge did not request /3/2/2.png")

	def test_drag_tile_requests_follow_effective_span(self):
		png = io.BytesIO()
		tile = cairo.ImageSurface(cairo.FORMAT_RGB24, 256, 256)
		cr = cairo.Context(tile)
		cr.set_source_rgb(0.5, 0.5, 0.5)
		cr.paint()
		tile.write_to_png(png)
		png = png.getvalue()

		requested = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			requested.append(message.get_uri().get_path())
			message.set_status(Soup.Status.OK, None)
			message.set_response("image/png", Soup.MemoryUse.COPY, png)
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		uri = server.get_uris()[0].to_string().rstrip("/")

		def make_map(offset):
			osm = OsmGpsMap.Map(user_agent="test/0.1",
					    repo_uri=uri + "/#Z/#X/#Y.png",
					    tile_cache="none://", drag_limit=0,
					    tile_zoom_offset=offset)
			window = Gtk.OffscreenWindow()
			self.addCleanup(window.destroy)
			window.set_default_size(256, 256)
			window.add(osm)
			self.addCleanup(window.remove, osm)
			osm.set_center_and_zoom(50.0, 13.0, 3)
			window.show_all()
			return osm

		def button_press(osm, x, y):
			ev = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
			ev.window = osm.get_window()
			ev.x = x
			ev.y = y
			ev.button.button = 1
			ev.state = Gdk.ModifierType.BUTTON1_MASK
			osm.emit("button-press-event", ev)

		def motion(osm, x, y):
			ev = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
			ev.window = osm.get_window()
			ev.x = x
			ev.y = y
			ev.state = Gdk.ModifierType.BUTTON1_MASK
			osm.emit("motion-notify-event", ev)

		for offset, target, below, above in (
			(1, 768, 256, 257),
			(2, 1536, 512, 513),
			(1, 512, 0, 1),
		):
			osm = make_map(offset)
			self._pump(0.2)
			osm.scroll(target - osm.get_property("map-x"),
				   target - osm.get_property("map-y"))
			initial = self._visible_tile_paths(osm, offset)
			self.assertTrue(self._pump_until(
				lambda: initial <= set(requested) and
				osm.get_property("tiles-queued") == 0))
			self._pump(0.2)
			base = len(requested)
			changes = []
			osm.connect("changed", lambda *_: changes.append(True))
			x, y = 128, 128
			button_press(osm, x, y)
			motion(osm, x + below, y)
			self._pump(0.2)
			self.assertEqual(osm.get_property("map-x"), target)
			self.assertEqual(changes, [])
			self.assertEqual(requested[base:], [])
			button_press(osm, x, y)
			motion(osm, x + above, y)
			self.assertTrue(self._pump_until(
				lambda: osm.get_property("map-x") == target - above))
			after = self._visible_tile_paths(osm, offset)
			new_paths = after - initial
			self.assertTrue(new_paths)
			self.assertTrue(self._pump_until(
				lambda: new_paths <= set(requested[base:])))
			self.assertTrue(changes)

	def test_image_formats_render(self):
		# Issue #14: verify real on-disk images (PNG, JPEG, ICO, BMP) load,
		# render over map tiles with proper alpha compositing, and clear on remove.
		readable = {fmt.get_name() for fmt in GdkPixbuf.Pixbuf.get_formats()}
		for fmt in ("png", "jpeg", "ico", "bmp"):
			self.assertIn(fmt, readable)

		examples_dir = os.path.join(
			os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
			"examples",
		)
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    tile_cache=self._red_tile_cache(),
				    auto_download=False)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(320, 240)
		window.add(osm)
		self.addCleanup(window.remove, osm)
		osm.set_center_and_zoom(0.0, 0.0, 1)
		window.show_all()

		def is_red(rgb):
			return rgb is not None and rgb[0] > 200 and rgb[1] < 50 and rgb[2] < 50

		def is_yellow(rgb):
			return rgb is not None and rgb[0] > 200 and rgb[1] > 200 and rgb[2] < 150

		def is_white(rgb):
			return rgb is not None and rgb[0] > 200 and rgb[1] > 200 and rgb[2] > 200

		def is_blended_edge(rgb):
			# RGBA (199,198,36,131) over red (255,0,0) blends to ~(226,102,18).
			return rgb is not None and rgb[0] > 190 and 60 <= rgb[1] <= 145 and rgb[2] < 50

		def sample_pixels(pred):
			deadline = GLib.get_monotonic_time() + 1000000
			samples = None
			while GLib.get_monotonic_time() < deadline:
				Gtk.main_iteration_do(False)
				pixbuf = window.get_pixbuf()
				if pixbuf is None or pixbuf.get_width() < 320 or pixbuf.get_height() < 240:
					continue
				pt = OsmGpsMap.MapPoint.new_degrees(0.0, 0.0)
				sx, sy = osm.convert_geographic_to_screen(pt)
				if not (24 <= sx < pixbuf.get_width() - 24 and 24 <= sy < pixbuf.get_height() - 24):
					continue
				# 24x24 poi.* centered at (sx, sy):
				# (0,0) -> image (12,12) yellow center,
				# (-10,-10) -> image (2,2) transparent in png/ico, white in jpg/bmp,
				# (-8,-4) -> image (4,8) partial alpha (131, ICO AND-bit 0) in png/ico,
				# (+20,0) -> outside the marker.
				samples = (
					self._pixel(pixbuf, int(sx), int(sy)),
					self._pixel(pixbuf, int(sx - 10), int(sy - 10)),
					self._pixel(pixbuf, int(sx - 8), int(sy - 4)),
					self._pixel(pixbuf, int(sx + 20), int(sy)),
				)
				if pred(*samples):
					break
			return samples

		baseline = sample_pixels(lambda c, k, e, o: is_red(c) and is_red(k) and is_red(o))
		self.assertIsNotNone(baseline)
		self.assertTrue(is_red(baseline[0]), f"expected red baseline center, got {baseline}")
		self.assertTrue(is_red(baseline[1]), f"expected red baseline corner, got {baseline}")
		self.assertTrue(is_red(baseline[3]), f"expected red baseline outside, got {baseline}")

		cases = (
			("poi.png", "png", True),
			("poi.jpg", "jpeg", False),
			("poi.ico", "ico", True),
			("poi.bmp", "bmp", False),
		)
		for filename, fmt, has_alpha in cases:
			with self.subTest(file=filename, fmt=fmt, has_alpha=has_alpha):
				path = os.path.join(examples_dir, filename)
				self.assertTrue(os.path.isfile(path), f"missing example asset: {path}")
				marker = GdkPixbuf.Pixbuf.new_from_file(path)
				self.assertEqual((marker.get_width(), marker.get_height()), (24, 24))
				self.assertEqual(marker.get_has_alpha(), has_alpha)

				im = osm.image_add(0.0, 0.0, marker)
				removed = False
				try:
					drawn = sample_pixels(lambda c, k, e, o: is_yellow(c))
					self.assertIsNotNone(drawn)
					center, corner, edge, outside = drawn
					self.assertTrue(is_yellow(center), f"{filename}: expected yellow center, got {center}")
					if has_alpha:
						self.assertTrue(is_red(corner), f"{filename}: expected red transparent pixel (2,2), got {corner}")
						self.assertTrue(is_blended_edge(edge), f"{filename}: expected alpha-blended pixel (4,8), got {edge}")
					else:
						self.assertTrue(is_white(corner), f"{filename}: expected white opaque pixel (2,2), got {corner}")
					self.assertTrue(is_red(outside), f"{filename}: expected red outside marker, got {outside}")

					self.assertTrue(osm.image_remove(im))
					removed = True
					cleared = sample_pixels(lambda c, k, e, o: is_red(c) and is_red(k))
					self.assertIsNotNone(cleared)
					self.assertTrue(is_red(cleared[0]), f"{filename}: center did not clear after remove, got {cleared[0]}")
					self.assertTrue(is_red(cleared[1]), f"{filename}: pixel (2,2) did not clear after remove, got {cleared[1]}")
				finally:
					if not removed:
						osm.image_remove(im)
						sample_pixels(lambda c, k, e, o: is_red(c) and is_red(k))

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

		expected = [(self.lat + i, self.lon + i) for i in (0, 1, 2, 4)]
		returned_points = track.get_points()
		self.assertEqual(len(returned_points), 4)
		for idx, (exp_lat, exp_lon) in enumerate(expected):
			got_lat, got_lon = track.get_point(idx).get_degrees()
			self.assertAlmostEqual(got_lat, exp_lat, places=3)
			self.assertAlmostEqual(got_lon, exp_lon, places=3)
			ret_lat, ret_lon = returned_points[idx].get_degrees()
			self.assertAlmostEqual(ret_lat, exp_lat, places=3)
			self.assertAlmostEqual(ret_lon, exp_lon, places=3)

		self.assertTrue(self.osm.track_remove(track))
		self.assertFalse(self.osm.track_remove(track))

	def test_insert_point(self):
		# Issue #45: insert_point copies caller's point and preserves order without double-free.
		track = OsmGpsMap.MapTrack()
		p0 = OsmGpsMap.MapPoint.new_degrees(self.lat, self.lon)
		p1 = OsmGpsMap.MapPoint.new_degrees(self.lat + 1.0, self.lon + 2.0)
		track.insert_point(p0, 0)
		track.insert_point(p1, 0)
		self.assertEqual(track.n_points(), 2)
		self.assertAlmostEqual(track.get_point(0).get_degrees()[0], self.lat + 1.0, places=3)
		self.assertAlmostEqual(track.get_point(1).get_degrees()[0], self.lat, places=3)
		track.remove_point(1)
		self.assertEqual(track.n_points(), 1)
		# Caller's boxed point must remain valid and unmodified after track removal.
		self.assertAlmostEqual(p0.get_degrees()[0], self.lat, places=3)
		self.assertAlmostEqual(p0.get_degrees()[1], self.lon, places=3)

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
		import math
		osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
				    repo_uri="none://", tile_cache="none://",
				    auto_download=False)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		osm.set_center_and_zoom(45.0, 15.0, 5)
		window.show_all()
		self._pump(0.1)

		world = float(256 << 5)
		cx_world = world * (15.0 + 180.0) / 360.0
		cy_world = world * (1.0 - math.log(math.tan(math.pi / 4.0 + math.radians(45.0) / 2.0)) / math.pi) / 2.0

		for sx, sy in ((200, 150), (50, 40), (350, 260)):
			pt = osm.convert_screen_to_geographic(sx, sy)
			self.assertEqual(type(pt), OsmGpsMap.MapPoint)
			lat, lon = pt.get_degrees()
			wx = cx_world + (sx - 200)
			wy = cy_world + (sy - 150)
			exp_lon = (wx / world) * 360.0 - 180.0
			exp_lat = math.degrees(2.0 * math.atan(math.exp(math.pi * (1.0 - 2.0 * wy / world))) - math.pi / 2.0)
			self.assertAlmostEqual(lat, exp_lat, delta=0.1)
			self.assertAlmostEqual(lon, exp_lon, delta=0.1)

		# Independent Web Mercator ground resolution oracle: cos(lat) * 2*pi*R_eq / (256 * 2^z).
		exp_scale = math.cos(math.radians(45.0)) * 2.0 * math.pi * 6378137.0 / world
		self.assertAlmostEqual(osm.get_scale(), exp_scale, delta=exp_scale * 0.005)

	def test_zoom_fit_bbox_point(self):
		osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
				    repo_uri="none://", tile_cache="none://",
				    auto_download=False)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		window.show_all()
		self._pump(0.1)

		# Degenerate bbox (one geotag): clamps to max-zoom and centers on point.
		osm.zoom_fit_bbox(self.lat, self.lat, self.lon, self.lon)
		self.assertEqual(osm.get_property("zoom"), osm.get_property("max-zoom"))
		self.assertAlmostEqual(osm.get_property("latitude"), self.lat, delta=0.05)
		self.assertAlmostEqual(osm.get_property("longitude"), self.lon, delta=0.05)

		# Non-degenerate bboxes: both lon-limited (wide) and lat-limited (tall) must fit
		# tightly so both corners are visible and zooming in +1 exceeds the viewport.
		for lat1, lat2, lon1, lon2 in (
			(10.0, 11.0, -40.0, 40.0),
			(-35.0, 35.0, 10.0, 11.0),
		):
			with self.subTest(bbox=(lat1, lat2, lon1, lon2)):
				osm.zoom_fit_bbox(lat1, lat2, lon1, lon2)
				self._pump(0.05)
				z = osm.get_property("zoom")
				self.assertLess(z, osm.get_property("max-zoom"))
				self.assertAlmostEqual(osm.get_property("latitude"), (lat1 + lat2) / 2.0, delta=0.5)
				self.assertAlmostEqual(osm.get_property("longitude"), (lon1 + lon2) / 2.0, delta=0.5)
				x1, y1 = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(lat1, lon1))
				x2, y2 = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(lat2, lon2))
				self.assertTrue(0 <= x1 <= 400 and 0 <= x2 <= 400, (x1, x2))
				self.assertTrue(0 <= y1 <= 300 and 0 <= y2 <= 300, (y1, y2))
				osm.set_zoom(z + 1)
				nx1, ny1 = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(lat1, lon1))
				nx2, ny2 = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(lat2, lon2))
				self.assertTrue(abs(nx2 - nx1) > 400 or abs(ny2 - ny1) > 300)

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

	def _tile_server(self):
		requests = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			requests.append(message.get_uri().to_string())
			message.set_status(200, "OK")
			message.set_response("image/png", Soup.MemoryUse.COPY, b"")
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		return server, requests

	def _drain_tiles(self, osm):
		deadline = GLib.get_monotonic_time() + 10000000
		while osm.get_property("tiles-queued") and GLib.get_monotonic_time() < deadline:
			Gtk.main_iteration_do(False)
		self.assertEqual(osm.get_property("tiles-queued"), 0)

	def test_download_maps_cache_disabled_queues_nothing(self):
		# Issue #2: redraw=False prefetched tiles are only useful on disk.
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri="http://127.0.0.1:9/#Z/#X/#Y.png",
				    tile_cache="none://",
				    auto_download=False)
		pt1 = OsmGpsMap.MapPoint.new_degrees(50.0, 13.0)
		pt2 = OsmGpsMap.MapPoint.new_degrees(50.1, 13.1)
		osm.download_maps(pt1, pt2, 10, 10)
		self.assertEqual(osm.get_property("tiles-queued"), 0)

	def test_download_maps_world_bbox_is_capped(self):
		# Whole world at z18-19 must abort without 32-bit overflow or a hang.
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri="http://127.0.0.1:9/#Z/#X/#Y.png",
				    tile_cache=cache_dir.name,
				    auto_download=False)
		pt1 = OsmGpsMap.MapPoint.new_degrees(85.0, -180.0)
		pt2 = OsmGpsMap.MapPoint.new_degrees(-85.0, 180.0)
		osm.download_maps(pt1, pt2, 18, 19)
		self.assertEqual(osm.get_property("tiles-queued"), 0)

	def test_download_maps_single_row_over_cap_is_capped(self):
		# One-tile-high strip: the old (x2-x1)*(y2-y1) zero-area bypass.
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri="http://127.0.0.1:9/#Z/#X/#Y.png",
				    tile_cache=cache_dir.name,
				    auto_download=False)
		pt1 = OsmGpsMap.MapPoint.new_degrees(0.0001, -180.0)
		pt2 = OsmGpsMap.MapPoint.new_degrees(0.0001, 180.0)
		osm.download_maps(pt1, pt2, 14, 14)
		self.assertEqual(osm.get_property("tiles-queued"), 0)

	def test_download_maps_invalid_and_boundary_coords(self):
		# NaN is ignored; a bbox at +180 deg clamps to the last tile column.
		server, requests = self._tile_server()
		uri = server.get_uris()[0].to_string()
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=uri + "#Z/#X/#Y.png",
				    tile_cache=cache_dir.name,
				    auto_download=False)
		nan_pt = OsmGpsMap.MapPoint.new_degrees(float("nan"), 0.0)
		valid_pt = OsmGpsMap.MapPoint.new_degrees(0.0, 0.0)
		osm.download_maps(nan_pt, valid_pt, 2, 2)
		self.assertEqual(osm.get_property("tiles-queued"), 0)
		pt1 = OsmGpsMap.MapPoint.new_degrees(0.0, 180.0)
		pt2 = OsmGpsMap.MapPoint.new_degrees(0.001, 180.0)
		osm.download_maps(pt1, pt2, 2, 2)
		self.assertEqual(osm.get_property("tiles-queued"), 2)
		self._drain_tiles(osm)
		self.assertEqual(set(requests), {uri + "2/3/1.png", uri + "2/3/2.png"})

	def test_download_maps_includes_subpixel_boundary_tiles(self):
		server, requests = self._tile_server()
		uri = server.get_uris()[0].to_string()
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=uri + "#Z/#X/#Y.png",
				    tile_cache=cache_dir.name,
				    auto_download=False)
		pt = OsmGpsMap.MapPoint.new_degrees(0.001, -0.001)
		osm.download_maps(pt, pt, 2, 2)
		self.assertEqual(osm.get_property("tiles-queued"), 4)
		self._drain_tiles(osm)
		self.assertEqual(set(requests), {
			uri + "2/1/1.png",
			uri + "2/1/2.png",
			uri + "2/2/1.png",
			uri + "2/2/2.png",
		})

	def test_download_maps_exact_axis_limit_at_tile_boundaries(self):
		server, requests = self._tile_server()
		uri = server.get_uris()[0].to_string()
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		for x in range(1, 127):
			folder = os.path.join(cache_dir.name, "8", str(x))
			os.makedirs(folder, exist_ok=True)
			open(os.path.join(folder, "127.png"), "wb").close()
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=uri + "#Z/#X/#Y.png",
				    tile_cache=cache_dir.name,
				    auto_download=False)
		# Union of renderer [1..128] and geo [0..127] is 129 columns (> 128):
		# abort instead of silently omitting a renderer-required boundary tile.
		osm.download_maps(OsmGpsMap.MapPoint.new_degrees(1.0, -178.594),
				  OsmGpsMap.MapPoint.new_degrees(1.0, -0.001), 8, 8)
		self.assertEqual(osm.get_property("tiles-queued"), 0)
		# Exact 128-column bbox [0..127] queues the uncached endpoints.
		osm.download_maps(OsmGpsMap.MapPoint.new_degrees(1.0, -179.9),
				  OsmGpsMap.MapPoint.new_degrees(1.0, -0.5), 8, 8)
		self.assertEqual(osm.get_property("tiles-queued"), 2)
		self._drain_tiles(osm)
		self.assertEqual(set(requests), {uri + "8/0/127.png", uri + "8/127/127.png"})

	def test_download_maps_swapped_corners(self):
		# pt1/pt2 in reverse order must still fetch the normalized bbox.
		server, requests = self._tile_server()
		uri = server.get_uris()[0].to_string()
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=uri + "#Z/#X/#Y.png",
				    tile_cache=cache_dir.name,
				    auto_download=False)
		pt1 = OsmGpsMap.MapPoint.new_degrees(50.01, 13.01)
		pt2 = OsmGpsMap.MapPoint.new_degrees(50.0, 13.0)
		osm.download_maps(pt1, pt2, 10, 10)
		self.assertEqual(osm.get_property("tiles-queued"), 2)
		self._drain_tiles(osm)
		self.assertEqual(set(requests), {
			uri + "10/548/347.png",
			uri + "10/549/347.png",
		})

	def test_download_maps_reversed_zoom_range(self):
		# zoom_start > zoom_end must be normalized, not skipped.
		server, requests = self._tile_server()
		uri = server.get_uris()[0].to_string()
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=uri + "#Z/#X/#Y.png",
				    tile_cache=cache_dir.name,
				    auto_download=False)
		pt1 = OsmGpsMap.MapPoint.new_degrees(50.0, 13.0)
		pt2 = OsmGpsMap.MapPoint.new_degrees(50.01, 13.01)
		osm.download_maps(pt1, pt2, 11, 10)
		self.assertEqual(osm.get_property("tiles-queued"), 4)
		self._drain_tiles(osm)
		self.assertEqual(set(requests), {
			uri + "10/548/347.png",
			uri + "10/549/347.png",
			uri + "11/1097/694.png",
			uri + "11/1098/694.png",
		})

	def test_download_maps_inverted_source_zoom_bounds(self):
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri="http://127.0.0.1:9/#Z/#X/#Y.png",
				    tile_cache=cache_dir.name,
				    auto_download=False,
				    min_zoom=15, max_zoom=5)
		pt = OsmGpsMap.MapPoint.new_degrees(1.0, 1.0)
		osm.download_maps(pt, pt, 2, 2)
		queued = osm.get_property("tiles-queued")
		osm.download_cancel_all()
		self._drain_tiles(osm)
		self.assertEqual(queued, 0)

	def test_download_maps_cached_tiles_do_not_use_queue_cap(self):
		# 2500 cached tiles at z10 must not stop the z11 bbox: only tiles
		# actually queued count against MAX_DOWNLOAD_TILES.
		server, requests = self._tile_server()
		uri = server.get_uris()[0].to_string()
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		for zoom, xmax, ymax in ((10, 50, 50), (11, 100, 100)):
			for x in range(xmax):
				folder = os.path.join(cache_dir.name, str(zoom), str(x))
				os.makedirs(folder, exist_ok=True)
				for y in range(ymax):
					if zoom == 11 and x == 99 and y == 99:
						continue
					open(os.path.join(folder, "%d.png" % y), "wb").close()
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=uri + "#Z/#X/#Y.png",
				    tile_cache=cache_dir.name,
				    auto_download=False)
		pt1 = OsmGpsMap.MapPoint.new_degrees(85.0511, -180.0)
		pt2 = OsmGpsMap.MapPoint.new_degrees(83.29, -162.43)
		osm.download_maps(pt1, pt2, 10, 11)
		self.assertEqual(osm.get_property("tiles-queued"), 1)
		self._drain_tiles(osm)
		self.assertEqual(set(requests), {uri + "11/99/99.png"})

	def test_download_maps_null_source_and_runtime_disabled_cache(self):
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		pt1 = OsmGpsMap.MapPoint.new_degrees(50.0, 13.0)
		pt2 = OsmGpsMap.MapPoint.new_degrees(50.1, 13.1)

		def capture_warnings(fn):
			warnings = []
			handler = GLib.log_set_handler(
				"OsmGpsMap", GLib.LogLevelFlags.LEVEL_WARNING,
				lambda _d, _l, msg, _u: warnings.append(msg), None)
			try:
				fn()
			finally:
				GLib.log_remove_handler("OsmGpsMap", handler)
			return warnings

		for props in (dict(map_source=OsmGpsMap.MapSource_t.NULL, tile_cache=cache_dir.name),
			      dict(repo_uri="none://", tile_cache=cache_dir.name)):
			osm = OsmGpsMap.Map(user_agent="test/0.1", auto_download=False, **props)
			self.addCleanup(osm.destroy)
			warnings = capture_warnings(lambda: osm.download_maps(pt1, pt2, 10, 10))
			self.assertEqual(osm.get_property("tiles-queued"), 0)
			self.assertTrue(any("needs a tile source" in w for w in warnings))

		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri="http://127.0.0.1:9/#Z/#X/#Y.png",
				    tile_cache=cache_dir.name, auto_download=False)
		self.addCleanup(osm.destroy)
		for bad_cache in ("none://", ""):
			osm.set_property("tile-cache", bad_cache)
			warnings = capture_warnings(lambda: osm.download_maps(pt1, pt2, 10, 10))
			self.assertEqual(osm.get_property("tiles-queued"), 0)
			self.assertTrue(any("needs an on-disk tile cache" in w for w in warnings))

	def test_download_maps_clamps_to_source_zoom_bounds(self):
		server, requests = self._tile_server()
		uri = server.get_uris()[0].to_string()
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=uri + "#Z/#X/#Y.png",
				    tile_cache=cache_dir.name,
				    auto_download=False,
				    min_zoom=4, max_zoom=5)
		pt = OsmGpsMap.MapPoint.new_degrees(50.0, 13.0)
		osm.download_maps(pt, pt, 1, 10)
		self._drain_tiles(osm)
		zooms = {int(r[len(uri):].split("/")[0]) for r in requests}
		self.assertEqual(zooms, {4, 5})

	def test_download_maps_stops_if_disposed_in_notify(self):
		server, requests = self._tile_server()
		uri = server.get_uris()[0].to_string()
		cache_dir = tempfile.TemporaryDirectory(prefix="osm-gps-map-tiles-")
		self.addCleanup(cache_dir.cleanup)
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=uri + "#Z/#X/#Y.png",
				    tile_cache=cache_dir.name,
				    auto_download=False)
		disposed = []
		def on_queued(widget, _pspec):
			if not disposed:
				disposed.append(True)
				widget.destroy()
		osm.connect("notify::tiles-queued", on_queued)
		pt1 = OsmGpsMap.MapPoint.new_degrees(50.0, 13.0)
		pt2 = OsmGpsMap.MapPoint.new_degrees(50.5, 13.5)
		osm.download_maps(pt1, pt2, 10, 10)
		self.assertEqual(len(disposed), 1)
		deadline = GLib.get_monotonic_time() + 200000
		while GLib.get_monotonic_time() < deadline:
			Gtk.main_iteration_do(False)
		self.assertLessEqual(len(requests), 1)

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
		cases = (
			dict(repo_uri="none://"),
			dict(repo_uri=None),
			dict(map_source=OsmGpsMap.MapSource_t.NULL),
		)
		for extra in cases:
			with self.subTest(**extra):
				props = dict(user_agent="test/0.1", tile_cache="none://",
					     auto_download=False)
				props.update(extra)
				osm = OsmGpsMap.Map(**props)
				self.assertEqual(osm.get_property("repo-uri"), "none://")
				self.assertEqual(osm.get_property("map-source"),
						 OsmGpsMap.MapSource_t.NULL)
				pixbuf = self._render_offscreen(osm, 400, 300)
				self.assertIsNotNone(pixbuf)
				for channel in self._pixel(pixbuf, 200, 150):
					self.assertAlmostEqual(channel, 0xcc, delta=8)

	def test_switch_to_null_source_resets_metadata(self):
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    map_source=OsmGpsMap.MapSource_t.MAPS_FOR_FREE,
				    tile_cache="none://", auto_download=False)
		self.addCleanup(osm.destroy)
		self.assertEqual(osm.get_property("max-zoom"), 11)
		self.assertEqual(osm.get_property("image-format"), "jpg")
		osm.set_property("map-source", OsmGpsMap.MapSource_t.NULL)
		self.assertEqual(osm.get_property("repo-uri"), "none://")
		self.assertEqual(osm.get_property("max-zoom"), 18)
		self.assertEqual(osm.get_property("min-zoom"), 1)
		self.assertEqual(osm.get_property("image-format"), "png")

		default_osm = OsmGpsMap.Map(user_agent="test/0.1",
					    tile_cache="none://", auto_download=False)
		self.addCleanup(default_osm.destroy)
		default_osm.set_property("map-source", OsmGpsMap.MapSource_t.NULL)
		self.assertEqual(default_osm.get_property("repo-uri"), "none://")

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

	def test_corrupt_memory_tile_does_not_critical(self):
		requests = []
		server = Soup.Server()
		def serve(_server, message, _path, _query):
			requests.append(message.get_uri().to_string())
			message.set_status(200, "OK")
			message.set_response("image/png", Soup.MemoryUse.COPY, b"not-a-png")
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		uri = server.get_uris()[0].to_string()
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=uri + "#Z/#X/#Y.png",
				    tile_cache="none://")
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(256, 256)
		window.add(osm)
		window.show_all()
		deadline = GLib.get_monotonic_time() + 2000000
		while (not requests or osm.get_property("tiles-queued")) and GLib.get_monotonic_time() < deadline:
			Gtk.main_iteration_do(False)
		self.assertTrue(requests)
		self.assertEqual(osm.get_property("tiles-queued"), 0)
		count = len(requests)
		osm.map_redraw()
		deadline = GLib.get_monotonic_time() + 200000
		while GLib.get_monotonic_time() < deadline:
			Gtk.main_iteration_do(False)
		self.assertEqual(len(requests), count)
		self.assertEqual(osm.get_property("tiles-queued"), 0)

	def test_track_and_polygon_signals_disconnect_on_remove_and_dispose(self):
		import gc
		pt = OsmGpsMap.MapPoint.new_degrees(10.0, 20.0)
		point_added_id = GObject.signal_lookup("point-added", OsmGpsMap.MapTrack.__gtype__)
		notify_id = GObject.signal_lookup("notify", OsmGpsMap.MapTrack.__gtype__)

		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		track = OsmGpsMap.MapTrack()
		poly = OsmGpsMap.MapPolygon.new()
		poly_track = poly.get_track()
		old_gps = osm.gps_get_track()

		osm.track_add(track)
		osm.polygon_add(poly)
		self.assertTrue(GObject.signal_has_handler_pending(track, point_added_id, 0, True))
		self.assertTrue(GObject.signal_has_handler_pending(poly_track, point_added_id, 0, True))
		self.assertTrue(GObject.signal_has_handler_pending(old_gps, point_added_id, 0, True))

		self.assertTrue(osm.track_remove(track))
		self.assertTrue(osm.polygon_remove(poly))
		osm.gps_clear()
		self.assertFalse(GObject.signal_has_handler_pending(track, point_added_id, 0, True))
		self.assertFalse(GObject.signal_has_handler_pending(track, notify_id, 0, True))
		self.assertFalse(GObject.signal_has_handler_pending(poly_track, point_added_id, 0, True))
		self.assertFalse(GObject.signal_has_handler_pending(poly_track, notify_id, 0, True))
		self.assertFalse(GObject.signal_has_handler_pending(old_gps, point_added_id, 0, True))

		osm.track_add(track)
		osm.polygon_add(poly)
		cur_gps = osm.gps_get_track()
		osm.destroy()
		del osm
		gc.collect()

		for obj in (track, poly_track, cur_gps):
			self.assertFalse(GObject.signal_has_handler_pending(obj, point_added_id, 0, True))
			self.assertFalse(GObject.signal_has_handler_pending(obj, notify_id, 0, True))
			obj.add_point(pt)
			obj.set_property("visible", False)

	def test_zoom19_tile_origin_avoids_float_rounding(self):
		# Regression for #101/#115: map-x=72835327 (mod 256 == 255) at zoom 19
		# rounds up to 284513 under floorf((float)map_x / 256), leaving a 1px gap
		# unless integer floor picks tile column 284512.
		requested_x = set()
		server = Soup.Server()
		def serve(_server, message, path, _query):
			parts = path.strip("/").split("/")
			if len(parts) == 3 and parts[0] == "19":
				requested_x.add(int(parts[1]))
			message.set_status(Soup.Status.NOT_FOUND, None)
		server.add_handler(None, serve)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.addCleanup(server.disconnect)
		uri = server.get_uris()[0].to_string()
		osm = OsmGpsMap.Map(user_agent="test/0.1",
				    repo_uri=uri + "#Z/#X/#Y.png",
				    tile_cache="none://",
				    max_zoom=19)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 600)
		window.add(osm)
		window.show_all()
		osm.set_center_and_zoom(0.0, 15.360108333333333, 19)
		deadline = GLib.get_monotonic_time() + 2000000
		while (not requested_x or osm.get_property("tiles-queued")) and GLib.get_monotonic_time() < deadline:
			Gtk.main_iteration_do(False)
		map_x = osm.get_property("map-x")
		self.assertEqual(map_x, 72835327)
		self.assertEqual(map_x % 256, 255)
		self.assertIn(284512, requested_x)
		self.assertEqual(min(requested_x), 284512)

	def test_remove_last_ref_track_and_polygon(self):
		import ctypes
		import shutil
		if os.name == "nt":
			lib = ctypes.CDLL(shutil.which("libosmgpsmap-1.0-1.dll") or "libosmgpsmap-1.0-1.dll")
			gobj = ctypes.CDLL(shutil.which("libgobject-2.0-0.dll") or "libgobject-2.0-0.dll")
		else:
			lib = ctypes.CDLL("libosmgpsmap-1.0.so.1")
			gobj = ctypes.CDLL("libgobject-2.0.so.0")
		lib.osm_gps_map_new.restype = ctypes.c_void_p
		lib.osm_gps_map_track_new.restype = ctypes.c_void_p
		lib.osm_gps_map_polygon_new.restype = ctypes.c_void_p
		lib.osm_gps_map_track_add.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
		lib.osm_gps_map_track_remove.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
		lib.osm_gps_map_track_remove.restype = ctypes.c_int
		lib.osm_gps_map_polygon_add.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
		lib.osm_gps_map_polygon_remove.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
		lib.osm_gps_map_polygon_remove.restype = ctypes.c_int
		gobj.g_object_ref_sink.argtypes = [ctypes.c_void_p]
		gobj.g_object_ref_sink.restype = ctypes.c_void_p
		gobj.g_object_unref.argtypes = [ctypes.c_void_p]
		WEAK_NOTIFY = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p)
		gobj.g_object_weak_ref.argtypes = [ctypes.c_void_p, WEAK_NOTIFY, ctypes.c_void_p]

		map_ptr = gobj.g_object_ref_sink(lib.osm_gps_map_new())
		self.addCleanup(gobj.g_object_unref, map_ptr)

		finalized = []
		cb = WEAK_NOTIFY(lambda _data, ptr: finalized.append(ptr))

		track_ptr = lib.osm_gps_map_track_new()
		gobj.g_object_weak_ref(track_ptr, cb, None)
		lib.osm_gps_map_track_add(map_ptr, track_ptr)
		gobj.g_object_unref(track_ptr)
		self.assertEqual(finalized, [])
		self.assertEqual(lib.osm_gps_map_track_remove(map_ptr, track_ptr), 1)
		self.assertEqual(finalized, [track_ptr])

		poly_ptr = lib.osm_gps_map_polygon_new()
		gobj.g_object_weak_ref(poly_ptr, cb, None)
		lib.osm_gps_map_polygon_add(map_ptr, poly_ptr)
		gobj.g_object_unref(poly_ptr)
		self.assertEqual(finalized, [track_ptr])
		self.assertEqual(lib.osm_gps_map_polygon_remove(map_ptr, poly_ptr), 1)
		self.assertEqual(finalized, [track_ptr, poly_ptr])

	def test_removing_dragged_track_or_polygon_cancels_point_drag(self):
		import gc
		for kind, remove_all in (("track", False), ("track", True),
					 ("polygon", False), ("polygon", True)):
			with self.subTest(kind=kind, remove_all=remove_all):
				osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://",
						    auto_download=False)
				changed = []
				if kind == "track":
					item = OsmGpsMap.MapTrack()
					item.set_property("editable", True)
					item.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 0.0))
					item.connect("point-changed", lambda *_: changed.append(True))
					osm.track_add(item)
				else:
					item = OsmGpsMap.MapPolygon.new()
					item.set_property("editable", True)
					poly_track = item.get_track()
					poly_track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 0.0))
					poly_track.connect("point-changed", lambda *_: changed.append(True))
					osm.polygon_add(item)
					del poly_track

				pixbuf = self._render_offscreen(
					osm, 400, 300,
					setup=lambda: osm.set_center_and_zoom(0.0, 0.0, 3))
				self.assertIsNotNone(pixbuf)
				x, y = osm.convert_geographic_to_screen(
					OsmGpsMap.MapPoint.new_degrees(0.0, 0.0))

				press = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
				press.button.button = 1
				press.button.x = x
				press.button.y = y
				press.button.window = osm.get_window()
				osm.emit("button-press-event", press)

				if kind == "track":
					if remove_all:
						osm.track_remove_all()
					else:
						self.assertTrue(osm.track_remove(item))
				else:
					if remove_all:
						osm.polygon_remove_all()
					else:
						self.assertTrue(osm.polygon_remove(item))
				del item
				gc.collect()

				motion = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
				motion.motion.x = x + 20
				motion.motion.y = y + 20
				motion.motion.state = Gdk.ModifierType.BUTTON1_MASK
				motion.motion.window = osm.get_window()
				osm.emit("motion-notify-event", motion)

				release = Gdk.Event.new(Gdk.EventType.BUTTON_RELEASE)
				release.button.button = 1
				release.button.x = x + 20
				release.button.y = y + 20
				release.button.window = osm.get_window()
				osm.emit("button-release-event", release)
				while Gtk.events_pending():
					Gtk.main_iteration_do(False)
				self.assertEqual(changed, [])

	def test_point_drag_emits_point_changed_with_index(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://",
				    auto_download=False)
		track = OsmGpsMap.MapTrack()
		track.set_property("editable", True)
		track.add_point(OsmGpsMap.MapPoint.new_degrees(-5.0, -5.0))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 0.0))
		emitted = []
		track.connect("point-changed", lambda _t, idx: emitted.append(idx))
		osm.track_add(track)
		pixbuf = self._render_offscreen(
			osm, 400, 300,
			setup=lambda: osm.set_center_and_zoom(0.0, 0.0, 3))
		self.assertIsNotNone(pixbuf)
		x, y = osm.convert_geographic_to_screen(
			OsmGpsMap.MapPoint.new_degrees(0.0, 0.0))

		press = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
		press.button.button = 1
		press.button.x = x
		press.button.y = y
		press.button.window = osm.get_window()
		osm.emit("button-press-event", press)

		release = Gdk.Event.new(Gdk.EventType.BUTTON_RELEASE)
		release.button.button = 1
		release.button.x = x + 15
		release.button.y = y + 10
		release.button.window = osm.get_window()
		osm.emit("button-release-event", release)
		while Gtk.events_pending():
			Gtk.main_iteration_do(False)
		self.assertEqual(emitted, [1])

	def test_destroy_from_auto_center_notify_during_drag_is_safe(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://",
				    auto_download=False, drag_limit=0,
				    auto_center=True)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		window.show_all()
		while Gtk.events_pending():
			Gtk.main_iteration_do(False)

		destroyed = []
		def on_auto_center(widget, _pspec):
			if not widget.get_property("auto-center"):
				destroyed.append(True)
				window.destroy()
		osm.connect("notify::auto-center", on_auto_center)

		press = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
		press.button.button = 1
		press.button.x = 200
		press.button.y = 150
		press.button.window = osm.get_window()
		osm.emit("button-press-event", press)

		motion = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
		motion.motion.x = 220
		motion.motion.y = 150
		motion.motion.state = Gdk.ModifierType.BUTTON1_MASK
		motion.motion.window = osm.get_window()
		osm.emit("motion-notify-event", motion)

		self.assertEqual(destroyed, [True])
		deadline = GLib.get_monotonic_time() + 100000
		while GLib.get_monotonic_time() < deadline:
			Gtk.main_iteration_do(False)

	def test_layer_removes_itself_during_draw_and_button_press(self):
		class SelfRemovingLayer(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self, mode):
				GObject.GObject.__init__(self)
				self.mode = mode
				self.calls = 0

			def do_render(self, osm):
				pass

			def do_draw(self, osm, cr):
				self.calls += 1
				if self.mode == "draw":
					osm.layer_remove(self)

			def do_busy(self):
				return False

			def do_button_press(self, osm, event):
				self.calls += 1
				if self.mode == "press":
					osm.layer_remove(self)
				return False

		GObject.type_register(SelfRemovingLayer)
		for mode in ("draw", "press"):
			with self.subTest(mode=mode):
				osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://",
						    auto_download=False)
				first = SelfRemovingLayer(mode)
				second = SelfRemovingLayer("stay")
				osm.layer_add(first)
				osm.layer_add(second)
				pixbuf = self._render_offscreen(osm, 256, 256)
				self.assertIsNotNone(pixbuf)
				if mode == "draw":
					self.assertEqual(first.calls, 1)
					self.assertGreaterEqual(second.calls, 1)
				else:
					press = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
					press.button.button = 1
					press.button.x = 100
					press.button.y = 100
					press.button.window = osm.get_window()
					first_before = first.calls
					second_before = second.calls
					osm.emit("button-press-event", press)
					self.assertEqual(first.calls, first_before + 1)
					self.assertEqual(second.calls, second_before + 1)

	def test_polygon_default_and_new_own_single_track(self):
		import ctypes
		import gc
		import shutil
		libname = (shutil.which("libgobject-2.0-0.dll") or "libgobject-2.0-0.dll") if os.name == "nt" else "libgobject-2.0.so.0"
		gobj = ctypes.CDLL(libname)
		gobj.g_object_set.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p]
		gobj.g_object_ref.argtypes = [ctypes.c_void_p]
		gobj.g_object_ref.restype = ctypes.c_void_p

		for ctor in (OsmGpsMap.MapPolygon, OsmGpsMap.MapPolygon.new):
			with self.subTest(ctor=ctor.__name__):
				poly = ctor()
				track = poly.get_track()
				self.assertIsNotNone(track)
				self.assertEqual(track.n_points(), 0)
				self.assertEqual(track.__grefcount__, 2)
				finalized = []
				track.weak_ref(lambda: finalized.append("dispose"))
				del track
				poly.run_dispose()
				del poly
				gc.collect()
				self.assertEqual(finalized, ["dispose"])

				# Swapping the track property must release the previous track immediately.
				poly2 = ctor()
				old_t = poly2.get_track()
				swapped = []
				old_t.weak_ref(lambda: swapped.append("swapped"))
				del old_t
				new_t = OsmGpsMap.MapTrack()
				gobj.g_object_ref(hash(new_t))
				gobj.g_object_set(hash(poly2), b"track", hash(new_t), None)
				gc.collect()
				self.assertEqual(swapped, ["swapped"])
				self.assertIs(poly2.get_track(), new_t)
				poly2.run_dispose()
				del poly2, new_t
				gc.collect()

	def test_remove_point_during_drag_cancels_point_drag(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://",
				    auto_download=False)
		track = OsmGpsMap.MapTrack()
		track.set_property("editable", True)
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 0.0))
		changed = []
		removed = []
		track.connect("point-changed", lambda _t, idx: changed.append(idx))
		track.connect("point-removed", lambda _t, pos: removed.append(pos))
		osm.track_add(track)
		pixbuf = self._render_offscreen(
			osm, 400, 300,
			setup=lambda: osm.set_center_and_zoom(0.0, 0.0, 3))
		self.assertIsNotNone(pixbuf)
		x, y = osm.convert_geographic_to_screen(
			OsmGpsMap.MapPoint.new_degrees(0.0, 0.0))

		press = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
		press.button.button = 1
		press.button.x = x
		press.button.y = y
		press.button.window = osm.get_window()
		osm.emit("button-press-event", press)

		track.remove_point(-1)
		track.remove_point(5)
		self.assertEqual(removed, [])
		track.remove_point(0)
		self.assertEqual(removed, [0])
		self.assertEqual(track.n_points(), 0)

		motion = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
		motion.motion.x = x + 20
		motion.motion.y = y + 20
		motion.motion.state = Gdk.ModifierType.BUTTON1_MASK
		motion.motion.window = osm.get_window()
		osm.emit("motion-notify-event", motion)

		release = Gdk.Event.new(Gdk.EventType.BUTTON_RELEASE)
		release.button.button = 1
		release.button.x = x + 20
		release.button.y = y + 20
		release.button.window = osm.get_window()
		osm.emit("button-release-event", release)
		while Gtk.events_pending():
			Gtk.main_iteration_do(False)
		self.assertEqual(changed, [])

if __name__ == "__main__":
	unittest.main()
