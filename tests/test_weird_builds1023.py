"""1.0.23: Weird glitched seeds + Custom Builds."""
import sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'engine'))
from engine import app
HTML=(ROOT/'ui'/'index.html').read_text()
class WeirdBuildsTests(unittest.TestCase):
 def setUp(self): self.e=app.seeds_catalog()['entries']
 def test_weird(self):
  w=[x for x in self.e if x['category']=='Weird'];self.assertEqual(len(w),13)
  names={x['name'] for x in w}
  for n in ('The Diagonal Repeat Glitch','The Floating Jungle Temple','Bastion in the Fortress',"Minecraft's Worst Captain"):self.assertIn(n,names)
  for x in w:
   self.assertEqual(x['kind'],'seed');self.assertTrue(x['sourceUrl'])
   self.assertTrue((ROOT/'ui'/x['image'].lstrip('/')).is_file())
 def test_builds(self):
  b=[x for x in self.e if x['category']=='Custom Builds'];self.assertEqual(len(b),20)
  names={x['name'] for x in b}
  for n in ("Shrek's Swamp Meme",'Bikini Bottom','Springfield Simpsons Town','RMS Titanic Triple Scale','Disneyland Resort'):self.assertIn(n,names)
  for x in b:
   self.assertEqual(x['kind'],'build');self.assertIsNone(x['image'])
   self.assertTrue(x['downloadUrl'].startswith('https://'));self.assertTrue(x['creator'])
  self.assertIn('no serious Bedrock Shrek house',b[0]['highlights'])
 def test_ui_and_bundle(self):
  for h in ('build-art','Creator download page','Import .mcworld','does not rehost','buildImport'):self.assertIn(h,HTML)
  self.assertEqual(len(self.e),79)
  self.assertEqual(len(list((ROOT/'ui'/'art'/'maps').glob('*.jpg'))),59)
  self.assertIn('$maps -ne 59',(ROOT/'.github'/'workflows'/'build-windows-exe.yml').read_text())
 def test_version(self):
  self.assertEqual(app.VERSION,'1.0.27');self.assertIn('v1.0.27',HTML)
if __name__=='__main__':unittest.main()
