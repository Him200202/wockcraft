"""1.0.47 world skin: one picked skin-pack character as a normal
world resource pack replacing textures/entity/steve.png. Synthetic
only -- no creator skin pack is copied in here, and nothing live on
Xbox is claimed."""
import base64, io, json, os, struct, sys, unittest, zipfile, zlib
os.environ.setdefault('WOCKCRAFT_TOKEN', 'test-token-123')
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app, minecraft, moblab
from engine.minecraft import Tag, INT, LONG, STRING

SKIN_UUID = '11111111-2222-4333-8444-555555555555'
CREATOR_UUID = '22222222-3333-4444-8555-666666666666'
CUSTOM = 'geometry.humanoid.custom'

def world(name='S', extra=None):
    root = {'LevelName': Tag(STRING, name), 'GameType': Tag(INT, 0),
            'RandomSeed': Tag(LONG, 1)}
    f = {'level.dat': minecraft.build_level_dat(10, root),
         'db/CURRENT': b'x\n', 'levelname.txt': name.encode(),
         'world_behavior_packs.json': b'[]',
         'world_resource_packs.json': b'[]'}
    f.update(extra or {}); return f

def zipped(entries):
    b = io.BytesIO()
    with zipfile.ZipFile(b, 'w') as z:
        for k, v in entries.items():
            z.writestr(k, v)
    return b.getvalue()

def chunk(kind, data):
    return (struct.pack('>I', len(data)) + kind + data
            + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff))

def png(w=64, h=64, rgb=(64, 128, 192)):
    raw = b''.join(b'\x00' + bytes(rgb) * w for _ in range(h))
    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))

def classic(name, texture, geometry=CUSTOM):
    return {'localization_name': name, 'geometry': geometry,
            'texture': texture, 'type': 'free'}

def skin_zip(entries=None, files=None, lang=None, prefix='', extra=None,
             header='Header Name', uuid=SKIN_UUID):
    man = {'format_version': 1,
           'header': {'name': header, 'uuid': uuid, 'version': [1, 1, 0]},
           'modules': [{'type': 'skin_pack',
                        'uuid': 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee',
                        'version': [1, 1, 0]}]}
    out = {'manifest.json': json.dumps(man),
           'skins.json': json.dumps(
               {'serialize_name': 'test', 'localization_name': 'TestLoc',
                'skins': [classic('hero', 'hero.png'),
                          classic('side', 'side.png')]
                         if entries is None else entries})}
    out.update({'hero.png': png(rgb=(10, 20, 30)),
                'side.png': png(rgb=(200, 30, 30)),
                'pack_icon.png': png(16, 16, (1, 2, 3))}
               if files is None else files)
    if lang is not None:
        out['texts/en_US.lang'] = lang
    entries_out = {prefix + k: v for k, v in out.items()}
    entries_out.update(extra or {})
    return zipped(entries_out)

def creator_zip():
    man = {'format_version': 2,
           'header': {'name': 'Creator Steves', 'uuid': CREATOR_UUID,
                      'version': [2, 0, 0], 'min_engine_version': [1, 21, 0]},
           'modules': [{'type': 'resources',
                        'uuid': 'bbbbbbbb-cccc-4ddd-8eee-ffffffffffff',
                        'version': [2, 0, 0]}]}
    return zipped({'manifest.json': json.dumps(man),
                   'textures/entity/steve.png': png(rgb=(9, 9, 9)),
                   'textures/creator.txt': b'creator bytes'})

def b64(x):
    return base64.b64encode(x).decode()

def ours(files):
    return moblab._world_skin_folders(files)

class Base(unittest.TestCase):
    def setUp(self):
        self.session, self.state = dict(app.SESSION), dict(app.STATE)
        f = world()
        app.SESSION.update(files=f, level_data=f['level.dat'],
                           container='W,savedgame', manifest={'files': []},
                           atom_names={}, embedded=False, pending_files=None,
                           import_files=None, edited=None, import_queue={},
                           storage=object())
        app.clear_pending_send()
        app.STATE.update(backup='/tmp/backup', changes=[])
    def tearDown(self):
        app.SESSION.clear(); app.SESSION.update(self.session)
        app.STATE.clear(); app.STATE.update(self.state)
    def queue(self, *named):
        return app.preview_import_queue(
            {'files': [{'name': n, 'data': b64(d)} for n, d in named]})['items']

class ReadAndDetect(Base):
    def test_wrapper_lang_names_and_detect_row(self):
        data = skin_zip(prefix='My Skins/', lang=(
            'skinpack.test=Real Pack Name\n'
            'skin.test.hero=Hero Real Name\n'
            'skin.test.side=Side Real Name\n'))
        pack = moblab.read_skin_pack(data, 'whatever.bin')
        self.assertEqual(pack['name'], 'Real Pack Name')   # lang wins
        self.assertEqual([s['name'] for s in pack['skins']],
                         ['Hero Real Name', 'Side Real Name'])
        row = app.detect_import('whatever.bin', data)
        self.assertEqual((row['kind'], row['label']), ('skin', 'World skin'))
        self.assertEqual(row['detail'], 'Real Pack Name — 2 of 2 skins usable')
        self.assertEqual(row['skins'][0],
                         {'id': '0', 'name': 'Hero Real Name', 'usable': True,
                          'reason': None, 'warning': None,
                          'width': 64, 'height': 64})
        json.dumps(row)          # serializable: no bytes ride the row

    def test_names_without_lang_and_direct_attach_still_refused(self):
        pack = moblab.read_skin_pack(skin_zip())
        self.assertEqual(pack['name'], 'Header Name')
        self.assertEqual([s['name'] for s in pack['skins']], ['hero', 'side'])
        with self.assertRaises(minecraft.MinecraftError) as cm:
            moblab.read_pack(skin_zip())
        self.assertIn('profile skin', str(cm.exception))
        self.assertIsNone(moblab.read_skin_pack(creator_zip()))
        self.assertIsNone(moblab.read_skin_pack(zipped({'readme.txt': 'hi'})))
        # The skin pack's own header uuid is never reused, so a junk
        # one does not block a pack whose skins are real.
        self.assertEqual(app.detect_import(
            's.mcpack', skin_zip(uuid='not-a-uuid'))['kind'], 'skin')
        # And a bad ordinary pack still gets its own real error.
        with self.assertRaises(minecraft.MinecraftError) as cm:
            app.detect_import('x.zip', zipped({'readme.txt': 'hi'}))
        self.assertIn('No manifest.json', str(cm.exception))

    def test_each_skin_judged_alone(self):
        crc = bytearray(png()); crc[45] ^= 0xff
        header_only = (b'\x89PNG\r\n\x1a\n'
                       + chunk(b'IHDR', struct.pack('>IIBBBBB', 64, 64, 8, 2, 0, 0, 0))
                       + chunk(b'IEND', b''))
        fake_pixels = (b'\x89PNG\r\n\x1a\n'
                       + chunk(b'IHDR', struct.pack('>IIBBBBB', 64, 64, 8, 2, 0, 0, 0))
                       + chunk(b'IDAT', zlib.compress(b'junk'))
                       + chunk(b'IEND', b''))
        cases = [
            ('good', classic('good', 'good.png'), png()),
            ('big', classic('big', 'big.png'), png(128, 128)),
            ('slim', classic('slim', 'slim.png',
                             'geometry.humanoid.customSlim'), png()),
            ('cape', classic('cape', 'cape.png', 'geometry.cape.custom'), png()),
            ('nogeo', {'localization_name': 'nogeo', 'texture': 'nogeo.png'}, png()),
            ('junk', classic('junk', 'junk.png'), b'not a png at all'),
            ('crc', classic('crc', 'crc.png'), bytes(crc)),
            ('head', classic('head', 'head.png'), header_only),
            ('fake', classic('fake', 'fake.png'), fake_pixels),
            ('odd', classic('odd', 'odd.png'), png(32, 32)),
            ('old', classic('old', 'old.png'), png(64, 32)),
            ('hd', classic('hd', 'hd.png'), png(256, 256)),
            ('gone', classic('gone', 'gone.png'), None),
            ('evil', classic('evil', '../evil.png'), None),
        ]
        data = skin_zip([c[1] for c in cases],
                        {c[0] + '.png': c[2] for c in cases if c[2] is not None})
        skins = {s['name']: s for s in moblab.read_skin_pack(data)['skins']}
        self.assertEqual(len(skins), len(cases))   # pack never blocked
        for name in ('good', 'big', 'old', 'hd'):
            self.assertTrue(skins[name]['usable'], name)
        self.assertIsNone(skins['big']['warning'])
        self.assertIn('Legacy 64x32', skins['old']['warning'])
        self.assertIn('no downscale', skins['hd']['warning'])
        self.assertIn('slim (Alex)', skins['slim']['reason'])
        self.assertEqual((skins['slim']['width'], skins['slim']['height']), (64, 64))
        self.assertIn('geometry.cape.custom', skins['cape']['reason'])
        self.assertIn('no geometry', skins['nogeo']['reason'])
        for name in ('junk', 'crc', 'head', 'fake'):
            self.assertIn('not a valid PNG', skins[name]['reason'], name)
            self.assertIsNone(skins[name]['width'])
        self.assertIn('CRC mismatch', skins['crc']['reason'])
        self.assertIn('32x32 is not a usable skin size', skins['odd']['reason'])
        self.assertIn('not in the pack', skins['gone']['reason'])
        self.assertIn('unsafe', skins['evil']['reason'])

    def test_mixed_and_no_usable_are_plain_rows(self):
        man = json.loads(zipfile.ZipFile(io.BytesIO(creator_zip()))
                         .read('manifest.json'))
        mixed = skin_zip(prefix='skins/', extra={
            'rp/manifest.json': json.dumps(man), 'rp/textures/x.png': png()})
        with self.assertRaises(minecraft.MinecraftError) as cm:
            moblab.read_skin_pack(mixed)
        self.assertIn('Import the skin pack separately', str(cm.exception))
        rows = self.queue(('mixed.mcaddon', mixed),
                          ('slim.mcpack', skin_zip(
                              [classic('slim', 'slim.png',
                                       'geometry.humanoid.customSlim')],
                              {'slim.png': png()})))
        self.assertEqual([r['kind'] for r in rows], ['error', 'error'])
        self.assertIn('separately', rows[0]['detail'])
        self.assertIn('No usable skins', rows[1]['detail'])
        self.assertIn('slim (Alex)', rows[1]['detail'])

class Attach(Base):
    def test_exact_bytes_bindings_icon_history_and_remove(self):
        data = skin_zip(lang='skinpack.test=Real Pack\nskin.test.hero=Hero\n')
        files, changes = moblab.attach_world_skin(world(), data, '0')
        [mine] = ours(files)
        folder = mine['folder']
        self.assertLessEqual(len(folder.split('/')[1]), 10)
        self.assertEqual(files[folder + 'textures/entity/steve.png'],
                         png(rgb=(10, 20, 30)))          # exact bytes
        self.assertEqual(files[folder + 'pack_icon.png'], png(16, 16, (1, 2, 3)))
        man = json.loads(files[folder + 'manifest.json'])
        self.assertEqual(man['header']['name'], 'Wockcraft world skin: Hero')
        self.assertTrue(man['header']['description']
                        .startswith(moblab.WORLD_SKIN_MARKER))
        self.assertEqual(man['modules'][0]['type'], 'resources')
        self.assertNotIn(SKIN_UUID, (man['header']['uuid'],
                                     man['modules'][0]['uuid']))
        self.assertNotEqual(man['header']['uuid'], man['modules'][0]['uuid'])
        self.assertEqual(json.loads(files['world_resource_packs.json']),
                         [{'pack_id': man['header']['uuid'], 'version': [1, 0, 0]}])
        history = json.loads(files['world_resource_pack_history.json'])['packs']
        self.assertEqual([(h['uuid'], h['name']) for h in history],
                         [(man['header']['uuid'], 'Wockcraft world skin: Hero')])
        self.assertIn('World skin — one character. Equip Steve/default skin. '
                      'Custom/Marketplace skins may override it. '
                      'Not Dressing Room.', changes)
        self.assertTrue(any('Experimental and unproven on Xbox' in c
                            for c in changes))
        [listed] = moblab.list_attached_packs(files)
        self.assertEqual((listed['name'], listed['files']),
                         ('Wockcraft world skin: Hero', 3))
        files, _c = moblab.remove_pack(files, 'resource', mine['uuid'])
        self.assertEqual(ours(files), [])
        self.assertEqual(json.loads(files['world_resource_packs.json']), [])
        self.assertNotIn('world_resource_pack_history.json', files)

    def test_replace_ours_bound_or_folder_never_stack(self):
        files, _c = moblab.attach_world_skin(world(), skin_zip(), '0')
        [first] = ours(files)
        files, changes = moblab.attach_world_skin(files, skin_zip(), '1')
        [second] = ours(files)
        self.assertNotEqual(first['uuid'], second['uuid'])
        self.assertEqual(files[second['folder'] + 'textures/entity/steve.png'],
                         png(rgb=(200, 30, 30)))
        self.assertEqual([e['pack_id'] for e in
                          json.loads(files['world_resource_packs.json'])],
                         [second['uuid']])
        self.assertEqual([e['uuid'] for e in json.loads(
            files['world_resource_pack_history.json'])['packs']],
            [second['uuid']])
        self.assertTrue(any('Replaced the earlier Wockcraft world skin' in c
                            for c in changes))
        # An unbound leftover folder is still ours, and still replaced.
        files['world_resource_packs.json'] = b'[]'
        files, _c = moblab.attach_world_skin(files, skin_zip(), '0')
        [third] = ours(files)
        self.assertNotEqual(third['uuid'], second['uuid'])
        self.assertEqual(files[third['folder'] + 'textures/entity/steve.png'],
                         png(rgb=(10, 20, 30)))

    def test_creator_steve_pack_untouched(self):
        files, _c = moblab.attach_packs(world(),
                                        moblab.read_pack(creator_zip()))
        before = dict(files)
        folder = next(n.split('/textures/')[0] + '/' for n in files
                      if n.endswith('textures/creator.txt'))
        files, changes = moblab.attach_world_skin(files, skin_zip(), '0')
        files, _c = moblab.attach_world_skin(files, skin_zip(), '1')
        for name, data in before.items():
            if name.startswith(folder) or name in ('level.dat', 'db/CURRENT'):
                self.assertEqual(files[name], data, name)   # byte for byte
        self.assertIn({'pack_id': CREATOR_UUID, 'version': [2, 0, 0]},
                      json.loads(files['world_resource_packs.json']))
        self.assertIn(CREATOR_UUID, [e['uuid'] for e in json.loads(
            files['world_resource_pack_history.json'])['packs']])
        self.assertTrue(any('Creator Steves also ships' in c for c in changes))
        self.assertEqual(len(ours(files)), 1)

    def test_hd_legacy_exact_with_warnings_and_bad_icon_skipped(self):
        for size, word in (((256, 256), 'HD 256x256'),
                           ((64, 32), 'Legacy 64x32')):
            data = skin_zip([classic('one', 'one.png')],
                            {'one.png': png(*size), 'pack_icon.png': b'junk'})
            files, changes = moblab.attach_world_skin(world(), data, '0')
            [mine] = ours(files)
            self.assertEqual(files[mine['folder'] + 'textures/entity/steve.png'],
                             png(*size))                    # never resized
            self.assertNotIn(mine['folder'] + 'pack_icon.png', files)
            self.assertTrue(any(word in c for c in changes), changes)
            self.assertTrue(any('pack_icon.png is not a valid PNG' in c
                                for c in changes))

    def test_pick_refusals_change_nothing(self):
        data = skin_zip([classic('hero', 'hero.png'),
                         classic('slim', 'slim.png',
                                 'geometry.humanoid.customSlim')],
                        {'hero.png': png(), 'slim.png': png()})
        original = world()
        for pick, word in ((None, 'Pick one skin'), ('', 'Pick one skin'),
                           ('9', 'not in'), ('1', 'slim (Alex)')):
            with self.assertRaises(minecraft.MinecraftError) as cm:
                moblab.attach_world_skin(original, data, pick)
            self.assertIn(word, str(cm.exception))
        with self.assertRaises(minecraft.MinecraftError):
            moblab.attach_world_skin(original, creator_zip(), '0')
        self.assertEqual(original, world())

class Queue(Base):
    def test_queue_apply_then_pending_chaining(self):
        rows = self.queue(('creator.mcpack', creator_zip()),
                          ('skins.bin', skin_zip()))
        self.assertEqual([r['kind'] for r in rows], ['pack', 'skin'])
        app.apply_import_queue({'items': [{'id': rows[0]['id']},
                                          {'id': rows[1]['id'], 'skin': '0'}]})
        files = app.SESSION['pending_files']
        self.assertEqual(app.SESSION['pending_kind'], 'files')
        self.assertTrue(any(n.endswith('textures/creator.txt') for n in files))
        self.assertEqual(len(ours(files)), 1)
        # A second import builds on that pending send, never over it.
        [row] = self.queue(('skins.mcpack', skin_zip()))
        out = app.apply_import_queue(
            {'items': [{'id': row['id'], 'skin': row['skins'][1]['id']}]})
        files = app.SESSION['pending_files']
        self.assertTrue(any('Built on the pending send' in c
                            for c in out['changes']))
        self.assertTrue(any(n.endswith('textures/creator.txt') for n in files))
        [mine] = ours(files)               # replaced, not stacked
        self.assertEqual(files[mine['folder'] + 'textures/entity/steve.png'],
                         png(rgb=(200, 30, 30)))

    def test_skin_rides_an_imported_world(self):
        rows = self.queue(('w.mcworld', zipped(world('Imported'))),
                          ('s.mcpack', skin_zip()))
        app.apply_import_queue({'items': [
            {'id': rows[0]['id'], 'world_mode': 'new'},
            {'id': rows[1]['id'], 'skin': '0'}]})
        files = app.SESSION['pending_files']
        self.assertEqual(files['levelname.txt'], b'Imported')
        self.assertEqual(len(ours(files)), 1)

class UiAndVersion(unittest.TestCase):
    def test_ui_and_version(self):
        html = (ROOT / 'ui/index.html').read_text(encoding='utf-8')
        for x in ('data-q-skin', 'skin:q.skin', 'find(s=>s.usable)',
                  "q.kind==='structure'||q.kind==='skin'",
                  'World skin — one character. Equip Steve/default skin. '
                  'Custom/Marketplace skins may override it. Not Dressing Room.',
                  'A skin pack sets one world skin, not Dressing Room skins',
                  'skin packs, structures, paintings and discs need a downloaded world'):
            self.assertIn(x, html)
        self.assertNotIn('skin packs don', html)
        self.assertEqual(html.count('id="importBtn"'), 1)
        self.assertEqual(app.VERSION, '1.0.47'); self.assertIn('v1.0.47', html)
        for q in ('desktop/WockcraftShell/Program.cs',
                  'desktop/WockcraftShell/WockcraftShell.csproj',
                  '.github/workflows/build-windows-exe.yml', 'README.md'):
            self.assertIn('1.0.47', (ROOT / q).read_text(encoding='utf-8'))
        self.assertIn('Tag v1.0.47', (ROOT / 'README.md').read_text(encoding='utf-8'))

if __name__ == '__main__':
    unittest.main()
