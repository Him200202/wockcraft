"""1.0.20: Seeds & Maps shipped empty in the built exe.

Root cause: SEEDS.md was not in PyInstaller's --add-data list, so
1.0.19 carried all 132 map pictures but no map data, and
seeds_catalog() silently returned an empty menu.  These tests
materialise the frozen _internal folder from the build script's own
--add-data declarations -- if a data file ever drops out of that
list again, this fails here instead of on Professor's PC.
"""
import json
import re
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'engine'))
from engine import app  # noqa: E402

HTML = (ROOT / 'ui' / 'index.html').read_text(encoding='utf-8')
BAT = (ROOT / 'scripts' / 'build_windows.bat').read_text(encoding='utf-8')
WF = (ROOT / '.github' / 'workflows'
      / 'build-windows-exe.yml').read_text(encoding='utf-8')


def build_internal(dest):
    """_internal exactly as PyInstaller gets it: only the --add-data
    entries declared in scripts/build_windows.bat."""
    pairs = re.findall(r'--add-data "%ROOT%\\([^";]+);([^"]+)"', BAT)
    assert pairs, 'no --add-data entries parsed'
    for src, where in pairs:
        s = ROOT / src.replace('\\', '/')
        d = dest if where == '.' else dest / where
        if s.is_dir():
            shutil.copytree(s, d)
        else:
            d.mkdir(parents=True, exist_ok=True)
            shutil.copy2(s, d / s.name)
    return dest


class FrozenLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.internal = build_internal(Path(cls.tmp.name) / '_internal')
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever,
                         daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.tmp.cleanup()

    def get(self, path):
        try:
            with urllib.request.urlopen(
                    'http://127.0.0.1:%d%s' % (self.port, path),
                    timeout=30) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def frozen(self):
        return mock.patch.multiple(app, ROOT=self.internal, TOKEN='')

    def test_build_declares_all_runtime_data(self):
        for need in ('SEEDS.md', 'ui', 'engine\\xbox_cloud\\windows'):
            self.assertIn('--add-data "%%ROOT%%\\%s;' % need, BAT)
        self.assertIn('BUILD FAILED: bundled data missing', BAT)
        self.assertIn('Verify bundled runtime data', WF)
        self.assertIn('SEEDS.md', WF)

    def test_frozen_internal_serves_75_maps_and_pictures(self):
        self.assertTrue((self.internal / 'SEEDS.md').is_file())
        self.assertEqual(
            len(list((self.internal / 'ui/art/maps').glob('*.jpg'))), 59)
        with self.frozen():
            status, body = self.get('/api/seeds')
            self.assertEqual(status, 200, body[:300])
            j = json.loads(body)
            self.assertEqual(len(j['entries']), 75)
            for e in [x for x in j['entries'] if x['kind']=='seed']:
                self.assertTrue(
                    (self.internal / 'ui'
                     / e['image'].lstrip('/')).is_file(), e['image'])
            status, body = self.get(j['entries'][0]['image'])
            self.assertEqual(status, 200)
            self.assertEqual(body[:2], b'\xff\xd8')  # JPEG
            status, body = self.get('/')
            self.assertEqual(status, 200)
            self.assertIn(b'panel-seeds', body)

    def test_missing_seeds_is_exact_error_not_empty_menu(self):
        with tempfile.TemporaryDirectory() as t:
            empty = Path(t) / '_internal'
            empty.mkdir()
            with mock.patch.multiple(app, ROOT=empty, TOKEN=''):
                with self.assertRaises(RuntimeError) as cm:
                    app.seeds_catalog()
                self.assertIn('SEEDS.md', str(cm.exception))
                self.assertIn('not found', str(cm.exception))
                status, body = self.get('/api/seeds')
                self.assertEqual(status, 500)
                err = json.loads(body)['error']
                self.assertIn(str(empty / 'SEEDS.md'), err)

    def test_empty_seeds_file_is_exact_error(self):
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / 'SEEDS.md').write_text('# nothing\n',
                                              encoding='utf-8')
            with mock.patch.object(app, 'ROOT', Path(t)):
                with self.assertRaises(RuntimeError) as cm:
                    app.seeds_catalog()
                self.assertIn('0 maps', str(cm.exception))


class LayoutTests(unittest.TestCase):
    def panel(self):
        a = HTML.index('id="panel-seeds"')
        return HTML[a:HTML.index('</section>', a)]

    def test_grid_first_custom_seed_bottom_no_wall_of_text(self):
        p = self.panel()
        order = [p.index(x) for x in ('id="seedSearch"', 'id="seedList"',
                                      'Custom seed', 'id="customSeed"',
                                      'id="mapList"')]
        self.assertEqual(order, sorted(order))
        self.assertIn('Pick a map — no download needed.', p)
        for gone in ('Standalone — no download needed. Pick a map from',
                     'Seeds can shift between game versions',
                     'only newly generated chunks change',
                     'every one has a picture'):
            self.assertNotIn(gone, HTML)
        self.assertIn('minmax(min(20rem,100%),1fr)', HTML)  # big cards

    def test_badge_75_and_exact_error_in_grid(self):
        self.assertIn('data-count="seeds">75</span>', HTML)
        self.assertEqual(len(app.seeds_catalog()['entries']), 75)
        for hook in ('Maps could not load: ', "/api/seeds failed: HTTP ",
                     "/api/seeds returned no maps", 'role="alert"',
                     'detailSeededName', 'detailSeededMode'):
            self.assertIn(hook, HTML)

    def test_version(self):
        self.assertEqual(app.VERSION, '1.0.26')
        self.assertIn('v1.0.26', HTML)


if __name__ == '__main__':
    unittest.main()
