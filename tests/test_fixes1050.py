"""1.0.50 fixes (Professor, Minecraft 26.71, 2026-12-18):
- lock orphan: an ambiguous ReleaseLock answer (404/409/429/5xx/no
  answer) never forgets the lock id; only 2xx does; no 7-day expiry;
  leftover release retried on next send; diagnostic without the id.
- attribute clamp: Max/DefaultMax raised to at least the edited
  value, never lowered.
- abilities honesty: walk/fly speed labels say the game may reset
  them; Powers pack is the reliable speed route.
- player key safety: edited key named when other player keys exist.
Fakes/synthetic only."""
import json, pathlib, sys, tempfile, time, unittest
from unittest.mock import patch
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from engine import minecraft as mc, leveldb_player
from engine.xbox_cloud import storage as storage_mod
from engine.xbox_cloud.transport import ServiceError
from test_lock1048_core import Cloud, make_storage, SCID
from test_v1011 import make_level

ROOT = pathlib.Path(__file__).resolve().parents[1]


class LockNeverOrphaned(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = pathlib.Path(self.tmp.name) / 'locks.json'
        self.sleep = patch.object(storage_mod.time, 'sleep', lambda s: None)
        self.sleep.start()

    def tearDown(self):
        self.sleep.stop(); self.tmp.cleanup()

    def test_ambiguous_delete_answers_keep_the_id(self):
        for status in (400, 403, 404, 409, 429, 500, 503):
            with self.subTest(status=status):
                s = make_storage(self.file, Cloud({'ReleaseLock': [status, status]}))
                s.acquire_lock(); ext = s.lock_ext
                with self.assertRaises(ServiceError):
                    s.release_lock(uploaded=True)
                self.assertEqual(s.remembered_lock()['ext'], ext)
                self.assertTrue(s.remembered_lock()['uploaded'])
                s._forget_lock()

    def test_success_forgets_and_leftover_is_retried(self):
        s = make_storage(self.file, Cloud({'ReleaseLock': [409, 409]}))
        s.acquire_lock(); ext = s.lock_ext
        with self.assertRaises(ServiceError):
            s.release_lock()
        # Next send (new Storage, same file): leftover released first.
        cloud = Cloud()
        s2 = make_storage(self.file, cloud)
        self.assertEqual(s2.release_leftover(), 'released')
        self.assertEqual(cloud.sent[0][:3], ('ReleaseLock', 'DELETE', ext))
        self.assertIsNone(s2.remembered_lock())

    def test_no_expiry_however_old(self):
        s = make_storage(self.file, Cloud())
        self.file.write_text(json.dumps(
            {'1000/' + SCID: {'ext': 'A' * 22 + '==', 'since': 0,
                              'uploaded': True}}), 'utf-8')
        self.assertEqual(s.remembered_lock()['ext'], 'A' * 22 + '==')
        state = s.leftover_lock_state()
        self.assertTrue(state['remembered']); self.assertTrue(state['uploaded'])
        self.assertNotIn('A' * 22, json.dumps(state))   # id never exposed

    def test_no_leftover_state(self):
        s = make_storage(self.file, Cloud())
        self.assertEqual(s.leftover_lock_state(), {'remembered': False})


def attrs_of(data):
    _v, root = mc.parse_level_dat(data)
    return {a.value['Name'].value: a.value
            for a in root['Player'].value['Attributes'].value[1]}


class AttributeCapsRaisedNeverLowered(unittest.TestCase):
    def test_movement_and_damage_caps_raised_to_value(self):
        # Fixture caps are all 20; movement 0.35 is under, damage 50 over.
        data, _c = mc.apply_quick_options(make_level(), {'player_stats': {
            'attributes': {'movement_speed': 0.35, 'attack_damage': 50}}})
        attrs = attrs_of(data)
        self.assertEqual(attrs['minecraft:attack_damage']['Current'].value, 50)
        self.assertEqual(attrs['minecraft:attack_damage']['Max'].value, 50)
        self.assertEqual(attrs['minecraft:attack_damage']['DefaultMax'].value, 50)
        # Never lowered: movement cap stays 20, not dropped to 0.35.
        self.assertAlmostEqual(attrs['minecraft:movement']['Current'].value, 0.35, places=6)
        self.assertEqual(attrs['minecraft:movement']['Max'].value, 20)
        self.assertEqual(attrs['minecraft:movement']['DefaultMax'].value, 20)

    def test_health_current_raises_cap_and_max_health_never_lowers(self):
        data, _c = mc.apply_quick_options(make_level(), {'player_stats': {
            'health': 80, 'max_health': 10}})
        health = attrs_of(data)['minecraft:health']
        self.assertEqual(health['Current'].value, 80)
        self.assertGreaterEqual(health['Max'].value, 80)
        self.assertGreaterEqual(health['DefaultMax'].value, 80)


class AbilitiesHonesty(unittest.TestCase):
    def test_leveldat_speed_label_warns(self):
        _d, changes = mc.apply_quick_options(
            make_level(), {'abilities': {'walkSpeed': 0.35, 'flySpeed': 0.2}})
        text = ' '.join(changes)
        self.assertIn('game may reset ability speeds', text)
        self.assertIn('Powers pack super speed is the reliable', text)

    def test_leveldb_speed_label_warns(self):
        player = {'abilities': mc.Tag(mc.COMPOUND, {
            'walkSpeed': mc.Tag(mc.FLOAT, 0.1)})}
        labels = leveldb_player._apply_abilities(player, {'walkSpeed': 0.35})
        self.assertIn('game may reset ability speeds', ' '.join(labels))

    def test_ui_copy_reflects_leveldb_route(self):
        html = (ROOT / 'ui' / 'index.html').read_text('utf-8')
        self.assertNotIn('Only fields already in level.dat are written', html)
        self.assertIn('Written to the LevelDB player', html)
        self.assertIn('Powers pack super speed is the reliable speed route', html)


class PlayerKeyNamed(unittest.TestCase):
    def test_both_keys_present_names_edited(self):
        label = leveldb_player._player_key_label(
            ['player_server_abc', '~local_player'], b'~local_player')
        self.assertIn('Player key edited: ~local_player', label)
        self.assertIn('not edited: player_server_abc', label)

    def test_single_key_no_label(self):
        self.assertIsNone(leveldb_player._player_key_label(
            ['~local_player'], b'~local_player'))


if __name__ == '__main__':
    unittest.main()
