"""1.0.31: Choose File buttons work; no Preview edits / survival warning."""
import re, sys, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT)); sys.path.insert(0,str(ROOT/'engine'))
from engine import app
HTML=(ROOT/'ui'/'index.html').read_text(encoding='utf-8')
class T(unittest.TestCase):
 def test_pickers(self):
  inputs=re.findall(r'<input type="file"[^>]*>',HTML)
  self.assertEqual(len(inputs),5)  # 1.0.34: + painting/disc
  for i in inputs:
   self.assertIn('class="wc-file"',i); self.assertNotIn('accept=',i); self.assertNotIn('disabled',i); self.assertNotIn('hidden',i)
  for id in ('importFile','packFile','structureFile','paintingFile','discFile'): self.assertIn(f'id="{id}"',HTML)
  # gate never disables them or check buttons
  self.assertIn("if(el.type==='file'||['importPreview','packPreview','structurePreview','paintingPreview','discPreview'].includes(el.id)){el.disabled=false;return}",HTML)
  self.assertIn('input.wc-file { pointer-events: auto !important',HTML)
  self.assertIn('::file-selector-button',HTML)
  self.assertIn("showToast('Chosen: '+f.name",HTML)
  self.assertIn('Download a world first, then attach it here',HTML)
  self.assertIn('Download a world first, then check it here',HTML)
  # upload handlers intact
  for h in ('/api/import/preview','/api/moblab/preview','/api/structure/preview'): self.assertIn(h,HTML)
  # shell does not block file dialogs
  cs=(ROOT/'desktop/WockcraftShell/Program.cs').read_text()
  for bad in ('ScriptDialogOpening','FileDialog','IsWebMessageEnabled = false'): self.assertNotIn(bad,cs)
 def test_no_preview_or_warning(self):
  for gone in ('Preview edits','id="preview"',"$('preview')",'Survival worlds:','proven achievement-safe','have not previewed yet'):
   self.assertNotIn(gone,HTML,gone)
  # Send still auto-recompiles
  self.assertIn('async function previewEdits()',HTML)
  self.assertIn('hasUnsavedEdits()||!pendingSendLabel',HTML)
  self.assertEqual(HTML.count('>Send to Xbox</button>'),1)
 def test_version(self):
  self.assertEqual(app.VERSION,'1.0.38'); self.assertIn('v1.0.38',HTML)
  self.assertIn('1.0.38',(ROOT/'desktop/WockcraftShell/Program.cs').read_text())
  self.assertIn('## 1.0.31 additions',(ROOT/'README.md').read_text())
if __name__=='__main__': unittest.main()
