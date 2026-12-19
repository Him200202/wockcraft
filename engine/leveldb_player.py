# Wockcraft - GNU GPL v3; see LICENSE. Based on Save Garage by NotHGM.
"""Real Mojang LevelDB player editing (1.0.42): ``~local_player`` in db/.

Why this module exists
----------------------
A real Xbox Bedrock ``level.dat`` has no ``Player`` tag.  The local
player is the ``~local_player`` key in the world's LevelDB (``db/*``),
whose value is one little-endian NBT root compound (minecraft.wiki,
"Bedrock Edition level format").  Bedrock LevelDB is Mojang's fork of
Google LevelDB: blocks carry a compressor ID (0 none, 2 zlib, 4 raw
deflate), so vanilla LevelDB cannot read it.

Chosen native route (researched 2026-12-11, see CREDITS.md)
------------------------------------------------------------
``amulet-leveldb`` was rejected: current wheels are CPython 3.14 only
(1.1.1), the last CPython 3.12 Windows wheel is 1.0.7, and -- the
decisive point -- its bundled Amulet Team License 1.0.0 is a PolyForm
Shield + Noncommercial combination (noncommercial / noncompete).
Wockcraft is GPL-3.0 and is a Minecraft world editor, so bundling that
wrapper would add restrictions the GPL does not allow.  ``amulet-core``
adds nothing we need and has the same problem.

Instead CI builds the database itself, unmodified except for two
documented build patches (scripts/build_leveldb_mcpe.bat):
Amulet-Team/leveldb-mcpe at 4846fc72c7eda860b1bcf6efc58920a9273da928
(Mojang's leveldb-mcpe fork, BSD-3-Clause) statically linked with
madler/zlib v1.3.1 (zlib License), static MSVC runtime, one DLL.
This module talks to its stable C API through :mod:`ctypes`, so the
engine stays stdlib-only Python and no Python-version-specific wheel
is involved at all (CI Python stays 3.12).

The two build patches, both in the build script and nowhere else:
  1. ``find_package(ZLIB REQUIRED)`` is commented out -- the wrapper
     CMakeLists provides the ``zlibstatic`` target the upstream
     CMakeLists already links, plus its include directories.
  2. ``leveldb_options_set_compression(4)`` in db/c.cc also registers
     the old ID-2 zlib compressor as a reader.  Upstream's C API only
     registers the writer, so a world still holding ID-2 blocks would
     refuse to read; Mojang's own sample (mcpe_sample_setup.cpp)
     registers raw first and zlib second, which is exactly this.

Safety rules (nothing fake, nothing guessed)
--------------------------------------------
* No native library -> plain refusal.  Never a default/fake player.
* Writes require ``backup_confirmed=True``.  The caller (app.py) owns
  the real backup; this module refuses to even open for writing
  without that explicit flag, and says so in every result.
* The downloaded files are never touched: db/* is materialised into a
  private temp folder, edited there, and only a file-set delta comes
  back.  Opening LevelDB at all can flush the .log into new .ldb
  tables and retire old MANIFEST/.log files (proven on a real Xbox
  world copy), so the delta carries changed, new AND deleted files
  explicitly.  A send that omitted the deletions would leave stale
  atoms next to a new MANIFEST.
* Host-only files (LOCK, LOG, LOG.old) are never sent: they are not
  world data, the game recreates them, and our LOG would carry local
  paths.  An original LOCK/LOG atom is left exactly as downloaded.
* The player NBT must re-serialise byte-for-byte before any edit is
  applied (our little-endian codec in minecraft.py is lossless on the
  real player tested; if a future player is not, we refuse instead of
  silently rewriting tags we do not understand).
* After the write the database is closed, reopened, the player is
  read back byte-for-byte, and a digest of every other key/value is
  compared with the digest taken before the edit.  Any mismatch
  raises and nothing is returned for sending.
* ``verify_checksums`` and ``paranoid_checks`` are on; writes sync.

What is NOT here: mobs/chunks.  Actor keys (``actorprefix*``) plus
per-chunk ``digp*`` digests must stay consistent, and that needs its
own burner-tested lane.  This module only ever writes the one player
key chosen (``~local_player`` by default; 1.0.45 also the real
``player_*`` remote-player keys minecraft.wiki documents -- suffix
depends on identity system/world version, so keys are read from the
database, never constructed); the other-key digest proves it.
"""
import ctypes
import hashlib
import os
import re
import struct
import sys
import tempfile
from pathlib import Path

try:
    from . import minecraft
except Exception:  # run as a script / flat engine path
    try:
        from engine import minecraft
    except Exception:
        import minecraft

MinecraftError = minecraft.MinecraftError
Tag = minecraft.Tag

LOCAL_PLAYER_KEY = b"~local_player"
# 1.0.45: remote players are player_-prefixed keys (minecraft.wiki,
# "Bedrock Edition level format"; player_server_* is one suffix form).
# Printable ASCII only, so a key can round-trip through the UI JSON.
_PLAYER_KEY = re.compile(rb"^(~local_player|player_[ -~]{1,200})$")
BACKUP_REQUIRED = True
NATIVE_ENV = "WOCKCRAFT_LEVELDB_MCPE"
NATIVE_NAMES = ("leveldb_mcpe.dll", "libleveldb_mcpe.so",
                "libleveldb_mcpe.dylib", "leveldb_mcpe.so")
LEVELDB_MCPE_COMMIT = "4846fc72c7eda860b1bcf6efc58920a9273da928"
ZLIB_VERSION = "1.3.1"
# Not world data: the lock and LevelDB's own info log.  Never in a delta.
HOST_ONLY = ("db/LOCK", "db/LOG", "db/LOG.old")
_DB_NAME = re.compile(
    r"^(CURRENT|LOCK|LOG|LOG\.old|MANIFEST-\d+|\d+\.(ldb|sst|log|dbtmp))$")
_ZLIB_RAW = 4  # leveldb_zlib_raw_compression in leveldb/c.h


class LevelDBPlayerError(MinecraftError):
    """Plain-words LevelDB refusal; nothing was changed or uploaded."""


class LevelDBUnavailable(LevelDBPlayerError):
    """The native leveldb-mcpe library is not in this build."""


# --------------------------------------------------------------- native lib
def _candidate_paths():
    explicit = os.environ.get(NATIVE_ENV)
    if explicit:
        yield Path(explicit)
        return
    roots = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:  # PyInstaller onedir: _internal/leveldb_mcpe.dll
        roots.append(Path(meipass))
    here = Path(__file__).resolve().parent
    roots += [here, here.parent,
              here.parent / "build_out" / "leveldb",
              Path(sys.executable).resolve().parent]
    for root in roots:
        for name in NATIVE_NAMES:
            yield root / name


def find_native_library():
    """Path of the bundled leveldb-mcpe library, or None.  An explicit
    WOCKCRAFT_LEVELDB_MCPE is honoured alone (tests / dev builds), so a
    wrong explicit path refuses instead of silently using another DLL."""
    for path in _candidate_paths():
        if path.is_file():
            return path
    return None


_LIB = None
_LIB_PATH = None


def _load_library():
    global _LIB, _LIB_PATH
    path = find_native_library()
    if path is None:
        raise LevelDBUnavailable(
            "Player data lives in LevelDB (~local_player) and this build "
            "has no native LevelDB library (leveldb_mcpe.dll), so "
            "Wockcraft can't read or edit it. Nothing was changed.")
    if _LIB is not None and _LIB_PATH == path:
        return _LIB
    try:
        lib = ctypes.CDLL(str(path))
    except OSError as e:
        raise LevelDBUnavailable(
            "The native LevelDB library %s would not load (%s). Player "
            "editing is unavailable; nothing was changed." % (path.name, e))
    v, c, z = ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t
    err = ctypes.POINTER(ctypes.c_char_p)
    sig = {
        "leveldb_options_create": (v, []),
        "leveldb_options_destroy": (None, [v]),
        "leveldb_options_set_compression": (None, [v, ctypes.c_int]),
        "leveldb_options_set_create_if_missing": (None, [v, ctypes.c_ubyte]),
        "leveldb_options_set_paranoid_checks": (None, [v, ctypes.c_ubyte]),
        "leveldb_open": (v, [v, c, err]),
        "leveldb_close": (None, [v]),
        "leveldb_get": (v, [v, v, c, z, ctypes.POINTER(z), err]),
        "leveldb_put": (None, [v, v, c, z, c, z, err]),
        "leveldb_compact_range": (None, [v, c, z, c, z]),
        "leveldb_create_iterator": (v, [v, v]),
        "leveldb_iter_destroy": (None, [v]),
        "leveldb_iter_valid": (ctypes.c_ubyte, [v]),
        "leveldb_iter_seek_to_first": (None, [v]),
        "leveldb_iter_next": (None, [v]),
        "leveldb_iter_key": (v, [v, ctypes.POINTER(z)]),
        "leveldb_iter_value": (v, [v, ctypes.POINTER(z)]),
        "leveldb_iter_get_error": (None, [v, err]),
        "leveldb_readoptions_create": (v, []),
        "leveldb_readoptions_destroy": (None, [v]),
        "leveldb_readoptions_set_verify_checksums": (None, [v, ctypes.c_ubyte]),
        "leveldb_writeoptions_create": (v, []),
        "leveldb_writeoptions_destroy": (None, [v]),
        "leveldb_writeoptions_set_sync": (None, [v, ctypes.c_ubyte]),
        "leveldb_free": (None, [v]),
    }
    for name, (restype, argtypes) in sig.items():
        try:
            fn = getattr(lib, name)
        except AttributeError:
            raise LevelDBUnavailable(
                "The native LevelDB library %s has no %s, so it is not a "
                "leveldb-mcpe build Wockcraft can use. Nothing was changed."
                % (path.name, name))
        fn.restype, fn.argtypes = restype, argtypes
    _LIB, _LIB_PATH = lib, path
    return lib


def availability():
    """{'available', 'library', 'backend', 'detail'} -- for the UI, so a
    build without the DLL says so plainly instead of failing on click."""
    try:
        _load_library()
    except LevelDBUnavailable as e:
        return {"available": False, "library": None,
                "backend": "leveldb-mcpe (ctypes)", "detail": str(e)}
    return {"available": True, "library": str(_LIB_PATH),
            "backend": "leveldb-mcpe (ctypes)",
            "detail": "Native Mojang LevelDB (leveldb-mcpe %s, zlib %s) "
                      "is bundled." % (LEVELDB_MCPE_COMMIT[:12], ZLIB_VERSION)}


class _NativeDB:
    """One open LevelDB.  Private: callers get file dicts and deltas,
    never a live database handle.  Tests use it to build a real DB."""

    def __init__(self, path, create_if_missing=False, _compression=_ZLIB_RAW):
        # _compression is for tests only (building an old ID-2 database
        # to prove the reader patch); real worlds always open raw.
        self.lib = _load_library()
        self.path = str(path)
        self.db = self._ro = self._wo = None
        opt = self.lib.leveldb_options_create()
        try:
            self.lib.leveldb_options_set_compression(opt, _compression)
            self.lib.leveldb_options_set_create_if_missing(
                opt, 1 if create_if_missing else 0)
            self.lib.leveldb_options_set_paranoid_checks(opt, 1)
            err = ctypes.c_char_p()
            self.db = self.lib.leveldb_open(
                opt, os.fsencode(self.path), ctypes.byref(err))
            self._check(err, "open the world's LevelDB")
            if not self.db:
                raise LevelDBPlayerError(
                    "LevelDB would not open this world's db/ folder. "
                    "Nothing was changed.")
        finally:
            self.lib.leveldb_options_destroy(opt)
        self._ro = self.lib.leveldb_readoptions_create()
        self.lib.leveldb_readoptions_set_verify_checksums(self._ro, 1)
        self._wo = self.lib.leveldb_writeoptions_create()
        self.lib.leveldb_writeoptions_set_sync(self._wo, 1)

    def _check(self, err, what):
        if err.value:
            message = err.value.decode("utf-8", "replace")
            self.lib.leveldb_free(ctypes.cast(err, ctypes.c_void_p))
            raise LevelDBPlayerError(
                "LevelDB could not %s: %s. Nothing was changed."
                % (what, message))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def close(self):
        if self.db:
            self.lib.leveldb_close(self.db)
            self.db = None
        if self._ro:
            self.lib.leveldb_readoptions_destroy(self._ro)
            self._ro = None
        if self._wo:
            self.lib.leveldb_writeoptions_destroy(self._wo)
            self._wo = None

    def get(self, key):
        size, err = ctypes.c_size_t(), ctypes.c_char_p()
        ptr = self.lib.leveldb_get(self.db, self._ro, bytes(key), len(key),
                                   ctypes.byref(size), ctypes.byref(err))
        self._check(err, "read %r" % bytes(key))
        if not ptr:
            return None
        try:
            return ctypes.string_at(ptr, size.value)
        finally:
            self.lib.leveldb_free(ptr)

    def put(self, key, value):
        err = ctypes.c_char_p()
        self.lib.leveldb_put(self.db, self._wo, bytes(key), len(key),
                             bytes(value), len(value), ctypes.byref(err))
        self._check(err, "write %r" % bytes(key))

    def compact(self):
        self.lib.leveldb_compact_range(self.db, None, 0, None, 0)

    def items(self):
        """Every (key, value) in LevelDB order, one value at a time."""
        it = self.lib.leveldb_create_iterator(self.db, self._ro)
        try:
            self.lib.leveldb_iter_seek_to_first(it)
            while self.lib.leveldb_iter_valid(it):
                n = ctypes.c_size_t()
                p = self.lib.leveldb_iter_key(it, ctypes.byref(n))
                key = ctypes.string_at(p, n.value) if p else b""
                n = ctypes.c_size_t()
                p = self.lib.leveldb_iter_value(it, ctypes.byref(n))
                value = ctypes.string_at(p, n.value) if p else b""
                yield key, value
                self.lib.leveldb_iter_next(it)
            err = ctypes.c_char_p()
            self.lib.leveldb_iter_get_error(it, ctypes.byref(err))
            self._check(err, "read the whole database")
        finally:
            self.lib.leveldb_iter_destroy(it)

    def matching_items(self, predicate):
        """1.0.55: ([(key, value) for keys matching predicate], total
        key count).  The value bytes are copied out of LevelDB only
        for matching keys -- chunk/actor values (the bulk of a big
        world) are never copied through Python on a player scan."""
        found, total = [], 0
        it = self.lib.leveldb_create_iterator(self.db, self._ro)
        try:
            self.lib.leveldb_iter_seek_to_first(it)
            while self.lib.leveldb_iter_valid(it):
                total += 1
                n = ctypes.c_size_t()
                ptr = self.lib.leveldb_iter_key(it, ctypes.byref(n))
                key = ctypes.string_at(ptr, n.value) if ptr else b""
                if predicate(key):
                    n = ctypes.c_size_t()
                    ptr = self.lib.leveldb_iter_value(it, ctypes.byref(n))
                    found.append((key, ctypes.string_at(ptr, n.value)
                                  if ptr else b""))
                self.lib.leveldb_iter_next(it)
            err = ctypes.c_char_p()
            self.lib.leveldb_iter_get_error(it, ctypes.byref(err))
            self._check(err, "read the whole database")
        finally:
            self.lib.leveldb_iter_destroy(it)
        return found, total

    def key_count(self):
        """1.0.55: total keys, copying keys only, never values."""
        return self.matching_items(lambda k: False)[1]

    def digest_except(self, skip):
        """(key count, sha256) of every key/value except ``skip``.  This
        is the proof that a player edit changed nothing else."""
        # 1.0.57: skip may be one key (bytes, the original proof) or
        # a set of player keys for an all-players edit; either way
        # every non-skipped key/value digests exactly as before.
        skips = skip if isinstance(skip, (set, frozenset, tuple, list)) \
            else {skip}
        h, count = hashlib.sha256(), 0
        for key, value in self.items():
            if key in skips:
                continue
            count += 1
            h.update(struct.pack("<Q", len(key))); h.update(key)
            h.update(struct.pack("<Q", len(value))); h.update(value)
        return count, h.hexdigest()


# ------------------------------------------------------------ db file sets
def raw_db_files(files):
    """{logical db path: raw bytes} from a world files dict.

    Downloaded Xbox atoms still carry the 13-byte wrapper + logical
    path (app.decode_atom_files keeps the atom bytes), an imported
    .mcworld carries raw files.  Both are accepted, but a wrapper that
    names a different path is a refusal, never a guess.  Only real
    LevelDB file names are allowed, flat under db/ -- plus db/lost/*,
    LevelDB's own repair archive (present on the real Xbox world
    tested), which is not part of the live database: it is left in the
    caller's files exactly as downloaded and never materialised,
    edited or deleted by a delta."""
    out = {}
    for name, data in (files or {}).items():
        name = str(name)
        if not name.startswith("db/"):
            continue
        if name.startswith("db/lost/") and _DB_NAME.match(name[8:]):
            continue
        base = name[3:]
        if not _DB_NAME.match(base):
            raise LevelDBPlayerError(
                "Unexpected file in the world's db/ folder: %s. "
                "Wockcraft will not guess what it is; nothing was changed."
                % name)
        data = bytes(data)
        unwrapped = minecraft.unwrap_xbox_atom(data)
        if unwrapped is not None:
            if unwrapped[0] != name:
                raise LevelDBPlayerError(
                    "World file %s carries an Xbox wrapper for %s. "
                    "Nothing was changed." % (name, unwrapped[0]))
            data = unwrapped[1]
        out[name] = data
    if not out:
        raise LevelDBPlayerError(
            "This world has no db/ LevelDB files, so there is no player "
            "to read. Nothing was changed.")
    if "db/CURRENT" not in out:
        raise LevelDBPlayerError(
            "This world's db/ folder has no CURRENT file, so its LevelDB "
            "cannot be opened safely. Nothing was changed.")
    return out


def _materialise(raw, folder):
    db = Path(folder) / "db"
    db.mkdir(parents=True, exist_ok=True)
    for name, data in raw.items():
        (db / name[3:]).write_bytes(data)
    return db


def _collect(db):
    out = {}
    for path in sorted(Path(db).iterdir()):
        if not path.is_file():
            raise LevelDBPlayerError(
                "LevelDB left an unexpected folder in db/: %s. Nothing "
                "was changed." % path.name)
        if not _DB_NAME.match(path.name):
            raise LevelDBPlayerError(
                "LevelDB left an unexpected file in db/: %s. Nothing was "
                "changed." % path.name)
        out["db/" + path.name] = path.read_bytes()
    return out


def db_delta(before, after):
    """Explicit file-set delta between two raw db dicts.

    Returns {'changed': {path: raw bytes}, 'new': [path],
    'deleted': [path]} where ``changed`` holds new files too (they are
    also listed in ``new``).  Host-only LOCK/LOG/LOG.old are excluded
    on both sides.  Deletions are the point: LevelDB recovery and
    compaction retire MANIFEST/.log/.ldb files, and a send that kept
    them would ship stale atoms beside the new MANIFEST."""
    before = {k: v for k, v in (before or {}).items() if k not in HOST_ONLY}
    after = {k: v for k, v in (after or {}).items() if k not in HOST_ONLY}
    for name in list(before) + list(after):
        if not name.startswith("db/") or not _DB_NAME.match(name[3:]):
            raise LevelDBPlayerError(
                "Not a LevelDB file: %s. Nothing was changed." % name)
    if any(n.endswith(".dbtmp") for n in after):
        raise LevelDBPlayerError(
            "LevelDB left a temporary file behind, so the database did "
            "not close cleanly. Nothing was changed.")
    if after and "db/CURRENT" not in after:
        raise LevelDBPlayerError(
            "LevelDB lost its CURRENT file. Nothing was changed.")
    changed = {n: after[n] for n in sorted(after)
               if before.get(n) != after[n]}
    return {"changed": changed,
            "new": sorted(n for n in changed if n not in before),
            "deleted": sorted(n for n in before if n not in after)}


def apply_delta(files, delta):
    """A NEW world files dict with a db delta applied.

    Deleted db files are removed from the dict -- that is how a
    deletion reaches Xbox: app._upload_import_atoms builds the
    intended manifest from exactly the encoded files it is given and
    Storage.update PUTs that whole atom list, so an omitted atom is a
    deleted atom (see tests/test_leveldb1042.py).  Changed/new files
    are wrapped as Xbox atoms when the downloaded db was wrapped, and
    left raw for a raw .mcworld, so the session keeps one layout."""
    files = dict(files or {})
    wrapped = any(
        (minecraft.unwrap_xbox_atom(bytes(data)) or (None,))[0] == name
        for name, data in files.items() if str(name).startswith("db/"))
    for name in (delta or {}).get("deleted") or []:
        if not str(name).startswith("db/"):
            raise LevelDBPlayerError(
                "A LevelDB delta may only delete db/ files, not %s." % name)
        files.pop(name, None)
    for name, data in ((delta or {}).get("changed") or {}).items():
        if not str(name).startswith("db/") or not _DB_NAME.match(str(name)[3:]):
            raise LevelDBPlayerError(
                "A LevelDB delta may only write db/ files, not %s." % name)
        files[name] = (minecraft.wrap_xbox_atom(name, data) if wrapped
                       else bytes(data))
    return files


# ------------------------------------------------------------------ NBT
def parse_player_nbt(data):
    """~local_player bytes -> (root name, player compound dict).

    Little-endian Bedrock NBT, one root compound, no level.dat header,
    exact consumption.  This is minecraft.py's own codec, verified
    lossless on a real Xbox player (70 top tags, byte-for-byte)."""
    data = bytes(data or b"")
    r = minecraft._Reader(data)
    try:
        if r.u8() != minecraft.COMPOUND:
            raise LevelDBPlayerError(
                "The LevelDB player is not an NBT compound. Nothing was "
                "changed.")
        name = r.string()
        root = minecraft._read_payload(r, minecraft.COMPOUND)
    except LevelDBPlayerError:
        raise
    except Exception as e:
        raise LevelDBPlayerError(
            "The LevelDB player NBT could not be read (%s). Nothing was "
            "changed." % e)
    if r.i != len(data):
        raise LevelDBPlayerError(
            "The LevelDB player NBT has %d trailing bytes Wockcraft does "
            "not understand. Nothing was changed." % (len(data) - r.i))
    return name, root


def build_player_nbt(root_name, player):
    name = str(root_name or "").encode("utf-8", "surrogateescape")
    out = bytearray(b"\x0a" + struct.pack("<H", len(name)) + name)
    return bytes(minecraft._write_payload(out, minecraft.COMPOUND, player))


def _lossless_or_refuse(raw, root_name, player):
    if build_player_nbt(root_name, player) != raw:
        raise LevelDBPlayerError(
            "Wockcraft's NBT codec does not re-write this player "
            "byte-for-byte, so editing it could silently change tags it "
            "does not understand. Refused; nothing was changed.")


def player_key_bytes(key):
    """A UI-supplied player key, or a plain refusal.  Existence is
    still checked against the database itself before any read/write."""
    if key in (None, "", "~local_player"):
        return LOCAL_PLAYER_KEY
    raw = str(key).encode("utf-8", "surrogateescape")
    if not _PLAYER_KEY.match(raw):
        raise LevelDBPlayerError(
            "That is not a player key Wockcraft will touch. Nothing was "
            "changed.")
    return raw


def _read_player_from(db, key=LOCAL_PLAYER_KEY):
    raw = db.get(key)
    if raw is None:
        raise LevelDBPlayerError(
            ("This world's LevelDB has no ~local_player, so there is no "
             "local player to edit (a world never opened in Minecraft "
             "looks like this). Nothing was changed.")
            if key == LOCAL_PLAYER_KEY else
            "That player is not in this world's LevelDB any more. "
            "Download the world again. Nothing was changed.")
    name, player = parse_player_nbt(raw)
    _lossless_or_refuse(raw, name, player)
    return raw, name, player


def _player_name(player):
    """A name only if the save really carries one.  Bedrock player NBT
    normally has no gamertag at all, so this is usually None -- never
    a name invented from the key.  CustomName is the entity tag
    minecraft.wiki documents; an empty one is no name."""
    t = player.get("CustomName")
    if t is not None and t.type == minecraft.STRING and str(t.value).strip():
        return str(t.value).strip()
    return None


# ----------------------------------------------------------------- reads
def _relabel(text):
    """minecraft.py's player editors were written for the level.dat
    Player tag.  We reuse their validation and writes on the real
    LevelDB compound, so their labels must not claim level.dat."""
    text = str(text)
    for old, new in (
            ("(level.dat Player tag)", "(LevelDB player)"),
            ("not in level.dat", "not in the LevelDB player"),
            ("XP points are not stored in level.dat",
             "XP points are not stored in the LevelDB player"),
            ("WARNING: unproven where Xbox player data lives in LevelDB; ",
             "Written to the LevelDB player [experimental, burner-test "
             "first]; ")):
        text = text.replace(old, new)
    return text


def _summary(player, key=LOCAL_PLAYER_KEY):
    root = {"Player": Tag(minecraft.COMPOUND, player)}
    inventory = minecraft.inventory_summary(root)
    inventory["detail"] = _relabel(inventory.get("detail") or "")
    scalars = {k: t.value for k, t in player.items()
               if t.type in (minecraft.BYTE, minecraft.SHORT, minecraft.INT,
                             minecraft.LONG, minecraft.FLOAT,
                             minecraft.DOUBLE, minecraft.STRING)}
    out = {"available": True, "source": "leveldb",
           "key": key.decode("utf-8", "surrogateescape"),
           "local": key == LOCAL_PLAYER_KEY, "name": _player_name(player),
           "backupRequired": True, "inventory": inventory,
           "player": scalars, "tags": sorted(player)}
    for key in ("Pos", "Rotation", "Motion"):
        t = player.get(key)
        if t is not None and t.type == minecraft.LIST:
            out["player"][key] = [i.value for i in t.value[1]]
    attrs = player.get("Attributes")
    if attrs is not None and attrs.type == minecraft.LIST:
        out["player"]["Attributes"] = {
            i.value["Name"].value: {k: v.value for k, v in i.value.items()
                                    if k != "Name" and v.type in (
                                        minecraft.BYTE, minecraft.SHORT,
                                        minecraft.INT, minecraft.LONG,
                                        minecraft.FLOAT, minecraft.DOUBLE)}
            for i in attrs.value[1]
            if i.type == minecraft.COMPOUND and i.value.get("Name")}
    ab = player.get("abilities")
    if ab is not None and ab.type == minecraft.COMPOUND:
        out["player"]["abilities"] = {
            k: v.value for k, v in ab.value.items()
            if v.type in (minecraft.BYTE, minecraft.INT, minecraft.FLOAT)}
    for key in ("Armor", "Offhand", "EnderChestInventory"):
        t = player.get(key)
        if t is not None and t.type == minecraft.LIST:
            out[key[0].lower() + key[1:]] = [
                {"slot": minecraft._item_slot(i),
                 "name": str(i.value["Name"].value),
                 "count": int(i.value["Count"].value)}
                for i in t.value[1] if minecraft._item_occupied(i)]
    return out


def read_player(files, key=None):
    """Real LevelDB player summary, or a plain refusal.

    Returns {'available': True, 'source': 'leveldb', 'inventory':
    <minecraft.inventory_summary shape>, 'player': {scalars, Pos,
    Attributes, abilities...}, 'armor'/'offhand'/'enderChestInventory':
    [{slot,name,count}], 'dbFiles': [...], 'keys': int, ...}.
    Opening LevelDB mutates the temp copy (log recovery); the caller's
    files are never touched and no delta is returned for a read."""
    key = player_key_bytes(key)
    raw = raw_db_files(files)
    with tempfile.TemporaryDirectory(prefix="wockcraft-leveldb-") as tmp:
        db_path = _materialise(raw, tmp)
        with _NativeDB(db_path) as db:
            _raw, _name, player = _read_player_from(db, key)
            keys = db.key_count()  # 1.0.55: keys only, no chunk values copied
        out = _summary(player, key)
        out.update({"dbFiles": sorted(raw), "keys": keys,
                    "library": availability()["library"]})
        return out


def read_players(files):
    """1.0.45: every real player in the world, local first.

    Keys come from the database (~local_player plus player_*); a
    player_-prefixed value that is not a lossless player compound is
    listed unavailable with the exact reason, never edited and never
    silently dropped.  Names only where the NBT really carries one."""
    raw = raw_db_files(files)
    with tempfile.TemporaryDirectory(prefix="wockcraft-leveldb-") as tmp:
        db_path = _materialise(raw, tmp)
        with _NativeDB(db_path) as db:
            # 1.0.55: only player values are copied out; chunk/actor
            # values stay in LevelDB.
            pairs, keys = db.matching_items(
                lambda k: bool(_PLAYER_KEY.match(k)))
            found = dict(pairs)
        players = []
        for k in sorted(found, key=lambda x: (x != LOCAL_PLAYER_KEY, x)):
            try:
                name, player = parse_player_nbt(found[k])
                _lossless_or_refuse(found[k], name, player)
                ident = player.get("identifier")
                if ident is not None and str(ident.value) != "minecraft:player":
                    raise LevelDBPlayerError(
                        "identifier is %s, not minecraft:player" % ident.value)
                players.append(_summary(player, k))
            except LevelDBPlayerError as e:
                players.append({
                    "available": False, "source": "leveldb",
                    "key": k.decode("utf-8", "surrogateescape"),
                    "local": k == LOCAL_PLAYER_KEY, "name": None,
                    "detail": str(e)})
        return {"players": players, "keys": keys,
                "dbFiles": sorted(raw),
                "library": availability()["library"]}


def player_summary_or_unavailable(files):
    """read_player, but a missing native library / missing player comes
    back as {'available': False, 'detail': ...} for the UI instead of
    raising.  Real corruption still raises -- it must not look like
    'no player'."""
    try:
        return read_player(files)
    except LevelDBUnavailable as e:
        return {"available": False, "source": "leveldb", "detail": str(e),
                "inventory": {"available": False, "occupied": None,
                              "free": None, "items": [], "detail": str(e)}}


# ---------------------------------------------------------------- writes
_EDIT_KEYS = ("player_stats", "inventory_items", "inventory_preset",
              "armor_material", "gear_enchants", "abilities", "xp_level",
              "full_health", "full_hunger", "ender_chest", "teleport",
              "built_item", "force_cheats")

# 1.0.45 teleport (minecraft.wiki Bedrock entity format: Int
# DimensionId, Float Pos/Motion, Float FallDistance; dimension ids
# 0 Overworld / 1 Nether / 2 End from the chunk-key format).  Terrain
# is NOT read, so no destination is claimed safe: Overworld is the
# world's own level.dat spawn; the End is just above the vanilla
# obsidian platform spot (100, 49, 0 -- the platform itself only
# generates on portal entry, so a never-visited End may have nothing
# under it); the Nether is the player's own Nether spawn when the save
# records one (SpawnDimension 1), else world spawn X/Z divided by the
# vanilla 8, Y 80.  The UI says this plainly; backup gates the send.
TELEPORTS = {"overworld": 0, "nether": 1, "end": 2}


def _world_spawn(files):
    data = (files or {}).get("level.dat")
    if not data:
        raise LevelDBPlayerError(
            "No level.dat, so no world spawn to teleport to. Nothing "
            "was changed.")
    _v, root = minecraft.parse_level_dat(data)
    vals = [root.get(k) for k in ("SpawnX", "SpawnY", "SpawnZ")]
    if any(t is None or not isinstance(t.value, (int, float)) for t in vals):
        raise LevelDBPlayerError(
            "level.dat has no SpawnX/SpawnY/SpawnZ, so there is no real "
            "world spawn to teleport to. Nothing was changed.")
    return [float(t.value) for t in vals]


def _apply_teleport(player, where, spawn):
    where = str(where or "").lower()
    if where not in TELEPORTS:
        raise LevelDBPlayerError(
            "Teleport must be overworld, nether or end. Nothing was changed.")
    if "DimensionId" not in player or "Pos" not in player:
        raise LevelDBPlayerError(
            "This player has no DimensionId/Pos in the save, so Wockcraft "
            "will not invent them. Nothing was changed.")
    sx, sy, sz = spawn
    if where == "overworld":
        pos, note = [sx + 0.5, sy, sz + 0.5], "world spawn"
    elif where == "end":
        pos = [100.5, 52.0, 0.5]
        note = ("vanilla End platform spot; the platform only generates "
                "on portal entry, so a never-visited End may have nothing "
                "under it")
    else:
        dim = player.get("SpawnDimension")
        own = [player.get(k) for k in ("SpawnX", "SpawnY", "SpawnZ")]
        if (dim is not None and dim.value == 1
                and all(t is not None and isinstance(t.value, (int, float))
                        for t in own)):
            pos = [float(own[0].value) + 0.5, float(own[1].value),
                   float(own[2].value) + 0.5]
            note = "this player's recorded Nether spawn"
        else:
            pos = [sx / 8.0 + 0.5, 80.0, sz / 8.0 + 0.5]
            note = ("world spawn X/Z divided by 8, Y 80; terrain is not "
                    "checked, so it can be inside netherrack or over lava")
    player["DimensionId"] = Tag(minecraft.INT, TELEPORTS[where])
    player["Pos"] = Tag(minecraft.LIST, (minecraft.FLOAT,
                        [Tag(minecraft.FLOAT, float(v)) for v in pos]))
    if "Motion" in player:
        player["Motion"] = Tag(minecraft.LIST, (minecraft.FLOAT,
                           [Tag(minecraft.FLOAT, 0.0)] * 3))
    if "FallDistance" in player:
        player["FallDistance"] = Tag(minecraft.FLOAT, 0.0)
    return ["Teleport to %s [experimental]: DimensionId %d, Pos %s (%s). "
            "Backup + Send to Xbox confirmation still gate the send"
            % (where, TELEPORTS[where],
               ", ".join("%g" % v for v in pos), note)]


def _attribute(player, name):
    attrs = player.get("Attributes")
    if attrs is not None and attrs.type == minecraft.LIST:
        for item in attrs.value[1]:
            if (item.type == minecraft.COMPOUND
                    and item.value.get("Name")
                    and item.value["Name"].value == name):
                return item.value
    return None


def _sync_xp_attributes(player, stats, labels):
    """A real Bedrock player carries XP twice: PlayerLevel /
    PlayerLevelProgress and the minecraft:player.level (max 24791) /
    minecraft:player.experience (max 1) attributes (Microsoft Learn,
    vanilla player components; both present on the real Xbox player
    tested).  Writing only one copy risks the game restoring the
    other, so an attribute that is already there is kept in step.
    A missing attribute is never invented."""
    for key, attr in (("xp_level", "minecraft:player.level"),
                      ("xp_progress", "minecraft:player.experience")):
        if stats.get(key) is None:
            continue
        entry = _attribute(player, attr)
        if entry is None:
            continue
        entry["Current"] = Tag(minecraft.FLOAT, float(stats[key]))
        if "Base" in entry:
            entry["Base"] = Tag(minecraft.FLOAT, float(stats[key]))
        labels.append("%s kept in step" % attr)


def _apply_abilities(player, abilities):
    """Only abilities the game already wrote.  The real player carries
    an abilities compound (mayfly, invulnerable, flySpeed, ...); a key
    that is not there is reported skipped, never invented."""
    ab = player.get("abilities")
    if ab is None or ab.type != minecraft.COMPOUND:
        return ["Abilities skipped: the LevelDB player has no abilities "
                "compound"]
    labels, skipped = [], []
    for key, val in (abilities or {}).items():
        if key in ("permissionsLevel", "playerPermissionsLevel"):
            # Top-level player tags on a real player, not abilities.
            if key not in player:
                skipped.append(key)
                continue
            v = int(val)
            if not 0 <= v <= 4:
                raise LevelDBPlayerError(key + " out of range")
            player[key] = Tag(minecraft.INT, v)
            labels.append("%s=%d" % (key, v))
            continue
        if key not in ab.value:
            if (key not in minecraft.ABILITIES
                    and key not in ("flySpeed", "walkSpeed",
                                    "verticalFlySpeed")):
                raise LevelDBPlayerError("Unknown ability: " + str(key))
            skipped.append(key)
            continue
        if key in ("flySpeed", "walkSpeed", "verticalFlySpeed"):
            v = float(val)
            if not 0 <= v <= 10:
                raise LevelDBPlayerError(key + " out of range")
            ab.value[key] = Tag(minecraft.FLOAT, v)
            labels.append("%s=%s" % (key, v))
        else:
            ab.value[key] = Tag(minecraft.BYTE, 1 if val else 0)
            labels.append("Ability %s=%s" % (key, "on" if val else "off"))
    if any(k in (abilities or {}) for k in
           ("flySpeed", "walkSpeed", "verticalFlySpeed")):
        labels.append("walkSpeed/flySpeed: the game may reset ability "
                      "speeds on load; the Powers pack super speed is "
                      "the reliable speed route")
    if skipped:
        labels.append("skipped (not in the LevelDB player): "
                      + ", ".join(sorted(skipped)))
    return (["Abilities [experimental]: " + "; ".join(labels)]
            if labels else ["Abilities: nothing chosen"])


def _apply_force_cheats(player):
    """1.0.51 Force Cheats, player half: operator permissions so
    in-game commands/gamemode switching are allowed.  Only tags the
    game already wrote (permissionsLevel/playerPermissionsLevel are
    top-level player tags; abilities.op lives in the abilities
    compound -- both already handled by _apply_abilities).  The
    player's own gamemode (PlayerGameMode) is reported, not changed:
    Professor switches in-game once cheats are unlocked."""
    labels, skipped = [], []
    for key in ("permissionsLevel", "playerPermissionsLevel"):
        t = player.get(key)
        if t is None:
            skipped.append(key)
        elif isinstance(t.value, (int, float)) and t.value < 2:
            player[key] = Tag(minecraft.INT, 2)
            labels.append("%s %s->2 (operator)" % (key, t.value))
        else:
            labels.append("%s already %s" % (key, t.value))
    ab = player.get("abilities")
    if ab is not None and ab.type == minecraft.COMPOUND and "op" in ab.value:
        if not ab.value["op"].value:
            ab.value["op"] = Tag(minecraft.BYTE, 1)
            labels.append("abilities.op on")
        else:
            labels.append("abilities.op already on")
    else:
        skipped.append("abilities.op")
    for key in ("PlayerGameMode", "playerGameType"):
        t = player.get(key)
        if t is not None:
            labels.append("%s=%s (left as-is; switch in-game)"
                          % (key, t.value))
    if skipped:
        labels.append("skipped (not in the LevelDB player): "
                      + ", ".join(sorted(skipped)))
    return ["Force Cheats (player): " + "; ".join(labels)]


def _apply_edits(player, edits, addon_items=(), spawn=None):
    """Apply the existing Player/Inventory edit shapes to the real
    compound.  Everything is applied in memory first, so a refusal
    anywhere means the database is never written."""
    unknown = sorted(set(edits) - set(_EDIT_KEYS))
    if unknown:
        raise LevelDBPlayerError(
            "Unknown LevelDB player edit(s): %s. Nothing was changed."
            % ", ".join(unknown))
    try:
        return _apply_edits_inner(player, edits, addon_items, spawn)
    except LevelDBPlayerError:
        raise
    except MinecraftError as e:  # minecraft.py labels say level.dat
        raise LevelDBPlayerError(_relabel(str(e)))


def _apply_edits_inner(player, edits, addon_items=(), spawn=None):
    root = {"Player": Tag(minecraft.COMPOUND, player)}
    changes, stats = [], dict(edits.get("player_stats") or {})
    if edits.get("xp_level") is not None:
        stats.setdefault("xp_level", edits["xp_level"])
    if edits.get("full_hunger"):
        stats.setdefault("hunger", 20)
        stats.setdefault("saturation", 20)
    if edits.get("full_health") and "health" not in stats:
        entry = _attribute(player, "minecraft:health")
        top = None
        if entry is not None:
            top = entry.get("DefaultMax") or entry.get("Max")
        if top is None:
            changes.append("Health skipped: no max health in the LevelDB "
                           "player to fill to")
        else:
            stats["health"] = float(top.value)
    if stats:
        effective = dict(stats)
        if stats.get("max_stats"):
            effective = dict(minecraft.MAX_STATS)
            effective.update({k: v for k, v in stats.items()
                              if k != "max_stats"})
        changes += [_relabel(c) for c in
                    minecraft.apply_player_stats(root, stats)]
        extra = []
        _sync_xp_attributes(player, effective, extra)
        if extra:
            changes.append("XP attributes [experimental]: "
                           + "; ".join(extra))
        if effective.get("abilities") and not edits.get("abilities"):
            changes += _apply_abilities(player, effective["abilities"])
    if edits.get("abilities"):
        changes += _apply_abilities(player, edits["abilities"])
    if edits.get("force_cheats"):
        changes += _apply_force_cheats(player)
    if edits.get("inventory_preset"):
        changes += [_relabel(c) for c in minecraft.apply_inventory_preset(
            root, edits["inventory_preset"])]
    if edits.get("inventory_items"):
        changes += [_relabel(c) for c in minecraft.apply_inventory_items(
            root, edits["inventory_items"], addon_items=addon_items)]
    if edits.get("built_item"):
        changes += [_relabel(c) for c in minecraft.apply_built_item(
            root, edits["built_item"], addon_items=addon_items)]
    if edits.get("ender_chest"):
        changes += [_relabel(c) for c in minecraft.apply_ender_chest(
            root, edits["ender_chest"], addon_items=addon_items)]
    if edits.get("teleport"):
        if spawn is None:
            raise LevelDBPlayerError(
                "Teleport needs the world spawn. Nothing was changed.")
        # After player_stats, so the button wins over typed position.
        changes += _apply_teleport(player, edits["teleport"], spawn)
    if edits.get("armor_material") or edits.get("gear_enchants"):
        changes += [_relabel(c) for c in minecraft.apply_gear(
            root, edits.get("armor_material") or "diamond",
            edits.get("gear_enchants") or {})]
    return changes


def _player_key_label(player_keys, edited_key):
    """1.0.50: when more than one player key exists, name the one
    edited and the ones left alone -- never a silent wrong-key edit."""
    if len(player_keys) <= 1:
        return None
    edited = edited_key.decode("utf-8", "surrogateescape")
    others = [k for k in player_keys if k != edited]
    return ("Player key edited: %s (also in this world, not edited: %s)"
            % (edited, ", ".join(others)))


def apply_player_edits(files, edits, backup_confirmed=False, compact=False,
                       player_key=None):
    """Edit ~local_player and return the sendable result.  Backup first.

    ``edits`` mirrors the options app.py already sends to
    minecraft.apply_quick_options, player half only:
      player_stats     dict for minecraft.apply_player_stats
                       (health/max_health/hunger/saturation/xp_level/
                       xp_progress/pos_x|y|z/spawn_x|y|z/attributes/
                       max_stats/abilities)
      inventory_items  [{id,count,slot,enchants,damage}]
      inventory_preset str, armor_material str, gear_enchants dict
      abilities        {mayfly: bool, flySpeed: float, ...}
      xp_level / full_health / full_hunger   quick options

    Returns {'files': <new world files dict, delta applied>,
    'delta': {'changed': {path: raw}, 'new': [...], 'deleted': [...]},
    'changes': [labels], 'changed': bool, 'backupRequired': True,
    'experimental': True, 'keysVerified': int, 'player': <summary>}.
    ``compact=True`` forces a full compaction; the default does not
    (recovery on open already renames files, and a smaller delta is a
    smaller risk).  No edit / an edit that changes no byte returns an
    empty delta and the original files, so a no-op never ships a
    recovered database."""
    if backup_confirmed is not True:
        raise LevelDBPlayerError(
            "No backup confirmed for this world; LevelDB player editing "
            "refused. Back the world up first. Nothing was changed.")
    key = player_key_bytes(player_key)
    edits = dict(edits or {})
    if not edits:
        raise LevelDBPlayerError(
            "No player edits chosen; nothing was changed.")
    raw = raw_db_files(files)
    with tempfile.TemporaryDirectory(prefix="wockcraft-leveldb-") as tmp:
        db_path = _materialise(raw, tmp)
        with _NativeDB(db_path) as db:
            original, root_name, player = _read_player_from(db, key)
            # 1.0.50: name the exact key edited when other player keys
            # exist too -- never a silent wrong-key edit.
            player_keys = sorted(
                k.decode("utf-8", "surrogateescape")
                for k, _v in db.matching_items(
                    lambda k: bool(_PLAYER_KEY.match(k)))[0])
            keys, digest = db.digest_except(key)
            # 1.0.44: custom-preset addon ids only if a bound pack in
            # this exact file set declares them.
            try:
                from . import packtools1042 as _pt
            except Exception:
                from engine import packtools1042 as _pt
            changes = _apply_edits(
                player, edits, _pt.list_addon_items(files),
                _world_spawn(files) if edits.get("teleport") else None)
            key_label = _player_key_label(player_keys, key)
            if key_label:
                changes = [key_label] + changes
            updated = build_player_nbt(root_name, player)
            if updated == original:
                return {"files": dict(files), "changed": False,
                        "delta": {"changed": {}, "new": [], "deleted": []},
                        "changes": changes + [
                            "LevelDB player unchanged: the chosen edits "
                            "changed no byte, so no db/ file is sent"],
                        "backupRequired": True, "experimental": True,
                        "keysVerified": keys, "player": _summary(player, key)}
            db.put(key, updated)
            if compact:
                db.compact()
        # Reopen from disk: the player must come back byte-for-byte and
        # every other key must digest the same as before the edit.
        with _NativeDB(db_path) as db:
            if db.get(key) != updated:
                raise LevelDBPlayerError(
                    "LevelDB read-back of the player differs from what "
                    "was written. Nothing was changed.")
            keys2, digest2 = db.digest_except(key)
        if (keys2, digest2) != (keys, digest):
            raise LevelDBPlayerError(
                "LevelDB keys other than the chosen player changed during the "
                "edit (%d -> %d keys). Refused; nothing was changed."
                % (keys, keys2))
        delta = db_delta(raw, _collect(db_path))
        if not delta["changed"] and not delta["deleted"]:
            raise LevelDBPlayerError(
                "The player changed but no db/ file did, which cannot be "
                "right. Refused; nothing was changed.")
        changes = changes + [
            "LevelDB db/ delta [experimental]: %d file(s) written (%d "
            "new), %d deleted, %d other keys verified unchanged. Backup "
            "+ Send to Xbox confirmation still gate the send; burner-test "
            "first" % (len(delta["changed"]), len(delta["new"]),
                       len(delta["deleted"]), keys)]
        return {"files": apply_delta(files, delta), "changed": True,
                "delta": delta, "changes": changes, "backupRequired": True,
                "experimental": True, "keysVerified": keys,
                "player": _summary(player, key)}


def apply_all_player_edits(files, edits, backup_confirmed=False):
    """1.0.57: the same stored-stat edits for EVERY player already
    saved in the world (~local_player + player_*), in one LevelDB
    pass with the same proofs as apply_player_edits: every edited
    player read back byte-for-byte, every other key (chunks, actors,
    unreadable players) digest-identical, explicit db/ delta.

    Only fields the game already wrote are touched (the existing
    _apply_edits rules: attributes/abilities never invented, caps
    raised never lowered). A player record that is not a lossless
    minecraft:player compound is skipped and named, never edited
    and never silently dropped; if no player is editable, refuse.
    New joiners are NOT covered here -- they have no stored record
    yet; the Powers pack all-players live effects cover them.
    Returns (new_files, changes) for app._files_preview chaining.
    """
    if backup_confirmed is not True:
        raise LevelDBPlayerError(
            "No backup confirmed for this world; LevelDB player editing "
            "refused. Back the world up first. Nothing was changed.")
    edits = dict(edits or {})
    if not edits:
        raise LevelDBPlayerError(
            "No all-players stats chosen; nothing was changed.")
    unknown = sorted(set(edits) - {"player_stats", "abilities"})
    if unknown:
        raise LevelDBPlayerError(
            "All-players saved stats only take player_stats/abilities, "
            "not %s. Nothing was changed." % ", ".join(unknown))
    raw = raw_db_files(files)
    with tempfile.TemporaryDirectory(prefix="wockcraft-leveldb-") as tmp:
        db_path = _materialise(raw, tmp)
        with _NativeDB(db_path) as db:
            pairs, _total = db.matching_items(
                lambda k: bool(_PLAYER_KEY.match(k)))
            found = dict(pairs)
            if not found:
                raise LevelDBPlayerError(
                    "No saved players in this world's LevelDB, so there "
                    "is nobody to apply stored stats to. Nothing was "
                    "changed. (Live effects still cover joiners.)")
            editable, skipped = [], []
            for key in sorted(found, key=lambda x: (x != LOCAL_PLAYER_KEY, x)):
                try:
                    name, player = parse_player_nbt(found[key])
                    _lossless_or_refuse(found[key], name, player)
                    ident = player.get("identifier")
                    if ident is not None and \
                            str(ident.value) != "minecraft:player":
                        raise LevelDBPlayerError(
                            "identifier is %s, not minecraft:player"
                            % ident.value)
                    editable.append((key, name, player))
                except LevelDBPlayerError as e:
                    skipped.append("%s (%s)" % (
                        key.decode("utf-8", "surrogateescape"), e))
            if not editable:
                raise LevelDBPlayerError(
                    "No saved player could be edited safely: %s. "
                    "Nothing was changed." % "; ".join(skipped))
            keys, digest = db.digest_except({k for k, _n, _p in editable})
            changes, updated = [], {}
            for key, name, player in editable:
                label = key.decode("utf-8", "surrogateescape")
                who = _player_name(player) or (
                    "You (~local_player)" if key == LOCAL_PLAYER_KEY
                    else label)
                per = _apply_edits(player, dict(edits))
                changes.append("All players (saved): %s -- %s"
                               % (who, " | ".join(per)))
                updated[key] = build_player_nbt(name, player)
            if all(updated[k] == found[k] for k in updated):
                return dict(files), changes + [
                    "All players (saved): the chosen stats changed no "
                    "byte for any of the %d saved player(s), so no db/ "
                    "file is sent." % len(editable)]
            for key, data in updated.items():
                if data != found[key]:
                    db.put(key, data)
        with _NativeDB(db_path) as db:
            for key, data in updated.items():
                if db.get(key) != data:
                    raise LevelDBPlayerError(
                        "LevelDB read-back of %s differs from what was "
                        "written. Nothing was changed."
                        % key.decode("utf-8", "surrogateescape"))
            keys2, digest2 = db.digest_except(set(updated))
        if (keys2, digest2) != (keys, digest):
            raise LevelDBPlayerError(
                "LevelDB keys other than the saved players changed "
                "during the edit (%d -> %d keys). Refused; nothing "
                "was changed." % (keys, keys2))
        delta = db_delta(raw, _collect(db_path))
        if not delta["changed"] and not delta["deleted"]:
            raise LevelDBPlayerError(
                "Saved players changed but no db/ file did, which "
                "cannot be right. Refused; nothing was changed.")
        changes.append(
            "All players (saved) [experimental]: %d saved player(s) "
            "edited in one pass; %d other keys verified unchanged. "
            "Players who join later are not in the save yet -- use "
            "All players (live effects) for them. Nothing is sent "
            "until Send to Xbox." % (len(editable), keys))
        if skipped:
            changes.append(
                "Skipped, not edited (unreadable player record): "
                + "; ".join(skipped))
        return apply_delta(files, delta), changes
