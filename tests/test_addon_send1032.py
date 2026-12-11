"""1.0.32: addon attach is a real change, never overwritten at Send."""
import os, sys, unittest
os.environ.setdefault('WOCKCRAFT_TOKEN','test-token-123')
from pathlib import Path
from unittest import mock
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT)); sys.path.insert(0,str(ROOT/'engine'))
from engine import app
from engine.xbox_cloud.common import ToolError
HTML=(ROOT/'ui'/'index.html').read_text(encoding='utf-8')
class T(unittest.TestCase):
 def test_pending_kind_exposed_and_files_routed(self):
  app.set_pending_send('files','Mob Lab edit')
  self.assertEqual(app.STATE['pendingKind'],'files')
  with mock.patch.object(app,'send_import',return_value={'verified':True}) as si, \
       mock.patch.object(app,'preview_edit') as pe, \
       mock.patch.object(app,'send_back') as sb:
   self.assertTrue(app.send_pending(True,{'gamemode':'creative'})['verified'])
   si.assert_called_once(); pe.assert_not_called(); sb.assert_not_called()
  self.assertIsNone(app.STATE['pendingKind'])
 def test_ui_never_overwrites_files(self):
  self.assertIn("pendingKind!=='files'&&(hasUnsavedEdits()||!pendingSendLabel)",HTML)
  self.assertIn('async function applyImportQueue()',HTML)
  self.assertIn("IMPORT_QUEUE.some(q=>q.kind!=='error')",HTML)  # 1.0.42: queued import chains, never skipped
  self.assertIn('pendingKind=s.pendingKind||null',HTML)
 def test_plain_nothing_changed(self):
  m=app.plain_error(ToolError('No local changes to upload'))
  self.assertIn('Nothing changed',m); self.assertNotIn('Xbox cloud step failed',m)
 def test_version(self):
  self.assertEqual(app.VERSION,'1.0.42'); self.assertIn('v1.0.42',HTML)
  self.assertIn('## 1.0.32 additions',(ROOT/'README.md').read_text(encoding='utf-8'))
if __name__=='__main__': unittest.main()
