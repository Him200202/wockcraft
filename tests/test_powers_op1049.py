"""1.0.49: Powers pack + OP item builder. Synthetic worlds/players
only; nothing live on Xbox is claimed."""
import json, os, sys, tempfile, unittest
os.environ.setdefault('WOCKCRAFT_TOKEN', 'test-token-123')
from pathlib import Path
from unittest import mock
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app, leveldb_player as L, minecraft as m, moblab, powers1049 as pw
from engine.minecraft import (Tag, BYTE, SHORT, INT, LONG, STRING, LIST,
                              COMPOUND, MinecraftError)
HTML = (ROOT / 'ui/index.html').read_text(encoding='utf-8')
NATIVE = L.availability()['available']
ADDON = [{'id': 'arsenal:ak47', 'pack': 'Arsenal'}]


def level(name='S'):
    return m.build_level_dat(10, {'LevelName': Tag(STRING, name),
                                  'GameType': Tag(INT, 0),
                                  'RandomSeed': Tag(LONG, 1),
                                  'baseGameVersion': Tag(STRING, '1.21.50')})


def world(extra=None):
    f = {'level.dat': level(), 'db/CURRENT': b'x\n',
         'levelname.txt': b'S', 'world_behavior_packs.json': b'[]',
         'world_resource_packs.json': b'[]'}
    f.update(extra or {})
    return f


def player():
    return {'Inventory': Tag(LIST, (COMPOUND, [
                m._item('minecraft:dirt', 1, 0),
                m._item('minecraft:cobblestone', 2, 5)])),
            'Armor': Tag(LIST, (COMPOUND, [])),
            'Offhand': Tag(LIST, (COMPOUND, []))}


class PowersPack(unittest.TestCase):
    def test_manifest_stable_uuids_only_enabled_powers(self):
        a = pw.build_powers_pack(['vein_miner', 'double_jump'])
        b = pw.build_powers_pack(['double_jump'])
        self.assertEqual(a['uuid'], b['uuid'])          # stable header
        self.assertEqual(a['uuid'], pw.HEADER_UUID)
        self.assertEqual(a['powers'], ['double_jump', 'vein_miner'])
        man = json.loads(a['files']['manifest.json'])
        self.assertEqual(man['format_version'], 2)
        self.assertEqual(man['header']['name'], 'Wockcraft Powers')
        self.assertEqual(man['header']['uuid'], pw.HEADER_UUID)
        self.assertEqual(man['header']['min_engine_version'], [1, 26, 70])
        kinds = {mod['type']: mod for mod in man['modules']}
        self.assertEqual(kinds['script']['entry'], 'scripts/main.js')
        self.assertEqual(kinds['script']['language'], 'javascript')
        self.assertEqual(kinds['script']['uuid'], pw.SCRIPT_UUID)
        self.assertEqual(kinds['data']['uuid'], pw.DATA_UUID)
        self.assertEqual(man['dependencies'],
                         [{'module_name': '@minecraft/server',
                           'version': '2.12.0'}])
        script = a['files']['scripts/main.js'].decode()
        self.assertTrue(script.startswith(
            '// wockcraft-powers:double_jump,vein_miner'))
        self.assertIn('safe("double_jump"', script)
        self.assertIn('safe("vein_miner"', script)
        self.assertIn('breakConnected', script)
        for off in ('tree_feller', 'item_magnet', 'super_speed',
                    'no_fall_damage'):
            self.assertNotIn(off, script)
        only = b['files']['scripts/main.js'].decode()
        self.assertNotIn('breakConnected', only)  # helper only when needed
        self.assertNotIn('vein_miner', only)

    def test_each_power_script_route(self):
        script = pw.build_script(list(pw.POWER_IDS))
        for token in ('player.isJumping', 'applyImpulse',
                      'world.afterEvents.playerBreakBlock',
                      'setblock ', 'air destroy', 'isSneaking',
                      'minecraft:item', 'addEffect("speed"',
                      'world.beforeEvents.entityHurt', '"fall"',
                      'event.cancel = true'):
            self.assertIn(token, script)
        # defensive: every power registers inside safe(...)
        for power in pw.POWER_IDS:
            self.assertIn('safe("%s"' % power, script)

    def test_unknown_and_empty_refused(self):
        with self.assertRaises(MinecraftError):
            pw.build_powers_pack(['fly'])
        with self.assertRaises(MinecraftError):
            pw.build_powers_pack([])
        with self.assertRaises(MinecraftError):
            pw.apply_powers(world(), 'double_jump')

    def test_attach_replace_detect_remove(self):
        files, changes = pw.apply_powers(world(), ['double_jump',
                                                   'super_speed'])
        self.assertTrue(any('achievement' in c.lower() for c in changes))
        state = pw.current_powers(files)
        self.assertEqual(state, {'attached': True,
                                 'powers': ['double_jump', 'super_speed'],
                                 'detectable': True, 'injects': [], 'morph': None, 'scale': 1,
                                 'events': [], 'eventFreq': 3, 'allPlayers': {},
                                 'speedAmp': 2})
        bound = json.loads(files['world_behavior_packs.json'])
        self.assertEqual([e['pack_id'] for e in bound], [pw.HEADER_UUID])
        folders = {n.split('/')[1] for n in files
                   if n.startswith('behavior_packs/')}
        self.assertEqual(len(folders), 1)
        self.assertLessEqual(len(folders.pop()), 10)
        # Re-apply replaces, never stacks a second binding/folder.
        files2, _ = pw.apply_powers(files, ['item_magnet'])
        bound2 = json.loads(files2['world_behavior_packs.json'])
        self.assertEqual([e['pack_id'] for e in bound2], [pw.HEADER_UUID])
        self.assertEqual(pw.current_powers(files2)['powers'], ['item_magnet'])
        folders2 = {n.split('/')[1] for n in files2
                    if n.startswith('behavior_packs/')}
        self.assertEqual(len(folders2), 1)
        # All off detaches cleanly.
        files3, changes3 = pw.apply_powers(files2, [])
        self.assertEqual(json.loads(files3['world_behavior_packs.json']), [])
        self.assertFalse(any(n.startswith('behavior_packs/')
                             for n in files3))
        self.assertEqual(pw.current_powers(files3),
                         {'attached': False, 'powers': [],
                          'detectable': True, 'injects': [], 'morph': None, 'scale': 1,
                                 'events': [], 'eventFreq': 3, 'allPlayers': {},
                                 'speedAmp': None})
        self.assertIn('all off', changes3[0])
        # All off with nothing attached is a plain no-op.
        same, changes4 = pw.apply_powers(world(), [])
        self.assertIn('nothing changed', changes4[0])

    def test_bound_but_folder_missing_not_guessed(self):
        files = world({'world_behavior_packs.json': json.dumps(
            [{'pack_id': pw.HEADER_UUID, 'version': [1, 0, 0]}]).encode()})
        self.assertEqual(pw.current_powers(files),
                         {'attached': True, 'powers': [],
                          'detectable': False, 'injects': [], 'morph': None, 'scale': 1,
                                 'events': [], 'eventFreq': 3, 'allPlayers': {},
                                 'speedAmp': None})


class OpItemBuilder(unittest.TestCase):
    SPEC = {'id': 'netherite_sword', 'count': 1, 'slot': 0,
            'name': 'God Sword', 'lore': ['Forged in Wockcraft', ''],
            'enchants': [{'name': 'sharpness', 'level': 255},
                         {'name': 'looting', 'level': 10}],
            'unbreakable': True, 'keep_on_death': True}

    def test_nbt_name_lore_enchant255_unbreakable(self):
        clean = m.validate_built_item(self.SPEC)
        self.assertEqual(clean['id'], 'minecraft:netherite_sword')
        self.assertEqual(clean['lore'], ['Forged in Wockcraft'])
        item = m.build_built_item_nbt(clean, 0).value
        self.assertEqual(item['Name'].value, 'minecraft:netherite_sword')
        self.assertEqual(item['Count'].value, 1)
        self.assertEqual(item['Slot'].value, 0)
        tag = item['tag'].value
        self.assertEqual(tag['display'].value['Name'].value, 'God Sword')
        lore = tag['display'].value['Lore']
        self.assertEqual(lore.value[0], STRING)
        self.assertEqual([t.value for t in lore.value[1]],
                         ['Forged in Wockcraft'])
        ench = {e.value['id'].value: e.value['lvl'].value
                for e in tag['ench'].value[1]}
        self.assertEqual(ench, {9: 255, 14: 10})   # sharpness, looting
        self.assertEqual(tag['Unbreakable'].value, 1)
        self.assertEqual(tag['minecraft:keep_on_death'].value, 1)

    def test_plain_item_has_no_tag(self):
        clean = m.validate_built_item({'id': 'diamond', 'count': 64,
                                       'slot': 35})
        item = m.build_built_item_nbt(clean, 35).value
        self.assertNotIn('tag', item)
        self.assertEqual(item['Count'].value, 64)

    def test_refusals(self):
        bad = [
            {'id': 'not_a_real_item', 'slot': 0},
            {'id': 'arsenal:ak47', 'slot': 0},               # undeclared
            {'id': 'diamond_sword', 'count': 2, 'slot': 0},  # over stack
            {'id': 'diamond', 'slot': 'auto'},               # exact only
            {'id': 'diamond', 'slot': 36},
            {'id': 'diamond', 'slot': 0,
             'enchants': [{'name': 'sharpness', 'level': 256}]},
            {'id': 'diamond', 'slot': 0,
             'enchants': [{'name': 'sharpness', 'level': 0}]},
            {'id': 'diamond', 'slot': 0,
             'enchants': [{'name': 'nope', 'level': 1}]},
            {'id': 'diamond', 'slot': 0,
             'enchants': [{'name': 'sharpness', 'level': 1},
                          {'name': 'sharpness', 'level': 2}]},
            {'id': 'diamond', 'slot': 0, 'name': 'x' * 65},
            {'id': 'diamond', 'slot': 0, 'name': 'bad\nname'},
            {'id': 'diamond', 'slot': 0, 'lore': ['x'] * 9},
            {'id': 'diamond', 'slot': 0, 'unbreakable': 'yes'},
        ]
        for spec in bad:
            with self.assertRaises(MinecraftError, msg=str(spec)):
                m.validate_built_item(spec)
        # Addon id works only when this world declares it.
        clean = m.validate_built_item({'id': 'arsenal:ak47', 'slot': 1},
                                      ADDON)
        self.assertEqual(clean['id'], 'arsenal:ak47')

    def test_slot_delivery_untouched_others(self):
        p = player()
        changes = L._apply_edits(p, {'built_item': self.SPEC}, [])
        inv = {m._item_slot(i): i for i in p['Inventory'].value[1]}
        self.assertEqual(inv[0].value['Name'].value,
                         'minecraft:netherite_sword')
        self.assertEqual(inv[5].value['Name'].value,
                         'minecraft:cobblestone')   # untouched
        self.assertEqual(inv[5].value['Count'].value, 2)
        self.assertIn('sharpness 255', changes[0])
        self.assertIn('over the vanilla cap', changes[0])
        # Armor + offhand slots ride the same route.
        L._apply_edits(p, {'built_item': {
            'id': 'netherite_helmet', 'slot': 'armor_helmet',
            'enchants': {'protection': 255}, 'unbreakable': True}}, [])
        L._apply_edits(p, {'built_item': {'id': 'shield',
                                          'slot': 'offhand'}}, [])
        self.assertEqual(p['Armor'].value[1][0].value['Name'].value,
                         'minecraft:netherite_helmet')
        self.assertEqual(p['Offhand'].value[1][0].value['Name'].value,
                         'minecraft:shield')

    @unittest.skipUnless(NATIVE, 'no native LevelDB library here')
    def test_leveldb_delivery_synthetic(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'db'
            with L._NativeDB(db, create_if_missing=True) as native:
                native.put(L.LOCAL_PLAYER_KEY,
                           L.build_player_nbt('', player()))
                native.put(b'scoreboard', b'scores' * 50)
                native.compact()
            files = {'level.dat': level()}
            for path in sorted(db.iterdir()):
                files['db/' + path.name] = path.read_bytes()
        result = L.apply_player_edits(files, {'built_item': self.SPEC},
                                      backup_confirmed=True)
        self.assertTrue(result['changed'])
        summary = L.read_player(result['files'])
        names = {i['slot']: i['name']
                 for i in summary['inventory']['items']}
        self.assertEqual(names[0], 'minecraft:netherite_sword')
        self.assertEqual(names[5], 'minecraft:cobblestone')

    def test_saved_builds_roundtrip(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(app, 'DATA', Path(d)), \
                mock.patch.object(app, '_current_files', lambda: {}):
            j = app.save_built_item({'name': 'God Sword',
                                     'spec': self.SPEC})
            self.assertEqual(j['builds'][0]['spec']['id'],
                             'minecraft:netherite_sword')
            self.assertEqual(j['builds'][0]['spec']['enchants'][0]['level'],
                             255)
            app.save_built_item({'name': 'God Sword',
                                 'spec': {'id': 'diamond', 'slot': 2}})
            self.assertEqual(len(app.built_items()['builds']), 1)
            with self.assertRaises(Exception):
                app.save_built_item({'name': 'Bad',
                                     'spec': {'id': 'nope', 'slot': 0}})
            self.assertEqual(
                app.delete_built_item({'name': 'God Sword'})['builds'], [])


class Wiring(unittest.TestCase):
    def test_version_and_ui(self):
        self.assertEqual(app.VERSION, '1.0.60')
        self.assertIn('v1.0.60', HTML)
        self.assertIn('1.0.60', (ROOT / 'desktop/WockcraftShell/'
                                 'Program.cs').read_text(encoding='utf-8'))
        # Tabs stay exactly World / Player / Inventory / Import / Servers (1.0.56).
        for tab in ('world', 'player', 'inventory', 'import', 'servers'):
            self.assertIn('data-tab="%s"' % tab, HTML)
        self.assertEqual(HTML.count('role="tab"'), 5)
        for power in pw.POWER_IDS:
            self.assertIn('data-power="%s"' % power, HTML)
        for token in ('Powers', 'powersApply', '/api/powers',
                      'achievement earning is disabled',
                      'OP item builder', 'opFold', 'opQueue',
                      'opBuildSave', '/api/built-items',
                      'level 255', 'built_item'):
            self.assertIn(token, HTML)
        self.assertIn('built_item', app.PLAYER_EDIT_KEYS)
        self.assertIn('built_item', L._EDIT_KEYS)


if __name__ == '__main__':
    unittest.main()
