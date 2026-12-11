"""1.0.34: custom painting / disc music, pack repair, packs library,
read-only SETTINGS diagnostic. Nothing fake: official painting sizes,
verified disc slots, real PNG/Ogg Vorbis headers, no guessed files."""
import base64, io, json, os, re, struct, sys, unittest, zipfile, zlib
os.environ.setdefault('WOCKCRAFT_TOKEN', 'test-token-123')
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app, minecraft, moblab
from engine.minecraft import Tag, INT, LONG, STRING
HTML = (ROOT / 'ui' / 'index.html').read_text(encoding='utf-8')
README = (ROOT / 'README.md').read_text(encoding='utf-8')

PAINTINGS = {'baroque': (32, 32), 'humble': (32, 32), 'meditative': (16, 16),
             'prairie_ride': (16, 32), 'unpacked': (64, 64), 'backyard': (48, 64),
             'bouquet': (48, 48), 'cavebird': (48, 48), 'changing': (64, 32),
             'cotan': (48, 48), 'endboss': (48, 48), 'fern': (48, 48),
             'finding': (64, 32), 'lowmist': (64, 32), 'orb': (64, 64),
             'owlemons': (48, 48), 'passage': (64, 32), 'pond': (48, 64),
             'sunflowers': (48, 48), 'tides': (48, 48)}
DISCS = ('13', 'cat', 'blocks', 'chirp', 'far', 'mall', 'mellohi', 'stal',
         'strad', 'ward', '11', 'wait', 'pigstep', 'otherside', '5', 'relic')

def world(extra=None):
    root = {'LevelName': Tag(STRING, 'Survival'), 'GameType': Tag(INT, 0),
            'Difficulty': Tag(INT, 2), 'RandomSeed': Tag(LONG, 1)}
    f = {'level.dat': minecraft.build_level_dat(10, root), 'db/CURRENT': b'x\n'}
    f.update(extra or {}); return f

def png(w, h):
    def chunk(kind, data):
        return (struct.pack('>I', len(data)) + kind + data
                + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff))
    raw = b''.join(b'\x00' + b'\x40\x80\xc0' * w for _ in range(h))
    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))

def ogg(channels=2, rate=44100, packet=None):
    packet = packet if packet is not None else (
        b'\x01vorbis' + struct.pack('<I', 0) + bytes([channels])
        + struct.pack('<I', rate) + b'\x00' * 12 + b'\xb8\x01')
    page = (b'OggS\x00\x02' + b'\x00' * 8 + struct.pack('<III', 1, 0, 0)
            + bytes([1, len(packet)]))
    return page + packet

def pack_zip(entries):
    b = io.BytesIO()
    with zipfile.ZipFile(b, 'w') as z:
        for k, v in entries.items():
            z.writestr(k, v)
    return b.getvalue()

def manifest(name='Tex', uid='11111111-2222-4333-8444-555555555555'):
    return json.dumps({'format_version': 2,
                       'header': {'name': name, 'uuid': uid, 'version': [1, 0, 0]},
                       'modules': [{'type': 'resources',
                                    'uuid': 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee',
                                    'version': [1, 0, 0]}]})

class SlotTests(unittest.TestCase):
    def test_slots_and_ui_match_engine(self):
        self.assertEqual(moblab.PAINTING_SLOTS, PAINTINGS)
        self.assertEqual(moblab.DISC_SLOTS, DISCS)
        js = re.search(r'const PAINTINGS=\{([^}]+)\}', HTML).group(1)
        self.assertEqual({m.group(1): (int(m.group(2)), int(m.group(3)))
                          for m in re.finditer(r'(\w+):\[(\d+),(\d+)\]', js)},
                         PAINTINGS)
        js = re.search(r"const DISCS=\[([^\]]+)\]", HTML).group(1)
        self.assertEqual(tuple(re.findall(r"'([^']+)'", js)), DISCS)

class PaintingTests(unittest.TestCase):
    def test_png_validation(self):
        for slot, (w, h) in PAINTINGS.items():
            self.assertEqual(moblab.validate_painting_png(slot, png(w, h)), (w, h))
        with self.assertRaises(minecraft.MinecraftError) as cm:
            moblab.validate_painting_png('orb', png(32, 32))
        self.assertIn('exactly 64x64', str(cm.exception))
        for bad in (b'\xff\xd8\xff' + b'x' * 60, b'', png(64, 64)[:20],
                    b'\x89PNG\r\n\x1a\n' + b'x' * 40):
            with self.assertRaises(minecraft.MinecraftError):
                moblab.validate_painting_png('orb', bad)
        with self.assertRaises(minecraft.MinecraftError):
            moblab.validate_painting_png('kebab', png(64, 64))  # atlas, not individual
    def test_attach_pack_path_binding_and_honesty(self):
        files, changes = moblab.attach_custom_painting(world(), 'pond', png(48, 64))
        path = next(n for n in files if n.endswith('textures/painting/pond.png'))
        self.assertTrue(path.startswith('resource_packs/'))
        self.assertLessEqual(len(path.split('/')[1]), 10)
        folder = '/'.join(path.split('/')[:2]) + '/'
        m = json.loads(files[folder + 'manifest.json'])
        self.assertEqual(m['format_version'], 2)
        self.assertEqual(m['modules'][0]['type'], 'resources')
        self.assertNotEqual(m['header']['uuid'], m['modules'][0]['uuid'])
        self.assertNotIn('min_engine_version', m['header'])  # never guessed
        self.assertEqual(json.loads(files['world_resource_packs.json']),
                         [{'pack_id': m['header']['uuid'], 'version': [1, 0, 0]}])
        text = '\n'.join(changes)
        for x in ('48x64', 'low-resolution', 'at random', 'Unproven on Xbox'):
            self.assertIn(x, text)
        again = moblab.custom_painting_pack('pond', png(48, 64))
        self.assertNotEqual(again['uuid'], m['header']['uuid'])  # fresh uuids

class DiscTests(unittest.TestCase):
    def test_ogg_validation(self):
        self.assertEqual(moblab.validate_disc_ogg('cat', ogg()), (2, 44100))
        for bad in (b'ID3\x04\x00' + b'x' * 80, b'\xff\xfb' + b'x' * 80,
                    ogg(packet=b'OpusHead' + b'\x00' * 11), b'OggS', b''):
            with self.assertRaises(minecraft.MinecraftError) as cm:
                moblab.validate_disc_ogg('cat', bad)
            self.assertIn('convert MP3', str(cm.exception))
        with self.assertRaises(minecraft.MinecraftError):
            moblab.validate_disc_ogg('creator', ogg())  # not in verified list
        old = moblab.DISC_MAX_BYTES; moblab.DISC_MAX_BYTES = 10
        try:
            with self.assertRaises(minecraft.MinecraftError) as cm:
                moblab.validate_disc_ogg('cat', ogg())
            self.assertIn('50 MB', str(cm.exception))
        finally:
            moblab.DISC_MAX_BYTES = old
    def test_attach_pack_path_binding_and_honesty(self):
        files, changes = moblab.attach_custom_disc(world(), 'pigstep', ogg(1, 22050))
        path = next(n for n in files
                    if n.endswith('sounds/music/game/records/pigstep.ogg'))
        folder = '/'.join(path.split('/')[:2]) + '/'
        m = json.loads(files[folder + 'manifest.json'])
        self.assertEqual(json.loads(files['world_resource_packs.json'])[0]['pack_id'],
                         m['header']['uuid'])
        self.assertFalse(any('sound_definitions' in n for n in files))
        text = '\n'.join(changes)
        for x in ('1 channel, 22050 Hz', 'Unproven on Xbox', 'built-in music'):
            self.assertIn(x, text)

class RepairTests(unittest.TestCase):
    def test_deterministic_repair_reported(self):
        data = pack_zip({'./Wrapper/MANIFEST.JSON': manifest(),
                         './Wrapper/textures/a.png': b'x',
                         './Wrapper/.DS_Store': b'junk',
                         '__MACOSX/Wrapper/._a.png': b'junk'})
        packs = moblab.read_pack(data)
        self.assertEqual(sorted(packs[0]['files']),
                         ['manifest.json', 'textures/a.png'])
        text = '; '.join(packs[0]['repairs'])
        for x in ('renamed Wrapper/MANIFEST.JSON to Wrapper/manifest.json',
                  'stripped a ./ prefix', 'junk'):
            self.assertIn(x, text)
        _f, changes = moblab.attach_packs(world(), packs)
        self.assertIn('repaired:', '\n'.join(changes))
    def test_never_invented_or_overwritten(self):
        with self.assertRaises(minecraft.MinecraftError) as cm:
            moblab.read_pack(pack_zip({'textures/a.png': b'x', '.DS_Store': b'j'}))
        self.assertIn('No manifest.json', str(cm.exception))
        with self.assertRaises(minecraft.MinecraftError) as cm:
            moblab.read_pack(pack_zip({'manifest.json': manifest(),
                                       'Manifest.json': manifest('Other')}))
        self.assertIn('refusing to guess', str(cm.exception))
        # existing backslash + wrapper handling kept
        packs = moblab.read_pack(pack_zip({'W\\manifest.json': manifest(),
                                           'W\\textures\\a.png': b'x'}))
        self.assertIn('textures/a.png', packs[0]['files'])
        self.assertEqual(packs[0]['repairs'], [])

class LibraryTests(unittest.TestCase):
    def test_real_counts_only_when_visible(self):
        files, _ = moblab.attach_custom_painting(world(), 'orb', png(64, 64))
        listed = moblab.list_attached_packs(files)
        owned = [v for n, v in files.items() if n.startswith('resource_packs/')]
        self.assertEqual((listed[0]['files'], listed[0]['bytes']),
                         (len(owned), sum(map(len, owned))))
        self.assertNotIn('date', listed[0])
        wrapped = {n: (minecraft.wrap_xbox_atom(n, v)
                       if n.startswith('resource_packs/') else v)
                   for n, v in files.items()}
        self.assertEqual(moblab.list_attached_packs(wrapped)[0]['bytes'],
                         listed[0]['bytes'])  # wrapper not counted
        bound_only = world({'world_resource_packs.json': json.dumps(
            [{'pack_id': '99999999-8888-4777-8666-555555555555',
              'version': [1, 0, 0]}]).encode()})
        gone = moblab.list_attached_packs(bound_only)[0]
        self.assertNotIn('files', gone); self.assertNotIn('bytes', gone)
    def test_search_sort_hooks(self):
        # 1.0.42: binding order with up/down replaces search/sort.
        for x in ('id="attachedPacksFold"', 'function renderPacks()',
                  'data-pack-move', "typeof pk.files==='number'",
                  '/api/packs/reorder', '/api/packs/conflicts',
                  'Which pack wins is not verified'):
            self.assertIn(x, HTML)

class ApiTests(unittest.TestCase):
    def setUp(self):
        self.session, self.state = dict(app.SESSION), dict(app.STATE)
    def tearDown(self):
        app.SESSION.clear(); app.SESSION.update(self.session)
        app.STATE.clear(); app.STATE.update(self.state)
    def test_pending_never_overwritten_and_routes(self):
        app.SESSION.update(files=None, pending_files=None, pending_kind=None)
        app.STATE.update(backup='/tmp/b')
        with self.assertRaises(Exception) as cm:
            app.preview_painting({'slot': 'orb',
                                  'data': base64.b64encode(png(64, 64)).decode()})
        self.assertIn('Download a world first', str(cm.exception))
        app.SESSION.update(files=world(),
                           pending_files=world({'marker.txt': b'pending'}),
                           pending_kind='files', pending_import=False)
        j = app.preview_painting({'slot': 'orb',
                                  'data': base64.b64encode(png(64, 64)).decode()})
        self.assertEqual(app.SESSION['pending_files']['marker.txt'], b'pending')
        self.assertIn('nothing already previewed was overwritten',
                      '\n'.join(j['changes']))
        j = app.preview_disc({'slot': '5',
                              'data': base64.b64encode(ogg()).decode()})
        names = app.SESSION['pending_files']
        self.assertTrue(any(n.endswith('textures/painting/orb.png') for n in names))
        self.assertTrue(any(n.endswith('sounds/music/game/records/5.ogg') for n in names))
        self.assertEqual(app.STATE['pendingKind'], 'files')
        src = (ROOT / 'engine/app.py').read_text(encoding='utf-8')
        for route in ('/api/painting/preview', '/api/disc/preview',
                      '/api/settings-diagnostic'):
            self.assertIn(route, src)
        # 1.0.42: the UI sends paintings/discs through the one queue.
        for route in ('/api/import/detect', '/api/import/apply',
                      '/api/settings-diagnostic'):
            self.assertIn(route, HTML)

class FakeStorage:
    """GET-only fake: any lock/upload/write attempt fails the test."""
    def __init__(self, containers, atoms):
        self.containers, self.atoms, self.calls = containers, atoms, []
    def list_containers(self):
        self.calls.append('list')
        return [{'fileName': n} for n in self.containers], []
    def manifest(self, name):
        self.calls.append('manifest:' + name)
        return {'atoms': [{'name': n, 'atom': u,
                           **({} if s is None else {'size': s})}
                          for n, u, s, _d in self.atoms]}, None
    def download(self, atom):
        self.calls.append('download:' + atom)
        return next(d for _n, u, _s, d in self.atoms if u == atom)
    def __getattr__(self, name):
        raise AssertionError('diagnostic touched storage.' + name)

class DiagnosticTests(unittest.TestCase):
    def test_redacted_bounded_read_only(self):
        u = lambda i: '00000000-0000-4000-8000-%012d' % i
        options = minecraft.wrap_xbox_atom(
            'options.txt', b'mp_username:SECRETNAME\nskin_id:SECRET123\n'
                           b'cape_id=SECRETCAPE\ngfx_gamma:1\n')
        js = json.dumps({'persona': {'skin': 'SECRETJSON'},
                         'account': 'SECRETACC'}).encode()
        atoms = [('EMBEDDED_a', u(1), len(options), options),
                 ('profile', u(2), len(js), js),
                 ('big', u(3), app.SETTINGS_MAX_ATOM_BYTES + 1, b'never'),
                 ('unsized', u(4), None, b'plain text')]  # 1.0.36: unknown size downloads
        storage = FakeStorage(['WORLDx,savedgame', 'SETTINGS,savedgame'], atoms)
        report = app.settings_diagnostic(storage)['report']
        for x in ('SETTINGS,savedgame', 'EMBEDDED_a', 'options.txt', 'text',
                  'JSON', 'skin_id', 'cape_id', 'persona', 'values redacted',
                  'not downloaded (diagnostic cap)', 'Skins are not claimed'):
            self.assertIn(x, report)
        for secret in ('SECRETNAME', 'SECRET123', 'SECRETCAPE', 'SECRETJSON',
                       'SECRETACC', 'mp_username', 'gfx_gamma'):
            self.assertNotIn(secret, report)
        self.assertEqual([c for c in storage.calls if c.startswith('download')],
                         ['download:' + u(1), 'download:' + u(2), 'download:' + u(4)])
    def test_no_settings_container(self):
        report = app.settings_diagnostic(FakeStorage(['WORLDx,savedgame'], []))['report']
        self.assertIn('No container with SETTINGS', report)
        self.assertIn('WORLDx,savedgame', report)

class UiVersionTests(unittest.TestCase):
    def test_ui(self):
        # 1.0.42: paintings/discs live in the one Import queue, slot
        # picker per row, one description, no per-type text blocks.
        for x in ('custom paintings (an image)', 'custom discs (Ogg Vorbis .ogg)',
                  "c.toBlob(ok,'image/png')", 'img.naturalWidth-sw)/2',
                  'id="settingsDiagnostic"', 'id="settingsReport"',
                  'id="copySettingsDiagnostic"', "q.kind==='painting'",
                  "q.kind==='disc'", 'data-q-slot',
                  "['importBtn','importApply']", "pendingKind!=='files'"):
            self.assertIn(x, HTML)
        self.assertEqual(HTML.count('>Send to Xbox</button>'), 1)
        self.assertNotIn('player.entity.json', HTML)
    def test_version_and_readme(self):
        self.assertEqual(app.VERSION, '1.0.43'); self.assertIn('v1.0.43', HTML)
        for path in ('desktop/WockcraftShell/Program.cs',
                     'desktop/WockcraftShell/WockcraftShell.csproj',
                     '.github/workflows/build-windows-exe.yml'):
            self.assertIn('1.0.43', (ROOT / path).read_text(encoding='utf-8'))
            self.assertNotIn('1.0.33', (ROOT / path).read_text(encoding='utf-8'))
        self.assertIn('Tag v1.0.43', README)
        self.assertIn('## 1.0.34 additions', README)
        self.assertIn('## 1.0.33 additions', README)  # history kept
        for x in ('Pack\n  Unlocker is NOT done', 'does not bypass a',
                  'Skin editing is not done', 'no in-app MEGA/ModBay',
                  'already\n  here', 'Unproven on Xbox',
                  'Skins are not claimed', 'diagnostic decides',
                  'nothing here is AES-encrypted'):
            self.assertIn(x, README)

if __name__ == '__main__':
    unittest.main()
