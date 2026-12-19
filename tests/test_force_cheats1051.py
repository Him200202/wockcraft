"""1.0.51: Force Cheats + no automatic backups + speed wins.

Professor: imported map won't switch survival->creative in-game;
name it "Force Cheats"; he doesn't mind not having backups --
remove ALL automatic backups, keep manual Save timestamped backup
and restore of backups already on disk.
"""
import json, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app, minecraft, leveldb_player
from engine.minecraft import Tag, INT, LONG, BYTE, STRING, COMPOUND
from engine.xbox_cloud import backup as cloud_backup, uploads, workspaces
HTML = (ROOT / 'ui/index.html').read_text(encoding='utf-8')


def level_dat(**extra):
    root = {'LevelName': Tag(STRING, 'Imported'), 'GameType': Tag(INT, 0),
            'Difficulty': Tag(INT, 2), 'commandsEnabled': Tag(BYTE, 0),
            'cheatsEnabled': Tag(BYTE, 0), 'ForceGameType': Tag(BYTE, 1),
            'IsHardcore': Tag(BYTE, 1), 'immutableWorld': Tag(BYTE, 1),
            'isWorldTemplateOptionLocked': Tag(BYTE, 1),
            'RandomSeed': Tag(LONG, 42)}
    root.update(extra)
    return minecraft.build_level_dat(3, root)


class ForceCheatsWorld(unittest.TestCase):
    def test_unlocks_and_leaves_gamemode(self):
        new, changes = minecraft.apply_quick_options(
            level_dat(), {'force_cheats': True})
        root = minecraft.parse_level_dat(new)[1]
        self.assertEqual(root['commandsEnabled'].value, 1)
        self.assertEqual(root['cheatsEnabled'].value, 1)
        self.assertEqual(root['ForceGameType'].value, 0)
        self.assertEqual(root['IsHardcore'].value, 0)
        self.assertEqual(root['immutableWorld'].value, 0)
        self.assertEqual(root['isWorldTemplateOptionLocked'].value, 0)
        self.assertEqual(root['GameType'].value, 0)  # left to Professor
        text = ' '.join(changes)
        self.assertIn('Force Cheats', text)
        self.assertIn('gamemode left as-is', text)
        self.assertIn('achievement', text)

    def test_missing_tags_skipped_not_invented(self):
        data = minecraft.build_level_dat(3, {
            'LevelName': Tag(STRING, 'X'), 'GameType': Tag(INT, 0),
            'commandsEnabled': Tag(BYTE, 0)})
        new, changes = minecraft.apply_quick_options(
            data, {'force_cheats': True})
        root = minecraft.parse_level_dat(new)[1]
        self.assertNotIn('cheatsEnabled', root)
        self.assertNotIn('ForceGameType', root)
        self.assertIn('skipped', ' '.join(changes))

    def test_conflicts_with_achievements_reenable(self):
        with self.assertRaises(minecraft.MinecraftError):
            minecraft.apply_quick_options(
                level_dat(), {'force_cheats': True,
                              'achievements_reenable': True})

    def test_player_permissions_raised_mode_left(self):
        player = {'permissionsLevel': Tag(INT, 1),
                  'playerPermissionsLevel': Tag(INT, 0),
                  'PlayerGameMode': Tag(INT, 0),
                  'abilities': Tag(COMPOUND, {'op': Tag(BYTE, 0)})}
        labels = leveldb_player._apply_force_cheats(player)
        self.assertEqual(player['permissionsLevel'].value, 2)
        self.assertEqual(player['playerPermissionsLevel'].value, 2)
        self.assertEqual(player['abilities'].value['op'].value, 1)
        self.assertEqual(player['PlayerGameMode'].value, 0)
        self.assertIn('PlayerGameMode=0', ' '.join(labels))

    def test_ui_label_exact(self):
        self.assertIn('>Force Cheats</span>', HTML)
        self.assertIn('id="force_cheats"', HTML)
        self.assertIn('o.force_cheats=true', HTML)
        self.assertNotIn('Force Creative', HTML)


class NoAutomaticBackups(unittest.TestCase):
    def test_ui_copy_honest(self):
        self.assertIn('No automatic backup is made, so this cannot be undone', HTML)
        self.assertIn('Save timestamped backup', HTML)
        self.assertNotIn('backs it up first', HTML)
        self.assertNotIn('backupSchedule', HTML)
        self.assertNotIn('Backing up', HTML)

    def test_schedule_refused_manual_works(self):
        with self.assertRaises(Exception):
            app.set_backup_schedule(15)
        self.assertEqual(app.set_backup_schedule(0)['minutes'], 0)


class SpeedWins(unittest.TestCase):
    """Fixture: 3-atom world, 1 changed atom.  Before 1.0.51 a send
    downloaded every container twice (before+after backup) plus
    every atom read-back; now changed atoms only, after built local,
    incremental download reuses identical references."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.downloads = []
        atoms = {}
        self.state = {'manifest': {'atoms': []}, 'data': {}, 'etag': 'e1'}
        for i, name in enumerate(('level.dat', 'db/a', 'db/b')):
            u = '11111111-1111-1111-1111-%012d' % i
            self.state['data'][u] = (name + '-bytes').encode()
            self.state['manifest']['atoms'].append(
                {'name': name, 'atom': u + ',binary',
                 'size': len(self.state['data'][u])})
        outer = self

        class S:
            target = {'xuid': '123', 'title_id': app.MINECRAFT_TITLE_ID,
                      'scid': 'x', 'pfn': 'Microsoft.MinecraftUWPConsole_8wekyb3d8bbwe',
                      'name': 'Minecraft'}
            identity = SimpleNamespace(xuid='123', validate=lambda: None)
            http = SimpleNamespace(
                audit=SimpleNamespace(environment='microsoft-live'),
                mock=False)
            lock_ext = None
            def list_containers(self):
                return [{'fileName': 'w1,savedgame',
                         'displayName': 'W'}], []
            def manifest(self, name):
                m = json.loads(json.dumps(outer.state['manifest']))
                return m, SimpleNamespace(
                    headers={'etag': outer.state['etag']},
                    content=json.dumps(m).encode())
            def download(self, atom):
                outer.downloads.append(atom)
                return outer.state['data'][atom.split(',')[0]]
            def release_leftover(self):
                return None
            def acquire_lock(self):
                self.lock_ext = 'B' * 22 + '=='
            def upload_atom(self, atom, data, progress):
                outer.state['data'][atom] = data
            def update(self, container, intended, etag):
                outer.state['manifest'] = {'atoms': [
                    {'name': a['name'],
                     'atom': a['atom'].split(',')[0] + ',binary',
                     'size': len(outer.state['data'][a['atom'].split(',')[0]])}
                    for a in intended['atoms']]}
                outer.state['etag'] = 'e2'
            def release_lock(self, uploaded=False):
                self.lock_ext = None
        self.s = S()

    def tearDown(self):
        self.tmp.cleanup()

    def test_send_downloads_changed_atom_only(self):
        cloud_backup.backup(self.s, self.root / 'ws', only=['w1,savedgame'])
        w = workspaces.create(self.root / 'ws')
        f = w['containers'][0]['files'][0]
        dest = self.root / 'ws' / f['path']
        tmp = dest.with_suffix('.tmp'); tmp.write_bytes(b'new-level!')
        tmp.replace(dest)  # break hardlink, original atom untouched
        uploads.prepare(self.root / 'ws', ['w1,savedgame'], 'edited',
                        self.root / 'transfer')
        self.downloads = []
        journal = uploads.execute(self.s, self.root / 'transfer',
                                  self.root / 'after')
        self.assertTrue(journal['cloud_verified'])
        # 1 read-back download (changed atom); no before/after backup
        self.assertEqual(len(self.downloads), 1)
        # after-state built locally and verifies as a backup folder
        after = cloud_backup.verify(self.root / 'after')
        rec = cloud_backup.select_container(after, 'w1,savedgame')
        self.assertEqual(rec['etag'], 'e2')
        # slim before record holds hashes, no atom bytes
        slim = json.loads((self.root / 'transfer' / 'before-upload'
                           / 'slim-backup.json').read_text())
        self.assertEqual([a['name'] for a in slim['atoms']], ['level.dat'])
        self.assertFalse((self.root / 'transfer' / 'before-upload'
                          / 'atoms').exists())

    def test_incremental_download_reuses_references(self):
        cloud_backup.backup(self.s, self.root / 'ws', only=['w1,savedgame'])
        self.downloads = []
        cloud_backup.backup(self.s, self.root / 'ws2',
                            only=['w1,savedgame'],
                            reuse_from=self.root / 'ws')
        self.assertEqual(self.downloads, [])  # all references identical
        cloud_backup.verify(self.root / 'ws2')

    def test_version(self):
        self.assertEqual(app.VERSION, '1.0.57')
        self.assertIn('## 1.0.51 additions',
                      (ROOT / 'README.md').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
