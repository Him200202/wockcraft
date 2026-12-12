"""1.0.46: approved full-resolution banner, carrier in sync, no text over it."""
import base64, os, re, struct, sys, unittest
from pathlib import Path

os.environ.setdefault('WOCKCRAFT_TOKEN', 'test-token-123')
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / 'engine'))
from engine import app

HTML = (ROOT / 'ui/index.html').read_text(encoding='utf-8')
BANNER = ROOT / 'ui/art/wockcraft-banner.jpg'


def jpeg_size(data):
    """(width, height) from the JPEG SOF marker, stdlib only."""
    assert data[:2] == b'\xff\xd8'
    i = 2
    while i < len(data) - 1:
        assert data[i] == 0xFF
        marker = data[i + 1]
        if marker in (0xC0, 0xC1, 0xC2):
            height, width = struct.unpack('>HH', data[i + 5:i + 9])
            return width, height
        if marker == 0xD9 or 0xD0 <= marker <= 0xD7:
            i += 2; continue
        i += 2 + struct.unpack('>H', data[i + 2:i + 4])[0]
    raise AssertionError('no JPEG SOF marker')


class Banner1046Tests(unittest.TestCase):
    def test_full_resolution_and_carrier_exact(self):
        data = BANNER.read_bytes()
        self.assertEqual(jpeg_size(data), (2352, 1008))
        carrier = (ROOT / 'ui/art/wockcraft-banner.jpg.b64').read_bytes()
        self.assertEqual(base64.b64decode(carrier, validate=True), data)

    def test_banner_is_image_only_no_text_over_it(self):
        m = re.search(r'<div class="wockcraft-banner">(.*?)</div>', HTML)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1),
                         '<img src="/art/wockcraft-banner.jpg" alt="">')

    def test_version(self):
        self.assertEqual(app.VERSION, '1.0.47')
        self.assertIn('v1.0.47', HTML)
        for q in ('desktop/WockcraftShell/Program.cs',
                  'desktop/WockcraftShell/WockcraftShell.csproj',
                  '.github/workflows/build-windows-exe.yml'):
            self.assertIn('1.0.47', (ROOT / q).read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
