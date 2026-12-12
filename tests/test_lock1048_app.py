"""1.0.48 app/UI side of the Xbox lock wait (core: xbox_cloud uploads/
storage/errors, ported from Wockstar 1.57.0).

Pinned here: both Storage constructions carry the same locks.json; the
shared _take_lock gives a leftover lock back first, then waits through
the real uploads.take_lock with a per-second countdown in PROGRESS and
restores the label that was up before; delete / replace / new-world all
lock through that helper and give the lock back even after an
AcquireLock that got no answer; uploads.execute gets the same wait=;
a lock failure clears no edits, pending send or session, and delete's
names the full backup made before the lock without losing the waited
time; the locked wording says fully quit (Quick Resume keeps the lock);
the busy bar wraps the long wait label instead of truncating it.

Wockcraft has no cancel job or endpoint, so the wait is never faked as
cancellable: _lock_wait always returns False.
"""
import ast, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app
from engine.xbox_cloud.common import ToolError
from engine.xbox_cloud.transport import ServiceError
APP_SRC = (ROOT / 'engine/app.py').read_text(encoding='utf-8')
HTML = (ROOT / 'ui/index.html').read_text(encoding='utf-8')
NAME = 'WORLDabc123=,savedgame'


def locked_error(waited=None):
    e = ServiceError('AcquireLock', 409, 2019,
                     'The requested context is locked by another client')
    if waited is not None:
        e.lock_waited = waited
    return e


class Clock:
    """app.time stand-in: sleep() advances monotonic() and records the
    PROGRESS label that was up, so the countdown is checked per second
    without waiting real seconds."""
    def __init__(self):
        self.now, self.labels = 100.0, []
    def monotonic(self):
        return self.now
    def sleep(self, seconds):
        self.labels.append(app.PROGRESS['label'])
        self.now += seconds


class FakeStorage:
    def __init__(self, acquire=None, leftover=None):
        self.calls, self.releases, self.lock_ext = [], [], None
        self._acquire, self._leftover = acquire, leftover
        class Ident:
            xuid = '123'
            def validate(self): pass
        self.identity = Ident()
    def release_leftover(self):
        self.calls.append('leftover')
        return self._leftover
    def acquire_lock(self):
        self.calls.append('lock')
        if self._acquire:
            return self._acquire()
    def release_lock(self, uploaded=False):
        self.calls.append('release'); self.releases.append(uploaded)
        self.lock_ext = None
    def list_containers(self):
        self.calls.append('list')
        return [{'fileName': NAME, 'displayName': 'Throwaway'}], []
    def delete(self, container, etag):
        self.calls.append('delete')


class Base(unittest.TestCase):
    def setUp(self):
        self._saved = (dict(app.SESSION), dict(app.STATE), app.DATA,
                       dict(app.PROGRESS))
        self._td = tempfile.TemporaryDirectory()
        app.DATA = Path(self._td.name)
        app.SESSION.update(storage=None, container=None, manifest=None,
                           etag=None, files={}, edited=None,
                           pending_files=None, import_files=None,
                           previews={}, folder=None, level_atom=None,
                           sent=False)
        app.clear_pending_send()
        app.STATE.update(stage='download', selected=None, backup=None,
                         changes=[], error=None, worlds=[])
        app.finish_progress()

    def tearDown(self):
        session, state, data, progress = self._saved
        app.SESSION.clear(); app.SESSION.update(session)
        app.STATE.clear(); app.STATE.update(state)
        app.DATA = data; app.PROGRESS.clear(); app.PROGRESS.update(progress)
        self._td.cleanup()

    def pending(self):
        app.SESSION.update(container=NAME, manifest={'atoms': []},
                           etag='e1', files={'level.dat': b'old'},
                           edited=b'edited',
                           pending_files={'level.dat': b'edited'})
        app.set_pending_send('files', 'World edit')
        app.STATE.update(backup='/tmp/kept', changes=['edit'],
                         selected={'container': NAME},
                         worlds=[{'container': NAME}])

    def assert_pending_kept(self):
        self.assertEqual(app.SESSION['pending_files'],
                         {'level.dat': b'edited'})
        self.assertEqual(app.SESSION['edited'], b'edited')
        self.assertEqual(app.SESSION['container'], NAME)
        self.assertEqual(app.SESSION['etag'], 'e1')
        self.assertEqual(app.STATE['pendingSend'], 'World edit')
        self.assertEqual(app.STATE['pendingKind'], 'files')
        self.assertEqual(app.STATE['changes'], ['edit'])


class WaitTests(Base):
    def test_countdown_per_second_and_label_restored(self):
        app.set_progress('Deleting cloud world…')
        clock = Clock()
        with mock.patch.object(app, 'time', clock):
            self.assertIs(app._lock_wait(3, 2, 4), False)  # no Cancel
        self.assertEqual([l.split('asks again in ')[1][:2]
                          for l in clock.labels], ['3s', '2s', '1s'])
        for label in clock.labels:
            self.assertIn('Minecraft is holding the Xbox lock', label)
            self.assertIn('(try 2 of 4)', label)
            self.assertIn('Fully quit Minecraft now and this goes on '
                          'by itself', label)
        # never left saying it is waiting once the lock goes through
        self.assertEqual(app.PROGRESS['label'], 'Deleting cloud world…')

    def test_helper_leftover_first_then_real_take_lock_waits(self):
        tries = []
        def acquire():
            tries.append(1)
            if len(tries) == 1:
                raise locked_error()
        storage = FakeStorage(acquire=acquire, leftover='released')
        app.set_progress('Sending to Xbox…')
        clock = Clock()
        with mock.patch.object(app, 'time', clock), \
                mock.patch.object(app.uploads, 'LOCK_WAITS',
                                  (3, 30, 60, 60)):
            app._take_lock(storage)
        self.assertEqual(storage.calls, ['leftover', 'lock', 'lock'])
        self.assertIn('(try 1 of 4)', clock.labels[0])
        self.assertEqual(app.PROGRESS['label'], 'Sending to Xbox…')
        log = (app.DATA / 'wockcraft.log').read_text(encoding='utf-8')
        self.assertIn('given back first', log)
        self.assertIn('waiting 3 s before try 1', log)

    def test_helper_failed_leftover_still_asks_and_plain_storage_ok(self):
        storage = FakeStorage(leftover='failed')
        app._take_lock(storage)
        self.assertEqual(storage.calls, ['leftover', 'lock'])
        class Plain:      # old fakes: no release_leftover / lock_ext
            def __init__(self): self.calls = []
            def acquire_lock(self): self.calls.append('lock')
        plain = Plain(); app._take_lock(plain)
        self.assertEqual(plain.calls, ['lock'])

    def test_non_lock_refusal_is_not_waited_out(self):
        def acquire():
            raise ServiceError('AcquireLock', 500, 1000)
        storage = FakeStorage(acquire=acquire)
        clock = Clock()
        with mock.patch.object(app, 'time', clock):
            with self.assertRaises(ServiceError):
                app._take_lock(storage)
        self.assertEqual(storage.calls, ['leftover', 'lock'])
        self.assertEqual(clock.labels, [])


class SiteTests(Base):
    def _delete(self, storage, take_lock):
        def backup(_storage, folder, only=None, progress=None):
            folder.mkdir(parents=True)
            (folder / 'backup.json').write_text('{}', encoding='utf-8')
            return {}
        record = {'etag': 'e1', 'manifest_fingerprint': 'fp',
                  'container': {'fileName': NAME}}
        app.SESSION['storage'] = storage
        with mock.patch.object(app.cloud_backup, 'backup', backup), \
                mock.patch.object(app.cloud_backup, 'select_container',
                                  lambda b, n: record), \
                mock.patch.object(app, '_take_lock', take_lock):
            return app.delete_world(NAME, True)

    def test_delete_lock_failure_names_backup_keeps_everything(self):
        self.pending()
        storage = FakeStorage()
        seen = []
        def take_lock(s):
            seen.append(s); raise locked_error(waited=181)
        with self.assertRaises(ToolError) as cm:
            self._delete(storage, take_lock)
        self.assertEqual(seen, [storage])       # the shared helper
        folders = list((app.DATA / 'backups').glob('*-deleted-*'))
        self.assertEqual(len(folders), 1)
        self.assertTrue((folders[0] / app.DELETED_MARKER).exists())
        msg = app.plain_error(cm.exception)
        self.assertIn(folders[0].name, msg)     # backup not lost
        self.assertIn('nothing was deleted', msg)
        self.assertIn('still locked after waiting 3 min', msg)
        self.assertIn('Quick Resume keeps the lock', msg)
        self.assertNotIn('delete', storage.calls)
        self.assertEqual(storage.releases, [])  # answered no: no lock
        self.assert_pending_kept()
        self.assertEqual(app.STATE['worlds'], [{'container': NAME}])
        self.assertEqual(app.STATE['selected'], {'container': NAME})

    def test_delete_no_answer_acquire_is_given_back(self):
        self.pending()
        storage = FakeStorage(); storage.lock_ext = 'maybe-ours'
        def take_lock(s):
            raise ToolError('AcquireLock: network failure (TimeoutError, '
                            'timed out)')
        with self.assertRaises(ToolError) as cm:
            self._delete(storage, take_lock)
        self.assertIn('full backup kept:', str(cm.exception))
        self.assertEqual(storage.releases, [False])
        self.assert_pending_kept()

    def test_replace_lock_failure_keeps_pending(self):
        self.pending()
        storage = FakeStorage(); seen = []
        def take_lock(s):
            seen.append(s); raise locked_error(waited=180)
        with mock.patch.object(app, '_take_lock', take_lock):
            with self.assertRaises(ServiceError):
                app._send_import_replace(storage, {'level.dat': b'edited'},
                                         {'level.dat': b'edited'})
        self.assertEqual(seen, [storage])
        self.assertEqual(storage.releases, [])
        self.assert_pending_kept()

    def test_new_world_no_answer_acquire_is_given_back(self):
        self.pending()
        storage = FakeStorage(); storage.lock_ext = 'maybe-ours'
        seen = []
        def take_lock(s):
            seen.append(s)
            raise ToolError('AcquireLock: network failure (TimeoutError, '
                            'timed out)')
        with mock.patch.object(app, '_take_lock', take_lock):
            with self.assertRaises(ToolError):
                app._send_import_new(storage, {'level.dat': b'edited'},
                                     {'level.dat': b'edited'})
        self.assertEqual(seen, [storage])
        self.assertEqual(storage.releases, [False])
        self.assert_pending_kept()

    def test_execute_gets_the_same_wait_and_lock_failure_keeps_edits(self):
        self.pending()
        storage = FakeStorage()
        folder = app.DATA / 'download'; folder.mkdir()
        app.SESSION.update(storage=storage, folder=folder,
                           level_atom={'name': 'level.dat'})
        workspace = {'containers': [{'name': NAME, 'files': [
            {'name': 'level.dat', 'path': 'level.dat'}]}]}
        seen = {}
        def execute(_storage, _dir, _after, **k):
            seen.update(k); raise locked_error(waited=180)
        with mock.patch.object(app.workspaces, 'load',
                               lambda f: (workspace, {})), \
                mock.patch.object(app.uploads, 'prepare',
                                  lambda *a: None), \
                mock.patch.object(app.uploads, 'execute', execute):
            with self.assertRaises(ServiceError):
                app.send_back(True)
        self.assertIs(seen.get('wait'), app._lock_wait)
        self.assert_pending_kept()
        # send_pending only clears after a send returns, never on error
        self.assertIn("    clear_pending_send()\n    return result",
                      APP_SRC)


class WordingAndUiTests(Base):
    def test_locked_wording(self):
        msg = app.plain_error(locked_error(waited=180))
        for words in ('Minecraft is holding the Xbox lock',
                      'Fully quit Minecraft on your Xbox',
                      'Xbox button > Minecraft > Quit',
                      'Quick Resume keeps the lock',
                      'close Minecraft on any PC', 'Xbox app',
                      'then try again',
                      'Your edits and pending send are kept',
                      'still locked after waiting 3 min'):
            self.assertIn(words, msg)
        # true for a delete too: never "send again" only
        self.assertNotIn('send again', app.XBOX_ERRORS['xbox_cloud_locked'])

    def test_both_storages_share_locks_json_and_no_direct_lock(self):
        calls = [n for n in ast.walk(ast.parse(APP_SRC))
                 if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Name) and n.func.id == 'Storage']
        self.assertEqual(len(calls), 2)         # reconnect + choose_game
        for call in calls:
            kw = {k.arg: ast.unparse(k.value) for k in call.keywords}
            self.assertEqual(kw.get('lock_file'),
                             "DATA / 'xbox-cloud' / 'locks.json'")
        self.assertNotIn('.acquire_lock(', APP_SRC)   # helper/execute only
        self.assertNotIn('breakLock=true', APP_SRC)
        self.assertNotIn('breakLock=true', HTML)

    def test_ui_polls_label_and_busy_text_wraps(self):
        self.assertIn("fetch('/api/progress')", HTML)
        self.assertIn('if(p&&p.label)setBusy(p.label', HTML)
        self.assertIn("$('busyText').textContent=label", HTML)
        rule = HTML.split('#busyText {')[1].split('}')[0]
        self.assertIn('white-space: normal', rule)
        self.assertNotIn('ellipsis', rule)
        self.assertNotIn('nowrap', rule)


if __name__ == '__main__':
    unittest.main()
