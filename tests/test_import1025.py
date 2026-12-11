"""1.0.25: the invisible-import fix.

Professor's 1.0.24 standalone import was accepted and read back by
Connected Storage ("New world created on Xbox"), then Minecraft
showed no new world. Root causes in the old code: raw .mcworld bytes
(no Xbox atom wrapper), literal atom names (no EMBEDDED_<sha1>), and
a plain-UUID container instead of WORLD<base64(internal ID)>. These
tests pin the real format for imports and seeded worlds, the
post-create container diagnostic, and that downloaded layouts --
untouched and opaque atoms included -- still round-trip.
"""
import base64
import re
import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'engine'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine import app, minecraft
from engine.xbox_cloud.common import ToolError
from test_import1017 import FakeStorage, world_files

HTML = (Path(__file__).resolve().parent.parent / 'ui/index.html').read_text()
PREFIX = bytes.fromhex("00020000000001000000000000")  # 13 bytes


class WrapperTests(unittest.TestCase):
    def test_root_and_db_paths(self):
        blob = minecraft.wrap_xbox_atom("level.dat", b"INNER")
        # The proven 1.0.18 bytes: prefix + 00 09 spelled as the
        # 13-byte prefix (ending 00) + one-byte length 09.
        self.assertEqual(blob, PREFIX + b"\x09level.datINNER")
        self.assertEqual(blob[:14].hex(), "0002000000000100000000000009")
        db = minecraft.wrap_xbox_atom("db/000003.log", b"\x00\x01")
        self.assertEqual(db, PREFIX + bytes([13]) + b"db/000003.log\x00\x01")
        self.assertEqual(minecraft.unwrap_xbox_atom(db),
                         ("db/000003.log", b"\x00\x01"))

    def test_idempotent_and_rewrap(self):
        blob = minecraft.wrap_xbox_atom("db/CURRENT", b"MANIFEST-000002\n")
        self.assertEqual(minecraft.wrap_xbox_atom("db/CURRENT", blob), blob)
        moved = minecraft.wrap_xbox_atom("db/LOG", blob)
        self.assertEqual(minecraft.unwrap_xbox_atom(moved),
                         ("db/LOG", b"MANIFEST-000002\n"))

    def test_raw_files_are_not_wrapped_atoms(self):
        self.assertIsNone(minecraft.unwrap_xbox_atom(b"MANIFEST-000002\n"))
        self.assertIsNone(minecraft.unwrap_xbox_atom(PREFIX + b"\x09short"))
        self.assertIsNone(minecraft.unwrap_xbox_atom(b""))

    def test_utf8_and_path_limit(self):
        path = "behavior_packs/café/manifest.json"
        blob = minecraft.wrap_xbox_atom(path, b"{}")
        self.assertEqual(blob[13], len(path.encode("utf-8")))
        self.assertEqual(minecraft.unwrap_xbox_atom(blob), (path, b"{}"))
        with self.assertRaises(minecraft.MinecraftError) as cm:
            minecraft.wrap_xbox_atom("x" * 256, b"data")
        self.assertIn("Nothing was uploaded", str(cm.exception))


class ContainerNameTests(unittest.TestCase):
    def test_evidenced_example(self):
        # Open-source Xbox downloader evidence: this internal ID is
        # what WORLDKzY4MVpUNUthZ0E9 decodes to.
        self.assertEqual(app.new_world_container_name("+681ZT5KagA="),
                         "WORLDKzY4MVpUNUthZ0E9,savedgame")

    def test_generated_shape(self):
        for _ in range(50):
            name = app.new_world_container_name()
            m = re.fullmatch(r"WORLD([A-Za-z0-9+/]{16}),savedgame", name)
            self.assertIsNotNone(m, name)
            internal = base64.b64decode(m.group(1)).decode("ascii")
            self.assertEqual(len(internal), 12)
            self.assertTrue(internal.endswith("="))
            self.assertNotIn("/", internal)


class SendBase(unittest.TestCase):
    def setUp(self):
        self._saved = dict(app.SESSION)
        self._state = dict(app.STATE)
        app.SESSION.update(storage=FakeStorage(), container=None,
                           manifest=None, etag=None, container_record=None,
                           files={}, atom_names={}, embedded=False,
                           unknown_atoms=[], import_files=None,
                           pending_files=None, pending_seeded=None,
                           pending_kind=None, pending_import=False)
        app.STATE.update(backup=None, stage="download", error=None)

    def tearDown(self):
        app.SESSION.clear(); app.SESSION.update(self._saved)
        app.STATE.clear(); app.STATE.update(self._state)

    def _import(self, files):
        app.SESSION["import_files"] = files
        app.SESSION["pending_files"] = files
        app.set_pending_send("files", "Imported world", import_world=True)

    def _downloaded(self, name="WORLDold,savedgame", display="Old"):
        storage = app.SESSION["storage"]
        manifest = {"atoms": [{"name": app.embedded_atom_name("level.dat"),
                               "atom": str(uuid.uuid4()) + ",binary",
                               "size": 10}]}
        app.SESSION.update(container=name, manifest=manifest, etag="e1",
                           container_record={"fileName": name,
                                             "displayName": display})
        storage.manifests[name] = manifest
        app.STATE["backup"] = "/tmp/fake-backup"
        return storage

    def _blobs_by_logical(self, storage, manifest):
        out = {}
        for a in manifest["atoms"]:
            blob = storage.blobs[a["atom"].split(",")[0]]
            unwrapped = minecraft.unwrap_xbox_atom(blob)
            self.assertIsNotNone(unwrapped, a["name"])
            self.assertEqual(a["name"], app.embedded_atom_name(unwrapped[0]))
            out[unwrapped[0]] = unwrapped[1]
        return out


class StandaloneImportTests(SendBase):
    def test_full_real_format_and_diagnostic(self):
        files = world_files("Bikini Test")
        files.update({"db/MANIFEST-000002": b"manifest-bytes",
                      "db/000003.log": b"log-bytes",
                      "world_icon.jpeg": b"\xff\xd8\xfficon",
                      "world_resource_packs.json": b"[]",
                      "levelname.txt": b"Stale Old Name"})
        self._import(files)
        result = app.send_import(True)
        storage = app.SESSION["storage"]
        container, manifest = storage.created[0]
        self.assertRegex(container["fileName"],
                         r"^WORLD[A-Za-z0-9+/]{16},savedgame$")
        self.assertEqual(container["displayName"], "Bikini Test")
        payloads = self._blobs_by_logical(storage, manifest)
        expected = dict(files, **{"levelname.txt": b"Bikini Test"})
        self.assertEqual(payloads, expected)
        # Diagnostic: index listed again, new record shown exactly.
        self.assertEqual(storage.list_calls, 1)
        diag = result["diagnostic"]
        self.assertTrue(diag["listed"])
        self.assertEqual(diag["record"]["fileName"], container["fileName"])
        self.assertEqual(diag["record"]["displayName"], "Bikini Test")
        self.assertIn(container["fileName"], diag["text"])
        self.assertIn("%d atoms" % len(expected), diag["text"])
        # Adopted session holds wrapped Xbox atoms, so a later edit
        # can never send raw .mcworld bytes back.
        self.assertTrue(app.SESSION["embedded"])
        self.assertEqual(
            minecraft.unwrap_xbox_atom(app.SESSION["files"]["level.dat"]),
            ("level.dat", files["level.dat"]))
        self.assertEqual(app.SESSION["atom_names"]["db/000003.log"],
                         app.embedded_atom_name("db/000003.log"))

    def test_missing_levelname_is_created(self):
        self._import(world_files("No Levelname"))
        app.send_import(True)
        storage = app.SESSION["storage"]
        payloads = self._blobs_by_logical(storage, storage.created[0][1])
        self.assertEqual(payloads["levelname.txt"], b"No Levelname")

    def test_diagnostic_says_plainly_when_not_listed(self):
        self._import(world_files())
        app.SESSION["storage"].list_containers = lambda: ([], [])
        result = app.send_import(True)
        self.assertTrue(result["created"])  # atoms still read back
        self.assertFalse(result["diagnostic"]["listed"])
        self.assertIn("does NOT show", result["diagnostic"]["text"])
        self.assertIn("may not show it", result["diagnostic"]["text"])

    def test_diagnostic_listing_failure_never_undoes_create(self):
        self._import(world_files())

        def boom():
            raise ToolError("index unavailable")
        app.SESSION["storage"].list_containers = boom
        result = app.send_import(True)
        self.assertTrue(result["verified"] and result["created"])
        self.assertFalse(result["diagnostic"]["listed"])
        self.assertIn("could not be checked", result["diagnostic"]["text"])

    def test_overlong_path_refused_before_upload(self):
        files = world_files()
        files["behavior_packs/" + "x" * 250 + ".json"] = b"{}"
        self._import(files)
        with self.assertRaises(ToolError) as cm:
            app.send_import(True)
        self.assertIn("Nothing was uploaded", str(cm.exception))
        self.assertEqual(app.SESSION["storage"].blobs, {})
        self.assertEqual(app.SESSION["storage"].created, [])


class ReplaceTests(SendBase):
    def test_import_replacing_downloaded_world_is_wrapped(self):
        storage = self._downloaded()
        app.SESSION.update(embedded=True,
                           atom_names={"level.dat":
                                       app.embedded_atom_name("level.dat")},
                           files={})
        files = world_files("Replacement")
        files["db/MANIFEST-000002"] = b"m"
        self._import(files)
        result = app.send_import(True)
        self.assertEqual(storage.created, [])
        container, manifest, _etag = storage.updated[0]
        self.assertEqual(container["displayName"], "Replacement")
        payloads = self._blobs_by_logical(storage, manifest)
        self.assertEqual(payloads["levelname.txt"], b"Replacement")
        self.assertEqual(payloads["level.dat"], files["level.dat"])
        self.assertEqual(result["backup"], "/tmp/fake-backup")

    def test_derived_embedded_edit_preserves_atoms(self):
        storage = self._downloaded()
        level = minecraft.wrap_xbox_atom(
            "level.dat", world_files("Downloaded")["level.dat"])
        current = minecraft.wrap_xbox_atom("db/CURRENT", b"MANIFEST-000002\n")
        opaque_name = "EMBEDDED_" + "b" * 40
        opaque = b"\xde\xad\xbe\xef opaque pack atom"
        scanned = "EMBEDDED_" + "a" * 40  # content-scanned level.dat
        original = {"level.dat": level, "db/CURRENT": current,
                    opaque_name: opaque}
        app.SESSION.update(
            embedded=True, files=dict(original),
            atom_names={"level.dat": scanned,
                        "db/CURRENT": app.embedded_atom_name("db/CURRENT"),
                        opaque_name: opaque_name})
        pending = dict(original)
        pending["world_resource_packs.json"] = b"[]"  # new raw file
        app.SESSION["pending_files"] = pending
        app.set_pending_send("files", "Rescue edit")
        app.send_import(True)
        _container, manifest, _etag = storage.updated[0]
        blobs = {a["name"]: storage.blobs[a["atom"].split(",")[0]]
                 for a in manifest["atoms"]}
        self.assertEqual(blobs[scanned], level)       # not double-wrapped
        self.assertEqual(blobs[opaque_name], opaque)  # byte-for-byte
        self.assertEqual(
            minecraft.unwrap_xbox_atom(
                blobs[app.embedded_atom_name("world_resource_packs.json")]),
            ("world_resource_packs.json", b"[]"))
        # A derived edit never invents atoms the container lacked.
        self.assertNotIn(app.embedded_atom_name("levelname.txt"), blobs)

    def test_derived_literal_layout_stays_literal(self):
        storage = self._downloaded(name="old,savedgame")
        files = world_files("Literal")
        app.SESSION.update(embedded=False, files=dict(files), atom_names={})
        app.SESSION["pending_files"] = files
        app.set_pending_send("files", "Rescue edit")
        app.send_import(True)
        _container, manifest, _etag = storage.updated[0]
        self.assertEqual({a["name"] for a in manifest["atoms"]}, set(files))


class SeededTests(SendBase):
    def test_seeded_world_real_format_and_diagnostic(self):
        app.preview_seeded_world({"seed": "777", "name": "Fresh Seed"})
        result = app.send_seeded(True)
        storage = app.SESSION["storage"]
        container, manifest = storage.created[0]
        self.assertRegex(container["fileName"],
                         r"^WORLD[A-Za-z0-9+/]{16},savedgame$")
        self.assertEqual(container["displayName"], "Fresh Seed")
        payloads = self._blobs_by_logical(storage, manifest)
        self.assertEqual(set(payloads), {"level.dat", "levelname.txt"})
        self.assertEqual(payloads["levelname.txt"], b"Fresh Seed")
        self.assertEqual(minecraft.world_summary(payloads["level.dat"])["seed"],
                         777)
        self.assertTrue(result["diagnostic"]["listed"])


class VersionAndUiTests(unittest.TestCase):
    def test_version_and_diagnostic_ui(self):
        self.assertEqual(app.VERSION, '1.0.25')
        self.assertIn('v1.0.25', HTML)
        self.assertIn('j.diagnostic', HTML)
        self.assertIn('check it is in your worlds', HTML)
        self.assertEqual(HTML.count(">Send to Xbox</button>"), 1)


if __name__ == '__main__':
    unittest.main()
