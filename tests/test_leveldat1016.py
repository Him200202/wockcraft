"""1.0.16: level.dat whose header reads version 512 / declared length
65536 with only 3068 bytes after the header is parsed, not refused.

Professor's live file header bytes are ``00 02 00 00 00 00 01 00``:
LE version 512 / length 65536, BE version 131072 / length 256 -- neither
length matches the payload, so the header cannot be trusted to locate
the NBT. The parser now tries LE and BE header readings, raw NBT at
offset 0, and scans the first 16 bytes for the root-compound marker,
accepting any header version when the NBT itself parses. Writes
preserve the original header bytes verbatim when the NBT length is
unchanged, and otherwise keep the version bytes as read and write the
correct LE length.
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
                              parse_level_dat_detailed, world_summary)
from engine import worldtools

# Professor's exact live header bytes: LE version 512, LE length 65536.
PROFESSOR_HEADER = bytes.fromhex("0002000000000100")


def root():
    return {"LevelName": Tag(STRING, "Weird Header World"),
            "GameType": Tag(INT, 0), "Difficulty": Tag(INT, 2),
            "commandsEnabled": Tag(BYTE, 0),
            "LastPlayed": Tag(LONG, 1765000000), "RandomSeed": Tag(LONG, 42),
            "SpawnX": Tag(INT, 0), "SpawnY": Tag(INT, 64), "SpawnZ": Tag(INT, 0),
            "Player": Tag(minecraft.COMPOUND, {
                "Pos": Tag(minecraft.LIST, (minecraft.DOUBLE,
                                            [Tag(minecraft.DOUBLE, 100.0),
                                             Tag(minecraft.DOUBLE, 65.0),
                                             Tag(minecraft.DOUBLE, 200.0)]))})}


def payload():
    """Raw NBT payload bytes (no header) for the world above."""
    return build_level_dat(10, root())[8:]


def level(version=10):
    return build_level_dat(version, root())


class WeirdHeaderTests(unittest.TestCase):
    def test_professor_header_512_65536_parses(self):
        # Header as read live, NBT straight after it at offset 8.
        data = PROFESSOR_HEADER + payload()
        version, parsed, trail, declared = parse_level_dat_full(data)
        self.assertEqual((version, parsed["LevelName"].value, trail, declared),
                         (512, "Weird Header World", b"", 65536))
        self.assertEqual(world_summary(data)["levelName"], "Weird Header World")

    def test_professor_header_edit_round_trip(self):
        data = PROFESSOR_HEADER + payload()
        new, _changes = minecraft.apply_quick_options(
            data, {"gamemode": "creative"})
        # Gamemode edit changes the NBT length by 0 (same tags, new
        # value), so the whole 8 header bytes survive verbatim.
        self.assertEqual(new[:8], PROFESSOR_HEADER)
        v2, root2, _t2, _d2 = parse_level_dat_full(new)
        self.assertEqual((v2, root2["GameType"].value), (512, 1))

    def test_professor_header_changed_length_keeps_version_bytes(self):
        # Renaming the world changes the NBT length: version bytes stay
        # exactly as read, length field becomes the correct LE length.
        data = PROFESSOR_HEADER + payload()
        new, _ = minecraft.apply_quick_options(
            data, {"world_name": "A Much Longer World Name Than Before"})
        self.assertEqual(new[:4], PROFESSOR_HEADER[:4])
        hdr_len = struct.unpack("<I", new[4:8])[0]
        self.assertEqual(hdr_len, len(new) - 8)
        self.assertEqual(parse_level_dat(new)[1]["LevelName"].value,
                         "A Much Longer World Name Than Before")

    def test_nbt_found_by_offset_scan(self):
        # NBT not at offset 8 at all: 4 junk bytes after the header, NBT
        # at offset 12. This is the case 1.0.15 could not reach.
        data = PROFESSOR_HEADER + b"\x01\x02\x03\x04" + payload()
        version, parsed, trail, declared, hb, offset, nlen = \
            parse_level_dat_detailed(data)
        self.assertEqual((version, parsed["LevelName"].value, offset),
                         (512, "Weird Header World", 12))
        self.assertEqual(hb, PROFESSOR_HEADER + b"\x01\x02\x03\x04")
        new, _ = minecraft.apply_quick_options(data, {"gamemode": "creative"})
        # Header + gap bytes preserved verbatim, edit applied.
        self.assertEqual(new[:12], PROFESSOR_HEADER + b"\x01\x02\x03\x04")
        self.assertEqual(parse_level_dat(new)[1]["GameType"].value, 1)
        # And the rewritten file parses again (round-trip).
        self.assertEqual(parse_level_dat_detailed(new)[5], 12)

    def test_big_endian_header_reading(self):
        # Header written big-endian: version 2, length = payload length.
        data = struct.pack(">II", 2, len(payload())) + payload()
        version, parsed, _t, _d = parse_level_dat_full(data)
        self.assertEqual(parsed["LevelName"].value, "Weird Header World")
        # LE reading of the version bytes is huge, but the NBT parsed,
        # so the file is accepted; version is reported as read (LE).
        self.assertEqual(version, struct.unpack("<I", data[:4])[0])

    def test_raw_nbt_at_offset_zero(self):
        data = payload()
        version, parsed, _t, _d = parse_level_dat_full(data)
        self.assertEqual(parsed["LevelName"].value, "Weird Header World")

    def test_teleport_preserves_weird_header(self):
        files = {"level.dat": PROFESSOR_HEADER + payload(),
                 "db/CURRENT": b"x\n"}
        new, _changes = worldtools.teleport_player_to_spawn(files)
        # Teleport adds FallDistance/Motion tags, so the NBT length
        # changes: version bytes stay exactly as read, length field is
        # rewritten to the correct LE length.
        self.assertEqual(new["level.dat"][:4], PROFESSOR_HEADER[:4])
        self.assertEqual(struct.unpack("<I", new["level.dat"][4:8])[0],
                         len(new["level.dat"]) - 8)
        self.assertEqual(parse_level_dat(new["level.dat"])[1]
                         ["Player"].value["Pos"].value[1][1].value, 65.0)

    def test_truly_corrupt_still_refused_with_header_bytes(self):
        data = PROFESSOR_HEADER + b"\x0a\x00\x00\xff\xff\xff"
        with self.assertRaises(MinecraftError) as cm:
            parse_level_dat(data)
        self.assertIn("0002000000000100", str(cm.exception))
        self.assertNotIn("length mismatch", str(cm.exception))
        self.assertIn("nothing was changed", str(cm.exception))


class VersionTests(unittest.TestCase):
    def test_version_1016(self):
        self.assertEqual(app.VERSION, "1.0.47")
        html = (Path(__file__).resolve().parent.parent / "ui" / "index.html").read_text(encoding='utf-8')
        self.assertIn("v1.0.47", html)


if __name__ == "__main__":
    unittest.main()
