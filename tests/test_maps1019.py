"""1.0.19: Catalog + proof cards removed, Seeds & Maps is a full
visual map menu, and Send to Xbox auto-previews current edits."""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'engine'))
from engine import app, minecraft  # noqa: E402
from engine.minecraft import INT, LONG, STRING, Tag, build_level_dat  # noqa: E402

HTML = (ROOT / 'ui' / 'index.html').read_text()


def level():
    return build_level_dat(10, {
        "LevelName": Tag(STRING, "Send Test"), "GameType": Tag(INT, 0),
        "Difficulty": Tag(INT, 2), "RandomSeed": Tag(LONG, 42),
        "Generator": Tag(INT, 1), "SpawnX": Tag(INT, 0),
        "SpawnY": Tag(INT, 64), "SpawnZ": Tag(INT, 0),
        "Time": Tag(LONG, 0), "StorageVersion": Tag(INT, 10)})


class MapMenuTests(unittest.TestCase):
    def test_every_map_has_image_name_seed(self):
        j = app.seeds_catalog()
        self.assertEqual(len(j["entries"]), 72)
        seeds=[e for e in j["entries"] if e["kind"]=="seed"]
        self.assertEqual(len({e["seed"] for e in seeds}), len(seeds))
        for e in seeds:
            self.assertTrue(e["name"] and e["category"] and e["highlights"])
            f = ROOT / 'ui' / e["image"].lstrip('/')
            self.assertTrue(f.is_file(), e["image"])
            self.assertGreater(f.stat().st_size, 2000)
            self.assertEqual(f.read_bytes()[:2], b'\xff\xd8')  # JPEG
            self.assertTrue(-2**63 <= int(e["seed"]) < 2**63)
        self.assertIn("not screenshots", j["guidance"])

    def test_menu_ui(self):
        for hook in ('map-grid', 'map-card', 'seedDetail', 'showSeedDetail',
                     'data-map', 'Add seeded world to Xbox [experimental]',
                     'Copy seed', "STANDALONE_TABS=['worlds','seeds']"):
            self.assertIn(hook, HTML)
        self.assertIn("/art/maps/", (ROOT / 'engine' / 'app.py').read_text())

    def test_catalog_and_proof_gone_pack_on_worlds(self):
        for gone in ('panel-catalog', 'tab-catalog', 'loadCatalog',
                     'proofCard', 'proof-card', 'Download proof'):
            self.assertNotIn(gone, HTML)
        self.assertFalse((ROOT / 'engine' / 'proof.py').exists())
        self.assertFalse(hasattr(app, 'catalog'))
        worlds = HTML[HTML.index('id="panel-worlds"'):
                      HTML.index('id="panel-world"')]
        self.assertIn('id="packFile"', worlds)
        self.assertIn('id="listPacks"', worlds)
        self.assertEqual(HTML.count(">Send to Xbox</button>"), 1)


class SendAutoPreviewTests(unittest.TestCase):
    def setUp(self):
        self.saved = (dict(app.SESSION), dict(app.STATE))
        app.SESSION.update(level_data=level(), edited=None,
                           pending_kind=None)
        app.STATE.update(pendingSend=None, changes=[])

    def tearDown(self):
        app.SESSION.clear(); app.SESSION.update(self.saved[0])
        app.STATE.clear(); app.STATE.update(self.saved[1])

    def test_preview_queues_pending(self):
        app.preview_edit({"gamemode": "creative"})
        self.assertEqual(app.SESSION['pending_kind'], 'edit')
        self.assertEqual(app.STATE['pendingSend'], 'World edit')

    def test_send_without_preview_recompiles_then_sends(self):
        # Professor's exact dead end: downloaded world, edits typed,
        # Preview never pressed, Send to Xbox.
        with mock.patch.object(app, 'send_back',
                               return_value={'verified': True}) as send:
            r = app.send_pending(True, {"gamemode": "creative"})
        self.assertEqual(r, {'verified': True})
        send.assert_called_once_with(True)
        edited = minecraft.parse_level_dat(app.SESSION['edited'])[1]
        self.assertEqual(edited["GameType"].value, 1)  # current edits in
        self.assertIsNone(app.SESSION['pending_kind'])  # cleared after

    def test_send_with_nothing_at_all_is_plain(self):
        app.SESSION['level_data'] = None
        with self.assertRaises(Exception) as cm:
            app.send_pending(True, {})
        self.assertIn("Seeds & Maps", str(cm.exception))
        self.assertNotIn("preview an edit first", str(cm.exception))

    def test_ui_auto_preview_and_obvious_button(self):
        self.assertIn("Preview edits — recompile save", HTML)
        self.assertIn("collectEditOptions", HTML)
        self.assertIn("Recompiling current edits…", HTML)
        self.assertIn("hasUnsavedEdits()||!pendingSendLabel", HTML)


class VersionTests(unittest.TestCase):
    def test_version(self):
        self.assertEqual(app.VERSION, "1.0.25")
        self.assertIn("v1.0.25", HTML)


if __name__ == '__main__':
    unittest.main()
