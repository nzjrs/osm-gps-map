#!/usr/bin/env python3
import os
import re
import tempfile
import time
import unittest

if os.name == "nt":
	os.environ.setdefault("GIO_USE_PROXY_RESOLVER", "dummy")

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('Soup', '3.0')
gi.require_version('OsmGpsMap', '1.0')

from gi.repository import GdkPixbuf, GLib, Soup, OsmGpsMap


def _png_bytes(rgba, size=256):
	pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, size, size)
	pixbuf.fill(rgba)
	ok, data = pixbuf.save_to_bufferv("png", [], [])
	assert ok
	return data


class TestUriExpansion(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.tile_png = _png_bytes(0x336699FF)

	def setUp(self):
		self._tmpdir = tempfile.TemporaryDirectory()
		self.cache_dir = self._tmpdir.name
		self.servers = []

	def tearDown(self):
		self._flush(100)
		for srv in self.servers:
			srv.disconnect()
		self._tmpdir.cleanup()

	def _flush(self, limit=200):
		ctx = GLib.MainContext.default()
		for _ in range(limit):
			if not ctx.pending():
				break
			ctx.iteration(False)

	def _spin_until(self, pred, timeout_us=2000000):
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

	def _start_server(self, paths):
		def _handler(_srv, msg, path, _query):
			paths.append(path)
			msg.set_status(200, "OK")
			msg.set_response("image/png", Soup.MemoryUse.COPY, self.tile_png)

		server = Soup.Server()
		server.add_handler("/", _handler)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.servers.append(server)
		return server, server.get_uris()[0].get_port()

	def test_01_all_uri_markers_exact_expansion(self):
		paths_a = []
		_srv_a, port_a = self._start_server(paths_a)
		cache_a = os.path.join(self.cache_dir, "a")

		# Repeated #Z, #X, #Y, and #S (max_zoom - zoom)
		osm_a = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port_a}/z#Z/x#X/y#Y/s#S/#Z_#X-#Y_#S.png",
			tile_cache=cache_a,
			auto_download=False,
			max_zoom=18,
		)
		pt1 = OsmGpsMap.MapPoint.new_degrees(10.0, 10.0)
		pt2 = OsmGpsMap.MapPoint.new_degrees(10.0, 10.0)
		osm_a.download_maps(pt1, pt2, 3, 3)
		self.assertTrue(self._spin_until(lambda: osm_a.get_property("tiles-queued") == 0 and len(paths_a) >= 1))
		# At zoom 3, (lat=10, lon=10) -> tile x=4, y=3; max_zoom=18 -> s=15
		self.assertEqual(paths_a, ["/z3/x4/y3/s15/3_4-3_15.png"])
		self.assertTrue(os.path.isfile(os.path.join(cache_a, "3", "4", "3.png")))
		osm_a.run_dispose()

		paths_b = []
		_srv_b, port_b = self._start_server(paths_b)
		cache_b = os.path.join(self.cache_dir, "b")

		# Repeated #Q, #W (quadtrees), plus random shard #R
		osm_b = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port_b}/r#R/q#Q/w#W/#Q_#W.png",
			tile_cache=cache_b,
			auto_download=False,
		)
		osm_b.download_maps(pt1, pt2, 2, 2)
		self.assertTrue(self._spin_until(lambda: osm_b.get_property("tiles-queued") == 0 and len(paths_b) >= 1))
		# At zoom 2, (lat=10, lon=10) -> tile x=2, y=1:
		# bit1 (x=1,y=0) -> 'r'/'1'; bit0 (x=0,y=1) -> 't'/'2' => Q='trt', W='12'
		self.assertEqual(len(paths_b), 1)
		self.assertRegex(paths_b[0], r"^/r[0-3]/qtrt/w12/trt_12\.png$")
		osm_b.run_dispose()

	def test_02_bulk_uri_expansion_queue_perf(self):
		paths = []
		_srv, port = self._start_server(paths)
		cache_c = os.path.join(self.cache_dir, "c")

		osm = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/z#Z/x#X/y#Y/s#S/#Z_#X-#Y_#S.png",
			tile_cache=cache_c,
			auto_download=False,
			max_zoom=19,
		)
		# Zoom 6: 64x64 world; span ~32x32 = ~1024 tiles
		pt1 = OsmGpsMap.MapPoint.new_degrees(60.0, -90.0)
		pt2 = OsmGpsMap.MapPoint.new_degrees(-60.0, 90.0)

		t0 = time.perf_counter()
		osm.download_maps(pt1, pt2, 6, 6)
		t_queue = (time.perf_counter() - t0) * 1000.0

		queued = osm.get_property("tiles-queued")
		self.assertGreater(queued, 500)
		osm.download_cancel_all()
		self.assertTrue(self._spin_until(lambda: osm.get_property("tiles-queued") == 0, timeout_us=5000000))
		osm.run_dispose()

		print(f"\nPERF uri_expansion_queue({queued} tiles): {t_queue:.2f} ms")


if __name__ == '__main__':
	unittest.main()
