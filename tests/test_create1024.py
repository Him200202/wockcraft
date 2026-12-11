"""1.0.24: CreateSavedGame sends no If-Match (live HTTP 412 fix)."""
import sys, unittest, uuid
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'engine'))
from engine import app
from engine.xbox_cloud import errors
from engine.xbox_cloud.storage import Storage
from engine.xbox_cloud.transport import ServiceError
HTML=(Path(__file__).resolve().parent.parent/'ui/index.html').read_text(encoding='utf-8')

class CreateTests(unittest.TestCase):
    def _storage(self):
        st=Storage.__new__(Storage); st.update_method='PUT'; st.calls=[]
        st.call=lambda method,suffix='',**k: st.calls.append((method,suffix,k)) or 'ok'
        return st
    def _manifest(self):
        return {'atoms':[{'name':'level.dat','atom':str(uuid.uuid4())+',binary','size':3}]}
    def test_create_omits_if_match(self):
        st=self._storage(); name=str(uuid.uuid4())
        st.create({'fileName':name+',savedgame','displayName':'Imported'}, self._manifest())
        method,suffix,k=st.calls[0]
        self.assertEqual(method,'PUT'); self.assertTrue(suffix.startswith('/savedgames/'+name+'?'))
        self.assertEqual(k['stage'],'CreateSavedGame')
        self.assertNotIn('If-Match', k.get('extra') or {})
        self.assertEqual(len(k['body']['atoms']),1)
        self.assertNotIn(',binary', k['body']['atoms'][0]['atom'])
    def test_update_still_sends_real_etag(self):
        st=self._storage()
        st.update({'fileName':str(uuid.uuid4())+',savedgame'}, self._manifest(), 'real-etag')
        self.assertEqual(st.calls[0][2]['extra'], {'If-Match':'real-etag'})
    def test_live_412_is_create_refused_not_download_again(self):
        e=ServiceError('CreateSavedGame',412,2008,'The requested file does not have an ETag that matches the If-Match header.')
        self.assertEqual(errors.classify(e)[0],'xbox_create_refused')
        msg=app.plain_error(e)
        self.assertIn('refused to create the new world',msg)
        self.assertIn('No existing world was replaced',msg)
        self.assertNotIn('Download it again',msg); self.assertNotIn('changed after you downloaded',msg)
    def test_update_412_still_cloud_changed(self):
        e=ServiceError('UpdateSavedGame',412,2008)
        self.assertEqual(errors.classify(e)[0],'xbox_cloud_changed')
    def test_seeded_uses_same_create_path(self):
        src=(Path(__file__).resolve().parent.parent/'engine/app.py').read_text(encoding='utf-8')
        seeded=src[src.index('def send_seeded'):]
        self.assertIn('unavailable', seeded[:900])
    def test_version(self):
        self.assertEqual(app.VERSION,'1.0.42'); self.assertIn('v1.0.42',HTML)
if __name__=='__main__': unittest.main()
