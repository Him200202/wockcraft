"""1.0.17: level.dat wrapped-file pipeline + diagnostic.

Professor's live atom (EMBEDDED_<sha1("level.dat")>, 3076 bytes,
header 00 02 00 00 00 00 01 00) has NO plain NBT at offset 0, 8, or
in the first 16 bytes, so the NBT must be wrapped by the storage
layer. The parser now tries decompression (zlib/gzip/raw-deflate/
LZ4-frame/zstd/bz2/LZMA), XOR and word-swap transforms at offsets 8
and 0, accepting only NBT with world keys, and build_level_dat
re-applies the same wrap on write. A parse failure now carries a
diagnostic (first 64 bytes hex, size, entropy, magic guesses).
"""
import gzip
import sys
import unittest
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'engine'))
from engine import app, minecraft
from engine.minecraft import (BYTE, INT, LONG, STRING, Tag, MinecraftError,
                              build_level_dat, parse_level_dat,
                              parse_level_dat_detailed, diagnostic_text,
                              level_dat_diagnostic)

PROFESSOR_HEADER = bytes.fromhex("0002000000000100")


def root():
    return {"LevelName": Tag(STRING, "Wrap World"),
            "GameType": Tag(INT, 0), "Difficulty": Tag(INT, 2),
            "commandsEnabled": Tag(BYTE, 0),
            "LastPlayed": Tag(LONG, 1765000000), "RandomSeed": Tag(LONG, 42)}


def nbt():
    return build_level_dat(3, root())[8:]


def wrapped(codec):
    """Professor-shaped file: the 8-byte titlestorage header + a
    wrapped NBT payload."""
    if codec == "zlib":
        return PROFESSOR_HEADER + zlib.compress(nbt())
    if codec == "gzip":
        return PROFESSOR_HEADER + gzip.compress(nbt(), mtime=0)
    if codec == "raw-deflate":
        return PROFESSOR_HEADER + zlib.compress(nbt())[2:-4]
    if codec == "xor1":
        return PROFESSOR_HEADER + bytes(b ^ 0x5A for b in nbt())
    if codec == "lz4-frame":
        return PROFESSOR_HEADER + minecraft._lz4_frame_compress(nbt())
    if codec == "bz2":
        import bz2
        return PROFESSOR_HEADER + bz2.compress(nbt())
    raise AssertionError(codec)


class WrappedParseTests(unittest.TestCase):
    def test_zlib_wrapped_parses(self):
        d = parse_level_dat_detailed(wrapped("zlib"))
        self.assertEqual(d.codec, "zlib@8")
        self.assertEqual(d[1]["LevelName"].value, "Wrap World")

    def test_gzip_wrapped_parses(self):
        d = parse_level_dat_detailed(wrapped("gzip"))
        self.assertEqual(d.codec, "gzip@8")
        self.assertEqual(d[1]["LevelName"].value, "Wrap World")

    def test_raw_deflate_wrapped_parses(self):
        d = parse_level_dat_detailed(wrapped("raw-deflate"))
        self.assertEqual(d.codec, "raw-deflate@8")
        self.assertEqual(d[1]["LevelName"].value, "Wrap World")

    def test_xor1_wrapped_parses(self):
        d = parse_level_dat_detailed(wrapped("xor1"))
        self.assertTrue(d.codec.startswith("xor1:key=5a@8"))
        self.assertEqual(d[1]["LevelName"].value, "Wrap World")

    def test_lz4_frame_wrapped_parses(self):
        d = parse_level_dat_detailed(wrapped("lz4-frame"))
        self.assertEqual(d.codec, "lz4-frame@8")
        self.assertEqual(d[1]["LevelName"].value, "Wrap World")

    def test_bz2_wrapped_parses(self):
        d = parse_level_dat_detailed(wrapped("bz2"))
        self.assertEqual(d.codec, "bz2@8")
        self.assertEqual(d[1]["LevelName"].value, "Wrap World")

    def test_zlib_at_offset_zero_parses(self):
        data = zlib.compress(nbt())
        d = parse_level_dat_detailed(data)
        self.assertEqual(d.codec, "zlib@0")
        self.assertEqual(d[1]["LevelName"].value, "Wrap World")

    def test_plain_still_parses_with_no_codec(self):
        d = parse_level_dat_detailed(build_level_dat(3, root()))
        self.assertIsNone(d.codec)
        self.assertEqual(d[1]["LevelName"].value, "Wrap World")

    def test_world_summary_reports_wrap(self):
        self.assertEqual(
            minecraft.world_summary(wrapped("zlib"))["wrap"], "zlib@8")


class WrappedRoundTripTests(unittest.TestCase):
    def test_each_wrap_round_trips_same_format(self):
        for codec in ("zlib", "gzip", "raw-deflate", "xor1", "lz4-frame", "bz2"):
            data = wrapped(codec)
            new, _changes = minecraft.apply_quick_options(
                data, {"gamemode": "creative"})
            d2 = parse_level_dat_detailed(new)
            self.assertEqual(d2[1]["GameType"].value, 1, codec)
            # Same wrap, same version bytes as the cloud gave us.
            self.assertEqual(d2.codec, parse_level_dat_detailed(data).codec, codec)
            self.assertEqual(new[:4], PROFESSOR_HEADER[:4], codec)
            import struct as _s
            if codec == "xor1":
                # Length-preserving wrap, NBT length unchanged: the
                # whole header survives verbatim (1.0.16 semantics).
                self.assertEqual(new[:8], PROFESSOR_HEADER, codec)
            elif codec == "lz4-frame":
                # LZ4 output length depends on the encoder present:
                # either the header is preserved verbatim (encoded
                # length unchanged) or it carries the new length.
                self.assertIn(new[:8], (PROFESSOR_HEADER,
                    PROFESSOR_HEADER[:4] + _s.pack("<I", len(new) - 8)), codec)
            else:
                # Compressing wraps: length field is the new encoded
                # length (it changes even when the NBT length does not).
                self.assertEqual(_s.unpack("<I", new[4:8])[0], len(new) - 8, codec)

    def test_wrapped_teleport_round_trips(self):
        from engine import worldtools
        files = {"level.dat": wrapped("zlib"), "db/CURRENT": b"x\n"}
        # Player data is absent from this root, so teleport refuses
        # plainly -- but only after the wrapped level.dat parses.
        with self.assertRaises(MinecraftError) as cm:
            worldtools.teleport_player_to_spawn(files)
        self.assertIn("Player data is not in level.dat", str(cm.exception))


class DiagnosticTests(unittest.TestCase):
    def test_corrupt_still_refused_with_diagnostic(self):
        data = PROFESSOR_HEADER + b"\x12\x34\x56\x78" * 20
        with self.assertRaises(MinecraftError) as cm:
            parse_level_dat(data)
        msg = str(cm.exception)
        self.assertIn("0002000000000100", msg)
        self.assertIn("diagnostic:", msg)
        self.assertIn("first 64 bytes hex", msg)
        self.assertIn("entropy", msg)
        self.assertIn("nothing was changed", msg)
        self.assertNotIn("length mismatch", msg)

    def test_diagnostic_fields(self):
        d = level_dat_diagnostic(PROFESSOR_HEADER + zlib.compress(nbt()))
        self.assertEqual(d["size"], 8 + len(zlib.compress(nbt())))
        self.assertTrue(d["first64_hex"].startswith("000200000000010078"))
        self.assertIn("zlib (0x78) at offset 8", d["guesses"])
        self.assertGreater(d["entropy_bits_per_byte"], 0)

    def test_diagnostic_text_names_gzip_magic(self):
        text = diagnostic_text(PROFESSOR_HEADER + gzip.compress(nbt(), mtime=0))
        self.assertIn("gzip (1f 8b) at offset 8", text)


class VersionTests(unittest.TestCase):
    def test_version_1017(self):
        self.assertEqual(app.VERSION, "1.0.45")
        html = (Path(__file__).resolve().parent.parent / "ui" / "index.html").read_text(encoding='utf-8')
        self.assertIn("v1.0.45", html)


if __name__ == "__main__":
    unittest.main()
