"""1.0.38: proven pack-history schema on attach/removal, version
honesty, and a backup that shows a real x/y count instead of looking
stuck. Synthetic packs only; Professor's Arsenal file is simulated
locally read-only and never committed."""
import hashlib, io, json, os, struct, sys, tempfile, threading, time, unittest, uuid, zipfile
os.environ.setdefault('WOCKCRAFT_TOKEN', 'test-token-123')
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app, minecraft, moblab
from engine.minecraft import Tag, INT, LONG, STRING
from engine.xbox_cloud import backup as cloud_backup
from engine.xbox_cloud.common import ToolError
from engine.xbox_cloud.errors import CodedError
HTML = (ROOT / 'ui' / 'index.html').read_text(encoding='utf-8')
BP, RP = '11111111-2222-4333-8444-555555555555', '22222222-3333-4444-8555-666666666666'
BH, RH = 'world_behavior_pack_history.json', 'world_resource_pack_history.json'

def world(base='1.21.50', extra=None):
    root = {'LevelName': Tag(STRING, 'Survival'), 'GameType': Tag(INT, 0),
            'RandomSeed': Tag(LONG, 1)}
    if base: root['baseGameVersion'] = Tag(STRING, base)
    f = {'level.dat': minecraft.build_level_dat(10, root), 'db/CURRENT': b'x\n',
         'world_behavior_packs.json': b'[]', 'world_resource_packs.json': b'[]'}
    f.update(extra or {}); return f

def pack(uid=BP, kind='data', name='Guns', version=(2,0,2), mev=(1,26,40),
         deps=None, lang=None, module='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee'):
    h = {'name': name, 'uuid': uid, 'version': list(version)}
    if mev: h['min_engine_version'] = list(mev)
    m = {'format_version': 2, 'header': h,
         'modules': [{'type': kind, 'uuid': module, 'version': list(version)}]}
    if deps: m['dependencies'] = deps
    b = io.BytesIO()
    with zipfile.ZipFile(b, 'w') as z:
        z.writestr('P/manifest.json', json.dumps(m))
        z.writestr('P/items/gun.json', '{}')
        if lang is not None: z.writestr('P/texts/en_US.lang', lang)
    return b.getvalue()

def hist(files, name=BH): return json.loads(files[name])

class HistoryTests(unittest.TestCase):
    def test_literal_names_both_files_exact_schema(self):
        files, c = moblab.attach_packs(world(), moblab.read_pack(pack())
            + moblab.read_pack(pack(RP, 'resources', 'Guns Tex', (2,0,2),
                                    (1,21,100), module='bbbbbbbb-cccc-4ddd-8eee-ffffffffffff')))
        self.assertEqual(hist(files), {'packs': [
            {'can_be_redownloaded': False, 'name': 'Guns', 'uuid': BP, 'version': [2,0,2]}]})
        self.assertEqual(hist(files, RH)['packs'][0]['name'], 'Guns Tex')
        self.assertEqual(hist(files, RH)['packs'][0]['uuid'], RP)
        # uuid/version agree with the bindings; no unproven files
        self.assertEqual(json.loads(files['world_behavior_packs.json']),
                         [{'pack_id': BP, 'version': [2,0,2]}])
        self.assertNotIn('valid_known_packs.json', files)
        self.assertNotIn('world_known_packs.json', files)
        self.assertIn('not proven Xbox requires it', '\n'.join(c))

    def test_pack_name_lang_and_unresolved(self):
        files, _ = moblab.attach_packs(world(), moblab.read_pack(pack(
            name='pack.name', lang='pack.description=x\npack.name=Real Guns Pack\n')))
        self.assertEqual(hist(files)['packs'][0]['name'], {'en_US': 'Real Guns Pack'})
        files, _ = moblab.attach_packs(world(), moblab.read_pack(pack(name='pack.name')))
        self.assertEqual(hist(files)['packs'][0]['name'], 'pack.name')  # never invented

    def test_existing_preserved_and_upserted(self):
        unknown = {'can_be_redownloaded': True, 'name': {'en_US': 'Store'},
                   'uuid': '99999999-8888-4777-8666-555555555555',
                   'version': [1,0,0], 'future_field': {'x': 1}}
        old = {'packs': [unknown, {'can_be_redownloaded': True, 'name': 'Old',
                'uuid': BP, 'version': [1,0,0], 'kept': 'yes'}], 'top': 7}
        w = world(extra={BH: minecraft.wrap_xbox_atom(BH, json.dumps(old).encode())})
        files, _ = moblab.attach_packs(w, moblab.read_pack(pack()))
        got = hist(files)
        self.assertEqual(got['top'], 7); self.assertEqual(got['packs'][0], unknown)
        self.assertEqual(len(got['packs']), 2)          # upsert, not duplicate
        e = got['packs'][1]
        self.assertEqual((e['name'], e['version'], e['can_be_redownloaded'], e['kept']),
                         ('Guns', [2,0,2], False, 'yes'))

    def test_unparseable_history_never_blocks(self):
        # 1.0.41 supersedes the 1.0.38 refusal: preserved untouched
        for bad in (b'{nope', b'[]', b'{"packs": {}}'):
            w = world(extra={BH: bad})
            files, c = moblab.attach_packs(w, moblab.read_pack(pack()))
            self.assertEqual(files[BH], bad)
            self.assertTrue(any('left exactly as it was' in x for x in c))

    def test_removal_and_empty_deleted(self):
        files, _ = moblab.attach_packs(world(), moblab.read_pack(pack()))
        new, _ = moblab.remove_pack(files, 'behavior', BP)
        self.assertNotIn(BH, new)                        # Mojang writer
        self.assertEqual(json.loads(new['world_behavior_packs.json']), [])
        keep = {'packs': [hist(files)['packs'][0],
                {'can_be_redownloaded': False, 'name': 'Other',
                 'uuid': RP, 'version': [1,0,0]}]}
        files[BH] = json.dumps(keep).encode()
        new, _ = moblab.remove_pack(files, 'behavior', BP)
        self.assertEqual([e['uuid'] for e in hist(new)['packs']], [RP])
        files[BH] = b'{bad'   # 1.0.41: untouched, removal still works
        new, _ = moblab.remove_pack(files, 'behavior', BP)
        self.assertEqual(new[BH], b'{bad')

    def test_custom_painting_goes_through_history(self):
        png = (b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR'
               + struct.pack('>II', 16, 16) + b'\x08\x02\x00\x00\x00' + b'\x00' * 8)
        files, _ = moblab.attach_custom_painting(world(), 'meditative', png)
        e = hist(files, RH)['packs'][0]
        self.assertEqual(e['name'], 'Wockcraft painting: meditative')
        self.assertFalse(e['can_be_redownloaded']); self.assertEqual(e['version'], [1,0,0])

    def test_version_warning_honest_and_unblocked(self):
        deps = [{'module_name': '@minecraft/server', 'version': '2.8.0'},
                {'module_name': '@minecraft/server-ui', 'version': '2.1.0'}]
        files, c = moblab.attach_packs(world('1.21.50'),
                                       moblab.read_pack(pack(deps=deps)))
        text = '\n'.join(c)
        for x in ('min_engine_version 1.26.40', '@minecraft/server 2.8.0',
                  '@minecraft/server-ui 2.1.0', 'baseGameVersion 1.21.50',
                  'requires a newer Minecraft', 'may lag the console',
                  'not blocked', 'incompatibility is not proven'):
            self.assertIn(x, text)
        self.assertIn(BH, files)                         # warned, still attached
        _f, c = moblab.attach_packs(world('1.26.40'), moblab.read_pack(pack()))
        self.assertNotIn('requires a newer', '\n'.join(c))
        _f, c = moblab.attach_packs(world(None), moblab.read_pack(pack()))
        self.assertIn('baseGameVersion absent', '\n'.join(c))

    def test_history_atom_wrapper_changed_and_diagnostic_readback(self):
        base = world()
        _w, baseline, _n = app.prepare_xbox_world_files(base, ensure_levelname=False)
        manifest = {'atoms': [{'name': n, 'atom': str(uuid.uuid4()) + ',binary',
                               'size': len(v)} for n, v in baseline.items()]}
        files, _ = moblab.attach_packs(base, moblab.read_pack(pack()))
        wrapped, encoded, names = app.prepare_xbox_world_files(files, ensure_levelname=False)
        self.assertEqual(names[BH], 'EMBEDDED_' + hashlib.sha1(BH.encode()).hexdigest())
        path, payload = minecraft.unwrap_xbox_atom(encoded[names[BH]])
        self.assertEqual(path, BH); self.assertEqual(json.loads(payload), hist(files))
        class Up:
            def __init__(s): s.sent = []
            def upload_atom(s, atom, data, progress, **k): s.sent.append(atom)
        _i, changed = app._upload_import_atoms(Up(), encoded, baseline=baseline,
                                               manifest=manifest)
        self.assertIn(names[BH], changed)                # normal changed-atom send
        self.assertNotIn(names['level.dat'], changed)
        returned = {'atoms': [{'name': n, 'atom': str(uuid.uuid4()) + ',binary'}
                              for n in encoded]}
        d = app._pack_send_diagnostic(wrapped, encoded, names, returned)
        self.assertEqual(d['historyFiles'], [BH])
        self.assertIn('1.26.40', d['text']); self.assertIn('baseGameVersion 1.21.50', d['text'])
        # Local history, cloud without it: reported from the read-back
        gone = {'atoms': [a for a in returned['atoms'] if a['name'] != names[BH]]}
        d = app._pack_send_diagnostic(wrapped, encoded, names, gone)
        self.assertEqual(d['historyFiles'], [])
        self.assertIn('history absent from cloud manifest', d['text'])

    def test_downloaded_pack_report(self):
        files, _ = moblab.attach_packs(world(), moblab.read_pack(pack()))
        manifest = {'atoms': [{'name': app.embedded_atom_name(n),
                               'atom': str(uuid.uuid4()) + ',binary'} for n in files]}
        r = app._downloaded_pack_report(files, manifest, ['EMBEDDED_' + '0' * 40])
        self.assertEqual((r['behaviorPackAtoms'], r['resourcePackAtoms'],
                          r['boundPacks'], r['historyFiles'], r['opaqueAtoms']),
                         (2, 0, 1, [BH], 1))
        self.assertIn('2 behavior_packs + 0 resource_packs atoms', r['text'])
        self.assertIn('sel.packReport', HTML)

class _Resp:
    def __init__(s, obj): s.content = json.dumps(obj).encode(); s.headers = {'etag': 'e1'}

class BackupStorage:
    """Many-atom container; downloads track concurrency (the real
    path serialises on the broker pipe, so backup must not fan out)."""
    def __init__(s, n=60, fail_at=None):
        s.target = {'title_id': '1'}; s.fail_at = fail_at; s.calls = 0
        s.live = s.peak = 0; s.lock = threading.Lock()
        s.identity = type('I', (), {'xuid': '42'})()
        s.http = type('H', (), {'audit': type('A', (), {'environment': 'test'})()})()
        s.blobs = {}
        atoms = []
        for i in range(n):
            uid = str(uuid.uuid4()); s.blobs[uid] = b'atom-%d' % i
            atoms.append({'name': 'EMBEDDED_%040d' % i, 'atom': uid + ',binary'})
        s.manifest_obj = {'atoms': atoms}
    def list_containers(s):
        return [{'fileName': 'WORLDx,savedgame'}], []
    def manifest(s, name): return json.loads(json.dumps(s.manifest_obj)), _Resp(s.manifest_obj)
    def download(s, atom):
        with s.lock:
            s.calls += 1; s.live += 1; s.peak = max(s.peak, s.live); call = s.calls
        time.sleep(0.001)
        with s.lock: s.live -= 1
        if s.fail_at == call:
            raise CodedError('xbox_broker_timeout',
                             'The Xbox app did not answer one cloud request in 75 s; '
                             'the request was stopped instead of waiting forever.')
        return s.blobs[atom.split(',')[0]]

class BackupTests(unittest.TestCase):
    def test_many_atoms_progress_serial_and_verified(self):
        seen = []
        with tempfile.TemporaryDirectory() as d:
            st = BackupStorage(60)
            out = Path(d) / 'b'
            result = cloud_backup.backup(st, out, only=['WORLDx,savedgame'],
                                         progress=lambda a, b: seen.append((a, b)))
            self.assertEqual(seen[0], (0, 60)); self.assertEqual(seen[-1], (60, 60))
            self.assertEqual(len(seen), 61)
            self.assertEqual(st.peak, 1)   # one broker pipe: never fanned out
            self.assertEqual(len(result['containers'][0]['atoms']), 60)
            cloud_backup.verify(out)
        src = (ROOT / 'engine/app.py').read_text(encoding='utf-8')
        self.assertIn("'Downloading world… %d of %d files'", src)

    def test_timeout_plain_error_names_file(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ToolError) as cm:
                cloud_backup.backup(BackupStorage(60, fail_at=3), Path(d) / 'b',
                                    only=['WORLDx,savedgame'])
        plain = app.plain_error(cm.exception)
        self.assertIn('did not answer', plain)
        self.assertIn('backing up file 3 of 60', plain)
        self.assertIn('nothing was uploaded', plain)

    def test_version(self):
        self.assertEqual(app.VERSION, '1.0.54'); self.assertIn('v1.0.54', HTML)
        self.assertIn('## 1.0.38 additions', (ROOT / 'README.md').read_text(encoding='utf-8'))
        for p in ('desktop/WockcraftShell/Program.cs',
                  'desktop/WockcraftShell/WockcraftShell.csproj',
                  '.github/workflows/build-windows-exe.yml'):
            self.assertIn('1.0.54', (ROOT / p).read_text(encoding='utf-8'))

if __name__ == '__main__':
    unittest.main()
