"""1.0.26: crazy-addon import, real inventory, nothing guessed."""
import io, json, os, sys, unittest, zipfile
os.environ.setdefault('WOCKCRAFT_TOKEN', 'test-token-123')  # app import order (art tests)
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app, minecraft, moblab
from engine.minecraft import Tag, INT, LONG, BYTE, STRING, COMPOUND, LIST, SHORT
HTML = (ROOT / 'ui' / 'index.html').read_text()
BP = '11111111-2222-4333-8444-555555555555'
RP = '22222222-3333-4444-8555-666666666666'

def world(player=None, extra=None):
    root = {'LevelName': Tag(STRING, 'Survival'), 'GameType': Tag(INT, 0),
            'Difficulty': Tag(INT, 2), 'RandomSeed': Tag(LONG, 1)}
    if player is not None:
        root['Player'] = Tag(COMPOUND, player)
    f = {'level.dat': minecraft.build_level_dat(10, root), 'db/CURRENT': b'x\n'}
    f.update(extra or {}); return f

def pack(kind='data', name='Guns', uid=BP, files=None, deps=None, mev=None):
    h = {'name': name, 'uuid': uid, 'version': [1, 0, 0]}
    if mev: h['min_engine_version'] = mev
    m = {'format_version': 2, 'header': h,
         'modules': [{'type': kind, 'uuid': 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee', 'version': [1, 0, 0]}]}
    if deps: m['dependencies'] = deps
    b = io.BytesIO()
    with zipfile.ZipFile(b, 'w') as z:
        z.writestr('manifest.json', json.dumps(m))
        for k, v in (files or {}).items(): z.writestr(k, v)
    return b.getvalue()

def nested():
    b = io.BytesIO()
    with zipfile.ZipFile(b, 'w') as z:
        z.writestr('Guns BP.mcpack', pack(files={'entities/gun.json': '{}',
            'items/rifle.json': '{}', 'blocks/crate.json': '{}',
            'scripts/main.js': '//'}, mev=[1, 21, 0],
            deps=[{'uuid': RP, 'version': [1, 0, 0]},
                  {'module_name': '@minecraft/server', 'version': '1.0.0'}]))
        z.writestr('Guns RP.mcpack', pack('resources', 'Guns RP', RP,
                                          {'textures/gun.png': b'x'}))
    return b.getvalue()

class AddonTests(unittest.TestCase):
    def test_nested_mcaddon_bp_rp_preview_and_folders(self):
        packs = moblab.read_pack(nested())
        self.assertEqual({p['kind'] for p in packs}, {'behavior', 'resource'})
        files, changes = moblab.attach_packs(world(), packs)
        folders = {n.split('/')[1] for n in files if '_packs/' in n and n.count('/') >= 2}
        self.assertTrue(all(len(f) <= 10 for f in folders), folders)
        text = '\n'.join(changes)
        for x in ('Guns', '5 files', '1 entities', '1 items', '1 blocks',
                  '1 scripts', 'min_engine_version 1.21.0', '@minecraft/server',
                  'behavior packs disable', 'does not auto-enable', 'burner'):
            self.assertIn(x, text)
        self.assertNotIn('NOT in this upload', text)  # RP dep satisfied
        # send path wraps pack atoms, EMBEDDED names
        _w, encoded, names = app.prepare_xbox_world_files(files)
        key = next(n for n in files if n.endswith('entities/gun.json'))
        self.assertEqual(names[key], app.embedded_atom_name(key))
        self.assertEqual(minecraft.unwrap_xbox_atom(encoded[names[key]]), (key, b'{}'))
    def test_wrapped_bindings_attach_list_remove(self):
        bind = json.dumps([{'pack_id': '99999999-8888-4777-8666-555555555555',
                            'version': [1, 0, 0]}]).encode()
        w = world(extra={'world_behavior_packs.json':
                         minecraft.wrap_xbox_atom('world_behavior_packs.json', bind)})
        self.assertEqual(len(moblab.list_attached_packs(w)), 1)
        files, _ = moblab.attach_packs(w, moblab.read_pack(nested()))
        self.assertEqual(len(json.loads(files['world_behavior_packs.json'])), 2)
        wrapped = dict(files)
        wrapped['world_behavior_packs.json'] = minecraft.wrap_xbox_atom(
            'world_behavior_packs.json', files['world_behavior_packs.json'])
        new, _ = moblab.remove_pack(wrapped, 'behavior', BP)
        self.assertEqual(len(json.loads(new['world_behavior_packs.json'])), 1)
    def test_skin_refusal_and_missing_dependency(self):
        with self.assertRaises(minecraft.MinecraftError) as cm:
            moblab.read_pack(pack('skin_pack', 'Skins', files={'skins.json': '{}'}))
        self.assertIn('profile skin', str(cm.exception))
        _f, changes = moblab.attach_packs(world(), moblab.read_pack(pack(
            deps=[{'uuid': RP, 'version': [2, 0, 0]}])))
        self.assertIn('WARNING', '\n'.join(changes))
        self.assertIn('NOT in this upload', '\n'.join(changes))
    def test_long_path_and_zip_guards(self):
        with self.assertRaises(minecraft.MinecraftError) as cm:
            moblab.attach_packs(world(), moblab.read_pack(pack(
                files={'entities/' + 'a' * 240 + '.json': '{}'})))
        self.assertIn('255', str(cm.exception))
        b = io.BytesIO()
        with zipfile.ZipFile(b, 'w') as z: z.writestr('../evil.json', '{}')
        with self.assertRaises(minecraft.MinecraftError): moblab.read_pack(b.getvalue())
        deep = pack()
        for _ in range(5):
            b = io.BytesIO()
            with zipfile.ZipFile(b, 'w') as z: z.writestr('inner.mcaddon', deep)
            deep = b.getvalue()
        with self.assertRaises(minecraft.MinecraftError) as cm: moblab.read_pack(deep)
        self.assertIn('too deep', str(cm.exception))
        old = moblab.PACK_MAX_UNCOMPRESSED
        moblab.PACK_MAX_UNCOMPRESSED = 100
        try:
            with self.assertRaises(minecraft.MinecraftError):
                moblab.read_pack(pack(files={'entities/big.json': 'x' * 500}))
        finally: moblab.PACK_MAX_UNCOMPRESSED = old
        old = moblab.PACK_MAX_FILES; moblab.PACK_MAX_FILES = 2
        try:
            with self.assertRaises(minecraft.MinecraftError):
                moblab.read_pack(pack(files={'a.json': '1', 'b.json': '2'}))
        finally: moblab.PACK_MAX_FILES = old
    def test_replace_same_uuid_and_wrapper_decode(self):
        files, _ = moblab.attach_packs(world(), moblab.read_pack(nested()))
        files2, changes = moblab.attach_packs(files, moblab.read_pack(
            pack(files={'entities/new.json': '{}'})))
        self.assertFalse(any(n.endswith('entities/gun.json') for n in files2))
        self.assertIn('Replaced', '\n'.join(changes))
        key = next(n for n in files2 if n.endswith('entities/new.json'))
        atom = app.embedded_atom_name(key)
        decoded, _a, _e, unknown = app.decode_atom_files(
            {atom: minecraft.wrap_xbox_atom(key, b'{}')})
        self.assertIn(key, decoded); self.assertEqual(unknown, [])

def placeholder(slot, name='', count=0):
    return Tag(COMPOUND, {'Name': Tag(STRING, name), 'Count': Tag(BYTE, count),
                          'Damage': Tag(SHORT, 0), 'Slot': Tag(BYTE, slot)})

class InventoryTests(unittest.TestCase):
    def test_36_placeholders_are_36_free(self):
        inv = [placeholder(i, 'minecraft:air' if i % 2 else '', 0) for i in range(36)]
        w = world({'Inventory': Tag(LIST, (COMPOUND, inv))})
        summary = minecraft.world_summary(w['level.dat'])['inventory']
        self.assertEqual((summary['occupied'], summary['free'], summary['items']), (0, 36, []))
        data, changes = minecraft.apply_quick_options(w['level.dat'],
                                                      {'inventory_preset': 'starter_kit'})
        root = minecraft.parse_level_dat(data)[1]
        items = root['Player'].value['Inventory'].value[1]
        slots = [i.value['Slot'].value for i in items]
        self.assertEqual(len(slots), len(set(slots)))  # placeholders replaced
        self.assertEqual(minecraft.inventory_summary(root)['occupied'], 8)
        data, _ = minecraft.apply_quick_options(w['level.dat'], {'inventory_items': [
            {'id': 'diamond', 'count': 3, 'slot': 'auto'}]})
        self.assertEqual(minecraft.world_summary(data)['inventory']['occupied'], 1)
        data, _ = minecraft.apply_quick_options(w['level.dat'], {'armor_material': 'iron'})
        self.assertEqual(minecraft.world_summary(data)['inventory']['occupied'], 6)
    def test_absent_and_empty(self):
        s = minecraft.world_summary(world()['level.dat'])['inventory']
        self.assertFalse(s['available']); self.assertIn("can't read", s['detail'])
        w = world({'Inventory': Tag(LIST, (COMPOUND, []))})
        self.assertEqual(minecraft.world_summary(w['level.dat'])['inventory']['free'], 36)
    def test_world_switch_clears_stale(self):
        saved, state = dict(app.SESSION), dict(app.STATE)
        try:
            app.SESSION.update(pending_files={'x': b'1'}, import_files={'x': b'1'},
                               pending_seeded={'x': b'1'}, edited=b'x',
                               level_data_raw=b'x', previews={'a': 1})
            app.set_pending_send('files', 'Old')
            w = world()
            sel = app._store_downloaded_world(
                'WORLDx,savedgame', w, Path('/tmp/wc-test'), {}, {'container': {}},
                None, {}, False, [], w['level.dat'],
                minecraft.world_summary(w['level.dat']))
            self.assertTrue(sel['downloadId'])
            for k in ('pending_files', 'import_files', 'pending_seeded', 'edited', 'level_data_raw'):
                self.assertIsNone(app.SESSION[k], k)
            self.assertEqual(app.SESSION['previews'], {})
            self.assertIsNone(app.STATE['pendingSend'])
            self.assertFalse(sel['inventory']['available'])
        finally:
            app.SESSION.clear(); app.SESSION.update(saved)
            app.STATE.clear(); app.STATE.update(state)

class HonestyTests(unittest.TestCase):
    def test_no_guessed_items_or_writes(self):
        ids = {i['id'] for i in minecraft.item_catalog()}
        for x in ('diamond_spear', 'red_wool_stairs', 'black_concrete_slab',
                  'red_shrub', 'shelf_mushroom', 'calcite_slab', 'snow_bricks'):
            self.assertNotIn(x, ids)
        for x in ('bundle', 'black_bundle', 'trial_key', 'ominous_trial_key',
                  'wind_charge', 'calcite_wall', 'snow_brick_wall'):
            self.assertIn(x, ids)
        self.assertFalse(hasattr(moblab, 'buffed_boss_pack'))
        self.assertNotIn('fire_resistance_potion',
                         (ROOT / 'engine/minecraft.py').read_text())
        with self.assertRaises(Exception):
            app.preview_seeded_world({'seed': '1'})
        w = world({'PlayerLevel': Tag(INT, 1)})
        with self.assertRaises(minecraft.MinecraftError):
            minecraft.apply_quick_options(w['level.dat'],
                                          {'player_stats': {'xp_points': 50}})
        data, changes = minecraft.apply_quick_options(
            w['level.dat'], {'player_stats': {'health': 10}})
        self.assertIn('skipped: not in level.dat', '\n'.join(changes))
        self.assertNotIn('Attributes', minecraft.parse_level_dat(data)[1]['Player'].value)
        self.assertNotIn('eligibleLikely', minecraft.achievement_status({}))
    def test_maps_and_ui(self):
        e = app.seeds_catalog()['entries']
        self.assertEqual(len(e), 75)
        builds = {x['name']: x for x in e if x['kind'] == 'build'}
        self.assertEqual(len(builds), 16)
        for n, url in (
            ('30 Ways to Die 2', 'https://www.minecraftmaps.com/49663-30-ways-to-die-2'),
            ('The Last Fortress', 'https://www.minecraftmaps.com/51837-minecraft-bedrock-pvp-map-the-last-fortress'),
            ('Hospitals Echo: The Tombs Curse', 'https://www.minecraftmaps.com/52063-hospitals-echo-the-tombs-curse')):
            self.assertEqual(builds[n]['downloadUrl'], url)
            self.assertIsNone(builds[n]['image'])
        for x in ('Crazy addons — guns, cars, mobs', "Skin packs don't work on Xbox",
                  'Not in level.dat', 'computed biome render', 'clearStaleEdits',
                  'inventoryStatus', 'https://www.minecraftmaps.com/search',
                  'only download listings labelled Bedrock Edition/.mcworld',
                  'Seeded upload unavailable', 'data-count="seeds">75'):
            self.assertIn(x, HTML)
        self.assertNotIn('minecraftmaps.com/images', HTML)
        self.assertEqual(HTML.count('>Send to Xbox</button>'), 1)
    def test_version(self):
        self.assertEqual(app.VERSION, '1.0.26'); self.assertIn('v1.0.26', HTML)

if __name__ == '__main__':
    unittest.main()
