import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import minecraft
from engine.minecraft import Tag, INT, LONG, BYTE, STRING

def level(game_type=0, **extra):
    root = {'LevelName': Tag(STRING, 'Mode World'),
            'GameType': Tag(INT, game_type), 'Difficulty': Tag(INT, 3),
            'commandsEnabled': Tag(BYTE, 0),
            'LastPlayed': Tag(LONG, 1765000000)}
    root.update(extra)
    return minecraft.build_level_dat(10, root)

class ModeSummaryTests(unittest.TestCase):
    def test_each_mode_label(self):
        for gt, label in ((0, 'Survival'), (1, 'Creative'),
                          (2, 'Adventure'), (5, 'Default'),
                          (6, 'Spectator')):
            s = minecraft.world_summary(level(gt))
            self.assertEqual(s['gameMode'], label, gt)
            self.assertFalse(s['isHardcore'])
    def test_hardcore_is_is_hardcore_byte_on_survival(self):
        s = minecraft.world_summary(level(0, IsHardcore=Tag(BYTE, 1)))
        self.assertEqual(s['gameMode'], 'Hardcore')
        self.assertTrue(s['isHardcore'])
        self.assertEqual(s['difficultyLabel'], 'Hard')
    def test_unknown_and_missing_game_type(self):
        self.assertIn('Unknown mode', minecraft.world_summary(level(9))['gameMode'])
        root = {'LevelName': Tag(STRING, 'No Mode')}
        s = minecraft.world_summary(minecraft.build_level_dat(10, root))
        self.assertIsNone(s['gameMode'])
    def test_cheats_and_last_played(self):
        s = minecraft.world_summary(level(1, commandsEnabled=Tag(BYTE, 1)))
        self.assertTrue(s['cheatsEnabled'])
        self.assertEqual(s['lastPlayed'], 1765000000)
        s = minecraft.world_summary(level(0, cheatsEnabled=Tag(BYTE, 1)))
        self.assertTrue(s['cheatsEnabled'])

JPEG = b'\xff\xd8\xff' + b'x' * 100
class ListMetaTests(unittest.TestCase):
    def _storage(self, level_data, broken_level=False):
        atoms = [{'name': 'level.dat', 'atom': '11111111-1111-1111-1111-111111111111,binary',
                  'size': len(level_data)},
                 {'name': 'world_icon.jpeg', 'atom': '22222222-2222-2222-2222-222222222222,binary',
                  'size': len(JPEG)},
                 {'name': 'db/000001.log', 'atom': '33333333-3333-3333-3333-333333333333,binary', 'size': 5000}]
        class Fake:
            def manifest(self, name):
                return {'atoms': [dict(a) for a in atoms]}, None
            def download(self, atom):
                if atom.startswith('1111'):
                    if broken_level: raise RuntimeError('nope')
                    return level_data
                return JPEG if atom.startswith('2222') else b'x' * 5000
        return Fake()
    def test_fetch_world_meta_mode_size_thumbnail(self):
        from engine import app
        old = app.SESSION.get('previews')
        try:
            app.SESSION['previews'] = {}
            data = level(1)
            meta = app.fetch_world_meta(self._storage(data), 'w1,savedgame')
            self.assertTrue(meta['metaKnown'])
            self.assertEqual(meta['gameMode'], 'Creative')
            self.assertEqual(meta['levelName'], 'Mode World')
            self.assertTrue(meta['preview'])
            self.assertEqual(meta['sizeBytes'], len(data) + len(JPEG) + 5000)
        finally:
            app.SESSION['previews'] = old or {}
    def test_broken_level_dat_still_lists_with_size_and_thumbnail(self):
        from engine import app
        old = app.SESSION.get('previews')
        try:
            app.SESSION['previews'] = {}
            meta = app.fetch_world_meta(
                self._storage(level(0), broken_level=True), 'w2,savedgame')
            self.assertFalse(meta['metaKnown'])
            self.assertNotIn('gameMode', meta)
            self.assertTrue(meta['preview'])
            self.assertIn('sizeBytes', meta)
        finally:
            app.SESSION['previews'] = old or {}
    def test_manifest_failure_is_unknown_not_fatal(self):
        from engine import app
        class Broken:
            def manifest(self, name): raise RuntimeError('nope')
        meta = app.fetch_world_meta(Broken(), 'w3,savedgame')
        self.assertEqual(meta, {'preview': False, 'metaKnown': False})

class Ui1010Tests(unittest.TestCase):
    def test_rows_and_editor_mode_hooks(self):
        root = Path(__file__).resolve().parent.parent
        html = (root / 'ui/index.html').read_text(encoding='utf-8')
        for hook in ('modeBadge', 'mode-survival', 'mode-creative',
                     'mode-adventure', 'mode-hardcore', 'Download &amp; edit',
                     'Last played: ', 'Cheats: ', 'Blockers in level.dat',
                     'Mode/details load when you download',
                     'gamemode-group', 'currentMode', 'Game mode (GameType)',
                     'v1.0.43'):
            self.assertIn(hook, html)
        # Every row selectable: world-row button is never disabled.
        self.assertIn('class="btn primary" data-c=', html)
        self.assertEqual(html.count('id="gamemode"'), 1)
        from engine import app
        self.assertEqual(app.VERSION, '1.0.43')

class SingleSendButtonTests(unittest.TestCase):
    def test_exactly_one_send_to_xbox_button_on_send_back_page(self):
        root = Path(__file__).resolve().parent.parent
        html = (root / 'ui/index.html').read_text(encoding='utf-8')
        self.assertEqual(html.count('>Send to Xbox</button>'), 1)
        self.assertIn('id="send"', html)
        for gone in ('importSend', 'mobSend', 'packsSend',
                     'structureSend', 'rescueSend', 'restoreSend'):
            self.assertNotIn(gone, html)
        # The one button is inside the Send back card, after its heading.
        self.assertLess(html.index('Send back to Xbox'),
                        html.index('>Send to Xbox</button>'))
        self.assertIn('Go to Send back', html)
        self.assertIn('/api/send-pending', html)
    def test_send_pending_dispatch_and_clear(self):
        from engine import app
        old_kind, old_label = app.SESSION.get('pending_kind'), app.STATE.get('pendingSend')
        try:
            app.clear_pending_send()
            with self.assertRaises(Exception):
                app.send_pending(True)  # nothing previewed
            with self.assertRaises(Exception):
                app.send_pending(False)  # confirmation gate
            app.set_pending_send('files', 'Rescue edit')
            self.assertEqual(app.STATE['pendingSend'], 'Rescue edit')
            orig = app.send_import
            app.send_import = lambda confirmed: {'verified': True, 'backup': 'b'}
            try:
                self.assertTrue(app.send_pending(True)['verified'])
            finally:
                app.send_import = orig
            self.assertIsNone(app.STATE['pendingSend'])
            self.assertIsNone(app.SESSION.get('pending_kind'))
        finally:
            app.SESSION['pending_kind'] = old_kind
            app.STATE['pendingSend'] = old_label

if __name__ == '__main__':
    unittest.main()
