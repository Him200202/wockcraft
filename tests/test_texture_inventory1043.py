"""1.0.43: subpack flatten (CBS shape), extra-closer JSON repair,
combined pack+player chaining, full survival presets."""
import json,os,sys,unittest,io,zipfile
os.environ.setdefault('WOCKCRAFT_TOKEN','test-token-123')
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent; sys.path.insert(0,str(ROOT)); sys.path.insert(0,str(ROOT/'engine'))
from engine import app,minecraft,moblab
from engine.minecraft import Tag,COMPOUND,INT,LONG,STRING,LIST
HTML=(ROOT/'ui/index.html').read_text(encoding='utf-8')
RP='8c4f2e91-7b63-4a10-9d25-6f81c3b2a740'
def world():
 root={'LevelName':Tag(STRING,'S'),'GameType':Tag(INT,0),'RandomSeed':Tag(LONG,1)}
 return {'level.dat':minecraft.build_level_dat(10,root),'db/CURRENT':b'x\n','levelname.txt':b'S','world_resource_packs.json':b'[]','world_behavior_packs.json':b'[]'}
def cbs():
 man={'format_version':2,'header':{'name':'Skies','uuid':RP,'version':[1,1,1],'min_engine_version':[1,21,0]},
  'modules':[{'type':'resources','uuid':'3a7d9c52-1e84-46b0-bf13-8d625a9e7041','version':[1,1,0]}],
  'subpacks':[{'folder_name':'cubec_clouds','name':'Cubec','memory_tier':1},{'folder_name':'soft_clouds','name':'Soft','memory_tier':4}]}
 b=io.BytesIO()
 with zipfile.ZipFile(b,'w') as z:
  pre='CBS v1.1.1_optimized.mcpack/'
  z.writestr(pre+'manifest.json',json.dumps(man)); z.writestr(pre+'biomes_client.json','{"biomes":{}}}}')
  z.writestr(pre+'textures/environment/clouds.png',b'root'); z.writestr(pre+'textures/environment/sun.png',b'sun')
  z.writestr(pre+'subpacks/cubec_clouds/textures/environment/clouds.png',b'cube')
  z.writestr(pre+'subpacks/cubec_clouds/textures/environment/overworld_cubemap/cubemap_0.png',b'c0')
  z.writestr(pre+'subpacks/soft_clouds/textures/environment/overworld_cubemap/cubemap_0.png',b's0')
 return b.getvalue()
class T(unittest.TestCase):
 def test_flatten_default_first_no_binding_repair(self):
  f,c=moblab.attach_packs(world(),moblab.read_pack(cbs(),'CBS.mcpack'))
  binds=json.loads(f['world_resource_packs.json']); self.assertEqual(binds,[{'pack_id':RP,'version':[1,1,1]}])
  self.assertFalse(any('/subpacks/' in n for n in f))
  d=[n for n in f if n.endswith('/manifest.json')][0].rsplit('/',1)[0]+'/'
  self.assertNotIn('subpacks',json.loads(f[d+'manifest.json']))
  self.assertEqual(f[d+'textures/environment/clouds.png'],b'cube')
  self.assertEqual(f[d+'textures/environment/overworld_cubemap/cubemap_0.png'],b'c0')
  self.assertEqual(json.loads(f[d+'biomes_client.json']),{'biomes':{}})
  self.assertIn(RP,f['world_resource_pack_history.json'].decode())
 def test_selected_soft(self):
  ps=moblab.read_pack(cbs()); ps[0]['subpack']='soft_clouds'
  f,_=moblab.attach_packs(world(),ps)
  self.assertIn(b's0',f.values()); self.assertNotIn(b'c0',f.values())
 def test_pending_pack_survives_player_preview_chain(self):
  # Server chaining: preview_edit on pending files (no native DLL needed
  # for level.dat-only; LevelDB branch uses same base) keeps pack.
  old=(dict(app.SESSION),dict(app.STATE))
  try:
   f,_=moblab.attach_packs(world(),moblab.read_pack(cbs()))
   app.SESSION.update(files=world(),level_data=world()['level.dat'],pending_files=f)
   app.set_pending_send('files','Import'); app.STATE.update(backup='/tmp/b')
   from unittest import mock
   def fake(files,edits,backup_confirmed=False,player_key=None):
    assert any('cubemap_0' in n for n in files)  # LevelDB sees pending pack
    return {'files':dict(files,**{'db/000001.ldb':b'new'}),'changes':['player'],'changed':True}
   with mock.patch.object(app.leveldb_player,'apply_player_edits',fake):
    app.preview_edit({'inventory_preset':'full_iron'})
   self.assertEqual(app.SESSION['pending_files']['db/000001.ldb'],b'new')
   self.assertTrue(any('cubemap_0' in n for n in app.SESSION['pending_files']))
   self.assertIn("hasUnsavedEdits()||!pendingSendLabel",HTML)
   self.assertNotIn("pendingKind!=='files'&&(hasUnsavedEdits",HTML)
  finally:
   app.SESSION.clear();app.SESSION.update(old[0]);app.STATE.clear();app.STATE.update(old[1])
 def test_full_presets(self):
  cat={e['id']:e for e in minecraft.item_catalog()}
  for name in minecraft.FULL_INVENTORY_PRESETS:
   p={'Inventory':Tag(LIST,(COMPOUND,[minecraft._item('minecraft:dirt',1,0)])),'Armor':Tag(LIST,(COMPOUND,[]))}
   minecraft.apply_inventory_preset({'Player':Tag(COMPOUND,p)},name)
   self.assertEqual([minecraft._item_slot(i) for i in p['Inventory'].value[1]],list(range(36)))
   self.assertTrue(all(minecraft._item_occupied(i) for i in p['Inventory'].value[1]))
   self.assertEqual(len(p['Armor'].value[1]),4); self.assertEqual(len(p['Offhand'].value[1]),1)
   for lst in ('Inventory','Armor','Offhand'):
    for i in p[lst].value[1]:
     iid=i.value['Name'].value.split(':',1)[1]; self.assertIn(iid,cat)
     self.assertLessEqual(i.value['Count'].value,cat[iid]['maxStack'])
  for x in ('full_starter','full_iron','full_diamond','full_netherite_max'): self.assertIn(x,HTML)
 def test_version(self):
  self.assertEqual(app.VERSION,'1.0.46'); self.assertIn('v1.0.46',HTML)
  self.assertIn('1.0.46',(ROOT/'desktop/WockcraftShell/Program.cs').read_text(encoding='utf-8'))
if __name__=='__main__': unittest.main()
