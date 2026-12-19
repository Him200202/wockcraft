"""1.0.57: All players -- live effects for everyone (incl. joiners)
via the one Powers pack, plus stored stats for every saved player.
Synthetic only; nothing live on Xbox is claimed."""
import os, sys, tempfile, unittest
os.environ.setdefault('WOCKCRAFT_TOKEN', 'test-token-123')
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app, leveldb_player as L, minecraft as m, powers1049 as pw
from engine.minecraft import (Tag, BYTE, INT, LONG, FLOAT, STRING, LIST,
                              COMPOUND, MinecraftError)
HTML = (ROOT / 'ui/index.html').read_text(encoding='utf-8')


def level(name='S'):
    return m.build_level_dat(10, {'LevelName': Tag(STRING, name),
                                  'GameType': Tag(INT, 0),
                                  'RandomSeed': Tag(LONG, 1)})


def world(extra=None):
    f = {'level.dat': level(), 'db/CURRENT': b'x\n',
         'levelname.txt': b'S', 'world_behavior_packs.json': b'[]',
         'world_resource_packs.json': b'[]'}
    f.update(extra or {})
    return f


def saved_player(speed=0.1):
    def attr(name, cur, mx):
        return Tag(COMPOUND, {'Name': Tag(STRING, name),
                              'Current': Tag(FLOAT, cur),
                              'Base': Tag(FLOAT, cur),
                              'Max': Tag(FLOAT, mx),
                              'DefaultMax': Tag(FLOAT, mx)})
    return {'identifier': Tag(STRING, 'minecraft:player'),
            'PlayerLevel': Tag(INT, 3),
            'Attributes': Tag(LIST, (COMPOUND, [
                attr('minecraft:movement', speed, 0.1),
                attr('minecraft:health', 20.0, 20.0)])),
            'abilities': Tag(COMPOUND, {'mayfly': Tag(BYTE, 0),
                                        'walkSpeed': Tag(FLOAT, 0.1)})}


class LiveEffects(unittest.TestCase):
    def test_script_join_respawn_and_refresh_all(self):
        script = pw.build_script([], all_players={'speed': 3,
                                                  'regeneration': 2})
        self.assertIn('// wockcraft-all-players:speed:3,regeneration:2',
                      script)
        self.assertIn('world.afterEvents.playerSpawn.subscribe', script)
        self.assertIn('world.getAllPlayers()', script)
        self.assertIn('[["speed", 2], ["regeneration", 1]]', script)
        self.assertIn('addEffect(fx, 60', script)
        # off means absent, like powers
        plain = pw.build_script(['super_speed'])
        self.assertNotIn('all_players', plain.split('import')[0]
                         .replace('// wockcraft-all-players:\n', ''))
        # 1.0.60: super_speed itself also applies on spawn.
        self.assertNotIn('all_players give', plain)

    def test_validation_plain_refusals(self):
        for bad in ({'fly': 1}, {'speed': 0}, {'speed': 6},
                    {'speed': 'fast'}, ['speed']):
            with self.assertRaises(MinecraftError):
                pw._check_all_players(bad)
        self.assertEqual(pw._check_all_players(None), {})
        self.assertEqual(pw._check_all_players({'haste': 5}),
                         {'haste': 5})

    def test_pack_alone_same_uuid_and_readback(self):
        pack = pw.build_powers_pack([], all_players={'speed': 3})
        self.assertEqual(pack['uuid'], pw.HEADER_UUID)  # no second pack
        self.assertEqual(pack['all_players'], {'speed': 3})
        files, changes = pw.apply_powers(world(), [],
                                         all_players={'speed': 3,
                                                      'jump_boost': 2})
        joined = ' '.join(changes)
        self.assertIn('All players (live effects): Speed 3, Jump boost 2',
                      joined)
        self.assertIn('including people who join later', joined)
        self.assertIn('achievement earning is disabled', joined)
        state = pw.current_powers(files)
        self.assertTrue(state['attached'])
        self.assertEqual(state['allPlayers'],
                         {'speed': 3, 'jump_boost': 2})
        # re-apply replaces in place, still one bound pack
        files2, _ = pw.apply_powers(files, ['super_speed'],
                                    all_players={'speed': 1})
        self.assertEqual(pw.current_powers(files2)['allPlayers'],
                         {'speed': 1})
        # everything off removes the pack cleanly
        files3, changes3 = pw.apply_powers(files2, [])
        self.assertFalse(pw.current_powers(files3)['attached'])
        self.assertIn('pack removed', ' '.join(changes3))

    def test_powers_apply_keeps_all_players_via_body(self):
        # UI contract: crazyBody carries allPlayers on every apply.
        self.assertIn('allPlayers:allPlayersBody()', HTML)
        self.assertIn("body.get('allPlayers')", 
                      (ROOT / 'engine/app.py').read_text(encoding='utf-8'))


class SavedPlayers(unittest.TestCase):
    def test_stored_edits_pure_all_fields_existing_only(self):
        # _apply_edits is the per-player core apply_all runs per record.
        for _ in range(2):
            p = saved_player()
            changes = L._apply_edits(p, {
                'player_stats': {'max_health': 40,
                                 'attributes': {'movement_speed': 0.2,
                                                'luck': 5}},
                'abilities': {'mayfly': True, 'walkSpeed': 0.2,
                              'flySpeed': 0.5}})
            attrs = {i.value['Name'].value: i.value
                     for i in p['Attributes'].value[1]}
            move = attrs['minecraft:movement']
            self.assertAlmostEqual(move['Current'].value, 0.2, places=6)
            self.assertGreaterEqual(move['Max'].value, 0.2)  # cap raised
            self.assertGreaterEqual(
                attrs['minecraft:health']['Max'].value, 40)
            self.assertNotIn('minecraft:luck', attrs)  # never invented
            self.assertEqual(p['abilities'].value['mayfly'].value, 1)
            self.assertNotIn('flySpeed', p['abilities'].value)
            self.assertIn('skipped', ' '.join(changes))

    def test_refusals(self):
        with self.assertRaises(L.LevelDBPlayerError):
            L.apply_all_player_edits(world(), {}, backup_confirmed=True)
        with self.assertRaises(L.LevelDBPlayerError):
            L.apply_all_player_edits(world(), {'inventory_items': []},
                                     backup_confirmed=True)
        with self.assertRaises(L.LevelDBPlayerError):
            L.apply_all_player_edits(world(), {'abilities': {}},
                                     backup_confirmed=False)

    def test_ui_clear_which_is_which(self):
        for x in ('All players — live effects',
                  'including people who join later',
                  'All players — saved players',
                  'Blank = do not touch',
                  'data-all-effect="speed"',
                  'data-all-level="regeneration"',
                  'id="ap_movement_speed"', 'id="allSavedApply"',
                  '/api/all-players-saved',
                  'achievement earning is disabled'):
            self.assertIn(x, HTML)
        self.assertEqual(app.VERSION, '1.0.60')
        self.assertIn('v1.0.60', HTML)


@unittest.skipUnless(L.availability()['available'],
                     'no native LevelDB here')
class Native(unittest.TestCase):
    def test_all_saved_players_one_pass_broken_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'db'
            with L._NativeDB(db, create_if_missing=True) as n:
                n.put(L.LOCAL_PLAYER_KEY,
                      L.build_player_nbt('', saved_player()))
                n.put(b'player_server_synthetic',
                      L.build_player_nbt('', saved_player()))
                n.put(b'player_broken', b'not nbt')
                for i in range(10):
                    n.put(b'chunk-%d' % i, b'terrain' * 50)
                n.compact()
            files = {'level.dat': level()}
            for q in sorted(db.iterdir()):
                files['db/' + q.name] = q.read_bytes()
        new, changes = L.apply_all_player_edits(
            files, {'player_stats': {'attributes':
                                     {'movement_speed': 0.2}},
                    'abilities': {'mayfly': True}},
            backup_confirmed=True)
        joined = ' '.join(changes)
        self.assertIn('2 saved player(s) edited', joined)
        self.assertIn('player_broken', joined)  # skipped, named
        found = {q['key']: q for q in L.read_players(new)['players']}
        for key in ('~local_player', 'player_server_synthetic'):
            attrs = found[key]['player']['Attributes']
            self.assertAlmostEqual(
                attrs['minecraft:movement']['Current'], 0.2, places=5)
            self.assertEqual(
                found[key]['player']['abilities']['mayfly'], 1)
        self.assertFalse(found['player_broken']['available'])


if __name__ == '__main__':
    unittest.main()
