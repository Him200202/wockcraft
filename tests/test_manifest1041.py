"""1.0.41: 'Pack manifest.json is not valid JSON' at Send. Professor's
exact Arsenal file is strict-valid (simulated locally, never
committed), and that message only ever came from parsing the uploaded
archive -- history/diagnostic in-world manifests were already
unwrapped and skipped on failure. Creator JSON Minecraft tolerates
(comments, trailing commas, BOM/UTF-16) now parses and is normalised;
genuinely broken JSON names the file and line. Synthetic only."""
import io,json,os,sys,unittest,zipfile
os.environ.setdefault('WOCKCRAFT_TOKEN','test-token-123')
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'engine'))
from engine import app,minecraft,moblab
from engine.minecraft import Tag,INT,LONG,STRING
HTML=(ROOT/'ui'/'index.html').read_text(encoding='utf-8')
BP,RP='11111111-2222-4333-8444-555555555555','22222222-3333-4444-8555-666666666666'
def world(extra=None):
 f={'level.dat':minecraft.build_level_dat(10,{'LevelName':Tag(STRING,'S'),'GameType':Tag(INT,0),'RandomSeed':Tag(LONG,1)}),
 'db/CURRENT':b'x\n','world_behavior_packs.json':b'[]','world_resource_packs.json':b'[]'}
 f.update(extra or {});return f
def manifest(uid=BP,kind='data',name='Guns'):
 return {'format_version':2,'header':{'name':name,'uuid':uid,'version':[2,0,2],'min_engine_version':[1,21,0]},
 'modules':[{'type':kind,'uuid':'aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee','version':[2,0,2]}]}
def zipped(entries):
 b=io.BytesIO()
 with zipfile.ZipFile(b,'w') as z:
  for n,d in entries.items(): z.writestr(n,d)
 return b.getvalue()
def addon(bp=None,rp=None,extra=None):
 e={'BP/manifest.json':bp if bp is not None else json.dumps(manifest()),
    'BP/items/ak.json':'{}',
    'RP/manifest.json':rp if rp is not None else json.dumps(manifest(RP,'resources','Guns Tex')),
    'RP/textures/ak.png':b'png'}
 e.update(extra or {});return zipped(e)
class T(unittest.TestCase):
 def test_comments_trailing_bom_utf16_control(self):
  bp='// guns\n'+json.dumps(manifest())[:-1]+', /* x */}'
  rp=b'\xff\xfe'+json.dumps(manifest(RP,'resources','Tex // not a comment')).encode('utf-16-le')
  packs=moblab.read_pack(addon(bp,rp),'Guns.mcaddon')
  self.assertEqual([p['kind'] for p in packs],['behavior','resource'])
  self.assertEqual(packs[1]['name'],'Tex // not a comment')  # strings untouched
  for p in packs:  # sent strict, repair reported
   json.loads(p['files']['manifest.json'].decode('utf-8'))
   self.assertTrue(any('normalised to strict JSON' in r for r in p['repairs']))
  obj,rep=moblab._bedrock_json(b'{"a":"x\ny",}')
  self.assertEqual(obj,{'a':'x\ny'});self.assertTrue(rep)
  self.assertFalse(moblab._bedrock_json(b'{"a":1}')[1])    # strict untouched
 def test_inner_manifest_is_pack_file(self):
  packs=moblab.read_pack(addon(extra={'BP/dialogue/manifest.json':'{not json',
                                      'BP/dialogue/x.json':'{}'}))
  self.assertEqual(len(packs),2)
  self.assertIn('dialogue/manifest.json',packs[0]['files'])
 def test_broken_names_file_pack_and_line(self):
  with self.assertRaises(minecraft.MinecraftError) as cm:
   moblab.read_pack(addon(bp='{\n "header": oops\n}'),'My Guns.mcaddon')
  msg=str(cm.exception)
  for x in ('My Guns.mcaddon','BP/manifest.json','line 2','Nothing was uploaded'):
   self.assertIn(x,msg)
  nested=zipped({'inner.mcpack':addon(bp='{bad')})
  with self.assertRaises(minecraft.MinecraftError) as cm:
   moblab.read_pack(nested,'Outer.zip')
  self.assertIn('Outer.zip > inner.mcpack',str(cm.exception))
 def test_downloaded_rp_only_wrapped_world_then_full_addon(self):
  # Professor's shape: RP in cloud, every file still Xbox-wrapped,
  # no history. Download decode, then attach the full .mcaddon.
  files,_=moblab.attach_packs(world(),moblab.read_pack(addon()))
  files={k:v for k,v in files.items() if 'history' not in k and not k.startswith('behavior_packs/')}
  files['world_behavior_packs.json']=b'[]'
  raw={app.embedded_atom_name(k):minecraft.wrap_xbox_atom(k,v) for k,v in files.items()}
  decoded,names,embedded,unknown=app.decode_atom_files(raw)
  self.assertTrue(embedded)
  self.assertEqual(len(moblab.list_attached_packs(decoded)),1)
  self.assertIn('world_resource_pack_history.json',moblab.ensure_pack_histories(decoded))
  new,changes=moblab.attach_packs(decoded,moblab.read_pack(addon(),'Guns.mcaddon'))
  self.assertEqual(len(moblab.list_attached_packs(new)),2)   # both halves
  self.assertIn('world_behavior_pack_history.json',new)
  self.assertIn('world_resource_pack_history.json',new)
 def test_history_and_bindings_never_block(self):
  w=world({'world_behavior_pack_history.json':b'{nope'})
  files,c=moblab.attach_packs(w,moblab.read_pack(addon()))
  self.assertEqual(files['world_behavior_pack_history.json'],b'{nope')  # untouched
  self.assertTrue(any('left exactly as it was' in x for x in c))
  self.assertEqual(len(moblab.list_attached_packs(files)),2)
  files['world_behavior_packs.json']=b'{broken'
  moblab.ensure_pack_histories(files)   # no raise
  moblab.pack_usage_notes(files)        # no raise
  self.assertIn('history backfill skipped',(ROOT/'engine/app.py').read_text(encoding='utf-8'))
 def test_ui_sends_pack_name_and_version(self):
  self.assertIn('{name:f.name,data:',HTML)  # 1.0.42 queue sends the name
  self.assertEqual(app.VERSION,'1.0.47');self.assertIn('v1.0.47',HTML)
  self.assertIn('## 1.0.41 additions',(ROOT/'README.md').read_text(encoding='utf-8'))
  for p in ['desktop/WockcraftShell/Program.cs','desktop/WockcraftShell/WockcraftShell.csproj','.github/workflows/build-windows-exe.yml']:
   self.assertIn('1.0.47',(ROOT/p).read_text(encoding='utf-8'))
if __name__=='__main__': unittest.main()
