"""1.0.28: Seeds & Maps is image cards only (Professor: no point
adding maps with no images).  Imageless Custom Build cards removed;
a clean Map sites links section at the bottom, where sites show images."""
import sys, unittest
from collections import Counter
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app
from engine.seed_maps import parse_seeds
HTML = (ROOT / 'ui' / 'index.html').read_text()
SEEDS = (ROOT / 'SEEDS.md').read_text(encoding='utf-8')

class ImageCardsTests(unittest.TestCase):
    def setUp(self): self.j = app.seeds_catalog(); self.e = self.j['entries']
    def test_every_card_has_a_real_picture(self):
        self.assertEqual(len(self.e), 59)
        self.assertEqual(Counter(x['category'] for x in self.e),
            {'Spawn starts': 11, 'Structures': 12, 'Biomes': 13,
             'Loot': 10, 'Weird': 13})
        for x in self.e:
            self.assertEqual(x['kind'], 'seed')
            self.assertTrue(x['image'] and x['image'].startswith('/art/maps/'), x)
            f = ROOT / 'ui' / x['image'].lstrip('/')
            self.assertTrue(f.is_file() and f.stat().st_size > 2000, x['image'])
            self.assertNotIn('downloadUrl', x)
        self.assertEqual(len(list((ROOT / 'ui' / 'art' / 'maps').glob('*.jpg'))), 59)
        self.assertIn('59 sourced seeds', self.j['guidance'])
        self.assertIn('Every map has a picture', self.j['guidance'])
    def test_builds_cannot_come_back(self):
        self.assertNotIn('## Custom Builds', SEEDS)
        self.assertIn('**Total: 59 maps**', SEEDS)
        # Even if a Custom Builds table reappears in the data, the
        # parser skips it: no imageless card reaches the menu.
        e, _ = parse_seeds(
            "## Loot (1)\n| Cool Cave | `42` | Bedrock | Ancient city cave loot | X |\n"
            "## Custom Builds (1)\n"
            "| No Pic | Someone | .mcworld | A build with no picture | Site | https://example.com/x |\n")
        self.assertEqual([x['name'] for x in e], ['Cool Cave'])
        for gone in ('build-art', 'buildImport', 'Creator download page',
                     "kind==='build'", 'No image in Wockcraft'):
            self.assertNotIn(gone, HTML)
    def test_map_sites_links_at_bottom(self):
        a = HTML.index('id="panel-seeds"'); p = HTML[a:HTML.index('</section>', a)]
        self.assertEqual(p.count('id="mapSites"'), 1)
        order = [p.index(x) for x in ('id="seedList"', 'Custom seed',
                                      'id="mapList"', 'id="mapSites"')]
        self.assertEqual(order, sorted(order))
        row = p[p.index('id="mapSites"'):]
        # The sites Professor gave, exact (HTML-escaped), plus Bedrock.
        for link in ('href="https://www.minecraftmaps.com"',
                     'href="https://www.minecraftmaps.com/search"',
                     'href="https://www.curseforge.com/minecraft/search?class=worlds&amp;page=2&amp;pageSize=20&amp;sortBy=relevancy"',
                     'href="https://www.curseforge.com/minecraft-bedrock/search?class=maps&amp;page=1&amp;pageSize=20&amp;sortBy=total+downloads"',
                     'Images are on the sites',
                     'no Bedrock section found',
                     'only download listings labelled Bedrock Edition/.mcworld',
                     'plain Minecraft worlds section is Java',
                     'The Bedrock section'):
            self.assertIn(link, row)
        self.assertIn('https://www.curseforge.com/minecraft/search?class=worlds&page=2&pageSize=20&sortBy=relevancy', SEEDS)  # exact, unescaped in data
        # Links live only in that section, not a wall of text up top.
        self.assertEqual(HTML.count('https://www.minecraftmaps.com/search'), 2)  # href + shown URL
        self.assertNotIn('minecraftmaps.com', p[:p.index('id="seedList"')])
        self.assertIn('data-count="seeds">59</span>', HTML)
        self.assertEqual(HTML.count('>Send to Xbox</button>'), 1)
    def test_version(self):
        self.assertEqual(app.VERSION, '1.0.28'); self.assertIn('v1.0.28', HTML)
        self.assertIn('$maps -ne 59',
            (ROOT / '.github' / 'workflows' / 'build-windows-exe.yml').read_text())
if __name__ == '__main__': unittest.main()
