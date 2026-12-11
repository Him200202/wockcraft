"""1.0.27: CurseForge Bedrock maps, link-only, no thumbnails."""
import sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app
HTML = (ROOT / 'ui' / 'index.html').read_text()
SEEDS = (ROOT / 'SEEDS.md').read_text()
EXPECTED = {
    'Lucky Skyblock V5': ('INTOR', 'https://www.curseforge.com/minecraft-bedrock/maps/lucky-tree-skyblock'),
    'OP Tool Smith + Mod': ('INTOR', 'https://www.curseforge.com/minecraft-bedrock/maps/op-tool-smith'),
    'Biome Spiral Parkour': ('Sunbun123', 'https://www.curseforge.com/minecraft-bedrock/maps/biome-spiral-parkour'),
    'Little Land SMP': ('AgentCMinecraft', 'https://www.curseforge.com/minecraft-bedrock/maps/little-land-smp'),
}
class CurseForgeTests(unittest.TestCase):
    def setUp(self): self.e = app.seeds_catalog()['entries']
    def test_link_only_bedrock_maps(self):
        builds = {x['name']: x for x in self.e if x['kind'] == 'build'}
        self.assertEqual(len(self.e), 79); self.assertEqual(len(builds), 20)
        for name, (creator, url) in EXPECTED.items():
            x = builds[name]
            self.assertEqual(x['creator'], creator)
            self.assertEqual(x['downloadUrl'], url)
            self.assertIsNone(x['image'])  # no unlicensed thumbnail
            self.assertIn('link-only', x['source'])
    def test_no_curseforge_images_or_java_section(self):
        for bad in ('media.forgecdn.net', 'edge.forgecdn.net',
                    'curseforge.com/minecraft/search', 'curseforge.com/minecraft/worlds'):
            self.assertNotIn(bad, HTML); self.assertNotIn(bad, SEEDS)
        self.assertIn('Browse CurseForge Bedrock maps', HTML)
        self.assertIn('plain Minecraft worlds section is Java', HTML)
        self.assertIn('no approved key or written licence', SEEDS)
        self.assertEqual(len(list((ROOT / 'ui' / 'art' / 'maps').glob('*.jpg'))), 59)
    def test_caveats_kept(self):
        builds = {x['name']: x for x in self.e if x['kind'] == 'build'}
        self.assertIn('corrupts the world', builds['Lucky Skyblock V5']['highlights'])
        self.assertIn('Beta APIs', builds['Lucky Skyblock V5']['version'])
        self.assertIn('lag', builds['Little Land SMP']['highlights'])
    def test_version(self):
        self.assertEqual(app.VERSION, '1.0.27'); self.assertIn('v1.0.27', HTML)
        self.assertIn('data-count="seeds">79', HTML)
if __name__ == '__main__': unittest.main()
