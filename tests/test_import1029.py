"""1.0.29: biome renders + seed cards gone, Seeds & Maps tab gone,
Rescue replaced by one Import tab (Professor: we don't want those;
all import options in one place, links for worlds, texture packs
and addons). Backup restore stays on Send back."""
import sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app, minecraft
HTML = (ROOT / 'ui' / 'index.html').read_text(encoding='utf-8')
SEEDS = (ROOT / 'SEEDS.md').read_text(encoding='utf-8')
APP = (ROOT / 'engine' / 'app.py').read_text(encoding='utf-8')

def panel():
    a = HTML.index('id="panel-import"')
    return HTML[a:HTML.index('</section>', a)]

class Import1029Tests(unittest.TestCase):
    def test_renders_cards_tabs_gone(self):
        self.assertFalse((ROOT / 'ui/art/maps').exists())
        self.assertEqual(len(list((ROOT / 'ui/art/maps').glob('*.jpg'))), 0)
        for f in ('engine/seed_maps.py', 'scripts/render_seed_maps.py'):
            self.assertFalse((ROOT / f).exists(), f)
        self.assertFalse(hasattr(app, 'seeds_catalog'))
        self.assertFalse(hasattr(app, 'rescue'))
        self.assertFalse(hasattr(minecraft, 'new_seeded_level_dat'))
        for gone in ('panel-seeds', 'tab-seeds', 'panel-rescue',
                     'tab-rescue', 'map-card', 'map-grid', 'seedList',
                     'seedSearch', 'loadSeeds', 'renderSeeds',
                     'computed biome render', 'cubiomes',
                     'rescueReport', 'teleportSpawn', 'chunkPlan',
                     'scoreboardBtn', 'data-count="seeds"'):
            self.assertNotIn(gone, HTML, gone)
        for gone in ("path == '/api/seeds'", '/art/maps/', '/api/rescue',
                     'seed_maps', 'cubiomes'):
            self.assertNotIn(gone, APP, gone)
        self.assertNotIn('cubiomes', (ROOT / 'CREDITS.md').read_text(encoding='utf-8'))
        # No seed data cards left in SEEDS.md either: links only.
        self.assertNotIn('| Name | Seed |', SEEDS)

    def test_all_import_options_one_place(self):
        # 1.0.42: one description + one Import button + queue, link
        # dropdown, custom seed, attached packs folded below.
        p = panel()
        for hook in ('Worlds (.mcworld)', 'custom paintings', 'custom discs',
                     'id="importBtn"', 'id="importFiles"', 'multiple',
                     'id="importQueue"', 'id="importLinks"',
                     'Custom seed', 'id="customSeed"',
                     'id="copyCustomSeed"', 'id="applyCustomSeed"',
                     'Attached packs', 'id="attachedPacksFold"', 'Import Package', 'id="pkgBtn"'):
            self.assertIn(hook, p, hook)
        self.assertEqual(p.count('<p>'), 2)   # Import + Import Package (1.0.56) descriptions
        for i in ('importFiles', 'customSeed'):
            self.assertEqual(HTML.count('id="%s"' % i), 1, i)
        worlds = HTML[HTML.index('id="downloadCard"'):]
        worlds = worlds[:worlds.index('id="opsCard"')]
        for gone in ('importFiles', 'attachedPacksFold'):
            self.assertNotIn(gone, worlds)
        self.assertIn('level.dat diagnostic', worlds)
        self.assertIn("STANDALONE_TABS=['import','servers']", HTML)
        self.assertEqual(HTML.count('>Send to Xbox</button>'), 1)
        self.assertIn('data-requires-world', p)
        self.assertIn('data-apply-seed', p)

    def test_verified_link_sections(self):
        p = panel()
        # Worlds: Professor's sites exact + Bedrock + MCPEDL.
        for link in ('href="https://www.minecraftmaps.com"',
                     'href="https://www.minecraftmaps.com/search"',
                     'href="https://www.curseforge.com/minecraft/search?class=worlds&amp;page=2&amp;pageSize=20&amp;sortBy=relevancy"',
                     'href="https://www.curseforge.com/minecraft-bedrock/search?class=maps&amp;page=1&amp;pageSize=20&amp;sortBy=total+downloads"',
                     'href="https://mcpedl.com/category/maps/"',
                     # Texture / resource packs (verified classes)
                     'href="https://www.curseforge.com/minecraft-bedrock/search?class=texture-packs&amp;page=1&amp;pageSize=50&amp;sortBy=latest+update"',
                     'href="https://mcpedl.com/category/texture-packs/"',
                     # Addons / behavior packs
                     'href="https://www.curseforge.com/minecraft-bedrock/search?class=addons&amp;page=1&amp;pageSize=50&amp;sortBy=latest+update"',
                     'href="https://mcpedl.com/category/mods/"',
                     'href="https://mcpedl.com/category/mods/addons/"',
                     'Behavior packs disable achievements'):
            self.assertIn(link, p, link)
        for u in ('https://www.curseforge.com/minecraft-bedrock/search?class=texture-packs&page=1&pageSize=50&sortBy=latest+update',
                  'https://www.curseforge.com/minecraft-bedrock/search?class=addons&page=1&pageSize=50&sortBy=latest+update',
                  'https://mcpedl.com/category/texture-packs/',
                  'https://mcpedl.com/category/mods/addons/'):
            self.assertIn(u, SEEDS)
        for bad in ('forgecdn', 'minecraftmaps.com/images'):
            self.assertNotIn(bad, HTML)

    def test_custom_seed_real_actions_only(self):
        for hook in ('customSeedValue', 'BigInt(v)', '2n**63n',
                     "selectTab('world')", 'new chunks only'):
            self.assertIn(hook, HTML)
        with self.assertRaises(Exception) as cm:
            app.preview_seeded_world({'seed': '5'})
        self.assertIn('unavailable', str(cm.exception))

    def test_backup_restore_on_send_back(self):
        send = HTML[HTML.index('id="sendCard"'):]
        self.assertIn('id="backupsGroup"', send)
        self.assertIn('Backups</h2>', send)
        self.assertIn('id="listBackups"', send)
        self.assertNotIn('backupsGroup', panel())

    def test_bundle_zero_and_version(self):
        wf = (ROOT / '.github/workflows/build-windows-exe.yml').read_text(encoding='utf-8')
        bat = (ROOT / 'scripts/build_windows.bat').read_text(encoding='utf-8')
        self.assertIn('$maps -ne 0', wf)
        self.assertIn('Test-Path "$i/ui/art/maps"', wf)
        self.assertIn('"%MAPS%"=="0"', bat)
        self.assertIn('0 map pictures', bat)
        self.assertEqual(app.VERSION, '1.0.58')
        self.assertIn('v1.0.58', HTML)
        self.assertIn('1.0.58', (ROOT / 'desktop/WockcraftShell/Program.cs').read_text(encoding='utf-8'))
        self.assertIn('## 1.0.29 additions', (ROOT / 'README.md').read_text(encoding='utf-8'))

if __name__ == '__main__':
    unittest.main()
