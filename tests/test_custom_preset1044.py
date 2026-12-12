"""1.0.44: no giant item list; kits + custom slot preset."""
import json,os,sys,unittest,tempfile
os.environ.setdefault('WOCKCRAFT_TOKEN','test-token-123')
from pathlib import Path
from unittest import mock
ROOT=Path(__file__).resolve().parent.parent; sys.path.insert(0,str(ROOT)); sys.path.insert(0,str(ROOT/'engine'))
from engine import app,minecraft,leveldb_player
from engine.minecraft import Tag,COMPOUND,LIST
HTML=(ROOT/'ui/index.html').read_text(encoding='utf-8')
ADDON=[{'id':'arsenal:ak47','pack':'Arsenal'}]
def player():
 return {'Inventory':Tag(LIST,(COMPOUND,[minecraft._item('minecraft:dirt',1,0),minecraft._item('minecraft:cobblestone',2,5)])),
         'Armor':Tag(LIST,(COMPOUND,[])),'Offhand':Tag(LIST,(COMPOUND,[]))}
class T(unittest.TestCase):
 def test_no_giant_list_kits_kept(self):
  for x in ('itemGrid','itemSearch','itemCat','queueItem','hits.slice(0,240)'): self.assertNotIn(x,HTML)
  for x in ('Kit shortcuts','data-kit="starter_kit"','data-full-preset="full_netherite_max"',
            'customGrid','customGear','customHotbar','slice(0,24)','/api/custom-presets',
            'Give me items','Enchant + armor editor'): self.assertIn(x,HTML)
  self.assertIn("if(!q)return[]",HTML)  # nothing renders until typed
  self.assertEqual(HTML.count('>Send to Xbox</button>'),1)
 def test_custom_slots_vanilla_addon_untouched(self):
  p=player()
  minecraft.apply_inventory_items({'Player':Tag(COMPOUND,p)},[
   {'id':'arsenal:ak47','count':1,'slot':0},
   {'id':'minecraft:diamond','count':64,'slot':35},
   {'id':'netherite_helmet','count':1,'slot':'armor_helmet'},
   {'id':'shield','count':1,'slot':'offhand'}],addon_items=ADDON)
  inv={minecraft._item_slot(i):i.value['Name'].value for i in p['Inventory'].value[1]}
  self.assertEqual(inv,{0:'arsenal:ak47',5:'minecraft:cobblestone',35:'minecraft:diamond'})
  self.assertEqual(p['Armor'].value[1][0].value['Name'].value,'minecraft:netherite_helmet')
  self.assertEqual(p['Offhand'].value[1][0].value['Name'].value,'minecraft:shield')
 def test_refusals(self):
  for picks in ([{'id':'arsenal:ak47','count':1,'slot':0}],  # no pack declares it
                [{'id':'diamond','count':1,'slot':0},{'id':'cobblestone','count':1,'slot':0}],
                [{'id':'diamond','count':1,'slot':36}],
                [{'id':'diamond_sword','count':2,'slot':0}]):  # over max stack, explicit
   with self.assertRaises(minecraft.MinecraftError):
    minecraft.validate_inventory_picks(picks,explicit_only=True)
  with self.assertRaises(minecraft.MinecraftError):
   minecraft.validate_inventory_picks([{'id':'diamond','count':1,'slot':'auto'}],explicit_only=True)
 def test_saved_preset_roundtrip_and_leveldb_wiring(self):
  with tempfile.TemporaryDirectory() as d, mock.patch.object(app,'DATA',Path(d)), \
       mock.patch.object(app,'_need_files',lambda:{}), \
       mock.patch.object(app.packtools1042,'list_addon_items',lambda f:ADDON):
   j=app.save_custom_preset({'name':'Guns','slots':[{'id':'arsenal:ak47','count':1,'slot':0},{'id':'diamond','count':3,'slot':'offhand'}]})
   self.assertEqual(j['presets'][0]['slots'][1]['id'],'minecraft:diamond')
   self.assertEqual(app.custom_presets()['presets'][0]['name'],'Guns')
   app.save_custom_preset({'name':'Guns','slots':[{'id':'cobblestone','count':1,'slot':1}]})
   self.assertEqual(len(app.custom_presets()['presets']),1)  # overwrite same name
   self.assertEqual(app.delete_custom_preset({'name':'Guns'})['presets'],[])
  # LevelDB edit path carries addon ids through
  p=player(); leveldb_player._apply_edits(p,{'inventory_items':[{'id':'arsenal:ak47','count':1,'slot':2}]},ADDON)
  self.assertIn('arsenal:ak47',[i.value['Name'].value for i in p['Inventory'].value[1]])
  self.assertIn('list_addon_items(files)',(ROOT/'engine/leveldb_player.py').read_text(encoding='utf-8'))
 def test_spawn_eggs_kit_has_weapons(self):
  kit=minecraft.INVENTORY_PRESETS['spawn_eggs']
  ids=[n for n,c,e in kit]
  # all original eggs kept, plus gear to kill what they spawn
  for x in ('zombie','skeleton','creeper','villager','cow','pig','warden','ender_dragon'):
   self.assertIn('minecraft:%s_spawn_egg'%x,ids)
  for x in ('netherite_sword','bow','arrow','shield','netherite_helmet',
            'netherite_chestplate','netherite_leggings','netherite_boots',
            'totem_of_undying','cooked_beef','golden_apple'):
   self.assertIn('minecraft:'+x,ids)
  self.assertEqual(len(kit),19); self.assertEqual(ids[0],'minecraft:netherite_sword')
  cat={e['id']:e for e in minecraft.item_catalog()}
  for n,c,e in kit:
   iid=n.split(':',1)[1]; self.assertIn(iid,cat)
   self.assertLessEqual(c,cat[iid]['maxStack'],iid)
   for en,lvl in e or []: self.assertLessEqual(lvl,minecraft.ENCHANT_CAPS[en],en)
  # applies into free slots only, occupied slot untouched
  p=player(); minecraft.apply_inventory_preset({'Player':Tag(COMPOUND,p)},'spawn_eggs')
  inv={minecraft._item_slot(i):i.value['Name'].value for i in p['Inventory'].value[1]}
  self.assertEqual(inv[0],'minecraft:dirt'); self.assertEqual(inv[5],'minecraft:cobblestone')
  self.assertEqual(len(inv),21); self.assertTrue(set(ids)<=set(inv.values()))
  # card preview shows the gear too
  card=HTML.split('data-kit="spawn_eggs"',1)[1].split('</button>',1)[0]
  for x in ('netherite_sword','bow','shield','totem_of_undying','warden_spawn_egg'):
   self.assertIn('/art/items/%s.png'%x,card)
 def test_version(self):
  self.assertEqual(app.VERSION,'1.0.47'); self.assertIn('v1.0.47',HTML)
  for p in ['desktop/WockcraftShell/Program.cs','desktop/WockcraftShell/WockcraftShell.csproj','.github/workflows/build-windows-exe.yml']:
   self.assertIn('1.0.47',(ROOT/p).read_text(encoding='utf-8'))
if __name__=='__main__': unittest.main()
