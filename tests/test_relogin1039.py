"""1.0.41: no false relogin. Local/unknown errors show their exact
cause, a verified pack send is adopted so the next pack can be added,
and a dead broker pipe reconnects to the same account."""
import base64, json, os, sys, tempfile, unittest, uuid
from unittest import mock
os.environ.setdefault('WOCKCRAFT_TOKEN','test-token-123')
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT)); sys.path.insert(0,str(ROOT/'engine')); sys.path.insert(0,str(ROOT/'tests'))
from engine import app
from engine.xbox_cloud.common import ToolError
from engine.xbox_cloud.errors import CodedError
from test_import1017 import FakeStorage
from test_pack_history1038 import world, pack, BP, RP
HTML=(ROOT/'ui'/'index.html').read_text(encoding='utf-8')

class Errors(unittest.TestCase):
 def test_local_exact_no_relogin(self):
  for m in ('No backup exists for this world; attach refused.',
            'Pack manifest.json is not valid JSON. Nothing was uploaded.',
            'Download a world first.',
            'World file names collide in this container; nothing was uploaded.'):
   self.assertEqual(app.plain_error(ToolError(m)),m)
 def test_cloud_changed_not_relogin(self):
  m=app.plain_error(ToolError('Cloud world changed since download; download a fresh copy. Nothing was uploaded.'))
  self.assertIn('changed after you downloaded it',m); self.assertNotIn('signed in',m)
 def test_real_auth_still_says_so(self):
  self.assertIn('sign in',app.plain_error(ToolError('xbox_signed_out')))
  self.assertIn('sign',app.plain_error(CodedError('xbox_cloud_denied','HTTP 401')))
 def test_timeout_not_auth(self):
  m=app.plain_error(CodedError('xbox_broker_timeout','did not answer'))
  self.assertIn('not a sign-in problem',m)

class Flow(unittest.TestCase):
 def setUp(self):
  self.saved=dict(app.SESSION); self.state=dict(app.STATE); self.data=app.DATA
  self.tmp=tempfile.TemporaryDirectory(); app.DATA=Path(self.tmp.name)
  st=FakeStorage(); files=world(); atoms=[]
  for i,(n,d) in enumerate(sorted(files.items())):
   a=str(uuid.uuid4()).upper(); st.blobs[a]=d; atoms.append({'name':n,'atom':a+',binary','size':len(d)})
  st.manifests['WORLDx,savedgame']={'atoms':atoms}
  app.SESSION.update(storage=st,broker=None,target=None,container='WORLDx,savedgame',
   manifest={'atoms':atoms},etag='e1',container_record={'fileName':'WORLDx,savedgame'},
   files=files,atom_names={},embedded=False,unknown_atoms=[],pending_files=None,
   import_files=None,pending_kind=None,edited=None,level_data=files['level.dat'])
  app.STATE.update(backup='/tmp/fake',pendingSend=None,pendingKind=None)
 def tearDown(self):
  app.SESSION.clear(); app.SESSION.update(self.saved)
  app.STATE.clear(); app.STATE.update(self.state); app.DATA=self.data; self.tmp.cleanup()
 def attach(self,data):
  return app.preview_moblab({'preset':'custom_pack',
   'pack_data':base64.b64encode(data).decode()})
 def test_second_pack_after_verified_send(self):
  self.attach(pack()); self.assertTrue(app.send_import(True)['verified'])
  # session adopted our own send: no "cloud changed", no relogin
  self.attach(pack(RP,'resources','Tex',module='bbbbbbbb-cccc-4ddd-8eee-ffffffffffff'))
  self.assertTrue(app.send_import(True)['verified'])
  self.assertEqual(json.loads(app.SESSION['files']['world_behavior_packs.json'])[0]['pack_id'],BP)
  self.assertEqual(json.loads(app.SESSION['files']['world_resource_packs.json'])[0]['pack_id'],RP)
  self.assertTrue(app.STATE['backup'])
 def test_pending_pack_chained_not_overwritten(self):
  self.attach(pack())
  r=self.attach(pack(RP,'resources','Tex',module='bbbbbbbb-cccc-4ddd-8eee-ffffffffffff'))
  self.assertIn('Built on the pending send',' '.join(r['changes']))
  f=app.SESSION['pending_files']
  self.assertTrue(any(n.startswith('behavior_packs/') for n in f))
  self.assertTrue(any(n.startswith('resource_packs/') for n in f))
 def test_dead_broker_reconnects_same_target(self):
  class Broker:
   stream=None
   def close(self): pass
  class Ident:
   def validate(self): raise ToolError('Native broker session is not authenticated')
  st=FakeStorage(); st.identity=Ident()
  target={'xuid':'123','scid':'s','pfn':'p'}
  app.SESSION.update(storage=st,broker=Broker(),target=target)
  fresh=mock.Mock(); fresh.stream=object(); new=FakeStorage()
  with mock.patch.object(app,'broker_for',return_value=fresh) as bf, \
       mock.patch.object(app,'Storage',return_value=new), \
       mock.patch.object(app,'Transport'), \
       mock.patch.object(app.native_bridge,'NativeIdentity'):
   app.require_connection()
  bf.assert_called_once_with(target); self.assertIs(app.SESSION['storage'],new)

class Version(unittest.TestCase):
 def test_version(self):
  self.assertEqual(app.VERSION,'1.0.42'); self.assertIn('v1.0.42',HTML)
  self.assertIn('## 1.0.40 additions',(ROOT/'README.md').read_text(encoding='utf-8'))
  for p in ('desktop/WockcraftShell/Program.cs','desktop/WockcraftShell/WockcraftShell.csproj','.github/workflows/build-windows-exe.yml'):
   self.assertIn('1.0.42',(ROOT/p).read_text(encoding='utf-8'))
if __name__=='__main__': unittest.main()
