"""1.0.27 CurseForge checked, no thumbnails; 1.0.29 links live on
the Import tab (worlds, texture packs, addons)."""
import sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app
HTML = (ROOT / 'ui' / 'index.html').read_text(encoding='utf-8')
SEEDS = (ROOT / 'SEEDS.md').read_text(encoding='utf-8')
class CurseForgeTests(unittest.TestCase):
    def test_no_cards_or_images(self):
        self.assertFalse(hasattr(app, 'seeds_catalog'))
        self.assertEqual(len(list((ROOT / 'ui' / 'art' / 'maps').glob('*.jpg'))), 0)
        for bad in ('media.forgecdn.net', 'edge.forgecdn.net'):
            self.assertNotIn(bad, HTML); self.assertNotIn(bad, SEEDS)
    def test_links(self):
        self.assertIn('https://www.curseforge.com/minecraft/search?class=worlds&page=2&pageSize=20&sortBy=relevancy', SEEDS)
        self.assertIn('https://www.curseforge.com/minecraft/search?class=worlds&amp;page=2&amp;pageSize=20&amp;sortBy=relevancy', HTML)
        self.assertIn('id="importLinks"', HTML)  # 1.0.42 minimal dropdown
        self.assertIn('no approved key or written licence', SEEDS)
        for u in ('class=maps', 'class=texture-packs', 'class=addons'):
            self.assertIn(u, HTML); self.assertIn(u, SEEDS)
    def test_version(self):
        self.assertEqual(app.VERSION, '1.0.47'); self.assertIn('v1.0.47', HTML)
if __name__ == '__main__': unittest.main()
