"""1.0.33: addon send uploads only new/changed atoms, in parallel,
with a real x/y count and a bounded broker wait.

Professor: a standalone world import was super fast, a gun addon sat
on "Sending to Xbox..." forever. A world is a handful of atoms; the
old _upload_import_atoms re-uploaded EVERY atom serially (the whole
downloaded world plus hundreds of small pack files, 3 requests each)
and _verify_imported downloaded every atom back, with no count shown
and an unbounded broker pipe readline underneath."""
import json, os, sys, threading, time, unittest, uuid
os.environ.setdefault('WOCKCRAFT_TOKEN', 'test-token-123')
from pathlib import Path
from unittest import mock
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
sys.path.insert(0, str(ROOT / 'tests'))
from engine import app, minecraft
from engine.xbox_cloud import native_bridge
from engine.xbox_cloud.common import ToolError
from test_import1017 import FakeStorage, world_files
HTML = (ROOT / 'ui' / 'index.html').read_text(encoding='utf-8')


class CountingStorage(FakeStorage):
    def __init__(self):
        super().__init__(); self.uploads = []; self.downloads = []
        self._lock = threading.Lock()
    def upload_atom(self, atom, data, progress, **k):
        with self._lock: self.uploads.append(atom)
        super().upload_atom(atom, data, progress, **k)
    def download(self, atom):
        with self._lock: self.downloads.append(atom)
        return super().download(atom)


class FastSendTests(unittest.TestCase):
    def setUp(self):
        self._saved, self._state = dict(app.SESSION), dict(app.STATE)
        self.storage = CountingStorage()
        app.SESSION.update(storage=self.storage, container=None, manifest=None,
                           etag=None, container_record=None, files={},
                           atom_names={}, embedded=False, unknown_atoms=[],
                           import_files=None, pending_files=None,
                           pending_kind=None, pending_import=False)
        app.STATE.update(backup=None, stage='download', error=None)
    def tearDown(self):
        app.SESSION.clear(); app.SESSION.update(self._saved)
        app.STATE.clear(); app.STATE.update(self._state)

    def _downloaded_with_pack(self, pack_files=40):
        """A downloaded embedded world + a pending gun-pack attach."""
        wf = world_files('Downloaded')
        original = {'level.dat': minecraft.wrap_xbox_atom('level.dat', wf['level.dat']),
                    'db/CURRENT': minecraft.wrap_xbox_atom('db/CURRENT', wf['db/CURRENT']),
                    'db/000003.log': minecraft.wrap_xbox_atom('db/000003.log', b'x' * 5000),
                    'world_behavior_packs.json':
                        minecraft.wrap_xbox_atom('world_behavior_packs.json', b'[]')}
        names = {n: app.embedded_atom_name(n) for n in original}
        atoms, old_refs = [], {}
        for logical, data in original.items():
            ref = str(uuid.uuid4()).upper() + ',binary'
            old_refs[names[logical]] = ref
            self.storage.blobs[ref.split(',')[0]] = data
            atoms.append({'name': names[logical], 'atom': ref, 'size': len(data)})
        manifest = {'atoms': atoms}
        app.SESSION.update(container='WORLDold,savedgame', manifest=manifest,
                           etag='e1', embedded=True, files=dict(original),
                           atom_names=names,
                           container_record={'fileName': 'WORLDold,savedgame',
                                             'displayName': 'Downloaded'})
        self.storage.manifests['WORLDold,savedgame'] = manifest
        app.STATE['backup'] = '/tmp/fake-backup'
        pending = dict(original)
        pending['world_behavior_packs.json'] = b'[{"pack_id":"guns"}]'  # changed
        for i in range(pack_files):  # the pack: many small new files
            pending['behavior_packs/guns123456/items/gun_%03d.json' % i] = b'{"gun":%d}' % i
        app.SESSION['pending_files'] = pending
        app.set_pending_send('files', 'Crazy addon')
        return old_refs

    def test_only_new_and_changed_atoms_upload_and_verify(self):
        old_refs = self._downloaded_with_pack(40)
        labels = []
        real = app.set_progress
        with mock.patch.object(app, 'set_progress',
                               side_effect=lambda l, p=None: (labels.append(l), real(l, p))[1]):
            result = app.send_import(True)
        # 40 pack files + 1 changed pack JSON; the world underneath
        # (level.dat, db/) is neither re-uploaded nor re-downloaded.
        self.assertEqual(len(self.storage.uploads), 41)
        self.assertEqual(len(self.storage.downloads), 41)
        self.assertEqual(result['uploadedFiles'], 41)
        self.assertEqual(result['totalFiles'], 44)
        _c, manifest, _e = self.storage.updated[0]
        refs = {a['name']: a['atom'] for a in manifest['atoms']}
        for logical in ('level.dat', 'db/CURRENT', 'db/000003.log'):
            name = app.embedded_atom_name(logical)
            self.assertEqual(refs[name], old_refs[name])  # reference reused
        changed = app.embedded_atom_name('world_behavior_packs.json')
        self.assertNotEqual(refs[changed], old_refs[changed])
        # Real counts, not a bare spinner.
        self.assertIn('Sending to Xbox… 41 of 41 files', labels)
        self.assertIn('Checking the cloud copy… 41 of 41 files', labels)

    def test_unproven_atom_is_never_reused(self):
        # Same name, different bytes / wrong manifest size / not in the
        # manifest: all upload fresh. Reuse is proof, never a guess.
        encoded = {'a': b'same', 'b': b'new-bytes', 'c': b'same', 'd': b'same'}
        baseline = {'a': b'same', 'b': b'old-bytes', 'c': b'same', 'd': b'same'}
        manifest = {'atoms': [
            {'name': 'a', 'atom': str(uuid.uuid4()) + ',binary', 'size': 4},
            {'name': 'b', 'atom': str(uuid.uuid4()) + ',binary', 'size': 9},
            {'name': 'c', 'atom': str(uuid.uuid4()) + ',binary', 'size': 999}]}
        intended, changed = app._upload_import_atoms(
            self.storage, encoded, baseline=baseline, manifest=manifest)
        self.assertEqual(changed, {'b', 'c', 'd'})
        self.assertEqual(len(self.storage.uploads), 3)
        self.assertEqual({a['name'] for a in intended['atoms']}, set(encoded))

    def test_uploads_overlap(self):
        live, peak, lock = [0], [0], threading.Lock()
        class Slow(CountingStorage):
            def upload_atom(self, atom, data, progress, **k):
                with lock:
                    live[0] += 1; peak[0] = max(peak[0], live[0])
                time.sleep(0.05)
                with lock: live[0] -= 1
                CountingStorage.upload_atom(self, atom, data, progress, **k)
        encoded = {'f%02d' % i: b'x' for i in range(18)}
        app._upload_import_atoms(Slow(), encoded)
        self.assertGreater(peak[0], 1)
        self.assertLessEqual(peak[0], app.IMPORT_WORKERS)

    def test_upload_failure_surfaces(self):
        class Boom(CountingStorage):
            def upload_atom(self, atom, data, progress, **k):
                raise ToolError('xbox_cloud_timeout')
        with self.assertRaises(ToolError):
            app._upload_import_atoms(Boom(), {'a': b'x', 'b': b'y'})


class BrokerTimeoutTests(unittest.TestCase):
    def _broker(self, stream, seconds=0.2):
        b = object.__new__(native_bridge.NativeBroker)
        b.stream = stream; b.exchange_seconds = seconds
        return b

    def test_wedged_pipe_times_out_plainly_and_poisons_stream(self):
        class Wedged:
            def write(self, raw): pass
            def flush(self): pass
            def readline(self): time.sleep(30)
        b = self._broker(Wedged())
        started = time.monotonic()
        with self.assertRaises(ToolError) as cm:
            b.exchange({'command': 'http'})
        self.assertLess(time.monotonic() - started, 5)
        self.assertIn('did not answer', app.plain_error(cm.exception))
        self.assertIn('unknown', str(cm.exception))  # no false "nothing committed"
        self.assertIsNone(b.stream)
        with self.assertRaises(ToolError):  # never reads the late reply
            b.exchange({'command': 'http'})

    def test_exchanges_serialise_on_the_one_pipe(self):
        class Echo:
            def __init__(self): self.pending = None; self.overlap = False
            def write(self, raw):
                if self.pending is not None: self.overlap = True
                self.pending = json.loads(raw)['n']
            def flush(self): pass
            def readline(self):
                time.sleep(0.01)
                n, self.pending = self.pending, None
                return (json.dumps({'n': n}) + '\n').encode()
        stream = Echo(); b = self._broker(stream, seconds=10)
        results = {}
        threads = [threading.Thread(
            target=lambda i=i: results.__setitem__(i, b.exchange({'n': i})['n']))
            for i in range(12)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(results, {i: i for i in range(12)})
        self.assertFalse(stream.overlap)

    def test_version(self):
        self.assertEqual(app.VERSION, '1.0.46'); self.assertIn('v1.0.46', HTML)
        self.assertIn('## 1.0.33 additions', (ROOT / 'README.md').read_text(encoding='utf-8'))
        self.assertIn('1.0.46', (ROOT / 'desktop/WockcraftShell/Program.cs').read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
