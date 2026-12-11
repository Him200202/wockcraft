"""1.0.15: level.dat length mismatch / trailing bytes are tolerated, never
a refusal on their own; the header version is kept and trailing bytes are
preserved byte-for-byte on write. Only genuinely unreadable NBT is refused.
"""
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'engine'))
from engine import app, minecraft
from engine.minecraft import (BYTE, INT, LONG, STRING, Tag,
                              MinecraftError, build_level_dat,
                              parse_level_dat, parse_level_dat_full,
                              world_summary)
from engine import worldtools


def level(version=10, name="Tolerant World"):
    root = {"LevelName": Tag(STRING, name), "GameType": Tag(INT, 0),
            "Difficulty": Tag(INT, 2), "commandsEnabled": Tag(BYTE, 0),
            "LastPlayed": Tag(LONG, 1765000000), "RandomSeed": Tag(LONG, 42),
            "SpawnX": Tag(INT, 0), "SpawnY": Tag(INT, 64), "SpawnZ": Tag(INT, 0),
            "Player": Tag(minecraft.COMPOUND, {
                "Pos": Tag(minecraft.LIST, (minecraft.DOUBLE,
                                            [Tag(minecraft.DOUBLE, 100.0),
                                             Tag(minecraft.DOUBLE, 65.0),
                                             Tag(minecraft.DOUBLE, 200.0)]))})}
    return build_level_dat(version, root)


def with_header(data, version=None, declared=None):
    """Rewrite the 8-byte header, keeping the payload bytes as-is."""
    v, _root = parse_level_dat(data) if declared is None else (None, None)
    old_v, old_len = struct.unpack("<II", data[:8])
    return struct.pack("<II",
                       old_v if version is None else version,
                       old_len if declared is None else declared) + data[8:]


class TolerantParseTests(unittest.TestCase):
    def test_trailing_bytes_parse_and_survive_edit(self):
        trailing = b"\x00\x01\x02trailing-bytes"
        data = level() + trailing
        version, root, trail, declared = parse_level_dat_full(data)
        self.assertEqual((version, root["LevelName"].value, trail),
                         (10, "Tolerant World", trailing))
        self.assertEqual(declared, len(data) - 8 - len(trailing))
        # world_summary (list stage / editor) works on the trailing file.
        self.assertEqual(world_summary(data)["levelName"], "Tolerant World")
        # An edit keeps the version, writes the correct (NBT-only) length,
        # and preserves the trailing bytes verbatim.
        new, _changes = minecraft.apply_quick_options(
            data, {"gamemode": "creative"})
        v2, root2, trail2, _d2 = parse_level_dat_full(new)
        self.assertEqual((v2, root2["GameType"].value, trail2),
                         (10, 1, trailing))
        self.assertTrue(new.endswith(trailing))
        hdr_v, hdr_len = struct.unpack("<II", new[:8])
        self.assertEqual((hdr_v, hdr_len), (10, len(new) - 8 - len(trailing)))

    def test_declared_length_too_small(self):
        data = level()
        payload_len = len(data) - 8
        # Declared length 10 bytes short of the real NBT payload.
        short = with_header(data, declared=payload_len - 10)
        version, root, trail, _d = parse_level_dat_full(short)
        self.assertEqual((version, root["LevelName"].value, trail),
                         (10, "Tolerant World", b""))
        # 1.0.16: a same-length edit leaves the header bytes verbatim --
        # the game already accepts that header, so a wrong declared
        # length is not rewritten on its own. (1.0.15 corrected it.)
        new, _ = minecraft.apply_quick_options(short, {"gamemode": "creative"})
        self.assertEqual(new[:8], short[:8])
        self.assertEqual(parse_level_dat(new)[1]["GameType"].value, 1)
        # A length-changing edit rewrites only the length field, LE,
        # keeping the version bytes as read.
        renamed, _ = minecraft.apply_quick_options(
            short, {"world_name": "A Much Longer World Name Than Before"})
        self.assertEqual(renamed[:4], short[:4])
        self.assertEqual(struct.unpack("<I", renamed[4:8])[0], len(renamed) - 8)

    def test_declared_length_too_large(self):
        data = level()
        payload_len = len(data) - 8
        long_declared = with_header(data, declared=payload_len + 100)
        version, root, trail, _d = parse_level_dat_full(long_declared)
        self.assertEqual((version, root["LevelName"].value, trail),
                         (10, "Tolerant World", b""))
        new, _ = minecraft.apply_quick_options(long_declared, {})
        # 1.0.16: same-length edit, header bytes verbatim.
        self.assertEqual(new[:8], long_declared[:8])

    def test_mismatched_length_plus_trailing(self):
        # Declared length wrong AND trailing bytes after the NBT: only the
        # prefix parse can save this one.
        trailing = b"\xde\xad\xbe\xef"
        data = level() + trailing
        payload_len = len(data) - 8
        bad = with_header(data, declared=payload_len - 7)
        version, root, trail, _d = parse_level_dat_full(bad)
        self.assertEqual((version, root["LevelName"].value, trail),
                         (10, "Tolerant World", trailing))
        new, _ = minecraft.apply_quick_options(bad, {"gamemode": "creative"})
        self.assertTrue(new.endswith(trailing))
        self.assertEqual(parse_level_dat_full(new)[2], trailing)

    def test_old_and_new_header_versions_kept(self):
        for version in (3, 9, 10, 99):
            data = level(version=version) + b"\x00tail"
            new, _ = minecraft.apply_quick_options(
                data, {"gamemode": "creative"})
            v2, root2, trail2, _d = parse_level_dat_full(new)
            self.assertEqual((v2, root2["GameType"].value, trail2),
                             (version, 1, b"\x00tail"))

    def test_build_level_dat_trailing_sets_nbt_only_length(self):
        _v, root = parse_level_dat(level())
        out = build_level_dat(10, root, trailing=b"XYZ")
        self.assertTrue(out.endswith(b"XYZ"))
        hdr_v, hdr_len = struct.unpack("<II", out[:8])
        self.assertEqual(hdr_len, len(out) - 8 - 3)

    def test_truly_corrupt_nbt_still_refused(self):
        # Garbage after the header: no candidate parses, so it is refused
        # -- but for unreadable NBT, not for a length mismatch.
        data = struct.pack("<II", 10, 4) + b"\x0a\x00\x00\xff\xff\xff"
        with self.assertRaises(MinecraftError) as cm:
            parse_level_dat(data)
        self.assertNotIn("length mismatch", str(cm.exception))
        self.assertIn("nothing was changed", str(cm.exception))
        # And a truncated NBT (declared length honest, payload cut short).
        good = level()
        cut = good[: len(good) - 5]
        with self.assertRaises(MinecraftError):
            parse_level_dat(cut)

    def test_content_scan_accepts_mismatched_level_dat(self):
        # The Xbox EMBEDDED content scan (app.py) must find this world too.
        self.assertTrue(minecraft.is_level_dat(level() + b"\x00\x01"))
        self.assertEqual(
            minecraft.level_dat_root(
                with_header(level(), declared=1))["LevelName"].value,
            "Tolerant World")

    def test_teleport_preserves_trailing(self):
        trailing = b"\x00\x01\x02tail"
        files = {"level.dat": level() + trailing, "db/CURRENT": b"x\n"}
        new, _changes = worldtools.teleport_player_to_spawn(files)
        self.assertTrue(new["level.dat"].endswith(trailing))
        self.assertEqual(parse_level_dat_full(new["level.dat"])[2], trailing)


class VersionTests(unittest.TestCase):
    def test_version_1015(self):
        self.assertEqual(app.VERSION, "1.0.44")
        html = (Path(__file__).resolve().parent.parent / "ui" / "index.html").read_text(encoding='utf-8')
        self.assertIn("v1.0.44", html)


if __name__ == "__main__":
    unittest.main()
