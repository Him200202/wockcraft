"""1.0.42: native Mojang LevelDB player route (engine/leveldb_player.py).

Synthetic only -- no real world, seed, player id or coordinate is in
here.  The native tests build a REAL leveldb-mcpe database through the
bundled DLL/.so (create, write ~local_player plus other keys, edit,
reopen, verify) and skip plainly on a dev machine with no native
library; CI builds the DLL first and runs them for real.  The delta /
send-manifest tests need no native library and always run.

Send deletion mechanism, proven below against app.py itself:
app._upload_import_atoms builds the intended manifest from exactly
the encoded files it is given, and Storage.update PUTs that whole
atom list as the container.  So a db file removed from the pending
files dict is omitted from the wire manifest -- omission IS deletion
on the 'files' send path (send_import/_send_import_replace).  The
level.dat-only 'edit' path (send_back/uploads.prepare) cannot carry a
db delta at all, which is why the coordinator must queue LevelDB
edits as pending files.
"""
import os, sys, tempfile, unittest, uuid
os.environ.setdefault('WOCKCRAFT_TOKEN', 'test-token-123')
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app, leveldb_player as L, minecraft as m
from engine.minecraft import Tag, BYTE, SHORT, INT, LONG, FLOAT, STRING, LIST, COMPOUND
from engine.xbox_cloud.storage import Storage, atoms_of

NATIVE = L.availability()['available']


def attr(name, current, top):
    return Tag(COMPOUND, {'Name': Tag(STRING, name),
                          'Base': Tag(FLOAT, current),
                          'Current': Tag(FLOAT, current),
                          'DefaultMax': Tag(FLOAT, top),
                          'DefaultMin': Tag(FLOAT, 0.0),
                          'Max': Tag(FLOAT, top), 'Min': Tag(FLOAT, 0.0)})


def player():
    inv = [Tag(COMPOUND, {'Name': Tag(STRING, ''), 'Count': Tag(BYTE, 0),
                          'Damage': Tag(SHORT, 0), 'Slot': Tag(BYTE, s),
                          'WasPickedUp': Tag(BYTE, 0)}) for s in range(36)]
    inv[0] = Tag(COMPOUND, {'Name': Tag(STRING, 'minecraft:stick'),
                            'Count': Tag(BYTE, 3), 'Damage': Tag(SHORT, 0),
                            'Slot': Tag(BYTE, 0), 'WasPickedUp': Tag(BYTE, 1)})
    return {
        'identifier': Tag(STRING, 'minecraft:player'),
        'Pos': Tag(LIST, (FLOAT, [Tag(FLOAT, 1.5), Tag(FLOAT, 64.0),
                                  Tag(FLOAT, -2.5)])),
        'Rotation': Tag(LIST, (FLOAT, [Tag(FLOAT, 0.0), Tag(FLOAT, 90.0)])),
        'DimensionId': Tag(INT, 0), 'PlayerLevel': Tag(INT, 3),
        'PlayerLevelProgress': Tag(FLOAT, 0.25),
        'SpawnX': Tag(INT, 0), 'SpawnY': Tag(INT, 64), 'SpawnZ': Tag(INT, 0),
        'permissionsLevel': Tag(INT, 0),
        'Inventory': Tag(LIST, (COMPOUND, inv)),
        'Armor': Tag(LIST, (COMPOUND, [])),
        'Offhand': Tag(LIST, (COMPOUND, [])),
        'Attributes': Tag(LIST, (COMPOUND, [
            attr('minecraft:health', 12.0, 20.0),
            attr('minecraft:player.hunger', 9.0, 20.0),
            attr('minecraft:player.saturation', 2.0, 20.0),
            attr('minecraft:player.level', 3.0, 24791.0),
            attr('minecraft:player.experience', 0.25, 1.0),
            attr('minecraft:movement', 0.1, 1.0)])),
        'abilities': Tag(COMPOUND, {
            'mayfly': Tag(BYTE, 0), 'flying': Tag(BYTE, 0),
            'invulnerable': Tag(BYTE, 0), 'build': Tag(BYTE, 1),
            'mine': Tag(BYTE, 1), 'op': Tag(BYTE, 0),
            'flySpeed': Tag(FLOAT, 0.05), 'walkSpeed': Tag(FLOAT, 0.1)}),
        'SomeFutureTag': Tag(LONG, 1234567890123),
    }


def level_dat():
    return m.build_level_dat(10, {'LevelName': Tag(STRING, 'Synthetic'),
                                  'GameType': Tag(INT, 0),
                                  'RandomSeed': Tag(LONG, 1),
                                  'StorageVersion': Tag(INT, 10)})


def make_world(compression=4, other_keys=40, compact=True):
    """A real leveldb-mcpe db/ in a world files dict."""
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / 'db'
        with L._NativeDB(db, create_if_missing=True,
                         _compression=compression) as native:
            native.put(L.LOCAL_PLAYER_KEY, L.build_player_nbt('', player()))
            for i in range(other_keys):
                native.put(b'chunk-%04d' % i, (b'terrain-%d-' % i) * 200)
            native.put(b'actorprefix\x01\x02', b'mob-bytes' * 50)
            native.put(b'scoreboard', b'scores' * 50)
            if compact:
                native.compact()
        files = {'level.dat': level_dat(),
                 'db/lost/000001.log': b'repair archive, untouched'}
        for path in sorted(db.iterdir()):
            files['db/' + path.name] = path.read_bytes()
        return files


class DeltaTests(unittest.TestCase):
    def test_delta_includes_changes_new_and_deletions(self):
        before = {'db/CURRENT': b'MANIFEST-000001\n', 'db/MANIFEST-000001': b'a',
                  'db/000003.log': b'log', 'db/000004.ldb': b'table',
                  'db/LOCK': b'', 'db/LOG': b'host paths here'}
        after = {'db/CURRENT': b'MANIFEST-000005\n', 'db/MANIFEST-000005': b'b',
                 'db/000006.ldb': b'new table', 'db/000007.log': b'',
                 'db/LOCK': b'', 'db/LOG': b'different host log',
                 'db/LOG.old': b'old'}
        d = L.db_delta(before, after)
        self.assertEqual(sorted(d['changed']),
                         ['db/000006.ldb', 'db/000007.log', 'db/CURRENT',
                          'db/MANIFEST-000005'])
        self.assertEqual(d['new'], ['db/000006.ldb', 'db/000007.log',
                                    'db/MANIFEST-000005'])
        self.assertEqual(d['deleted'],
                         ['db/000003.log', 'db/000004.ldb', 'db/MANIFEST-000001'])
        self.assertNotIn('db/LOG', d['changed'])   # host-only, never sent
        self.assertNotIn('db/LOCK', d['deleted'])

    def test_delta_refuses_dbtmp_and_foreign_files(self):
        with self.assertRaises(m.MinecraftError):
            L.db_delta({'db/CURRENT': b'x'},
                       {'db/CURRENT': b'x', 'db/000009.dbtmp': b't'})
        with self.assertRaises(m.MinecraftError):
            L.apply_delta({}, {'changed': {'level.dat': b'x'}, 'deleted': []})
        with self.assertRaises(m.MinecraftError):
            L.apply_delta({}, {'changed': {}, 'deleted': ['level.dat']})
        with self.assertRaises(m.MinecraftError):
            L.raw_db_files({'db/CURRENT': b'x', 'db/evil.txt': b'x'})
        with self.assertRaises(m.MinecraftError):
            L.raw_db_files({'level.dat': level_dat()})

    def test_lost_archive_preserved_and_wrapping_kept(self):
        files = {'level.dat': level_dat(),
                 'db/CURRENT': m.wrap_xbox_atom('db/CURRENT', b'MANIFEST-000001\n'),
                 'db/000003.log': m.wrap_xbox_atom('db/000003.log', b'log'),
                 'db/lost/000001.log': b'archive'}
        self.assertEqual(sorted(L.raw_db_files(files)),
                         ['db/000003.log', 'db/CURRENT'])
        out = L.apply_delta(files, {'changed': {'db/000006.ldb': b't'},
                                    'new': ['db/000006.ldb'],
                                    'deleted': ['db/000003.log']})
        self.assertNotIn('db/000003.log', out)
        self.assertEqual(out['db/lost/000001.log'], b'archive')
        self.assertEqual(m.unwrap_xbox_atom(out['db/000006.ldb']),
                         ('db/000006.ldb', b't'))

    def test_backup_is_mandatory_and_unknown_edits_refuse(self):
        files = {'level.dat': level_dat(), 'db/CURRENT': b'MANIFEST-000001\n'}
        with self.assertRaises(m.MinecraftError) as e:
            L.apply_player_edits(files, {'xp_level': 5})
        self.assertIn('No backup confirmed', str(e.exception))
        with self.assertRaises(m.MinecraftError):
            L.apply_player_edits(files, {}, backup_confirmed=True)

    def test_missing_native_library_refuses_plainly(self):
        saved = os.environ.get(L.NATIVE_ENV)
        os.environ[L.NATIVE_ENV] = '/nonexistent/leveldb_mcpe.dll'
        L._LIB = L._LIB_PATH = None
        try:
            self.assertFalse(L.availability()['available'])
            out = L.player_summary_or_unavailable(
                {'db/CURRENT': b'MANIFEST-000001\n'})
            self.assertFalse(out['available'])
            self.assertEqual(out['inventory']['items'], [])  # never fake
            with self.assertRaises(L.LevelDBUnavailable):
                L.read_player({'db/CURRENT': b'MANIFEST-000001\n'})
        finally:
            os.environ.pop(L.NATIVE_ENV, None)
            if saved:
                os.environ[L.NATIVE_ENV] = saved
            L._LIB = L._LIB_PATH = None

    def test_nbt_codec_is_lossless_and_exact(self):
        raw = L.build_player_nbt('', player())
        name, root = L.parse_player_nbt(raw)
        self.assertEqual(L.build_player_nbt(name, root), raw)
        with self.assertRaises(m.MinecraftError):
            L.parse_player_nbt(raw + b'\x00')


class SendManifestTests(unittest.TestCase):
    """Deletions reach Xbox by manifest omission on the files path."""

    def test_deleted_db_atom_is_omitted_from_wire_manifest(self):
        original = {'level.dat': m.wrap_xbox_atom('level.dat', level_dat()),
                    'db/CURRENT': m.wrap_xbox_atom('db/CURRENT', b'MANIFEST-000001\n'),
                    'db/MANIFEST-000001': m.wrap_xbox_atom('db/MANIFEST-000001', b'a'),
                    'db/000003.log': m.wrap_xbox_atom('db/000003.log', b'old log'),
                    'db/000004.ldb': m.wrap_xbox_atom('db/000004.ldb', b'kept table')}
        delta = {'changed': {'db/CURRENT': b'MANIFEST-000005\n',
                             'db/MANIFEST-000005': b'b',
                             'db/000006.ldb': b'new table'},
                 'new': ['db/000006.ldb', 'db/MANIFEST-000005'],
                 'deleted': ['db/000003.log', 'db/MANIFEST-000001']}
        pending = L.apply_delta(original, delta)
        names = {n: app.embedded_atom_name(n) for n in original}
        _w, baseline, _n = app.prepare_xbox_world_files(
            original, ensure_levelname=False, atom_names=names, canonical=False)
        _w, encoded, sent = app.prepare_xbox_world_files(
            pending, ensure_levelname=False, atom_names=names, canonical=False)
        manifest = {'atoms': [{'name': n, 'atom': str(uuid.uuid4()).upper() + ',binary',
                               'size': len(baseline[n])} for n in sorted(baseline)]}
        old_ref = {a['name']: a['atom'] for a in manifest['atoms']}

        class FakeStorage:
            def __init__(self): self.uploads = {}
            def upload_atom(self, atom, data, progress, **k):
                self.uploads[atom] = data
        storage = FakeStorage()
        intended, changed = app._upload_import_atoms(
            storage, encoded, baseline=baseline, manifest=manifest)
        wire_names = {a['name'] for a in atoms_of(intended)}
        for gone in ('db/000003.log', 'db/MANIFEST-000001'):
            self.assertNotIn(app.embedded_atom_name(gone), wire_names)
        self.assertEqual(wire_names, set(encoded))
        self.assertEqual(changed, {sent[n] for n in delta['changed']})
        kept = app.embedded_atom_name('db/000004.ldb')
        self.assertEqual({a['name']: a['atom'] for a in atoms_of(intended)}[kept],
                         old_ref[kept])  # unchanged atom reused, not re-sent

        # And Storage.update PUTs exactly that list: omission = deletion.
        sent_body = {}
        s = object.__new__(Storage)
        s.update_method = 'PUT'
        s.call = lambda method, suffix, **k: sent_body.update(
            method=method, body=k['body']) or ({}, None)
        s.update({'fileName': 'WORLDsynthetic,savedgame',
                  'displayName': 'Synthetic'}, intended, 'etag-1')
        self.assertEqual(sent_body['method'], 'PUT')
        self.assertEqual({a['name'] for a in sent_body['body']['atoms']},
                         wire_names)


@unittest.skipUnless(NATIVE, 'no native leveldb-mcpe in this build')
class NativeRoundTripTests(unittest.TestCase):
    def test_real_round_trip_edit_reopen_and_delta(self):
        files = make_world()
        read = L.read_player(files)
        self.assertTrue(read['available'])
        self.assertEqual(read['keys'], 43)
        self.assertEqual(read['inventory']['occupied'], 1)
        self.assertEqual(read['player']['PlayerLevel'], 3)
        self.assertEqual(read['player']['Pos'], [1.5, 64.0, -2.5])

        out = L.apply_player_edits(files, {
            'player_stats': {'xp_level': 42, 'xp_progress': 0.5,
                             'health': 20, 'hunger': 20, 'saturation': 20,
                             'pos_x': 10.5, 'pos_y': 70.0, 'pos_z': -3.5},
            'inventory_items': [{'id': 'diamond', 'count': 7, 'slot': 'auto'}],
            'abilities': {'mayfly': True, 'permissionsLevel': 2}},
            backup_confirmed=True)
        self.assertTrue(out['changed'])
        self.assertEqual(out['keysVerified'], 42)  # everything but the player
        self.assertTrue(out['delta']['changed'])
        self.assertEqual(out['files']['db/lost/000001.log'],
                         b'repair archive, untouched')
        self.assertEqual(out['files']['level.dat'], files['level.dat'])

        again = L.read_player(out['files'])   # reopened from the delta
        self.assertEqual(again['keys'], 43)
        self.assertEqual(again['player']['PlayerLevel'], 42)
        self.assertEqual(again['player']['Attributes']
                         ['minecraft:player.level']['Current'], 42.0)
        self.assertEqual(again['player']['Attributes']
                         ['minecraft:health']['Current'], 20.0)
        self.assertEqual(again['player']['Pos'], [10.5, 70.0, -3.5])
        self.assertEqual(again['player']['abilities']['mayfly'], 1)
        self.assertEqual(again['player']['permissionsLevel'], 2)
        self.assertEqual(again['player']['SomeFutureTag'], 1234567890123)
        self.assertIn({'slot': 1, 'name': 'minecraft:diamond', 'count': 7},
                      again['inventory']['items'])

    def test_compaction_delta_deletes_retired_files(self):
        files = make_world(other_keys=300)
        out = L.apply_player_edits(files, {'xp_level': 9},
                                   backup_confirmed=True, compact=True)
        self.assertTrue(out['delta']['deleted'],
                        'compaction must retire files: %r' % out['delta'])
        for gone in out['delta']['deleted']:
            self.assertNotIn(gone, out['files'])
        self.assertEqual(L.read_player(out['files'])['player']['PlayerLevel'], 9)

    def test_old_zlib_id2_blocks_still_read(self):
        # Upstream's C API registers only the writer; our build patch
        # adds the ID-2 reader Mojang's sample registers.  A database
        # compacted with ID-2 blocks must open through the raw route.
        files = make_world(compression=2, other_keys=200)
        self.assertEqual(L.read_player(files)['player']['PlayerLevel'], 3)
        out = L.apply_player_edits(files, {'xp_level': 11},
                                   backup_confirmed=True)
        self.assertEqual(L.read_player(out['files'])['player']['PlayerLevel'], 11)

    def test_presets_gear_quick_and_no_op(self):
        files = make_world()
        out = L.apply_player_edits(
            files, {'inventory_preset': 'starter_kit', 'full_health': True,
                    'full_hunger': True}, backup_confirmed=True)
        read = L.read_player(out['files'])
        self.assertEqual(read['inventory']['occupied'], 9)
        self.assertEqual(read['player']['Attributes']
                         ['minecraft:health']['Current'], 20.0)
        gear = L.apply_player_edits(
            make_world(), {'armor_material': 'diamond',
                           'gear_enchants': {'protection': 4}},
            backup_confirmed=True)
        self.assertEqual(L.read_player(gear['files'])['inventory']['occupied'], 7)
        noop = L.apply_player_edits(files, {'xp_level': 3},
                                    backup_confirmed=True)
        self.assertFalse(noop['changed'])
        self.assertEqual(noop['delta']['changed'], {})
        self.assertEqual(noop['files'], files)  # no recovered db shipped

    def test_wrapped_xbox_atoms_and_refusals(self):
        files = make_world()
        wrapped = {n: (m.wrap_xbox_atom(n, d) if n.startswith('db/')
                       and not n.startswith('db/lost/') else d)
                   for n, d in files.items()}
        out = L.apply_player_edits(wrapped, {'xp_level': 12},
                                   backup_confirmed=True)
        for name, data in out['files'].items():
            if name.startswith('db/') and not name.startswith('db/lost/'):
                self.assertEqual((m.unwrap_xbox_atom(data) or (None,))[0], name)
        self.assertEqual(L.read_player(out['files'])['player']['PlayerLevel'], 12)
        with self.assertRaises(m.MinecraftError):
            L.apply_player_edits(files, {'chunks': 1}, backup_confirmed=True)
        with self.assertRaises(m.MinecraftError):
            L.apply_player_edits(files, {'inventory_items': [
                {'id': 'not_a_real_item_xyz', 'count': 1}]},
                backup_confirmed=True)
        broken = dict(files); broken['db/CURRENT'] = b'MANIFEST-999999\n'
        with self.assertRaises(m.MinecraftError):
            L.read_player(broken)


class BuildWiringTests(unittest.TestCase):
    def test_ci_builds_and_bundles_the_dll(self):
        yml = (ROOT / '.github/workflows/build-windows-exe.yml').read_text(encoding='utf-8')
        bat = (ROOT / 'scripts/build_windows.bat').read_text(encoding='utf-8')
        native = (ROOT / 'scripts/build_leveldb_mcpe.bat').read_text(encoding='utf-8')
        self.assertIn('build_leveldb_mcpe.bat', yml)
        self.assertIn('test_leveldb1042', yml)
        self.assertIn('_internal/leveldb_mcpe.dll', yml)
        self.assertIn('leveldb_mcpe.dll', bat)
        self.assertIn('--add-binary', bat)
        self.assertIn('leveldb_player', bat)
        self.assertIn(L.LEVELDB_MCPE_COMMIT, native)
        self.assertIn('v1.3.1', native)
        self.assertIn('leveldb_mcpe.def', native)  # C API has no dllexport
        self.assertIn('MultiThreaded', native)
        self.assertIn('ZlibCompressor', native)      # the ID-2 reader patch
        self.assertNotIn('amulet-leveldb==', (ROOT / 'requirements.txt').read_text(encoding='utf-8'))
        credits = (ROOT / 'CREDITS.md').read_text(encoding='utf-8')
        self.assertIn('leveldb-mcpe', credits)
        self.assertIn('BSD-3-Clause', credits)


if __name__ == '__main__':
    unittest.main()
