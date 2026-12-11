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
        self.assertNotIn('cubiomes', (ROOT / 'CREDITS.md').read_text())
        # No seed data cards left in SEEDS.md either: links only.
        self.assertNotIn('| Name | Seed |', SEEDS)

    def test_all_import_options_one_place(self):
        p = panel()
        for hook in ('World import (.mcworld)', 'id="importFile"',
                     'accept=".mcworld,.zip"', 'id="importPreview"',
                     'Worlds — site links',
                     'Crazy addons — guns, cars, mobs', 'id="packFile"',
                     'accept=".mcpack,.mcaddon,.zip"',
                     'id="packPreview"', 'Attached packs',
                     'id="listPacks"',
                     'Texture / resource packs — site links',
                     'Addons / behavior packs — site links',
                     'Structure import', 'id="structureFile"',
                     'Custom seed', 'id="customSeed"',
                     'id="copyCustomSeed"', 'id="applyCustomSeed"',
                     'Seeded upload unavailable'):
            self.assertIn(hook, p, hook)
        # File inputs exist exactly once, only on Import.
        for i in ('importFile', 'packFile', 'structureFile', 'customSeed'):
            self.assertEqual(HTML.count('id="%s"' % i), 1, i)
        worlds = HTML[HTML.index('id="downloadCard"'):]
        worlds = worlds[:worlds.index('id="opsCard"')]  # 1.0.30: Download step
        for gone in ('importFile', 'packFile', 'listPacks'):
            self.assertNotIn(gone, worlds)
        self.assertIn('level.dat diagnostic', worlds)  # not an import
        self.assertIn("STANDALONE_TABS=['import']", HTML)
        self.assertEqual(HTML.count('>Send to Xbox</button>'), 1)
        # World-requiring imports stay gated.
        self.assertGreaterEqual(p.count('data-requires-world'), 3)
        self.assertIn('data-apply-seed', p)

    def test_verified_link_sections(self):
        p = panel()
        # Worlds: Professor's sites exact + Bedrock + MCPEDL.
        for link in ('href="https://www.minecraftmaps.com"',
                     'href="https://www.minecraftmaps.com/search"',
                     'href="https://www.curseforge.com/minecraft/search?class=worlds&amp;page=2&amp;pageSize=20&amp;sortBy=relevancy"',
                     'href="https://www.curseforge.com/minecraft-bedrock/search?class=maps&amp;page=1&amp;pageSize=20&amp;sortBy=total+downloads"',
                     'href="https://mcpedl.com/category/maps/"',
                     'plain Minecraft worlds section is Java',
                     'only download listings labelled Bedrock Edition/.mcworld',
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
        self.assertIn('Restore a dated backup', send)
        self.assertIn('id="listBackups"', send)
        self.assertNotIn('backupsGroup', panel())

    def test_bundle_zero_and_version(self):
        wf = (ROOT / '.github/workflows/build-windows-exe.yml').read_text()
        bat = (ROOT / 'scripts/build_windows.bat').read_text()
        self.assertIn('$maps -ne 0', wf)
        self.assertIn('Test-Path "$i/ui/art/maps"', wf)
        self.assertIn('"%MAPS%"=="0"', bat)
        self.assertIn('0 map pictures', bat)
        self.assertEqual(app.VERSION, '1.0.30')
        self.assertIn('v1.0.30', HTML)
        self.assertIn('1.0.30', (ROOT / 'desktop/WockcraftShell/Program.cs').read_text())
        self.assertIn('## 1.0.29 additions', (ROOT / 'README.md').read_text())

if __name__ == '__main__':
    unittest.main()
