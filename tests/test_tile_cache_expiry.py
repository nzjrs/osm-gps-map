#!/usr/bin/env python3
import os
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

from gi.repository import GdkPixbuf, GLib, Gtk, Soup, OsmGpsMap


def _png_bytes(rgba, size=256):
	pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, size, size)
	pixbuf.fill(rgba)
	ok, data = pixbuf.save_to_bufferv("png", [], [])
	assert ok
	return data


def _pixel_rgb(pixbuf, x, y):
	n_channels = pixbuf.get_n_channels()
	rowstride = pixbuf.get_rowstride()
	pixels = pixbuf.get_pixels()
	offset = y * rowstride + x * n_channels
	return (pixels[offset], pixels[offset + 1], pixels[offset + 2])


def _write_cached_tile(cache_dir, zoom, x, y, png_bytes, age_seconds):
	folder = os.path.join(cache_dir, str(zoom), str(x))
	os.makedirs(folder, exist_ok=True)
	path = os.path.join(folder, f"{y}.png")
	with open(path, "wb") as f:
		f.write(png_bytes)
	mtime = time.time() - age_seconds
	os.utime(path, (mtime, mtime))
	return path


class TestTileCacheExpiry(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.red_png = _png_bytes(0xFF0000FF)
		cls.blue_png = _png_bytes(0x0000FFFF)

	def setUp(self):
		self._old_debug_env = os.environ.pop("OSMGPSMAP_DEBUG_TILE_EXPIRY", None)
		self._tmpdir = tempfile.TemporaryDirectory()
		self.cache_dir = self._tmpdir.name
		self.windows = []
		self.servers = []

	def tearDown(self):
		for win in self.windows:
			win.destroy()
		self._flush(30)
		for srv in self.servers:
			srv.disconnect()
		self._tmpdir.cleanup()
		if self._old_debug_env is None:
			os.environ.pop("OSMGPSMAP_DEBUG_TILE_EXPIRY", None)
		else:
			os.environ["OSMGPSMAP_DEBUG_TILE_EXPIRY"] = self._old_debug_env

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

	def _start_server(self, handler):
		server = Soup.Server()
		server.add_handler("/", handler)
		server.listen_local(0, Soup.ServerListenOptions.IPV4_ONLY)
		self.servers.append(server)
		port = server.get_uris()[0].get_port()
		return server, port

	def _make_window(self, osm, size=256):
		osm.set_center_and_zoom(0.0, 0.0, 1)
		win = Gtk.OffscreenWindow()
		win.set_default_size(size, size)
		win.add(osm)
		win.show_all()
		self.windows.append(win)
		self._flush()
		return win

	def _sample_center(self, win, osm, expected=None, timeout_us=1500000):
		sample = None
		deadline = GLib.get_monotonic_time() + timeout_us
		while GLib.get_monotonic_time() < deadline:
			self._flush()
			osm.queue_draw()
			self._flush()
			pixbuf = win.get_pixbuf()
			if pixbuf is not None and pixbuf.get_width() > 64 and pixbuf.get_height() > 64:
				sample = _pixel_rgb(pixbuf, 64, 64)
				if expected is None or sample == expected:
					return sample
			GLib.usleep(5000)
		return sample

	def _seed_z1(self, age_seconds, png_bytes=None):
		data = self.red_png if png_bytes is None else png_bytes
		for x in (0, 1):
			for y in (0, 1):
				_write_cached_tile(self.cache_dir, 1, x, y, data, age_seconds)

	def test_default_expiry_zero_never_refreshes(self):
		self._seed_z1(10 * 86400)
		requests = []

		def handler(srv, msg, path, query):
			requests.append(path)
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("image/png", Soup.MemoryUse.COPY, self.blue_png)

		_, port = self._start_server(handler)
		osm = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=self.cache_dir,
			auto_download=True,
		)
		self.assertEqual(osm.get_property("tile-cache-expiry"), 0)
		win = self._make_window(osm)
		self.assertEqual(self._sample_center(win, osm, (255, 0, 0)), (255, 0, 0))
		self._spin_until(lambda: False, timeout_us=150000)
		self.assertEqual(requests, [])

	def test_non_osmf_expiry_refreshes_stale_and_swaps_tile(self):
		self._seed_z1(120)
		requests = []

		def handler(srv, msg, path, query):
			requests.append(path)
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("image/png", Soup.MemoryUse.COPY, self.blue_png)

		_, port = self._start_server(handler)
		osm = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=self.cache_dir,
			tile_cache_expiry=60,
			auto_download=True,
		)
		win = self._make_window(osm)
		self.assertEqual(self._sample_center(win, osm, (0, 0, 255)), (0, 0, 255))
		self.assertTrue(self._spin_until(lambda: osm.get_property("tiles-queued") == 0))
		self.assertTrue(len(requests) >= 1)

		# After fresh tiles land on disk and queue drains, further redraws must not re-fetch.
		count_after = len(requests)
		osm.set_center(0.0, 0.0)
		self._flush()
		self._spin_until(lambda: False, timeout_us=150000)
		self.assertEqual(len(requests), count_after)

	def test_non_osmf_fresh_tile_not_refreshed(self):
		self._seed_z1(10)
		requests = []

		def handler(srv, msg, path, query):
			requests.append(path)
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("image/png", Soup.MemoryUse.COPY, self.blue_png)

		_, port = self._start_server(handler)
		osm = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=self.cache_dir,
			tile_cache_expiry=60,
			auto_download=True,
		)
		win = self._make_window(osm)
		self.assertEqual(self._sample_center(win, osm, (255, 0, 0)), (255, 0, 0))
		self._spin_until(lambda: False, timeout_us=150000)
		self.assertEqual(requests, [])

	def test_failed_refresh_does_not_hammer_even_after_ram_eviction(self):
		self._seed_z1(120)
		# Seed 25 fresh z=4 tiles so zooming to z=4 exceeds max_tile_cache_size (20)
		# and evicts the z=1 tiles from RAM.
		for x in range(5):
			for y in range(5):
				_write_cached_tile(self.cache_dir, 4, x + 5, y + 5, self.blue_png, 5)
		requests = []

		def handler(srv, msg, path, query):
			requests.append(path)
			if path.startswith("/1/"):
				msg.set_status(Soup.Status.INTERNAL_SERVER_ERROR, None)
			else:
				msg.set_status(Soup.Status.OK, None)
				msg.set_response("image/png", Soup.MemoryUse.COPY, self.blue_png)

		_, port = self._start_server(handler)
		osm = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=self.cache_dir,
			tile_cache_expiry=60,
			auto_download=True,
		)
		win = self._make_window(osm)
		self.assertTrue(self._spin_until(lambda: len(requests) > 0 and osm.get_property("tiles-queued") == 0))
		z1_after_first = sum(1 for r in requests if r.startswith("/1/"))
		self.assertTrue(z1_after_first >= 1)

		# Stale tile remains visible and repeated redraws must not re-request.
		self.assertEqual(self._sample_center(win, osm, (255, 0, 0)), (255, 0, 0))
		for _ in range(3):
			osm.set_center(0.0, 0.0)
			self._flush()

		# Evict z=1 from RAM by viewing many z=4 tiles across a larger area, then return.
		osm.set_center_and_zoom(0.0, 0.0, 4)
		self._flush()
		self.assertTrue(self._spin_until(lambda: osm.get_property("tiles-queued") == 0))
		for lon in (-60.0, 0.0, 60.0, 120.0):
			osm.set_center(0.0, lon)
			self._flush()
			self.assertTrue(self._spin_until(lambda: osm.get_property("tiles-queued") == 0))

		osm.set_center_and_zoom(0.0, 0.0, 1)
		self.assertEqual(self._sample_center(win, osm, (255, 0, 0)), (255, 0, 0))
		self._spin_until(lambda: False, timeout_us=150000)
		self.assertEqual(sum(1 for r in requests if r.startswith("/1/")), z1_after_first)

	def test_corrupt_http_200_refresh_preserves_valid_cached_tile(self):
		self._seed_z1(120)
		requests = []

		def handler(srv, msg, path, query):
			requests.append(path)
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("text/html", Soup.MemoryUse.COPY, b"<html>captive portal</html>")

		_, port = self._start_server(handler)
		osm = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=self.cache_dir,
			tile_cache_expiry=60,
			auto_download=True,
		)
		win = self._make_window(osm)
		self.assertTrue(self._spin_until(lambda: len(requests) > 0 and osm.get_property("tiles-queued") == 0))
		self.assertEqual(self._sample_center(win, osm, (255, 0, 0)), (255, 0, 0))

		# Verify on-disk PNG was not overwritten by corrupt bytes (fresh map still decodes red).
		osm2 = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=self.cache_dir,
			tile_cache_expiry=0,
			auto_download=False,
		)
		win2 = self._make_window(osm2)
		self.assertEqual(self._sample_center(win2, osm2, (255, 0, 0)), (255, 0, 0))

	def test_truncated_png_refresh_preserves_valid_cached_tile(self):
		self._seed_z1(120)
		truncated = self.blue_png[:len(self.blue_png) * 2 // 3]
		requests = []

		def handler(srv, msg, path, query):
			requests.append(path)
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("image/png", Soup.MemoryUse.COPY, truncated)

		_, port = self._start_server(handler)
		osm = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=self.cache_dir,
			tile_cache_expiry=60,
			auto_download=True,
		)
		win = self._make_window(osm)
		self.assertTrue(self._spin_until(lambda: len(requests) > 0 and osm.get_property("tiles-queued") == 0))
		self.assertEqual(self._sample_center(win, osm, (255, 0, 0)), (255, 0, 0))

		# On-disk PNG must still be the original valid red tile.
		osm2 = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=self.cache_dir,
			tile_cache_expiry=0,
			auto_download=False,
		)
		win2 = self._make_window(osm2)
		self.assertEqual(self._sample_center(win2, osm2, (255, 0, 0)), (255, 0, 0))

	@unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "POSIX non-root chmod test")
	def test_unwritable_cache_refresh_does_not_loop(self):
		self._seed_z1(120)
		requests = []

		def handler(srv, msg, path, query):
			requests.append(path)
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("image/png", Soup.MemoryUse.COPY, self.blue_png)

		_, port = self._start_server(handler)
		z1_dirs = [os.path.join(self.cache_dir, "1", str(x)) for x in (0, 1)]
		for d in z1_dirs:
			os.chmod(d, 0o500)
		try:
			osm = OsmGpsMap.Map(
				repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
				tile_cache=self.cache_dir,
				tile_cache_expiry=60,
				auto_download=True,
			)
			win = self._make_window(osm)
			self.assertTrue(self._spin_until(lambda: len(requests) > 0 and osm.get_property("tiles-queued") == 0))
			first_count = len(requests)
			self._spin_until(lambda: False, timeout_us=250000)
			self.assertEqual(len(requests), first_count)
		finally:
			for d in z1_dirs:
				os.chmod(d, 0o700)

	def test_404_refresh_preserves_cached_tile_without_poisoning_download_maps(self):
		self._seed_z1(120)
		mode = ["404"]
		requests = []

		def handler(srv, msg, path, query):
			requests.append(path)
			if mode[0] == "404":
				msg.set_status(Soup.Status.NOT_FOUND, None)
			else:
				msg.set_status(Soup.Status.OK, None)
				msg.set_response("image/png", Soup.MemoryUse.COPY, self.blue_png)

		_, port = self._start_server(handler)
		osm = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=self.cache_dir,
			tile_cache_expiry=60,
			auto_download=True,
		)
		win = self._make_window(osm)
		self.assertTrue(self._spin_until(lambda: len(requests) > 0 and osm.get_property("tiles-queued") == 0))
		self.assertEqual(self._sample_center(win, osm, (255, 0, 0)), (255, 0, 0))

		# Once the server recovers, download_maps can still refresh (URI not poisoned in missing_tiles).
		mode[0] = "ok"
		pt1 = OsmGpsMap.MapPoint.new_degrees(40.0, -40.0)
		pt2 = OsmGpsMap.MapPoint.new_degrees(-40.0, 40.0)
		before = len(requests)
		osm.download_maps(pt1, pt2, 1, 1)
		self.assertTrue(self._spin_until(lambda: len(requests) >= before + 4 and osm.get_property("tiles-queued") == 0))
		osm.set_center(0.0, 0.0)
		self.assertEqual(self._sample_center(win, osm, (0, 0, 255)), (0, 0, 255))

	def test_cancelled_refresh_retries_after_pan_back(self):
		self._seed_z1(120)
		requests = []
		pending = []
		hold = [True]

		def handler(srv, msg, path, query):
			requests.append(path)
			if hold[0] and path.startswith("/1/"):
				srv.pause_message(msg)
				pending.append((srv, msg))
			else:
				msg.set_status(Soup.Status.OK, None)
				msg.set_response("image/png", Soup.MemoryUse.COPY, self.blue_png)

		_, port = self._start_server(handler)
		osm = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=self.cache_dir,
			tile_cache_expiry=60,
			auto_download=True,
		)
		win = self._make_window(osm)
		self.assertTrue(self._spin_until(lambda: len(pending) > 0))

		# Cancel in-flight refresh by zooming away, then resume and return.
		osm.set_zoom(2)
		self._flush()
		self.assertTrue(self._spin_until(lambda: osm.get_property("tiles-queued") == 0))
		hold[0] = False
		for srv, msg in pending:
			srv.unpause_message(msg)
		pending.clear()

		osm.set_zoom(1)
		self.assertEqual(self._sample_center(win, osm, (0, 0, 255)), (0, 0, 255))

	def test_osmf_clamps_short_expiry_and_host_variants(self):
		# Just under 7 days (7d - 60s) with expiry=3600 on OSMF variants must stay clamped -> 0 GETs.
		self._seed_z1(7 * 86400 - 60)
		requests = []

		def handler(srv, msg, path, query):
			requests.append(path)
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("image/png", Soup.MemoryUse.COPY, self.blue_png)

		_, port = self._start_server(handler)
		proxy = f"http://127.0.0.1:{port}"

		osmf_uris = (
			"http://tile.openstreetmap.org/#Z/#X/#Y.png",
			"http://a.tile.openstreetmap.org/#Z/#X/#Y.png",
			"http://#R.tile.openstreetmap.org/#Z/#X/#Y.png",
			"http://tile.openstreetmap.org:80/#Z/#X/#Y.png",
			"http://user@tile.openstreetmap.org/#Z/#X/#Y.png",
			"http://%74ile.openstreetmap.org/#Z/#X/#Y.png",
			"http://tile.openstreetmap.org#@other.org",
		)
		for uri in osmf_uris:
			with self.subTest(uri=uri):
				osm = OsmGpsMap.Map(
					repo_uri=uri,
					proxy_uri=proxy,
					tile_cache=self.cache_dir,
					tile_cache_expiry=3600,
					auto_download=True,
				)
				win = self._make_window(osm)
				self.assertEqual(self._sample_center(win, osm, (255, 0, 0)), (255, 0, 0))
				self._spin_until(lambda: False, timeout_us=100000)
				self.assertEqual(requests, [])
				self.assertEqual(osm.get_property("tiles-queued"), 0)

		# Built-in OPENSTREETMAP HTTPS source with local proxy guard also clamps.
		osm_builtin = OsmGpsMap.Map(
			map_source=OsmGpsMap.MapSource_t.OPENSTREETMAP,
			proxy_uri=proxy,
			tile_cache=self.cache_dir,
			tile_cache_expiry=3600,
			auto_download=True,
		)
		win_b = self._make_window(osm_builtin)
		self.assertEqual(self._sample_center(win_b, osm_builtin, (255, 0, 0)), (255, 0, 0))
		self.assertEqual(osm_builtin.get_property("tiles-queued"), 0)
		self.assertEqual(requests, [])

		# Path containing tile.openstreetmap.org on another host must NOT clamp.
		osm_other = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/tile.openstreetmap.org/#Z/#X/#Y.png",
			tile_cache=self.cache_dir,
			tile_cache_expiry=3600,
			auto_download=True,
		)
		win_o = self._make_window(osm_other)
		self.assertEqual(self._sample_center(win_o, osm_other, (0, 0, 255)), (0, 0, 255))
		self.assertTrue(self._spin_until(lambda: osm_other.get_property("tiles-queued") == 0))
		self.assertTrue(len(requests) >= 1)

	def test_osmf_refreshes_after_7_day_floor(self):
		# Just over 7 days (7d + 60s) with expiry=3600 (clamped to 7 days) must refresh once.
		self._seed_z1(7 * 86400 + 60)
		requests = []

		def handler(srv, msg, path, query):
			requests.append(path)
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("image/png", Soup.MemoryUse.COPY, self.blue_png)

		_, port = self._start_server(handler)
		osm = OsmGpsMap.Map(
			repo_uri="http://tile.openstreetmap.org/#Z/#X/#Y.png",
			proxy_uri=f"http://127.0.0.1:{port}",
			tile_cache=self.cache_dir,
			tile_cache_expiry=3600,
			auto_download=True,
		)
		win = self._make_window(osm)
		self.assertEqual(self._sample_center(win, osm, (0, 0, 255)), (0, 0, 255))
		self.assertTrue(self._spin_until(lambda: osm.get_property("tiles-queued") == 0))
		self.assertTrue(len(requests) >= 1)

	def test_osmf_debug_env_bypasses_7_day_clamp(self):
		self._seed_z1(120)
		requests = []

		def handler(srv, msg, path, query):
			requests.append(path)
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("image/png", Soup.MemoryUse.COPY, self.blue_png)

		_, port = self._start_server(handler)
		os.environ["OSMGPSMAP_DEBUG_TILE_EXPIRY"] = "1"
		osm = OsmGpsMap.Map(
			repo_uri="http://tile.openstreetmap.org/#Z/#X/#Y.png",
			proxy_uri=f"http://127.0.0.1:{port}",
			tile_cache=self.cache_dir,
			tile_cache_expiry=60,
			auto_download=True,
		)
		win = self._make_window(osm)
		self.assertEqual(self._sample_center(win, osm, (0, 0, 255)), (0, 0, 255))
		self.assertTrue(self._spin_until(lambda: osm.get_property("tiles-queued") == 0))
		self.assertTrue(len(requests) >= 1)

	def test_cache_disabled_never_reads_disk_or_triggers_expiry(self):
		requests = []

		def handler(srv, msg, path, query):
			requests.append(path)
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("image/png", Soup.MemoryUse.COPY, self.blue_png)

		_, port = self._start_server(handler)
		# Even if a bogus "(null)/1/0/0.png" exists in cwd, cache-disabled must ignore disk.
		old_cwd = os.getcwd()
		fake_dir = os.path.join(self.cache_dir, "(null)")
		_write_cached_tile(fake_dir, 1, 0, 0, self.red_png, 120)
		os.chdir(self.cache_dir)
		try:
			osm = OsmGpsMap.Map(
				repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
				tile_cache=OsmGpsMap.MAP_CACHE_DISABLED,
				tile_cache_expiry=1,
				auto_download=True,
			)
			win = self._make_window(osm)
			self.assertEqual(self._sample_center(win, osm, (0, 0, 255)), (0, 0, 255))
			self.assertTrue(self._spin_until(lambda: osm.get_property("tiles-queued") == 0))
			count_initial = len(requests)
			self.assertTrue(count_initial >= 1)

			# Wait > 1s and redraw: cache-disabled RAM tiles must not re-fetch.
			GLib.usleep(1100000)
			osm.set_center(0.0, 0.0)
			self._flush()
			self._spin_until(lambda: False, timeout_us=150000)
			self.assertEqual(len(requests), count_initial)
		finally:
			os.chdir(old_cwd)

	def test_download_maps_refreshes_stale_and_drops_ram_copy(self):
		self._seed_z1(120)
		requests = []

		def handler(srv, msg, path, query):
			requests.append(path)
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("image/png", Soup.MemoryUse.COPY, self.blue_png)

		_, port = self._start_server(handler)
		osm = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=self.cache_dir,
			tile_cache_expiry=0,
			auto_download=False,
		)
		win = self._make_window(osm)
		# Load stale red tiles into RAM cache first.
		self.assertEqual(self._sample_center(win, osm, (255, 0, 0)), (255, 0, 0))

		pt1 = OsmGpsMap.MapPoint.new_degrees(40.0, -40.0)
		pt2 = OsmGpsMap.MapPoint.new_degrees(-40.0, 40.0)

		# With expiry=0, download_maps skips existing files.
		osm.download_maps(pt1, pt2, 1, 1)
		self._flush()
		self.assertEqual(requests, [])

		# With expiry=60, download_maps re-downloads stale files and drops RAM copies.
		osm.set_property("tile-cache-expiry", 60)
		osm.download_maps(pt1, pt2, 1, 1)
		self.assertTrue(self._spin_until(lambda: len(requests) >= 4 and osm.get_property("tiles-queued") == 0))
		osm.set_center(0.0, 0.0)
		self.assertEqual(self._sample_center(win, osm, (0, 0, 255)), (0, 0, 255))

	def test_runtime_expiry_enable_triggers_refresh(self):
		self._seed_z1(120)
		requests = []

		def handler(srv, msg, path, query):
			requests.append(path)
			msg.set_status(Soup.Status.OK, None)
			msg.set_response("image/png", Soup.MemoryUse.COPY, self.blue_png)

		_, port = self._start_server(handler)
		osm = OsmGpsMap.Map(
			repo_uri=f"http://127.0.0.1:{port}/#Z/#X/#Y.png",
			tile_cache=self.cache_dir,
			tile_cache_expiry=0,
			auto_download=True,
		)
		win = self._make_window(osm)
		self.assertEqual(self._sample_center(win, osm, (255, 0, 0)), (255, 0, 0))
		self.assertEqual(requests, [])

		osm.set_property("tile-cache-expiry", 60)
		self.assertEqual(self._sample_center(win, osm, (0, 0, 255)), (0, 0, 255))
		self.assertTrue(self._spin_until(lambda: osm.get_property("tiles-queued") == 0))
		self.assertTrue(len(requests) >= 1)


if __name__ == '__main__':
	unittest.main()
