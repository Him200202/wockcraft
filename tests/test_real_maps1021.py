"""1.0.21: map pictures are each seed's real cubiomes biome map."""
import hashlib, struct, sys, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parent.parent
sys.path.insert(0,str(ROOT)); sys.path.insert(0,str(ROOT/'engine'))
from engine import app
HTML=(ROOT/'ui'/'index.html').read_text()

def jpeg_size(b):
    i=2
    while i < len(b)-9:
        if b[i]!=0xFF: i+=1; continue
        m=b[i+1]
        if m in (0xC0,0xC1,0xC2):
            h,w=struct.unpack('>HH',b[i+5:i+9]); return w,h
        if m in (0xD8,0xD9) or 0xD0<=m<=0xD7: i+=2; continue
        i+=2+struct.unpack('>H',b[i+2:i+4])[0]
    return None

class RealMapTests(unittest.TestCase):
    def test_all_59_distinct_real_renders(self):
        e=[x for x in app.seeds_catalog()['entries'] if x['kind']=='seed']; self.assertEqual(len(e),59)
        hashes=set()
        for x in e:
            self.assertEqual(x['imageKind'],'computed biome render')
            f=ROOT/'ui'/x['image'].lstrip('/'); b=f.read_bytes()
            self.assertEqual(jpeg_size(b),(1280,720),x['seed'])
            self.assertGreater(len(b),30000,x['seed'])  # detailed map, not clip-art
            hashes.add(hashlib.sha256(b).hexdigest())
        self.assertEqual(len(hashes),59)
        self.assertEqual(len(list((ROOT/'ui'/'art'/'maps').glob('*.jpg'))),59)
    def test_renderer_and_credit_and_no_clipart(self):
        s=(ROOT/'scripts'/'render_seed_maps.py').read_text()
        for k in ('cubiomes','gen_biomes','get_spawn','2560x1440'): self.assertIn(k,s)
        self.assertFalse((ROOT/'scripts'/'generate_map_art.py').exists())
        self.assertIn('computed biome render',HTML); self.assertIn('e.sourceUrl',HTML)
        self.assertNotIn('preview art',HTML)
        e=app.seeds_catalog()['entries']
        self.assertTrue(all(x['source'] for x in e))
        self.assertGreater(sum(bool(x['sourceUrl']) for x in e),40)
    def test_version(self):
        self.assertEqual(app.VERSION,'1.0.26'); self.assertIn('v1.0.26',HTML)
if __name__=='__main__': unittest.main()
