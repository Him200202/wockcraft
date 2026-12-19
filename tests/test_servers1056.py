"""1.0.56 Servers tab: curated/custom Bedrock servers joined from Xbox
through the bundled NetherNetProxy (MIT, pinned v0.2.1, built in CI).
Tests use a fake proxy binary/process -- no network, no real proxy."""
import io
import json
import tempfile
import unittest
from pathlib import Path

from engine import servers1056

ROOT = Path(__file__).resolve().parent.parent


class FakeResp:
    def __init__(self, payload):
        self._raw = json.dumps(payload).encode()

    def read(self, _n=-1):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeProc:
    def __init__(self, alive=True):
        self._alive = alive
        self.terminated = False

    def poll(self):
        return None if self._alive else 1

    def terminate(self):
        self.terminated = True
        self._alive = False

    def wait(self, timeout=None):
        return 0

    def kill(self):
        self._alive = False


class CuratedTest(unittest.TestCase):
    def test_curated_addresses_and_no_hypixel(self):
        by_name = {s['name']: s for s in servers1056.CURATED}
        self.assertEqual(by_name['DonutSMP']['address'], 'donutsmp.net')
        self.assertEqual(by_name['OPBlocks']['address'],
                         'bedrock.opblocks.com')
        self.assertEqual(by_name['Mineplex']['address'],
                         'play.mineplex.com')
        for s in servers1056.CURATED:
            self.assertEqual(s['port'], 19132)
            self.assertNotIn('hypixel', s['name'].lower())
            self.assertNotIn('hypixel', s['address'])
        # 24 listed: verified live 2026-12-18 (/v1/join answered)
        # AND a real image fetch succeeds (Professor: only use
        # ones with real images). No-answer and no-image
        # candidates are not listed.
        self.assertEqual(len(servers1056.CURATED), 24)
        for dropped in ('PikaNetwork', 'Hyperlands', 'EarthMC',
                        'EnchantedMC', 'MellowCraft', 'Venity'):
            self.assertNotIn(dropped, by_name)
        # Rescued via other official domains / icon paths.
        self.assertEqual(by_name['DonutSMP']['image_sites'],
                         ['rules.donutsmp.net'])
        self.assertEqual(by_name['Zeqa']['image_sites'],
                         ['store.zeqa.net'])
        for f in servers1056.FEATURED:
            self.assertTrue(f['site'], f['name'])
        # HTTPS only where it actually answered on 2026-12-18.
        for name in ('DonutSMP', 'ManaCube', 'Complex', 'TalonMC',
                     'Mineplex', 'NetherGames', 'VortexNetwork',
                     'CherryCraft', 'BlockRealms'):
            self.assertTrue(by_name[name]['https'], name)
        for name in ('OPBlocks', 'AkumaMC', 'JartexNetwork', 'Zeqa'):
            self.assertFalse(by_name[name]['https'], name)
        for srv in servers1056.CURATED:
            self.assertTrue(srv['site'])

    def test_proxy_pin(self):
        self.assertEqual(servers1056.PROXY_VERSION, 'v0.2.1')
        wf = (ROOT / '.github/workflows/build-windows-exe.yml').read_text()
        self.assertIn('FlowLabsWorks/NetherNetProxy', wf)
        self.assertIn('ref: v0.2.1', wf)
        self.assertIn('nethernet-proxy.exe', wf)
        self.assertIn('NetherNetProxy',
                      (ROOT / 'NOTICE').read_text())
        self.assertIn('NetherNetProxy',
                      (ROOT / 'CREDITS.md').read_text())
        self.assertTrue(
            (ROOT / 'licenses/NETHERNETPROXY-LICENSE.txt').is_file())


class ValidateTest(unittest.TestCase):
    def test_good_and_bad(self):
        s = servers1056.validate_server(
            {'name': 'X', 'address': 'Play.Example.com', 'port': '19133'})
        self.assertEqual(s['address'], 'play.example.com')
        self.assertEqual(s['port'], 19133)
        for bad in ({'address': 'http://x.com'}, {'address': 'x.com:19132'},
                    {'address': ''}, {'address': 'a b.com'},
                    {'address': 'x.com', 'port': 0},
                    {'address': 'x.com', 'port': 'nope'}):
            with self.assertRaises(ValueError):
                servers1056.validate_server(bad)


class CheckTest(unittest.TestCase):
    def test_online_https_first_when_hinted(self):
        seen = []

        def opener(req, timeout=None):
            seen.append(req.full_url)
            return FakeResp({'name': '§cDonut', 'version': '26.70',
                             'players': 5, 'maxPlayers': 10})

        r = servers1056.check_server('donutsmp.net', 19132,
                                     https_hint=True, opener=opener)
        self.assertTrue(r['online'])
        self.assertTrue(r['https'])
        self.assertEqual(r['name'], 'Donut')  # colour codes stripped
        self.assertTrue(seen[0].startswith('https://'))

    def test_http_only_and_dead(self):
        def opener(req, timeout=None):
            if req.full_url.startswith('https://'):
                raise OSError('no tls')
            return FakeResp({'name': 'OP', 'version': '26.70',
                             'players': 1, 'maxPlayers': 2})

        r = servers1056.check_server('bedrock.opblocks.com',
                                     opener=opener)
        self.assertTrue(r['online'])
        self.assertFalse(r['https'])

        def dead(req, timeout=None):
            raise OSError('refused')

        r = servers1056.check_server('mp.mc-complex.com', opener=dead)
        self.assertFalse(r['online'])
        self.assertIn('No NetherNet answer', r['detail'])


class StoreTest(unittest.TestCase):
    def test_custom_and_favorites_persist(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'servers.json'
            store = servers1056.ServerStore(path)
            store.save_custom({'name': 'Mine', 'address': 'play.x.com',
                               'port': 19132})
            store.toggle_favorite({'address': 'play.x.com', 'port': 19132})
            again = servers1056.ServerStore(path).state()
            self.assertEqual(again['custom'][0]['name'], 'Mine')
            self.assertEqual(again['favorites'], ['play.x.com:19132'])
            store.delete_custom({'address': 'play.x.com', 'port': 19132})
            self.assertEqual(store.state(),
                             {'custom': [], 'favorites': []})


class ProxyTest(unittest.TestCase):
    def test_config_multiple_worlds(self):
        cfg = servers1056.proxy_config([
            {'name': 'A', 'address': 'a.com', 'port': 19132,
             'https': True},
            {'name': 'B', 'address': 'b.com', 'port': 19133}])
        self.assertEqual(cfg['bind'], ':7551')
        self.assertEqual(len(cfg['worlds']), 2)
        self.assertTrue(cfg['worlds'][0]['https'])
        with self.assertRaises(ValueError):
            servers1056.proxy_config([])

    def test_missing_binary_plain_error(self):
        with tempfile.TemporaryDirectory() as td:
            mgr = servers1056.ProxyManager(Path(td), Path(td))
            self.assertFalse(mgr.status()['proxyFound'])
            self.assertIn('missing', mgr.status()['detail'])
            with self.assertRaises(ValueError):
                mgr.start([{'address': 'a.com', 'port': 19132}])

    def test_start_stop_with_fake_proxy(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / servers1056.PROXY_BINARY).write_bytes(b'fake')
            calls = []

            def popen(cmd, **kw):
                calls.append(cmd)
                return FakeProc(alive=True)

            mgr = servers1056.ProxyManager(root, root / 'data',
                                           popen=popen)
            st = mgr.start([
                {'name': 'DonutSMP', 'address': 'donutsmp.net',
                 'port': 19132, 'https': True},
                {'name': 'Mine', 'address': 'play.x.com', 'port': 19133}])
            self.assertTrue(st['running'])
            self.assertEqual(len(st['servers']), 2)
            self.assertIn('LAN Games', st['detail'])
            self.assertIn('twice', st['detail'])
            cfg = json.loads(
                (root / 'data/nethernet-proxy-config.json').read_text())
            self.assertEqual([w['host'] for w in cfg['worlds']],
                             ['donutsmp.net', 'play.x.com'])
            self.assertTrue(calls[0][0].endswith(
                servers1056.PROXY_BINARY))
            st = mgr.stop()
            self.assertFalse(st['running'])

    def test_proxy_dying_straight_away_is_plain_error(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / servers1056.PROXY_BINARY).write_bytes(b'fake')
            mgr = servers1056.ProxyManager(
                root, root / 'data',
                popen=lambda cmd, **kw: FakeProc(alive=False))
            with self.assertRaises(ValueError):
                mgr.start([{'address': 'a.com', 'port': 19132}])


class ImageTest(unittest.TestCase):
    PNG = b'\x89PNG\r\n\x1a\n' + b'0' * 64 + b'IEND'

    def test_site_for(self):
        self.assertEqual(servers1056.site_for('bedrock.opblocks.com'),
                         'opblocks.com')
        self.assertEqual(servers1056.site_for('play.x.com', 'x.com'),
                         'x.com')
        self.assertIsNone(servers1056.site_for('bad host'))

    def test_image_type_rejects_html_and_svg(self):
        self.assertEqual(servers1056.image_type(self.PNG)[0],
                         'image/png')
        self.assertIsNone(servers1056.image_type(
            b'<!DOCTYPE html>' + b'x' * 64))
        self.assertIsNone(servers1056.image_type(
            b'<svg xmlns="x">' + b'x' * 64))
        # Truncated PNG (no IEND) refused.
        self.assertIsNone(servers1056.image_type(
            b'\x89PNG\r\n\x1a\n' + b'0' * 64))

    def test_fetch_order_favicon_then_apple_then_og(self):
        seen = []

        class Resp:
            def __init__(self, raw):
                self._raw = raw
            def read(self, _n=-1):
                return self._raw
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def opener(req, timeout=None):
            seen.append(req.full_url)
            if req.full_url.endswith('/favicon.ico'):
                return Resp(b'<!DOCTYPE html>' + b'x' * 64)
            if req.full_url.endswith('/apple-touch-icon.png'):
                return Resp(self.PNG)
            raise OSError('no')

        found = servers1056.fetch_server_image('example.com',
                                               opener=opener)
        self.assertEqual(found[1], 'image/png')
        self.assertTrue(found[2].endswith('/apple-touch-icon.png'))
        self.assertTrue(seen[0].endswith('/favicon.ico'))

    def test_cache_hit_and_miss(self):
        calls = []

        class Resp:
            def read(self, _n=-1):
                return ImageTest.PNG
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def opener(req, timeout=None):
            calls.append(req.full_url)
            return Resp()

        with tempfile.TemporaryDirectory() as td:
            cache = servers1056.ServerImageCache(td, opener=opener)
            first = cache.get('bedrock.example.com')
            self.assertEqual(first[1], 'image/png')
            n = len(calls)
            self.assertEqual(cache.get('bedrock.example.com'), first)
            self.assertEqual(len(calls), n)  # served from PC cache

            def dead(req, timeout=None):
                raise OSError('no')
            miss = servers1056.ServerImageCache(
                td + '/m', opener=dead)
            self.assertIsNone(miss.get('play.dead.example.com'))
            self.assertIsNone(miss.get('play.dead.example.com'))


class UiTest(unittest.TestCase):
    def test_servers_tab_in_edit_with_xbox_on_copy(self):
        html = (ROOT / 'ui/index.html').read_text(encoding='utf-8')
        # 5th editor tab, after Import, standalone (no sign-in/world).
        self.assertIn('data-tab="servers"', html)
        self.assertIn('id="panel-servers"', html)
        self.assertLess(html.index('data-tab="import"'),
                        html.index('data-tab="servers"'))
        self.assertIn("STANDALONE_TABS=['import','servers']", html)
        # Professor: short numbered tutorial, no wall of text.
        self.assertIn('class="srv-how"', html)
        self.assertIn('Xbox on Minecraft', html)
        self.assertIn('same Wi-Fi as this PC. Game Pass needed.',
                      html)
        self.assertIn('Allow</b> the Windows Firewall prompt', html)
        self.assertIn('Play &gt; Worlds &gt; LAN Games', html)
        self.assertIn('connects twice', html)
        self.assertIn('Unofficial — may break on Minecraft updates.',
                      html)
        self.assertNotIn('opposite of editing', html)
        # Join popup: live dot, image+name, Stop, keep-running
        # pill when minimized.
        self.assertIn('id="srvLiveModal"', html)
        self.assertIn('Server is live on your WiFi', html)
        self.assertIn('srv-live-dot', html)
        self.assertIn('id="srvLiveStop"', html)
        self.assertIn('id="srvLivePill"', html)
        self.assertIn('srvShowLive([s])', html)
        self.assertIn('srvShowLive(favs)', html)
        self.assertIn('BCMain', html)
        self.assertIn('broken / not working as intended since '
                      'Minecraft 26.70', html)
        self.assertIn('Featured — already in game', html)
        self.assertNotIn('Hypixel', html)
        # Professor: button is "Join all", no Advertise wording.
        self.assertIn('>Join all</button>', html)
        self.assertNotIn('Advertise', html)
        # Images fetched runtime, search, letter-tile fallback.
        self.assertIn('/api/servers/image', html)
        self.assertIn('srv-tile', html)
        self.assertIn('id="srvSearch"', html)
        self.assertIn('image_sites', html)


if __name__ == '__main__':
    unittest.main()
