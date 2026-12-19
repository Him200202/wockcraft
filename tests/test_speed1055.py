"""1.0.55 fastest-to-fix speed wins: LevelDB player scans copy only
player values, world-meta cache loads/saves once per list, Import
Package intermediate zips are stored not recompressed, dead .b64 /
WebView2 .xml bundle weight dropped at packaging."""
import io, json, os, sys, tempfile, unittest, zipfile
os.environ.setdefault('WOCKCRAFT_TOKEN', 'test-token-123')
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app, leveldb_player as L
from engine import import_package1054 as ip


class FakeIterDB:
    """matching_items logic against a fake iterator surface is covered
    by the native test when the DLL/.so exists; here we prove the
    callers use it and digest_except is untouched."""
    pass


class T(unittest.TestCase):
    def test_version(self):
        self.assertEqual(app.VERSION, '1.0.58')
        html = (ROOT / 'ui/index.html').read_text(encoding='utf-8')
        self.assertIn('v1.0.58', html)

    def test_leveldb_scan_paths(self):
        src = (ROOT / 'engine/leveldb_player.py').read_text(encoding='utf-8')
        self.assertIn('def matching_items', src)
        self.assertIn('db.matching_items(', src)
        self.assertIn('db.key_count()', src)
        # digest proof unchanged: still full items() pass
        self.assertIn('for key, value in self.items():', src)
        # no player scan copies every value any more
        self.assertNotIn('for k, v in db.items()', src)
        self.assertNotIn('sum(1 for _k, _v in db.items())', src)

    def test_native_matching_items_identical(self):
        if not L.find_native_library():
            self.skipTest('no native leveldb library in this env')
        with tempfile.TemporaryDirectory() as tmp:
            with L._NativeDB(Path(tmp) / 'db', create_if_missing=True) as db:
                db.put(b'~local_player', b'player-bytes')
                db.put(b'player_server_x', b'other-player')
                db.put(b'\x00chunk1', b'x' * 100000)
                db.put(b'actorprefix1', b'y' * 5000)
                pairs, total = db.matching_items(
                    lambda k: bool(L._PLAYER_KEY.match(k)))
                self.assertEqual(total, 4)
                self.assertEqual(dict(pairs), {
                    b'~local_player': b'player-bytes',
                    b'player_server_x': b'other-player'})
                self.assertEqual(db.key_count(), 4)
                # identical to the old full scan filtered the same way
                old = {k: v for k, v in db.items() if L._PLAYER_KEY.match(k)}
                self.assertEqual(dict(pairs), old)
                # digest proof still covers every other key/value
                count, digest = db.digest_except(b'~local_player')
                self.assertEqual(count, 3)

    def test_meta_cache_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_data = app.DATA
            app.DATA = Path(tmp)
            try:
                cache = app._meta_cache_load()
                self.assertEqual(cache, {})
                self.assertTrue(app._meta_cache_put(
                    'c1', 't1', {'metaKnown': True, 'name': 'A'}, cache))
                self.assertTrue(app._meta_cache_put(
                    'c2', 't2', {'metaKnown': True, 'name': 'B'}, cache))
                # staged only: nothing on disk until the one save
                self.assertFalse(app._meta_cache_path().exists())
                app._meta_cache_save(cache)
                on_disk = json.loads(app._meta_cache_path().read_text())
                self.assertEqual(sorted(on_disk), ['c1', 'c2'])
                loaded = app._meta_cache_load()
                self.assertEqual(
                    app._meta_cache_get('c1', 't1', loaded)['name'], 'A')
                self.assertIsNone(app._meta_cache_get('c1', 'stale', loaded))
                self.assertFalse(app._meta_cache_put(
                    'c3', 't3', {'metaKnown': False}, loaded))
                # single-call path still saves immediately
                self.assertTrue(app._meta_cache_put(
                    'c4', 't4', {'metaKnown': True, 'name': 'D'}))
                self.assertIn('c4', app._meta_cache_load())
            finally:
                app.DATA = old_data

    def test_zip_stored_same_entries(self):
        files = {'level.dat': b'x' * 5000, 'db/CURRENT': b'MANIFEST-1\n',
                 'a/b.txt': b'hello'}
        payload = ip._zip_bytes(files)
        with zipfile.ZipFile(io.BytesIO(payload)) as z:
            self.assertEqual(z.namelist(), sorted(files))
            for info in z.infolist():
                self.assertEqual(info.compress_type, zipfile.ZIP_STORED)
                self.assertEqual(z.read(info.filename), files[info.filename])

    def test_bundle_dead_weight(self):
        build = (ROOT / 'scripts/build_windows.bat').read_text(encoding='utf-8')
        pkg = (ROOT / 'scripts/package_windows_app.bat').read_text(encoding='utf-8')
        self.assertIn('del /s /q', build); self.assertIn('*.b64', build)
        self.assertIn('Microsoft.Web.WebView2.*.xml', pkg)
        # carriers stay in the repo (workflow restores binaries from them)
        self.assertTrue((ROOT / 'ui/art/wockcraft-banner.jpg.b64').is_file())
        # runtime never loads .b64
        for f in ('engine/app.py', 'ui/index.html'):
            self.assertNotRegex((ROOT / f).read_text(encoding='utf-8'), r"\.b64[\"']")


if __name__ == '__main__':
    unittest.main()
