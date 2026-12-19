"""1.0.30: no Worlds tab in the editor (Professor). World choice is
the Download step; editor tabs World / Player / Inventory / Import / Servers (1.0.56, Professor)."""
import re, sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app
HTML = (ROOT / 'ui' / 'index.html').read_text(encoding='utf-8')

class NoWorldsTab1030Tests(unittest.TestCase):
    def test_editor_tabs_exactly_five(self):
        tabs = re.findall(r'class="round" role="tab"[^>]*data-tab="(\w+)"', HTML)
        self.assertEqual(tabs, ['world', 'player', 'inventory', 'import', 'servers'])
        panels = re.findall(r'class="tab-panel" id="panel-(\w+)"', HTML)
        self.assertEqual(panels, ['world', 'player', 'inventory', 'import', 'servers'])
        for gone in ('tab-worlds', 'panel-worlds', 'data-tab="worlds"',
                     'data-count="worlds"', "selectTab('worlds')",
                     'Export world (.mcworld)'):
            self.assertNotIn(gone, HTML, gone)
        self.assertIn("STANDALONE_TABS=['import','servers']", HTML)
        self.assertIn("selectTab('import')}", HTML)  # gated fallback
        self.assertEqual(HTML.count('>Send to Xbox</button>'), 1)

    def test_world_choice_on_download_step(self):
        dl = HTML[HTML.index('id="downloadCard"'):]
        dl = dl[:dl.index('id="opsCard"')]
        self.assertIn('id="worlds"', dl)
        self.assertIn('Pick any world to edit', dl)
        self.assertIn('level.dat diagnostic', dl)
        self.assertIn('/api/level-diagnostic', dl)
        self.assertEqual(HTML.count('id="worlds"'), 1)
        # Download step shows only the download card; editor only on Edit.
        self.assertIn("show('downloadCard',name==='download');", HTML)
        self.assertIn("show('editorCard',name==='edit');", HTML)
        self.assertNotIn("name==='download'||name==='edit'", HTML)
        # Export survives once, on Operations.
        self.assertEqual(HTML.count('href="/api/export"'), 1)
        ops = HTML[HTML.index('id="opsCard"'):]
        self.assertIn('Export .mcworld', ops[:ops.index('id="editorCard"')])
        # Download flow hooks intact.
        for hook in ('function renderWorlds(worlds)', "goStep('download')",
                     '/api/download', '/api/choose-game'):
            self.assertIn(hook, HTML)

    def test_version(self):
        self.assertEqual(app.VERSION, '1.0.57')
        self.assertIn('v1.0.57', HTML)
        self.assertIn('1.0.57', (ROOT / 'desktop/WockcraftShell/Program.cs').read_text(encoding='utf-8'))
        self.assertIn('## 1.0.30 additions', (ROOT / 'README.md').read_text(encoding='utf-8'))

if __name__ == '__main__':
    unittest.main()
