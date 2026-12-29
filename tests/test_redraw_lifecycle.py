#!/usr/bin/env python3
import os
import subprocess
import sys
import unittest

import gi
gi.require_version('OsmGpsMap', '1.0')
gi.require_foreign('cairo')

from gi.repository import OsmGpsMap, GLib, GObject, Gtk, Gdk

class TestRedrawLifecycle(unittest.TestCase):
	def _run_subprocess(self, mode, result):
		script = """
import gc
import gi
gi.require_version('OsmGpsMap', '1.0')
gi.require_foreign('cairo')
from gi.repository import OsmGpsMap, GLib, GObject, Gtk

MODE = "__MODE__"
RESULT = __RESULT__

class LifecycleLayer(GObject.GObject, OsmGpsMap.MapLayer):
	def __init__(self):
		GObject.GObject.__init__(self)
		self.osm = None
		self.window = None
		self.armed = False
		self.fired = False
		self.rendered = False

	def _dispose(self):
		self.armed = False
		self.fired = True
		osm = self.osm
		window = self.window
		self.osm = None
		self.window = None
		window.destroy()
		osm.run_dispose()
		return RESULT

	def do_render(self, osm):
		if MODE == "direct-render" and self.armed:
			self._dispose()
			return
		if not self.armed:
			self.rendered = True

	def do_draw(self, osm, cr):
		pass

	def do_busy(self):
		if MODE != "direct-render" and self.armed:
			return self._dispose()
		return False

	def do_button_press(self, osm, event):
		return False

GObject.type_register(LifecycleLayer)
osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
		    repo_uri="none://", tile_cache="none://",
		    auto_download=False)
layer = LifecycleLayer()
layer.osm = osm
osm.layer_add(layer)
window = Gtk.OffscreenWindow()
window.set_default_size(400, 300)
window.add(osm)
layer.window = window
window.show_all()
deadline = GLib.get_monotonic_time() + 1000000
while not layer.rendered and GLib.get_monotonic_time() < deadline:
	GLib.MainContext.default().iteration(False)
if not layer.rendered:
	raise SystemExit("initial redraw did not run")
layer.armed = True
if MODE == "direct":
	osm.map_redraw()
elif MODE == "direct-render":
	osm.map_redraw()
else:
	osm.map_redraw_idle()
	deadline = GLib.get_monotonic_time() + 1000000
	while not layer.fired and GLib.get_monotonic_time() < deadline:
		GLib.MainContext.default().iteration(False)
if not layer.fired:
	raise SystemExit("dispose callback did not run for mode=" + MODE)
del osm
del window
del layer
gc.collect()
deadline = GLib.get_monotonic_time() + 200000
while GLib.get_monotonic_time() < deadline:
	GLib.MainContext.default().iteration(False)
""".replace("__MODE__", mode).replace("__RESULT__", "True" if result else "False")
		env = os.environ.copy()
		env["G_DEBUG"] = "fatal-criticals"
		env["G_SLICE"] = "always-malloc"
		env["MALLOC_PERTURB_"] = "165"
		proc = subprocess.run([sys.executable, "-c", script],
				      capture_output=True, text=True, timeout=10, env=env)
		self.assertEqual(proc.returncode, 0,
				 "stdout:\n%s\nstderr:\n%s" % (proc.stdout, proc.stderr))

	def test_direct_redraw_busy_dispose_true(self):
		self._run_subprocess("direct", True)

	def test_direct_redraw_busy_dispose_false(self):
		self._run_subprocess("direct", False)

	def test_idle_redraw_busy_dispose_true(self):
		self._run_subprocess("idle", True)

	def test_idle_redraw_busy_dispose_false(self):
		self._run_subprocess("idle", False)

	def test_direct_redraw_render_dispose(self):
		self._run_subprocess("direct-render", False)

	def _hide_during_busy(self, trigger):
		class HideBusyLayer(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self):
				GObject.GObject.__init__(self)
				self.window = None
				self.armed = False
				self.renders = 0

			def do_render(self, osm):
				self.renders += 1

			def do_draw(self, osm, cr):
				pass

			def do_busy(self):
				if self.armed:
					self.armed = False
					self.window.hide()
				return False

			def do_button_press(self, osm, event):
				return False

		GObject.type_register(HideBusyLayer)
		osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
				     repo_uri="none://", tile_cache="none://",
				     auto_download=False)
		layer = HideBusyLayer()
		osm.layer_add(layer)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		layer.window = window
		osm.set_center_and_zoom(50.0, 13.0, 3)
		window.show_all()
		deadline = GLib.get_monotonic_time() + 1000000
		while layer.renders == 0 and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertGreater(layer.renders, 0)
		renders = layer.renders
		layer.armed = True
		if trigger == "direct":
			osm.map_redraw()
		else:
			osm.map_redraw_idle()
			deadline = GLib.get_monotonic_time() + 1000000
			done = []
			GLib.idle_add(done.append, True)
			while not done and GLib.get_monotonic_time() < deadline:
				GLib.MainContext.default().iteration(False)
			self.assertTrue(done)
		self.assertEqual(layer.renders, renders)
		self.assertFalse(window.get_visible())
		window.show_all()
		deadline = GLib.get_monotonic_time() + 1000000
		while layer.renders == renders and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertGreater(layer.renders, renders)

	def test_hide_during_busy_callback_direct(self):
		self._hide_during_busy("direct")

	def test_hide_during_busy_callback_idle(self):
		self._hide_during_busy("idle")

	def test_direct_redraw_resets_retry_delay(self):
		class BackoffLayer(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self):
				GObject.GObject.__init__(self)
				self.blocked = False
				self.checks = 0
				self.times = []

			def do_render(self, osm):
				pass

			def do_draw(self, osm, cr):
				pass

			def do_busy(self):
				if self.blocked:
					self.checks += 1
					self.times.append(GLib.get_monotonic_time())
				return self.blocked

			def do_button_press(self, osm, event):
				return False

		GObject.type_register(BackoffLayer)
		osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
				     repo_uri="none://", tile_cache="none://",
				     auto_download=False)
		layer = BackoffLayer()
		osm.layer_add(layer)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		osm.set_center_and_zoom(50.0, 13.0, 3)
		window.show_all()
		done = []
		GLib.idle_add(done.append, True)
		deadline = GLib.get_monotonic_time() + 1000000
		while not done and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		base = layer.checks
		layer.blocked = True
		osm.map_redraw_idle()
		deadline = GLib.get_monotonic_time() + 2000000
		while layer.checks < base + 4 and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertGreaterEqual(layer.checks, base + 4)
		layer.blocked = False
		osm.map_redraw()
		layer.blocked = True
		start = len(layer.times)
		osm.map_redraw_idle()
		deadline = GLib.get_monotonic_time() + 400000
		while len(layer.times) < start + 2 and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertGreaterEqual(len(layer.times), start + 2)
		self.assertLess(layer.times[start + 1] - layer.times[start], 300000)

	def test_layer_removes_itself_during_redraw(self):
		for stage in ("busy", "render"):
			for idle in (False, True):
				with self.subTest(stage=stage, idle=idle):
					script = """
import gc
import gi
gi.require_version('OsmGpsMap', '1.0')
gi.require_foreign('cairo')
from gi.repository import OsmGpsMap, GLib, GObject, Gtk

STAGE = "__STAGE__"
IDLE = __IDLE__

class SelfRemovingLayer(GObject.GObject, OsmGpsMap.MapLayer):
	def __init__(self, osm):
		GObject.GObject.__init__(self)
		self.osm = osm
		self.armed = False
		self.fired = False
		self.rendered = False
		self.removed = None

	def _remove(self):
		if self.armed:
			self.armed = False
			self.removed = self.osm.layer_remove(self)
			self.fired = True

	def do_render(self, osm):
		if STAGE == "render" and self.armed:
			self._remove()
			return
		if not self.armed:
			self.rendered = True

	def do_draw(self, osm, cr):
		pass

	def do_busy(self):
		if STAGE == "busy" and self.armed:
			self._remove()
		return False

	def do_button_press(self, osm, event):
		return False

GObject.type_register(SelfRemovingLayer)
osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
		    repo_uri="none://", tile_cache="none://",
		    auto_download=False)
layer = SelfRemovingLayer(osm)
osm.layer_add(layer)
window = Gtk.OffscreenWindow()
window.set_default_size(400, 300)
window.add(osm)
window.show_all()
deadline = GLib.get_monotonic_time() + 1000000
while not layer.rendered and GLib.get_monotonic_time() < deadline:
	GLib.MainContext.default().iteration(False)
if not layer.rendered:
	raise SystemExit("initial redraw did not run")
layer.armed = True
if IDLE:
	osm.map_redraw_idle()
	deadline = GLib.get_monotonic_time() + 1000000
	while not layer.fired and GLib.get_monotonic_time() < deadline:
		GLib.MainContext.default().iteration(False)
	if not layer.fired:
		raise SystemExit("idle redraw did not remove layer")
else:
	osm.map_redraw()
if not layer.fired or not layer.removed:
	raise SystemExit("layer did not remove itself during redraw")
window.destroy()
del osm
del window
del layer
gc.collect()
deadline = GLib.get_monotonic_time() + 200000
while GLib.get_monotonic_time() < deadline:
	GLib.MainContext.default().iteration(False)
""".replace("__STAGE__", stage).replace("__IDLE__", "True" if idle else "False")
					env = os.environ.copy()
					env["G_DEBUG"] = "fatal-criticals"
					env["G_SLICE"] = "always-malloc"
					env["MALLOC_PERTURB_"] = "165"
					proc = subprocess.run([sys.executable, "-c", script],
							      capture_output=True, text=True,
							      timeout=10, env=env)
					self.assertEqual(proc.returncode, 0,
							 "stdout:\n%s\nstderr:\n%s" % (proc.stdout, proc.stderr))

	def test_tile_notification_disposes_during_redraw(self):
		script = """
import gi
gi.require_version('OsmGpsMap', '1.0')
gi.require_foreign('cairo')
from gi.repository import OsmGpsMap, GLib, Gtk

osm = OsmGpsMap.Map(repo_uri="http://127.0.0.1:9/#Z/#X/#Y.png",
		    tile_cache="none://",
		    auto_download=False)
window = Gtk.OffscreenWindow()
window.set_default_size(400, 300)
window.add(osm)
window.show_all()
done = []
GLib.idle_add(done.append, True)
deadline = GLib.get_monotonic_time() + 1000000
while not done and GLib.get_monotonic_time() < deadline:
	GLib.MainContext.default().iteration(False)
if not done:
	raise SystemExit("initial events did not drain")
fired = []
def _on_queued(*_args):
	fired.append(True)
	osm.run_dispose()
osm.connect("notify::tiles-queued", _on_queued)
osm.set_property("auto-download", True)
osm.map_redraw()
if not fired:
	raise SystemExit("notify::tiles-queued did not fire during redraw")
window.destroy()
"""
		env = os.environ.copy()
		env["G_DEBUG"] = "fatal-criticals"
		env["G_SLICE"] = "always-malloc"
		env["MALLOC_PERTURB_"] = "165"
		proc = subprocess.run([sys.executable, "-c", script],
				      capture_output=True, text=True, timeout=10, env=env)
		self.assertEqual(proc.returncode, 0,
				 "stdout:\n%s\nstderr:\n%s" % (proc.stdout, proc.stderr))

	def test_layer_added_during_busy_blocks_render(self):
		class B(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self):
				GObject.GObject.__init__(self)
				self.blocked = True
				self.renders = 0

			def do_render(self, osm):
				self.renders += 1

			def do_draw(self, osm, cr):
				pass

			def do_busy(self):
				return self.blocked

			def do_button_press(self, osm, event):
				return False

		class A(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self, osm, b):
				GObject.GObject.__init__(self)
				self.osm = osm
				self.b = b
				self.armed = False
				self.added = False
				self.renders = 0

			def do_render(self, osm):
				self.renders += 1

			def do_draw(self, osm, cr):
				pass

			def do_busy(self):
				if self.armed:
					self.armed = False
					self.added = True
					self.osm.layer_add(self.b)
				return False

			def do_button_press(self, osm, event):
				return False

		GObject.type_register(B)
		GObject.type_register(A)
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://",
				     auto_download=False)
		b = B()
		a = A(osm, b)
		osm.layer_add(a)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		window.show_all()
		deadline = GLib.get_monotonic_time() + 1000000
		while a.renders == 0 and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertGreater(a.renders, 0)
		base_a = a.renders
		base_b = b.renders
		a.armed = True
		osm.map_redraw()
		self.assertTrue(a.added)
		self.assertEqual(a.renders, base_a)
		self.assertEqual(b.renders, base_b)
		b.blocked = False
		osm.map_redraw()
		self.assertGreater(b.renders, base_b)

	def test_layer_added_during_render_renders_next_redraw(self):
		class B(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self):
				GObject.GObject.__init__(self)
				self.renders = 0

			def do_render(self, osm):
				self.renders += 1

			def do_draw(self, osm, cr):
				pass

			def do_busy(self):
				return False

			def do_button_press(self, osm, event):
				return False

		class A(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self, osm, b):
				GObject.GObject.__init__(self)
				self.osm = osm
				self.b = b
				self.armed = False
				self.added = False
				self.renders = 0

			def do_render(self, osm):
				self.renders += 1
				if self.armed:
					self.armed = False
					self.added = True
					self.osm.layer_add(self.b)

			def do_draw(self, osm, cr):
				pass

			def do_busy(self):
				return False

			def do_button_press(self, osm, event):
				return False

		GObject.type_register(B)
		GObject.type_register(A)
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://",
				     auto_download=False)
		b = B()
		a = A(osm, b)
		osm.layer_add(a)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		window.show_all()
		deadline = GLib.get_monotonic_time() + 1000000
		while a.renders == 0 and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertGreater(a.renders, 0)
		base_a = a.renders
		base_b = b.renders
		a.armed = True
		osm.map_redraw()
		self.assertTrue(a.added)
		self.assertEqual(a.renders, base_a + 1)
		deadline = GLib.get_monotonic_time() + 1000000
		while b.renders == base_b and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertGreater(b.renders, base_b)

	def test_pending_redraw_cleared_by_direct_redraw(self):
		class HideLayer(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self):
				GObject.GObject.__init__(self)
				self.window = None
				self.armed = False
				self.renders = 0

			def do_render(self, osm):
				self.renders += 1

			def do_draw(self, osm, cr):
				pass

			def do_busy(self):
				if self.armed:
					self.armed = False
					self.window.hide()
				return False

			def do_button_press(self, osm, event):
				return False

		GObject.type_register(HideLayer)
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://",
				     auto_download=False)
		layer = HideLayer()
		osm.layer_add(layer)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		layer.window = window
		window.show_all()
		deadline = GLib.get_monotonic_time() + 1000000
		while layer.renders == 0 and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertGreater(layer.renders, 0)
		done = []
		GLib.idle_add(done.append, True)
		deadline = GLib.get_monotonic_time() + 1000000
		while not done and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertTrue(done)
		base = layer.renders
		layer.armed = True
		osm.map_redraw()
		self.assertEqual(layer.renders, base)
		self.assertFalse(window.get_visible())
		window.show_all()
		osm.map_redraw()
		self.assertEqual(layer.renders, base + 1)
		window.hide()
		window.show_all()
		done = []
		GLib.idle_add(done.append, True)
		deadline = GLib.get_monotonic_time() + 1000000
		while not done and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertTrue(done)
		self.assertEqual(layer.renders, base + 1)

	def _hidden_redraw(self, trigger):
		class HiddenRedrawLayer(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self):
				GObject.GObject.__init__(self)
				self.renders = 0

			def do_render(self, osm):
				self.renders += 1

			def do_draw(self, osm, cr):
				pass

			def do_busy(self):
				return False

			def do_button_press(self, osm, event):
				return False

		GObject.type_register(HiddenRedrawLayer)
		osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
				     repo_uri="none://", tile_cache="none://",
				     auto_download=False)
		layer = HiddenRedrawLayer()
		osm.layer_add(layer)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		window.show_all()
		deadline = GLib.get_monotonic_time() + 1000000
		while layer.renders == 0 and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertGreater(layer.renders, 0)
		done = []
		GLib.idle_add(done.append, True)
		deadline = GLib.get_monotonic_time() + 1000000
		while not done and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertTrue(done)
		window.hide()
		deadline = GLib.get_monotonic_time() + 1000000
		while osm.get_mapped() and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertFalse(osm.get_mapped())
		base = layer.renders
		if trigger == "direct":
			osm.map_redraw()
		else:
			osm.map_redraw_idle()
			done = []
			GLib.idle_add(done.append, True)
			deadline = GLib.get_monotonic_time() + 1000000
			while not done and GLib.get_monotonic_time() < deadline:
				GLib.MainContext.default().iteration(False)
			self.assertTrue(done)
		self.assertFalse(osm.get_mapped())
		self.assertEqual(layer.renders, base + 1)
		window.show_all()
		deadline = GLib.get_monotonic_time() + 1000000
		while not osm.get_mapped() and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertTrue(osm.get_mapped())
		done = []
		GLib.idle_add(done.append, True)
		deadline = GLib.get_monotonic_time() + 1000000
		while not done and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertTrue(done)
		self.assertEqual(layer.renders, base + 1)

	def test_hidden_direct_redraw_renders(self):
		self._hidden_redraw("direct")

	def test_hidden_idle_redraw_renders(self):
		self._hidden_redraw("idle")

class TestConfigureDispose(unittest.TestCase):
	def test_configure_dispose_skips_changed(self):
		hits = []
		def hook(ihint, n_values, values):
			hits.append(1)
			return True
		class DisposeLayer(GObject.GObject, OsmGpsMap.MapLayer):
			def __init__(self):
				GObject.GObject.__init__(self)
				self.renders = 0
				self.dispose = False
			def do_render(self, osm):
				self.renders += 1
				if self.dispose:
					self.dispose = False
					osm.run_dispose()
			def do_draw(self, osm, cr):
				pass
			def do_busy(self):
				return False
			def do_button_press(self, osm, event):
				return False
		GObject.type_register(DisposeLayer)
		osm = OsmGpsMap.Map(map_source=OsmGpsMap.MapSource_t.NULL,
				     repo_uri="none://", tile_cache="none://",
				     auto_download=False)
		layer = DisposeLayer()
		osm.layer_add(layer)
		window = Gtk.OffscreenWindow()
		self.addCleanup(window.destroy)
		window.set_default_size(400, 300)
		window.add(osm)
		window.show_all()
		done = []
		GLib.idle_add(done.append, True)
		deadline = GLib.get_monotonic_time() + 1000000
		while not done and GLib.get_monotonic_time() < deadline:
			GLib.MainContext.default().iteration(False)
		self.assertTrue(done)
		self.assertGreater(layer.renders, 0)
		sid = GObject.signal_lookup("changed", GObject.type_from_name("OsmGpsMap"))
		self.assertNotEqual(sid, 0)
		hid = GObject.signal_add_emission_hook(sid, 0, hook)
		self.addCleanup(GObject.signal_remove_emission_hook, sid, hid)
		event = Gdk.Event.new(Gdk.EventType.CONFIGURE)
		event.configure.window = osm.get_window()
		event.configure.width = osm.get_allocated_width()
		event.configure.height = osm.get_allocated_height()
		event.configure.send_event = True
		hits.clear()
		osm.emit("configure-event", event)
		self.assertEqual(len(hits), 1)
		hits.clear()
		layer.dispose = True
		osm.emit("configure-event", event)
		self.assertEqual(len(hits), 0)

if __name__ == "__main__":
	unittest.main()
