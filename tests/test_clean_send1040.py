"""1.0.41: proven in game, clean Send back, chosen pack never skipped,
history backfilled, file-proven usage notes. Synthetic only."""
import io,json,os,sys,unittest,uuid,zipfile
os.environ.setdefault('WOCKCRAFT_TOKEN','test-token-123')
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'engine'))
from engine import app,minecraft,moblab
from engine.minecraft import Tag,INT,LONG,STRING
HTML=(ROOT/'ui'/'index.html').read_text(encoding='utf-8')
BP,RP='11111111-2222-4333-8444-555555555555','22222222-3333-4444-8555-666666666666'
def world():
 return {'level.dat':minecraft.build_level_dat(10,{'LevelName':Tag(STRING,'S'),'GameType':Tag(INT,0),'RandomSeed':Tag(LONG,1)}),
 'db/CURRENT':b'x\n','world_behavior_packs.json':b'[]','world_resource_packs.json':b'[]'}
def addon():
 b=io.BytesIO()
 with zipfile.ZipFile(b,'w') as z:
  for folder,uid,kind,dep in [('BP',BP,'data',RP),('RP',RP,'resources',BP)]:
   z.writestr(folder+'/manifest.json',json.dumps({'format_version':2,'header':{'name':'Guns '+folder,'uuid':uid,'version':[2,0,2],'min_engine_version':[1,21,0]},'modules':[{'type':kind,'uuid':('aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee' if folder=='BP' else 'bbbbbbbb-cccc-4ddd-8eee-ffffffffffff'),'version':[2,0,2]}],'dependencies':[{'uuid':dep,'version':[2,0,2]}]}))
  z.writestr('BP/items/ak.json',json.dumps({'minecraft:item':{'description':{'identifier':'arsenal:ak47','menu_category':{'category':'equipment'}}}}))
  z.writestr('BP/recipes/ak.json',json.dumps({'minecraft:recipe_shaped':{'tags':['arsenal:gun_table'],'result':{'item':'arsenal:ak47'}}}))
  z.writestr('RP/textures/ak.png',b'png')
 return b.getvalue()
class T(unittest.TestCase):
 def test_both_halves_history_usage_summary(self):
  files,_=moblab.attach_packs(world(),moblab.read_pack(addon()))
  self.assertEqual(len(moblab.list_attached_packs(files)),2)
  wrapped,encoded,names=app.prepare_xbox_world_files(files)
  returned={'atoms':[{'name':n,'atom':str(uuid.uuid4())+',binary'} for n in encoded]}
  d=app._pack_send_diagnostic(wrapped,encoded,names,returned)
  self.assertIn('2 bound pack(s), 5 of 5 pack atoms',d['text'])
  self.assertEqual(len(d['historyFiles']),2); self.assertIn('5 of 5 files OK',d['summary'])
  self.assertIn('/give @s arsenal:ak47',d['usageNotes'][0])
  self.assertIn('craft them',d['usageNotes'][0]); self.assertIn('Creative',d['usageNotes'][0])
  self.assertEqual(d['warnings'],[])
 def test_history_backfilled_and_rp_only_warning(self):
  files,_=moblab.attach_packs(world(),moblab.read_pack(addon()))
  files={k:v for k,v in files.items() if 'history' not in k and not k.startswith('behavior_packs/')}
  files['world_behavior_packs.json']=b'[]'
  files=moblab.ensure_pack_histories(files)
  self.assertIn('world_resource_pack_history.json',files)
  notes,warnings=moblab.pack_usage_notes(files)
  self.assertTrue(any('Resource pack only' in w for w in warnings))
  self.assertTrue(any('needs another pack' in w for w in warnings))
 def test_ui_clean_and_pack_never_skipped(self):
  self.assertIn('<details id="packDetails" hidden><summary>Details</summary>',HTML)
  self.assertIn('send-actions',HTML); self.assertIn('margin: 1rem 0 1.25rem',HTML)
  self.assertIn("IMPORT_QUEUE.some(q=>q.kind!=='error')",HTML)  # 1.0.42 queue
  self.assertNotIn("pendingKind!=='files'&&IMPORT_QUEUE",HTML)
  self.assertEqual(HTML.count('>Send to Xbox</button>'),1)
 def test_version(self):
  self.assertEqual(app.VERSION,'1.0.46'); self.assertIn('v1.0.46',HTML)
  self.assertIn('## 1.0.40 additions',(ROOT/'README.md').read_text(encoding='utf-8'))
  for p in ['desktop/WockcraftShell/Program.cs','desktop/WockcraftShell/WockcraftShell.csproj','.github/workflows/build-windows-exe.yml']:
   self.assertIn('1.0.46',(ROOT/p).read_text(encoding='utf-8'))
if __name__=='__main__': unittest.main()
