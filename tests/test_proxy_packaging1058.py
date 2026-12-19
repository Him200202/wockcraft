"""1.0.58: Servers proxy must be in the shipped zip.

1.0.56/1.0.57 shipped without nethernet-proxy.exe: the proxy steps
added to .github/workflows/build-windows-exe.yml in the tree never
reached GitHub (tree-swap shipping does not update workflows), CI ran
the old workflow (no proxy build, verify list without the proxy), and
build_windows.bat only warned and skipped --add-binary. Join said
"Server proxy is missing".

These tests pin the fix: build_windows.bat builds the proxy itself via
scripts/build_proxy.ps1 and fails without it, bundles proxy+licences,
verifies _internal; package_windows_app.bat re-verifies after the
shell publish; the workflow verifies the final release zip.
"""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read(rel):
    return (ROOT / rel).read_text(encoding='utf-8')


class ProxyPackaging1058(unittest.TestCase):
    def test_build_bat_builds_proxy_and_fails_without_it(self):
        bat = read('scripts/build_windows.bat')
        self.assertIn('build_proxy.ps1', bat)
        self.assertIn('refusing to ship without the Servers proxy', bat)
        self.assertNotIn('WARNING: nethernet-proxy.exe missing', bat)
        self.assertNotIn('%PROXY_ARG%', bat)
        self.assertIn(
            '--add-binary "%ROOT%\\build_out\\proxy\\nethernet-proxy.exe;."',
            bat)
        for f in ('NETHERNETPROXY-LICENSE.txt',
                  'NETHERNETPROXY-THIRD-PARTY.md'):
            self.assertIn(f, bat)

    def test_build_proxy_ps1_pins_and_throws(self):
        ps1 = read('scripts/build_proxy.ps1')
        self.assertIn('refs/tags/v0.2.1', ps1)
        self.assertIn('go build', ps1)
        self.assertIn('-version', ps1)
        self.assertIn('throw', ps1)
        self.assertIn('THIRD_PARTY_NOTICES.md', ps1)

    def test_package_bat_reverifies_proxy(self):
        bat = read('scripts/package_windows_app.bat')
        self.assertIn('nethernet-proxy.exe', bat)
        self.assertIn('PACKAGE FAILED', bat)
        self.assertIn('NETHERNETPROXY-THIRD-PARTY.md', bat)

    def test_workflow_verifies_final_zip(self):
        wf = read('.github/workflows/build-windows-exe.yml')
        self.assertIn('Verify release zip contains Servers proxy', wf)
        self.assertIn('Wockcraft/_internal/nethernet-proxy.exe', wf)
        self.assertIn('Wockcraft/_internal/NETHERNETPROXY-LICENSE.txt', wf)
        self.assertIn(
            'Wockcraft/_internal/NETHERNETPROXY-THIRD-PARTY.md', wf)
        # zip verify comes after the zip is made
        self.assertLess(wf.index('Make the release zip'),
                        wf.index('Verify release zip contains'))

    def test_find_proxy_covers_frozen_internal(self):
        # ROOT is sys._MEIPASS (_internal) in the frozen build, and
        # find_proxy checks root/<binary> first.
        import sys
        sys.path.insert(0, str(ROOT))
        from engine import servers1056
        import tempfile, os
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / servers1056.PROXY_BINARY).write_bytes(b'x')
            self.assertEqual(
                servers1056.find_proxy(root, environ={}),
                root / servers1056.PROXY_BINARY)


if __name__ == '__main__':
    unittest.main()
