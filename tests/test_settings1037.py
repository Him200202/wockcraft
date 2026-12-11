"""1.0.37: SETTINGS is not a world; versioned, uncacheable diagnostic.

Professor's live shape (2026-12-10): SETTINGS,savedgame, one atom
EMBEDDED_edc81a17... (sha1 options.txt), no size in the manifest.
"""
import sys, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; sys.path.insert(0,str(ROOT))
from engine import app, minecraft
HTML=(ROOT/'ui/index.html').read_text(encoding='utf-8')
ATOM='EMBEDDED_edc81a17eb9eeb987698fa5ca845254e61b8eae2'
U='00000000-0000-4000-8000-000000000001'
class Fake:
    def __init__(s,data=None,error=None): s.data,s.error,s.calls=data,error,[]
    def list_containers(s): return [{'fileName':'SETTINGS,savedgame'}],[]
    def manifest(s,n): return {'atoms':[{'name':ATOM,'atom':U}]},None  # no size: live shape
    def download(s,a):
        s.calls.append(a)
        if s.error: raise s.error
        return s.data
    def __getattr__(s,n): raise AssertionError('lock/write touched '+n)
class T(unittest.TestCase):
    def test_live_shape_versioned_and_downloaded(self):
        data=minecraft.wrap_xbox_atom('options.txt',
            b'mp_username:SECRET\nlast_skin_id:SECRET2\ngfx_gamma:1\n')
        f=Fake(data); r=app.settings_diagnostic(f)['report']
        self.assertTrue(r.startswith('Wockcraft 1.0.44 SETTINGS diagnostic'), r)
        self.assertEqual(f.calls,[U])
        for x in ('Container: SETTINGS,savedgame','Atoms: 1',ATOM,
                  'size not in manifest','downloaded %d bytes'%len(data),
                  'logical path: options.txt','last_skin_id'):
            self.assertIn(x,r)
        for x in ('SECRET','mp_username','not downloaded','gfx_gamma'):
            self.assertNotIn(x,r)
    def test_broker_download_failure_is_plain_in_report(self):
        r=app.settings_diagnostic(Fake(error=RuntimeError('broker pipe closed')))['report']
        self.assertTrue(r.startswith('Wockcraft 1.0.44'))
        self.assertIn('download failed',r)
    def test_settings_is_not_a_world(self):
        self.assertTrue(app.is_settings_container('SETTINGS,savedgame'))
        self.assertFalse(app.is_settings_container('WORLDabc,savedgame'))
        self.assertFalse(app.is_settings_container('SETTINGS2,savedgame'))
        self.assertFalse(app.is_settings_container(None))
        with self.assertRaises(Exception) as cm:
            app.download_world('SETTINGS,savedgame')
        self.assertIn('not a world',str(cm.exception))
        self.assertIn('Download SETTINGS diagnostic',str(cm.exception))
        self.assertNotIn('not recognised',str(cm.exception))
    def test_ui_and_cache(self):
        for x in ('data-settings-diagnostic','Download SETTINGS diagnostic',
                  'Not a world',"/api/settings-diagnostic?t=","cache:'no-store'",
                  'SETTINGS diagnostic failed:'):
            self.assertIn(x,HTML)
        # the SETTINGS row returns before any Download & edit button
        row=HTML[HTML.index('if(w.settings)'):HTML.index('data-c=')]
        self.assertNotIn('Download &amp; edit',row)
        src=(ROOT/'engine/app.py').read_text(encoding='utf-8')
        self.assertIn("self.send_header('Cache-Control', 'no-store')",src)
        self.assertIn('world.update(settings=True',src)
    def test_version(self):
        self.assertEqual(app.VERSION,'1.0.44'); self.assertIn('v1.0.44',HTML)
        self.assertIn('## 1.0.37 additions',(ROOT/'README.md').read_text(encoding='utf-8'))
        for p in ('desktop/WockcraftShell/Program.cs',
                  'desktop/WockcraftShell/WockcraftShell.csproj',
                  '.github/workflows/build-windows-exe.yml'):
            self.assertIn('1.0.44',(ROOT/p).read_text(encoding='utf-8'))
if __name__=='__main__': unittest.main()
