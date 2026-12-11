"""1.0.45: ender chest, simple teleport, other LevelDB players.
Synthetic only; native test builds a real leveldb-mcpe db (CI / dev .so)."""
import os,sys,tempfile,unittest
os.environ.setdefault('WOCKCRAFT_TOKEN','test-token-123')
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent; sys.path.insert(0,str(ROOT)); sys.path.insert(0,str(ROOT/'engine'))
from engine import app,minecraft as m,leveldb_player as L,packtools1042 as pt
from engine.minecraft import Tag,BYTE,SHORT,INT,LONG,FLOAT,STRING,LIST,COMPOUND
HTML=(ROOT/'ui/index.html').read_text(encoding='utf-8')
ADDON=[{'id':'arsenal:ak47','pack':'Arsenal'}]

def player(xp=3,dim=0):
 ender=[Tag(COMPOUND,{'Count':Tag(BYTE,0),'Damage':Tag(SHORT,0),'Name':Tag(STRING,''),
        'Slot':Tag(BYTE,s),'WasPickedUp':Tag(BYTE,0)}) for s in range(27)]
 ender[4]=m._item('minecraft:dirt',2,4)
 return {'identifier':Tag(STRING,'minecraft:player'),
  'DimensionId':Tag(INT,dim),'PlayerLevel':Tag(INT,xp),
  'Pos':Tag(LIST,(FLOAT,[Tag(FLOAT,1.5),Tag(FLOAT,64.0),Tag(FLOAT,2.5)])),
  'Motion':Tag(LIST,(FLOAT,[Tag(FLOAT,1.0)]*3)),
  'Inventory':Tag(LIST,(COMPOUND,[m._item('minecraft:stick',1,0)])),
  'Armor':Tag(LIST,(COMPOUND,[])),'Offhand':Tag(LIST,(COMPOUND,[])),
  'EnderChestInventory':Tag(LIST,(COMPOUND,ender)),
  'abilities':Tag(COMPOUND,{'mayfly':Tag(BYTE,0)})}

class T(unittest.TestCase):
 def test_ender_fill_clear_untouched(self):
  p=player(); before=p['EnderChestInventory'].value[1][9]
  m.apply_ender_chest({'Player':Tag(COMPOUND,p)},
   {'items':[{'id':'arsenal:ak47','count':1,'slot':0},
             {'id':'diamond','count':64,'slot':26}],'clear':[4]},ADDON)
  items=p['EnderChestInventory'].value[1]
  self.assertEqual(len(items),27)  # real shape kept, placeholders and all
  by={m._item_slot(i):i for i in items}
  self.assertEqual(by[0].value['Name'].value,'arsenal:ak47')
  self.assertEqual(by[26].value['Count'].value,64)
  self.assertFalse(m._item_occupied(by[4])); self.assertIs(by[9],before)
  for spec in ({'items':[{'id':'diamond','count':1,'slot':27}]},
               {'items':[{'id':'diamond','count':1,'slot':'offhand'}]},
               {'items':[{'id':'arsenal:ak47','count':1,'slot':0}]},  # no addon below
               {'items':[{'id':'diamond','count':1,'slot':0}],'clear':[0]},
               {'clear':[27]},{'items':[{'id':'diamond_sword','count':2,'slot':0}]},{}):
   with self.assertRaises(m.MinecraftError):
    m.apply_ender_chest({'Player':Tag(COMPOUND,player())},spec)
 def test_teleport_three_buttons_real_fields(self):
  spawn=[800.0,70.0,-1600.0]
  p=player(); L._apply_teleport(p,'overworld',spawn)
  self.assertEqual((p['DimensionId'].value,[t.value for t in p['Pos'].value[1]]),
                   (0,[800.5,70.0,-1599.5]))
  self.assertEqual([t.value for t in p['Motion'].value[1]],[0.0]*3)
  self.assertNotIn('FallDistance',p)  # absent on real player, not invented
  p=player(); c=L._apply_teleport(p,'nether',spawn)[0]
  self.assertEqual((p['DimensionId'].value,[t.value for t in p['Pos'].value[1]]),
                   (1,[100.5,80.0,-199.5])); self.assertIn('terrain is not',c)
  p=player(); p.update({'SpawnDimension':Tag(INT,1),'SpawnX':Tag(INT,10),
                        'SpawnY':Tag(INT,40),'SpawnZ':Tag(INT,20)})
  L._apply_teleport(p,'nether',spawn)
  self.assertEqual([t.value for t in p['Pos'].value[1]],[10.5,40.0,20.5])
  p=player(); c=L._apply_teleport(p,'end',spawn)[0]
  self.assertEqual((p['DimensionId'].value,[t.value for t in p['Pos'].value[1]]),
                   (2,[100.5,52.0,0.5])); self.assertIn('portal entry',c)
  with self.assertRaises(L.LevelDBPlayerError): L._apply_teleport(player(),'moon',spawn)
  p=player(); del p['DimensionId']
  with self.assertRaises(L.LevelDBPlayerError): L._apply_teleport(p,'end',spawn)
 def test_player_key_guard_and_names(self):
  self.assertEqual(L.player_key_bytes(None),b'~local_player')
  self.assertEqual(L.player_key_bytes('player_server_abc'),b'player_server_abc')
  for bad in ('scoreboard','actorprefix1','../player_x','player_','~other'):
   with self.assertRaises(L.LevelDBPlayerError): L.player_key_bytes(bad)
  self.assertIsNone(L._player_name(player()))  # no gamertag in save
  p=player(); p['CustomName']=Tag(STRING,' Real Name ')
  self.assertEqual(L._player_name(p),'Real Name')
 def test_ui_minimal(self):
  for x in ('playerPick','enderGrid','data-teleport="nether"','data-teleport="end"',
            'data-teleport="overworld"','o.ender_chest','o.player_key',
            'terrain is not checked','length:27'):
   self.assertIn(x,HTML)
  self.assertEqual(HTML.count('data-teleport='),3)
  self.assertEqual(HTML.count('>Send to Xbox</button>'),1)
  self.assertIn('"ender_chest", "teleport"',(ROOT/'engine/app.py').read_text(encoding='utf-8'))
 def test_icon_never_skipped_preview_unwraps(self):
  jpeg=(b'\xff\xd8\xff\xe0'+(16).to_bytes(2,'big')+b'JFIF\x00'+b'\x00'*9
        +b'\xff\xc0'+(17).to_bytes(2,'big')+b'\x08'+(450).to_bytes(2,'big')
        +(800).to_bytes(2,'big')+b'\x03'+b'\x00'*9+b'\xff\xd9')
  wrapped=m.wrap_xbox_atom('world_icon.jpeg',jpeg)
  self.assertTrue(app.cache_world_preview('C1',wrapped))  # was always False
  self.assertEqual(app.SESSION['previews']['C1'][0],jpeg)
  self.assertEqual(m.classify_content(wrapped),'world_icon.jpeg')
  # changed icon is a different encoded atom (delta must upload it)
  f={'level.dat':m.build_level_dat(10,{'LevelName':Tag(STRING,'W'),
      'GameType':Tag(INT,0),'RandomSeed':Tag(LONG,1)}),
     'db/CURRENT':b'MANIFEST-000001\n','world_icon.jpeg':wrapped}
  new,changes=pt.set_world_icon(f,jpeg[:-2]+b'\xff\xda\xff\xd9')
  self.assertIn('retakes this picture',' '.join(changes))
  _w,enc,names=app.prepare_xbox_world_files(new,ensure_levelname=False,
      atom_names={'world_icon.jpeg':app.embedded_atom_name('world_icon.jpeg')},
      canonical=False)
  _w2,base,_n=app.prepare_xbox_world_files(f,ensure_levelname=False,
      atom_names={'world_icon.jpeg':app.embedded_atom_name('world_icon.jpeg')},
      canonical=False)
  atom=names['world_icon.jpeg']
  self.assertEqual(atom,app.embedded_atom_name('world_icon.jpeg'))
  self.assertNotEqual(enc[atom],base[atom])
  self.assertEqual(m.unwrap_xbox_atom(enc[atom])[0],'world_icon.jpeg')
  for x in ("iconSig($('iconFile').files[0])!==ICON_APPLIED","fillStyle='#ffffff'",
            "blob.type!=='image/jpeg'",'naturalWidth','iconPreview',
            'Icon diagnostic'):
   self.assertIn(x,HTML+(ROOT/'engine/app.py').read_text(encoding='utf-8'))
 def test_version(self):
  self.assertEqual(app.VERSION,'1.0.45'); self.assertIn('v1.0.45',HTML)
  for q in ['desktop/WockcraftShell/Program.cs','desktop/WockcraftShell/WockcraftShell.csproj','.github/workflows/build-windows-exe.yml']:
   self.assertIn('1.0.45',(ROOT/q).read_text(encoding='utf-8'))

@unittest.skipUnless(L.availability()['available'],'no native LevelDB here')
class Native(unittest.TestCase):
 def test_remote_player_roundtrip_local_untouched(self):
  level=m.build_level_dat(10,{'LevelName':Tag(STRING,'Synthetic'),'GameType':Tag(INT,0),
   'RandomSeed':Tag(LONG,1),'StorageVersion':Tag(INT,10),
   'SpawnX':Tag(INT,800),'SpawnY':Tag(INT,70),'SpawnZ':Tag(INT,-1600)})
  local=L.build_player_nbt('',player(xp=3))
  with tempfile.TemporaryDirectory() as tmp:
   db=Path(tmp)/'db'
   with L._NativeDB(db,create_if_missing=True) as n:
    n.put(L.LOCAL_PLAYER_KEY,local)
    n.put(b'player_server_synthetic',L.build_player_nbt('',player(xp=9)))
    n.put(b'player_broken',b'not nbt')
    for i in range(20): n.put(b'chunk-%d'%i,b'terrain'*100)
    n.compact()
   files={'level.dat':level}
   for q in sorted(db.iterdir()): files['db/'+q.name]=q.read_bytes()
  found=L.read_players(files)['players']
  self.assertEqual([q['key'] for q in found],
   ['~local_player','player_broken','player_server_synthetic'])
  self.assertFalse(found[1]['available']); self.assertIsNone(found[2]['name'])
  r=L.apply_player_edits(files,{'xp_level':42,'teleport':'nether',
   'ender_chest':{'items':[{'id':'diamond','count':5,'slot':2}],'clear':[4]}},
   backup_confirmed=True,player_key='player_server_synthetic')
  self.assertTrue(r['changed'])
  again={q['key']:q for q in L.read_players(r['files'])['players']}
  q=again['player_server_synthetic']
  self.assertEqual(q['player']['PlayerLevel'],42)
  self.assertEqual(q['player']['DimensionId'],1)
  self.assertEqual(q['enderChestInventory'],
                   [{'slot':2,'name':'minecraft:diamond','count':5}])
  self.assertEqual(again['~local_player']['player']['PlayerLevel'],3)
  self.assertEqual(L.read_player(r['files'])['player']['DimensionId'],0)
  with self.assertRaises(L.LevelDBPlayerError):
   L.apply_player_edits(files,{'xp_level':1},backup_confirmed=True,
                        player_key='player_missing')
if __name__=='__main__': unittest.main()
