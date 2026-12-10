import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'engine'))
from engine import minecraft
from engine.minecraft import Tag, INT, LONG, BYTE, STRING, COMPOUND, FLOAT

def synthetic():
    root = {
        'LevelName': Tag(STRING, 'Test World'),
        'GameType': Tag(INT, 0), 'Difficulty': Tag(INT, 2),
        'Time': Tag(LONG, 50000), 'commandsEnabled': Tag(BYTE, 0),
        'rainTime': Tag(INT, 100), 'rainLevel': Tag(FLOAT, 0.5),
        'Player': Tag(COMPOUND, {'PlayerLevel': Tag(INT, 3)}),
    }
    return minecraft.build_level_dat(10, root)

class NbtTests(unittest.TestCase):
    def test_round_trip(self):
        data = synthetic()
        v, root = minecraft.parse_level_dat(data)
        self.assertEqual(minecraft.build_level_dat(v, root), data)
        self.assertEqual(root['LevelName'].value, 'Test World')
    def test_quick_options(self):
        new, changes = minecraft.apply_quick_options(synthetic(), {
            'gamemode': 'creative', 'enable_cheats': True, 'keep_inventory': True,
            'set_time_day': True, 'clear_weather': True, 'xp_level': 30,
            'show_coordinates': True})
        _v, root = minecraft.parse_level_dat(new)
        self.assertEqual(root['GameType'].value, 1)
        self.assertEqual(root['commandsEnabled'].value, 1)
        self.assertEqual(root['keepinventory'].value, 1)
        self.assertEqual(root['Time'].value, 49000)
        self.assertEqual(root['rainLevel'].value, 0.0)
        self.assertEqual(root['Player'].value['PlayerLevel'].value, 30)
        self.assertTrue(changes)
    def test_bad_data_refused(self):
        with self.assertRaises(minecraft.MinecraftError):
            minecraft.apply_quick_options(b'not a level', {'gamemode': 'creative'})

class ThemeTests(unittest.TestCase):
    def test_banner_and_theme(self):
        root = Path(__file__).resolve().parent.parent
        html = (root / 'ui/index.html').read_text()
        self.assertIn('wockcraft-banner.jpg', html)
        self.assertIn('Minecraft Xbox World Modification', html)
        self.assertIn('background:#000', html)
        self.assertIn('Check for updates', html)
        self.assertNotIn('Step 1', html)
        self.assertTrue((root / 'ui/art/wockcraft-banner.jpg').stat().st_size > 10000)
    def test_xbox_only(self):
        root = Path(__file__).resolve().parent.parent
        app = (root / 'engine/app.py').read_text()
        for banned in ('GarlicSaves', 'PS5', 'GTA'):
            self.assertNotIn(banned, app)
        common = (root / 'engine/xbox_cloud/common.py').read_text()
        self.assertIn('1828326430', common)

class MockUploadTests(unittest.TestCase):
    def test_send_back_protocol(self):
        # Wockstar flow: verified backup+workspace download, journaled
        # uploads.prepare/execute send (lock, before-backup, commit,
        # index update, read-back, after-backup/adopt, release).
        import json, tempfile
        from engine import app
        calls = []
        original = synthetic()
        edited, _ = minecraft.apply_quick_options(original, {'gamemode': 'creative'})
        atom_id = '11111111-1111-1111-1111-111111111111'
        state = {'manifest': {'atoms': [{'name': 'level.dat', 'atom': atom_id + ',binary', 'size': len(original)}]},
                 'data': {atom_id: original}, 'etag': 'e1'}
        class Resp:
            def __init__(self, manifest, etag):
                self.headers = {'etag': etag}
                self.content = json.dumps(manifest).encode()
        class Identity:
            xuid = '123'
            def validate(self): pass
        class Audit: environment = 'microsoft-live'
        class Http:
            audit = Audit(); mock = False
            def close(self): pass
        class FakeStorage:
            target = {'xuid': '123', 'title_id': '1828326430',
                      'scid': '00000000-0000-0000-0000-00006cfa0c1e',
                      'pfn': 'Microsoft.MinecraftUWPConsole_8wekyb3d8bbwe'}
            identity = Identity(); http = Http()
            def list_containers(self):
                calls.append('list')
                return [{'fileName': 'world1,savedgame', 'displayName': 'World 1'}], []
            def manifest(self, name):
                calls.append('manifest')
                return json.loads(json.dumps(state['manifest'])), Resp(state['manifest'], state['etag'])
            def download(self, atom):
                calls.append('download'); return state['data'][atom.split(',')[0]]
            def acquire_lock(self): calls.append('lock')
            def upload_atom(self, atom, data, progress):
                calls.append('upload'); state['data'][atom] = data
            def update(self, container, intended, etag):
                calls.append('update')
                assert etag == state['etag']
                state['manifest'] = {'atoms': [{'name': a['name'],
                    'atom': a['atom'].split(',')[0] + ',binary',
                    'size': len(state['data'][a['atom'].split(',')[0]])} for a in intended['atoms']]}
                state['etag'] = 'e2'
            def release_lock(self, uploaded=False): calls.append('release')
        old_data = app.DATA
        with tempfile.TemporaryDirectory() as td:
            app.DATA = Path(td)
            try:
                app.SESSION.update(storage=FakeStorage(), sent=False)
                world = app.download_world('world1,savedgame')
                self.assertEqual(world['container'], 'world1,savedgame')
                self.assertTrue((Path(app.STATE['backup']) / 'workspace.json').is_file())
                app.preview_edit({'gamemode': 'creative'})
                before = list(calls)
                with self.assertRaises(Exception):
                    app.send_back('nope')
                self.assertEqual(calls, before)
                result = app.send_back(True)
                self.assertTrue(result['verified'])
                self.assertIn('lock', calls); self.assertIn('upload', calls)
                self.assertIn('update', calls); self.assertEqual(calls[-1], 'release')
                self.assertEqual(app.SESSION['level_data'], edited)
                self.assertTrue(app.SESSION['sent'])
                backups = app.list_backups()['backups']
                self.assertTrue(backups)
            finally:
                app.DATA = old_data

if __name__ == '__main__':
    unittest.main()

class McWorldTests(unittest.TestCase):
    def world_files(self):
        return {'level.dat': synthetic(), 'db/000001.log': b'leveldb-bytes',
                'levelname.txt': b'Test World'}
    def test_export_import_round_trip(self):
        data = minecraft.build_mcworld(self.world_files())
        files = minecraft.read_mcworld(data)
        self.assertEqual(files['db/000001.log'], b'leveldb-bytes')
    def test_invalid_refused(self):
        import io, zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z: z.writestr('hello.txt', 'hi')
        with self.assertRaises(minecraft.MinecraftError):
            minecraft.read_mcworld(buf.getvalue())
        with self.assertRaises(minecraft.MinecraftError):
            minecraft.build_mcworld({'level.dat': synthetic()})  # no db/

class ExpandedEditorTests(unittest.TestCase):
    def test_gamerules_world_player(self):
        new, changes = minecraft.apply_quick_options(synthetic(), {
            'difficulty': 'hard', 'world_name': 'Renamed', 'spawn_x': 10,
            'spawn_y': 70, 'spawn_z': -5, 'time_preset': 'night',
            'weather': 'thunder', 'weather_lock': True,
            'gamerules': {'keepinventory': True, 'mobgriefing': False,
                          'randomtickspeed': 10, 'spawnradius': 4,
                          'maxcommandchainlength': 1000},
            'world_flags': {'ForceGameType': True},
            'abilities': {'build': True, 'flySpeed': 0.1},
            'inventory_preset': 'redstone_kit'})
        _v, root = minecraft.parse_level_dat(new)
        self.assertEqual(root['Difficulty'].value, 3)
        self.assertEqual(root['LevelName'].value, 'Renamed')
        self.assertEqual(root['SpawnY'].value, 70)
        self.assertEqual(root['keepinventory'].value, 1)
        self.assertEqual(root['mobgriefing'].value, 0)
        self.assertEqual(root['randomtickspeed'].value, 10)
        self.assertEqual(root['doweathercycle'].value, 0)
        self.assertEqual(root['abilities'].value['build'].value, 1)
        self.assertTrue(any('Inventory preset added' in c for c in changes))
    def test_experimental_gate_and_unknown(self):
        with self.assertRaises(minecraft.MinecraftError):
            minecraft.apply_quick_options(synthetic(), {'seed': '123'})
        new, _ = minecraft.apply_quick_options(synthetic(),
            {'seed': '123', 'experimental_ack': True})
        _v, root = minecraft.parse_level_dat(new)
        self.assertEqual(root['RandomSeed'].value, 123)
        with self.assertRaises(minecraft.MinecraftError):
            minecraft.apply_quick_options(synthetic(),
                {'gamerules': {'not_a_rule': True}})
        with self.assertRaises(minecraft.MinecraftError):
            minecraft.apply_quick_options(synthetic(),
                {'abilities': {'op': True}})

class WorldPreviewTests(unittest.TestCase):
    JPEG = b'\xff\xd8\xff\xe0' + b'x' * 100
    def test_find_preview_atom_variants(self):
        from engine import app
        atom_id = '22222222-2222-2222-2222-222222222222'
        for name in ('world_icon.jpeg', 'world/world_icon.jpeg',
                     'WORLD_ICON.JPEG', 'world\\world_icon.jpg'):
            m = {'atoms': [{'name': 'level.dat', 'atom': atom_id + ',binary'},
                           {'name': name, 'atom': atom_id + ',binary', 'size': 10}]}
            self.assertEqual(app.find_preview_atom(m)['name'], name)
        m = {'atoms': [{'name': 'level.dat', 'atom': atom_id + ',binary'}]}
        self.assertIsNone(app.find_preview_atom(m))
        big = {'atoms': [{'name': 'world_icon.jpeg', 'atom': atom_id + ',binary',
                          'size': app.PREVIEW_MAX_BYTES + 1}]}
        self.assertIsNone(app.find_preview_atom(big))
    def test_fetch_and_cache_preview(self):
        from engine import app
        atom_id = '33333333-3333-3333-3333-333333333333'
        class FakeStorage:
            def manifest(self, name):
                return {'atoms': [{'name': 'world_icon.jpeg',
                                   'atom': atom_id + ',binary', 'size': 104}]}, None
            def download(self, atom):
                assert atom == atom_id + ',binary'
                return WorldPreviewTests.JPEG
        old = app.SESSION.get('previews')
        try:
            app.SESSION['previews'] = {}
            self.assertTrue(app.fetch_world_preview(FakeStorage(), 'w1,savedgame'))
            data, ctype = app.SESSION['previews']['w1,savedgame']
            self.assertEqual((data, ctype), (self.JPEG, 'image/jpeg'))
            self.assertIn('container=w1%2Csavedgame', app.world_preview_url('w1,savedgame'))
            # Non-image bytes and failures fall back to no preview.
            self.assertFalse(app.cache_world_preview('w2', b'not an image'))
            class Broken:
                def manifest(self, name): raise RuntimeError('nope')
            self.assertFalse(app.fetch_world_preview(Broken(), 'w3'))
        finally:
            app.SESSION['previews'] = old or {}
    def test_ui_thumbnail_and_version(self):
        root = Path(__file__).resolve().parent.parent
        html = (root / 'ui/index.html').read_text()
        self.assertIn('world-thumb', html)
        self.assertIn('previewUrl', html)
        self.assertIn('v1.0.10', html)
        from engine import app
        self.assertEqual(app.VERSION, '1.0.10')
