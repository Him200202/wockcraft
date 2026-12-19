"""1.0.31: Choose File buttons work; no Preview edits / survival warning."""
import re, sys, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT)); sys.path.insert(0,str(ROOT/'engine'))
from engine import app
HTML=(ROOT/'ui'/'index.html').read_text(encoding='utf-8')
class T(unittest.TestCase):
 def test_pickers(self):
  # 1.0.42: one multi-file Import input (opened by the Import button,
  # no accept filter so content detection decides) + the world icon.
  inputs=re.findall(r'<input type="file"[^>]*>',HTML)
  self.assertEqual(len(inputs),4)  # + 1.0.53 inject picker, 1.0.56 package picker
  imp=[i for i in inputs if 'importFiles' in i][0]
  self.assertIn('multiple',imp); self.assertNotIn('accept=',imp); self.assertNotIn('disabled',imp)
  self.assertIn("if(el.type==='file'||['importBtn','importApply'].includes(el.id)){el.disabled=false;return}",HTML)
  self.assertIn('input.wc-file { pointer-events: auto !important',HTML)
  self.assertIn('::file-selector-button',HTML)
  self.assertIn("files')+' queued.'",HTML)
  self.assertIn("need a downloaded world",HTML)
  for h in ('/api/import/detect','/api/import/apply'): self.assertIn(h,HTML)
  cs=(ROOT/'desktop/WockcraftShell/Program.cs').read_text(encoding='utf-8')
  for bad in ('ScriptDialogOpening','FileDialog','IsWebMessageEnabled = false'): self.assertNotIn(bad,cs)
 def test_no_preview_or_warning(self):
  for gone in ('Preview edits','id="preview"',"$('preview')",'Survival worlds:','proven achievement-safe','have not previewed yet'):
   self.assertNotIn(gone,HTML,gone)
  # Send still auto-recompiles
  self.assertIn('async function previewEdits()',HTML)
  self.assertIn('hasUnsavedEdits()||!pendingSendLabel',HTML)
  self.assertEqual(HTML.count('>Send to Xbox</button>'),1)
 def test_version(self):
  self.assertEqual(app.VERSION,'1.0.58'); self.assertIn('v1.0.58',HTML)
  self.assertIn('1.0.58',(ROOT/'desktop/WockcraftShell/Program.cs').read_text(encoding='utf-8'))
  self.assertIn('## 1.0.31 additions',(ROOT/'README.md').read_text(encoding='utf-8'))
if __name__=='__main__': unittest.main()
