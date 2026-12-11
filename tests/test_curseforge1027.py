"""1.0.27 CurseForge checked, no thumbnails; 1.0.28 cards removed,
Map sites links at the bottom (images visible on the site)."""
import sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app
HTML = (ROOT / 'ui' / 'index.html').read_text()
SEEDS = (ROOT / 'SEEDS.md').read_text()
class CurseForgeTests(unittest.TestCase):
    def setUp(self): self.e = app.seeds_catalog()['entries']
    def test_no_curseforge_cards(self):
        self.assertEqual(len(self.e), 59)
        self.assertTrue(all(x['kind'] == 'seed' and x['image'] for x in self.e))
        for name in ('Lucky Skyblock V5', 'OP Tool Smith + Mod',
                     'Biome Spiral Parkour', 'Little Land SMP'):
            self.assertNotIn(name, {x['name'] for x in self.e})
            self.assertNotIn(name, SEEDS)
    def test_no_curseforge_images_or_java_section(self):
        for bad in ('media.forgecdn.net', 'edge.forgecdn.net'):
            self.assertNotIn(bad, HTML); self.assertNotIn(bad, SEEDS)
        # Professor's exact CurseForge link is shown, labelled Java,
        # with the Bedrock section beside it.
        self.assertIn('https://www.curseforge.com/minecraft/search?class=worlds&page=2&pageSize=20&sortBy=relevancy', SEEDS)
        self.assertIn('https://www.curseforge.com/minecraft/search?class=worlds&amp;page=2&amp;pageSize=20&amp;sortBy=relevancy', HTML)
        self.assertIn('CurseForge Bedrock maps', HTML)
        self.assertIn('plain Minecraft worlds section is Java', HTML)
        self.assertIn('no approved key or written licence', SEEDS)
        self.assertEqual(len(list((ROOT / 'ui' / 'art' / 'maps').glob('*.jpg'))), 59)
    def test_map_sites_at_bottom_of_panel(self):
        a = HTML.index('id="panel-seeds"'); p = HTML[a:HTML.index('</section>', a)]
        self.assertEqual(p.count('id="mapSites"'), 1)
        self.assertGreater(p.index('id="mapSites"'), p.index('id="mapList"'))
        self.assertGreater(p.index('id="mapSites"'), p.index('id="seedList"'))
    def test_version(self):
        self.assertEqual(app.VERSION, '1.0.28'); self.assertIn('v1.0.28', HTML)
        self.assertIn('data-count="seeds">59', HTML)
if __name__ == '__main__': unittest.main()
