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

    def test_frozen_internal_zero_maps_import_panel(self):
        self.assertTrue((self.internal / 'SEEDS.md').is_file())
        self.assertEqual(
            len(list((self.internal / 'ui/art/maps').glob('*.jpg'))), 0)
        with self.frozen():
            status, _body = self.get('/api/seeds')
            self.assertEqual(status, 404)  # cards/API gone in 1.0.29
            status, body = self.get('/')
            self.assertEqual(status, 200)
            self.assertIn(b'panel-import', body)
            self.assertNotIn(b'panel-seeds', body)


class LayoutTests(unittest.TestCase):
    def panel(self):
        a = HTML.index('id="panel-import"')
        return HTML[a:HTML.index('</section>', a)]

    def test_import_order(self):
        p = self.panel()
        order = [p.index(x) for x in ('id="importFile"', 'id="mapSites"',
                                      'id="packFile"', 'id="textureSites"',
                                      'id="addonSites"',
                                      'id="structureFile"',
                                      'id="customSeed"')]
        self.assertEqual(order, sorted(order))
        self.assertIn('$maps -ne 0', WF)
        self.assertIn('"%MAPS%"=="0"', BAT)

    def test_version(self):
        self.assertEqual(app.VERSION, '1.0.32')
        self.assertIn('v1.0.32', HTML)


if __name__ == '__main__':
    unittest.main()
