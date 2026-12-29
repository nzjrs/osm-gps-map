#!/usr/bin/env python3
import ctypes
import os
import unittest

if os.name == "nt":
	os.environ.setdefault("GIO_USE_PROXY_RESOLVER", "dummy")

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('OsmGpsMap', '1.0')

from gi.repository import Gdk, GLib, Gtk, OsmGpsMap


def _pixel_rgb(pixbuf, x, y):
	n_channels = pixbuf.get_n_channels()
	rowstride = pixbuf.get_rowstride()
	pixels = pixbuf.get_pixels()
	offset = y * rowstride + x * n_channels
	return (pixels[offset], pixels[offset + 1], pixels[offset + 2])


class TestClickableTracks(unittest.TestCase):
	def setUp(self):
		self.windows = []

	def tearDown(self):
		for win in self.windows:
			win.destroy()
		self._flush(30)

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

	def _make_window(self, osm, width=600, height=400, lat=0.0, lon=0.0, zoom=4):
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

	def _button(self, osm, event_type, x, y, button=1):
		sig = "button-press-event" if event_type == Gdk.EventType.BUTTON_PRESS else "button-release-event"
		ev = Gdk.Event.new(event_type)
		ev.button.button = button
		ev.button.x = x
		ev.button.y = y
		ev.button.window = osm.get_window()
		osm.emit(sig, ev)

	def _motion(self, osm, x, y):
		ev = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
		ev.motion.x = x
		ev.motion.y = y
		ev.motion.state = Gdk.ModifierType.BUTTON1_MASK
		ev.motion.window = osm.get_window()
		osm.emit("motion-notify-event", ev)

	def _click(self, osm, x, y):
		self._button(osm, Gdk.EventType.BUTTON_PRESS, x, y)
		self._button(osm, Gdk.EventType.BUTTON_RELEASE, x, y)
		self._flush()

	def _has_color_near(self, pb, cx, cy, pred, radius=10):
		w, h = pb.get_width(), pb.get_height()
		for dy in range(-radius, radius + 1):
			for dx in range(-radius, radius + 1):
				x, y = int(cx) + dx, int(cy) + dy
				if 0 <= x < w and 0 <= y < h and pred(*_pixel_rgb(pb, x, y)):
					return True
		return False

	def test_clickable_only_track_click_highlight_and_drag_cancel(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		win = self._make_window(osm, 600, 400, 0.0, 0.0, 4)

		track = OsmGpsMap.MapTrack()
		track.set_property("clickable", True)
		track.set_property("line-width", 4.0)
		track.set_property("color", Gdk.RGBA(1.0, 0.0, 0.0, 1.0))
		track.set_property("alpha", 1.0)
		track.set_highlight_color(Gdk.RGBA(0.0, 1.0, 0.0, 1.0))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, -5.0))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 5.0))
		osm.track_add(track)
		self._flush()

		clicked = []
		def on_clicked(tr, pt):
			clicked.append(pt.get_degrees())
			tr.set_highlight_point(pt)
		track.connect("point-clicked", on_clicked)

		# Click first point -> emits point-clicked and highlights in green.
		x0, y0 = osm.convert_geographic_to_screen(track.get_point(0))
		self._click(osm, x0, y0)
		self.assertEqual(len(clicked), 1)
		self.assertAlmostEqual(clicked[0][1], -5.0, delta=0.1)
		self.assertIsNotNone(track.get_highlight_point())

		is_green = lambda r, g, b: g > 200 and r < 50 and b < 50
		pb = self._sample_pixbuf(
			win, osm, 600, 400,
			pred=lambda p: self._has_color_near(p, x0, y0, is_green),
		)
		self.assertTrue(self._has_color_near(pb, x0, y0, is_green))

		# Clicking midpoint on non-editable clickable track must NOT insert a point.
		mx, my = osm.convert_geographic_to_screen(OsmGpsMap.MapPoint.new_degrees(0.0, 0.0))
		self._click(osm, mx, my)
		self.assertEqual(track.n_points(), 2)
		self.assertEqual(len(clicked), 1)

		# Dragging far away from a clickable-only point cancels the click and does not pan.
		map_x_before = osm.get_property("map-x")
		x1, y1 = osm.convert_geographic_to_screen(track.get_point(1))
		self._button(osm, Gdk.EventType.BUTTON_PRESS, x1, y1)
		self._motion(osm, x1 + 60, y1)
		self._button(osm, Gdk.EventType.BUTTON_RELEASE, x1 + 60, y1)
		self._flush()
		self.assertEqual(len(clicked), 1)
		self.assertEqual(osm.get_property("map-x"), map_x_before)

	def test_editable_and_clickable_track_click_drag_and_breaker(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		self._make_window(osm, 600, 400, 0.0, 0.0, 4)

		track = OsmGpsMap.MapTrack()
		track.set_property("editable", True)
		track.set_property("clickable", True)
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, -5.0))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 5.0))
		osm.track_add(track)
		self._flush()

		clicked = []
		changed = []
		track.connect("point-clicked", lambda tr, pt: (clicked.append(pt.get_degrees()), tr.set_highlight_point(pt)))
		track.connect("point-changed", lambda tr, idx: changed.append(idx))

		# Stationary click emits point-clicked, NOT point-changed.
		x0, y0 = osm.convert_geographic_to_screen(track.get_point(0))
		self._click(osm, x0, y0)
		self.assertEqual(len(clicked), 1)
		self.assertEqual(changed, [])

		# Drag emits point-changed(0), NOT point-clicked.
		self._button(osm, Gdk.EventType.BUTTON_PRESS, x0, y0)
		self._motion(osm, x0 + 30, y0 - 20)
		self._button(osm, Gdk.EventType.BUTTON_RELEASE, x0 + 30, y0 - 20)
		self._flush()
		self.assertEqual(len(clicked), 1)
		self.assertEqual(changed, [0])

		# Breaker click inserts a point and emits point-clicked with the inserted track point.
		p0x, p0y = osm.convert_geographic_to_screen(track.get_point(0))
		p1x, p1y = osm.convert_geographic_to_screen(track.get_point(1))
		self._click(osm, (p0x + p1x) / 2.0, (p0y + p1y) / 2.0)
		self.assertEqual(track.n_points(), 3)
		self.assertEqual(len(clicked), 2)
		self.assertIsNotNone(track.get_highlight_point())

	def test_clickable_and_editable_polygon_and_dateline_wrap(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		win = self._make_window(osm, 800, 400, 0.0, 180.0, 3)

		poly = OsmGpsMap.MapPolygon.new()
		poly.set_property("clickable", True)
		poly.set_property("editable", False)
		poly.set_property("shaded", False)
		track = poly.get_track()
		track.set_property("line-width", 4.0)
		track.set_property("color", Gdk.RGBA(0.0, 0.0, 1.0, 1.0))
		track.set_property("alpha", 1.0)
		track.set_property("highlight-color", Gdk.RGBA(0.0, 1.0, 0.0, 1.0))
		for lat, lon in ((10.0, 174.0), (10.0, -174.0), (-10.0, -174.0), (-10.0, 174.0)):
			track.add_point(OsmGpsMap.MapPoint.new_degrees(lat, lon))
		osm.polygon_add(poly)
		self._flush()

		clicked = []
		changed = []
		track.connect("point-clicked", lambda tr, pt: (clicked.append(pt.get_degrees()), tr.set_highlight_point(pt)))
		track.connect("point-changed", lambda tr, idx: changed.append(idx))

		# Click wrapped vertex (-174 deg, east of +180) on clickable-only dateline polygon.
		vx, vy = osm.convert_geographic_to_screen(track.get_point(1))
		self._click(osm, vx, vy)
		self.assertEqual(len(clicked), 1)
		self.assertAlmostEqual(clicked[0][1], -174.0, delta=0.5)

		# Highlighted polygon vertex must render green.
		is_green = lambda r, g, b: g > 200 and r < 50 and b < 50
		pb = self._sample_pixbuf(
			win, osm, 800, 400,
			pred=lambda p: self._has_color_near(p, vx, vy, is_green),
		)
		self.assertTrue(self._has_color_near(pb, vx, vy, is_green))

		# Enable editable on polygon (leaving inner track editable=False): drag must still work!
		poly.set_property("editable", True)
		self._button(osm, Gdk.EventType.BUTTON_PRESS, vx, vy)
		self._motion(osm, vx + 25, vy)
		self._button(osm, Gdk.EventType.BUTTON_RELEASE, vx + 25, vy)
		self._flush()
		self.assertEqual(len(clicked), 1)
		self.assertEqual(changed, [1])

	def test_highlight_lifecycle_remove_point_unmap_and_reentrancy(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		win = self._make_window(osm, 600, 400, 0.0, 0.0, 4)

		track = OsmGpsMap.MapTrack()
		track.set_property("clickable", True)
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, -5.0))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 5.0))
		osm.track_add(track)
		self._flush()

		# Highlight color RGBA getter/setter round-trip.
		track.set_property("highlight-color", Gdk.RGBA(0.25, 0.5, 0.75, 0.9))
		hc = track.get_highlight_color()
		self.assertAlmostEqual(hc.red, 0.25, delta=0.01)
		self.assertAlmostEqual(hc.green, 0.5, delta=0.01)
		self.assertAlmostEqual(hc.blue, 0.75, delta=0.01)
		self.assertAlmostEqual(hc.alpha, 0.9, delta=0.01)

		# Removing the highlighted point must clear highlight-point and notify before freeing.
		notified = []
		track.connect("notify::highlight-point", lambda tr, ps: notified.append(tr.get_highlight_point()))
		pt0 = track.get_point(0)
		track.set_highlight_point(pt0)
		self.assertIsNotNone(track.get_highlight_point())
		track.remove_point(0)
		self.assertIsNone(track.get_highlight_point())
		self.assertIn(None, notified)

		# Unmap cancels a pending click so remap + release does not fire stale point-clicked.
		clicked = []
		track.connect("point-clicked", lambda tr, pt: clicked.append(pt.get_degrees()))
		x0, y0 = osm.convert_geographic_to_screen(track.get_point(0))
		self._button(osm, Gdk.EventType.BUTTON_PRESS, x0, y0)
		win.hide()
		self._flush()
		win.show_all()
		self._flush()
		self._button(osm, Gdk.EventType.BUTTON_RELEASE, x0, y0)
		self._flush()
		self.assertEqual(clicked, [])

		# Removing the track from inside point-clicked must not UAF or critical.
		removed = []
		def remove_on_click(tr, pt):
			removed.append(True)
			osm.track_remove(tr)
		track.connect("point-clicked", remove_on_click)
		x0, y0 = osm.convert_geographic_to_screen(track.get_point(0))
		self._click(osm, x0, y0)
		self.assertEqual(removed, [True])

	def test_jitter_button_guards_and_distant_release(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False, drag_limit=10)
		self._make_window(osm, 600, 400, 0.0, 0.0, 4)

		track = OsmGpsMap.MapTrack()
		track.set_property("editable", True)
		track.set_property("clickable", True)
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, -5.0))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 5.0))
		osm.track_add(track)
		self._flush()

		clicked = []
		changed = []
		track.connect("point-clicked", lambda tr, pt: clicked.append(pt.get_degrees()))
		track.connect("point-changed", lambda tr, idx: changed.append(idx))

		# 2px jitter under drag-limit=10 must remain a click, not a drag.
		x0, y0 = osm.convert_geographic_to_screen(track.get_point(0))
		self._button(osm, Gdk.EventType.BUTTON_PRESS, x0, y0, button=1)
		self._motion(osm, x0 + 2, y0 - 1)
		# Spurious right-button release while button 1 is down must not end the click.
		self._button(osm, Gdk.EventType.BUTTON_RELEASE, x0 + 2, y0 - 1, button=3)
		self.assertEqual(clicked, [])
		self._button(osm, Gdk.EventType.BUTTON_RELEASE, x0 + 2, y0 - 1, button=1)
		self._flush()
		self.assertEqual(len(clicked), 1)
		self.assertEqual(changed, [])
		self.assertAlmostEqual(track.get_point(0).get_degrees()[1], -5.0, delta=0.1)

		# Release past drag-limit without intervening motion must not emit point-clicked.
		osm2 = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False, drag_limit=2)
		self._make_window(osm2, 600, 400, 0.0, 0.0, 4)
		track2 = OsmGpsMap.MapTrack()
		track2.set_property("editable", True)
		track2.set_property("clickable", True)
		track2.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, -5.0))
		track2.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 5.0))
		osm2.track_add(track2)
		self._flush()
		clicked2 = []
		track2.connect("point-clicked", lambda tr, pt: clicked2.append(pt.get_degrees()))
		x2, y2 = osm2.convert_geographic_to_screen(track2.get_point(0))
		self._button(osm2, Gdk.EventType.BUTTON_PRESS, x2, y2, button=1)
		self._button(osm2, Gdk.EventType.BUTTON_RELEASE, x2 + 4, y2, button=1)
		self._flush()
		self.assertEqual(clicked2, [])

	def test_destructive_multi_handler_and_reentrant_breaker(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		self._make_window(osm, 600, 400, 0.0, 0.0, 4)

		track = OsmGpsMap.MapTrack()
		track.set_property("clickable", True)
		track.set_property("editable", True)
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, -5.0))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 5.0))
		osm.track_add(track)
		self._flush()

		# Handler 1 removes the clicked point; handler 2 must still receive valid coordinates.
		second_seen = []
		track.connect("point-clicked", lambda tr, pt: tr.remove_point(0) if tr.n_points() == 2 else None)
		track.connect("point-clicked", lambda tr, pt: second_seen.append(pt.get_degrees()))

		x0, y0 = osm.convert_geographic_to_screen(track.get_point(0))
		self._click(osm, x0, y0)
		self.assertEqual(track.n_points(), 1)
		self.assertEqual(len(second_seen), 1)
		self.assertAlmostEqual(second_seen[0][1], -5.0, delta=0.1)

		# Reentrant point-inserted removing the inserted point must suppress point-clicked.
		track2 = OsmGpsMap.MapTrack()
		track2.set_property("clickable", True)
		track2.set_property("editable", True)
		track2.add_point(OsmGpsMap.MapPoint.new_degrees(5.0, -5.0))
		track2.add_point(OsmGpsMap.MapPoint.new_degrees(5.0, 5.0))
		osm.track_add(track2)
		self._flush()

		clicked2 = []
		track2.connect("point-inserted", lambda tr, pos: tr.remove_point(pos))
		track2.connect("point-clicked", lambda tr, pt: clicked2.append(pt.get_degrees()))
		p0x, p0y = osm.convert_geographic_to_screen(track2.get_point(0))
		p1x, p1y = osm.convert_geographic_to_screen(track2.get_point(1))
		self._click(osm, (p0x + p1x) / 2.0, (p0y + p1y) / 2.0)
		self.assertEqual(track2.n_points(), 2)
		self.assertEqual(clicked2, [])

	def test_unmap_cancels_active_drag_and_polygon_track_swap(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False, drag_limit=0)
		win = self._make_window(osm, 600, 400, 0.0, 0.0, 4)

		track = OsmGpsMap.MapTrack()
		track.set_property("editable", True)
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, -5.0))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 5.0))
		osm.track_add(track)
		self._flush()

		# Start dragging point 0, unmap, remap, then send motion without button 1: point must not move.
		x0, y0 = osm.convert_geographic_to_screen(track.get_point(0))
		self._button(osm, Gdk.EventType.BUTTON_PRESS, x0, y0)
		self._motion(osm, x0 + 5, y0)
		lon_before_unmap = track.get_point(0).get_degrees()[1]
		self.assertNotAlmostEqual(lon_before_unmap, -5.0, delta=0.05)
		win.hide()
		self._flush()
		win.show_all()
		self._flush()
		ev = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
		ev.motion.x = x0 + 80
		ev.motion.y = y0
		ev.motion.state = 0
		ev.motion.window = osm.get_window()
		osm.emit("motion-notify-event", ev)
		self._flush()
		self.assertAlmostEqual(track.get_point(0).get_degrees()[1], lon_before_unmap, delta=0.01)

		# Replacing/clearing a polygon's track mid-click must cancel the click safely without UAF.
		poly = OsmGpsMap.MapPolygon.new()
		poly.set_property("clickable", False)
		old_track = poly.get_track()
		old_track.add_point(OsmGpsMap.MapPoint.new_degrees(10.0, 0.0))
		old_track.add_point(OsmGpsMap.MapPoint.new_degrees(10.0, 5.0))
		old_track.add_point(OsmGpsMap.MapPoint.new_degrees(5.0, 5.0))
		osm.polygon_add(poly)
		self._flush()

		# Toggling clickable at runtime after polygon_add must take effect and redraw.
		poly.set_property("clickable", True)
		self._flush()

		clicked = []
		old_track.connect("point-clicked", lambda tr, pt: clicked.append(True))
		px, py = osm.convert_geographic_to_screen(old_track.get_point(0))
		self._button(osm, Gdk.EventType.BUTTON_PRESS, px, py)
		# Exercise C g_object_set(poly, "track", NULL, NULL) mid-click.
		gobj = ctypes.CDLL("libgobject-2.0.so.0" if os.name != "nt" else "libgobject-2.0-0.dll")
		gobj.g_object_set.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p]
		gobj.g_object_set(hash(poly), b"track", None, None)
		self._button(osm, Gdk.EventType.BUTTON_RELEASE, px, py)
		self._flush()
		self.assertEqual(clicked, [])
		# Subsequent click with a NULL polygon track must not emit GLib criticals.
		self._click(osm, 50, 50)

	def test_gi_highlight_property_alpha_and_dateline_track_click(self):
		osm = OsmGpsMap.Map(repo_uri="none://", tile_cache="none://", auto_download=False)
		win = self._make_window(osm, 800, 400, 0.0, 175.0, 4)

		track = OsmGpsMap.MapTrack()
		track.set_property("clickable", True)
		track.set_property("line-width", 4.0)
		track.set_property("color", Gdk.RGBA(1.0, 0.0, 0.0, 1.0))
		track.set_property("alpha", 1.0)
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, 176.0))
		track.add_point(OsmGpsMap.MapPoint.new_degrees(0.0, -176.0))
		osm.track_add(track)
		self._flush()

		# Click the wrapped point (-176 deg, east of +180) and set via GI property.
		clicked = []
		track.connect("point-clicked", lambda tr, pt: (clicked.append(pt.get_degrees()), tr.set_property("highlight-point", pt)))
		wx, wy = osm.convert_geographic_to_screen(track.get_point(1))
		self.assertGreater(wx, 400)
		self._click(osm, wx, wy)
		self.assertEqual(len(clicked), 1)
		self.assertAlmostEqual(clicked[0][1], -176.0, delta=0.5)
		hp = track.get_property("highlight-point")
		self.assertIsNotNone(hp)
		self.assertAlmostEqual(hp.get_degrees()[1], -176.0, delta=0.5)

		# highlight-color alpha must be honored: alpha=1.0 paints green, alpha=0.0 does not.
		is_green = lambda r, g, b: g > 200 and r < 50 and b < 50
		track.set_highlight_color(Gdk.RGBA(0.0, 1.0, 0.0, 1.0))
		pb_opaque = self._sample_pixbuf(
			win, osm, 800, 400,
			pred=lambda p: self._has_color_near(p, wx, wy, is_green),
		)
		self.assertTrue(self._has_color_near(pb_opaque, wx, wy, is_green))

		track.set_highlight_color(Gdk.RGBA(0.0, 1.0, 0.0, 0.0))
		pb_clear = self._sample_pixbuf(
			win, osm, 800, 400,
			pred=lambda p: not self._has_color_near(p, wx, wy, is_green),
		)
		self.assertFalse(self._has_color_near(pb_clear, wx, wy, is_green))


if __name__ == '__main__':
	unittest.main()
