"""1.0.42 integration: one Import queue (content detection, painting/
disc slots, subpacks, new vs replace), pack/world tools endpoints,
duplicate route safety, LevelDB player split (native mocked where the
DLL is absent). Synthetic only; nothing live is claimed."""
import base64, io, json, os, struct, sys, unittest, zipfile, zlib
from unittest import mock
os.environ.setdefault('WOCKCRAFT_TOKEN', 'test-token-123')
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app, minecraft, moblab
from engine.minecraft import Tag, BYTE, COMPOUND, INT, LIST, LONG, STRING
HTML = (ROOT / 'ui' / 'index.html').read_text(encoding='utf-8')
RP = '22222222-3333-4444-8555-666666666666'

def world(name='S', extra=None):
    root = {'LevelName': Tag(STRING, name), 'GameType': Tag(INT, 0),
            'RandomSeed': Tag(LONG, 1),
            'experiments': Tag(COMPOUND, {'beta': Tag(BYTE, 0)})}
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

def sky_pack():
    man = {'format_version': 2,
           'header': {'name': 'Skies', 'uuid': RP, 'version': [1, 1, 1],
                      'min_engine_version': [1, 21, 0]},
           'modules': [{'type': 'resources',
                        'uuid': 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee',
                        'version': [1, 1, 1]}],
           'subpacks': [{'folder_name': 'cubec_clouds', 'name': 'Cubec Clouds',
                         'memory_tier': 4},
                        {'folder_name': 'gone', 'name': 'Gone', 'memory_tier': 4}]}
    return zipped({'manifest.json': json.dumps(man),
                   'textures/sky.png': b'a',
                   'subpacks/cubec_clouds/textures/sky.png': b'b'})

def png(w=32, h=32):
    def chunk(k, d):
        return (struct.pack('>I', len(d)) + k + d
                + struct.pack('>I', zlib.crc32(k + d) & 0xffffffff))
    raw = b''.join(b'\x00' + b'\x40\x80\xc0' * w for _ in range(h))
    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))

def ogg():
    packet = (b'\x01vorbis' + struct.pack('<I', 0) + b'\x02'
              + struct.pack('<I', 44100) + b'\x00' * 12 + b'\xb8\x01')
    return (b'OggS\x00\x02' + b'\x00' * 8 + struct.pack('<III', 1, 0, 0)
            + bytes([1, len(packet)]) + packet)

def structure():
    root = {'format_version': Tag(INT, 1),
            'size': Tag(LIST, (INT, [Tag(INT, 1)] * 3)),
            'structure': Tag(COMPOUND, {})}
    return bytes(minecraft._write_payload(bytearray(b'\x0a\x00\x00'),
                                          COMPOUND, root))

def jpeg():
    sof = b'\xff\xc0' + struct.pack('>H', 8) + b'\x08' + struct.pack('>HH', 450, 800) + b'\x01'
    return b'\xff\xd8' + sof + b'\xff\xd9'

def b64(x):
    return base64.b64encode(x).decode()

class Base(unittest.TestCase):
    def setUp(self):
        self.session, self.state = dict(app.SESSION), dict(app.STATE)
        f = world()
        app.SESSION.update(files=f, level_data=f['level.dat'], container='W,savedgame',
                           manifest={'files': []}, atom_names={}, embedded=False,
                           pending_files=None, import_files=None, edited=None,
                           import_queue={}, storage=object())
        app.clear_pending_send()
        app.STATE.update(backup='/tmp/backup', changes=[])
    def tearDown(self):
        app.SESSION.clear(); app.SESSION.update(self.session)
        app.STATE.clear(); app.STATE.update(self.state)
    def queue(self, *named):
        return app.preview_import_queue(
            {'files': [{'name': n, 'data': b64(d)} for n, d in named]})['items']

class Detect(Base):
    def test_by_content_not_extension(self):
        rows = self.queue(('a.bin', zipped(world('Imported'))),
                          ('b.mcworld', sky_pack()),
                          ('c.zip', png()), ('d.png', ogg()),
                          ('e.ogg', structure()), ('f.mcpack', b'junk'))
        self.assertEqual([r['kind'] for r in rows],
                         ['world', 'pack', 'painting', 'disc', 'structure', 'error'])
        self.assertEqual(rows[0]['detail'], 'Imported')
        # Only the subpack whose folder is really in the pack is offered.
        self.assertEqual(rows[1]['packs'][0]['subpacks'],
                         [{'folder_name': 'cubec_clouds', 'name': 'Cubec Clouds'}])

class Queue(Base):
    def test_one_apply_painting_disc_subpack_structure(self):
        rows = self.queue(('skies.bin', sky_pack()), ('art.bin', png()),
                          ('song.bin', ogg()), ('house.bin', structure()))
        items = [{'id': rows[0]['id'], 'subpacks': {RP: 'cubec_clouds'}},
                 {'id': rows[1]['id'], 'slot': 'baroque', 'data': b64(png())},
                 {'id': rows[2]['id'], 'slot': 'cat'},
                 {'id': rows[3]['id']}]
        out = app.apply_import_queue({'items': items})
        files = app.SESSION['pending_files']
        self.assertEqual(app.SESSION['pending_kind'], 'files')
        binds = json.loads(files['world_resource_packs.json'])
        self.assertNotIn('subpack', binds[0])  # 1.0.43 flattened, no binding field
        self.assertFalse(any('/subpacks/' in n for n in files))
        self.assertTrue(any(n.endswith('textures/painting/baroque.png') for n in files))
        self.assertTrue(any(n.endswith('sounds/music/game/records/cat.ogg') for n in files))
        self.assertIn('structures/house.bin.mcstructure', files)
        self.assertTrue(out['changes'])
        with self.assertRaises(Exception):       # staged bytes consumed
            app.apply_import_queue({'items': items})
    def test_bad_subpack_refused(self):
        row = self.queue(('s.bin', sky_pack()))[0]
        with self.assertRaises(Exception) as cm:
            app.apply_import_queue({'items': [{'id': row['id'],
                                               'subpacks': {RP: 'gone'}}]})
        self.assertIn('refusing to guess', str(cm.exception))
    def test_world_plus_pack_new_never_replaces(self):
        rows = self.queue(('w.bin', zipped(world('New'))), ('s.bin', sky_pack()))
        app.apply_import_queue({'items': [{'id': rows[0]['id'], 'world_mode': 'new'},
                                          {'id': rows[1]['id']}]})
        self.assertTrue(app.SESSION['pending_new'])
        self.assertEqual(minecraft.world_summary(
            app.SESSION['pending_files']['level.dat'])['levelName'], 'New')
        with mock.patch.object(app, '_send_import_new', return_value={'created': True}) as new, \
             mock.patch.object(app, '_send_import_replace') as repl, \
             mock.patch.object(app, 'require_connection'):
            self.assertEqual(app.send_import(True), {'created': True})
        new.assert_called_once(); repl.assert_not_called()
    def test_two_worlds_refused(self):
        rows = self.queue(('a', zipped(world('A'))), ('b', zipped(world('B'))))
        with self.assertRaises(Exception):
            app.apply_import_queue({'items': [{'id': r['id']} for r in rows]})

class Tools(Base):
    def test_give_experiments_rename_icon_conflicts(self):
        app.preview_give_items({'picks': [{'id': 'minecraft:diamond', 'count': 3}]})
        self.assertEqual(app.addon_items(), {'items': []})
        app.preview_experiments({'flips': {'beta': True}})   # chains
        self.assertTrue(app.experiments()['experiments'][0]['enabled'])
        self.assertTrue(any('tick.json' in n
                            for n in app.SESSION['pending_files']))
        app.preview_rename({'name': 'Renamed'})
        self.assertEqual(app.SESSION['pending_display_name'], 'Renamed')
        app.preview_icon({'data': b64(jpeg())})               # flag survives
        self.assertEqual(app.SESSION['pending_display_name'], 'Renamed')
        self.assertEqual(app.SESSION['pending_files']['world_icon.jpeg'], jpeg())
        report = app.pack_conflicts()
        self.assertTrue(all(c['winner'] is None for c in report['fileConflicts']))
    def test_reorder_endpoint(self):
        row = self.queue(('s.bin', sky_pack()))[0]
        app.apply_import_queue({'items': [{'id': row['id']}]})
        out = app.preview_reorder({'kind': 'resource', 'pack_ids': [RP]})
        self.assertEqual(out['packs'][0]['pack_id'], RP)
    def test_rename_replace_send_sets_display_name(self):
        app.preview_rename({'name': 'Renamed'})
        with mock.patch.object(app, '_send_import_replace',
                               return_value={'verified': True}) as repl, \
             mock.patch.object(app, 'require_connection'):
            app.send_import(True)
        self.assertEqual(repl.call_args.kwargs['display_name'], 'Renamed')
    def test_duplicate_route_safety(self):
        out = app.preview_duplicate({})
        self.assertEqual(out['displayName'], 'S copy')
        self.assertTrue(app.SESSION['pending_duplicate'])
        self.assertTrue(app.SESSION['pending_new'])
        # Attaching to the copy can never turn it back into a replace.
        app.preview_experiments({'flips': {'beta': True}})
        self.assertTrue(app.SESSION['pending_duplicate'])
        with mock.patch.object(app, '_send_import_new',
                               return_value={'created': True}) as new, \
             mock.patch.object(app, '_send_import_replace') as repl, \
             mock.patch.object(app, 'require_connection'):
            app.send_import(True)          # a world IS downloaded here
        repl.assert_not_called()
        self.assertIn('copy is now the open world', new.call_args.kwargs['note'])

class LevelDBSplit(Base):
    def test_preset_expanded_then_player_split_files_path(self):
        seen = {}
        def fake(files, edits, backup_confirmed=False, compact=False, player_key=None):
            seen.update(edits=edits, backup=backup_confirmed,
                        level=files['level.dat'])
            new = dict(files); new['db/000005.ldb'] = b'db'; del new['db/CURRENT']
            return {'files': new, 'changed': True, 'changes': ['player'],
                    'delta': {'changed': {}, 'new': [], 'deleted': ['db/CURRENT']}}
        with mock.patch.object(app.leveldb_player, 'apply_player_edits', fake):
            changes = app.preview_edit({'preset_package': 'maxed_survival'})
        self.assertTrue(seen['backup'])
        for k in ('inventory_preset', 'xp_level', 'full_health',
                  'full_hunger', 'abilities'):
            self.assertIn(k, seen['edits'])
        self.assertEqual(app.SESSION['pending_kind'], 'files')  # db delta fits
        self.assertNotIn('db/CURRENT', app.SESSION['pending_files'])
        self.assertTrue(any('Maxed Survival' in c for c in changes))
        # World half still applied to the level.dat handed to LevelDB.
        self.assertEqual(minecraft.world_summary(seen['level'])['difficulty'], 3)
    def test_no_player_edit_stays_edit_path_and_unavailable_plain(self):
        app.preview_edit({'gamemode': 'creative'})
        self.assertEqual(app.SESSION['pending_kind'], 'edit')
        app.clear_pending_send()
        if not app.leveldb_player.availability()['available']:
            with self.assertRaises(Exception) as cm:
                app.preview_edit({'xp_level': 5})
            self.assertIn('LevelDB', str(cm.exception))
    def test_summary_merge_unavailable_never_fake(self):
        summary = minecraft.world_summary(world()['level.dat'])
        with mock.patch.object(app.leveldb_player, 'read_players',
                               side_effect=app.leveldb_player.LevelDBUnavailable('no DLL here')):
            out = app._merge_leveldb_player(summary, world())
        self.assertFalse(out['inventory']['available'])
        self.assertEqual(out['inventory']['detail'], 'no DLL here')
        self.assertNotIn('player', out['current'])

class Shape(unittest.TestCase):
    def test_import_layout_exact(self):
        a = HTML.index('id="panel-import"'); panel = HTML[a:HTML.index('</section>', a)]
        order = [panel.index(x) for x in ('Worlds (.mcworld)', 'id="importBtn"',
                 'id="importQueue"', 'id="pkgBtn"', 'id="importLinks"',
                 'id="customSeedFold"', 'id="attachedPacksFold"')]
        self.assertEqual(order, sorted(order))
        self.assertEqual(panel.count('<p>'), 2)          # Import + Import Package descriptions
        self.assertEqual(panel.count('type="file"'), 2)  # Import + package zip picker
        self.assertIn('multiple', panel)
        for x in ('custom paintings', 'custom discs', '.mcstructure'):
            self.assertIn(x, panel)
        self.assertNotIn('<details class="wc-fold" id="importLinks" open', panel)
        self.assertGreaterEqual(panel.count('target="_blank"'), 14)
        for gone in ('packFile', 'paintingFile', 'discFile', 'structureFile',
                     'Crazy addons', 'Custom painting</h2>', 'catalog', 'proof'):
            self.assertNotIn(gone, panel)
    def test_one_send_tabs_toast_only_version(self):
        self.assertEqual(HTML.count('>Send to Xbox<'), 1)
        for t in ('world', 'player', 'inventory', 'import'):
            self.assertIn('data-tab="%s"' % t, HTML)
        self.assertNotIn('experimental acknowledgement', HTML)
        self.assertIn('toastExperimental()', HTML)
        self.assertEqual(app.VERSION, '1.0.55'); self.assertIn('v1.0.55', HTML)
        self.assertIn('## 1.0.42 additions', (ROOT / 'README.md').read_text(encoding='utf-8'))
        for p in ('desktop/WockcraftShell/Program.cs',
                  'desktop/WockcraftShell/WockcraftShell.csproj'):
            self.assertIn('1.0.55', (ROOT / p).read_text(encoding='utf-8'))
        for route in ('/api/import/detect', '/api/import/apply', '/api/give-items',
                      '/api/experiments', '/api/packs/reorder', '/api/packs/conflicts',
                      '/api/world/rename', '/api/world/icon', '/api/world/duplicate',
                      '/api/addon-items'):
            self.assertIn(route, HTML + (ROOT / 'engine' / 'app.py').read_text(encoding='utf-8'))

if __name__ == '__main__':
    unittest.main()
