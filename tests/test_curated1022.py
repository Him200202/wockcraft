"""1.0.23: Seeds & Maps curated to cool, properly named maps only."""
import re, sys, unittest
from collections import Counter
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT)); sys.path.insert(0,str(ROOT/'engine'))
from engine import app
from engine.seed_maps import parse_seeds
HTML=(ROOT/'ui'/'index.html').read_text()
SEEDS=(ROOT/'SEEDS.md').read_text(encoding='utf-8')

class CuratedTests(unittest.TestCase):
    def setUp(self): self.e=app.seeds_catalog()['entries']
    def test_quality_over_quantity(self):
        self.assertEqual(len(self.e),79)
        self.assertTrue(len(self.e)==79)
        self.assertEqual(Counter(x['category'] for x in self.e),
            {'Spawn starts':11,'Structures':12,'Biomes':13,'Loot':10,'Weird':13,'Custom Builds':20})
        self.assertEqual(len(list((ROOT/'ui'/'art'/'maps').glob('*.jpg'))),59)
    def test_proper_names_not_generated_labels(self):
        names=[x['name'] for x in self.e]
        self.assertEqual(len(set(names)),79)
        for n in names:
            self.assertFalse(re.search(r' \d+$',n) and n!='30 Ways to Die 2',n)  # no generated "Mansion 2"; real creator title kept
            self.assertGreaterEqual(len(n.split()),2,n)
        for cool in ('The Buried Mansion','Shipwreck in the Outpost',
                     'Five Pale Gardens','A Dozen Ancient Cities',
                     'The Triple Spawn','Village Inside a Cave',
                     'Straight to Diamonds','The Floating Village'):
            self.assertIn(cool,names)
        self.assertIn("| Name | Seed |",SEEDS)  # names live in the data
        self.assertIn("Why it's cool",SEEDS)
    def test_every_map_complete(self):
        for x in self.e:
            self.assertTrue(x['highlights'] and x['category']
                            and x['version'] and x['source'],x)
            self.assertGreater(len(x['highlights']),40,x['name'])
            if x['kind']=='seed':
                self.assertEqual(x['imageKind'],'computed biome render')
                self.assertTrue((ROOT/'ui'/x['image'].lstrip('/')).is_file())
                self.assertTrue(-2**63<=int(x['seed'])<2**63)
            else:
                self.assertTrue(x['downloadUrl'].startswith('https://'))
    def test_custom_seed_still_bottom_and_bundle_count(self):
        a=HTML.index('id="panel-seeds"'); p=HTML[a:HTML.index('</section>',a)]
        self.assertLess(p.index('id="seedList"'),p.index('Custom seed'))
        self.assertIn('data-count="seeds">79</span>',HTML)
        wf=(ROOT/'.github'/'workflows'/'build-windows-exe.yml').read_text()
        self.assertIn('$maps -ne 59',wf)
        self.assertIn('"59"',(ROOT/'scripts'/'build_windows.bat').read_text())
    def test_legacy_rows_still_parse(self):
        e,_=parse_seeds("## Loot (1)\n| `42` | Bedrock | Ancient city cave | X |\n")
        self.assertEqual(len(e),1); self.assertTrue(e[0]['name'])
    def test_version(self):
        self.assertEqual(app.VERSION,'1.0.27'); self.assertIn('v1.0.27',HTML)
if __name__=='__main__': unittest.main()
