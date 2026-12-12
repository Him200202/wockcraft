"""1.0.47: experimental cloud-only world delete.

No public prior art proves raw Connected Storage savedgames DELETE,
so these tests pin the safety around the unproven symmetric route:
verified backup first, etag re-checked under the lock, gone verified
while still locked, lock always released, honest 404/412/405 wording,
SETTINGS never touched, and the backup genuinely restorable as a new
world over the proven standalone-import plumbing.
"""
import copy, json, sys, tempfile, unittest, uuid
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app, minecraft
from engine.minecraft import Tag, INT, LONG, BYTE, STRING
from engine.xbox_cloud import errors
from engine.xbox_cloud.common import ToolError
from engine.xbox_cloud.storage import Storage
from engine.xbox_cloud.transport import ServiceError
HTML = (ROOT / 'ui/index.html').read_text(encoding='utf-8')
PS1 = (ROOT / 'engine/xbox_cloud/windows/native_storage_broker.ps1').read_text(encoding='utf-8')
NAME = 'WORLDabc123=,savedgame'
OTHER = 'WORLDother9=,savedgame'
OPAQUE = 'EMBEDDED_' + 'a' * 40


def level_dat(name='Throwaway'):
    root = {'LevelName': Tag(STRING, name), 'GameType': Tag(INT, 0),
            'Difficulty': Tag(INT, 2), 'commandsEnabled': Tag(BYTE, 0),
            'LastPlayed': Tag(LONG, 1765000000), 'RandomSeed': Tag(LONG, 42)}
    return minecraft.build_level_dat(3, root)


class _Resp:
    def __init__(self, etag, content=b''):
        self.headers = {'etag': etag}
        self.content = content


class FakeStorage:
    """One real-shaped world (wrapped EMBEDDED_ atoms + an opaque one),
    a second world and SETTINGS in the index, in-memory delete/create."""

    def __init__(self):
        self.calls = []
        self.target = {'scid': '00000000-0000-0000-0000-00006cfa0c1e',
                       'pfn': 'Microsoft.MinecraftUWP'}
        self.containers = [
            {'fileName': NAME, 'displayName': 'Throwaway',
             'clientFileTime': '2026-12-12T00:00:00Z'},
            {'fileName': OTHER, 'displayName': 'Keeper'},
            {'fileName': 'SETTINGS,savedgame', 'displayName': 'SETTINGS'}]
        raw = {app.embedded_atom_name('level.dat'):
                   minecraft.wrap_xbox_atom('level.dat', level_dat()),
               app.embedded_atom_name('levelname.txt'):
                   minecraft.wrap_xbox_atom('levelname.txt', b'Throwaway'),
               app.embedded_atom_name('db/CURRENT'):
                   minecraft.wrap_xbox_atom('db/CURRENT', b'MANIFEST-000002\n'),
               OPAQUE: b'opaque-atom-bytes-\x00\x01'}
        self.blobs, atoms = {}, []
        for atom_name, data in raw.items():
            u = str(uuid.uuid4())
            self.blobs[u] = data
            atoms.append({'name': atom_name, 'atom': u + ',binary',
                          'size': len(data)})
        self.manifests = {NAME: {'atoms': atoms}}
        self.etags = {NAME: 'e1'}
        self.created, self.updated, self.releases = [], [], []
        self.delete_error = self.download_error = None
        self.still_listed = self.change_on_lock = False
        self.backup_seen_at_delete = None

        class Ident:
            xuid = '123'
            def validate(self): pass
        self.identity = Ident()

        class Audit: environment = 'test'
        class Http: audit = Audit()
        self.http = Http()

    def list_containers(self):
        self.calls.append('list')
        return copy.deepcopy(self.containers), [{'blobs': copy.deepcopy(self.containers)}]

    def manifest(self, name):
        self.calls.append('manifest')
        m = copy.deepcopy(self.manifests[name])
        return m, _Resp(self.etags.get(name), json.dumps(m).encode())

    def download(self, atom):
        self.calls.append('download')
        if self.download_error:
            raise self.download_error
        return self.blobs[atom.split(',')[0]]

    def acquire_lock(self):
        self.calls.append('lock')
        if self.change_on_lock:
            self.etags[NAME] = 'e2'

    def release_lock(self, uploaded=False):
        self.calls.append('release')
        self.releases.append(uploaded)

    def delete(self, container, etag):
        self.calls.append('delete')
        self.deleted_with = (container['fileName'], etag)
        self.backup_seen_at_delete = sorted(
            (app.DATA / 'backups').glob('*-deleted-*/backup.json'))
        if self.delete_error:
            raise self.delete_error
        if not self.still_listed:
            self.containers = [c for c in self.containers
                               if c['fileName'] != container['fileName']]

    def upload_atom(self, atom, data, progress, **k):
        self.blobs[atom] = bytes(data)

    def create(self, container, manifest):
        self.created.append((container, manifest))
        self.manifests[container['fileName']] = manifest
        self.etags[container['fileName']] = 'e-new'
        self.containers.append({'fileName': container['fileName'],
                                'displayName': container.get('displayName')})

    def update(self, container, manifest, etag):
        self.updated.append((container, manifest, etag))


class WireTests(unittest.TestCase):
    def _storage(self):
        st = Storage.__new__(Storage); st.calls = []
        st.call = lambda method, suffix='', **k: st.calls.append((method, suffix, k)) or 'ok'
        return st

    def test_delete_wire_symmetric_no_query_no_body(self):
        st = self._storage()
        st.delete({'fileName': 'WORLDa+b/c=,SavedGame'}, 'real-etag')
        method, suffix, k = st.calls[0]
        self.assertEqual(method, 'DELETE')
        self.assertEqual(suffix, '/savedgames/WORLDa%2Bb%2Fc%3D')
        self.assertNotIn('?', suffix); self.assertNotIn('body', k)
        self.assertEqual(k['stage'], 'DeleteSavedGame')
        self.assertEqual(k['extra'], {'If-Match': 'real-etag'})
        self.assertEqual(k['expected'], (200, 204))

    def test_delete_refuses_without_etag_or_known_suffix(self):
        st = self._storage()
        for container, etag in (({'fileName': NAME}, None),
                                ({'fileName': NAME}, ''),
                                ({'fileName': 'WORLDx,other'}, 'e1')):
            with self.assertRaises(ToolError):
                st.delete(container, etag)
        self.assertEqual(st.calls, [])

    def test_delete_errors_do_not_lie(self):
        cases = {404: ('xbox_delete_not_found', 'already gone'),
                 412: ('xbox_delete_changed', 'changed before it could be deleted'),
                 405: ('xbox_delete_refused', 'refused the experimental cloud delete'),
                 500: ('xbox_delete_refused', 'backup made first is kept')}
        for status, (code, words) in cases.items():
            e = ServiceError('DeleteSavedGame', status, 2008)
            self.assertEqual(errors.classify(e)[0], code)
            msg = app.plain_error(e)
            self.assertIn(words, msg); self.assertIn('backup', msg)
            self.assertNotIn('no Minecraft worlds', msg)
            self.assertNotIn('Download it again', msg)
        # other stages keep their old mapping
        self.assertEqual(errors.classify(ServiceError('ReadManifest', 404))[0],
                         'xbox_cloud_not_found')
        self.assertEqual(errors.classify(ServiceError('UpdateSavedGame', 412))[0],
                         'xbox_cloud_changed')


class DeleteTests(unittest.TestCase):
    def setUp(self):
        self._saved, self._state, self._data = dict(app.SESSION), dict(app.STATE), app.DATA
        self._td = tempfile.TemporaryDirectory()
        app.DATA = Path(self._td.name)
        self.storage = FakeStorage()
        app.SESSION.update(storage=self.storage, container=None, manifest=None,
                           etag=None, container_record=None, files={}, atom_names={},
                           embedded=False, unknown_atoms=[], pending_files=None,
                           import_files=None, level_data=None, previews={})
        app.clear_pending_send()
        app.STATE.update(stage='download', selected=None, backup=None, changes=[],
                         error=None, worlds=[{'container': NAME, 'displayName': 'Throwaway'},
                                             {'container': OTHER, 'displayName': 'Keeper'},
                                             {'container': 'SETTINGS,savedgame', 'settings': True}])

    def tearDown(self):
        app.SESSION.clear(); app.SESSION.update(self._saved)
        app.STATE.clear(); app.STATE.update(self._state)
        app.DATA = self._data; self._td.cleanup()

    def test_settings_and_unconfirmed_zero_storage_calls(self):
        for name, ok in (('SETTINGS,savedgame', True), ('settings,savedgame', True),
                         (NAME, False), (NAME, 'yes')):
            with self.assertRaises(ToolError):
                app.delete_world(name, ok)
        self.assertEqual(self.storage.calls, [])

    def test_world_not_in_cloud_list(self):
        with self.assertRaises(ToolError) as cm:
            app.delete_world('WORLDgone=,savedgame', True)
        self.assertIn('not in the Xbox cloud list', str(cm.exception))
        self.assertNotIn('delete', self.storage.calls)
        self.assertFalse((app.DATA / 'backups').exists())

    def test_backup_first_then_locked_delete_and_verify_gone(self):
        r = app.delete_world(NAME, True)
        s = self.storage
        self.assertEqual(s.deleted_with, (NAME, 'e1'))
        self.assertTrue(s.backup_seen_at_delete)  # backup.json existed first
        i = s.calls.index('delete')
        self.assertEqual(s.calls[i - 2:i], ['lock', 'manifest'])   # etag re-read locked
        self.assertEqual(s.calls[i + 1:], ['list', 'release'])    # gone checked locked
        self.assertEqual(s.releases, [True])
        self.assertIn('download', s.calls[:i])
        folder = app.DATA / 'backups' / r['backup']
        self.assertIn('-deleted-', r['backup'])
        meta = json.loads((folder / 'backup.json').read_text(encoding='utf-8'))
        self.assertEqual(meta['schema'], 1)
        self.assertEqual([c['container']['fileName'] for c in meta['containers']], [NAME])
        self.assertEqual(app._deleted_marker(folder)['container'], NAME)
        listed = {b['name']: b for b in app.list_backups()['backups']}
        self.assertTrue(listed[r['backup']]['deletedWorld'])
        self.assertEqual(listed[r['backup']]['displayName'], 'Throwaway')
        self.assertEqual(r['deleted'], NAME)
        self.assertEqual([w['container'] for w in r['worlds']],
                         [OTHER, 'SETTINGS,savedgame'])
        self.assertIn('cloud only', r['note'])
        self.assertIn('may bring this world back', r['note'])

    def test_backup_failure_means_no_delete(self):
        self.storage.download_error = ToolError('DownloadAtom: HTTP 500')
        with self.assertRaises(ToolError):
            app.delete_world(NAME, True)
        self.assertNotIn('lock', self.storage.calls)
        self.assertNotIn('delete', self.storage.calls)
        self.assertIn(NAME, [c['fileName'] for c in self.storage.containers])

    def test_etag_changed_under_lock_means_no_delete(self):
        self.storage.change_on_lock = True
        with self.assertRaises(ToolError) as cm:
            app.delete_world(NAME, True)
        self.assertIn('changed after its backup', str(cm.exception))
        self.assertIn('Full backup kept', str(cm.exception))
        self.assertNotIn('delete', self.storage.calls)
        self.assertEqual(self.storage.releases, [False])

    def test_delete_refused_keeps_backup_and_releases_attempted(self):
        self.storage.delete_error = ServiceError('DeleteSavedGame', 405, 1000)
        with self.assertRaises(ToolError) as cm:
            app.delete_world(NAME, True)
        msg = app.plain_error(cm.exception)
        self.assertIn('refused the experimental cloud delete', msg)
        self.assertIn('full backup kept', msg)
        self.assertEqual(self.storage.releases, [True])
        backups = app.list_backups()['backups']
        self.assertTrue(backups and backups[0]['deletedWorld'])
        self.assertIn(NAME, [w['container'] for w in app.STATE['worlds']])

    def test_accepted_but_still_listed_is_not_success(self):
        self.storage.still_listed = True
        with self.assertRaises(ToolError) as cm:
            app.delete_world(NAME, True)
        self.assertIn('still in the cloud list', str(cm.exception))
        self.assertIn('cannot', str(cm.exception))
        self.assertEqual(self.storage.releases, [True])
        self.assertIn(NAME, [w['container'] for w in app.STATE['worlds']])

    def test_deleting_open_world_clears_session(self):
        app.SESSION.update(container=NAME, manifest={'atoms': []}, etag='e1',
                           files={'level.dat': b'x'}, level_data=b'x',
                           pending_files={'level.dat': b'x'})
        app.set_pending_send('files', 'World edit')
        app.STATE.update(selected={'container': NAME}, backup='/tmp/old',
                         changes=['edit'], stage='edit')
        app.delete_world(NAME, True)
        self.assertIsNone(app.SESSION['container'])
        self.assertIsNone(app.SESSION['manifest'])
        self.assertIsNone(app.SESSION['pending_files'])
        self.assertIsNone(app.STATE['selected'])
        self.assertIsNone(app.STATE['pendingSend'])
        self.assertEqual(app.STATE['stage'], 'download')

    def test_restore_as_new_creates_fresh_world_replaces_nothing(self):
        r = app.delete_world(NAME, True)
        # another world is open, carrying the same opaque atom name with
        # its own bytes: the restore must not be compared with it
        app.SESSION.update(container=OTHER, manifest={'atoms': []}, etag='e9',
                           files={OPAQUE: b'other-world-bytes', 'level.dat': b'x'})
        app.STATE['backup'] = '/tmp/other-backup'
        out = app.restore_preview(r['backup'], as_new=True)
        self.assertTrue(out['asNew'])
        self.assertIn('replaces nothing', out['changes'][0])
        self.assertTrue(app.SESSION['pending_new'])
        self.assertTrue(app.SESSION['pending_import'])
        self.assertFalse(app.SESSION['pending_duplicate'])
        self.assertEqual(app.SESSION['pending_kind'], 'files')
        self.assertEqual(app.STATE['pendingSend'], 'Restore deleted world as new world')
        sent = app.send_import(True)
        self.assertTrue(sent['created'])
        self.assertEqual(self.storage.updated, [])
        container, manifest = self.storage.created[0]
        self.assertNotEqual(container['fileName'], NAME)
        self.assertTrue(container['fileName'].startswith('WORLD'))
        self.assertEqual(container['displayName'], 'Throwaway')
        opaque = next(a for a in manifest['atoms'] if a['name'] == OPAQUE)
        self.assertEqual(self.storage.blobs[opaque['atom'].split(',')[0]],
                         b'opaque-atom-bytes-\x00\x01')

    def test_restore_as_new_needs_no_downloaded_world_and_a_marker(self):
        r = app.delete_world(NAME, True)
        app.SESSION.update(container=None, files={})
        app.STATE['backup'] = None
        self.assertTrue(app.restore_preview(r['backup'], as_new=True)['asNew'])
        plain = app.DATA / 'backups' / 'plain'; plain.mkdir(parents=True)
        (plain / 'backup.json').write_text('{}', encoding='utf-8')
        with self.assertRaises(ToolError) as cm:
            app.restore_preview('plain', as_new=True)
        self.assertIn('not made by deleting a world', str(cm.exception))


class BrokerUiVersionTests(unittest.TestCase):
    def test_broker_delete_gate_is_narrow(self):
        self.assertIn("$storagePrefix + '/lock?'", PS1)          # lock release stays
        self.assertIn("-cmatch ('^' + [regex]::Escape($storagePrefix) + '/savedgames/([^/?]+)$')", PS1)
        self.assertIn('$segment = [Uri]::UnescapeDataString($Matches[1])', PS1)
        self.assertIn("$isSavedGame = ($segment -ine 'SETTINGS')", PS1)
        self.assertIn('Only lock release or one saved-game DELETE is permitted', PS1)

    def test_ui_hooks_and_honest_wording(self):
        for x in ('data-delete-world', 'btn danger small', 'world-actions',
                  "/api/world/delete", 'Backing up and deleting…',
                  'Experimental and cloud only', 'Fully quit Minecraft first',
                  'full verified backup first', 'restored as a new world',
                  'console copy may bring this world back',
                  'data-restore-new', 'Restore as new world', 'asNew:true',
                  'Deleted-world backup'):
            self.assertIn(x, HTML)
        for x in ('Delete everywhere', 'Delete from console', '.onclick=async'):
            self.assertNotIn(x, HTML)
        # Delete sits after Download & edit, so the SETTINGS row (which
        # returns before data-c=) can never carry one
        self.assertGreater(HTML.index('data-delete-world='), HTML.index('data-c='))
        row = HTML[HTML.index('if(w.settings)'):HTML.index('data-c=')]
        self.assertNotIn('data-delete-world', row)
        src = (ROOT / 'engine/app.py').read_text(encoding='utf-8')
        self.assertIn("path == '/api/world/delete'", src)
        self.assertIn("body.get('confirmed') is True", src)

    def test_no_skins_readded_and_version(self):
        self.assertNotIn('skin_pack', HTML)
        self.assertEqual(app.VERSION, '1.0.48'); self.assertIn('v1.0.48', HTML)
        self.assertIn('## 1.0.47 additions', (ROOT / 'README.md').read_text(encoding='utf-8'))
        self.assertIn('## 1.0.46 additions', (ROOT / 'README.md').read_text(encoding='utf-8'))
        for p in ('desktop/WockcraftShell/Program.cs',
                  'desktop/WockcraftShell/WockcraftShell.csproj',
                  '.github/workflows/build-windows-exe.yml'):
            self.assertIn('1.0.48', (ROOT / p).read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
