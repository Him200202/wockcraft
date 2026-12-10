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
        self.assertEqual(root['keepInventory'].value, 1)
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
        from engine import app
        calls = []
        manifest = {'atoms': [{'name': 'level.dat', 'atom': '11111111-1111-1111-1111-111111111111,binary', 'size': 10}]}
        class Resp:
            headers = {'etag': 'e1'}
        class FakeStorage:
            target = {}
            def acquire_lock(self): calls.append('lock')
            def manifest(self, name):
                calls.append('manifest'); return getattr(self,'intended',manifest), Resp()
            def upload_atom(self, atom, data, progress): calls.append('upload')
            def update(self, container, intended, etag): calls.append('update'); self.intended=intended
            def download(self, atom): calls.append('download'); return app.SESSION['edited']
            def release_lock(self, uploaded=False): calls.append('release')
        edited, _ = minecraft.apply_quick_options(synthetic(), {'gamemode': 'creative'})
        app.SESSION.update(storage=FakeStorage(), manifest=manifest, etag='e1',
                           container='world1,savedgame',
                           level_atom={'name': 'level.dat'}, edited=edited)
        with self.assertRaises(Exception):
            app.send_back('nope')
        self.assertEqual(calls, [])
        result = app.send_back('UPLOAD')
        self.assertTrue(result['verified'])
        self.assertEqual(calls[0], 'lock'); self.assertEqual(calls[-1], 'release')
        self.assertIn('upload', calls); self.assertIn('update', calls)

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
