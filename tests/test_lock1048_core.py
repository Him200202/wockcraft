"""1.0.48 core: the Xbox cloud lock, ported from Wockstar 1.57.0
(tests/test_xbox_lock_157.py there), adapted to Minecraft fixtures.

Professor's error: "AcquireLock: HTTP 409, service code=2019; The
requested context is locked by another client and the requestor didn't
specify breakLock=true". What the core changed:
- the lock id (x-xbl-lock-ext) was new for every send and dropped on any
  failure, so a lock Wockcraft may still hold was never given back: an
  AcquireLock with no answer (it may have been granted), a ReleaseLock
  that failed, Wockcraft closed part way. The id is now kept on disk
  (Storage lock_file) until a DELETE is answered; the next send gives
  it back first.
- ReleaseLock is asked twice when its first try got no settling answer.
- a send met by the lock waits and asks again (30 s, 30 s, 60 s, 60 s,
  or the answer's Retry-After clamped to 5-120 s), then ends with an
  error that says how long it waited.

Same-id truth, pinned below exactly as Wockstar's code behaves (its
comment says "asks again with the same lock id", its code does not
always): an id that was already remembered before the try is reused
(a leftover whose release failed, even across a 409), but a fresh id
refused with no leftover is forgotten, so the next try mints a new
one; a leftover that was released is likewise replaced by a new id.

Core only: engine/app.py wiring (passing lock_file / a wait countdown)
and the page are not in this file. Fakes only: never contacts Xbox,
starts PowerShell or uses player data."""
import json, sys, tempfile, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine.xbox_cloud import errors, storage as storage_mod, transport, uploads, workspaces
from engine.xbox_cloud.backup import backup
from engine.xbox_cloud.common import (MINECRAFT_PFN, MINECRAFT_SCID,
                                      MINECRAFT_TITLE_ID, ToolError)
from engine.xbox_cloud.storage import Storage
from engine.xbox_cloud.transport import ServiceError

LOCK_TEXT = ("The requested context is locked by another client and the requestor didn't specify breakLock=true in "
             "the request.")
SCID = MINECRAFT_SCID
NO_ANSWER = 'Native request failed: 0x8013153B / HttpSend / System.Threading.Tasks.TaskCanceledException / A task was canceled.'


def lock_error(retry_after=None):
    return ServiceError('AcquireLock', 409, '2019', LOCK_TEXT, retry_after)


class Cloud:
    """The lock requests a Storage sends, answered from a script: {stage: [answer, ...]} where an answer is a status, or
    an exception to raise (no answer). Anything unscripted is answered 200."""
    def __init__(self, script=None):
        self.script = {k: list(v) for k, v in (script or {}).items()}
        self.sent = []

    def request(self, method, url, *, stage, headers=None, data=None, expected=(200,), retry=False):
        self.sent.append((stage, method, (headers or {}).get('x-xbl-lock-ext'), url))
        answer = self.script.get(stage, []).pop(0) if self.script.get(stage) else 200
        if isinstance(answer, Exception):
            raise answer
        if answer in expected:
            return transport.Response(answer, {}, b'{}')
        if stage == 'AcquireLock' and answer == 409:
            raise lock_error()
        raise ServiceError(stage, answer, None, None)


def make_storage(lock_file, cloud):
    ident = SimpleNamespace(xuid='1000', validate=lambda: None, sandbox='RETAIL', relying_party='', signer=None,
                            device_present=None, token=SimpleNamespace(authorization_header=lambda: 'm'))
    target = {'xuid': '1000', 'title_id': MINECRAFT_TITLE_ID, 'scid': SCID, 'pfn': MINECRAFT_PFN}
    s = Storage(transport.Transport(None), ident, target, lock_file=lock_file)
    s.http = cloud
    return s


class TheLockIdIsKeptUntilGivenBack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / 'xbox-cloud' / 'locks.json'
        self.sleep = patch.object(storage_mod.time, 'sleep', lambda s: None)
        self.sleep.start()

    def tearDown(self):
        self.sleep.stop()
        self.tmp.cleanup()

    def test_a_send_that_ends_well_keeps_nothing(self):
        cloud = Cloud()
        s = make_storage(self.file, cloud)
        s.acquire_lock()
        ext = s.lock_ext
        self.assertEqual(s.remembered_lock()['ext'], ext)              # kept from before the PUT
        s.release_lock(uploaded=True)
        self.assertIsNone(s.lock_ext)
        self.assertIsNone(s.remembered_lock())
        self.assertEqual([(x[0], x[2]) for x in cloud.sent], [('AcquireLock', ext), ('ReleaseLock', ext)])
        self.assertIn('newSavesUploaded=true', cloud.sent[1][3])

    def test_no_request_ever_asks_to_break_the_lock(self):
        cloud = Cloud({'AcquireLock': [409, 200]})
        s = make_storage(self.file, cloud)
        with self.assertRaises(ServiceError):
            s.acquire_lock()
        s.acquire_lock()
        s.release_lock()
        self.assertEqual([x[0] for x in cloud.sent], ['AcquireLock', 'AcquireLock', 'ReleaseLock'])
        for stage, method, ext, url in cloud.sent:
            self.assertNotIn('breakLock', url)

    def test_an_acquire_with_no_answer_is_given_back_with_its_own_id(self):
        cloud = Cloud({'AcquireLock': [ToolError(NO_ANSWER + ' (at AcquireLock)')]})
        s = make_storage(self.file, cloud)
        with self.assertRaises(ToolError):
            s.acquire_lock()
        ext = s.lock_ext
        self.assertTrue(ext)                                             # the cloud may have given it: still ours to release
        self.assertEqual(s.remembered_lock()['ext'], ext)
        s.release_lock()
        self.assertEqual(cloud.sent[-1][:3], ('ReleaseLock', 'DELETE', ext))
        self.assertIsNone(s.remembered_lock())

    def test_a_refusal_takes_no_lock_and_keeps_no_id(self):
        s = make_storage(self.file, Cloud({'AcquireLock': [409]}))
        with self.assertRaises(ServiceError) as e:
            s.acquire_lock()
        self.assertEqual(errors.classify(e.exception)[0], 'xbox_cloud_locked')
        self.assertIsNone(s.lock_ext)
        self.assertIsNone(s.remembered_lock())

    def test_a_fresh_id_refused_with_no_leftover_is_not_reused(self):
        # Wockstar exactly: the 409 forgets a fresh id, so take_lock's
        # next try mints a new one (not "the same lock id").
        cloud = Cloud({'AcquireLock': [409, 200]})
        s = make_storage(self.file, cloud)
        with self.assertRaises(ServiceError):
            s.acquire_lock()
        s.acquire_lock()
        self.assertNotEqual(cloud.sent[0][2], cloud.sent[1][2])
        self.assertEqual(s.remembered_lock()['ext'], cloud.sent[1][2])

    def test_a_failed_release_is_given_back_by_the_next_send_even_after_a_restart(self):
        no_answer = ToolError(NO_ANSWER + ' (at ReleaseLock)')
        first = Cloud({'ReleaseLock': [no_answer, no_answer]})
        s = make_storage(self.file, first)
        s.acquire_lock()
        ext = s.lock_ext
        with self.assertRaises(ToolError):
            s.release_lock(uploaded=True)
        self.assertEqual([x[0] for x in first.sent], ['AcquireLock', 'ReleaseLock', 'ReleaseLock'])   # asked twice
        self.assertEqual(s.remembered_lock()['ext'], ext)
        self.assertTrue(s.remembered_lock()['uploaded'])
        # Wockcraft restarted: a new Storage, the same file
        second = Cloud()
        s2 = make_storage(self.file, second)
        self.assertEqual(s2.release_leftover(), 'released')
        self.assertEqual(second.sent[0][:3], ('ReleaseLock', 'DELETE', ext))
        self.assertIn('newSavesUploaded=true', second.sent[0][3])        # the earlier send did write
        self.assertIsNone(s2.remembered_lock())
        s2.acquire_lock()
        self.assertNotEqual(s2.lock_ext, ext)                            # given back: a new id

    def test_a_leftover_that_cant_be_given_back_is_asked_for_with_the_same_id(self):
        no_answer = ToolError(NO_ANSWER + ' (at ReleaseLock)')
        s = make_storage(self.file, Cloud({'AcquireLock': [ToolError(NO_ANSWER)]}))
        with self.assertRaises(ToolError):
            s.acquire_lock()
        ext = s.lock_ext
        cloud = Cloud({'ReleaseLock': [no_answer, no_answer]})
        s2 = make_storage(self.file, cloud)
        self.assertEqual(s2.release_leftover(), 'failed')
        s2.acquire_lock()
        self.assertEqual(s2.lock_ext, ext)                               # our own lock, asked for again
        self.assertEqual(cloud.sent[-1][:3], ('AcquireLock', 'PUT', ext))

    def test_a_remembered_id_survives_a_409_and_is_reused(self):
        no_answer = ToolError(NO_ANSWER + ' (at ReleaseLock)')
        s = make_storage(self.file, Cloud({'AcquireLock': [ToolError(NO_ANSWER)]}))
        with self.assertRaises(ToolError):
            s.acquire_lock()
        ext = s.lock_ext
        cloud = Cloud({'ReleaseLock': [no_answer, no_answer], 'AcquireLock': [409, 200]})
        s2 = make_storage(self.file, cloud)
        self.assertEqual(s2.release_leftover(), 'failed')
        with self.assertRaises(ServiceError):
            s2.acquire_lock()
        self.assertIsNone(s2.lock_ext)                                   # answered: this request took no lock
        self.assertEqual(s2.remembered_lock()['ext'], ext)               # but the leftover is still remembered
        s2.acquire_lock()
        self.assertEqual([x[2] for x in cloud.sent if x[0] == 'AcquireLock'], [ext, ext])

    def test_no_leftover_is_none_and_sends_nothing(self):
        cloud = Cloud()
        self.assertIsNone(make_storage(self.file, cloud).release_leftover())
        self.assertEqual(cloud.sent, [])

    def test_a_release_the_cloud_refuses_is_kept_not_forgotten(self):
        # 1.0.51: an answered refusal (404/409/...) is ambiguous -- the
        # lock may still be held under this id -- so it stays
        # remembered and the release is retried, never orphaned.
        cloud = Cloud({'ReleaseLock': [404, 404]})
        s = make_storage(self.file, cloud)
        s.acquire_lock()
        ext = s.lock_ext
        with self.assertRaises(ServiceError):
            s.release_lock()
        self.assertEqual([x[0] for x in cloud.sent],
                         ['AcquireLock', 'ReleaseLock', 'ReleaseLock'])
        self.assertEqual(s.remembered_lock()['ext'], ext)
        self.assertIsNone(s.lock_ext)

    def test_a_release_answered_429_or_5xx_is_retried_once_and_kept(self):
        for status in (429, 503):
            with self.subTest(status=status):
                cloud = Cloud({'ReleaseLock': [status, status]})
                s = make_storage(self.file, cloud)
                s.acquire_lock()
                ext = s.lock_ext
                with self.assertRaises(ServiceError):
                    s.release_lock()
                self.assertEqual([x[0] for x in cloud.sent],
                                 ['AcquireLock', 'ReleaseLock', 'ReleaseLock'])
                self.assertEqual(s.remembered_lock()['ext'], ext)        # may never have reached it
                s._forget_lock()

    def test_a_release_that_lands_on_the_second_try_is_forgotten(self):
        cloud = Cloud({'ReleaseLock': [ToolError(NO_ANSWER), 204]})
        s = make_storage(self.file, cloud)
        s.acquire_lock()
        s.release_lock()
        self.assertEqual([x[0] for x in cloud.sent], ['AcquireLock', 'ReleaseLock', 'ReleaseLock'])
        self.assertIsNone(s.remembered_lock())

    def test_an_old_or_broken_memory_is_ignored(self):
        s = make_storage(self.file, Cloud())
        key = '1000/' + SCID
        self.file.parent.mkdir(parents=True)
        self.file.write_text(json.dumps({key: {'ext': 'A' * 22 + '==', 'since': 0}}), 'utf-8')
        # 1.0.51: never aged out -- an unconfirmed release is retried
        # however old, instead of orphaning the lock in the cloud.
        self.assertEqual(s.remembered_lock()['ext'], 'A' * 22 + '==')
        self.file.write_text(json.dumps(
            {key: {'ext': 'A' * 22 + '==',
                   'since': time.time() - 365 * 24 * 3600}}), 'utf-8')
        self.assertEqual(s.remembered_lock()['ext'], 'A' * 22 + '==')
        self.file.write_text(json.dumps(
            {key: {'ext': 'A' * 22 + '==', 'since': time.time() - 60}}), 'utf-8')
        self.assertEqual(s.remembered_lock()['ext'], 'A' * 22 + '==')    # recent: kept
        self.file.write_text(json.dumps({key: {'ext': 'x" -bad', 'since': 9e12}}), 'utf-8')
        self.assertIsNone(s.remembered_lock())
        self.file.write_text('not json', 'utf-8')
        self.assertIsNone(s.remembered_lock())
        s.acquire_lock()                                                 # and a send still works
        self.assertEqual(s.remembered_lock()['ext'], s.lock_ext)

    def test_other_accounts_keep_their_own(self):
        s = make_storage(self.file, Cloud())
        s.acquire_lock()
        data = json.loads(self.file.read_text('utf-8'))
        data['2000/' + SCID] = {'ext': 'B' * 22 + '==', 'since': 9e12, 'uploaded': False}
        self.file.write_text(json.dumps(data), 'utf-8')
        s.release_lock()
        self.assertEqual(list(json.loads(self.file.read_text('utf-8'))), ['2000/' + SCID])

    def test_without_a_lock_file_nothing_persists(self):
        # lock_file is opt-in (app wiring passes it); the in-memory
        # no-answer behaviour still holds.
        cloud = Cloud({'AcquireLock': [ToolError(NO_ANSWER)]})
        s = make_storage(None, cloud)
        with self.assertRaises(ToolError):
            s.acquire_lock()
        self.assertTrue(s.lock_ext)
        self.assertIsNone(s.remembered_lock())
        s.release_lock()
        self.assertIsNone(s.lock_ext)

    def test_retry_after_is_kept(self):
        t = transport.Transport(None, direct=lambda *a: transport.Response(409, {'Retry-After': '45'}, b'{"code":"2019"}'))
        with self.assertRaises(ServiceError) as e:
            t.request('PUT', 'https://abc123.blob.core.windows.net/c/x?sig=a', stage='AcquireLock', expected=(200,))
        self.assertEqual((e.exception.code, e.exception.retry_after), ('2019', 45.0))
        t = transport.Transport(None, direct=lambda *a: transport.Response(409, {'Retry-After': 'Wed, 1 Jan'}, b''))
        with self.assertRaises(ServiceError) as e:
            t.request('PUT', 'https://abc123.blob.core.windows.net/c/x?sig=a', stage='AcquireLock', expected=(200,))
        self.assertIsNone(e.exception.retry_after)

    def test_retry_after_is_kept_on_the_busy_raise_too(self):
        # transport's other ServiceError raise: a retryable request
        # whose Retry-After is over 30 s is refused, header kept.
        t = transport.Transport(None, direct=lambda *a: transport.Response(429, {'Retry-After': '45'}, b''))
        with self.assertRaises(ServiceError) as e:
            t.request('GET', 'https://abc123.blob.core.windows.net/c/x?sig=a',
                      stage='ReadManifest', expected=(200,), retry=True)
        self.assertEqual(e.exception.retry_after, 45.0)
        for header in (None, '-1', '86401', 'soon'):
            headers = {} if header is None else {'Retry-After': header}
            self.assertIsNone(transport.retry_after(transport.Response(409, headers, b'')))
        self.assertEqual(transport.retry_after(
            transport.Response(409, {'Retry-After': '0'}, b'')), 0.0)


class Locks:
    """A storage whose lock is held by another device for the first `held` tries."""
    def __init__(self, held, retry_after=None, failure=None):
        self.held, self.tries, self.retry_after, self.failure = held, 0, retry_after, failure

    def acquire_lock(self):
        self.tries += 1
        if self.failure:
            raise self.failure
        if self.tries <= self.held:
            raise lock_error(self.retry_after)


class ASendWaitsForTheLock(unittest.TestCase):
    def run_take(self, storage, cancel_at=None):
        waits, records = [], []
        def wait(seconds, attempt, tries):
            waits.append((seconds, attempt, tries))
            return attempt == cancel_at
        try:
            uploads.take_lock(storage, lambda stage, **f: records.append((stage, f)), wait)
            return waits, records, None
        except Exception as exc:
            return waits, records, exc

    def test_the_game_closes_while_it_waits(self):
        waits, records, exc = self.run_take(Locks(held=2))
        self.assertIsNone(exc)
        self.assertEqual(waits, [(30, 1, 4), (30, 2, 4)])
        self.assertEqual(records, [('LockWait', {'seconds': 30, 'attempt': 1}),
                                   ('LockWait', {'seconds': 30, 'attempt': 2})])

    def test_it_stops_after_three_minutes_and_says_so(self):
        storage = Locks(held=99)
        waits, _, exc = self.run_take(storage)
        self.assertEqual([w[0] for w in waits], list(uploads.LOCK_WAITS))
        self.assertEqual(sum(uploads.LOCK_WAITS), 180)
        self.assertEqual(storage.tries, 5)                               # the first try + one after each wait
        self.assertIsInstance(exc, ServiceError)
        self.assertIsInstance(exc.lock_waited, int)
        exc.lock_waited = 180                                            # (no real waiting in the test)
        code, detail = errors.classify(exc)
        self.assertEqual(code, 'xbox_cloud_locked')
        self.assertTrue(detail.startswith('AcquireLock: HTTP 409, service code=2019'))
        self.assertTrue(detail.endswith('(still locked after waiting 3 min)'))

    def test_a_short_wait_adds_no_suffix(self):
        exc = lock_error(); exc.lock_waited = 59
        self.assertNotIn('still locked', errors.classify(exc)[1])
        exc.lock_waited = 60
        self.assertTrue(errors.classify(exc)[1].endswith('(still locked after waiting 1 min)'))

    def test_the_answers_retry_after_is_used_within_bounds(self):
        self.assertEqual(self.run_take(Locks(held=1, retry_after=45))[0], [(45, 1, 4)])
        self.assertEqual(self.run_take(Locks(held=1, retry_after=1))[0], [(5, 1, 4)])
        self.assertEqual(self.run_take(Locks(held=1, retry_after=3600))[0], [(120, 1, 4)])
        self.assertEqual(self.run_take(Locks(held=1, retry_after=45.2))[0], [(46, 1, 4)])   # ceil
        self.assertEqual(self.run_take(Locks(held=1, retry_after=0))[0], [(30, 1, 4)])      # 0 asks nothing

    def test_stop_waiting(self):
        storage = Locks(held=99)
        waits, _, exc = self.run_take(storage, cancel_at=2)
        self.assertEqual(len(waits), 2)
        self.assertEqual(storage.tries, 2)                               # no try after Cancel
        self.assertEqual(errors.classify(exc)[0], 'xbox_cloud_locked')

    def test_no_wait_callable_means_no_waiting(self):
        storage = Locks(held=99)
        with self.assertRaises(ServiceError):
            uploads.take_lock(storage, lambda stage, **f: None)
        self.assertEqual(storage.tries, 1)

    def test_other_failures_are_not_waited_for(self):
        waits, _, exc = self.run_take(Locks(held=0, failure=ToolError(NO_ANSWER)))
        self.assertEqual(waits, [])
        self.assertIsInstance(exc, ToolError)
        waits, _, exc = self.run_take(Locks(held=0, failure=ServiceError('AcquireLock', 403, None)))
        self.assertEqual((waits, errors.classify(exc)[0]), ([], 'xbox_cloud_denied'))
        # a 409 that is not the lock (a refused create) is not waited for
        waits, _, exc = self.run_take(Locks(held=0, failure=ServiceError('CreateSavedGame', 409, None)))
        self.assertEqual((waits, errors.classify(exc)[0]), ([], 'xbox_create_refused'))

    def test_lock_refusal(self):
        self.assertTrue(errors.lock_refusal(lock_error()))
        self.assertTrue(errors.lock_refusal(ServiceError('AcquireLock', 409, None)))
        self.assertFalse(errors.lock_refusal(ServiceError('AcquireLock', 403, '2019')))
        self.assertFalse(errors.lock_refusal(ToolError(NO_ANSWER)))      # no answer, no status
        self.assertFalse(errors.lock_refusal(ServiceError('DeleteSavedGame', 409, None)))


class SendStorage:
    """One Minecraft world in memory, shaped like test_wockcraft's
    FakeStorage, with a scriptable lock for uploads.execute."""
    def __init__(self):
        self.target = {'xuid': '123', 'title_id': MINECRAFT_TITLE_ID,
                       'scid': SCID, 'pfn': MINECRAFT_PFN, 'name': 'Minecraft'}
        self.identity = SimpleNamespace(xuid='123', validate=lambda: None)
        self.http = SimpleNamespace(audit=SimpleNamespace(environment='microsoft-live'),
                                    mock=False)
        atom = '11111111-1111-1111-1111-111111111111'
        self.state = {'manifest': {'atoms': [{'name': 'level.dat',
                                               'atom': atom + ',binary', 'size': 5}]},
                      'data': {atom: b'old!!'}, 'etag': 'e1'}
        self.calls, self.lock_ext, self.held, self.tries = [], None, 0, 0
        self.leftover, self.no_answer = None, False

    def list_containers(self):
        return [{'fileName': 'world1,savedgame', 'displayName': 'World 1'}], []

    def manifest(self, name):
        m = json.loads(json.dumps(self.state['manifest']))
        return m, SimpleNamespace(headers={'etag': self.state['etag']},
                                  content=json.dumps(m).encode())

    def download(self, atom):
        return self.state['data'][atom.split(',')[0]]

    def release_leftover(self):
        self.calls.append('leftover')
        return self.leftover

    def acquire_lock(self):
        self.calls.append('lock'); self.tries += 1
        if self.no_answer:
            self.lock_ext = 'A' * 22 + '=='
            raise ToolError(NO_ANSWER + ' (at AcquireLock)')
        if self.tries <= self.held:
            raise lock_error()
        self.lock_ext = 'B' * 22 + '=='

    def upload_atom(self, atom, data, progress):
        self.calls.append('upload'); self.state['data'][atom] = data

    def update(self, container, intended, etag):
        self.calls.append('update')
        assert etag == self.state['etag']
        self.state['manifest'] = {'atoms': [
            {'name': a['name'], 'atom': a['atom'].split(',')[0] + ',binary',
             'size': len(self.state['data'][a['atom'].split(',')[0]])}
            for a in intended['atoms']]}
        self.state['etag'] = 'e2'

    def release_lock(self, uploaded=False):
        self.calls.append(('release', self.lock_ext, uploaded))
        self.lock_ext = None


class ExecuteGivesTheLockBack(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.s = SendStorage()
        backup(self.s, self.root / 'ws')
        w = workspaces.create(self.root / 'ws')
        (self.root / 'ws' / w['containers'][0]['files'][0]['path']).write_bytes(b'new!!')
        uploads.prepare(self.root / 'ws', ['world1,savedgame'], 'edited',
                        self.root / 'transfer')
        self.s.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def journal(self):
        return json.loads((self.root / 'transfer' / 'journal.json').read_text('utf-8'))

    def test_leftover_first_then_waits_then_sends(self):
        self.s.leftover, self.s.held = 'released', 2
        waits = []
        journal = uploads.execute(
            self.s, self.root / 'transfer', self.root / 'after',
            wait=lambda seconds, attempt, tries:
                waits.append((seconds, attempt, tries)) or False)
        self.assertTrue(journal['cloud_verified'])
        self.assertEqual(waits, [(30, 1, 4), (30, 2, 4)])
        self.assertEqual(self.s.calls[0], 'leftover')                    # before any AcquireLock
        stages = [e['stage'] for e in self.journal()['events']]
        self.assertEqual(stages[:5], ['Preflight', 'ReleaseLeftoverLock',
                                      'LockWait', 'LockWait', 'AcquireLock'])
        self.assertEqual(self.journal()['events'][1]['result'], 'released')
        self.assertEqual(stages[-1], 'ReleaseLock')
        self.assertEqual(self.s.calls[-1], ('release', 'B' * 22 + '==', True))

    def test_an_acquire_with_no_answer_is_released(self):
        self.s.no_answer = True
        with self.assertRaises(ToolError) as e:
            uploads.execute(self.s, self.root / 'transfer', self.root / 'after',
                            wait=lambda *a: False)
        self.assertEqual(errors.classify(e.exception)[0], 'xbox_cloud_timeout')
        self.assertEqual(self.s.calls[-1], ('release', 'A' * 22 + '==', False))
        self.assertNotIn('update', self.s.calls)
        stages = [ev['stage'] for ev in self.journal()['events']]
        self.assertEqual(stages[-2:], ['Failed', 'ReleaseLock'])

    def test_a_lock_that_never_frees_writes_nothing(self):
        self.s.held = 99
        with self.assertRaises(ServiceError) as e:
            uploads.execute(self.s, self.root / 'transfer', self.root / 'after',
                            wait=lambda *a: True)                        # Cancel at the first wait
        self.assertEqual(errors.classify(e.exception)[0], 'xbox_cloud_locked')
        self.assertEqual(self.s.tries, 1)
        self.assertNotIn('update', self.s.calls)
        self.assertFalse(any(isinstance(c, tuple) for c in self.s.calls))   # no lock held, none released


if __name__ == '__main__':
    unittest.main()
