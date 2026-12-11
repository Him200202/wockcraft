"""1.0.23 Weird glitched seeds; 1.0.28 imageless Custom Builds gone."""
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
 def test_builds_gone(self):
  # Professor 1.0.28: no point adding maps with no images.
  self.assertEqual([x for x in self.e if x['category']=='Custom Builds'],[])
  self.assertTrue(all(x['kind']=='seed' and x['image'] for x in self.e))
  for gone in ('build-art','Creator download page','buildImport','downloadUrl'):self.assertNotIn(gone,HTML)
 def test_ui_and_bundle(self):
  self.assertIn('id="mapSites"',HTML)
  self.assertEqual(len(self.e),59)
  self.assertEqual(len(list((ROOT/'ui'/'art'/'maps').glob('*.jpg'))),59)
  self.assertIn('$maps -ne 59',(ROOT/'.github'/'workflows'/'build-windows-exe.yml').read_text())
 def test_version(self):
  self.assertEqual(app.VERSION,'1.0.28');self.assertIn('v1.0.28',HTML)
if __name__=='__main__':unittest.main()
