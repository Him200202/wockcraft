"""1.0.42 backend pack tools: give-me-items pack, experiments, pack
order/conflicts, duplicate, rename sync, world icon. Synthetic worlds
only; nothing live is claimed."""
import json, os, sys, unittest, uuid
os.environ.setdefault('WOCKCRAFT_TOKEN', 'test-token-123')
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import minecraft, moblab, packtools1042 as pt
from engine.minecraft import Tag, BYTE, COMPOUND, INT, LONG, STRING, MinecraftError

BP1, BP2 = '11111111-2222-4333-8444-555555555555', '22222222-3333-4444-8555-666666666666'
RP1, RP2 = '33333333-4444-4555-8666-777777777777', '44444444-5555-4666-8777-888888888888'

def level(name='S', experiments=None, base=None):
    root = {'LevelName': Tag(STRING, name), 'GameType': Tag(INT, 0),
            'RandomSeed': Tag(LONG, 1)}
    if experiments is not None:
        root['experiments'] = Tag(COMPOUND, experiments)
    if base:
        root['baseGameVersion'] = Tag(STRING, base)
    return minecraft.build_level_dat(10, root)

def world(extra=None, **kw):
    f = {'level.dat': level(**kw), 'db/CURRENT': b'x\n',
         'levelname.txt': b'S', 'world_behavior_packs.json': b'[]',
         'world_resource_packs.json': b'[]'}
    f.update(extra or {}); return f

def manifest(uid, kind='data', name='Guns'):
    return json.dumps({'format_version': 2,
        'header': {'name': name, 'uuid': uid, 'version': [2, 0, 2],
                   'min_engine_version': [1, 21, 0]},
        'modules': [{'type': kind, 'uuid': str(uuid.uuid4()), 'version': [2, 0, 2]}]}).encode()

def item(ident):
    return ('// creator comment\n' + json.dumps(
        {'minecraft:item': {'description': {'identifier': ident}}})).encode()

def entity(ident):
    return json.dumps({'minecraft:entity': {'description':
                       {'identifier': ident}}}).encode()

def packed():
    """Two behavior + two resource packs, bound, with overlaps."""
    extra = {
        'behavior_packs/guns/manifest.json': manifest(BP1, name='Guns'),
        'behavior_packs/guns/items/ak.json': item('arsenal:ak47'),
        'behavior_packs/guns/items/shared.json': item('x:shared'),
        'behavior_packs/guns/entities/boss.json': entity('x:boss'),
        'behavior_packs/guns/functions/tick.json': b'{"values":[]}',
        'behavior_packs/guns/loot_tables/a.json': b'{}',
        'behavior_packs/more/manifest.json': manifest(BP2, name='More'),
        'behavior_packs/more/items/other.json': item('x:shared'),
        'behavior_packs/more/entities/b.json': entity('x:boss'),
        'behavior_packs/more/functions/tick.json': b'{"values":[]}',
        'behavior_packs/more/loot_tables/a.json': b'{}',
        'resource_packs/tex/manifest.json': manifest(RP1, 'resources', 'Tex'),
        'resource_packs/tex/textures/ak.png': b'a',
        'resource_packs/tex2/manifest.json': manifest(RP2, 'resources', 'Tex2'),
        'resource_packs/tex2/textures/ak.png': b'b',
        'world_behavior_packs.json': json.dumps(
            [{'pack_id': BP1, 'version': [2, 0, 2]},
             {'pack_id': BP2, 'version': [2, 0, 2]}]).encode(),
        'world_resource_packs.json': json.dumps(
            [{'pack_id': RP1, 'version': [2, 0, 2]},
             {'pack_id': RP2, 'version': [2, 0, 2]},
             {'pack_id': '99999999-8888-4777-8666-555555555555',
              'version': [1, 0, 0]}]).encode()}
    return world(extra, base='1.21.50')

def jpeg(width=800, height=450):
    app0 = b'\xff\xe0' + (16).to_bytes(2, 'big') + b'JFIF\x00' + b'\x00' * 9
    sof = (b'\xff\xc0' + (17).to_bytes(2, 'big') + b'\x08'
           + height.to_bytes(2, 'big') + width.to_bytes(2, 'big')
           + b'\x03' + b'\x00' * 9)
    return b'\xff\xd8' + app0 + sof + b'\xff\xd9'

class Give(unittest.TestCase):
    def test_pack_schema_once_guard_fresh_uuids(self):
        a = pt.build_give_items_pack([{'id': 'diamond', 'count': 5},
                                      {'id': 'minecraft:torch'}])
        b = pt.build_give_items_pack([{'id': 'diamond'}])
        self.assertNotEqual(a['uuid'], b['uuid'])
        self.assertNotEqual(a['give_tag'], b['give_tag'])
        m = json.loads(a['files']['manifest.json'])
        self.assertEqual(m['format_version'], 2)
        self.assertEqual(m['modules'][0]['type'], 'data')
        self.assertNotEqual(m['header']['uuid'], m['modules'][0]['uuid'])
        self.assertEqual(m['header']['min_engine_version'], [1, 16, 0])
        tick = json.loads(a['files']['functions/tick.json'])
        self.assertEqual(list(tick), ['values'])
        fn = 'functions/%s.mcfunction' % tick['values'][0]
        self.assertIn(a['give_tag'][len('wockcraft_give_'):], fn)  # unique path
        lines = a['files'][fn].decode().splitlines()
        self.assertIn('give @a[tag=!%s] minecraft:diamond 5' % a['give_tag'], lines)
        self.assertIn('give @a[tag=!%s] minecraft:torch 1' % a['give_tag'], lines)
        self.assertEqual(lines[-1], 'tag @a[tag=!%s] add %s'
                         % (a['give_tag'], a['give_tag']))  # tag last, same tick
        self.assertIn('Achievements', a['warning'])

    def test_addon_items_listed_and_attachable(self):
        f = packed()
        items = pt.list_addon_items(f)
        self.assertIn({'id': 'arsenal:ak47', 'pack': 'Guns', 'packId': BP1,
                       'folder': 'behavior_packs/guns/',
                       'file': 'items/ak.json'}, items)
        new, changes = pt.attach_give_items(
            f, [{'id': 'arsenal:ak47', 'count': 1}, {'id': 'diamond', 'count': 3}])
        bound = json.loads(new['world_behavior_packs.json'])
        self.assertEqual(len(bound), 3)               # through attach_packs
        fn = [n for n in new if n.endswith('.mcfunction')][0]
        self.assertIn('arsenal:ak47 1', new[fn].decode())
        man = json.loads(new['/'.join(fn.split('/')[:2]) + '/manifest.json'])
        self.assertEqual(man['header']['min_engine_version'], [1, 21, 50])
        self.assertTrue(any('Achievements' in c for c in changes))
        self.assertTrue(any('Unproven on Xbox' in c for c in changes))
        self.assertIn('world_behavior_pack_history.json', new)

    def test_wrapped_atoms_still_read(self):
        f = packed()
        f = {n: minecraft.wrap_xbox_atom(n, d) if n.startswith('behavior_packs/')
             else d for n, d in f.items()}
        self.assertIn('arsenal:ak47', [i['id'] for i in pt.list_addon_items(f)])

    def test_injection_and_bad_picks_refused(self):
        for picks in ([{'id': 'diamond\nkill @a'}], [{'id': 'diamond]'}],
                      [{'id': 'minecraft:not_real'}], [{'id': 'other:thing'}],
                      [{'id': 'diamond', 'count': 0}],
                      [{'id': 'diamond', 'count': 32768}],
                      [{'id': 'diamond', 'count': True}],
                      [{'id': 'diamond', 'count': '5'}],
                      [{'id': 'diamond'}, {'id': 'minecraft:diamond'}],
                      [], [{'id': 'diamond'}] * 65, 'diamond'):
            with self.assertRaises(MinecraftError, msg=repr(picks)[:60]):
                pt.build_give_items_pack(picks)

class Experiments(unittest.TestCase):
    def setUp(self):
        self.f = world(experiments={'data_driven_items': Tag(BYTE, 0),
                                    'upcoming': Tag(INT, 1),
                                    'weird': Tag(STRING, 'x')})

    def test_list_only_present(self):
        r = pt.list_experiments(self.f)
        self.assertTrue(r['present'])
        self.assertEqual([e['key'] for e in r['experiments']],
                         ['data_driven_items', 'upcoming', 'weird'])
        self.assertEqual(r['experiments'][1]['enabled'], True)
        self.assertFalse(r['experiments'][2]['editable'])
        self.assertEqual(pt.list_experiments(world()),
                         {'present': False, 'experiments': [],
                          'note': r['note']})

    def test_flip_preserves_types_and_wrapper(self):
        f = dict(self.f)
        f['level.dat'] = minecraft.wrap_xbox_atom('level.dat', f['level.dat'])
        new, changes = pt.apply_experiments(f, {'data_driven_items': True,
                                                'upcoming': False})
        self.assertIsNotNone(minecraft.unwrap_xbox_atom(new['level.dat']))
        exp = minecraft.parse_level_dat(new['level.dat'])[1]['experiments'].value
        self.assertEqual((exp['data_driven_items'].type,
                          exp['data_driven_items'].value), (BYTE, 1))
        self.assertEqual((exp['upcoming'].type, exp['upcoming'].value), (INT, 0))
        self.assertEqual(len(changes), 2)

    def test_absent_uneditable_and_no_compound_refused(self):
        for f, flips in ((self.f, {'beta_apis': True}), (self.f, {'weird': True}),
                         (self.f, {'data_driven_items': 'yes'}),
                         (world(), {'x': True}), (self.f, {})):
            with self.assertRaises(MinecraftError):
                pt.apply_experiments(f, flips)

class OrderConflicts(unittest.TestCase):
    def test_reorder_permutation_only(self):
        f = packed()
        new, changes = pt.reorder_packs(f, 'behavior', [BP2, BP1])
        self.assertEqual([e['pack_id'] for e in
                          json.loads(new['world_behavior_packs.json'])],
                         [BP2, BP1])
        self.assertEqual(json.loads(new['world_behavior_packs.json'])[0]['version'],
                         [2, 0, 2])                    # entries verbatim
        self.assertIn('not verified', changes[0])
        for ids in ([BP1], [BP1, BP1], [BP1, RP1], []):
            with self.assertRaises(MinecraftError):
                pt.reorder_packs(f, 'behavior', ids)
        with self.assertRaises(MinecraftError):
            pt.reorder_packs(f, 'skin', [BP1])

    def test_priority_field_refused(self):
        f = packed()
        f['world_behavior_packs.json'] = json.dumps(
            [{'pack_id': BP1, 'version': [2, 0, 2], 'priority': 1},
             {'pack_id': BP2, 'version': [2, 0, 2]}]).encode()
        with self.assertRaises(MinecraftError):
            pt.reorder_packs(f, 'behavior', [BP2, BP1])

    def test_conflict_report_no_winner_claimed(self):
        r = pt.pack_conflict_report(packed())
        paths = {(c['kind'], c['path']) for c in r['fileConflicts']}
        self.assertIn(('behavior', 'loot_tables/a.json'), paths)
        self.assertIn(('resource', 'textures/ak.png'), paths)
        self.assertNotIn(('behavior', 'manifest.json'), paths)
        tick = [c for c in r['fileConflicts']
                if c['path'] == 'functions/tick.json'][0]
        self.assertIn('additive', tick['note'])
        self.assertEqual([c['id'] for c in r['itemConflicts']], ['x:shared'])
        self.assertEqual([c['id'] for c in r['entityConflicts']], ['x:boss'])
        for c in r['fileConflicts'] + r['itemConflicts'] + r['entityConflicts']:
            self.assertIsNone(c['winner'])
            self.assertTrue(all(p['order'] is not None for p in c['packs']))
        self.assertEqual(len(r['notChecked']), 1)      # bound, no folder
        self.assertIn('not verified', r['priorityNote'])

class RenameDuplicateIcon(unittest.TestCase):
    def test_rename_sync(self):
        new, _c = pt.rename_world(world(), '  New Name ')
        self.assertEqual(minecraft.parse_level_dat(new['level.dat'])[1]
                         ['LevelName'].value, 'New Name')
        self.assertEqual(new['levelname.txt'], b'New Name')
        for bad in ('', 'x' * 65, 'a\nb', None, 5):
            with self.assertRaises(MinecraftError):
                pt.rename_world(world(), bad)

    def test_duplicate_pure_transform(self):
        f = packed()
        f['EMBEDDED_' + 'a' * 40] = b'opaque'
        f['CLOUD_TIMESTAMP'] = b'123'
        r = pt.duplicate_world_files(f)
        self.assertEqual(r['displayName'], 'S copy')
        self.assertEqual(set(r['files']), set(f))
        for n in f:
            if n not in ('level.dat', 'levelname.txt'):
                self.assertEqual(r['files'][n], f[n], n)   # byte-for-byte
        self.assertIn('_send_import_new', r['integration'])
        self.assertIn('REPLACES', r['integration'])
        long = pt.duplicate_world_files(world(name='x' * 64))
        self.assertLessEqual(len(long['displayName']), 64)
        self.assertTrue(long['displayName'].endswith(' copy'))

    def test_icon(self):
        self.assertEqual(pt.validate_world_icon(jpeg())['width'], 800)
        f = world({'world_icon.png': b'old', 'world_icon.jpeg': b'old'})
        new, changes = pt.set_world_icon(f, jpeg(400, 400))
        self.assertEqual(new['world_icon.jpeg'], jpeg(400, 400))
        self.assertNotIn('world_icon.png', new)
        self.assertTrue(any('800x450' in c for c in changes))
        self.assertTrue(any('retakes this picture' in c for c in changes))
        for bad in (b'\x89PNG\r\n\x1a\n' + b'0' * 40, b'', b'\xff\xd8\xff',
                    jpeg()[:-2], b'\xff\xd8\xff' + b'0' * (5 * 1024 * 1024)):
            with self.assertRaises(MinecraftError):
                pt.validate_world_icon(bad)

if __name__ == '__main__':
    unittest.main()
