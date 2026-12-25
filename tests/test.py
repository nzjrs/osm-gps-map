#!/usr/bin/env python3
import os
import subprocess
import sys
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

	def test_point_drag_button_loss_does_not_leave_stale_drag(self):
		point = self.osm.convert_screen_to_geographic(200, 150)
		track = OsmGpsMap.MapTrack()
		track.set_property("editable", True)
		track.add_point(point)
		self.osm.track_add(track)
		self.flush_idle()
		px, py = self.osm.convert_geographic_to_screen(point)
		initial = (px, py)
		changes = []
		track.connect("point-changed", lambda *_: changes.append(True))
		self.button(True, px, py)
		self.motion(px + 30, py)
		self.flush_idle()
		moved = self.osm.convert_geographic_to_screen(track.get_point(0))
		self.assertNotEqual(moved, initial)
		self.motion(px + 60, py, down=False)
		self.flush_idle()
		self.assertEqual(self.osm.convert_geographic_to_screen(track.get_point(0)),
				 initial)
		self.assertEqual(changes, [])
		self.button(True, 100, 100)
		self.button(False, 100, 100)
		self.flush_idle()
		self.assertEqual(self.osm.convert_geographic_to_screen(track.get_point(0)),
				 initial)
		self.assertEqual(changes, [])
		self.button(True, px, py)
		self.motion(px + 25, py)
		self.flush_idle()
		self.button(False, px + 25, py)
		self.flush_idle()
		self.assertNotEqual(self.osm.convert_geographic_to_screen(track.get_point(0)),
				    initial)
		self.assertEqual(changes, [True])

	def test_unmap_point_drag_restores_original_point(self):
		point = self.osm.convert_screen_to_geographic(200, 150)
		track = OsmGpsMap.MapTrack()
		track.set_property("editable", True)
		track.add_point(point)
		self.osm.track_add(track)
		self.flush_idle()
		px, py = self.osm.convert_geographic_to_screen(point)
		initial = (px, py)
		changes = []
		track.connect("point-changed", lambda *_: changes.append(True))
		self.button(True, px, py)
		self.motion(px + 30, py)
		self.flush_idle()
		self.assertNotEqual(
			self.osm.convert_geographic_to_screen(track.get_point(0)), initial)
		self.window.hide()
		self.window.show_all()
		self.flush_idle()
		self.assertEqual(self.osm.convert_geographic_to_screen(track.get_point(0)),
				 initial)
		self.assertEqual(changes, [])

	def test_fresh_press_cancels_stale_point_drag(self):
		point = self.osm.convert_screen_to_geographic(200, 150)
		track = OsmGpsMap.MapTrack()
		track.set_property("editable", True)
		track.add_point(point)
		self.osm.track_add(track)
		self.flush_idle()
		px, py = self.osm.convert_geographic_to_screen(point)
		initial = (px, py)
		changes = []
		track.connect("point-changed", lambda *_: changes.append(True))
		self.button(True, px, py)
		self.motion(px + 30, py)
		self.flush_idle()
		self.assertNotEqual(
			self.osm.convert_geographic_to_screen(track.get_point(0)), initial)
		self.button(True, 100, 100)
		self.button(False, 100, 100)
		self.flush_idle()
		self.assertEqual(self.osm.convert_geographic_to_screen(track.get_point(0)),
				 initial)
		self.assertEqual(changes, [])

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

	def test_dispose_with_active_point_drag_is_silent(self):
		script = """
import gi
gi.require_version('OsmGpsMap', '1.0')
gi.require_foreign('cairo')
from gi.repository import OsmGpsMap, Gdk, GLib, Gtk

osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
		    repo_uri="none://", tile_cache="none://",
		    auto_download=False, drag_limit=0)
track = OsmGpsMap.MapTrack()
track.set_property("editable", True)
point = osm.convert_screen_to_geographic(200, 150)
track.add_point(point)
osm.track_add(track)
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
px, py = osm.convert_geographic_to_screen(point)
press = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
press.window = osm.get_window()
press.x, press.y = px, py
press.button.button = 1
press.state = Gdk.ModifierType.BUTTON1_MASK
osm.emit("button-press-event", press)
motion = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
motion.window = osm.get_window()
motion.x, motion.y = px + 30, py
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

	def test_point_changed_handler_disposes_map_safely(self):
		script = """
import gi
gi.require_version('OsmGpsMap', '1.0')
gi.require_foreign('cairo')
from gi.repository import OsmGpsMap, Gdk, GLib, Gtk

osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
		    repo_uri="none://", tile_cache="none://",
		    auto_download=False, drag_limit=0)
track = OsmGpsMap.MapTrack()
track.set_property("editable", True)
point = osm.convert_screen_to_geographic(200, 150)
track.add_point(point)
osm.track_add(track)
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
px, py = osm.convert_geographic_to_screen(point)
track.connect("point-changed", lambda *_args: osm.run_dispose())
press = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
press.window = osm.get_window()
press.x, press.y = px, py
press.button.button = 1
press.state = Gdk.ModifierType.BUTTON1_MASK
osm.emit("button-press-event", press)
motion = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
motion.window = osm.get_window()
motion.x, motion.y = px + 30, py
motion.state = Gdk.ModifierType.BUTTON1_MASK
osm.emit("motion-notify-event", motion)
release = Gdk.Event.new(Gdk.EventType.BUTTON_RELEASE)
release.window = osm.get_window()
release.x, release.y = px + 30, py
release.button.button = 1
release.state = Gdk.ModifierType.BUTTON1_MASK
osm.emit("button-release-event", release)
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
		self.osm.connect("changed", lambda *_: self.window.destroy())
		self.button(False, 300, 150)
		self.flush_idle()

	def test_destroy_from_drag_changed_handler(self):
		self.osm.connect("changed", lambda *_: self.window.destroy())
		self.button(True, 200, 150)
		self.motion(360, 150)
		self.flush_idle()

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
