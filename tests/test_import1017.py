"""1.0.17: standalone import -- a .mcworld goes to Xbox as a NEW
container without downloading an existing world first. Gated only
on sign-in + chosen game (SESSION['storage'] set)."""
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'engine'))
from engine import app, minecraft
from engine.minecraft import Tag, INT, LONG, BYTE, STRING
from engine.xbox_cloud.common import ToolError


def world_files(name="Imported World"):
    root = {"LevelName": Tag(STRING, name), "GameType": Tag(INT, 0),
            "Difficulty": Tag(INT, 2), "commandsEnabled": Tag(BYTE, 0),
            "LastPlayed": Tag(LONG, 1765000000), "RandomSeed": Tag(LONG, 42)}
    return {"level.dat": minecraft.build_level_dat(3, root),
            "db/CURRENT": b"MANIFEST-000002\n"}


class _Resp:
    def __init__(self, etag="e1"):
        self.headers = {"etag": etag}


class FakeStorage:
    """Minimal Connected Storage stand-in: atoms upload into memory,
    create/update record the index call, manifest reads it back."""

    def __init__(self):
        self.blobs = {}
        self.created = []
        self.updated = []
        self.locked = False
        self.manifests = {}
        self.containers = []
        self.list_calls = 0

        class Ident:
            def validate(self):
                pass
        self.identity = Ident()

    def acquire_lock(self):
        self.locked = True

    def release_lock(self, uploaded=False):
        self.locked = False

    def upload_atom(self, atom, data, progress, **k):
        self.blobs[atom] = bytes(data)

    def manifest(self, name):
        return self.manifests[name], _Resp()

    def download(self, atom):
        return self.blobs[atom.split(",")[0]]

    def create(self, container, manifest):
        self.created.append((container, manifest))
        self.manifests[container["fileName"]] = manifest
        self.containers.append(
            {"fileName": container["fileName"],
             "displayName": container.get("displayName"),
             "clientFileTime": "2026-12-10T20:00:00Z"})

    def list_containers(self):
        self.list_calls += 1
        return list(self.containers), []

    def update(self, container, manifest, etag):
        self.updated.append((container, manifest, etag))
        self.manifests[container["fileName"]] = manifest


class StandaloneImportTests(unittest.TestCase):
    def setUp(self):
        self._saved = dict(app.SESSION)
        self._state = dict(app.STATE)
        app.SESSION.update(storage=FakeStorage(), container=None,
                           manifest=None, etag=None, container_record=None,
                           files={}, atom_names={}, embedded=False,
                           unknown_atoms=[], import_files=None,
                           pending_files=None, level_data=None,
                           level_data_raw=None)
        app.STATE.update(backup=None, stage="download", error=None)

    def tearDown(self):
        app.SESSION.clear()
        app.SESSION.update(self._saved)
        app.STATE.clear()
        app.STATE.update(self._state)

    def _preview(self, files=None):
        files = files or world_files()
        app.SESSION["import_files"] = files
        app.SESSION["pending_files"] = files
        app.set_pending_send("files", "Imported world", import_world=True)
        return files

    def test_standalone_import_creates_new_container(self):
        files = self._preview()
        result = app.send_import(True)
        storage = app.SESSION["storage"]
        self.assertTrue(result["verified"])
        self.assertTrue(result["created"])
        self.assertIsNone(result["backup"])  # 1.0.51: no automatic backup
        self.assertEqual(len(storage.created), 1)
        container, manifest = storage.created[0]
        self.assertTrue(container["fileName"].endswith(",savedgame"))
        self.assertEqual(container["displayName"], "Imported World")
        # 1.0.25: real Xbox format -- WORLD... container, every file a
        # wrapped EMBEDDED_<sha1(path)> atom, levelname.txt ensured.
        self.assertTrue(container["fileName"].startswith("WORLD"))
        expected = dict(files)
        expected["levelname.txt"] = b"Imported World"
        self.assertEqual(
            {a["name"] for a in manifest["atoms"]},
            {app.embedded_atom_name(n) for n in expected})
        for logical, raw in expected.items():
            atom = next(a for a in manifest["atoms"]
                        if a["name"] == app.embedded_atom_name(logical))
            self.assertEqual(
                minecraft.unwrap_xbox_atom(
                    storage.blobs[atom["atom"].split(",")[0]]),
                (logical, raw))
        self.assertTrue(result["diagnostic"]["listed"])
        self.assertIn(container["fileName"], result["diagnostic"]["text"])
        # Session adopts the new container for later download/edit.
        self.assertEqual(app.SESSION["container"], container["fileName"])
        self.assertEqual(app.STATE["stage"], "done")

    def test_standalone_import_needs_sign_in(self):
        self._preview()
        app.SESSION["storage"] = None
        with self.assertRaises(ToolError) as cm:
            app.send_import(True)
        # require_connection raises the coded error; the HTTP handler
        # maps it to "Confirm your Xbox account first."
        self.assertIn("xbox_not_connected", str(cm.exception))
        self.assertIn("Confirm your Xbox account first.",
                      app.plain_error(cm.exception))

    def test_standalone_import_needs_a_file(self):
        with self.assertRaises(ToolError):
            app.send_import(True)

    def test_replace_path_still_used_when_world_downloaded(self):
        files = self._preview()
        storage = app.SESSION["storage"]
        old_manifest = {"atoms": [{"name": "level.dat",
                                    "atom": str(uuid.uuid4()) + ",binary",
                                    "size": 10}]}
        app.SESSION.update(container="old,savedgame", manifest=old_manifest,
                           etag="e1",
                           container_record={"fileName": "old,savedgame",
                                             "displayName": "Old"})
        storage.manifests["old,savedgame"] = old_manifest
        app.STATE["backup"] = "/tmp/fake-backup"
        result = app.send_import(True)
        self.assertTrue(result["verified"])
        self.assertEqual(storage.created, [])
        self.assertEqual(len(storage.updated), 1)
        self.assertIsNone(result["backup"])  # 1.0.51: none made

    def test_no_download_imports_as_new_world(self):
        # 1.0.51: no backup gate; without a downloaded world the
        # import creates a new container and replaces nothing.
        self._preview()
        app.SESSION.update(container=None, manifest=None, etag=None)
        app.STATE["backup"] = None
        result = app.send_import(True)
        self.assertTrue(result["created"])
        self.assertIsNone(result["backup"])

    def test_diagnostic_endpoint_serves_raw_level_dat(self):
        # Raw atom stashed after a failed parse is downloadable.
        raw = b"\x00\x02\x00\x00\x00\x00\x01\x00" + b"\x12" * 100
        app.SESSION["level_data_raw"] = raw
        self.assertEqual(app.level_diagnostic_bytes(), raw)
        path = app.save_level_diagnostic(raw)
        self.assertTrue(path and Path(path).read_bytes() == raw)


class VersionTests(unittest.TestCase):
    def test_version_1017(self):
        self.assertEqual(app.VERSION, "1.0.60")


if __name__ == "__main__":
    unittest.main()
