"""1.0.36: SETTINGS diagnostic downloads unsized atoms; hash = options.txt."""
import hashlib, sys, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from engine import app, minecraft
HTML=(ROOT/'ui/index.html').read_text(encoding='utf-8')
U=lambda i:'00000000-0000-4000-8000-%012d'%i
class Fake:
    def __init__(s,atoms): s.atoms,s.calls=atoms,[]
    def list_containers(s): return [{'fileName':'SETTINGS,savedgame'}],[]
    def manifest(s,n): return {'atoms':[{'name':n2,'atom':u,**({} if z is None else {'size':z})} for n2,u,z,d in s.atoms]},None
    def download(s,a): s.calls.append(a); return next(d for n,u,z,d in s.atoms if u==a)
    def __getattr__(s,n): raise AssertionError('write touched '+n)
class T(unittest.TestCase):
    def test_hash_is_options(self):
        self.assertEqual(hashlib.sha1(b'options.txt').hexdigest(),
            'edc81a17eb9eeb987698fa5ca845254e61b8eae2')
        self.assertEqual(app.logical_name_for_atom(
            'EMBEDDED_edc81a17eb9eeb987698fa5ca845254e61b8eae2'),'options.txt')
    def test_unsized_live_shape_downloads(self):
        data=minecraft.wrap_xbox_atom('options.txt',
            b'mp_username:SECRET\nskin_id:SECRET2\ngfx_gamma:1\n')
        f=Fake([('EMBEDDED_edc81a17eb9eeb987698fa5ca845254e61b8eae2',U(1),None,data)])
        r=app.settings_diagnostic(f)['report']
        self.assertEqual(f.calls,[U(1)])
        for x in ('size not in manifest','downloaded %d bytes'%len(data),
                  'logical path: options.txt','type: text','skin_id'):
            self.assertIn(x,r)
        for x in ('SECRET','mp_username','not downloaded'): self.assertNotIn(x,r)
    def test_known_oversize_skipped_and_truncation_reported(self):
        big=b'x'*(app.SETTINGS_MAX_ATOM_BYTES+10)
        f=Fake([('known',U(1),app.SETTINGS_MAX_ATOM_BYTES+1,b'never'),
                ('unsized',U(2),None,big)])
        r=app.settings_diagnostic(f)['report']
        self.assertEqual(f.calls,[U(2)]); self.assertIn('diagnostic cap',r)
        self.assertIn('analysed',r)
    def test_version(self):
        self.assertEqual(app.VERSION,'1.0.43'); self.assertIn('v1.0.43',HTML)
        self.assertIn('## 1.0.36 additions',(ROOT/'README.md').read_text(encoding='utf-8'))
if __name__=='__main__': unittest.main()
