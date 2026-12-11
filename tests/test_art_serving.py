import os, re, sys, threading, unittest, urllib.request, urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path

os.environ['WOCKCRAFT_TOKEN'] = 'test-token-123'
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'engine'))
from engine import app

ROOT = Path(__file__).resolve().parent.parent

class ArtServingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def get(self, path, headers=None):
        req = urllib.request.Request(
            'http://127.0.0.1:%d%s' % (self.port, path), headers=headers or {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def test_img_srcs_resolve_and_serve_with_cookie(self):
        html = (ROOT / 'ui' / 'index.html').read_text(encoding='utf-8')
        srcs = sorted(set(re.findall(r'(?:src|href)="(/art/[^"]+)"', html)))
        self.assertIn('/art/wockcraft-banner.jpg', srcs)
        self.assertIn('/art/icon.png', srcs)
        for src in srcs:
            self.assertTrue((ROOT / 'ui' / src.lstrip('/')).is_file(), src)
        # No token anywhere: refused (packaged-app bug was imgs hitting this).
        status, _, _ = self.get('/art/wockcraft-banner.jpg')
        self.assertEqual(status, 403)
        # Shell entry point sets the session cookie...
        status, headers, _ = self.get('/?sg_token=test-token-123')
        self.assertEqual(status, 200)
        cookie = headers.get('Set-Cookie', '')
        self.assertIn('wockcraft_token=test-token-123', cookie)
        # ...which authenticates banner, icon, and API like a browser would.
        for src in srcs:
            status, _, body = self.get(src, {'Cookie': cookie.split(';')[0]})
            self.assertEqual(status, 200, src)
            self.assertGreater(len(body), 100, src)
        status, _, _ = self.get('/api/state', {'Cookie': cookie.split(';')[0]})
        self.assertEqual(status, 200)

    def test_world_preview_serves_with_cookie_only(self):
        jpeg = b'\xff\xd8\xff\xe0' + b'x' * 100
        old = app.SESSION.get('previews')
        app.SESSION['previews'] = {'w1,savedgame': (jpeg, 'image/jpeg')}
        try:
            path = '/api/world-preview?container=w1%2Csavedgame'
            status, _, _ = self.get(path)
            self.assertEqual(status, 403)
            status, headers, _ = self.get('/?sg_token=test-token-123')
            cookie = headers['Set-Cookie'].split(';')[0]
            status, headers, body = self.get(path, {'Cookie': cookie})
            self.assertEqual(status, 200)
            self.assertEqual(headers.get('Content-Type'), 'image/jpeg')
            self.assertEqual(body, jpeg)
            status, _, _ = self.get('/api/world-preview?container=nope',
                                    {'Cookie': cookie})
            self.assertEqual(status, 404)
        finally:
            app.SESSION['previews'] = old or {}

    def test_item_thumbnails_serve_and_traversal_refused(self):
        html = (ROOT / 'ui' / 'index.html').read_text(encoding='utf-8')
        srcs = sorted(set(re.findall(r'src="(/art/items/[a-z0-9_]+\.png)"', html)))
        self.assertGreater(len(srcs), 40)
        for src in srcs:
            self.assertTrue((ROOT / 'ui' / src.lstrip('/')).is_file(), src)
        status, _, _ = self.get(srcs[0])
        self.assertEqual(status, 403)
        status, headers, _ = self.get('/?sg_token=test-token-123')
        cookie = headers.get('Set-Cookie', '').split(';')[0]
        for src in srcs[:5]:
            status, headers, body = self.get(src, {'Cookie': cookie})
            self.assertEqual(status, 200, src)
            self.assertEqual(headers.get('Content-Type'), 'image/png')
            self.assertTrue(body.startswith(b'\x89PNG'), src)
        for bad in ('/art/items/../icon.png', '/art/items/nope.png',
                    '/art/items/Diamond_Sword.png'):
            status, _, _ = self.get(bad, {'Cookie': cookie})
            self.assertEqual(status, 404, bad)

if __name__ == '__main__':
    unittest.main()
