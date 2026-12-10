import pathlib
import io, json, sys, unittest, zipfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import minecraft, moblab, worldtools
from engine.minecraft import Tag, INT, LONG, BYTE, STRING, COMPOUND, FLOAT, LIST, DOUBLE
from test_wockcraft import synthetic

def world():
    root = {'LevelName': Tag(STRING, 'Survival'), 'GameType': Tag(INT, 0),
            'Difficulty': Tag(INT, 2), 'Time': Tag(LONG, 50000),
            'commandsEnabled': Tag(BYTE, 0), 'hasBeenLoadedInCreative': Tag(BYTE, 1),
            'RandomSeed': Tag(LONG, 12345),
            'SpawnX': Tag(INT, 10), 'SpawnY': Tag(INT, 70), 'SpawnZ': Tag(INT, -5),
            'Player': Tag(COMPOUND, {
                'PlayerLevel': Tag(INT, 3),
                'Pos': Tag(LIST, (DOUBLE, [Tag(DOUBLE, 999.0), Tag(DOUBLE, -60.0), Tag(DOUBLE, 999.0)])),
                'Inventory': Tag(LIST, (COMPOUND, []))})}
    return {'level.dat': minecraft.build_level_dat(10, root),
            'db/000001.log': b'leveldb-bytes', 'levelname.txt': b'Survival'}

def pack_zip(kind='data', name='Cool Mobs', uuid='11111111-2222-4333-8444-555555555555'):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        z.writestr('manifest.json', json.dumps({
            'format_version': 2,
            'header': {'name': name, 'uuid': uuid, 'version': [1, 2, 3]},
            'modules': [{'type': kind, 'uuid': 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee',
                         'version': [1, 2, 3]}]}))
        z.writestr('entities/custom.json', '{}')
    return buf.getvalue()

class PackTests(unittest.TestCase):
    def test_attach_behavior_pack(self):
        packs = moblab.read_pack(pack_zip())
        self.assertEqual(packs[0]['kind'], 'behavior')
        files, changes = moblab.attach_packs(world(), packs)
        entries = json.loads(files['world_behavior_packs.json'])
        self.assertEqual(entries[0]['version'], [1, 2, 3])
        self.assertTrue(any(n.startswith('behavior_packs/') for n in files))
        self.assertTrue(changes)
    def test_attach_addon_both_kinds(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            for folder, kind, u in (('bp', 'data', '11111111-2222-4333-8444-555555555555'),
                                    ('rp', 'resources', '22222222-3333-4444-8555-666666666666')):
                z.writestr(folder + '/manifest.json', json.dumps({
                    'format_version': 2,
                    'header': {'name': folder, 'uuid': u, 'version': [1, 0, 0]},
                    'modules': [{'type': kind, 'uuid': 'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee',
                                 'version': [1, 0, 0]}]}))
        packs = moblab.read_pack(buf.getvalue())
        self.assertEqual({p['kind'] for p in packs}, {'behavior', 'resource'})
        files, _ = moblab.attach_packs(world(), packs)
        self.assertIn('world_resource_packs.json', files)
    def test_bad_pack_refused(self):
        with self.assertRaises(minecraft.MinecraftError):
            moblab.read_pack(pack_zip(uuid='not-a-uuid'))
        with self.assertRaises(minecraft.MinecraftError):
            moblab.read_pack(b'nope')
    def test_presets(self):
        files, changes = moblab.apply_mob_preset(world(), 'passive_mobs')
        _v, root = minecraft.parse_level_dat(files['level.dat'])
        self.assertEqual(root['Difficulty'].value, 0)
        files, changes = moblab.apply_mob_preset(world(), 'buffed_boss', boss_health=500)
        self.assertIn('world_behavior_packs.json', files)
        self.assertTrue(any('experimental' in c for c in changes))
        files, _ = moblab.apply_mob_preset(world(), 'custom_pack', pack_data=pack_zip('resources'))
        self.assertIn('world_resource_packs.json', files)

class ActorTests(unittest.TestCase):
    def test_actor_edit_round_trip(self):
        root = {'identifier': Tag(STRING, 'minecraft:zombie'),
                'Attributes': Tag(LIST, (COMPOUND, [Tag(COMPOUND, {
                    'Name': Tag(STRING, 'minecraft:health'),
                    'Current': Tag(FLOAT, 20.0), 'DefaultMax': Tag(FLOAT, 20.0)})]))}
        data = moblab.build_actor(root)
        parsed = moblab.parse_actor(data)
        self.assertEqual(moblab.actor_summary(parsed)['health'], 20.0)
        moblab.edit_actor(parsed, health=200, custom_name='Boss')
        again = moblab.parse_actor(moblab.build_actor(parsed))
        self.assertEqual(moblab.actor_summary(again)['health'], 200.0)
        self.assertEqual(moblab.actor_summary(again)['customName'], 'Boss')

class CatalogTests(unittest.TestCase):
    def test_parse_catalog(self):
        text = (Path(__file__).resolve().parent.parent / 'WORLD-CATALOG.md').read_text()
        entries = moblab.parse_catalog(text)
        self.assertGreaterEqual(len(entries), 20)
        self.assertTrue(all(e['url'].startswith('http') for e in entries))
        self.assertTrue(any('Parkour' in e['category'] for e in entries))
    def test_parse_addon_catalog(self):
        text = (Path(__file__).resolve().parent.parent / 'ADDON-CATALOG.md').read_text()
        entries = moblab.parse_addon_catalog(text)
        self.assertGreaterEqual(len(entries), 15)
        self.assertTrue(all(e['url'].startswith('http') for e in entries))
        cats = {e['category'] for e in entries}
        self.assertTrue({'Mob mods','Furniture','Guns','Vehicles','Magic','QoL'} <= cats)

class InventoryAchievementTests(unittest.TestCase):
    def test_inventory_preset(self):
        new, changes = minecraft.apply_quick_options(
            world()['level.dat'], {'inventory_preset': 'enchanted_gear'})
        _v, root = minecraft.parse_level_dat(new)
        items = root['Player'].value['Inventory'].value[1]
        self.assertEqual(len(items), 8)
        self.assertIn('tag', items[0].value)
        self.assertTrue(any('grey area' in c for c in changes))
    def test_inventory_skipped_without_player(self):
        new, changes = minecraft.apply_quick_options(
            synthetic(), {'inventory_preset': 'starter_kit'})
        # synthetic() has a Player without Inventory -> preset creates it
        _v, root = minecraft.parse_level_dat(new)
        self.assertIn('Inventory', root['Player'].value)
    def test_achievements_reenable_warns(self):
        new, changes = minecraft.apply_quick_options(
            world()['level.dat'], {'achievements_reenable': True, 'experimental_ack': True})
        _v, root = minecraft.parse_level_dat(new)
        self.assertEqual(root['hasBeenLoadedInCreative'].value, 0)
        self.assertTrue(any('UNPROVEN' in c for c in changes))
    def test_achievements_full_blockers_and_conflicts(self):
        from engine.minecraft import (Tag, BYTE, INT, COMPOUND, build_level_dat,
                                      parse_level_dat, achievement_status)
        root = {'GameType': Tag(INT, 1), 'Generator': Tag(INT, 2),
                'hasLockedBehaviorPack': Tag(BYTE, 1),
                'isFromLockedTemplate': Tag(BYTE, 1),
                'experiments': Tag(COMPOUND, {
                    'experiments_ever_used': Tag(BYTE, 1),
                    'saved_with_toggled_experiments': Tag(BYTE, 1),
                    'cameras': Tag(BYTE, 1)})}
        data = build_level_dat(3, root)
        self.assertFalse(achievement_status(root)['eligibleLikely'])
        with self.assertRaises(Exception):  # ack required
            minecraft.apply_quick_options(data, {'achievements_reenable': True})
        with self.assertRaises(Exception):  # cheats conflict
            minecraft.apply_quick_options(data, {'achievements_reenable': True,
                'experimental_ack': True, 'enable_cheats': True})
        new, changes = minecraft.apply_quick_options(data,
            {'achievements_reenable': True, 'experimental_ack': True})
        _v, r = parse_level_dat(new)
        self.assertEqual(r['GameType'].value, 0)
        self.assertEqual(r['hasLockedBehaviorPack'].value, 0)
        self.assertEqual(r['experiments'].value['cameras'].value, 0)
        # flat remains an honest blocker, never converted
        self.assertEqual(achievement_status(r)['blockers'],
                         ['Generator=flat (flat worlds cannot earn achievements)'])
        self.assertTrue(any('does NOT unlock' in c for c in changes))

class RescueTests(unittest.TestCase):
    def test_report_and_teleport(self):
        report = worldtools.rescue_report(world())
        self.assertTrue(report['healthy'])
        files, changes = worldtools.teleport_player_to_spawn(world())
        _v, root = minecraft.parse_level_dat(files['level.dat'])
        pos = [t.value for t in root['Player'].value['Pos'].value[1]]
        self.assertEqual(pos, [10.0, 71.0, -5.0])
    def test_seed_and_chunk_plan(self):
        self.assertEqual(worldtools.seed_info(world())['seed'], 12345)
        plan = worldtools.chunk_reset_plan(0, 0, radius=1)
        self.assertEqual(plan['count'], 9)
        self.assertTrue(plan['dryRun'])
        with self.assertRaises(minecraft.MinecraftError):
            worldtools.chunk_reset_plan(0, 0, dimension=9)
    def test_chunk_plan_experimental_tag(self):
        plan = worldtools.chunk_reset_plan(0, 0, radius=0)
        self.assertTrue(plan['experimental'])
        self.assertIn('[experimental]', plan['feasibility'])
        self.assertIn('Send to Xbox confirmation', plan['feasibility'])
    def test_entity_preview_experimental_dry_run(self):
        prev = moblab.experimental_entity_preview(health=500, custom_name='Boss')
        self.assertTrue(prev['experimental'])
        self.assertTrue(prev['dryRun'])
        self.assertTrue(all('[experimental]' in c for c in prev['changes']))
        self.assertIn('Nothing was written', prev['warning'])
    def test_ui_experimental_tags_and_ack(self):
        html = (pathlib.Path(__file__).resolve().parent.parent / 'ui' / 'index.html').read_text()
        self.assertIn('Direct mob/entity editing [experimental]', html)
        self.assertIn('Chunk reset [experimental]', html)
        self.assertIn('experimental_ack', html)
        self.assertIn('chunk_experimental_ack', html)
    def test_death_location_absent(self):
        self.assertFalse(worldtools.death_location(world())['found'])

if __name__ == '__main__':
    unittest.main()
