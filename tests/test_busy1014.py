"""1.0.14: loading feedback everywhere + the download fix.

Engine: downloading one world backs up only that world (a broken
atom in an unrelated world must not fail it); progress is reported
(/api/progress); errors are never empty and are logged to
wockcraft.log. UI: every async action shows a spinner + status text,
disables its button while busy, and surfaces failures as a toast.
"""
import hashlib, json, sys, tempfile, threading, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'engine'))
from engine import app, minecraft
from engine.minecraft import Tag, INT, LONG, BYTE, STRING
from engine.xbox_cloud import backup as cloud_backup
from engine.xbox_cloud.common import ToolError
from engine.xbox_cloud.transport import Headers

ROOT = Path(__file__).resolve().parent.parent
HTML = (ROOT / 'ui/index.html').read_text()
APP_SRC = (ROOT / 'engine/app.py').read_text()


def level_data(name='Test World'):
    root = {'LevelName': Tag(STRING, name), 'GameType': Tag(INT, 0),
            'Difficulty': Tag(INT, 3), 'commandsEnabled': Tag(BYTE, 0),
            'LastPlayed': Tag(LONG, 1765000000)}
    return minecraft.build_level_dat(10, root)


def emb(name):
    return 'EMBEDDED_' + hashlib.sha1(name.encode()).hexdigest()


LEVEL = level_data()
GOOD = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee,savedgame'
BAD = 'ffffffff-ffff-ffff-ffff-ffffffffffff,savedgame'


class FakeResp:
    def __init__(self, payload):
        self.content = json.dumps(payload).encode()
        self.headers = Headers({'etag': 'etag-1'})

    def json(self):
        return json.loads(self.content)


class FakeStorage:
    """Two worlds; the OTHER world's atom download always fails."""
    def __init__(self):
        self.target = {'scid': 'x', 'pfn': 'y'}
        self.identity = type('I', (), {'xuid': '123',
                                       'validate': lambda self: None})()
        self.http = type('H', (), {'audit': type(
            'A', (), {'environment': 'fake',
                      'emit': lambda self, **k: None})()})()
        self._current = None

    def list_containers(self):
        cs = [{'fileName': GOOD, 'displayName': 'Good World',
               'clientFileTime': '2026-12-10T00:00:00Z'},
              {'fileName': BAD, 'displayName': 'Broken World',
               'clientFileTime': '2026-12-09T00:00:00Z'}]
        return [dict(c) for c in cs], [{'payload': {'blobs': cs}}]

    def manifest(self, name):
        self._current = name
        p = {'atoms': [{'name': emb('level.dat'),
                        'atom': '11111111-1111-1111-1111-111111111111,binary',
                        'size': len(LEVEL)}]}
        return p, FakeResp(p)

    def download(self, atom):
        if self._current == BAD:
            raise RuntimeError('Xbox atom download failed (other world)')
        return LEVEL


class DownloadFixTests(unittest.TestCase):
    def setUp(self):
        self._state = dict(app.STATE)
        self._session = dict(app.SESSION)
        self._data = app.DATA
        self._progress = dict(app.PROGRESS)
        self.tmp = Path(tempfile.mkdtemp())
        app.DATA = self.tmp

    def tearDown(self):
        app.STATE.clear(); app.STATE.update(self._state)
        app.SESSION.clear(); app.SESSION.update(self._session)
        app.DATA = self._data
        app.PROGRESS.clear(); app.PROGRESS.update(self._progress)

    def test_broken_other_world_no_longer_blocks_download(self):
        # The 1.0.13 failure, reproduced: download backed up EVERY
        # world, so one broken atom elsewhere killed this download.
        app.SESSION.update(storage=FakeStorage(), broker=None)
        sel = app.download_world(GOOD)
        self.assertEqual(sel['levelName'], 'Test World')
        self.assertEqual(sel['gameMode'], 'Survival')
        self.assertIn('level.dat', app.SESSION['files'])
        # Only the chosen world was backed up.
        meta = json.loads((Path(app.STATE['backup']) / 'backup.json').read_text())
        self.assertEqual(len(meta['containers']), 1)
        self.assertEqual(meta['containers'][0]['container']['fileName'], GOOD)

    def test_backup_only_param(self):
        good = FakeStorage()
        good._current = GOOD  # both worlds fine for this fake
        good.download = lambda atom: LEVEL
        out = self.tmp / 'all'
        result = cloud_backup.backup(good, out)
        self.assertEqual(len(result['containers']), 2)
        out2 = self.tmp / 'one'
        result = cloud_backup.backup(good, out2, only=[BAD])
        self.assertEqual(len(result['containers']), 1)
        self.assertEqual(result['containers'][0]['container']['fileName'], BAD)
        with self.assertRaises(ToolError) as cm:
            cloud_backup.backup(good, self.tmp / 'none', only=['nope,savedgame'])
        self.assertIn('nope,savedgame', str(cm.exception))

    def test_unknown_container_error_is_plain_words_not_empty(self):
        app.SESSION.update(storage=FakeStorage(), broker=None)
        with self.assertRaises(ToolError) as cm:
            app.download_world('nope,savedgame')
        self.assertTrue(str(cm.exception).strip())
        self.assertIn('nope,savedgame', str(cm.exception))

    def test_plain_error_never_empty(self):
        for exc in (StopIteration(), Exception(''), ToolError(''),
                    RuntimeError()):
            self.assertTrue(app.plain_error(exc).strip(), repr(exc))

    def test_progress_reporting(self):
        app.set_progress('Backing up world…', 10)
        p = app.get_progress()
        self.assertEqual(p['label'], 'Backing up world…')
        self.assertEqual(p['pct'], 10)
        self.assertFalse(p['done'])
        app.finish_progress('Download complete')
        p = app.get_progress()
        self.assertTrue(p['done'])
        self.assertEqual(p['label'], 'Download complete')
        app.SESSION.update(storage=FakeStorage(), broker=None)
        app.download_world(GOOD)
        self.assertTrue(app.get_progress()['done'])

    def test_send_stage_labels_present(self):
        for label in ("set_progress('Preparing send…'",
                      "set_progress('Sending to Xbox…'",
                      "set_progress('Checking the cloud copy…'",
                      "set_progress('Backing up world…'",
                      "set_progress('Reading level.dat…'",
                      "set_progress('Loading worlds…"):
            self.assertIn(label, APP_SRC, label)

    def test_log_file_written_and_state_reports_path(self):
        app.log('hello 1014 download test')
        log_path = self.tmp / 'wockcraft.log'
        self.assertTrue(log_path.is_file())
        self.assertIn('hello 1014 download test', log_path.read_text())
        try:
            raise RuntimeError('boom for the log')
        except RuntimeError as e:
            app.log_error(e)
        self.assertIn('RuntimeError', log_path.read_text())
        self.assertIn('boom for the log', log_path.read_text())
        self.assertEqual(app.public_state()['logPath'], str(log_path))


class DownloadHttpTests(unittest.TestCase):
    """Drive the real HTTP handler the way the UI does."""
    def setUp(self):
        self._state = dict(app.STATE)
        self._session = dict(app.SESSION)
        self._data = app.DATA
        self._progress = dict(app.PROGRESS)
        self._token = app.TOKEN
        # test_art_serving sets WOCKCRAFT_TOKEN for the whole process;
        # these tests drive the server with no token, like the desktop
        # shell's first load.
        app.TOKEN = ''
        self.tmp = Path(tempfile.mkdtemp())
        app.DATA = self.tmp
        app.SESSION.update(storage=FakeStorage(), broker=None)
        from http.server import ThreadingHTTPServer
        self.srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        app.STATE.clear(); app.STATE.update(self._state)
        app.SESSION.clear(); app.SESSION.update(self._session)
        app.DATA = self._data
        app.TOKEN = self._token
        app.PROGRESS.clear(); app.PROGRESS.update(self._progress)

    def _post(self, path, body):
        import urllib.request, urllib.error
        req = urllib.request.Request(
            'http://127.0.0.1:%d%s' % (self.port, path),
            data=json.dumps(body).encode(),
            headers={'Content-Type': 'application/json'}, method='POST')
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def _get(self, path):
        import urllib.request
        with urllib.request.urlopen(
                'http://127.0.0.1:%d%s' % (self.port, path), timeout=30) as r:
            return r.status, json.loads(r.read())

    def test_download_success_over_http(self):
        status, body = self._post('/api/download', {'container': GOOD})
        self.assertEqual(status, 200, body)
        self.assertEqual(body['world']['levelName'], 'Test World')
        self.assertIsNone(body['state']['error'])

    def test_download_failure_over_http_has_nonempty_error(self):
        status, body = self._post('/api/download', {'container': 'nope,savedgame'})
        self.assertEqual(status, 400)
        self.assertTrue(body['error'].strip())
        self.assertTrue(body['state']['error'].strip())
        # ...and the failure was logged to the file.
        self.assertIn('ERROR', (self.tmp / 'wockcraft.log').read_text())

    def test_progress_endpoint(self):
        status, body = self._get('/api/progress')
        self.assertEqual(status, 200)
        for key in ('label', 'pct', 'done', 'error'):
            self.assertIn(key, body)


class UiBusyTests(unittest.TestCase):
    def test_busy_bar_and_toast_markup(self):
        for hook in ('id="busyBar"', 'id="busyText"', 'id="busyBarTrack"',
                     'id="busyBarFill"', 'id="busyPct"', 'id="wcToast"'):
            self.assertIn(hook, HTML)

    def test_busy_helpers_present(self):
        for hook in ('function runBusy', 'function runTask',
                     'function showToast', 'function setBusy',
                     'function clearBusy', 'function setBtnBusy',
                     'function clearBtnBusy', 'function pollProgress',
                     '/api/progress', 'function busyStart', 'function busyEnd'):
            self.assertIn(hook, HTML)

    def test_every_async_action_shows_busy_state(self):
        # No bare async click/change handler is left: every async
        # action goes through runBusy / runTask / confirmSend.
        self.assertNotIn('.onclick=async', HTML)
        self.assertNotIn('.onchange=async', HTML)
        for label in ('Downloading world…', 'Recompiling…',
                      'Sending to Xbox…', 'Checking Xbox account…',
                      'Loading worlds…', 'Checking for updates…',
                      'Loading backups…', 'Restoring backup…',
                      'Removing pack…', 'Checking pack…',
                      'Checking structure…', 'Running rescue checks…',
                      'Teleporting player to spawn…', 'Loading catalog…',
                      'Loading seeds…', 'Loading items…',
                      'Saving backup…', 'Opening Xbox app…'):
            self.assertIn(label, HTML, label)
        self.assertGreaterEqual(HTML.count('runBusy('), 15)

    def test_error_toast_path(self):
        # api() surfaces failures as a toast (not just the hidden
        # #error element) and marks them so runBusy does not double-toast.
        self.assertIn("showToast(msg,'error')", HTML)
        self.assertIn('_surfaced', HTML)
        self.assertIn("showToast(msg,'error')", HTML)
        # runBusy's catch toasts errors that did not come from api().
        self.assertIn("if(!(e&&e._surfaced))showToast(msg,'error')", HTML)

    def test_confirm_send_uses_busy(self):
        self.assertIn("runBusy(btn,'Sending to Xbox…'", HTML)
        self.assertIn('window.confirm(UPLOAD_WARNING', HTML)

    def test_spinner_is_blue_no_green(self):
        # Pitch black bar, blue accent (#0a6cff, the icon blue).
        self.assertIn('#busyBar', HTML)
        self.assertIn('border-top: 1px solid #0a6cff', HTML)
        self.assertIn('border-top-color: #0a6cff', HTML)
        self.assertIn('@keyframes wc-spin', HTML)
        start = HTML.index('/* ================================================================ 1.0.14: loading feedback')
        end = HTML.index('/* 1.0.14: general toast', start)
        block = HTML[start:end]
        # No green colour token in the busy-bar / spinner rules.
        for token in ('#6be49c', 'sg-cash', 'sg-sign-green', 'sg-ok'):
            self.assertNotIn(token, block, token)

    def test_download_button_uses_run_busy(self):
        self.assertIn("runBusy(b,'Downloading world…'", HTML)
        self.assertIn("showToast('World downloaded — ready to edit.','ok')", HTML)

    def test_experimental_toast_still_exists(self):
        self.assertIn('function toastExperimental', HTML)
        self.assertIn("showToast(msg||'Experimental','info',2200)", HTML)

    def test_version_1014(self):
        self.assertEqual(app.VERSION, '1.0.17')
        self.assertIn('v1.0.17', HTML)
        self.assertNotIn('v1.0.13', HTML)


if __name__ == '__main__':
    unittest.main()
