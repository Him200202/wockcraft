"""1.0.18: the real Xbox level.dat atom, solved from Professor's
diagnostic bytes -- wrapper prefix + ASCII filename + a normal
Bedrock level.dat. His file is NOT in the repo; every fixture here
is synthetic, built in the proven shape (14-byte prefix ending in
the filename length, "level.dat", version 10, NBT at offset 31).

Also: Seeds & Maps / Catalog standalone, and Add seeded world to
Xbox creating a NEW container without a download."""
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'engine'))
from engine import app, minecraft, worldtools
from engine.minecraft import (BYTE, INT, LONG, STRING, Tag, MinecraftError,
                              build_level_dat, parse_level_dat,
                              parse_level_dat_detailed, world_summary)
from engine.xbox_cloud.common import ToolError
from test_import1017 import FakeStorage

PREFIX = bytes.fromhex("0002000000000100000000000009")  # + "level.dat"


def root(name="Synthetic Wrapper World", mode=1):
    return {"LevelName": Tag(STRING, name), "GameType": Tag(INT, mode),
            "Difficulty": Tag(INT, 2), "commandsEnabled": Tag(BYTE, 0),
            "LastPlayed": Tag(LONG, 1765000000),
            "RandomSeed": Tag(LONG, -987654321),
            "StorageVersion": Tag(INT, 10), "Generator": Tag(INT, 1),
            "SpawnX": Tag(INT, 0), "SpawnY": Tag(INT, 64),
            "SpawnZ": Tag(INT, 0), "Time": Tag(LONG, 0),
            "Player": Tag(minecraft.COMPOUND, {
                "Pos": Tag(minecraft.LIST, (minecraft.DOUBLE,
                                            [Tag(minecraft.DOUBLE, 9.0),
                                             Tag(minecraft.DOUBLE, 70.0),
                                             Tag(minecraft.DOUBLE, 9.0)]))})}


def atom(name="Synthetic Wrapper World", mode=1, filename=b"level.dat"):
    prefix = (bytes.fromhex("000200000000010000000000")
              + struct.pack(">H", len(filename)) + filename)
    return prefix + build_level_dat(10, root(name, mode))


class WrapperTests(unittest.TestCase):
    def test_real_shape_parses(self):
        data = atom()
        self.assertEqual(data[:23], PREFIX + b"level.dat")
        d = parse_level_dat_detailed(data)
        version, parsed, trailing, declared, hb, offset, nlen = d
        self.assertEqual((version, trailing, offset), (10, b"", 31))
        self.assertEqual(declared, len(data) - 31)
        self.assertEqual(nlen, declared)
        self.assertEqual(hb, data[23:31])  # inner header only
        self.assertEqual(d.wrapper_prefix, data[:23])
        self.assertEqual(parsed["LevelName"].value,
                         "Synthetic Wrapper World")
        s = world_summary(data)
        self.assertEqual((s["gameType"], s["gameMode"], s["wrap"]),
                         (1, "Creative", "xbox-atom"))

    def test_byte_identical_rebuild_and_same_length_edit(self):
        data = atom()
        d = parse_level_dat_detailed(data)
        self.assertEqual(
            build_level_dat(d[0], d[1], d[2], header_bytes=d[4],
                            original_nbt_len=d[6],
                            wrapper_prefix=d.wrapper_prefix), data)
        new, changes = minecraft.apply_quick_options(
            data, {"gamemode": "survival"})
        self.assertEqual(new[:31], data[:31])  # wrapper + header verbatim
        self.assertEqual(len(new), len(data))
        self.assertEqual(world_summary(new)["gameType"], 0)
        self.assertTrue(any("wrapper preserved" in c for c in changes))

    def test_changed_length_updates_only_inner_length(self):
        data = atom()
        new, _ = minecraft.apply_quick_options(
            data, {"world_name": "A Much Longer Synthetic World Name"})
        self.assertEqual(new[:23], data[:23])       # prefix+name verbatim
        self.assertEqual(new[23:27], data[23:27])   # inner version verbatim
        self.assertEqual(struct.unpack("<I", new[27:31])[0], len(new) - 31)
        self.assertEqual(parse_level_dat(new)[1]["LevelName"].value,
                         "A Much Longer Synthetic World Name")
        self.assertEqual(parse_level_dat_detailed(new).wrapper_prefix,
                         data[:23])

    def test_level_dat_old_wrapper(self):
        data = atom(filename=b"level.dat_old")
        d = parse_level_dat_detailed(data)
        self.assertEqual(d.wrapper_prefix[-13:], b"level.dat_old")
        self.assertEqual(d[0], 10)

    def test_scan_without_filename(self):
        # Unknown prefix, no filename: plausible inner header + NBT
        # with world keys in the first 256 bytes still parses.
        data = b"\xde\xad\xbe\xef" * 5 + build_level_dat(10, root())
        d = parse_level_dat_detailed(data)
        self.assertEqual(d.wrapper_prefix, data[:20])
        self.assertEqual((d[0], d[5]), (10, 28))
        new, _ = minecraft.apply_quick_options(
            data, {"world_name": "Scanned And Renamed World"})
        self.assertEqual(new[:20], data[:20])
        self.assertEqual(struct.unpack("<I", new[24:28])[0], len(new) - 28)

    def test_teleport_preserves_wrapper(self):
        files = {"level.dat": atom(), "db/CURRENT": b"x\n"}
        new, _ = worldtools.teleport_player_to_spawn(files)
        self.assertEqual(new["level.dat"][:23], files["level.dat"][:23])
        self.assertEqual(parse_level_dat(new["level.dat"])[0], 10)

    def test_corrupt_wrapper_still_refused(self):
        data = PREFIX + b"level.dat" + struct.pack("<II", 10, 6) \
            + b"\x0a\x00\x00\xff\xff\xff"
        with self.assertRaises(MinecraftError) as cm:
            parse_level_dat(data)
        self.assertIn("nothing was changed", str(cm.exception))

    def test_plain_file_has_no_wrapper(self):
        d = parse_level_dat_detailed(build_level_dat(10, root()))
        self.assertEqual(d.wrapper_prefix, b"")
        self.assertIsNone(world_summary(build_level_dat(10, root()))["wrap"])


class SeededWorldTests(unittest.TestCase):
    def setUp(self):
        self._saved = dict(app.SESSION)
        self._state = dict(app.STATE)
        app.SESSION.update(storage=FakeStorage(), container=None,
                           manifest=None, etag=None, container_record=None,
                           files={}, atom_names={}, embedded=False,
                           unknown_atoms=[], import_files=None,
                           pending_files=None, pending_seeded=None,
                           pending_kind=None)
        app.STATE.update(backup=None, stage="download", error=None)

    def tearDown(self):
        app.SESSION.clear(); app.SESSION.update(self._saved)
        app.STATE.clear(); app.STATE.update(self._state)

    def test_preview_needs_no_download_or_sign_in(self):
        app.SESSION["storage"] = None
        r = app.preview_seeded_world(
            {"seed": "-123456789", "name": "Seeded Test",
             "mode": "survival"})
        self.assertEqual((r["levelName"], r["gameType"], r["wrap"]),
                         ("Seeded Test", 0, "xbox-atom"))
        self.assertEqual(r["seed"], -123456789)
        self.assertFalse(r["cheatsEnabled"])
        self.assertEqual(app.SESSION["pending_kind"], "seeded")
        raw = app.SESSION["pending_seeded"]["level.dat"]
        self.assertEqual(raw[:23], PREFIX + b"level.dat")
        self.assertEqual(parse_level_dat_detailed(raw)[5], 31)

    def test_creative_and_bad_inputs(self):
        r = app.preview_seeded_world({"seed": "42", "mode": "creative"})
        self.assertEqual((r["gameType"], r["levelName"]), (1, "Seed 42"))
        for body in ({"seed": "not-a-seed"}, {"seed": "1.5"},
                     {"seed": str(2 ** 63)}, {"seed": "1", "mode": "hardcore"}):
            with self.assertRaises(ToolError):
                app.preview_seeded_world(body)

    def test_send_creates_new_embedded_container(self):
        app.preview_seeded_world({"seed": "777", "name": "Fresh Seed",
                                  "mode": "survival"})
        result = app.send_pending(True)  # the single Send button path
        storage = app.SESSION["storage"]
        self.assertTrue(result["created"] and result["verified"])
        self.assertIsNone(result["backup"])
        container, manifest = storage.created[0]
        self.assertEqual(container["displayName"], "Fresh Seed")
        # 1.0.25: level.dat + levelname.txt, both wrapped EMBEDDED
        # atoms in a WORLD... container.
        self.assertEqual({a["name"] for a in manifest["atoms"]},
                         {app.embedded_atom_name("level.dat"),
                          app.embedded_atom_name("levelname.txt")})
        self.assertTrue(container["fileName"].startswith("WORLD"))
        level_atom = next(a for a in manifest["atoms"]
                          if a["name"] == app.embedded_atom_name("level.dat"))
        blob = storage.blobs[level_atom["atom"].split(",")[0]]
        self.assertEqual(world_summary(blob)["seed"], 777)
        self.assertTrue(app.SESSION["embedded"])

    def test_seeded_never_replaces_downloaded_world(self):
        storage = app.SESSION["storage"]
        app.SESSION.update(container="old,savedgame",
                           manifest={"atoms": []}, etag="e1",
                           container_record={"fileName": "old,savedgame",
                                             "displayName": "Old"})
        app.STATE["backup"] = "/tmp/fake-backup"
        app.preview_seeded_world({"seed": "5", "name": "Brand New"})
        result = app.send_seeded(True)
        self.assertTrue(result["created"])
        self.assertEqual(storage.updated, [])
        self.assertEqual(len(storage.created), 1)
        self.assertNotEqual(storage.created[0][0]["fileName"],
                            "old,savedgame")

    def test_send_needs_sign_in(self):
        app.preview_seeded_world({"seed": "5"})
        app.SESSION["storage"] = None
        with self.assertRaises(ToolError) as cm:
            app.send_seeded(True)
        self.assertIn("xbox_not_connected", str(cm.exception))

    def test_standalone_ui(self):
        html = (Path(__file__).resolve().parent.parent
                / "ui" / "index.html").read_text()
        self.assertIn("STANDALONE_TABS=['worlds','seeds']", html)
        self.assertIn("Add seeded world to Xbox [experimental]", html)
        self.assertIn("data-requires-world", html)
        self.assertIn("/api/seeds/add-preview", html)
        self.assertEqual(html.count(">Send to Xbox</button>"), 1)
        self.assertNotIn("panel-catalog", html)  # removed in 1.0.19
        self.assertIn("Standalone", app.seeds_catalog()["guidance"])


class VersionTests(unittest.TestCase):
    def test_version_1018(self):
        self.assertEqual(app.VERSION, "1.0.25")
        html = (Path(__file__).resolve().parent.parent
                / "ui" / "index.html").read_text()
        self.assertIn("v1.0.25", html)


if __name__ == "__main__":
    unittest.main()
