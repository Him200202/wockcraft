"""1.0.35: invisible addon audit + post-send pack diagnostic.
Synthetic packs only; Professor's Arsenal file was tested locally and
is never committed or redistributed."""
import io, json, os, sys, unittest, uuid, zipfile
os.environ.setdefault('WOCKCRAFT_TOKEN', 'test-token-123')
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app, minecraft, moblab
from engine.minecraft import Tag, INT, LONG, STRING
HTML = (ROOT / 'ui' / 'index.html').read_text(encoding='utf-8')
BP = '11111111-2222-4333-8444-555555555555'

def world():
    root = {'LevelName': Tag(STRING, 'Survival'), 'GameType': Tag(INT, 0),
            'RandomSeed': Tag(LONG, 1)}
    return {'level.dat': minecraft.build_level_dat(10, root), 'db/CURRENT': b'x\n',
            'world_behavior_packs.json': b'[]', 'world_resource_packs.json': b'[]'}

def pack(uid=BP, module='aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee', scope=None, mev=(1,26,40)):
    h = {'name': 'Guns', 'uuid': uid, 'version': [2,0,2]}
    if mev: h['min_engine_version'] = list(mev)
    if scope: h['pack_scope'] = scope
    m = {'format_version': 2, 'header': h, 'modules': [
        {'type':'data','uuid':module,'version':[2,0,2]}]}
    b = io.BytesIO()
    with zipfile.ZipFile(b,'w') as z:
        z.writestr('BP/manifest.json', json.dumps(m))
        z.writestr('BP/items/gun.json','{}')
    return b.getvalue()

class Tests(unittest.TestCase):
    def test_exact_binding_atoms_and_diagnostic(self):
        files, changes = moblab.attach_packs(world(), moblab.read_pack(pack()))
        self.assertEqual(json.loads(files['world_behavior_packs.json']),
                         [{'pack_id': BP, 'version': [2,0,2]}])  # exact spelling
        key = next(n for n in files if n.endswith('/manifest.json'))
        self.assertEqual(len(key.split('/')[1]), 10)
        wrapped, encoded, names = app.prepare_xbox_world_files(files, ensure_levelname=False)
        for n in files:
            self.assertEqual(names[n], app.embedded_atom_name(n))
            self.assertEqual(minecraft.unwrap_xbox_atom(encoded[names[n]])[0], n)
        returned = {'atoms': [{'name': n, 'atom': str(uuid.uuid4())+',binary', 'size': len(v)}
                              for n, v in encoded.items()]}
        d = app._pack_send_diagnostic(wrapped, encoded, names, returned)
        self.assertIn('2 of 2 pack atoms', d['text'])
        self.assertIn('history world_behavior_pack_history.json', d['text'])  # 1.0.41: written + read back
        self.assertTrue(all(x['inCloudManifest'] for x in d['packAtoms']))
        self.assertIn(key, [x['path'] for x in d['packAtoms']])
        self.assertEqual(len(d['packs']), 1)
    def test_manifest_faults_and_warnings(self):
        with self.assertRaises(minecraft.MinecraftError):
            moblab.read_pack(pack(module=BP.lower()))
        _f, c = moblab.attach_packs(world(), moblab.read_pack(pack(scope='global', mev=None)))
        self.assertIn('pack_scope is global', '\n'.join(c))
        self.assertIn('no min_engine_version', '\n'.join(c))
    def test_known_paths_ui_version(self):
        for n in ('world_behavior_pack_history.json','world_resource_pack_history.json',
                  'CLOUD_TIMESTAMP','CLOUD_WORLD_SAVE'):
            self.assertEqual(app.logical_name_for_atom(app.embedded_atom_name(n)), n)
        self.assertIn('packDiagnostic', HTML); self.assertIn('inCloudManifest', HTML)
        self.assertEqual(app.VERSION, '1.0.47'); self.assertIn('v1.0.47', HTML)
        self.assertIn('## 1.0.35 additions', (ROOT/'README.md').read_text(encoding='utf-8'))
        self.assertEqual(HTML.count('>Send to Xbox</button>'), 1)

if __name__ == '__main__':
    unittest.main()
