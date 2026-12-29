#!/usr/bin/env python3
import os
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


def _pixel_rgb(pixbuf, x, y):
	n_channels = pixbuf.get_n_channels()
	rowstride = pixbuf.get_rowstride()
	pixels = pixbuf.get_pixels()
	offset = y * rowstride + x * n_channels
	return (pixels[offset], pixels[offset + 1], pixels[offset + 2])


class _RenderCounterLayer(GObject.GObject, OsmGpsMap.MapLayer):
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


GObject.type_register(_RenderCounterLayer)


class TestImageOrderAndLifecycle(unittest.TestCase):
	def setUp(self):
		self.osm = OsmGpsMap.Map(
			map_source=OsmGpsMap.MapSource_t.NULL,
			repo_uri="none://",
			tile_cache="none://",
			auto_download=False,
		)
		self.osm.set_center_and_zoom(0.0, 0.0, 4)
		self.window = Gtk.OffscreenWindow()
		self.window.set_default_size(200, 200)
		self.window.add(self.osm)
		self.window.show_all()
		self._flush()

		self.red = _solid_pixbuf(0xFF0000FF)
		self.green = _solid_pixbuf(0x00FF00FF)
		self.blue = _solid_pixbuf(0x0000FFFF)
		self.yellow = _solid_pixbuf(0xFFFF00FF)

	def tearDown(self):
		if self.window is not None:
			self.window.destroy()
			self.window = None
			self._flush()

	def _flush(self):
		ctx = GLib.MainContext.default()
		for _ in range(100):
			if not ctx.pending():
				break
			ctx.iteration(False)

	def _center_rgb(self, expected=None):
		pt = OsmGpsMap.MapPoint.new_degrees(0.0, 0.0)
		sx, sy = self.osm.convert_geographic_to_screen(pt)
		ix, iy = int(sx), int(sy)
		sample = None
		deadline = GLib.get_monotonic_time() + 1000000
		while GLib.get_monotonic_time() < deadline:
			self._flush()
			self.osm.queue_draw()
			self._flush()
			pixbuf = self.window.get_pixbuf()
			if (
				pixbuf is not None
				and 0 <= ix < pixbuf.get_width()
				and 0 <= iy < pixbuf.get_height()
			):
				sample = _pixel_rgb(pixbuf, ix, iy)
				if expected is None or sample == expected:
					return sample
			GLib.usleep(5000)
		return sample

	def test_equal_zorder_is_stable_fast_path(self):
		self.osm.image_add(0.0, 0.0, self.red)
		self.osm.image_add(0.0, 0.0, self.green)
		self.osm.image_add(0.0, 0.0, self.blue)
		self.assertEqual(self._center_rgb((0, 0, 255)), (0, 0, 255))

	def test_equal_zorder_remains_stable_after_sort(self):
		# Inserting a lower z-order after a higher one forces a sort;
		# equal-z images must still preserve insertion order.
		im_top = self.osm.image_add_z(0.0, 0.0, self.yellow, 5)
		self.osm.image_add_z(0.0, 0.0, self.red, 0)
		self.osm.image_add_z(0.0, 0.0, self.green, 0)
		self.osm.image_add_z(0.0, 0.0, self.blue, 0)
		self.assertEqual(self._center_rgb((255, 255, 0)), (255, 255, 0))

		self.assertTrue(self.osm.image_remove(im_top))
		self.assertEqual(self._center_rgb((0, 0, 255)), (0, 0, 255))

	def test_adjacent_and_mixed_zorders(self):
		# Regression for old (z1 - z2 + 1) comparator where z=0 vs z=1 returned 0.
		im_z1 = self.osm.image_add_z(0.0, 0.0, self.red, 1)
		im_z0 = self.osm.image_add_z(0.0, 0.0, self.green, 0)
		im_zm1 = self.osm.image_add_z(0.0, 0.0, self.blue, -1)
		im_z50 = self.osm.image_add_z(0.0, 0.0, self.yellow, 50)
		self.assertEqual(self._center_rgb((255, 255, 0)), (255, 255, 0))

		self.assertTrue(self.osm.image_remove(im_z50))
		self.assertEqual(self._center_rgb((255, 0, 0)), (255, 0, 0))

		self.assertTrue(self.osm.image_remove(im_z1))
		self.assertEqual(self._center_rgb((0, 255, 0)), (0, 255, 0))

		self.assertTrue(self.osm.image_remove(im_z0))
		self.assertEqual(self._center_rgb((0, 0, 255)), (0, 0, 255))

		self.assertTrue(self.osm.image_remove(im_zm1))
		self.assertFalse(self.osm.image_remove(im_zm1))

	def test_mutating_zorder_reorders_draw(self):
		im_red = self.osm.image_add_z(0.0, 0.0, self.red, 0)
		im_green = self.osm.image_add_z(0.0, 0.0, self.green, 1)
		self.assertEqual(self._center_rgb((0, 255, 0)), (0, 255, 0))

		im_red.set_property("z-order", 2)
		self.assertEqual(self._center_rgb((255, 0, 0)), (255, 0, 0))

		im_red.set_property("z-order", -5)
		self.assertEqual(self._center_rgb((0, 255, 0)), (0, 255, 0))

		# Mutate non-z property while keeping order intact.
		im_green.set_property("rotation", 90.0)
		self.assertEqual(self._center_rgb((0, 255, 0)), (0, 255, 0))

	def test_removed_image_stops_notifying_map(self):
		layer = _RenderCounterLayer()
		self.osm.layer_add(layer)
		im1 = self.osm.image_add(0.0, 0.0, self.red)
		im2 = self.osm.image_add(0.0, 0.0, self.green)
		self._flush()
		before_attached = layer.renders
		im1.set_property("z-order", 1)
		self._flush()
		self.assertGreater(layer.renders, before_attached)
		self.assertTrue(self.osm.image_remove(im1))
		self.osm.image_remove_all()
		self._flush()

		before = layer.renders
		im1.set_property("z-order", 10)
		im2.set_property("z-order", -10)
		im1.set_property("point", OsmGpsMap.MapPoint.new_degrees(1.0, 1.0))
		self._flush()
		self.assertEqual(layer.renders, before)

	def test_on_map_image_null_pixbuf_and_null_point_draw_safely(self):
		im_red = self.osm.image_add_z(0.0, 0.0, self.red, 0)
		im_top = self.osm.image_add_z(0.0, 0.0, self.green, 1)
		self.assertEqual(self._center_rgb((0, 255, 0)), (0, 255, 0))

		im_top.set_property("pixbuf", None)
		self.assertEqual(self._center_rgb((255, 0, 0)), (255, 0, 0))

		im_top.set_property("pixbuf", self.blue)
		self.assertEqual(self._center_rgb((0, 0, 255)), (0, 0, 255))

		im_top.set_property("point", None)
		self.assertEqual(self._center_rgb((255, 0, 0)), (255, 0, 0))

		self.assertTrue(self.osm.image_remove(im_top))
		self.assertTrue(self.osm.image_remove(im_red))

	def test_disposed_map_image_add_and_reentrant_remove_are_safe(self):
		# Re-entrant map dispose triggered while image_remove_all unrefs the last image ref.
		m2 = OsmGpsMap.Map(
			map_source=OsmGpsMap.MapSource_t.NULL,
			repo_uri="none://",
			tile_cache="none://",
			auto_download=False,
		)
		im_reent = m2.image_add(0.0, 0.0, self.blue)
		fired = []

		def _on_image_gone():
			fired.append(True)
			m2.run_dispose()

		im_reent.weak_ref(_on_image_gone)
		del im_reent
		m2.image_remove_all()
		self.assertEqual(fired, [True])

		# Mutating an image that was attached when the map was disposed,
		# and adding to an already-disposed map, must both stay clean.
		im = self.osm.image_add(0.0, 0.0, self.blue)
		self.window.destroy()
		self.window = None
		self.osm.run_dispose()
		self._flush()

		im.set_property("z-order", 20)
		im.set_property("pixbuf", None)
		im.set_property("point", OsmGpsMap.MapPoint.new_degrees(2.0, 2.0))
		im.set_property("point", OsmGpsMap.MapPoint.new_degrees(3.0, 3.0))

		detached = self.osm.image_add(0.0, 0.0, self.red)
		self.assertIsNotNone(detached)
		detached.set_property("z-order", 5)
		self.assertFalse(self.osm.image_remove(detached))

	def test_reentrant_pixbuf_replace_does_not_leak(self):
		im = OsmGpsMap.MapImage()
		self.assertIsNone(im.get_point())
		a = _solid_pixbuf(0xFF0000FF, size=2)
		b = _solid_pixbuf(0x00FF00FF, size=2)
		c = _solid_pixbuf(0x0000FFFF, size=2)
		im.set_property("pixbuf", a)
		reentered = []

		def _on_a_gone():
			reentered.append(True)
			im.set_property("pixbuf", b)

		a.weak_ref(_on_a_gone)
		del a
		self.assertEqual(b.__grefcount__, 1)
		im.set_property("pixbuf", c)
		self.assertEqual(reentered, [True])
		im.run_dispose()
		im.run_dispose()
		self.assertEqual(b.__grefcount__, 1)
		self.assertEqual(c.__grefcount__, 1)


if __name__ == '__main__':
	unittest.main()
