import hashlib, sys, unittest, uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'engine'))
from engine import app, minecraft
from engine.minecraft import Tag, INT, LONG, BYTE, STRING

def level(name='Embedded World', game_type=0, played=1765000000):
    root = {'LevelName': Tag(STRING, name), 'GameType': Tag(INT, game_type),
            'Difficulty': Tag(INT, 2), 'commandsEnabled': Tag(BYTE, 0),
            'LastPlayed': Tag(LONG, played), 'RandomSeed': Tag(LONG, 42)}
    return minecraft.build_level_dat(10, root)

JPEG = b'\xff\xd8\xff' + b'x' * 100
UNKNOWN = 'EMBEDDED_' + 'f' * 40  # synthetic hash-unknown atom

def embedded_world():
    """Synthetic copy of Professor's live container shape."""
    logical = {
        'level.dat': level(),
        'level.dat_old': level('Old', played=1764000000),
        'levelname.txt': b'Embedded World',
        'world_icon.jpeg': JPEG,
        'world_resource_packs.json': b'[]',
        'db/CURRENT': b'MANIFEST-000002\n',
        'db/MANIFEST-000002': b'manifest-bytes',
        'db/000003.log': b'log-bytes',
    }
    raw = {app.embedded_atom_name(k): v for k, v in logical.items()}
    raw[UNKNOWN] = b'opaque-bytes'
    return logical, raw

def manifest_of(raw):
    return {'atoms': [{'name': n, 'atom': str(uuid.uuid4()) + ',binary',
                       'size': len(d)} for n, d in raw.items()]}

class HashMappingTests(unittest.TestCase):
    def test_live_atoms_from_professor_account(self):
        # Exact atoms from the 2026-12-10 screenshot error.
        live = {
            'EMBEDDED_1024012d4dc1a7c0b207124d143c29572f5e0a71': 'world_resource_packs.json',
            'EMBEDDED_30561ffeb8848f53eeafe1bb7f040ea08bf35571': 'db/000003.log',
            'EMBEDDED_3f41f7b2318310f7ae41f303af422d3831370693': 'level.dat_old',
            'EMBEDDED_4731cac5e1cc65343aa0747ff8d4874bc9fbe320': 'world_icon.jpeg',
            'EMBEDDED_a039cf32647b71b8db523c453e85043a9a12cc6b': 'db/CURRENT',
            'EMBEDDED_dcbadafa7c82b720c3175d845c7e94a3e03fbb28': 'level.dat',
            'EMBEDDED_e95f37f4f170c4e590f41d3282e0af4d7ae9a5e0': 'levelname.txt',
            'EMBEDDED_da963118880e928c7e0639e44023bf7f4287862b': 'db/MANIFEST-000002',
            # Screenshot OCR dropped one '2' from this 40-char hash.
            'EMBEDDED_21c15ae032dc1c6c9df5f2c7931bb8ad9a72246d': 'world_behavior_packs.json',
        }
        for atom, logical in live.items():
            self.assertEqual(app.embedded_atom_name(logical), atom)
            self.assertEqual(app.logical_name_for_atom(atom), logical)
        # A hash outside the dictionary stays opaque.
        self.assertIsNone(app.logical_name_for_atom(UNKNOWN))

    def test_decode_embedded_world(self):
        logical, raw = embedded_world()
        files, atom_names, embedded, unknown = app.decode_atom_files(raw)
        self.assertTrue(embedded)
        self.assertEqual(unknown, [UNKNOWN])
        for k, v in logical.items():
            self.assertEqual(files[k], v)
            self.assertEqual(atom_names[k], app.embedded_atom_name(k))
        self.assertEqual(files[UNKNOWN], b'opaque-bytes')
        # Editor summary works on the decoded level.dat.
        s = minecraft.world_summary(files['level.dat'])
        self.assertEqual((s['levelName'], s['gameMode']),
                         ('Embedded World', 'Survival'))

    def test_find_level_and_preview_atoms_embedded(self):
        _logical, raw = embedded_world()
        m = manifest_of(raw)
        self.assertEqual(app.find_level_atom(m)['name'],
                         app.embedded_atom_name('level.dat'))
        self.assertEqual(app.find_preview_atom(m)['name'],
                         app.embedded_atom_name('world_icon.jpeg'))

    def test_content_scan_unknown_hash_level_dat(self):
        # level.dat under a hash we cannot name, level.dat_old known:
        # content scan must pick the live one, not the old copy.
        raw = {'EMBEDDED_' + 'a' * 40: level('Scanned', 1),
               app.embedded_atom_name('level.dat_old'): level('Old', 0, 1),
               'EMBEDDED_' + 'b' * 40: JPEG,
               'EMBEDDED_' + 'c' * 40: b'MANIFEST-000007\n'}
        files, atom_names, _e, unknown = app.decode_atom_files(raw)
        self.assertEqual(minecraft.world_summary(files['level.dat'])['levelName'],
                         'Scanned')
        self.assertEqual(atom_names['level.dat'], 'EMBEDDED_' + 'a' * 40)
        self.assertIn('world_icon.jpeg', files)
        self.assertIn('db/CURRENT', files)
        self.assertEqual(unknown, [])
        m = manifest_of(raw)
        self.assertEqual(app.find_level_atom(m, raw)['name'],
                         'EMBEDDED_' + 'a' * 40)

    def test_two_unknown_level_like_newest_wins(self):
        raw = {'EMBEDDED_' + 'a' * 40: level('Older', 0, 100),
               'EMBEDDED_' + 'b' * 40: level('Newer', 0, 200)}
        files, _an, _e, unknown = app.decode_atom_files(raw)
        self.assertEqual(minecraft.world_summary(files['level.dat'])['levelName'],
                         'Newer')
        self.assertEqual(unknown, ['EMBEDDED_' + 'a' * 40])
        self.assertIn('EMBEDDED_' + 'a' * 40, files)  # preserved opaque

    def test_literal_layout_unchanged(self):
        raw = {'level.dat': level(), 'db/000001.log': b'x'}
        files, atom_names, embedded, unknown = app.decode_atom_files(raw)
        self.assertFalse(embedded)
        self.assertEqual(set(files), set(raw))
        self.assertEqual(app.encode_atom_name('level.dat', atom_names, embedded),
                         'level.dat')
        self.assertEqual(app.encode_atom_name('new.txt', {}, True),
                         app.embedded_atom_name('new.txt'))

class ListMetaEmbeddedTests(unittest.TestCase):
    def _storage(self, raw):
        m = manifest_of(raw)
        by_atom = {a['atom']: raw[a['name']] for a in m['atoms']}
        class Fake:
            def manifest(self, name): return {'atoms': [dict(a) for a in m['atoms']]}, None
            def download(self, atom): return by_atom[atom]
        return Fake()

    def test_meta_from_embedded_atoms(self):
        _logical, raw = embedded_world()
        old = app.SESSION.get('previews')
        try:
            app.SESSION['previews'] = {}
            meta = app.fetch_world_meta(self._storage(raw), 'w,savedgame')
            self.assertTrue(meta['metaKnown'])
            self.assertEqual(meta['gameMode'], 'Survival')
            self.assertEqual(meta['levelName'], 'Embedded World')
            self.assertTrue(meta['preview'])
        finally:
            app.SESSION['previews'] = old or {}

    def test_meta_content_scan_when_hash_unknown(self):
        raw = {'EMBEDDED_' + 'a' * 40: level('Scanned', 1),
               'EMBEDDED_' + 'b' * 40: JPEG,
               app.embedded_atom_name('db/000005.ldb'): b'z' * 999999}
        old = app.SESSION.get('previews')
        try:
            app.SESSION['previews'] = {}
            meta = app.fetch_world_meta(self._storage(raw), 'w,savedgame')
            self.assertTrue(meta['metaKnown'])
            self.assertEqual(meta['gameMode'], 'Creative')
            self.assertTrue(meta['preview'])
        finally:
            app.SESSION['previews'] = old or {}

class SendImportEmbeddedTests(unittest.TestCase):
    def _run_send(self, pending):
        logical, raw = embedded_world()
        files, atom_names, embedded, unknown = app.decode_atom_files(raw)
        manifest = manifest_of(raw)
        # 1.0.33: the cloud already holds the downloaded atoms; an
        # unchanged one keeps its reference instead of re-uploading.
        uploaded = {a['atom'].split(',')[0]: raw[a['name']] for a in manifest['atoms']}
        state = {'manifest': manifest}
        class Resp: headers = {'etag': 'e1'}
        class FakeStorage:
            class identity:
                @staticmethod
                def validate(): pass
            def acquire_lock(self): pass
            def release_lock(self, uploaded=False): pass
            def manifest(self, name): return state['manifest'], Resp()
            def upload_atom(self, atom, data, progress): uploaded[atom] = data
            def update(self, container, intended, etag):
                state['manifest'] = {'atoms': [
                    {'name': a['name'], 'atom': a['atom'],
                     'size': len(uploaded[a['atom'].split(',')[0]])}
                    for a in intended['atoms']]}
                state['intended'] = intended
            def download(self, atom): return uploaded[atom.split(',')[0]]
        saved = {k: app.SESSION.get(k) for k in
                 ('storage', 'manifest', 'pending_files', 'container',
                  'etag', 'container_record', 'files', 'atom_names',
                  'embedded', 'unknown_atoms', 'pending_import')}
        saved_backup = app.STATE.get('backup')
        try:
            app.SESSION.update(storage=FakeStorage(), manifest=manifest,
                               pending_files=pending, container='w,savedgame',
                               etag='e1', container_record={'fileName': 'w,savedgame'},
                               files=files, atom_names=atom_names,
                               embedded=embedded, unknown_atoms=unknown,
                               pending_import=False)
            app.STATE['backup'] = '/tmp/backup'
            result = app.send_import(True)
            return result, state, uploaded, raw
        finally:
            app.SESSION.update(saved)
            app.STATE['backup'] = saved_backup

    def test_send_preserves_atom_name_set(self):
        logical, raw = embedded_world()
        files, _an, _e, _u = app.decode_atom_files(raw)
        pending = dict(files)
        edited, _c = minecraft.apply_quick_options(
            pending['level.dat'], {'difficulty': 'peaceful'})
        pending['level.dat'] = edited
        result, state, uploaded, raw = self._run_send(pending)
        self.assertTrue(result['verified'])
        sent_names = {a['name'] for a in state['intended']['atoms']}
        self.assertEqual(sent_names, set(raw))  # same atom set, EMBEDDED names
        by_name = {a['name']: uploaded[a['atom'].split(',')[0]]
                   for a in state['intended']['atoms']}
        # 1.0.25: an embedded container's logical files go back in
        # the Xbox atom wrapper (this synthetic fixture starts raw;
        # a real downloaded atom is already wrapped and idempotent).
        self.assertEqual(by_name[app.embedded_atom_name('level.dat')],
                         minecraft.wrap_xbox_atom('level.dat', edited))
        self.assertEqual(by_name[UNKNOWN], b'opaque-bytes')

    def test_changed_opaque_atom_refused(self):
        _logical, raw = embedded_world()
        files, _an, _e, _u = app.decode_atom_files(raw)
        pending = dict(files)
        pending[UNKNOWN] = b'tampered'
        with self.assertRaises(Exception) as cm:
            self._run_send(pending)
        self.assertIn('unrecognised', str(cm.exception))

    def test_new_file_gets_embedded_name(self):
        _logical, raw = embedded_world()
        files, _an, _e, _u = app.decode_atom_files(raw)
        pending = dict(files)
        pending['world_behavior_packs.json'] = b'[]'
        result, state, _up, _raw = self._run_send(pending)
        self.assertTrue(result['verified'])
        sent_names = {a['name'] for a in state['intended']['atoms']}
        self.assertIn(app.embedded_atom_name('world_behavior_packs.json'),
                      sent_names)

class VersionTests(unittest.TestCase):
    def test_version_1012(self):
        self.assertEqual(app.VERSION, '1.0.43')
        html = (Path(__file__).resolve().parent.parent / 'ui/index.html').read_text(encoding='utf-8')
        self.assertIn('v1.0.43', html)

if __name__ == '__main__':
    unittest.main()
