# Wockcraft - GNU GPL v3; see LICENSE. Based on Save Garage by NotHGM.
"""Minecraft Bedrock level.dat editing: pure-Python little-endian NBT, no deps.

Bedrock level.dat = 8-byte header (version u32 LE, payload length u32 LE)
followed by little-endian NBT whose root is an unnamed compound.
Fail-safe: anything unexpected raises MinecraftError and nothing is written.
1.0.15: a declared payload length that disagrees with the bytes on disk,
and trailing bytes after the NBT, are tolerated, not refusals -- see
parse_level_dat_full. Trailing bytes are preserved verbatim on write.
1.0.16: the header itself may be untrustworthy (live file: version 512,
declared length 65536, 3068 payload bytes) -- LE and BE header readings,
raw NBT at offset 0, and a scan for the root compound in the first 16
bytes are all tried; the original header bytes are preserved verbatim
on write when the NBT length is unchanged (see parse_level_dat_detailed
and build_level_dat).
1.0.17: Professor's live atom (EMBEDDED_<sha1("level.dat")>, 3076 bytes
total, header ``00 02 00 00 00 00 01 00``) has NO NBT root at offset 0,
8, or in the first 16 bytes -- so the NBT is not sitting in the file
in plain form at all. The wiki spec says level.dat is uncompressed
NBT after an 8-byte header whose version is 2 or 3, so an Xbox
titlestorage atom that does not match that must be wrapped by the
storage layer. The parser therefore also tries, in order, stripping
the 8-byte titlestorage wrapper and then zlib / gzip / raw-deflate /
LZ4-frame / zstd / bzip2 / LZMA decompression at offsets 0 and 8,
single-byte and repeating-key XOR (key derived from the known NBT
prefix 0x0A 0x00 0x00), and 16/32-bit word-swap transforms -- and only
accepts a candidate when it yields NBT carrying at least two
characteristic world keys. Whichever wrap wins is recorded on the
parse result (``.codec``) and build_level_dat re-applies exactly that
same wrap on write, so download -> decrypt -> edit -> rebuild -> send
round-trips in the same format the cloud gave us. A parse failure now
also reports a diagnostic (first 64 bytes hex, size, entropy, magic
guesses) instead of a bare refusal.
1.0.18: the real diagnostic bytes solved it -- no encryption or
compression at all. An Xbox level.dat atom is a wrapper prefix, the
ASCII filename, then a completely normal Bedrock level.dat (8-byte
LE header + NBT). Live shape: 14-byte prefix ending in the filename
length, "level.dat", version 10, NBT length 3045, NBT root at
offset 31, exact to end of file. The parser now detects that wrapper
(filename-anchored first, then a bounded scan for a plausible inner
header + world-keyed NBT), records it as .wrapper_prefix, and
build_level_dat writes prefix + filename back verbatim, updating
only the inner length field when the NBT length changes.
"""
import bz2
import gzip
import io
import lzma
import math
import struct
import zlib
try:
    from . import items_data as _items_data
except Exception:
    try:
        from engine import items_data as _items_data
    except Exception:
        _items_data = None

class MinecraftError(RuntimeError):
    pass

# tag ids
END, BYTE, SHORT, INT, LONG, FLOAT, DOUBLE, BYTE_ARRAY, STRING, LIST, COMPOUND, INT_ARRAY, LONG_ARRAY = range(13)

class Tag:
    __slots__ = ("type", "value")
    def __init__(self, type_, value):
        self.type, self.value = type_, value
    def __repr__(self):
        return "Tag(%d, %r)" % (self.type, self.value)

class _Reader:
    def __init__(self, data):
        self.d, self.i = data, 0
    def take(self, n):
        if self.i + n > len(self.d):
            raise MinecraftError("level.dat is truncated; nothing was changed")
        b = self.d[self.i:self.i+n]; self.i += n; return b
    def u8(self): return self.take(1)[0]
    def i8(self): return struct.unpack("<b", self.take(1))[0]
    def i16(self): return struct.unpack("<h", self.take(2))[0]
    def i32(self): return struct.unpack("<i", self.take(4))[0]
    def i64(self): return struct.unpack("<q", self.take(8))[0]
    def f32(self): return struct.unpack("<f", self.take(4))[0]
    def f64(self): return struct.unpack("<d", self.take(8))[0]
    def string(self):
        n = struct.unpack("<H", self.take(2))[0]
        return self.take(n).decode("utf-8", "surrogateescape")

def _read_payload(r, t):
    if t == BYTE: return r.i8()
    if t == SHORT: return r.i16()
    if t == INT: return r.i32()
    if t == LONG: return r.i64()
    if t == FLOAT: return r.f32()
    if t == DOUBLE: return r.f64()
    if t == BYTE_ARRAY:
        n = r.i32()
        if n < 0: raise MinecraftError("Bad byte array in level.dat")
        return r.take(n)
    if t == STRING: return r.string()
    if t == LIST:
        et = r.u8(); n = r.i32()
        if n < 0 or et > LONG_ARRAY: raise MinecraftError("Bad list in level.dat")
        return (et, [Tag(et, _read_payload(r, et)) for _ in range(n)])
    if t == COMPOUND:
        out = {}
        while True:
            ct = r.u8()
            if ct == END: return out
            if ct > LONG_ARRAY: raise MinecraftError("Unknown NBT tag in level.dat")
            name = r.string()
            out[name] = Tag(ct, _read_payload(r, ct))
    if t == INT_ARRAY:
        n = r.i32(); return [r.i32() for _ in range(n)]
    if t == LONG_ARRAY:
        n = r.i32(); return [r.i64() for _ in range(n)]
    raise MinecraftError("Unknown NBT tag in level.dat")

def _parse_nbt_exact(payload):
    """Parse payload as one NBT root compound, consuming it exactly.

    Returns the root dict, or None if it does not parse cleanly."""
    try:
        r = _Reader(payload)
        if r.u8() != COMPOUND:
            return None
        r.string()
        root = _read_payload(r, COMPOUND)
    except Exception:
        return None
    if r.i != len(payload):
        return None
    return root

def _parse_nbt_prefix(payload):
    """Parse the NBT root compound at the start of payload.

    Returns (root, bytes_consumed), or None if it does not parse. Anything
    after the consumed bytes is trailing data, not part of the NBT."""
    try:
        r = _Reader(payload)
        if r.u8() != COMPOUND:
            return None
        r.string()
        root = _read_payload(r, COMPOUND)
    except Exception:
        return None
    return root, r.i

def _try_payload(payload, need_world_keys=False):
    """Try to parse payload as NBT: exact whole, then prefix.

    Returns (root, trailing, nbt_len) or None. When need_world_keys is
    set (offset-scan candidates, where a stray 0x0A byte could parse as
    a junk compound), the root must carry at least two characteristic
    level.dat keys, so a false-positive compound is never accepted."""
    root = _parse_nbt_exact(payload)
    if root is not None:
        if need_world_keys and len(LEVEL_DAT_KEYS & set(root)) < 2:
            return None
        return root, b"", len(payload)
    parsed = _parse_nbt_prefix(payload)
    if parsed is not None:
        root, consumed = parsed
        if need_world_keys and len(LEVEL_DAT_KEYS & set(root)) < 2:
            return None
        return root, payload[consumed:], consumed
    return None

def _entropy(data):
    """Shannon entropy in bits per byte; ~8.0 means random/encrypted."""
    if not data:
        return 0.0
    counts = [0] * 256
    for b in data:
        counts[b] += 1
    n = len(data)
    return -sum((c / n) * math.log2(c / n) for c in counts if c)


_MAGIC_GUESSES = (
    ("zlib (0x78)", b"\x78"), ("gzip (1f 8b)", b"\x1f\x8b"),
    ("zip (PK)", b"PK\x03\x04"), ("LZ4 frame (04 22 4d 18)",
     bytes.fromhex("04224d18")),
    ("zstd (28 b5 2f fd)", bytes.fromhex("28b52ffd")),
    ("bzip2 (BZh)", b"BZh"), ("xz (fd 37 7a 58 5a 00)",
     bytes.fromhex("fd377a585a00")),
    ("PNG", b"\x89PNG\r\n\x1a\n"), ("JPEG", b"\xff\xd8\xff"),
    ("NBT root compound (0x0a)", b"\x0a"),
)


def level_dat_diagnostic(data):
    """Diagnosable facts about an unparsable level.dat atom, for the
    error message and the diagnostic dump: size, first 64 bytes hex,
    entropy, and magic-byte guesses at offsets 0 and 8. Never raises."""
    data = bytes(data or b"")
    guesses = []
    for off in (0, 8):
        for name, magic in _MAGIC_GUESSES:
            if len(data) >= off + len(magic) and data[off:off + len(magic)] == magic:
                guesses.append("%s at offset %d" % (name, off))
    return {"size": len(data), "first64_hex": data[:64].hex(),
            "entropy_bits_per_byte": round(_entropy(data), 2),
            "guesses": guesses}


def diagnostic_text(data):
    """One-line diagnostic for the parse-failure error message."""
    d = level_dat_diagnostic(data)
    return ("diagnostic: %d bytes, first 64 bytes hex %s, entropy %.2f "
            "bits/byte, magic guesses: %s"
            % (d["size"], d["first64_hex"], d["entropy_bits_per_byte"],
               ", ".join(d["guesses"]) or "none"))


# ---- 1.0.17: wrapped level.dat -- decompression / XOR / transforms ----
# The NBT may be wrapped by the Xbox storage layer. Every candidate
# below is only accepted when it yields NBT with >= 2 characteristic
# world keys (via _try_payload(need_world_keys=True)), so a lucky
# decompression of random bytes can never be mistaken for a world.

def _lz4_block_decompress(block):
    """Decompress one raw LZ4 block (no size header). Returns bytes."""
    out = bytearray()
    i = 0
    while i < len(block):
        token = block[i]
        i += 1
        lit_len = token >> 4
        if lit_len == 15:
            while True:
                b = block[i]
                i += 1
                lit_len += b
                if b != 255:
                    break
        if i + lit_len > len(block):
            raise ValueError("LZ4 block overruns literals")
        out += block[i:i + lit_len]
        i += lit_len
        if i >= len(block):
            break
        offset = block[i] | (block[i + 1] << 8)
        i += 2
        if offset == 0 or offset > len(out):
            raise ValueError("LZ4 block bad match offset")
        match_len = token & 0x0F
        if match_len == 15:
            while True:
                b = block[i]
                i += 1
                match_len += b
                if b != 255:
                    break
        match_len += 4
        start = len(out) - offset
        for _ in range(match_len):
            out.append(out[start])
            start += 1
    return bytes(out)


def _xxhash32(data, seed=0):
    """xxHash32 (used for the LZ4 frame header checksum), pure Python."""
    PRIME32_1, PRIME32_2, PRIME32_3, PRIME32_4, PRIME32_5 = (
        2654435761, 2246822519, 3266489917, 668265263, 374761393)
    M = 0xFFFFFFFF

    def rol(x, r):
        return ((x << r) | (x >> (32 - r))) & M
    n = len(data)
    i = 0
    if n >= 16:
        v1 = (seed + PRIME32_1 + PRIME32_2) & M
        v2 = (seed + PRIME32_2) & M
        v3 = seed & M
        v4 = (seed - PRIME32_1) & M
        while i + 16 <= n:
            v1 = (rol((v1 + struct.unpack_from("<I", data, i)[0] * PRIME32_2) & M, 13) * PRIME32_1) & M
            v2 = (rol((v2 + struct.unpack_from("<I", data, i + 4)[0] * PRIME32_2) & M, 13) * PRIME32_1) & M
            v3 = (rol((v3 + struct.unpack_from("<I", data, i + 8)[0] * PRIME32_2) & M, 13) * PRIME32_1) & M
            v4 = (rol((v4 + struct.unpack_from("<I", data, i + 12)[0] * PRIME32_2) & M, 13) * PRIME32_1) & M
            i += 16
        h = (rol(v1, 1) + rol(v2, 7) + rol(v3, 12) + rol(v4, 18)) & M
    else:
        h = (seed + PRIME32_5) & M
    h = (h + n) & M
    while i + 4 <= n:
        h = (rol((h + struct.unpack_from("<I", data, i)[0] * PRIME32_3) & M, 17) * PRIME32_4) & M
        i += 4
    while i < n:
        h = (rol((h + data[i] * PRIME32_5) & M, 11) * PRIME32_1) & M
        i += 1
    h ^= h >> 15
    h = (h * PRIME32_2) & M
    h ^= h >> 13
    h = (h * PRIME32_3) & M
    h ^= h >> 16
    return h


def _lz4_frame_decompress(data):
    """Decompress an LZ4 frame. Returns (bytes, bytes_consumed).

    Pure Python, so it works in the PyInstaller build with no extra
    dependency; the `lz4` package is tried first by the caller when
    it happens to be installed."""
    if len(data) < 7 or data[:4] != bytes.fromhex("04224d18"):
        raise ValueError("not an LZ4 frame")
    flg, bd = data[4], data[5]
    if flg >> 6 != 1:
        raise ValueError("unsupported LZ4 frame version")
    i = 6
    if flg & 0x08:  # content size present
        i += 8
    if flg & 0x01:  # dictID present
        i += 4
    i += 1  # header checksum (not verified: xxhash low byte)
    out = bytearray()
    while True:
        if i + 4 > len(data):
            raise ValueError("truncated LZ4 frame")
        size = struct.unpack_from("<I", data, i)[0]
        i += 4
        if size == 0:
            break
        block_len = size & 0x7FFFFFFF
        if i + block_len > len(data):
            raise ValueError("truncated LZ4 block")
        block = data[i:i + block_len]
        i += block_len
        if size & 0x80000000:
            out += block  # stored uncompressed
        else:
            out += _lz4_block_decompress(block)
    if flg & 0x04:  # content checksum present
        i += 4
    return bytes(out), i


def _lz4_frame_compress(data):
    """Compress as an LZ4 frame with uncompressed blocks (always valid,
    no ratio, but byte-for-byte the same *format*). Pure Python."""
    header = bytearray(bytes.fromhex("04224d18"))
    header.append(0x40)  # FLG: version 01, block independence
    header.append(0x70)  # BD: max block 64 KiB
    header.append((_xxhash32(bytes(header[4:])) >> 8) & 0xFF)
    out = bytearray(header)
    for start in range(0, len(data), 65536):
        chunk = data[start:start + 65536]
        out += struct.pack("<I", len(chunk) | 0x80000000) + chunk
    out += struct.pack("<I", 0)
    return bytes(out)


def _decompress_blob(blob):
    """Try every decompressor on blob. Yields (codec, plain, consumed)
    where consumed is how many blob bytes the codec used (the rest is
    stored trailing data after the wrapped payload)."""
    # zlib stream (wbits 15) -- decompressobj so trailing bytes survive.
    for codec, make in (("zlib", lambda: zlib.decompressobj(15)),
                        ("gzip", lambda: zlib.decompressobj(31)),
                        ("raw-deflate", lambda: zlib.decompressobj(-15)),
                        ("bz2", lambda: bz2.BZ2Decompressor()),
                        ("lzma", lambda: lzma.LZMADecompressor())):
        try:
            dec = make()
            plain = dec.decompress(blob)
            if not plain:
                continue
            yield codec, plain, len(blob) - len(dec.unused_data)
        except Exception:
            continue
    # LZ4 frame: installed library first, pure-Python fallback.
    try:
        import lz4.frame as _lz4f
        try:
            plain = _lz4f.decompress(blob)
            if plain:
                yield "lz4-frame", plain, len(blob)
        except Exception:
            pass
    except Exception:
        pass
    try:
        plain, consumed = _lz4_frame_decompress(blob)
        if plain:
            yield "lz4-frame", plain, consumed
    except Exception:
        pass
    # zstd: only when the `zstandard` package is installed (it is not a
    # stdlib module and is not bundled, so on most machines this codec
    # is simply unavailable -- recorded, never faked).
    try:
        import zstandard as _zstd
        try:
            plain = _zstd.ZstdDecompressor().stream_reader(io.BytesIO(blob)).read()
            if plain:
                yield "zstd", plain, len(blob)
        except Exception:
            pass
    except Exception:
        pass


def _xor_candidates(blob):
    """XOR-wrapped NBT. The NBT root always starts 0x0A 0x00 0x00
    (compound tag, empty root name), which pins the key: single-byte
    keys are brute-forced (256), 2-byte keys are derived from the
    first two plaintext bytes, 4-byte keys from the first three plus
    a brute-forced fourth byte. Yields (codec, plain)."""
    if len(blob) < 3:
        return
    for key in range(256):
        plain = bytes(b ^ key for b in blob)
        yield "xor1:key=%02x" % key, plain
    key2 = bytes((blob[0] ^ 0x0A, blob[1] ^ 0x00))
    yield "xor2:key=%s" % key2.hex(), bytes(
        b ^ key2[i % 2] for i, b in enumerate(blob))
    key3 = bytes((blob[0] ^ 0x0A, blob[1] ^ 0x00, blob[2] ^ 0x00))
    for k3 in range(256):
        key4 = key3 + bytes([k3])
        yield "xor4:key=%s" % key4.hex(), bytes(
            b ^ key4[i % 4] for i, b in enumerate(blob))


def _transform_candidates(blob):
    """Byte-order transforms of the whole blob (a storage layer that
    swaps 16/32-bit words, or stores the file reversed)."""
    if len(blob) >= 2:
        swapped = bytearray(blob)
        for i in range(0, len(swapped) - 1, 2):
            swapped[i], swapped[i + 1] = swapped[i + 1], swapped[i]
        yield "swap16", bytes(swapped)
    if len(blob) >= 4:
        swapped = bytearray(blob)
        for i in range(0, len(swapped) - 3, 4):
            swapped[i:i + 4] = swapped[i:i + 4][::-1]
        yield "swap32", bytes(swapped)
    yield "reversed", blob[::-1]


def _encode_codec(codec, plain):
    """Re-apply a wrap codec to plain (NBT + decompressed trailing)
    bytes, for build_level_dat. Raises MinecraftError when the codec
    cannot be re-applied on this build (e.g. zstd with no library) --
    the file is then refused rather than written in the wrong format."""
    name = codec.split(":", 1)[0].split("@", 1)[0]
    if name == "zlib":
        return zlib.compress(plain, 6)
    if name == "gzip":
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as f:
            f.write(plain)
        return buf.getvalue()
    if name == "raw-deflate":
        comp = zlib.compressobj(6, zlib.DEFLATED, -15)
        return comp.compress(plain) + comp.flush()
    if name == "bz2":
        return bz2.compress(plain)
    if name == "lzma":
        return lzma.compress(plain)
    if name == "lz4-frame":
        try:
            import lz4.frame as _lz4f
            return _lz4f.compress(plain)
        except Exception:
            return _lz4_frame_compress(plain)
    if name == "zstd":
        try:
            import zstandard as _zstd
            return _zstd.ZstdCompressor().compress(plain)
        except Exception:
            raise MinecraftError(
                "This level.dat is zstd-wrapped and this build cannot "
                "re-compress zstd, so it cannot be edited safely; "
                "nothing was changed")
    if name.startswith("xor"):
        key = bytes.fromhex(codec.split("key=", 1)[1].split("@", 1)[0])
        return bytes(b ^ key[i % len(key)] for i, b in enumerate(plain))
    if name == "swap16":
        out = bytearray(plain)
        for i in range(0, len(out) - 1, 2):
            out[i], out[i + 1] = out[i + 1], out[i]
        return bytes(out)
    if name == "swap32":
        out = bytearray(plain)
        for i in range(0, len(out) - 3, 4):
            out[i:i + 4] = out[i:i + 4][::-1]
        return bytes(out)
    if name == "reversed":
        return plain[::-1]
    raise MinecraftError("Unknown level.dat wrap codec: " + codec)


def _wrapped_candidates(data):
    """Step 4 of the parse: the NBT is wrapped, not plain. Try, in
    order, decompression, XOR and byte-order transforms at offsets 8
    (strip the 8-byte titlestorage wrapper first -- the live file's
    header is ``00 02 00 00 00 00 01 00``) and 0. Yields
    (codec, root, decompressed_trailing, blob_offset, codec_trailing,
    encoded_len) for the first candidate that yields NBT with world
    keys; only world-keyed NBT is ever accepted."""
    for offset in (8, 0):
        blob = data[offset:]
        if len(blob) < 3:
            continue
        for codec, plain, consumed in _decompress_blob(blob):
            got = _try_payload(plain, need_world_keys=True)
            if got is None:
                continue
            root, trailing, _nlen = got
            yield ("%s@%d" % (codec, offset), root, trailing, offset,
                   blob[consumed:], consumed)
            return
        for codec, plain in _xor_candidates(blob):
            got = _try_payload(plain, need_world_keys=True)
            if got is None:
                continue
            root, trailing, _nlen = got
            yield ("%s@%d" % (codec, offset), root, trailing, offset,
                   b"", len(blob))
            return
        for codec, plain in _transform_candidates(blob):
            got = _try_payload(plain, need_world_keys=True)
            if got is None:
                continue
            root, trailing, _nlen = got
            yield ("%s@%d" % (codec, offset), root, trailing, offset,
                   b"", len(blob))
            return


def _inner_level_candidate(data, inner_offset, strict_length):
    """Parse a normal Bedrock level.dat starting at inner_offset.

    Returns (version, root, trailing, declared, header_bytes,
    nbt_offset, nbt_len) or None. The inner header must be plausible
    (a sane storage version, a non-empty payload that fits the file)
    and the NBT must carry world keys, so a stray 0x0A byte inside a
    wrapper or filename can never be mistaken for a world. With
    strict_length the declared slice itself must parse exactly;
    filename-anchored candidates also tolerate a declared length
    that disagrees with the disk bytes, like plain files do."""
    nbt_offset = inner_offset + 8
    if inner_offset < 0 or nbt_offset >= len(data):
        return None
    if data[nbt_offset] != COMPOUND:
        return None
    version, declared = struct.unpack("<II", data[inner_offset:nbt_offset])
    remaining = len(data) - nbt_offset
    if not (1 <= version <= 1000) or not (0 < declared <= remaining):
        return None
    header = bytes(data[inner_offset:nbt_offset])
    root = _parse_nbt_exact(data[nbt_offset:nbt_offset + declared])
    if root is not None and len(LEVEL_DAT_KEYS & set(root)) >= 2:
        return (version, root, bytes(data[nbt_offset + declared:]),
                declared, header, nbt_offset, declared)
    if strict_length:
        return None
    got = _try_payload(data[nbt_offset:], need_world_keys=True)
    if got is None:
        return None
    root, trailing, nbt_len = got
    return version, root, trailing, declared, header, nbt_offset, nbt_len


def _xbox_atom_candidate(data):
    """1.0.18: Xbox atom wrapper + filename + normal Bedrock level.dat.

    Real bytes (Professor's diagnostic, 3076 bytes): prefix
    ``00 02 00 00 00 00 01 00 00 00 00 00 00 09``, ASCII
    "level.dat", then version 10 LE, length 3045 LE, NBT root at
    offset 31 -- 31 + 3045 = 3076, exact. Filename-anchored
    candidates in the first 256 bytes are tried first (level.dat_old
    before level.dat, since one contains the other); failing that,
    the first 256 bytes are scanned for an NBT root preceded by a
    plausible 8-byte inner header whose declared length parses
    exactly. Returns (values, wrapper_prefix) or None, where
    wrapper_prefix is everything before the inner header (prefix +
    filename), to be written back verbatim."""
    head = bytes(data[:256])
    for name in (b"level.dat_old", b"level.dat"):
        start = 0
        while True:
            at = head.find(name, start)
            if at < 0:
                break
            inner = at + len(name)
            # "level.dat" inside "level.dat_old" is the longer name's
            # job, already tried above.
            if name == b"level.dat" and head[inner:inner + 4] == b"_old":
                start = at + 1
                continue
            got = _inner_level_candidate(data, inner, strict_length=False)
            if got is not None:
                return got, bytes(data[:inner])
            start = at + 1
    for nbt_offset in range(8, min(256, len(data)) + 1):
        if nbt_offset >= len(data) or data[nbt_offset] != COMPOUND:
            continue
        inner = nbt_offset - 8
        if inner == 0:
            continue  # plain file; the standard candidates own it
        got = _inner_level_candidate(data, inner, strict_length=True)
        if got is not None:
            return got, bytes(data[:inner])
    return None


class _DetailedResult(tuple):
    """parse_level_dat_detailed's 7-tuple, plus the wrap that was
    found: .codec (e.g. 'zlib@8', None when the NBT was plain),
    .codec_offset (offset of the wrapped blob), .codec_trailing
    (bytes stored after the wrapped blob) and .encoded_len (length
    of the wrapped blob as stored) and .wrapper_prefix (1.0.18:
    Xbox atom prefix + filename before the inner 8-byte header,
    b"" for plain files). Unpacks as a plain 7-tuple, so existing
    callers keep working."""
    def __new__(cls, values, codec=None, codec_offset=None,
                codec_trailing=b"", encoded_len=None, wrapper_prefix=b""):
        obj = super().__new__(cls, tuple(values))
        obj.codec = codec
        obj.codec_offset = codec_offset
        obj.codec_trailing = bytes(codec_trailing or b"")
        obj.encoded_len = encoded_len
        obj.wrapper_prefix = bytes(wrapper_prefix or b"")
        return obj


def parse_level_dat_detailed(data):
    """Full tolerant level.dat parse.

    Returns (header_version, root, trailing_bytes, declared_length,
    header_bytes, nbt_offset, nbt_len).

    header_bytes is the original 8 bytes (or data[:nbt_offset] when the
    NBT was found at another offset) -- callers that write the file back
    must pass them to build_level_dat so the header is preserved
    verbatim. nbt_offset is where the NBT root compound actually starts.

    Bedrock level.dat is nominally an 8-byte header (version u32 LE,
    payload length u32 LE) + little-endian NBT. Real Xbox files break
    that in ways a strict parser refuses -- Professor's live file
    reported header version 512, declared length 65536, with only 3068
    bytes after the header. Those bytes are
    ``00 02 00 00 00 00 01 00``: read little-endian they are version
    512 / length 65536, read big-endian version 131072 / length 256,
    and neither length matches the 3068 payload bytes -- so the header
    as read cannot be trusted to locate the NBT. Candidates, in order:
      1. offset 8, declared-length slice (LE length, then BE length),
         exact, then whole payload, then prefix;
      2. offset 0 (no header at all: scoreboard-style raw NBT);
      3. scan offsets 1..16 for a 0x0A root-compound byte and parse
         from there (world-keys required, see _try_payload).
    The header version is never validated against a known list: 512
    (or any u32) is accepted if the NBT itself parses. Only genuinely
    unreadable NBT is refused, with an error that reports the header
    bytes tried so the next failure is diagnosable, not a bare
    length-mismatch refusal.
    1.0.17 step 4: if no plain candidate parses, the NBT may be
    wrapped (see _wrapped_candidates) -- decompression, XOR or a
    byte-order transform at offset 8 (titlestorage wrapper stripped)
    or 0, accepted only with world keys, and recorded on the result
    as .codec so build_level_dat can re-apply the same wrap."""
    if len(data) < 9:
        raise MinecraftError("level.dat too small; world format not recognised, nothing was changed")
    header_bytes = bytes(data[:8])
    version_le, length_le = struct.unpack("<II", data[:8])
    version_be, length_be = struct.unpack(">II", data[:8])
    # 1. Standard offset-8 candidates, LE declared length then BE.
    payload = data[8:]
    for length in (length_le, length_be):
        if 0 <= length <= len(payload):
            root = _parse_nbt_exact(payload[:length])
            if root is not None:
                return _DetailedResult(
                    (version_le, root, payload[length:], length, header_bytes, 8, length))
    got = _try_payload(payload)
    if got is not None:
        root, trailing, nbt_len = got
        return _DetailedResult(
            (version_le, root, trailing, length_le, header_bytes, 8, nbt_len))
    # 2. No header: raw NBT at offset 0 (no header bytes to preserve).
    # Exact-only: a prefix parse here would accept a junk compound
    # (e.g. a header whose first byte happens to be 0x0A followed by
    # 0x00 0x00 parses as an empty root), so trailing bytes are not
    # tolerated for the headerless form.
    root = _parse_nbt_exact(data)
    if root is not None:
        return _DetailedResult((version_le, root, b"", length_le, b"", 0, len(data)))
    # 3. Scan the first 16 bytes for the root-compound marker.
    for offset in range(1, 17):
        if offset >= len(data) or data[offset] != COMPOUND:
            continue
        got = _try_payload(data[offset:], need_world_keys=True)
        if got is not None:
            root, trailing, nbt_len = got
            # Preserve everything before the NBT as the header/prefix.
            return _DetailedResult(
                (version_le, root, trailing, length_le, bytes(data[:offset]), offset, nbt_len))
    # 3b. Proven Xbox atom: wrapper prefix + filename + normal
    # Bedrock level.dat. Before the codec guesses, because this is
    # what the real bytes actually are.
    atom = _xbox_atom_candidate(data)
    if atom is not None:
        values, wrapper_prefix = atom
        return _DetailedResult(values, wrapper_prefix=wrapper_prefix)
    # 4. Wrapped: decompression / XOR / byte-order transform at
    # offset 8 (titlestorage wrapper stripped) or 0.
    for codec, root, trailing, offset, codec_trailing, encoded_len in _wrapped_candidates(data):
        return _DetailedResult(
            (version_le, root, trailing, length_le, bytes(data[:offset]), offset, len(data) - offset),
            codec=codec, codec_offset=offset, codec_trailing=codec_trailing,
            encoded_len=encoded_len)
    raise MinecraftError(
        "level.dat could not be parsed (header bytes %s: LE version %d / "
        "length %d, BE version %d / length %d, %d bytes after the 8-byte "
        "header; no NBT root compound found at offset 0, 8, or in the "
        "first 16 bytes, and no Xbox atom wrapper + filename + inner "
        "level.dat in the first 256 bytes; decompression / XOR / "
        "byte-swap candidates at "
        "offsets 0 and 8 also found no NBT with world keys; %s); world "
        "format not recognised, nothing was changed"
        % (header_bytes.hex(), version_le, length_le,
           version_be, length_be, len(payload), diagnostic_text(data)))

def parse_level_dat_full(data):
    """Tolerant level.dat parse.

    Returns (header_version, root_compound_dict, trailing_bytes,
    declared_length).

    Bedrock level.dat = 8-byte header (version u32 LE, payload length
    u32 LE) + little-endian NBT root compound. Real Xbox files do not
    always honour the declared length: the field can be short of the
    bytes on disk, long of them, or the file can carry trailing bytes
    after the NBT. A length mismatch alone is therefore never a refusal.
    Candidates, in order:
      1. the declared-length slice parses exactly -- trailing bytes are
         whatever follows that slice;
      2. the whole payload parses exactly -- the declared length was
         wrong, there is no trailing data;
      3. the NBT at the start of the payload parses and consumes a
         prefix -- the rest is trailing data.
    Only if no candidate parses is the file refused, and then only
    because the NBT itself is unreadable, not because of the length.
    The header version is preserved as-is (any u32); it is not validated
    against a known list, so old/newer versions are not refused.
    1.0.16: also tries the big-endian header reading, raw NBT at
    offset 0, and a scan for the root compound in the first 16 bytes --
    see parse_level_dat_detailed. Callers that write the file back
    should use parse_level_dat_detailed + build_level_dat(...,
    header_bytes=..., original_nbt_len=...) so the original header
    bytes survive verbatim."""
    version, root, trailing, declared, _hb, _off, _nlen = parse_level_dat_detailed(data)
    return version, root, trailing, declared

def parse_level_dat(data):
    """Return (header_version, root_compound_dict).

    Tolerant of a declared-length mismatch and of trailing bytes after
    the NBT (see parse_level_dat_full); the trailing bytes are dropped
    by this two-value form -- callers that write the file back must use
    parse_level_dat_full + build_level_dat(..., trailing=...) instead."""
    version, root, _trailing, _length = parse_level_dat_full(data)
    return version, root

def _write_payload(out, t, v):
    if t == BYTE: out += struct.pack("<b", v)
    elif t == SHORT: out += struct.pack("<h", v)
    elif t == INT: out += struct.pack("<i", v)
    elif t == LONG: out += struct.pack("<q", v)
    elif t == FLOAT: out += struct.pack("<f", v)
    elif t == DOUBLE: out += struct.pack("<d", v)
    elif t == BYTE_ARRAY: out += struct.pack("<i", len(v)) + v
    elif t == STRING:
        b = v.encode("utf-8", "surrogateescape"); out += struct.pack("<H", len(b)) + b
    elif t == LIST:
        et, items = v; out += bytes([et]) + struct.pack("<i", len(items))
        for it in items: _write_payload(out, et, it.value)
    elif t == COMPOUND:
        for name, tag in v.items():
            out += bytes([tag.type])
            b = name.encode("utf-8", "surrogateescape"); out += struct.pack("<H", len(b)) + b
            _write_payload(out, tag.type, tag.value)
        out += b"\x00"
    elif t == INT_ARRAY:
        out += struct.pack("<i", len(v))
        for x in v: out += struct.pack("<i", x)
    elif t == LONG_ARRAY:
        out += struct.pack("<i", len(v))
        for x in v: out += struct.pack("<q", x)
    else: raise MinecraftError("Cannot write unknown NBT tag")
    return out

def build_level_dat(version, root, trailing=b"", header_bytes=None,
                    original_nbt_len=None, codec=None, codec_trailing=b"",
                    original_encoded_len=None, wrapper_prefix=b""):
    """Rebuild level.dat: same header version, header length set to the
    (new) NBT payload length, and any trailing bytes from the original
    file preserved verbatim after the NBT, untouched.

    1.0.16: when header_bytes (the original 8 header bytes, from
    parse_level_dat_detailed) is given, those bytes are preserved
    verbatim if the NBT payload length is unchanged from
    original_nbt_len -- the game already accepts that header, so we
    do not rewrite it, even when its declared length disagrees with
    the bytes on disk (1.0.15 corrected a wrong declared length; the
    Professor's live file proved the game tolerates its header, so
    1.0.16 leaves a self-consistent-by-the-game header alone).
    Only when the NBT length changed is the length field rewritten,
    as a little-endian u32, keeping the original version bytes
    (header_bytes[:4]) exactly as read. Without header_bytes the
    standard LE header (version, new payload length) is written.

    1.0.17: when codec is given (from parse_level_dat_detailed's
    .codec, e.g. 'zlib@8'), the NBT + trailing bytes are re-wrapped
    with exactly that same codec and the result is
    header_bytes + encoded + codec_trailing -- the same format the
    cloud gave us, byte-for-byte in structure. The length field in
    an 8-byte header is the encoded length when it changed, and the
    header is preserved verbatim when the encoded length is
    unchanged (original_encoded_len).

    1.0.18: wrapper_prefix (Xbox atom prefix + ASCII filename, from
    parse_level_dat_detailed's .wrapper_prefix) is prepended
    verbatim; header_bytes is the inner 8-byte Bedrock header, so
    only its length field is updated, and only when the NBT length
    changed. The wrapper itself is never rewritten."""
    if wrapper_prefix:
        return bytes(wrapper_prefix) + build_level_dat(
            version, root, trailing, header_bytes=header_bytes,
            original_nbt_len=original_nbt_len, codec=codec,
            codec_trailing=codec_trailing,
            original_encoded_len=original_encoded_len)
    payload = bytearray(b"\x0a\x00\x00")
    payload = _write_payload(payload, COMPOUND, root)
    payload = bytes(payload)
    if codec is not None:
        plain = payload + bytes(trailing or b"")
        encoded = _encode_codec(codec, plain)
        prefix = bytes(header_bytes or b"")
        if len(prefix) == 0:
            return encoded + bytes(codec_trailing or b"")
        if len(prefix) >= 8:
            if (original_encoded_len is not None
                    and len(encoded) == original_encoded_len):
                header = prefix
            else:
                header = (prefix[:4] + struct.pack("<I", len(encoded))
                          + prefix[8:])
            return header + encoded + bytes(codec_trailing or b"")
        return prefix + encoded + bytes(codec_trailing or b"")
    if header_bytes is not None:
        if len(header_bytes) == 0:
            # Raw NBT, no header: write it back headerless.
            return payload + bytes(trailing or b"")
        if len(header_bytes) == 8:
            if original_nbt_len is not None and len(payload) == original_nbt_len:
                header = bytes(header_bytes)
            else:
                header = bytes(header_bytes[:4]) + struct.pack("<I", len(payload))
            return header + payload + bytes(trailing or b"")
        # Non-standard prefix (NBT found by offset scan): preserve it
        # verbatim; if the NBT length changed and the prefix is long
        # enough to hold a length field at bytes 4:8, rewrite that
        # field little-endian, keeping the version bytes as read.
        if (original_nbt_len is not None and len(payload) != original_nbt_len
                and len(header_bytes) >= 8):
            header = (bytes(header_bytes[:4]) + struct.pack("<I", len(payload))
                      + bytes(header_bytes[8:]))
        else:
            header = bytes(header_bytes)
        return header + payload + bytes(trailing or b"")
    return struct.pack("<II", version, len(payload)) + payload + bytes(trailing or b"")

# ---- Content identification (Xbox EMBEDDED_<sha1> atoms, 1.0.12) ----
# Real Minecraft Xbox containers name atoms EMBEDDED_<sha1(logical path)>
# (proven live: sha1("level.dat") etc. match the atoms Professor's account
# returned). Hash mapping is primary in app.py; this content scan is the
# fallback for atoms whose logical path is not in the known dictionary.
LEVEL_DAT_KEYS = {"LevelName", "GameType", "RandomSeed", "StorageVersion",
                  "Difficulty", "LastPlayed", "SpawnX", "baseGameVersion",
                  "commandsEnabled", "Generator", "Time"}

def level_dat_root(data):
    """Parsed root if data really is a Bedrock level.dat(-style) file:
    8-byte header + LE NBT compound carrying characteristic world keys.
    level.dat_old also passes -- callers must not confuse the two."""
    try:
        _v, root = parse_level_dat(data)
    except Exception:
        return None
    if len(LEVEL_DAT_KEYS & set(root)) < 2:
        return None
    return root

def is_level_dat(data):
    return level_dat_root(data) is not None

_LEVELDB_TABLE_MAGIC = bytes.fromhex("57fb80b5244794db")  # footer magic, LE

def classify_content(data):
    """Best-effort logical kind from bytes alone, or None. Only kinds we
    can recognise with certainty are returned; anything else stays an
    opaque atom that is preserved byte-for-byte and never guess-written."""
    if not data:
        return None
    unwrapped = unwrap_xbox_atom(data)   # 1.0.45: wrapped Xbox atoms
    if unwrapped is not None:
        data = unwrapped[1]
    if is_level_dat(data):
        return "level.dat"
    if data[:3] == b"\xff\xd8\xff":
        return "world_icon.jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "world_icon.png"
    # LevelDB CURRENT is a tiny text file naming the live MANIFEST.
    if len(data) < 64:
        try:
            text = data.decode("ascii").strip()
        except Exception:
            text = ""
        if text.startswith("MANIFEST-") and text[9:].isdigit():
            return "db/CURRENT"
    if len(data) >= 48 and data[-8:] == _LEVELDB_TABLE_MAGIC:
        return "leveldb-table"
    return None

def _set(root, name, type_, value, changes, label):
    old = root.get(name)
    if old is not None and old.type != type_:
        raise MinecraftError("%s has an unexpected type in level.dat; nothing was changed" % name)
    if old is None or old.value != value:
        changes.append(label)
    root[name] = Tag(type_, value)

# Bedrock level.dat gamerule tags are LOWERCASE root Byte/Int tags
# (verified against public Bedrock level-format docs / leveldat schemas).
# Earlier camelCase writes would be ignored by the game; fixed here.
BOOL_GAMERULES = {
    "keepinventory", "mobgriefing", "dodaylightcycle", "doweathercycle",
    "falldamage", "dofiretick", "tntexplodes", "showcoordinates",
    "naturalregeneration", "domobspawning", "domobloot", "doentitydrops",
    "dotiledrops", "firedamage", "drowningdamage", "freezedamage",
    "commandblocksenabled", "commandblockoutput", "sendcommandfeedback",
    "doimmediaterespawn", "doinsomnia", "pvp", "showdeathmessages",
    "showtags", "dolimitedcrafting", "projectilescanbreakblocks",
    "respawnblocksexplode",
}
INT_GAMERULES = {  # tag -> (min, max)
    "spawnradius": (0, 128), "randomtickspeed": (0, 4096),
    "maxcommandchainlength": (0, 10000000),
    "functioncommandlimit": (0, 10000000),
}
GAMERULES = {  # legacy option key -> (level.dat tag, value when enabled)
    "keep_inventory": ("keepinventory", 1),
    "mob_griefing_off": ("mobgriefing", 0),
    "daylight_cycle_off": ("dodaylightcycle", 0),
    "weather_cycle_off": ("doweathercycle", 0),
    "fall_damage_off": ("falldamage", 0),
    "fire_tick_off": ("dofiretick", 0),
    "tnt_explodes_off": ("tntexplodes", 0),
    "show_coordinates": ("showcoordinates", 1),
    "natural_regeneration": ("naturalregeneration", 1),
    "mob_spawning_off": ("domobspawning", 0),
    "mob_loot_off": ("domobloot", 0),
    "entity_drops_off": ("doentitydrops", 0),
    "tile_drops_off": ("dotiledrops", 0),
}
ABILITIES = {  # root "abilities" compound Byte fields
    "mayfly", "flying", "invulnerable", "build", "mine",
    "doorsandswitches", "opencontainers", "attackmobs", "attackplayers",
    "teleport", "op", "instabuild", "lightning",
}
# Root Byte world flags safely writable in level.dat.
WORLD_FLAGS = {
    "ForceGameType", "LANBroadcast", "MultiplayerGame", "XBLBroadcast",
    "texturePacksRequired", "bonusChestEnabled", "startWithMapEnabled",
    "spawnMobs", "immutableWorld", "educationFeaturesEnabled",
    "CenterMapsToOrigin", "useMsaGamertagsOnly",
}
EXPERIMENTAL_FLAGS = {"immutableWorld", "educationFeaturesEnabled"}
# Achievement eligibility is world-side; earned achievements themselves are
# Xbox-profile/server-side and cannot be unlocked from level.dat. These are
# the documented/community-verified blocking flags in level.dat.
ACHIEVEMENT_BLOCKER_FLAGS = (
    "hasBeenLoadedInCreative", "commandsEnabled", "cheatsEnabled",
    "hasLockedBehaviorPack", "hasLockedResourcePack", "isFromLockedTemplate",
    "isWorldTemplateOptionLocked", "isWorldTemplate", "IsWorldTemplate",
    "isTemplate", "lockedTemplate", "educationFeaturesEnabled",
)
ACHIEVEMENT_EXPERIMENT_FLAGS = ("experiments_ever_used",
                                "saved_with_toggled_experiments")

# Bedrock level.dat GameType: 0 Survival, 1 Creative, 2 Adventure,
# 5 Default, 6 Spectator. Hardcore is not a GameType: it is the separate
# IsHardcore Byte on a Survival world (minecraft.wiki Bedrock level format).
GAME_MODES = {0: "Survival", 1: "Creative", 2: "Adventure",
              5: "Default", 6: "Spectator"}
DIFFICULTIES = {0: "Peaceful", 1: "Easy", 2: "Normal", 3: "Hard"}

def _truthy(root, *names):
    for name in names:
        t = root.get(name)
        if t is not None and t.type in (BYTE, INT) and t.value:
            return True
    return False

def game_mode(root):
    """(label, is_hardcore) from level.dat; label None if GameType absent."""
    hardcore = _truthy(root, "IsHardcore", "isHardcore", "hardcore")
    gt = root.get("GameType")
    if hardcore:
        return "Hardcore", True
    if gt is None or gt.type not in (BYTE, INT):
        return None, False
    return GAME_MODES.get(gt.value, "Unknown mode (GameType %s)" % gt.value), False

def achievement_status(root):
    """Blockers actually present in level.dat, nothing more. No
    eligibility claim: packs, templates and Xbox profile state are
    not visible here (1.0.26, nothing guessed)."""
    blockers = []
    for name in ACHIEVEMENT_BLOCKER_FLAGS:
        t = root.get(name)
        if t is not None and t.type in (BYTE, INT) and t.value:
            blockers.append(name)
    gt = root.get("GameType")
    if gt is not None and gt.value == 1:
        blockers.append("GameType=creative")
    elif gt is not None and gt.value not in (0, 2):
        blockers.append("GameType=%s (not survival/adventure)" % gt.value)
    gen = root.get("Generator")
    if gen is not None and gen.value == 2:
        blockers.append("Generator=flat (flat worlds cannot earn achievements)")
    exp = root.get("experiments")
    if exp is not None and exp.type == COMPOUND:
        for name, t in exp.value.items():
            if t.type in (BYTE, INT) and t.value:
                blockers.append("experiments." + name)
    return {"blockers": blockers,
            "note": "level.dat only; behavior packs, templates and Xbox "
                    "profile state can still block earning. Earned "
                    "achievements are Xbox-profile-side and cannot be "
                    "unlocked by editing a world."}


def apply_quick_options(data, options):
    """options: dict of selected quick options. Returns (new_bytes, [change labels])."""
    options = dict(options or {})
    package_label = None
    if options.get("preset_package"):
        pkg = PRESET_PACKAGES.get(options["preset_package"])
        if pkg is None:
            raise MinecraftError("Unknown preset package: " + str(options["preset_package"]))
        if False:
            raise MinecraftError(pkg["label"] + " is [experimental]; tick the "
                                 "experimental acknowledgement first. Nothing was changed")
        merged = {}
        for k, v in pkg["options"].items():
            merged[k] = dict(v) if isinstance(v, dict) else v
        for k, v in options.items():
            if k == "preset_package":
                continue
            if isinstance(v, dict) and isinstance(merged.get(k), dict):
                merged[k] = {**merged[k], **v}
            else:
                merged[k] = v
        options = merged
        package_label = "Preset package: " + pkg["label"] + \
            (" [experimental]" if pkg.get("experimental") else "")
    _detailed = parse_level_dat_detailed(data)
    version, root, trailing, _declared, _hb, _off, _nlen = _detailed
    _codec = getattr(_detailed, "codec", None)
    _codec_trailing = getattr(_detailed, "codec_trailing", b"")
    _encoded_len = getattr(_detailed, "encoded_len", None)
    _wrapper = getattr(_detailed, "wrapper_prefix", b"")
    changes = []
    if package_label:
        changes.append(package_label)
    if _codec:
        changes.append("level.dat wrap detected: %s (re-applied on send)" % _codec)
    if _wrapper:
        changes.append("Xbox atom wrapper preserved (prefix + filename, "
                       "%d bytes)" % len(_wrapper))
    if options.get("gamemode") in ("creative", "survival", "adventure"):
        mode = {"survival": 0, "creative": 1, "adventure": 2}[options["gamemode"]]
        _set(root, "GameType", INT, mode, changes, "Gamemode: " + options["gamemode"])
    if "enable_cheats" in options and options.get("enable_cheats") is not None:
        on = 1 if options["enable_cheats"] else 0
        _set(root, "commandsEnabled", BYTE, on, changes,
             "Cheats/commands " + ("enabled" if on else "disabled"))
        if "cheatsEnabled" in root:
            _set(root, "cheatsEnabled", BYTE, on, changes,
                 "Cheats " + ("enabled" if on else "disabled"))
    if options.get("force_cheats"):
        # 1.0.51 Force Cheats (Professor's name): unlock cheats/commands
        # and clear the locks that grey out in-game gamemode switching
        # on imported maps.  Gamemode itself is NOT changed -- he picks
        # survival/creative in-game once cheats are on.  Fields are the
        # documented Bedrock level.dat tags (minecraft.wiki Bedrock
        # level format): commandsEnabled/cheatsEnabled (cheats),
        # ForceGameType (force player into GameType), IsHardcore
        # (locks gamemode to survival + difficulty hard), immutableWorld
        # (read-only world) and the locked-template flags.  Only tags
        # the game already wrote are touched, except commandsEnabled
        # which the existing cheats toggle already always writes.
        _set(root, "commandsEnabled", BYTE, 1, changes,
             "Force Cheats: commandsEnabled=1 (cheats/commands on)")
        for name in ("cheatsEnabled",):
            if name in root:
                _set(root, name, BYTE, 1, changes,
                     "Force Cheats: %s=1" % name)
            else:
                changes.append("Force Cheats: %s skipped (not in "
                               "level.dat; commandsEnabled carries it)"
                               % name)
        for name in ("ForceGameType", "IsHardcore", "isHardcore",
                     "immutableWorld", "isWorldTemplateOptionLocked",
                     "isFromLockedTemplate", "lockedTemplate"):
            t = root.get(name)
            if t is not None and t.type in (BYTE, INT) and t.value:
                root[name] = Tag(t.type, 0)
                changes.append("Force Cheats: %s cleared (was %s) -- "
                               "this lock can grey out gamemode "
                               "switching" % (name, t.value))
        changes.append("Force Cheats: gamemode left as-is -- switch "
                       "survival/creative in-game (settings or "
                       "/gamemode creative). WARNING: cheats on "
                       "disables achievement earning on this world")
    for key, (tag, val) in GAMERULES.items():
        if options.get(key):
            _set(root, tag, BYTE, val, changes, "Gamerule %s=%d" % (tag, val))
    if options.get("set_time_day"):
        t = root.get("Time")
        if t is None or t.type != LONG:
            raise MinecraftError("No Time field in level.dat; nothing was changed")
        _set(root, "Time", LONG, (t.value // 24000) * 24000 + 1000, changes, "Time set to day")
    if options.get("clear_weather"):
        for name, type_, val in (("rainTime", INT, 0), ("lightningTime", INT, 0),
                                 ("rainLevel", FLOAT, 0.0), ("lightningLevel", FLOAT, 0.0)):
            if name in root:
                _set(root, name, type_, val, changes, "Weather cleared")
    # Player fields only when present in level.dat (often in LevelDB on Xbox).
    player = root.get("Player")
    if player is not None and player.type == COMPOUND:
        p = player.value
        if options.get("xp_level") is not None:
            lvl = int(options["xp_level"])
            if not 0 <= lvl <= 10000: raise MinecraftError("XP level out of range")
            _set(p, "PlayerLevel", INT, lvl, changes, "XP level %d" % lvl)
        if options.get("full_health"):
            # Bedrock stores health in Attributes list when present.
            attrs = p.get("Attributes")
            if attrs is not None and attrs.type == LIST:
                for item in attrs.value[1]:
                    if item.type == COMPOUND and item.value.get("Name") and \
                       item.value["Name"].value == "minecraft:health":
                        top = item.value.get("DefaultMax") or item.value.get("Max")
                        if top is not None:
                            _set(item.value, "Current", FLOAT, float(top.value),
                                 changes, "Health full (existing max %g)" % top.value)
                        else:
                            changes.append("Health skipped: no max health in level.dat to fill to")
    elif options.get("xp_level") is not None or options.get("full_health"):
        changes.append("XP/health skipped: player data is not in level.dat on this world")
    if options.get("difficulty") in ("peaceful", "easy", "normal", "hard"):
        d = {"peaceful": 0, "easy": 1, "normal": 2, "hard": 3}[options["difficulty"]]
        _set(root, "Difficulty", INT, d, changes, "Difficulty: " + options["difficulty"])
    if options.get("inventory_preset"):
        changes.extend(apply_inventory_preset(root, options["inventory_preset"]))
    # ---- Expanded editor (1.0.3): full gamerules, world, player ----
    exp_ack = True  # 1.0.11: no ack checkbox; UI shows experimental toast, backup gates send
    def require_exp(what):
        pass  # experimental: UI toast only, no ack gate; backup gates send
    for tag, val in (options.get("gamerules") or {}).items():
        tag = str(tag).lower()
        if tag in BOOL_GAMERULES:
            _set(root, tag, BYTE, 1 if val else 0, changes,
                 "Gamerule %s=%s" % (tag, "true" if val else "false"))
        elif tag in INT_GAMERULES:
            lo, hi = INT_GAMERULES[tag]; v = int(val)
            if not lo <= v <= hi:
                raise MinecraftError("Gamerule %s out of range %d-%d" % (tag, lo, hi))
            _set(root, tag, INT, v, changes, "Gamerule %s=%d" % (tag, v))
        else:
            raise MinecraftError("Unknown gamerule: " + tag)
    if options.get("world_name"):
        name = str(options["world_name"]).strip()[:64]
        if name:
            _set(root, "LevelName", STRING, name, changes, "World name: " + name)
    for key, tag in (("spawn_x", "SpawnX"), ("spawn_y", "SpawnY"), ("spawn_z", "SpawnZ")):
        if options.get(key) is not None:
            v = int(options[key])
            if not -30000000 <= v <= 30000000:
                raise MinecraftError("Spawn coordinate out of range")
            _set(root, tag, INT, v, changes, "%s=%d" % (tag, v))
    if options.get("time_preset") in ("sunrise", "day", "noon", "sunset", "night", "midnight"):
        tick = {"sunrise": 0, "day": 1000, "noon": 6000, "sunset": 12000,
                "night": 13000, "midnight": 18000}[options["time_preset"]]
        t = root.get("Time")
        base = (t.value // 24000) * 24000 if t is not None and t.type == LONG else 0
        _set(root, "Time", LONG, base + tick, changes,
             "Time set to " + options["time_preset"])
    if "time_lock" in options and options.get("time_lock") is not None:
        _set(root, "dodaylightcycle", BYTE, 0 if options["time_lock"] else 1,
             changes, "Time locked (daylight cycle off)" if options["time_lock"]
             else "Time unlocked (daylight cycle on)")
    if options.get("weather") in ("clear", "rain", "thunder"):
        w = options["weather"]
        vals = {"clear": (0, 0, 0.0, 0.0), "rain": (12000, 0, 1.0, 0.0),
                "thunder": (12000, 12000, 1.0, 1.0)}[w]
        for nm, tp, v in zip(("rainTime", "lightningTime", "rainLevel", "lightningLevel"),
                             (INT, INT, FLOAT, FLOAT), vals):
            _set(root, nm, tp, v, changes, "Weather: " + w)
    if "weather_lock" in options and options.get("weather_lock") is not None:
        _set(root, "doweathercycle", BYTE, 0 if options["weather_lock"] else 1,
             changes, "Weather locked (weather cycle off)" if options["weather_lock"]
             else "Weather unlocked (weather cycle on)")
    if options.get("seed") is not None and str(options["seed"]).strip() != "":
        require_exp("Seed change")
        _set(root, "RandomSeed", LONG, int(options["seed"]), changes,
             "Seed changed [experimental]: only affects newly generated chunks; "
             "existing terrain does not change")
    for tag, val in (options.get("world_flags") or {}).items():
        if tag not in WORLD_FLAGS:
            raise MinecraftError("Unknown world flag: " + str(tag))
        if tag in EXPERIMENTAL_FLAGS and val:
            require_exp(tag)
        _set(root, tag, BYTE, 1 if val else 0, changes,
             "World flag %s=%s" % (tag, "on" if val else "off"))
    if options.get("nether_scale") is not None:
        v = int(options["nether_scale"])
        if not 1 <= v <= 64: raise MinecraftError("Nether scale out of range")
        _set(root, "NetherScale", INT, v, changes, "NetherScale=%d" % v)
    if options.get("server_chunk_tick_range") is not None:
        v = int(options["server_chunk_tick_range"])
        if not 0 <= v <= 64: raise MinecraftError("Chunk tick range out of range")
        _set(root, "serverChunkTickRange", INT, v, changes,
             "serverChunkTickRange=%d" % v)
    # Player abilities: root "abilities" compound (default-player template;
    # on Xbox ~local_player in LevelDB may override, hence the warning).
    _pstats = options.get("player_stats") or {}
    if _pstats.get("max_stats"):
        _merged_ab = dict(MAX_STATS["abilities"])
        _merged_ab.update(options.get("abilities") or {})
        options["abilities"] = _merged_ab
    elif _pstats.get("abilities"):
        _merged_ab = dict(_pstats["abilities"])
        _merged_ab.update(options.get("abilities") or {})
        options["abilities"] = _merged_ab
    abilities = options.get("abilities") or {}
    if abilities:
        if any(abilities.get(k) for k in ("op", "invulnerable", "mayfly", "instabuild")):
            require_exp("Operator/invulnerable/fly abilities")
        ab = root.get("abilities")
        if ab is None:
            ab = Tag(COMPOUND, {}); root["abilities"] = ab
        if ab.type != COMPOUND:
            raise MinecraftError("abilities has an unexpected type; nothing was changed")
        for tag, val in abilities.items():
            if tag in ABILITIES:
                _set(ab.value, tag, BYTE, 1 if val else 0, changes,
                     "Ability %s=%s" % (tag, "on" if val else "off"))
            elif tag in ("flySpeed", "walkSpeed"):
                v = float(val)
                if not 0 <= v <= 10: raise MinecraftError(tag + " out of range")
                _set(ab.value, tag, FLOAT, v, changes, "%s=%s" % (tag, v))
            elif tag in ("permissionsLevel", "playerPermissionsLevel"):
                v = int(val)
                if not 0 <= v <= 4: raise MinecraftError(tag + " out of range")
                _set(ab.value, tag, INT, v, changes, "%s=%d" % (tag, v))
            else:
                raise MinecraftError("Unknown ability: " + str(tag))
        changes.append("Abilities written to level.dat; if Xbox player data "
                       "lives in LevelDB (~local_player) they may be overridden")
        if any(k in abilities for k in ("flySpeed", "walkSpeed")):
            changes.append("walkSpeed/flySpeed: the game may reset ability "
                           "speeds on load; the Powers pack super speed is "
                           "the reliable speed route")
    # Hunger/saturation via Attributes when player data is present.
    if options.get("full_hunger"):
        player = root.get("Player")
        done = False
        if player is not None and player.type == COMPOUND:
            attrs = player.value.get("Attributes")
            if attrs is not None and attrs.type == LIST:
                for item in attrs.value[1]:
                    if item.type == COMPOUND and item.value.get("Name") and \
                       item.value["Name"].value in ("minecraft:player.hunger",
                                                    "minecraft:player.saturation"):
                        _set(item.value, "Current", FLOAT, 20.0, changes, "Hunger full")
                        done = True
        if not done:
            changes.append("Hunger skipped: player data is not in level.dat on this world")
    if options.get("achievements_reenable"):
        # [experimental] UNPROVEN on Xbox cloud worlds until live-tested.
        # Clears every documented level.dat blocker and forces Survival.
        # It cannot unlock achievements (Xbox-profile/server-side) and
        # cannot keep achievements while cheats/creative stay on.
        require_exp("Re-enable achievements")
        if options.get("enable_cheats") or options.get("force_cheats") or options.get("gamemode") == "creative":
            raise MinecraftError("Re-enable achievements conflicts with cheats/"
                "creative in the same edit: achievements cannot stay on "
                "while cheats or creative are enabled. Nothing was changed")
        cleared = []
        for name in ACHIEVEMENT_BLOCKER_FLAGS:
            t = root.get(name)
            if t is not None and t.type in (BYTE, INT) and t.value:
                root[name] = Tag(t.type, 0); cleared.append(name)
        exp = root.get("experiments")
        if exp is not None and exp.type == COMPOUND:
            for name, t in list(exp.value.items()):
                if t.type in (BYTE, INT) and t.value:
                    exp.value[name] = Tag(t.type, 0)
                    cleared.append("experiments." + name)
        gt = root.get("GameType")
        if gt is not None and gt.value != 0:
            _set(root, "GameType", INT, 0, changes,
                 "Gamemode forced to survival for achievements")
        if cleared:
            changes.append("Achievement blockers cleared [experimental]: "
                           + ", ".join(cleared))
        else:
            changes.append("No achievement blocker flags found in level.dat")
        status = achievement_status(root)
        if status["blockers"]:
            changes.append("WARNING: still blocked by " +
                           ", ".join(status["blockers"]) +
                           "; flat worlds cannot be converted safely")
        changes.append("WARNING: achievements re-enable is UNPROVEN on Xbox "
            "cloud worlds until live-tested. It does NOT unlock achievements "
            "(Xbox-profile-side) and behavior packs still block earning - "
            "remove packs first. Cheats/creative/inventory edits remain an "
            "achievement grey area")
    if options.get("player_stats"):
        require_exp("Player max stats")
        changes.extend(apply_player_stats(root, options["player_stats"],
                                          experimental_ack=exp_ack))
    if options.get("inventory_items"):
        require_exp("Full inventory item picker")
        changes.extend(apply_inventory_items(root, options["inventory_items"],
                                             experimental_ack=exp_ack))
    if options.get("armor_material") or options.get("gear_enchants"):
        changes.extend(apply_gear(root, options.get("armor_material") or "diamond",
                                  options.get("gear_enchants") or {},
                                  experimental_ack=exp_ack))
    if options.get("template_unlock"):
        require_exp("World template unlock")
        changes.extend(unlock_world_template(root))
    new = build_level_dat(version, root, trailing, header_bytes=_hb,
                          original_nbt_len=_nlen, codec=_codec,
                          codec_trailing=_codec_trailing,
                          original_encoded_len=_encoded_len,
                          wrapper_prefix=_wrapper)
    # Round-trip verify before anything leaves this function, including
    # that the trailing bytes survive the repack byte-for-byte.
    _d2 = parse_level_dat_detailed(new)
    v2, root2, trailing2, _decl2, hb2, _off2, nlen2 = _d2
    if trailing2 != trailing or build_level_dat(v2, root2, trailing2,
                                                header_bytes=hb2,
                                                original_nbt_len=nlen2,
                                                codec=getattr(_d2, "codec", None),
                                                codec_trailing=getattr(_d2, "codec_trailing", b""),
                                                original_encoded_len=getattr(_d2, "encoded_len", None),
                                                wrapper_prefix=getattr(_d2, "wrapper_prefix", b"")) != new:
        raise MinecraftError("level.dat repack verification failed; nothing was changed")
    return new, changes

def world_summary(data):
    _d = parse_level_dat_detailed(data)
    _v, root = _d[0], _d[1]
    def val(name):
        t = root.get(name); return t.value if t else None
    mode, hardcore = game_mode(root)
    cheats = _truthy(root, "commandsEnabled", "cheatsEnabled")
    current = {}
    for name, t in root.items():
        if t.type in (BYTE, SHORT, INT, LONG, FLOAT, DOUBLE, STRING):
            current[name] = t.value
    ab = root.get("abilities")
    if ab is not None and ab.type == COMPOUND:
        current["abilities"] = {k: v.value for k, v in ab.value.items()
                                if v.type in (BYTE, SHORT, INT, LONG, FLOAT, DOUBLE, STRING)}
    player = root.get("Player")
    if player is not None and player.type == COMPOUND:
        pl = {}
        for name, t in player.value.items():
            if t.type in (BYTE, SHORT, INT, LONG, FLOAT, DOUBLE, STRING):
                pl[name] = t.value
        pos = player.value.get("Pos")
        if pos is not None and pos.type == LIST:
            pl["Pos"] = [i.value for i in pos.value[1]]
        attrs = player.value.get("Attributes")
        if attrs is not None and attrs.type == LIST:
            pl["Attributes"] = {}
            for it in attrs.value[1]:
                if it.type == COMPOUND and it.value.get("Name"):
                    pl["Attributes"][it.value["Name"].value] = {
                        k: v.value for k, v in it.value.items()
                        if v.type in (BYTE, SHORT, INT, LONG, FLOAT, DOUBLE)}
        current["player"] = pl
    return {"current": current, "levelName": val("LevelName"), "gameType": val("GameType"),
            "gameMode": mode, "isHardcore": hardcore,
            "difficulty": val("Difficulty"),
            "difficultyLabel": DIFFICULTIES.get(val("Difficulty")),
            "commandsEnabled": val("commandsEnabled"),
            "cheatsEnabled": cheats,
            "lastPlayed": val("LastPlayed"), "seed": val("RandomSeed"),
            "achievements": achievement_status(root),
            "inventory": inventory_summary(root),
            "wrap": getattr(_d, "codec", None) or
                    ("xbox-atom" if getattr(_d, "wrapper_prefix", b"") else None)}

# The Xbox atom wrapper. Professor's 1.0.18 diagnostic proved the
# level.dat bytes directly -- 00 02 00 00 00 00 01 00 00 00 00 00 00
# 09 "level.dat" + a normal Bedrock level.dat. Open-source Xbox
# Minecraft downloader evidence confirms the general layout for every
# world atom: that fixed 13-byte prefix, a ONE-byte relative-path
# length, the UTF-8 logical path ("level.dat", "levelname.txt",
# "db/000052.log", ...), then the raw file contents. (The old
# 12-byte prefix + big-endian u16 spelling produced identical bytes
# for paths under 256 bytes; the one-byte field is the real limit.)
XBOX_ATOM_PREFIX = bytes.fromhex("00020000000001000000000000")


def xbox_atom_wrapper(filename):
    name = str(filename).encode("utf-8")
    if not 1 <= len(name) <= 255:
        raise MinecraftError(
            "World file path %r does not fit the Xbox atom wrapper "
            "(1-255 UTF-8 bytes). Nothing was uploaded." % str(filename))
    return XBOX_ATOM_PREFIX + bytes([len(name)]) + name


def unwrap_xbox_atom(data):
    """(logical path, payload) when data carries the Xbox atom
    wrapper, else None. The full 13-byte magic plus a plausible
    UTF-8 relative path must match, so ordinary world files are
    never mistaken for wrapped atoms."""
    data = bytes(data or b"")
    if len(data) < 14 or not data.startswith(XBOX_ATOM_PREFIX):
        return None
    size = data[13]
    if size == 0 or len(data) < 14 + size:
        return None
    try:
        path = data[14:14 + size].decode("utf-8")
    except UnicodeDecodeError:
        return None
    if (not path or path.startswith(("/", "\\")) or "\\" in path
            or ".." in path.split("/")
            or any(ord(c) < 32 for c in path)):
        return None
    return path, data[14 + size:]


def wrap_xbox_atom(filename, data):
    """Wrap one logical world file as an Xbox atom, idempotently.

    Already wrapped for the same logical path comes back
    byte-for-byte (downloaded atoms must never be double-wrapped);
    wrapped for a different path is rewrapped around its payload
    under the path it is actually being sent as."""
    data = bytes(data)
    existing = unwrap_xbox_atom(data)
    if existing is not None:
        if existing[0] == str(filename):
            return data
        data = existing[1]
    return xbox_atom_wrapper(filename) + data


import io, zipfile

def validate_world_files(files, require_db=True):
    """files: {path: bytes}. Refuse anything that is not a Bedrock world."""
    names = set(files)
    if 'level.dat' not in names:
        raise MinecraftError('Not a Minecraft world: level.dat missing. Nothing was uploaded.')
    parse_level_dat(files['level.dat'])  # raises plain-words if malformed
    if require_db and not any(n.startswith('db/') for n in names):
        raise MinecraftError('Not a Minecraft world: db/ folder (LevelDB) missing. Nothing was uploaded.')
    for n in names:
        if n.startswith('/') or '..' in n.split('/'):
            raise MinecraftError('World file has an unsafe path: %s. Nothing was uploaded.' % n)
    return True

def read_mcworld(data):
    """Parse .mcworld / world zip bytes -> {path: bytes}, validated."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        raise MinecraftError('That file is not a .mcworld/zip. Nothing was uploaded.')
    files = {}
    for info in z.infolist():
        if info.is_dir():
            continue
        name = info.filename.replace('\\', '/')
        # Strip a single wrapping folder if present.
        files[name] = z.read(info)
    if 'level.dat' not in files:
        roots = {n.split('/')[0] for n in files if '/' in n}
        if len(roots) == 1:
            root = roots.pop() + '/'
            files = {n[len(root):]: v for n, v in files.items() if n.startswith(root)}
    validate_world_files(files)
    return files

def build_mcworld(files, require_db=True):
    validate_world_files(files, require_db=require_db)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name in sorted(files):
            data = files[name]
            unwrapped = unwrap_xbox_atom(data)
            if unwrapped is not None and unwrapped[0] == name:
                data = unwrapped[1]   # .mcworld holds raw files, not Xbox atoms
            z.writestr(name, data)
    return buf.getvalue()


# ---- Inventory editor (player data in level.dat; on Xbox it often lives in
# LevelDB ~local_player instead, in which case we report skipped, never guess)
ENCHANT = {"protection": 0, "fire_protection": 1, "feather_falling": 2,
           "blast_protection": 3, "projectile_protection": 4, "thorns": 5,
           "respiration": 6, "depth_strider": 7, "aqua_affinity": 8,
           "sharpness": 9, "smite": 10, "bane_of_arthropods": 11,
           "knockback": 12, "fire_aspect": 13, "looting": 14,
           "efficiency": 15, "silk_touch": 16, "unbreaking": 17,
           "fortune": 18, "power": 19, "punch": 20, "flame": 21,
           "infinity": 22, "mending": 26}
def _item(name, count=1, slot=0, enchants=None):
    item = {"Name": Tag(STRING, name), "Count": Tag(BYTE, count),
            "Damage": Tag(SHORT, 0), "Slot": Tag(BYTE, slot),
            "WasPickedUp": Tag(BYTE, 0)}
    if enchants:
        lst = []
        for en, lvl in enchants:
            if en not in ENCHANT: raise MinecraftError("Unknown enchantment: " + en)
            lst.append(Tag(COMPOUND, {"id": Tag(SHORT, ENCHANT[en]),
                                      "lvl": Tag(SHORT, int(lvl))}))
        item["tag"] = Tag(COMPOUND, {"ench": Tag(LIST, (COMPOUND, lst))})
    return Tag(COMPOUND, item)

INVENTORY_PRESETS = {
    "starter_kit": [("minecraft:diamond_sword", 1, None), ("minecraft:diamond_pickaxe", 1, None),
                    ("minecraft:diamond_axe", 1, None), ("minecraft:shield", 1, None),
                    ("minecraft:cooked_beef", 64, None), ("minecraft:torch", 64, None),
                    ("minecraft:oak_planks", 64, None), ("minecraft:bed", 1, None)],
    "enchanted_gear": [("minecraft:netherite_sword", 1, [("sharpness", 5), ("looting", 3), ("unbreaking", 3), ("mending", 1)]),
                       ("minecraft:netherite_pickaxe", 1, [("efficiency", 5), ("fortune", 3), ("unbreaking", 3), ("mending", 1)]),
                       ("minecraft:netherite_helmet", 1, [("protection", 4), ("unbreaking", 3), ("mending", 1)]),
                       ("minecraft:netherite_chestplate", 1, [("protection", 4), ("unbreaking", 3), ("mending", 1)]),
                       ("minecraft:netherite_leggings", 1, [("protection", 4), ("unbreaking", 3), ("mending", 1)]),
                       ("minecraft:netherite_boots", 1, [("protection", 4), ("feather_falling", 4), ("unbreaking", 3), ("mending", 1)]),
                       ("minecraft:elytra", 1, [("unbreaking", 3), ("mending", 1)]),
                       ("minecraft:totem_of_undying", 3, None)],
    # Eggs plus the gear to kill what they spawn (Professor, 1.0.44).
    # Combat first so it lands in the earliest free slots; like the
    # other kits this adds to free inventory slots, it does not
    # replace equipped armor/offhand. Vanilla enchant caps only.
    "spawn_eggs": [("minecraft:netherite_sword", 1, [("sharpness", 5), ("fire_aspect", 2), ("looting", 3), ("unbreaking", 3), ("mending", 1)]),
                   ("minecraft:bow", 1, [("power", 5), ("punch", 2), ("flame", 1), ("infinity", 1), ("unbreaking", 3)]),
                   ("minecraft:arrow", 64, None),
                   ("minecraft:shield", 1, [("unbreaking", 3), ("mending", 1)]),
                   ("minecraft:netherite_helmet", 1, [("protection", 4), ("unbreaking", 3), ("mending", 1)]),
                   ("minecraft:netherite_chestplate", 1, [("protection", 4), ("unbreaking", 3), ("mending", 1)]),
                   ("minecraft:netherite_leggings", 1, [("protection", 4), ("unbreaking", 3), ("mending", 1)]),
                   ("minecraft:netherite_boots", 1, [("protection", 4), ("feather_falling", 4), ("unbreaking", 3), ("mending", 1)]),
                   ("minecraft:totem_of_undying", 1, None),
                   ("minecraft:cooked_beef", 64, None), ("minecraft:golden_apple", 16, None),
                   ("minecraft:zombie_spawn_egg", 16, None), ("minecraft:skeleton_spawn_egg", 16, None),
                   ("minecraft:creeper_spawn_egg", 16, None), ("minecraft:villager_spawn_egg", 16, None),
                   ("minecraft:cow_spawn_egg", 16, None), ("minecraft:pig_spawn_egg", 16, None),
                   ("minecraft:warden_spawn_egg", 4, None), ("minecraft:ender_dragon_spawn_egg", 1, None)],
    "redstone_kit": [("minecraft:redstone", 64, None), ("minecraft:repeater", 16, None),
                     ("minecraft:comparator", 16, None), ("minecraft:piston", 16, None),
                     ("minecraft:sticky_piston", 16, None), ("minecraft:observer", 16, None),
                     ("minecraft:hopper", 16, None), ("minecraft:tnt", 16, None)],
    "nether_kit": [("minecraft:obsidian", 64, None), ("minecraft:flint_and_steel", 1, None),
                   ("minecraft:golden_apple", 8, None),
                   ("minecraft:ender_pearl", 16, None), ("minecraft:blaze_rod", 16, None)],
    "ocean_kit": [("minecraft:conduit", 1, None), ("minecraft:heart_of_the_sea", 1, None),
                  ("minecraft:nautilus_shell", 8, None), ("minecraft:trident", 1, None),
                  ("minecraft:turtle_helmet", 1, None), ("minecraft:sponge", 16, None)],
    "max_tools": [("minecraft:netherite_axe", 1, [("efficiency", 5), ("unbreaking", 3), ("mending", 1)]),
                  ("minecraft:netherite_shovel", 1, [("efficiency", 5), ("unbreaking", 3), ("mending", 1)]),
                  ("minecraft:netherite_hoe", 1, [("efficiency", 5), ("unbreaking", 3), ("mending", 1)]),
                  ("minecraft:bow", 1, [("power", 5), ("infinity", 1), ("unbreaking", 3)]),
                  ("minecraft:arrow", 64, None), ("minecraft:crossbow", 1, [("unbreaking", 3), ("mending", 1)])],
    "builder_blocks": [("minecraft:diamond_block", 64, None), ("minecraft:netherite_block", 16, None),
                       ("minecraft:beacon", 4, None), ("minecraft:enchanting_table", 1, None),
                       ("minecraft:anvil", 4, None), ("minecraft:ender_chest", 4, None)],
}

# 1.0.26: Bedrock Player.Inventory commonly carries a placeholder
# compound for EVERY slot (empty Name / minecraft:air / Count 0).
# Counting any compound with a Slot made a fresh survival world look
# 36/36 full. Only a real named item with Count > 0 occupies a slot.
def _item_slot(it):
    if it is None or it.type != COMPOUND:
        return None
    t = it.value.get("Slot")
    return t.value if t is not None and isinstance(t.value, int) else None

def _item_occupied(it):
    if _item_slot(it) is None:
        return False
    name_t, count_t = it.value.get("Name"), it.value.get("Count")
    name = str(name_t.value).strip().lower() if name_t is not None else ""
    count = count_t.value if count_t is not None and isinstance(count_t.value, (int, float)) else 0
    return name not in ("", "air", "minecraft:air") and count > 0

def _occupied_slots(items):
    return {_item_slot(it) for it in items if _item_occupied(it)}

def _place_item(items, slot, item, positional=False):
    """Put item in slot, in the exact shape a real Xbox player uses
    (Professor's 26.71 world, audited 1.0.59).

    Inventory/EnderChestInventory: 36/27 entries in slot order, each
    carrying its Slot tag (empty slots are placeholders). Replace the
    matching entry IN PLACE -- the old code removed it and appended the
    item at the end, scrambling the order the game wrote.

    Armor/Offhand/Mainhand: POSITIONAL lists. Real entries carry NO
    Slot tag at all (Armor is 5 compounds, empty ones completely
    empty; Offhand 1). The old code searched by Slot, found nothing,
    and appended -- the equipped item landed past the entries the game
    reads, so armor/offhand edits never showed in game. Replace by
    index, keep the list length, strip any Slot tag."""
    if positional:
        if item.type == COMPOUND:
            item = Tag(COMPOUND, {k: v for k, v in item.value.items()
                                  if k != "Slot"})
        while len(items) <= slot:
            items.append(Tag(COMPOUND, {}))
        items[slot] = item
        return
    placed = False
    out = []
    for it in items:
        if _item_slot(it) == slot:
            if not placed:
                out.append(item); placed = True
            # duplicate slot entries are dropped, never kept
        else:
            out.append(it)
    if not placed:
        idx = next((i for i, it in enumerate(out)
                    if (_item_slot(it) or 0) > slot), len(out))
        out.insert(idx, item)
    items[:] = out

def _sync_mainhand(p):
    """Mainhand mirrors the selected inventory slot (real 26.71 player:
    SelectedInventorySlot 0, Mainhand[0] = copy of Inventory[0] minus
    Slot). Editing the selected slot without updating Mainhand leaves
    a stale copy of the old held item for the game to restore. Only
    syncs when the game already wrote Mainhand; never invents it."""
    import copy as _copy
    mh = p.get("Mainhand"); inv = p.get("Inventory")
    sel = p.get("SelectedInventorySlot")
    if (mh is None or mh.type != LIST or inv is None or inv.type != LIST
            or sel is None or not isinstance(sel.value, int)):
        return
    held = next((it for it in inv.value[1]
                 if _item_slot(it) == sel.value and _item_occupied(it)), None)
    items = mh.value[1]
    if held is None:
        entry = Tag(COMPOUND, {})
    else:
        entry = Tag(COMPOUND, {k: _copy.deepcopy(v)
                               for k, v in held.value.items() if k != "Slot"})
    if items:
        items[0] = entry
    else:
        items.append(entry)

def inventory_summary(root):
    """Real level.dat inventory, or plainly unavailable. Never a
    default/fake inventory."""
    player = root.get("Player")
    if player is None or player.type != COMPOUND:
        return {"available": False, "occupied": None, "free": None, "items": [],
                "detail": "Player data is not in level.dat on this world "
                          "(LevelDB) — Wockcraft can't read the inventory."}
    inv = player.value.get("Inventory")
    if inv is None or inv.type != LIST:
        return {"available": False, "occupied": None, "free": None, "items": [],
                "detail": "No Inventory list in the level.dat Player tag — "
                          "Wockcraft can't read the inventory."}
    items = []
    for it in inv.value[1]:
        if _item_occupied(it) and 0 <= _item_slot(it) <= 35:
            items.append({"slot": _item_slot(it),
                          "name": str(it.value["Name"].value),
                          "count": int(it.value["Count"].value)})
    items.sort(key=lambda x: x["slot"])
    used = {x["slot"] for x in items}
    return {"available": True, "occupied": len(used), "free": 36 - len(used),
            "items": items,
            "detail": "%d of 36 slots used, %d free (level.dat Player tag)."
                      % (len(used), 36 - len(used))}


# 1.0.43: FULL survival presets (Professor): every one of 36 inventory
# slots + 4 armor + offhand, replacing what is there (backup gates the
# send). Ids validated at apply time against the verified catalog and
# counts against max stack; enchantments vanilla caps only.
def _full_tier(tools, armor, food, extras, ench=None, offhand="shield"):
    e=ench or {}
    hot=[(tools+"_sword",1,e.get("sword")),(tools+"_pickaxe",1,e.get("pick")),
         (tools+"_axe",1,e.get("tool")),(tools+"_shovel",1,e.get("tool")),
         ("bow",1,e.get("bow")),(food,64,None),("torch",64,None),
         ("cobblestone",64,None),("water_bucket",1,None)]
    assert len(hot+extras)==36, (tools,len(hot+extras))
    return {"inventory":hot+extras,
            "armor":[(armor+"_"+x,1,e.get(x) or e.get("armor")) for x in
                     ("helmet","chestplate","leggings","boots")],
            "offhand":(offhand,1,None)}
def _stacks(*pairs): return [(i,c,None) for i,c in pairs]
_MAX={"sword":[("sharpness",5),("looting",3),("unbreaking",3),("mending",1)],
 "pick":[("efficiency",5),("fortune",3),("unbreaking",3),("mending",1)],
 "tool":[("efficiency",5),("unbreaking",3),("mending",1)],
 "bow":[("power",5),("infinity",1),("unbreaking",3)],
 "armor":[("protection",4),("unbreaking",3),("mending",1)],
 "helmet":[("protection",4),("respiration",3),("aqua_affinity",1),("unbreaking",3),("mending",1)],
 "boots":[("protection",4),("feather_falling",4),("depth_strider",3),("unbreaking",3),("mending",1)]}
_MID={"sword":[("sharpness",3),("unbreaking",2)],"pick":[("efficiency",3),("unbreaking",2)],
 "tool":[("efficiency",2)],"bow":[("power",3)],"armor":[("protection",2)]}
FULL_INVENTORY_PRESETS={
 "full_starter":_full_tier("stone","leather","bread",_stacks(
  ("arrow",64),("oak_planks",64),("oak_log",64),("dirt",64),("gravel",64),
  ("sand",64),("coal",64),("stick",64),("chest",8),("crafting_table",1),
  ("furnace",4),("bed",1),("bucket",4),("flint_and_steel",1),("shears",1),
  ("fishing_rod",1),("oak_boat",1),("ladder",64),("oak_fence",64),
  ("oak_door",8),("white_wool",64),("glass",64),("string",32),("bone",32),
  ("baked_potato",64),("cooked_chicken",64),("campfire",2))),
 "full_iron":_full_tier("iron","iron","cooked_beef",_stacks(
  ("arrow",64),("iron_ingot",64),("coal",64),("oak_planks",64),("cobblestone",64),
  ("glass",64),("torch",64),("chest",16),("furnace",8),("blast_furnace",2),
  ("smoker",2),("anvil",1),("bed",1),("lava_bucket",1),("milk_bucket",1),
  ("flint_and_steel",1),("shears",1),("fishing_rod",1),("compass",1),
  ("clock",1),("oak_boat",1),("ladder",64),("rail",64),("minecart",4),
  ("redstone",64),("lapis_lazuli",64),("gold_ingot",32))),
 "full_diamond":_full_tier("diamond","diamond","cooked_beef",_stacks(
  ("arrow",64),("diamond",64),("iron_ingot",64),("gold_ingot",64),
  ("emerald",64),("redstone",64),("lapis_lazuli",64),("obsidian",64),
  ("ender_pearl",16),("ender_chest",2),("enchanting_table",1),("bookshelf",15),
  ("anvil",2),("experience_bottle",64),("golden_apple",16),("tnt",64),
  ("chest",16),("bed",1),("lava_bucket",1),("flint_and_steel",1),
  ("spyglass",1),("compass",1),("blaze_rod",32),("ender_eye",16),
  ("glowstone",64),("sea_lantern",64),("golden_carrot",64)),_MID),
 "full_netherite_max":_full_tier("netherite","netherite","golden_carrot",
  [("elytra",1,[("unbreaking",3),("mending",1)]),("trident",1,None),
   ("crossbow",1,[("unbreaking",3),("mending",1)])]+_stacks(
  ("arrow",64),("firework_rocket",64),("totem_of_undying",1),
  ("enchanted_golden_apple",16),("golden_apple",64),("netherite_ingot",64),
  ("diamond",64),("emerald",64),("iron_ingot",64),("obsidian",64),
  ("ender_pearl",16),("ender_chest",4),("undyed_shulker_box",1),
  ("experience_bottle",64),("tnt",64),("anvil",4),("enchanting_table",1),
  ("bookshelf",15),("beacon",1),("conduit",1),("bed",1),("lava_bucket",1),
  ("spyglass",1),("name_tag",16)),_MAX,offhand="totem_of_undying"),
}
# beacon/conduit counts checked against catalog at apply time.

def _apply_full_preset(root, preset):
    spec=FULL_INVENTORY_PRESETS[preset]
    catalog={e["id"]:e for e in item_catalog()}
    if not catalog: raise MinecraftError("Item catalog unavailable; nothing was changed")
    allitems=spec["inventory"]+spec["armor"]+[spec["offhand"]]
    for iid,count,ench in allitems:
        if iid not in catalog: raise MinecraftError("Preset item not in verified catalog: %s; nothing was changed"%iid)
        if not 1<=count<=catalog[iid]["maxStack"]: raise MinecraftError("Preset count over max stack: %s; nothing was changed"%iid)
        for n,l in ench or []:
            if l>ENCHANT_CAPS.get(n,0): raise MinecraftError("Preset enchant over vanilla cap: %s"%n)
    player=root.get("Player")
    if player is None or player.type!=COMPOUND:
        return ["Inventory skipped: player data is not in level.dat on this world (LevelDB)"]
    p=player.value
    def put(name,items,positional=False):
        lst=p.get(name)
        if lst is None: lst=Tag(LIST,(COMPOUND,[])); p[name]=lst
        if lst.type!=LIST: raise MinecraftError("Player %s has an unexpected type; nothing was changed"%name)
        old=lst.value[1]
        made=[_item("minecraft:"+i,c,slot,e) for slot,(i,c,e) in enumerate(items)]
        if positional:
            # Armor/Offhand are positional, no Slot tags; keep any extra
            # entries the game wrote past the ones we replace (real
            # Armor has 5 entries, we equip 4).
            made=[Tag(COMPOUND,{k:v for k,v in it.value.items() if k!="Slot"})
                  for it in made]
            made+=old[len(made):]
        lst.value=(COMPOUND,made)
    put("Inventory",spec["inventory"]); put("Armor",spec["armor"],True)
    put("Offhand",[spec["offhand"]],True); _sync_mainhand(p)
    return ["Full inventory preset: %s — all 36 slots + armor + offhand replaced. "
            "WARNING: inventory edits are an achievement grey area"%preset]


def apply_inventory_preset(root, preset):
    if preset in FULL_INVENTORY_PRESETS:
        return _apply_full_preset(root, preset)
    if preset not in INVENTORY_PRESETS:
        raise MinecraftError("Unknown inventory preset: " + str(preset))
    player = root.get("Player")
    if player is None or player.type != COMPOUND:
        return ["Inventory skipped: player data is not in level.dat on this world "
                "(it lives in LevelDB; editing that needs the native LevelDB route)"]
    p = player.value
    inv = p.get("Inventory")
    if inv is None:
        inv = Tag(LIST, (COMPOUND, [])); p["Inventory"] = inv
    if inv.type != LIST:
        raise MinecraftError("Player Inventory has an unexpected type; nothing was changed")
    items = inv.value[1]
    used = _occupied_slots(items)
    free = [s for s in range(36) if s not in used]
    wanted = INVENTORY_PRESETS[preset]
    if len(free) < len(wanted):
        raise MinecraftError("Not enough free inventory slots (%d free, %d needed); "
                             "nothing was changed" % (len(free), len(wanted)))
    for slot, (name, count, ench) in zip(free, wanted):
        _place_item(items, slot, _item(name, count, slot, ench))
    _sync_mainhand(p)
    return ["Inventory preset added: %s (%d items). WARNING: inventory edits are "
            "an achievement grey area" % (preset, len(wanted))]


# ---- 1.0.7: preset packages, enchant/armor gear, scoreboard, template ----
PRESET_PACKAGES = {
    "survival_starter": {"label": "Survival Starter", "options": {
        "gamemode": "survival", "difficulty": "normal",
        "inventory_preset": "starter_kit", "time_preset": "day",
        "weather": "clear",
        "gamerules": {"keepinventory": True, "showcoordinates": True}}},
    "maxed_survival": {"label": "Maxed Survival", "experimental": True, "options": {
        "gamemode": "survival", "difficulty": "hard",
        "inventory_preset": "enchanted_gear", "xp_level": 100,
        "full_health": True, "full_hunger": True, "time_preset": "day",
        "weather": "clear",
        "gamerules": {"keepinventory": True, "showcoordinates": True,
                      "naturalregeneration": True},
        "abilities": {"mayfly": True, "invulnerable": True}}},
    "creative_builder": {"label": "Creative Builder", "options": {
        "gamemode": "creative", "enable_cheats": True,
        "inventory_preset": "builder_blocks", "time_preset": "day",
        "time_lock": True, "weather": "clear", "weather_lock": True,
        "gamerules": {"showcoordinates": True, "mobgriefing": False}}},
    "horror_night": {"label": "Horror Night", "options": {
        "gamemode": "survival", "difficulty": "hard",
        "time_preset": "night", "time_lock": True, "weather": "thunder",
        "gamerules": {"mobgriefing": True, "naturalregeneration": False,
                      "doinsomnia": True, "showcoordinates": False,
                      "keepinventory": False}}},
    "peaceful_farm": {"label": "Peaceful Farm", "options": {
        "gamemode": "survival", "difficulty": "peaceful",
        "time_preset": "day", "weather": "clear",
        "gamerules": {"keepinventory": True, "mobgriefing": False,
                      "naturalregeneration": True, "falldamage": False,
                      "showcoordinates": True}}},
}

ENCHANT_CAPS = {"protection": 4, "fire_protection": 4, "feather_falling": 4,
                "blast_protection": 4, "projectile_protection": 4, "thorns": 3,
                "respiration": 3, "depth_strider": 3, "aqua_affinity": 1,
                "sharpness": 5, "smite": 5, "bane_of_arthropods": 5,
                "knockback": 2, "fire_aspect": 2, "looting": 3,
                "efficiency": 5, "silk_touch": 1, "unbreaking": 3,
                "fortune": 3, "power": 5, "punch": 2, "flame": 1,
                "infinity": 1, "mending": 1}
ARMOR_MATERIALS = ("leather", "chainmail", "iron", "golden", "diamond", "netherite")
_ARMOR_ENCH = ("protection", "fire_protection", "blast_protection",
               "projectile_protection", "thorns", "unbreaking", "mending")
def apply_gear(root, material, enchants, experimental_ack=False):
    """Armor set (material) + sword + pickaxe with chosen enchant levels.
    Vanilla caps enforced; over-cap is [experimental] + ack, hard cap 10.
    Skips plainly when player data is not in level.dat."""
    if material not in ARMOR_MATERIALS:
        raise MinecraftError("Unknown armor material: " + str(material))
    clean = {}
    for name, lvl in (enchants or {}).items():
        if name not in ENCHANT_CAPS:
            raise MinecraftError("Unknown enchantment: " + str(name))
        lvl = int(lvl)
        if lvl <= 0:
            continue
        if lvl > ENCHANT_CAPS[name]:
            if lvl > 10:
                raise MinecraftError("%s level %d is over the hard cap 10" % (name, lvl))
        clean[name] = lvl
    player = root.get("Player")
    if player is None or player.type != COMPOUND:
        return ["Enchant/armor gear skipped: player data is not in level.dat "
                "on this world (it lives in LevelDB)"]
    p = player.value
    inv = p.get("Inventory")
    if inv is None:
        inv = Tag(LIST, (COMPOUND, [])); p["Inventory"] = inv
    if inv.type != LIST:
        raise MinecraftError("Player Inventory has an unexpected type; nothing was changed")
    def pick(names):
        return [(n, clean[n]) for n in names if n in clean]
    gear = [("minecraft:%s_%s" % (material, piece),
             pick(_ARMOR_ENCH + (("feather_falling", "depth_strider") if piece == "boots" else ())
                  + (("respiration", "aqua_affinity") if piece == "helmet" else ())))
            for piece in ("helmet", "chestplate", "leggings", "boots")]
    tool_mat = "golden" if material == "golden" else \
        ("iron" if material in ("leather", "chainmail") else material)
    gear.append(("minecraft:%s_sword" % tool_mat,
                 pick(("sharpness", "smite", "bane_of_arthropods", "knockback",
                       "fire_aspect", "looting", "unbreaking", "mending"))))
    gear.append(("minecraft:%s_pickaxe" % tool_mat,
                 pick(("efficiency", "silk_touch", "fortune", "unbreaking", "mending"))))
    items = inv.value[1]
    used = _occupied_slots(items)
    free = [s for s in range(36) if s not in used]
    if len(free) < len(gear):
        raise MinecraftError("Not enough free inventory slots (%d free, %d needed); "
                             "nothing was changed" % (len(free), len(gear)))
    for slot, (name, ench) in zip(free, gear):
        _place_item(items, slot, _item(name, 1, slot, ench or None))
    _sync_mainhand(player.value)
    over = [n for n, l in clean.items() if l > ENCHANT_CAPS[n]]
    label = "Gear added: %s armor set + %s sword/pickaxe" % (material, tool_mat)
    if clean:
        label += " (" + ", ".join("%s %d" % kv for kv in sorted(clean.items())) + ")"
    if over:
        label += " [experimental over-cap: %s; game may clamp]" % ", ".join(sorted(over))
    return [label + ". WARNING: inventory edits are an achievement grey area"]

TEMPLATE_FLAGS = ("isWorldTemplate", "isWorldTemplateOptionLocked",
                  "isFromLockedTemplate", "hasLockedBehaviorPack",
                  "hasLockedResourcePack")  # present-only; guessed spellings removed 1.0.26
def unlock_world_template(root):
    """[experimental] Clear template/locked flags present in level.dat."""
    cleared = []
    for name in TEMPLATE_FLAGS:
        t = root.get(name)
        if t is not None and t.type in (BYTE, INT) and t.value:
            root[name] = Tag(t.type, 0)
            cleared.append(name)
    if not cleared:
        return ["World template unlock [experimental] skipped: no template/"
                "locked flag present in level.dat"]
    return ["World template unlock [experimental]: cleared " + ", ".join(cleared) +
            ". WARNING: template worlds may re-lock or lose marketplace "
            "content; backup + Send to Xbox confirmation still gate the send"]

def _nbt_plain(tag, depth=0):
    if depth > 6:
        return "..."
    if tag.type == COMPOUND:
        return {k: _nbt_plain(v, depth + 1) for k, v in list(tag.value.items())[:50]}
    if tag.type == LIST:
        return [_nbt_plain(i, depth + 1) for i in tag.value[1][:50]]
    if tag.type == BYTE_ARRAY:
        return "<%d bytes>" % len(tag.value)
    return tag.value

def scoreboard_summary(files):
    """Read-only: objectives/scores from level.dat if present, else the
    world's scoreboard.dat. Never writes. Direct scoreboard writes stay
    blocked (LevelDB/native route)."""
    found = []
    if "level.dat" in files:
        _v, root = parse_level_dat(files["level.dat"])
        for name, tag in root.items():
            low = name.lower()
            if "score" in low or "objective" in low:
                found.append((name, tag))
    if not found and "scoreboard.dat" in files:
        raw = files["scoreboard.dat"]
        root = None
        for candidate in (raw, None):
            try:
                if candidate is None:
                    _v, root = parse_level_dat(raw)
                else:
                    r = _Reader(candidate)
                    if r.u8() != COMPOUND:
                        raise MinecraftError("not a compound")
                    r.string(); root = _read_payload(r, COMPOUND)
                break
            except Exception:
                root = None
        if root is not None:
            found = list(root.items())
    if not found:
        return {"present": False, "objectives": [],
                "detail": "No scoreboard/objectives found in level.dat or "
                          "scoreboard.dat (they may live in LevelDB). "
                          "Read-only viewer; no writes."}
    objectives, scores = [], 0
    for name, tag in found:
        plain = _nbt_plain(tag)
        def walk(x):
            nonlocal scores
            if isinstance(x, dict):
                if "Name" in x or "name" in x:
                    objectives.append({k: x[k] for k in
                        ("Name", "name", "Criteria", "criteria", "DisplayName",
                         "displayName", "Score", "score") if k in x})
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        walk(plain)
        if "score" in name.lower() and isinstance(plain, list):
            scores = len(plain)
    return {"present": True, "objectives": objectives[:100], "scores": scores,
            "fields": [n for n, _t in found],
            "detail": "Read-only viewer; direct scoreboard writes are blocked "
                      "(LevelDB/native route)."}


# ---- 1.0.11: full item picker (any Bedrock item) ----
def item_catalog():
    if _items_data is None:
        return []
    return [{"id": i, "name": n, "category": c, "maxStack": m}
            for (i, n, c, m) in _items_data.BEDROCK_ITEMS]

def _enchant_map():
    m = dict(ENCHANT)
    if _items_data is not None:
        m.update(getattr(_items_data, "ENCHANTMENTS_FULL", {}) or {})
    return m

_ARMOR_SLOTS = {"armor_helmet": 0, "armor_chestplate": 1,
                "armor_leggings": 2, "armor_boots": 3}

def validate_inventory_picks(picks, addon_items=(), explicit_only=False):
    """Clean inventory picks or a plain refusal (1.0.44). Vanilla ids
    must be in the verified catalog; addon ids must be exact ids a
    bound pack in THIS world declares (caller supplies them)."""
    if not isinstance(picks, list) or not picks:
        raise MinecraftError("No items chosen; nothing was changed")
    if len(picks) > (41 if explicit_only else 64):
        raise MinecraftError("Too many items at once; nothing was changed")
    catalog = {e["id"]: e for e in item_catalog()}
    if not catalog:
        raise MinecraftError("Item catalog unavailable; nothing was changed")
    addon = {}
    for a in addon_items or ():
        if isinstance(a, dict) and isinstance(a.get("id"), str):
            addon.setdefault(a["id"], a.get("pack") or "addon pack")
        elif isinstance(a, str):
            addon.setdefault(a, "addon pack")
    ench_map, clean, seen = _enchant_map(), [], set()
    for pick in picks:
        if not isinstance(pick, dict):
            raise MinecraftError("Bad item entry; nothing was changed")
        raw = str(pick.get("id", "")).strip()
        if raw in addon:
            full, display, cap = raw, raw, 64
        else:
            iid = raw.lower()
            iid = iid[10:] if iid.startswith("minecraft:") else iid
            if iid not in catalog:
                raise MinecraftError(
                    "Item %r is not a verified vanilla id and no pack in "
                    "this world declares it; nothing was changed" % raw)
            full, display = "minecraft:" + iid, catalog[iid]["name"]
            cap = catalog[iid]["maxStack"] if explicit_only else 64
        count = pick.get("count", 1)
        if isinstance(count, bool) or not isinstance(count, int) \
                or not 1 <= count <= cap:
            raise MinecraftError("Count for %s must be 1-%d; nothing was "
                                 "changed" % (full, cap))
        slot = pick.get("slot", "auto")
        if explicit_only and slot == "auto":
            raise MinecraftError("Custom preset slots must be exact slots; "
                                 "nothing was changed")
        if slot != "auto" and slot != "offhand" and slot not in _ARMOR_SLOTS:
            if isinstance(slot, bool) or not isinstance(slot, int) \
                    or not 0 <= slot <= 35:
                raise MinecraftError("Slot must be 0-35, armor or offhand; "
                                     "nothing was changed")
        if slot != "auto":
            if slot in seen:
                raise MinecraftError("Slot %s was picked twice; nothing "
                                     "was changed" % slot)
            seen.add(slot)
        ench = []
        for e in (pick.get("enchants") or []):
            name = str(e.get("name", "")).strip().lower()
            if name not in ench_map:
                raise MinecraftError("Unknown enchantment: %s; nothing was changed" % name)
            lvl = int(e.get("level", 1))
            if lvl < 1 or lvl > 10:
                raise MinecraftError("%s level must be 1-10; nothing was changed" % name)
            ench.append({"name": name, "level": lvl})
        damage = int(pick.get("damage", 0))
        if not 0 <= damage <= 32767:
            raise MinecraftError("Variant/data value out of range; nothing was changed")
        clean.append({"id": full, "count": count, "slot": slot,
                      "enchants": ench, "damage": damage, "_name": display})
    return clean

def apply_inventory_items(root, picks, experimental_ack=False, addon_items=()):
    """Chosen items into exact/auto slots [experimental]. A chosen slot
    replaces what is there; slots not picked are untouched. On Xbox
    this runs on the LevelDB ~local_player (leveldb_player)."""
    clean = validate_inventory_picks(picks, addon_items)
    ench_map = _enchant_map()
    player = root.get("Player")
    if player is None or player.type != COMPOUND:
        return ["Inventory items skipped: player data is not in level.dat on "
                "this world (it lives in LevelDB ~local_player). "
                "Nothing was changed"]
    p = player.value
    def get_list(name):
        lst = p.get(name)
        if lst is None:
            lst = Tag(LIST, (COMPOUND, [])); p[name] = lst
        if lst.type != LIST:
            raise MinecraftError("Player %s has an unexpected type; nothing "
                                 "was changed" % name)
        return lst.value[1]
    inv = get_list("Inventory")
    used = _occupied_slots(inv)
    autos = sum(1 for q in clean if q["slot"] == "auto")
    explicit = {q["slot"] for q in clean if isinstance(q["slot"], int)}
    free_after = [x for x in range(36) if x not in used and x not in explicit]
    if autos > len(free_after):
        raise MinecraftError("Not enough free inventory slots (%d free, %d "
            "auto items); nothing was changed" % (len(free_after), autos))
    def make(q, slot):
        item = {"Name": Tag(STRING, q["id"]),
                "Count": Tag(BYTE, q["count"]), "Damage": Tag(SHORT, q["damage"]),
                "Slot": Tag(BYTE, slot), "WasPickedUp": Tag(BYTE, 0)}
        if q["enchants"]:
            item["tag"] = Tag(COMPOUND, {"ench": Tag(LIST, (COMPOUND, [
                Tag(COMPOUND, {"id": Tag(SHORT, ench_map[e["name"]]),
                               "lvl": Tag(SHORT, e["level"])})
                for e in q["enchants"]]))})
        return Tag(COMPOUND, item)
    labels = []
    for q in clean:
        slot = q["slot"]
        suffix = (" [" + ", ".join("%s %d" % (e["name"], e["level"])
                  for e in q["enchants"]) + "]") if q["enchants"] else ""
        if slot == "offhand" or slot in _ARMOR_SLOTS:
            lst = get_list("Offhand" if slot == "offhand" else "Armor")
            idx = 0 if slot == "offhand" else _ARMOR_SLOTS[slot]
            _place_item(lst, idx, make(q, idx), positional=True)
            labels.append("%s x%d -> %s%s" % (q["_name"], q["count"], slot, suffix))
        else:
            if slot == "auto":
                slot = free_after.pop(0)
            _place_item(inv, slot, make(q, slot))
            labels.append("%s x%d -> slot %d%s" % (q["_name"], q["count"], slot, suffix))
    _sync_mainhand(p)
    return ["Inventory items added [experimental]: " + "; ".join(labels) +
            ". WARNING: inventory edits are an achievement grey area; "
            "backup + Send to Xbox confirmation still gate the send"]

def apply_ender_chest(root, spec, addon_items=()):
    """1.0.45: exact ender-chest slots (EnderChestInventory, 27 slots,
    minecraft.wiki Bedrock entity format). ``spec`` is
    {'items': [{id,count,slot}], 'clear': [slot, ...]}; slots named in
    neither are untouched byte-for-byte. Same verified vanilla / exact
    bound-addon validation and max stacks as the custom preset."""
    spec = spec if isinstance(spec, dict) else {}
    picks, clear = spec.get("items") or [], spec.get("clear") or []
    if not picks and not clear:
        raise MinecraftError("No ender chest changes chosen; nothing was changed")
    if not isinstance(clear, list) or any(
            isinstance(x, bool) or not isinstance(x, int)
            or not 0 <= x <= 26 for x in clear) or len(set(clear)) != len(clear):
        raise MinecraftError("Ender chest clear slots must be exact slots "
                             "0-26, once each; nothing was changed")
    clean = validate_inventory_picks(picks, addon_items,
                                     explicit_only=True) if picks else []
    if any(not isinstance(q["slot"], int) or q["slot"] > 26 for q in clean):
        raise MinecraftError("Ender chest slots must be 0-26; nothing was changed")
    if {q["slot"] for q in clean} & set(clear):
        raise MinecraftError("An ender chest slot was both filled and "
                             "cleared; nothing was changed")
    player = root.get("Player")
    if player is None or player.type != COMPOUND:
        return ["Ender chest skipped: player data is not in level.dat on "
                "this world. Nothing was changed"]
    p = player.value
    lst = p.get("EnderChestInventory")
    if lst is None:
        lst = Tag(LIST, (COMPOUND, [])); p["EnderChestInventory"] = lst
    if lst.type != LIST:
        raise MinecraftError("Player EnderChestInventory has an unexpected "
                             "type; nothing was changed")
    if lst.value[1] and lst.value[0] != COMPOUND:
        raise MinecraftError("Player EnderChestInventory is not a list of "
                             "items; nothing was changed")
    items = lst.value[1]
    ench_map = _enchant_map()
    labels = []
    for slot in clear:
        # A real Xbox player carries 27 entries, empty ones as this
        # exact placeholder -- keep that shape, do not shrink the list.
        _place_item(items, slot, Tag(COMPOUND, {
            "Count": Tag(BYTE, 0), "Damage": Tag(SHORT, 0),
            "Name": Tag(STRING, ""), "Slot": Tag(BYTE, slot),
            "WasPickedUp": Tag(BYTE, 0)}))
        labels.append("slot %d cleared" % slot)
    for q in clean:
        item = {"Name": Tag(STRING, q["id"]),
                "Count": Tag(BYTE, q["count"]),
                "Damage": Tag(SHORT, q["damage"]),
                "Slot": Tag(BYTE, q["slot"]), "WasPickedUp": Tag(BYTE, 0)}
        if q["enchants"]:
            item["tag"] = Tag(COMPOUND, {"ench": Tag(LIST, (COMPOUND, [
                Tag(COMPOUND, {"id": Tag(SHORT, ench_map[e["name"]]),
                               "lvl": Tag(SHORT, e["level"])})
                for e in q["enchants"]]))})
        _place_item(items, q["slot"], Tag(COMPOUND, item))
        labels.append("%s x%d -> slot %d" % (q["_name"], q["count"], q["slot"]))
    p["EnderChestInventory"] = Tag(LIST, (COMPOUND, items))
    return ["Ender chest [experimental]: " + "; ".join(labels) +
            ". Backup + Send to Xbox confirmation still gate the send"]

# ---- 1.0.49: OP item builder ----
# Bedrock item NBT (minecraft.wiki Bedrock Edition level format/Item
# format, checked 2026-12-18): tag.display.Name / tag.display.Lore
# (plain strings in Bedrock, section-sign codes allowed), tag.ench
# [{id: Short, lvl: Short}] -- the same ench list every enchanted
# Bedrock item carries, so levels past the vanilla cap are stored
# exactly like a level-5; the game may clamp the *effect* of some
# enchants, which the label says plainly. tag.Unbreakable (Byte) and
# tag."minecraft:keep_on_death" (Byte; wiki marks it needs-testing,
# so it is labelled unproven). NOT offered, because Bedrock item NBT
# has no such route: potion effects on armor and custom potion
# contents are Java-isms / component data this editor cannot verify,
# and attribute modifiers are likewise not a documented Bedrock item
# tag. Nothing fake: those options simply do not exist here.
BUILT_NAME_MAX = 64
BUILT_LORE_LINES = 8
BUILT_LORE_MAX = 80
BUILT_ENCHANT_MAX = 255

def _built_text(value, what, cap):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise MinecraftError("%s must be text; nothing was changed" % what)
    text = value.strip()
    if len(text) > cap or any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise MinecraftError("%s must be at most %d characters with no "
                             "line breaks; nothing was changed" % (what, cap))
    return text

def validate_built_item(spec, addon_items=()):
    """Clean OP-builder spec or a plain refusal. Item/count/slot use
    the exact custom-preset validation (verified vanilla catalog with
    max stack, or an exact addon id a bound pack in this world
    declares; explicit slot only). Enchantments: any Bedrock
    enchantment, level 1-255, each once."""
    if not isinstance(spec, dict):
        raise MinecraftError("Built item must be an object; nothing was changed")
    pick = validate_inventory_picks(
        [{"id": spec.get("id"), "count": spec.get("count", 1),
          "slot": spec.get("slot")}], addon_items, explicit_only=True)[0]
    ench_map = _enchant_map()
    raw_ench = spec.get("enchants") or []
    if isinstance(raw_ench, dict):
        raw_ench = [{"name": k, "level": v} for k, v in raw_ench.items()]
    if not isinstance(raw_ench, list):
        raise MinecraftError("Enchantments must be a list; nothing was changed")
    enchants, seen = [], set()
    for e in raw_ench:
        if not isinstance(e, dict):
            raise MinecraftError("Bad enchantment entry; nothing was changed")
        name = str(e.get("name", "")).strip().lower()
        if name not in ench_map:
            raise MinecraftError("Unknown enchantment: %s; nothing was changed"
                                 % name)
        if name in seen:
            raise MinecraftError("Enchantment %s was picked twice; set one "
                                 "level for it; nothing was changed" % name)
        seen.add(name)
        level = e.get("level", 1)
        if isinstance(level, bool) or not isinstance(level, int) \
                or not 1 <= level <= BUILT_ENCHANT_MAX:
            raise MinecraftError("%s level must be a whole number 1-%d; "
                                 "nothing was changed"
                                 % (name, BUILT_ENCHANT_MAX))
        enchants.append({"name": name, "level": level})
    lore_raw = spec.get("lore") or []
    if isinstance(lore_raw, str):
        lore_raw = lore_raw.splitlines()
    if not isinstance(lore_raw, list) or len(lore_raw) > BUILT_LORE_LINES:
        raise MinecraftError("Lore is at most %d lines; nothing was changed"
                             % BUILT_LORE_LINES)
    lore = [_built_text(line, "Lore line", BUILT_LORE_MAX)
            for line in lore_raw]
    lore = [line for line in lore if line]
    for flag in ("unbreakable", "keep_on_death"):
        if spec.get(flag) not in (None, True, False):
            raise MinecraftError("%s must be true or false; nothing was "
                                 "changed" % flag)
    return {"id": pick["id"], "count": pick["count"], "slot": pick["slot"],
            "_name": pick["_name"],
            "name": _built_text(spec.get("name"), "Custom name",
                                BUILT_NAME_MAX),
            "lore": lore, "enchants": enchants,
            "unbreakable": bool(spec.get("unbreakable")),
            "keep_on_death": bool(spec.get("keep_on_death"))}

def build_built_item_nbt(clean, slot_index):
    """The item compound for a validated built item in one slot."""
    item = {"Name": Tag(STRING, clean["id"]),
            "Count": Tag(BYTE, clean["count"]),
            "Damage": Tag(SHORT, 0), "Slot": Tag(BYTE, slot_index),
            "WasPickedUp": Tag(BYTE, 0)}
    tag = {}
    display = {}
    if clean["name"]:
        display["Name"] = Tag(STRING, clean["name"])
    if clean["lore"]:
        display["Lore"] = Tag(LIST, (STRING,
                                     [Tag(STRING, line)
                                      for line in clean["lore"]]))
    if display:
        tag["display"] = Tag(COMPOUND, display)
    if clean["enchants"]:
        ench_map = _enchant_map()
        tag["ench"] = Tag(LIST, (COMPOUND, [
            Tag(COMPOUND, {"id": Tag(SHORT, ench_map[e["name"]]),
                           "lvl": Tag(SHORT, e["level"])})
            for e in clean["enchants"]]))
    if clean["unbreakable"]:
        tag["Unbreakable"] = Tag(BYTE, 1)
    if clean["keep_on_death"]:
        tag["minecraft:keep_on_death"] = Tag(BYTE, 1)
    if tag:
        item["tag"] = Tag(COMPOUND, tag)
    return Tag(COMPOUND, item)

def apply_built_item(root, spec, addon_items=()):
    """One built item into its exact slot (inventory 0-35, armor,
    offhand), replacing what is there; every other slot untouched.
    On Xbox this runs on the LevelDB player (leveldb_player)."""
    clean = validate_built_item(spec, addon_items)
    player = root.get("Player")
    if player is None or player.type != COMPOUND:
        return ["Built item skipped: player data is not in level.dat on "
                "this world (it lives in LevelDB). Nothing was changed"]
    p = player.value
    slot = clean["slot"]
    if slot == "offhand" or slot in _ARMOR_SLOTS:
        list_name = "Offhand" if slot == "offhand" else "Armor"
        idx = 0 if slot == "offhand" else _ARMOR_SLOTS[slot]
        where = slot
    else:
        list_name, idx, where = "Inventory", slot, "slot %d" % slot
    lst = p.get(list_name)
    if lst is None:
        lst = Tag(LIST, (COMPOUND, [])); p[list_name] = lst
    if lst.type != LIST or (lst.value[1] and lst.value[0] != COMPOUND):
        raise MinecraftError("Player %s has an unexpected type; nothing "
                             "was changed" % list_name)
    _place_item(lst.value[1], idx, build_built_item_nbt(clean, idx),
                positional=(list_name != "Inventory"))
    _sync_mainhand(p)
    bits = []
    if clean["name"]:
        bits.append('named "%s"' % clean["name"])
    if clean["enchants"]:
        bits.append(", ".join("%s %d" % (e["name"], e["level"])
                              for e in clean["enchants"]))
    if clean["unbreakable"]:
        bits.append("unbreakable")
    if clean["keep_on_death"]:
        bits.append("keep on death [unproven]")
    vanilla_caps = dict(ENCHANT_CAPS, luck_of_the_sea=3, lure=3,
                        frost_walker=2, binding=1, vanishing=1,
                        impaling=5, riptide=3, loyalty=3, channeling=1,
                        multishot=1, piercing=4, quick_charge=3,
                        soul_speed=3, swift_sneak=3, wind_burst=3,
                        density=5, breach=4, lunge=3)
    over = [e["name"] for e in clean["enchants"]
            if e["level"] > vanilla_caps.get(e["name"], 1)]
    label = "OP item builder [experimental]: %s x%d -> %s%s" % (
        clean["_name"], clean["count"], where,
        (" (" + "; ".join(bits) + ")") if bits else "")
    if over:
        label += ("; over the vanilla cap (%s) -- stored as written, "
                  "the game may clamp some effects" % ", ".join(over))
    return [label + ". Other slots untouched. WARNING: inventory edits "
            "are an achievement grey area; backup + Send to Xbox "
            "confirmation still gate the send"]

# ---- 1.0.11: survival player max stats ----
PLAYER_ATTRIBUTES = {
    "health": "minecraft:health", "hunger": "minecraft:player.hunger",
    "saturation": "minecraft:player.saturation",
    "movement_speed": "minecraft:movement",
    "attack_damage": "minecraft:attack_damage",
    "knockback_resistance": "minecraft:knockback_resistance",
    "luck": "minecraft:luck", "follow_range": "minecraft:follow_range",
    "absorption": "minecraft:absorption",
}
EFFECT_IDS = {"speed":1,"slowness":2,"haste":3,"mining_fatigue":4,
  "strength":5,"instant_health":6,"instant_damage":7,"jump_boost":8,
  "nausea":9,"regeneration":10,"resistance":11,"fire_resistance":12,
  "water_breathing":13,"invisibility":14,"blindness":15,"night_vision":16,
  "hunger":17,"weakness":18,"poison":19,"wither":20,"health_boost":21,
  "absorption":22,"saturation":23,"levitation":24,"fatal_poison":25,
  "conduit_power":26,"slow_falling":27,"bad_omen":28,"village_hero":29,
  "darkness":30}
MAX_STATS = {"health":100,"max_health":100,"hunger":20,"saturation":20,
  "xp_level":100,"xp_progress":0.99,
  "attributes":{"movement_speed":0.2,"attack_damage":20,
                "knockback_resistance":1.0,"luck":10},
  "abilities":{"mayfly":True,"invulnerable":True,"instabuild":True,
               "flying":False,"build":True,"mine":True}}

def apply_player_stats(root, stats, experimental_ack=False):
    """[experimental] Health/max, hunger/saturation, XP, position/spawn,
    attributes, effects. Writes level.dat Player tag; if Xbox player data
    lives in LevelDB (~local_player) reports skipped, changes nothing.
    Abilities are merged by caller into root abilities handling."""
    stats = dict(stats or {})
    if stats.get("max_stats"):
        merged = dict(MAX_STATS)
        for k, v in stats.items():
            if k != "max_stats":
                merged[k] = v
        stats = merged
    player = root.get("Player")
    if player is None or player.type != COMPOUND:
        return ["Player stats skipped [experimental]: player data is not in "
                "level.dat on this world (it lives in LevelDB ~local_player; "
                "editing that needs the native LevelDB route). Abilities "
                "below still write to level.dat but may be overridden"]
    p = player.value
    labels = []
    def num(key, lo, hi):
        v = float(stats[key])
        if not lo <= v <= hi:
            raise MinecraftError("%s out of range %s-%s; nothing was changed"
                                 % (key, lo, hi))
        return v
    # attributes helper
    attrs_tag = p.get("Attributes")
    if attrs_tag is not None and attrs_tag.type != LIST:
        raise MinecraftError("Player Attributes has an unexpected type; "
                             "nothing was changed")
    attrs = attrs_tag.value[1] if attrs_tag is not None else []
    def set_attr(attr_name, current=None, maxv=None):
        entry = None
        for it in attrs:
            if it.type == COMPOUND and it.value.get("Name") and \
               it.value["Name"].value == attr_name:
                entry = it.value; break
        if entry is None:
            # 1.0.26: never invent an attribute (Base/Min/Max guessed)
            labels.append("%s skipped: not in level.dat" % attr_name)
            return False
        # 1.0.50: raise the caps to at least the edited value, never
        # lower them. Writing Current/Base above an untouched Max let
        # the game clamp the edit back on load (Professor 26.71:
        # player speed/damage sent with no in-game effect). Only tags
        # the game already wrote are touched; none are invented.
        cap = None
        if maxv is not None:
            cap = float(maxv)
        if current is not None:
            cap = float(current) if cap is None else max(cap, float(current))
        if cap is not None:
            for k in ("DefaultMax", "Max"):
                if k in entry:
                    try:
                        existing = float(entry[k].value)
                    except (TypeError, ValueError, AttributeError):
                        existing = cap
                    entry[k] = Tag(FLOAT, max(existing, cap))
        if current is not None:
            entry["Current"] = Tag(FLOAT, float(current))
            if "Base" in entry:
                entry["Base"] = Tag(FLOAT, float(current))
        return True
    if "max_health" in stats:
        mh = num("max_health", 1, 1024)
        labels.append("Max health %g" % mh) if set_attr("minecraft:health", maxv=mh) else None
    if "health" in stats:
        h = num("health", 0, 1024)
        labels.append("Health %g" % h) if set_attr("minecraft:health", current=h) else None
    if "hunger" in stats:
        v = num("hunger", 0, 20)
        if set_attr("minecraft:player.hunger", current=v):
            labels.append("Hunger %g" % v)
    if "saturation" in stats:
        v = num("saturation", 0, 20)
        if set_attr("minecraft:player.saturation", current=v):
            labels.append("Saturation %g" % v)
    for key, val in (stats.get("attributes") or {}).items():
        if key not in PLAYER_ATTRIBUTES or key in ("health","hunger","saturation"):
            raise MinecraftError("Unknown attribute: %s; nothing was changed" % key)
        v = float(val)
        if not -100 <= v <= 1024:
            raise MinecraftError("Attribute %s out of range" % key)
        if set_attr(PLAYER_ATTRIBUTES[key], current=v):
            labels.append("%s %g" % (key, v))
            if key == "movement_speed":
                # 1.0.59: the movement attribute alone did not move the
                # player (Professor 26.71). Abilities walkSpeed is the
                # speed the game derives movement from, so write both,
                # only where the game already wrote walkSpeed.
                ab = p.get("abilities")
                if (ab is not None and ab.type == COMPOUND
                        and "walkSpeed" in ab.value):
                    ab.value["walkSpeed"] = Tag(FLOAT, v)
                    labels.append("walkSpeed %g (movement speed needs "
                                  "both; game may still reset it -- "
                                  "Powers super speed is the reliable "
                                  "route)" % v)
    if stats.get("gamemode") in ("survival", "creative", "adventure",
                                  "spectator"):
        # 1.0.59: level.dat GameType is only the default for new
        # players; an existing player loads PlayerGameMode. World-tab
        # gamemode edits now write both (preview_edit routes it here).
        mode = {"survival": 0, "creative": 1, "adventure": 2,
                "spectator": 3}[stats["gamemode"]]
        for key in ("PlayerGameMode", "playerGameType"):
            if key in p:
                p[key] = Tag(p[key].type, mode)
                labels.append("Player gamemode: %s" % stats["gamemode"])
                break
        else:
            labels.append("Player gamemode skipped: no PlayerGameMode "
                          "in this player")
    if "xp_level" in stats:
        lvl = int(stats["xp_level"])
        if not 0 <= lvl <= 10000:
            raise MinecraftError("XP level out of range")
        p["PlayerLevel"] = Tag(INT, lvl); labels.append("XP level %d" % lvl)
    if "xp_progress" in stats:
        v = num("xp_progress", 0, 1)
        p["PlayerLevelProgress"] = Tag(FLOAT, v)
        labels.append("XP progress %g" % v)
    if "xp_points" in stats:
        raise MinecraftError("XP points are not stored in level.dat "
                             "(level + progress are); Wockcraft will not "
                             "invent a conversion. Nothing was changed")
    pos = [stats.get(k) for k in ("pos_x","pos_y","pos_z")]
    if any(v is not None for v in pos):
        if any(v is None for v in pos):
            raise MinecraftError("Position needs X, Y and Z; nothing was changed")
        vals = [float(v) for v in pos]
        if any(abs(v) > 30000000 for v in vals):
            raise MinecraftError("Position out of range")
        p["Pos"] = Tag(LIST, (FLOAT, [Tag(FLOAT, v) for v in vals]))
        labels.append("Position %g, %g, %g" % tuple(vals))
    for key, tag in (("spawn_x","SpawnX"),("spawn_y","SpawnY"),("spawn_z","SpawnZ")):
        if stats.get(key) is not None:
            v = int(stats[key])
            if not -30000000 <= v <= 30000000:
                raise MinecraftError("Player spawn out of range")
            p[tag] = Tag(INT, v); labels.append("Player %s=%d" % (tag, v))
    if stats.get("effects"):
        labels.append("Effects skipped: the ActiveEffects write was "
                      "unverified and was removed in 1.0.26 (nothing guessed)")
    if not labels:
        return ["Player stats: nothing chosen"]
    return ["Player stats [experimental]: " + "; ".join(labels) +
            ". WARNING: unproven where Xbox player data lives in LevelDB; "
            "backup + Send to Xbox confirmation still gate the send"]
