# Wockcraft - GNU GPL v3; see LICENSE. Based on Save Garage by NotHGM
# (https://github.com/NotHGM/save-garage). Not affiliated with Mojang or Microsoft.
"""Wockcraft engine: Xbox-only Minecraft Bedrock cloud world editor.

Flow: Connect -> Sign in (Windows Xbox app broker) -> Download world
(timestamped backup first) -> Edit level.dat quick options -> Send back
(Send to Xbox confirmation, lock, upload, commit, index update,
read-back verify, release lock). Any unexpected world/container layout
stops plain-words with nothing uploaded.
"""
import base64
import hashlib
import json
import math
import re
import time
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
import uuid
from urllib.parse import parse_qs, quote, urlsplit
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = '1.0.60'
ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent.parent))
PORT = int(os.environ.get('WOCKCRAFT_PORT', '7284'))
HOST = os.environ.get('WOCKCRAFT_HOST', '127.0.0.1')
TOKEN = os.environ.get('WOCKCRAFT_TOKEN', '')
DESKTOP = bool(os.environ.get('WOCKCRAFT_DESKTOP'))

def data_dir():
    if os.name == 'nt':
        return Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'Wockcraft'
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share') / 'Wockcraft'

DATA = data_dir()
LOCK = threading.Lock()
STATE = {'stage': 'connect', 'identity': None, 'games': [], 'worlds': [], 'selected': None,
         'backup': None, 'changes': [], 'error': None, 'supported': os.name == 'nt',
         'pendingSend': None, 'pendingKind': None}

# Top tabs (1.0.13): free navigation -- the user can go back and forth
# through Connect / Sign in / Download / Operations / Edit / Send back
# at any time. Navigating never clears server state (identity, games,
# worlds, selected world, pending send); it only records where the user
# is, so a reload resumes on the same tab.
STEPS = ('connect', 'signin', 'download', 'operations', 'edit', 'send')

def ui_step(stage):
    """The top tab for a server stage. 'choose-game' is the Sign in
    tab (game list lives there); 'done' is the Send back tab."""
    if stage == 'choose-game':
        return 'signin'
    if stage == 'done':
        return 'send'
    return stage if stage in STEPS else 'connect'

def navigate(step):
    """Record a free-navigation move. Nothing else changes: no
    sign-in, world, edit or pending send is touched."""
    if step not in STEPS:
        raise ToolError('Unknown step: %s' % step)
    STATE['stage'] = step
    return {}
SESSION = {'broker': None, 'storage': None, 'target': None, 'manifest': None,
           'etag': None, 'container': None, 'level_atom': None, 'edited': None,
           'previews': {}}

try:
    from . import import_package1054, leveldb_player, minecraft, moblab, packtools1042, powers1049, servers1056, updater, worldtools
    from .xbox_cloud import backup as cloud_backup, discovery, errors as cloud_errors, native_bridge, uploads, workspaces
    from .xbox_cloud.common import MINECRAFT_TITLE_ID, ToolError, canonical, require_minecraft, safe_file, sha
    from .xbox_cloud.storage import Storage, atoms_of, rebuild_manifest, reference_fingerprint
    from .xbox_cloud.transport import Transport
except ImportError:  # run as script
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from engine import import_package1054, leveldb_player, minecraft, moblab, packtools1042, powers1049, servers1056, updater, worldtools
    from engine.xbox_cloud import backup as cloud_backup, discovery, errors as cloud_errors, native_bridge, uploads, workspaces
    from engine.xbox_cloud.common import MINECRAFT_TITLE_ID, ToolError, canonical, require_minecraft, safe_file, sha
    from engine.xbox_cloud.storage import Storage, atoms_of, rebuild_manifest, reference_fingerprint
    from engine.xbox_cloud.transport import Transport

UPDATER = updater.Updater(VERSION, updater.detect(ROOT, VERSION, DESKTOP))
try:
    updater.record_current(UPDATER.dir, UPDATER.layout)
except Exception:
    pass

def log(msg):
    # 1.0.14: every log line also goes to wockcraft.log in the data
    # folder, so a failed download/send leaves a readable trail even
    # when the UI was closed -- the UI shows the log path on error.
    line = '[Wockcraft] ' + str(msg)
    print(line, flush=True)
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with open(DATA / 'wockcraft.log', 'a', encoding='utf-8') as f:
            f.write(datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S ') + line + '\n')
    except Exception:
        pass

def log_error(e):
    """Log a failed API call with its traceback to wockcraft.log."""
    import traceback
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        with open(DATA / 'wockcraft.log', 'a', encoding='utf-8') as f:
            f.write(datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S ')
                    + '[Wockcraft] ERROR: ' + plain_error(e) + '\n')
            f.write(traceback.format_exc())
    except Exception:
        pass
    try:
        traceback.print_exc()
    except Exception:
        pass

# 1.0.14: long operations report stages here; the UI polls
# GET /api/progress while busy so the user always sees what is
# happening (e.g. "Backing up world… 40%") instead of a dead button.
PROGRESS = {'label': None, 'pct': None, 'done': True, 'error': None}

def set_progress(label, pct=None):
    PROGRESS.update(label=label, pct=pct, done=False, error=None)

def finish_progress(label=None, error=None):
    PROGRESS.update(label=label, pct=None,  # 1.0.26: no invented percentages
                    done=True, error=error)

def get_progress():
    return dict(PROGRESS)

# 1.0.48: the Xbox lock, ported from Wockstar 1.57.0
# (xbox_cloud/controller.py lock_wait + app.py pause()). When Minecraft
# on another device holds the cloud's lock, uploads.take_lock waits and
# asks again (30/30/60/60 s, or the answer's Retry-After) instead of
# failing on the first 409, and a lock an earlier send may still hold
# is given back first. Wockstar's wait can be stopped by its Cancel
# job; Wockcraft has no cancel job or endpoint (a POST runs to
# completion under LOCK and the UI only polls /api/progress), so this
# wait never pretends to be cancelled -- it always runs its seconds
# out and returns False, and the label tells the user the one thing
# that does help: fully quit Minecraft.
def _lock_wait(seconds, attempt, tries):
    """Wait before asking for the Xbox lock again, counting the seconds
    down in PROGRESS (the UI polls it every 500 ms). The label that was
    up before the wait goes back up afterwards, so a delete or send
    that then goes through is never left saying it is waiting. False
    always: there is no Cancel to stop it (see above)."""
    before = (PROGRESS.get('label'), PROGRESS.get('pct'))
    end = time.monotonic() + seconds
    try:
        while True:
            left = end - time.monotonic()
            if left <= 0:
                return False
            set_progress(
                'Minecraft is holding the Xbox lock. Waiting… asks '
                'again in %ds (try %d of %d). Fully quit Minecraft now '
                'and this goes on by itself.'
                % (math.ceil(left), attempt, tries))
            time.sleep(min(1.0, left))
    finally:
        set_progress(before[0] or 'Working…', before[1])

def _take_lock(storage):
    """The lock for the delete / replace / new-world paths, exactly as
    uploads.execute takes it for a send: a lock an earlier send may
    still hold (its answer never came, or its release failed) given
    back first, then uploads.take_lock waiting between tries while
    Minecraft holds it. getattr-style checks like execute's, so a
    storage without the leftover bookkeeping still locks plainly."""
    leftover = (storage.release_leftover()
                if hasattr(storage, 'release_leftover') else None)
    if leftover:
        log('A lock an earlier send may still have held was %s.'
            % ('given back first' if leftover == 'released'
               else 'not given back; asking for the lock anyway'))
        if leftover != 'released' and hasattr(storage, 'leftover_lock_state'):
            state = storage.leftover_lock_state()
            if state.get('remembered'):
                log('Leftover lock still remembered (age %s s, uploaded=%s); '
                    'its release will be retried on the next send. '
                    'The lock id itself is never logged.'
                    % (state.get('age_seconds'), state.get('uploaded')))
    def record(stage, **fields):
        if stage == 'LockWait':
            log('Minecraft is holding the Xbox lock; waiting %s s '
                'before try %s.' % (fields.get('seconds'),
                                     fields.get('attempt')))
        else:
            log('Xbox lock: %s %s' % (stage, fields or ''))
    return uploads.take_lock(storage, record, _lock_wait)

# Wockstar's Xbox error wording (ui/xbox-download.js), Minecraft wording.
XBOX_ERRORS = {
 'xbox_windows_required':'Xbox cloud worlds need Windows and the Xbox app.',
 'xbox_game_missing':'No Minecraft cloud storage metadata was found for this account.',
 'xbox_not_connected':'Confirm your Xbox account first.',
 'xbox_no_download':'Download a world first.',
 'xbox_no_restore':'There is no verified pre-upload backup to restore.',
 'xbox_readback_failed':'Cloud readback verification failed.',
 'xbox_no_changes':'Nothing to send yet: you have not changed anything in this download.',
 'xbox_sent_already':'Nothing new to send: your Xbox has these edits already. Start Minecraft on the Xbox to load them.',
 'xbox_confirm_needed':'Confirm the send first.',
 'xbox_cloud_failed':'Something failed without saying why. Try again; wockcraft.log has the details.',
 'xbox_app_missing':'Wockcraft could not start inside the Xbox app. Install or update the Xbox app from the Microsoft Store, open it once, then try again.',
 'xbox_gaming_services':'The Xbox app sign-in parts are missing or out of date. Update the Xbox app and Gaming Services in the Microsoft Store, restart the PC, then try again.',
 'xbox_signed_out':'No account is signed in to the Xbox app. Open the Xbox app, sign in with the account that plays Minecraft, then try again.',
 'xbox_account_changed':'The Xbox app is now signed in to a different account. Go back to Sign in and start again.',
 'xbox_broker_timeout':'The Xbox app did not answer in time. This is a timeout, not a sign-in problem. Try again in a minute.',
 'xbox_broker_failed':'The Xbox app could not sign you in for Wockcraft. Open the Xbox app, sign out and back in, then try again.',
 'xbox_profile_check_failed':'The Xbox app is signed in, but Xbox Live did not accept its sign-in for Wockcraft. Sign out and back in in the Xbox app, check Windows sets the time automatically, restart the PC, then try again.',
 'xbox_broker_closed':'The connection to the Xbox app closed. You are still signed in; try again and Wockcraft will reconnect by itself.',
 'xbox_signin_expired':'The Xbox app could not sign the request. Open the Xbox app, sign out and back in, then try again.',
 'xbox_cloud_denied':'Xbox cloud storage refused this account. Check that it is the account that owns and plays Minecraft, then sign in again.',
 'xbox_cloud_not_found':'Xbox cloud storage has no Minecraft worlds for this account. Play Minecraft on the Xbox while online, save once, wait a minute for it to sync, then try again.',
 'xbox_cloud_changed':'The cloud world changed after you downloaded it. Download it again, redo your edits, then send.',
 'xbox_create_refused':'Xbox refused to create the new world. No existing world was replaced or changed, and nothing needs downloading again. Try the import again in a minute.',
 'xbox_delete_not_found':'Xbox says that world is already gone from the cloud, so nothing was deleted.',
 'xbox_delete_changed':'That cloud world changed before it could be deleted, so nothing was deleted. Fully quit Minecraft, load your worlds again, then try again.',
 'xbox_delete_refused':'Xbox refused the experimental cloud delete, so the world was not deleted. This delete is unproven -- no public tool does it.',
 'xbox_service_busy':'Xbox cloud storage is busy or down right now. Wait a few minutes, then try again.',
 'xbox_network':'Wockcraft could not reach Xbox cloud storage. Check your internet connection, VPN or firewall, then try again.',
 'xbox_cloud_locked':'Minecraft is holding the Xbox lock on another device. Fully quit Minecraft on your Xbox (Xbox button > Minecraft > Quit -- Quick Resume keeps the lock), close Minecraft on any PC (including Minecraft opened from the Xbox app), then try again. Your edits and pending send are kept.',
 'xbox_cloud_timeout':'Xbox cloud storage did not answer in time. Wait a minute, then try again.',
 'xbox_windows_arm':'The Xbox app sign-in did not start for Wockcraft on this Windows on ARM PC. Install the latest Windows updates, update the Xbox app and Gaming Services, restart, then try again.',
}
def plain_error(e):
    if isinstance(e, ToolError):
        if str(e).strip() == 'No local changes to upload':
            return 'Nothing changed in this world yet, so there is nothing to send. Make an edit or attach a pack on the Import tab first. Nothing was uploaded.'
        code, detail = cloud_errors.classify(e)
        # 1.0.39: classify() falls back to xbox_cloud_failed for ANY
        # unrecognised ToolError -- including purely local ones (pack
        # preview touches no cloud at all: bad manifest, no backup,
        # cloud world changed). That prefixed every real cause with
        # "Check that the Xbox app is signed in, close and reopen",
        # so Professor, already logged in, was told to relogin.
        # Unrecognised now shows the exact cause alone; sign-in
        # wording only ever comes from a real auth code.
        if code == 'xbox_cloud_failed' and detail:
            return detail
        if code in XBOX_ERRORS:
            return XBOX_ERRORS[code] + ((' (' + detail + ')') if detail and detail != code else '')
    # 1.0.14: never return an empty error string -- bare next() lookups
    # used to surface StopIteration as '', and the UI then showed
    # nothing at all. An empty message becomes the generic cloud text.
    msg = str(e).strip()
    return msg or XBOX_ERRORS['xbox_cloud_failed']

def stamp():
    return datetime.now().astimezone().strftime('%Y-%m-%d_%H-%M-%S_%f')

def set_pending_send(kind, label, import_world=False, new_world=False,
                     duplicate=False, display_name=None):
    # Exactly one Send to Xbox button exists (Send back page); it sends
    # whatever was previewed last, tracked here server-side.
    # import_world marks raw .mcworld files (1.0.25): those are always
    # rebuilt in the real Xbox atom/container format at send time,
    # unlike world-derived edits, which keep their container layout.
    SESSION['pending_kind'] = kind
    SESSION['pending_import'] = bool(import_world)
    # 1.0.42: a duplicate / new-world import must NEVER ride the
    # replace path just because a world is downloaded. Its own flags
    # branch to _send_import_new before the replacing check.
    SESSION['pending_new'] = bool(new_world or duplicate)
    SESSION['pending_duplicate'] = bool(duplicate)
    SESSION['pending_display_name'] = display_name
    STATE['pendingSend'] = label
    STATE['pendingKind'] = kind

def clear_pending_send():
    SESSION['pending_kind'] = None
    SESSION['pending_import'] = False
    SESSION['pending_new'] = False
    SESSION['pending_duplicate'] = False
    SESSION['pending_display_name'] = None
    STATE['pendingSend'] = None
    STATE['pendingKind'] = None

def close_session():
    # Wockstar Controller.close(): storage transport owns the broker pipe.
    try:
        if SESSION.get('storage'): SESSION['storage'].http.close()
        elif SESSION.get('broker'): SESSION['broker'].close()
    except Exception: pass
    SESSION.update(broker=None, storage=None, target=None, previews={})

def require_connection():
    if not SESSION.get('storage'):
        raise ToolError('xbox_not_connected')
    try:
        SESSION['storage'].identity.validate()
    except ToolError:
        # 1.0.39: a broker pipe poisoned by a timeout (1.0.33) or
        # dropped mid-request stayed dead for the whole session, so
        # every later cloud step failed "go back to Sign in" even
        # though the Xbox app was still signed in. Reconnect here,
        # at the START of an operation only (never a mid-operation
        # retry, so an unknown-outcome request is never repeated):
        # a fresh broker for the same target -- its connect refuses
        # any account but the target's xuid -- and the operation's
        # own manifest/etag checks still run before any write.
        broker = SESSION.get('broker') or getattr(
            SESSION['storage'].http, 'broker', None)
        target = SESSION.get('target')
        if broker is None or getattr(broker, 'stream', None) is not None \
                or not target:
            raise
        try:
            broker.close()
        except Exception:
            pass
        fresh = broker_for(target)
        try:
            storage = Storage(Transport(fresh),
                              native_bridge.NativeIdentity(fresh), target,
                              lock_file=DATA / 'xbox-cloud' / 'locks.json')
        except Exception:
            fresh.close(); raise
        SESSION.update(broker=fresh, storage=storage)
        log('Xbox app connection was closed; reconnected to the same '
            'account without a new sign-in.')

def broker_for(target=None):
    return native_bridge.start(target, data_dir=DATA / 'xbox-cloud',
                               scripts_dir=Path(__file__).parent / 'xbox_cloud' / 'windows', log=log)

# ---- Xbox EMBEDDED_<sha1> atom names (1.0.12, live-proven) ----
# Real Minecraft Xbox containers do NOT carry literal file names. Every
# atom is named EMBEDDED_<sha1(logical path)>: on Professor's account
# sha1("level.dat"), sha1("level.dat_old"), sha1("levelname.txt"),
# sha1("world_icon.jpeg"), sha1("world_resource_packs.json"),
# sha1("db/CURRENT"), sha1("db/MANIFEST-000002") and
# sha1("db/000003.log") all matched the returned atoms exactly. So the
# mapping is a dictionary lookup, with a content scan (level.dat header
# + NBT keys, JPEG/PNG magic, LevelDB CURRENT/table magic) as fallback
# for paths not in the dictionary. Atoms we still cannot identify stay
# opaque under their EMBEDDED_ name: preserved byte-for-byte, never
# guess-written. Edits go back under the SAME atom names / same set.
EMBEDDED_RE = re.compile(r'^EMBEDDED_([0-9a-f]{40})$')

def embedded_atom_name(logical):
    return 'EMBEDDED_' + hashlib.sha1(str(logical).encode('utf-8')).hexdigest()

_KNOWN_LOGICAL = None
def known_logical_paths():
    """sha1 -> logical path for every world file we can name. Numbered
    LevelDB files are generated; pack-internal files live under unknown
    pack folders, so those atoms stay opaque (preserved, not edited)."""
    global _KNOWN_LOGICAL
    if _KNOWN_LOGICAL is None:
        paths = ['level.dat', 'level.dat_old', 'level.dat_new',
                 'levelname.txt', 'world_icon.jpeg', 'world_icon.jpg',
                 'world_icon.png', 'world_behavior_packs.json',
                 'world_resource_packs.json',
                 'world_behavior_pack_history.json',
                 'world_resource_pack_history.json',
                 'CLOUD_TIMESTAMP', 'CLOUD_WORLD_SAVE', 'scoreboard.dat',
                 'options.txt',  # 1.0.36: SETTINGS atom, hash-proven live
                 'db/CURRENT', 'db/LOCK', 'db/LOG', 'db/LOG.old']
        for i in range(2000):
            paths.append('db/MANIFEST-%06d' % i)
            paths.append('db/%06d.log' % i)
            paths.append('db/%06d.ldb' % i)
            paths.append('db/%06d.dbtmp' % i)
        _KNOWN_LOGICAL = {hashlib.sha1(x.encode('utf-8')).hexdigest(): x
                          for x in paths}
    return _KNOWN_LOGICAL

def logical_name_for_atom(name):
    """Logical path for an atom name, the name itself for literal
    layouts, or None for an EMBEDDED_ atom we cannot name by hash."""
    m = EMBEDDED_RE.match(str(name))
    if m:
        return known_logical_paths().get(m.group(1))
    return str(name)

def is_embedded_layout(names):
    return any(EMBEDDED_RE.match(str(n)) for n in names)

def decode_atom_files(raw_files):
    """{atom name: bytes} -> (files, atom_names, embedded, unknown).
    files is keyed by logical path (level.dat, db/..., world_icon.jpeg)
    so every editor feature works unchanged; atom_names maps each
    logical key back to its original atom name for send-back; unknown
    atoms keep their EMBEDDED_ name as key and must round-trip
    byte-for-byte."""
    files, atom_names, unknown = {}, {}, []
    embedded = is_embedded_layout(raw_files)
    pending = []
    for name, data in raw_files.items():
        logical = logical_name_for_atom(name)
        if logical is None:
            # 1.0.26: the Xbox atom wrapper itself carries the real
            # logical path; trust it only when its sha1 IS this atom
            # name (pack files included) -- never a content guess.
            unwrapped = minecraft.unwrap_xbox_atom(data)
            if unwrapped is not None and embedded_atom_name(unwrapped[0]) == name:
                logical = unwrapped[0]
        if logical is None or logical in files:
            pending.append((name, data))
            continue
        files[logical] = data
        atom_names[logical] = name
    # Content scan for hash-unknown atoms. level.dat_old also parses as
    # level.dat, so among level-like candidates the one with the newest
    # LastPlayed is the live level.dat; the rest stay opaque.
    level_candidates = []
    for name, data in pending:
        kind = minecraft.classify_content(data)
        if kind == 'level.dat' and 'level.dat' not in files:
            root = minecraft.level_dat_root(data) or {}
            played = root.get('LastPlayed')
            level_candidates.append(
                (played.value if played is not None else -1, name, data))
        elif kind in ('world_icon.jpeg', 'world_icon.png', 'db/CURRENT') \
                and kind not in files:
            files[kind] = data
            atom_names[kind] = name
        else:
            unknown.append(name)
            files[name] = data
            atom_names[name] = name
    if level_candidates:
        level_candidates.sort(key=lambda c: c[0], reverse=True)
        _played, name, data = level_candidates[0]
        files['level.dat'] = data
        atom_names['level.dat'] = name
        for _p, other, odata in level_candidates[1:]:
            unknown.append(other)
            files[other] = odata
            atom_names[other] = other
    return files, atom_names, embedded, unknown

def encode_atom_name(logical, atom_names=None, embedded=False):
    """Atom name to send a logical file back under: its original name
    when it came from the container, EMBEDDED_<sha1(path)> for new
    files in an embedded container, the literal path otherwise."""
    if atom_names and logical in atom_names:
        return atom_names[logical]
    if embedded and not EMBEDDED_RE.match(str(logical)):
        return embedded_atom_name(logical)
    return str(logical)

def prepare_xbox_world_files(files, ensure_levelname=True,
                             atom_names=None, canonical=True):
    """Logical world files -> (wrapped files, encoded atoms, atom names).

    1.0.25, the invisible-import fix. Before this, a standalone
    .mcworld import uploaded the zip's raw bytes under literal names
    ("level.dat", "db/..."): Connected Storage accepted and read them
    back, but Minecraft showed no new world, because a real Minecraft
    container carries every file as EMBEDDED_<sha1(logical path)>
    holding the Xbox atom wrapper (13-byte prefix + one-byte path
    length + logical path) around the raw file. So every logical file
    is wrapped here -- idempotently, so an atom downloaded from Xbox
    is never double-wrapped -- and levelname.txt is written from
    level.dat's LevelName when asked (a .mcworld may lack it or carry
    a stale copy; Minecraft maintains the two together).

    Opaque EMBEDDED_ atoms (hashes we cannot name) pass through under
    their own name, byte-for-byte: we do not know their logical path,
    so wrapping them would be a guess. canonical=False keeps a
    downloaded container's original atom names (including a
    content-scanned level.dat); canonical=True always uses
    EMBEDDED_<sha1(path)>, which is what an imported/new world needs.
    """
    files = dict(files)
    if ensure_levelname and 'level.dat' in files:
        name = minecraft.world_summary(files['level.dat']).get('levelName')
        if name:
            files['levelname.txt'] = str(name).encode('utf-8')
    wrapped, encoded, sent_names = {}, {}, {}
    for fname, data in files.items():
        fname = str(fname)
        if EMBEDDED_RE.match(fname):
            atom, blob = fname, bytes(data)
        else:
            blob = minecraft.wrap_xbox_atom(fname, data)
            atom = (embedded_atom_name(fname) if canonical
                    else encode_atom_name(fname, atom_names, embedded=True))
        if atom in encoded:
            raise ToolError('World file names collide in this container; '
                            'nothing was uploaded.')
        wrapped[fname] = blob
        encoded[atom] = blob
        sent_names[fname] = atom
    return wrapped, encoded, sent_names

def new_world_container_name(internal_id=None):
    """A new Minecraft container name: WORLD<base64(internal ID)>.

    Real playable containers are NOT plain UUIDs (the 1.0.17-1.0.24
    import name, and a likely reason Minecraft ignored the world):
    open-source Xbox Minecraft downloader evidence shows fileName
    values like WORLDKzY4MVpUNUthZ0E9,savedgame with displayName set
    to the human world name, and that suffix base64-decodes to
    "+681ZT5KagA=" -- a Bedrock internal world ID (12 characters,
    ending in "=", the base64 of 8 random bytes with "/" written as
    "-", exactly how Bedrock libraries generate world-folder IDs).
    The shape is evidenced; Wockcraft generating one this way is
    still unproven until Professor's on-device import shows the
    world in Minecraft."""
    if internal_id is None:
        internal_id = base64.b64encode(os.urandom(8)).decode('ascii')
        internal_id = internal_id.replace('/', '-')
    encoded = base64.b64encode(str(internal_id).encode('ascii')).decode('ascii')
    return 'WORLD' + encoded + ',savedgame'

# Bedrock worlds carry world_icon.jpeg (800x450 thumbnail, when present)
# in the world folder, so a cloud container whose atoms mirror the world
# files includes it. Exact Xbox atom naming is not live-proven yet, so
# match by basename (any folder prefix), validate the image bytes, and
# fall back to no preview rather than failing sign-in.
PREVIEW_NAMES = ('world_icon.jpeg', 'world_icon.jpg', 'world_icon.png')
PREVIEW_MAX_BYTES = 5 * 1024 * 1024

def preview_content_type(data):
    if data[:3] == b'\xff\xd8\xff':
        return 'image/jpeg'
    if data[:8] == b'\x89PNG\r\n\x1a\n':
        return 'image/png'
    return None

def find_preview_atom(manifest):
    atoms = atoms_of(manifest)
    for wanted in PREVIEW_NAMES:
        for atom in atoms:
            raw_name = str(atom.get('name', ''))
            name = raw_name.replace('\\', '/').lower()
            if name == wanted or name.endswith('/' + wanted) \
                    or raw_name == embedded_atom_name(wanted):
                size = atom.get('size')
                if isinstance(size, int) and size > PREVIEW_MAX_BYTES:
                    return None
                return atom
    return None

def cache_world_preview(container, data):
    if not container or not data or len(data) > PREVIEW_MAX_BYTES:
        return False
    # 1.0.45: real Xbox atoms are wrapper-prefixed, so raw-magic-only
    # caching threw every real thumbnail away.
    unwrapped = minecraft.unwrap_xbox_atom(data)
    if unwrapped is not None:
        data = unwrapped[1]
    ctype = preview_content_type(data)
    if not ctype:
        return False
    SESSION.setdefault('previews', {})[container] = (bytes(data), ctype)
    try:  # 1.0.51: preview survives reopen (keyed by container)
        d = DATA / 'previews'; d.mkdir(parents=True, exist_ok=True)
        (d / (hashlib.sha1(str(container).encode()).hexdigest()
              + '.bin')).write_bytes(bytes(data))
    except Exception:
        pass
    return True


def _meta_cache_path():
    return DATA / 'world-meta-cache.json'


def _meta_cache_load():
    """1.0.55: read world-meta-cache.json once.  choose_game loads it
    a single time for the whole list and writes it back once, instead
    of reading+rewriting the whole file per world."""
    try:
        cache = json.loads(_meta_cache_path().read_text(encoding='utf-8'))
        return cache if isinstance(cache, dict) else {}
    except Exception:
        return {}


def _meta_cache_save(cache):
    try:
        _meta_cache_path().parent.mkdir(parents=True, exist_ok=True)
        _meta_cache_path().write_text(json.dumps(cache), encoding='utf-8')
    except Exception:
        pass


def _meta_cache_get(container, cloud_at, cache=None):
    if not cloud_at:
        return None
    try:
        if cache is None:
            cache = _meta_cache_load()
        hit = cache.get(container)
        if hit and hit.get('cloudAt') == cloud_at:
            meta = dict(hit.get('meta') or {})
            if meta.get('preview'):
                f = DATA / 'previews' / (
                    hashlib.sha1(str(container).encode()).hexdigest()
                    + '.bin')
                if f.is_file() and cache_world_preview(
                        container, f.read_bytes()):
                    pass
                else:
                    meta['preview'] = False
            return meta
    except Exception:
        pass
    return None


def _meta_cache_put(container, cloud_at, meta, cache=None):
    """Stage one entry.  With a cache dict (choose_game) nothing hits
    disk here -- the caller saves once; without one, save immediately
    (old single-call behaviour).  Returns True if staged."""
    if not cloud_at or not meta.get('metaKnown'):
        return False
    try:
        if cache is None:
            cache = _meta_cache_load()
            keep = {k: v for k, v in meta.items()
                    if isinstance(v, (str, int, float, bool)) or v is None}
            cache[container] = {'cloudAt': cloud_at, 'meta': keep}
            _meta_cache_save(cache)
        else:
            keep = {k: v for k, v in meta.items()
                    if isinstance(v, (str, int, float, bool)) or v is None}
            cache[container] = {'cloudAt': cloud_at, 'meta': keep}
        return True
    except Exception:
        return False

LEVEL_META_MAX_BYTES = 16 * 1024 * 1024

def fetch_world_meta(storage, container):
    """Best-effort Worlds-list metadata for one container, from a single
    manifest read: total size, world_icon thumbnail, and the level.dat
    summary (mode/name/last played/cheats/achievements) so every row can
    show Survival/Creative/etc before download. Any failure leaves that
    field unknown -- never a failed sign-in, and the world stays
    selectable whatever its mode; the editor header re-shows the mode
    after download either way."""
    meta = {'preview': False, 'metaKnown': False}
    try:
        manifest, _response = storage.manifest(container)
    except Exception as e:
        log('World metadata unavailable (%s)' % type(e).__name__)
        return meta
    atoms = atoms_of(manifest)
    sizes = [a.get('size') for a in atoms]
    if sizes and all(isinstance(s, int) and s >= 0 for s in sizes):
        meta['sizeBytes'] = sum(sizes)
    try:
        atom = find_preview_atom(manifest)
        if atom:
            meta['preview'] = cache_world_preview(
                container, storage.download(atom['atom']))
    except Exception as e:
        log('World preview unavailable (%s)' % type(e).__name__)
    try:
        level = find_level_atom(manifest)
        size = level.get('size')
        if not isinstance(size, int) or size <= LEVEL_META_MAX_BYTES:
            summary = minecraft.world_summary(storage.download(level['atom']))
            meta.update(summary)
            meta['metaKnown'] = True
    except Exception:
        # Hash-unknown layout: content-scan the small atoms (level.dat
        # is a few KB; LevelDB tables are the big ones and are skipped
        # by size and by known db/ hash). Bounded, best-effort.
        try:
            summary, preview = scan_atoms_for_meta(storage, manifest)
            if preview and not meta.get('preview'):
                meta['preview'] = cache_world_preview(container, preview)
            if summary:
                meta.update(summary)
                meta['metaKnown'] = True
        except Exception as e:
            log('World level.dat metadata unavailable (%s)' % type(e).__name__)
    return meta

def scan_atoms_for_meta(storage, manifest):
    """List-stage content scan: download small, not-known-db atoms and
    identify level.dat / world_icon by content. Returns
    (summary_or_None, preview_bytes_or_None). Never raises for a single
    bad atom; downloads are capped in count and size."""
    candidates = []
    for atom in atoms_of(manifest):
        logical = logical_name_for_atom(atom['name'])
        if logical is not None and logical.startswith('db/'):
            continue
        if logical in ('level.dat_old', 'level.dat_new'):
            continue
        size = atom.get('size')
        if isinstance(size, int) and size > LEVEL_META_MAX_BYTES:
            continue
        candidates.append(atom)
    candidates.sort(key=lambda a: a.get('size') if isinstance(a.get('size'), int) else 0)
    level_candidates, preview = [], None
    for atom in candidates[:24]:
        try:
            data = storage.download(atom['atom'])
        except Exception:
            continue
        if len(data) > LEVEL_META_MAX_BYTES:
            continue
        kind = minecraft.classify_content(data)
        if kind == 'level.dat':
            root = minecraft.level_dat_root(data) or {}
            played = root.get('LastPlayed')
            level_candidates.append(
                (played.value if played is not None else -1, data))
        elif kind in ('world_icon.jpeg', 'world_icon.png') and preview is None:
            if len(data) <= PREVIEW_MAX_BYTES:
                preview = data
    summary = None
    if level_candidates:
        level_candidates.sort(key=lambda c: c[0], reverse=True)
        summary = minecraft.world_summary(level_candidates[0][1])
    return summary, preview

def fetch_world_preview(storage, container):
    """Download only the world_icon atom for the Worlds list thumbnail.
    Best-effort: any failure means no preview, never a failed sign-in."""
    try:
        manifest, _response = storage.manifest(container)
        atom = find_preview_atom(manifest)
        if atom:
            return cache_world_preview(container, storage.download(atom['atom']))
        _summary, preview = scan_atoms_for_meta(storage, manifest)
        return bool(preview) and cache_world_preview(container, preview)
    except Exception as e:
        log('World preview unavailable (%s)' % type(e).__name__)
        return False

def world_preview_url(container):
    return '/api/world-preview?container=' + quote(str(container), safe='')


# 1.0.34: read-only SETTINGS diagnostic. Skin research found no
# public evidence the cloud SETTINGS container holds skins (real skin
# packs are local com.mojang/skin_packs; a world carries behavior/
# resource packs only), and a world player-model resource pack is
# unproven -- no guessed player.entity.json is shipped. This decides
# what SETTINGS actually is on a real account, and nothing more:
# GETs only (list, manifest, atoms), no lock, no upload, no write.
# Bounded, and the report carries names/paths/sizes/types plus
# skin-related KEY names only -- every value is redacted, and no
# options or account value is ever printed.
SETTINGS_MAX_ATOMS = 128
SETTINGS_MAX_ATOM_BYTES = 2 * 1024 * 1024
SETTINGS_MAX_TOTAL_BYTES = 16 * 1024 * 1024
_SKIN_KEY = re.compile(r'skin|cape|persona|character|appearance', re.I)

def is_settings_container(name):
    """1.0.37: SETTINGS,savedgame is Minecraft's options.txt (live
    hash-proven, 1.0.36), NOT a world -- world containers are
    WORLD<id>,savedgame, so the exact base name decides. It must
    never go through Download & edit / download_world."""
    return str(name or '').split(',')[0].strip().lower() == 'settings'
_SAFE_KEY = re.compile(r'^[A-Za-z0-9_.:-]{1,80}$')

def _skin_keys(value, found=None, depth=0):
    found = set() if found is None else found
    if depth > 8:
        return found
    if isinstance(value, dict):
        for key, item in value.items():
            if _SAFE_KEY.match(str(key)) and _SKIN_KEY.search(str(key)):
                found.add(str(key))
            _skin_keys(item, found, depth + 1)
    elif isinstance(value, list):
        for item in value[:200]:
            _skin_keys(item, found, depth + 1)
    return found

def _diagnostic_type(data):
    """(magic/type label, skin-related key names). Labels only, never
    content bytes, so a text options file cannot leak its values."""
    if not data:
        return 'empty', []
    for magic, label in ((b'\x89PNG\r\n\x1a\n', 'PNG'), (b'\xff\xd8\xff', 'JPEG'),
                         (b'PK\x03\x04', 'zip'), (b'OggS', 'Ogg'),
                         (b'\x1f\x8b', 'gzip')):
        if data.startswith(magic):
            return label, []
    try:
        text = data.decode('utf-8')
    except UnicodeDecodeError:
        return 'binary (unknown magic)', []
    if sum(c.isprintable() or c in '\r\n\t' for c in text) < len(text) * 0.95:
        return 'binary (unknown magic)', []
    if text.lstrip()[:1] in ('{', '['):
        try:
            return 'JSON', sorted(_skin_keys(json.loads(text)))[:50]
        except Exception:
            pass
    keys = set()
    for line in text.splitlines():
        m = re.match(r'\s*([A-Za-z0-9_.:-]{1,80})\s*[:=]', line)
        if m and _SKIN_KEY.search(m.group(1)):
            keys.add(m.group(1))
    return 'text', sorted(keys)[:50]

def settings_diagnostic(storage=None):
    if storage is None:
        require_connection()
        storage = SESSION['storage']
    containers, _pages = storage.list_containers()
    names = [str(c.get('fileName') or '') for c in containers]
    hits = [n for n in names if 'settings' in n.lower()][:4]
    # 1.0.37: version first. Professor got the pre-1.0.36 line back
    # ('size not in manifest, not downloaded') from a build that
    # should have been 1.0.36, and the unversioned report could not
    # say which engine wrote it -- 1.0.36's code cannot skip a sole
    # unsized atom (total starts 0, only a known oversize is capped).
    lines = ['Wockcraft %s SETTINGS diagnostic (read-only: no lock, no '
             'upload, no write; all values redacted)' % VERSION]
    if not hits:
        lines += ['No container with SETTINGS in its file name.',
                  'Containers (%d): %s' % (len(names), ', '.join(names[:64]))]
        return {'report': '\n'.join(lines)}
    total = 0
    for name in hits:
        lines.append('Container: ' + name)
        manifest, _response = storage.manifest(name)
        atoms = atoms_of(manifest)
        lines.append('Atoms: %d%s' % (len(atoms), ' (first %d shown)'
                     % SETTINGS_MAX_ATOMS if len(atoms) > SETTINGS_MAX_ATOMS else ''))
        for atom in atoms[:SETTINGS_MAX_ATOMS]:
            size = atom.get('size')
            head = '- %s · %s' % (atom['name'],
                                  '%d bytes' % size if isinstance(size, int)
                                  else 'size not in manifest')
            # 1.0.36: live manifests carry NO size (Professor's SETTINGS:
            # one atom, size absent), so unknown size must not refuse the
            # download -- that made the diagnostic decide nothing. Only a
            # KNOWN oversize is skipped; the broker returns whole atoms
            # (no streaming), so the cap bounds what is analysed, and an
            # oversize download is reported truncated, never hidden.
            if (isinstance(size, int) and (size > SETTINGS_MAX_ATOM_BYTES
                    or total + size > SETTINGS_MAX_TOTAL_BYTES)) \
                    or total >= SETTINGS_MAX_TOTAL_BYTES:
                lines.append(head + ' · not downloaded (diagnostic cap)')
                continue
            try:
                data = storage.download(atom['atom'])
            except Exception as e:
                lines.append(head + ' · download failed: ' + plain_error(e)[:200])
                continue
            total += len(data)
            sample = data[:SETTINGS_MAX_ATOM_BYTES]
            unwrapped = minecraft.unwrap_xbox_atom(sample)
            logical, payload = unwrapped if unwrapped else (None, sample)
            if logical is None:
                logical = logical_name_for_atom(atom['name'])
                if logical == atom['name']:
                    logical = None
            kind, keys = _diagnostic_type(payload)
            lines.append('%s · downloaded %d bytes%s · logical path: %s · '
                         'type: %s%s' % (head, len(data),
                             ' (first %d analysed, diagnostic cap)'
                             % len(sample) if len(data) > len(sample) else '',
                             logical or '(no Xbox atom wrapper)', kind,
                             ' · skin-related keys (values redacted): '
                             + ', '.join(keys) if keys else ''))
    lines.append('Skins are not claimed: this report only shows what '
                 'SETTINGS contains.')
    return {'report': '\n'.join(lines)}

def sign_in():
    # 1.0.54: Minecraft is TitleId 1828326430 -- the profile check
    # must not show the rest of the account's games. One confident
    # match (TitleId, SCID suffix, or Microsoft.Minecraft PFN; name
    # alone never decides, TitleHub omits identifiers) auto-selects
    # and goes straight to worlds. The full list is only a labelled
    # fallback for no match / ambiguous candidates / a failed load.
    if os.name != 'nt':
        raise ToolError('xbox_windows_required')
    close_session()
    STATE.update(stage='signin', identity=None, games=[], worlds=[],
                 selected=None, backup=None, changes=[], error=None,
                 pendingSend=None, pendingKind=None)
    SESSION['pending_kind'] = None
    SESSION.update(manifest=None, etag=None, container=None, level_atom=None,
                   atom_names={}, embedded=False, unknown_atoms=[],
                   edited=None, files=None, folder=None, sent=False,
                   previews={}, games=[])
    broker = broker_for()
    try:
        set_progress('Checking Xbox account…')
        found, titles_seen = discovery.discover_with_diagnostics(broker)
        identity = {'gamertag': broker.state.get('gamertag', ''),
                    'xuid': broker.state['xuid']}
        log('Title history: ' + discovery.diagnostics_detail(titles_seen, limit=30))
    finally:
        broker.close()
    finish_progress()
    # Targets stay server-side; the page gets name/icon/flags only.
    SESSION['games'] = found
    SESSION['identity'] = identity
    games = [{'index': i, 'id': g['id'], 'name': g['name'],
              'icon': g.get('icon'), 'minecraft': bool(g.get('minecraft')),
              'ready': bool(g.get('ready'))} for i, g in enumerate(found)]
    index, reason = discovery.auto_select(found)
    if index is not None:
        try:
            worlds = choose_game(index)
        except Exception as e:
            reason = ('Minecraft matched, but its worlds did not load '
                      '(%s). Choose the Minecraft entry to try again.'
                      % plain_error(e))
        else:
            log('Auto-selected Minecraft: ' + reason)
            STATE.update(identity=identity, games=[], error=None)
            return {'games': [], 'worlds': worlds, 'autoSelected': True,
                    'reason': reason}
    log('Game picker fallback: ' + reason)
    STATE.update(stage='choose-game', identity=identity, games=games,
                 error=None)
    return {'games': games, 'worlds': None, 'autoSelected': False,
            'reason': reason}

def choose_game(index):
    """Guard the chosen entry, then list its cloud worlds."""
    games = SESSION.get('games') or []
    try:
        game = games[int(index)]
    except (TypeError, ValueError, IndexError):
        raise ToolError('Choose a game from the list first.')
    if not game.get('minecraft') or not game.get('ready'):
        raise cloud_errors.CodedError(
            'xbox_game_missing',
            '%s is not Minecraft. Choose the Minecraft entry.' % game.get('name', 'That title'))
    target = require_minecraft(game['target'])
    broker = broker_for(target)
    try:
        # locks.json beside downloads/transfers (Wockstar: root/locks.json):
        # the lock id a send may still hold, per account and game.
        storage = Storage(Transport(broker), native_bridge.NativeIdentity(broker), target,
                          lock_file=DATA / 'xbox-cloud' / 'locks.json')
        containers, _pages = storage.list_containers()
    except Exception:
        broker.close(); raise
    SESSION.update(broker=broker, storage=storage, target=target)
    worlds = [{'container': c.get('fileName'),
               'displayName': c.get('displayName') or c.get('fileName'),
               'cloudAt': c.get('clientFileTime'),
               # Container-level size if the index carries one; the
               # manifest atom total below overrides it when readable.
               'sizeBytes': next((c[k] for k in
                   ('size', 'totalSize', 'sizeBytes', 'fileSize')
                   if isinstance(c.get(k), int)), None)}
              for c in containers]
    worlds.sort(key=lambda w: w.get('cloudAt') or '', reverse=True)
    total = len(worlds)
    meta_cache = _meta_cache_load()  # 1.0.55: once for the whole list
    meta_dirty = False
    for i, world in enumerate(worlds):
        # Mode/name/last-played/cheats/achievements/size/thumbnail per
        # row, best-effort. No mode filter: Survival, Creative,
        # Adventure, Hardcore -- every world is selectable for editing.
        set_progress('Loading worlds… %d of %d' % (i + 1, total),
                     int(100 * (i + 1) / total) if total else 100)
        if is_settings_container(world['container']):
            # 1.0.37: not a world -- no level.dat meta fetch, and the
            # UI row offers the read-only diagnostic, never edit.
            world.update(settings=True, previewUrl=None)
            continue
        meta = _meta_cache_get(world['container'], world.get('cloudAt'),
                               meta_cache)
        if meta is None:
            meta = fetch_world_meta(storage, world['container'])
            if _meta_cache_put(world['container'], world.get('cloudAt'),
                               meta, meta_cache):
                meta_dirty = True
        if meta.get('sizeBytes') is None:
            meta.pop('sizeBytes', None)
        world.update(meta)
        world['previewUrl'] = world_preview_url(world['container']) if world.get('preview') else None
    if meta_dirty:
        _meta_cache_save(meta_cache)  # 1.0.55: one write for the list
    finish_progress()
    STATE.update(stage='download', worlds=worlds, error=None)
    return worlds

def find_level_atom(manifest, raw_files=None):
    """The level.dat atom: literal name, EMBEDDED_<sha1('level.dat')>,
    or -- when the downloaded bytes are in hand -- the atom whose
    content is a Bedrock level.dat (newest LastPlayed wins over a
    level.dat_old lookalike). Fail-safe stop otherwise; never guess."""
    atoms = atoms_of(manifest)
    names = [a['name'] for a in atoms]
    exact = [n for n in names if n == 'level.dat' or n.endswith('/level.dat')
             or n == embedded_atom_name('level.dat')]
    if len(exact) == 1:
        return next(a for a in atoms if a['name'] == exact[0])
    if raw_files:
        files, atom_names, _emb, _unk = decode_atom_files(raw_files)
        if 'level.dat' in files and atom_names.get('level.dat') in names:
            return next(a for a in atoms if a['name'] == atom_names['level.dat'])
    raise ToolError('This world layout is not recognised (level.dat atoms: %s). '
                    'Nothing was uploaded.' % (', '.join(names[:12]) or 'none'))

def save_level_diagnostic(data):
    """Save the raw level.dat atom bytes for diagnosis (1.0.17): the
    file goes next to wockcraft.log (DATA/diagnostics/), so the user
    can send it to us when the parser refuses their world. Returns
    the path as a string, or None if the save itself failed."""
    try:
        folder = DATA / 'diagnostics'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / ('level-%s.bin' % stamp())
        path.write_bytes(bytes(data))
        log('level.dat diagnostic copy saved: %s (%d bytes)' % (path, len(data)))
        return str(path)
    except Exception:
        return None


def level_diagnostic_bytes():
    """Raw level.dat bytes for the diagnostic download: the downloaded
    world, or the raw atom stashed when its parse failed."""
    if SESSION.get('level_data'):
        return SESSION['level_data']
    if SESSION.get('level_data_raw'):
        return SESSION['level_data_raw']
    files = SESSION.get('files') or {}
    return files.get('level.dat')


def _store_downloaded_world(container_name, files, folder, manifest, record,
                            level, atom_names, embedded, unknown,
                            level_data, summary):
    """Adopt a freshly downloaded world, clearing EVERY stale edit
    from the previous world first (1.0.26: pending/import/seeded/
    edited/diagnostic/previews), with a unique downloadId so the UI
    re-prefills and clears its queues even for a re-download."""
    clear_pending_send()
    SESSION.update(pending_files=None, import_files=None,
                   pending_seeded=None, edited=None, level_data_raw=None,
                   import_queue={}, previews={})
    STATE['levelDiagnostic'] = None
    summary = dict(summary)
    summary['downloadId'] = uuid.uuid4().hex
    SESSION.update(files=files, folder=folder, manifest=manifest,
                   etag=record.get('etag'), container=container_name,
                   container_record=record['container'], level_atom=level,
                   atom_names=atom_names, embedded=embedded,
                   unknown_atoms=unknown,
                   edited=None, level_data=level_data, sent=False)
    STATE.update(stage='edit', selected={'container': container_name, **summary},
                 backup=str(folder), changes=[], error=None)
    return STATE['selected']


def download_world(container_name):
    # Wockstar Controller.download: verified backup of the CHOSEN
    # container only (backup.backup) + editable workspace, under
    # DATA/xbox-cloud/downloads/<stamp>; the chosen world is edited from
    # the workspace copy, the raw backup is never touched. 1.0.14: the
    # backup used to cover EVERY world on the account, so one broken
    # atom in an unrelated world -- or just a big library -- made this
    # world's download fail (or sit silent for minutes). Only the
    # chosen world is backed up now; other worlds can neither block
    # nor slow it.
    if is_settings_container(container_name):
        raise ToolError('SETTINGS is not a world -- it is Minecraft\'s '
                        'options.txt. Use Download SETTINGS diagnostic '
                        'on the Download page instead. Nothing was '
                        'downloaded or uploaded.')
    require_connection()
    storage = SESSION['storage']
    # 1.0.51: re-downloading the world already open, with the cloud
    # manifest + etag unchanged, reuses the local copy instead of
    # downloading every atom again.
    if (SESSION.get('container') == container_name
            and SESSION.get('files') and SESSION.get('manifest')
            and not SESSION.get('pending_files')
            and not SESSION.get('edited')):
        try:
            current, response = storage.manifest(container_name)
            if (canonical(current) == canonical(SESSION['manifest'])
                    and (not SESSION.get('etag')
                         or response.headers.get('etag') == SESSION['etag'])):
                finish_progress('Already downloaded — cloud copy unchanged')
                return STATE['selected']
        except Exception:
            pass  # fall through to a real download
    folder = DATA / 'xbox-cloud' / 'downloads' / stamp()
    folder.parent.mkdir(parents=True, exist_ok=True)
    set_progress('Downloading world…')
    # 1.0.38: real x/y count (see backup.backup: downloads serialise
    # on the broker's one pipe, so the fix is visibility + the bounded
    # per-request wait, not fake parallelism).
    b = cloud_backup.backup(
        storage, folder, only=[container_name],
        reuse_from=(SESSION.get('folder')
                    if SESSION.get('container') == container_name
                    else None),
        progress=lambda done, total: set_progress(
            'Downloading world… %d of %d files' % (done, total),
            int(100 * done / total) if total else 100))
    set_progress('Reading world files…')
    w = workspaces.create(folder)
    record = cloud_backup.select_container(b, container_name)
    manifest = json.loads(safe_file(folder, record['manifest_path']).read_text(encoding='utf-8'))
    files_entry = next((c['files'] for c in w['containers'] if c['name'] == container_name), None)
    if files_entry is None:
        raise ToolError('Downloaded world is missing from its backup; nothing was uploaded.')
    raw_files = {f['name']: safe_file(folder, f['path']).read_bytes() for f in files_entry}
    # EMBEDDED_<sha1> atoms decode to logical paths (level.dat, db/...);
    # unknown atoms stay opaque and round-trip byte-for-byte.
    set_progress('Reading level.dat…')
    files, atom_names, embedded, unknown = decode_atom_files(raw_files)
    level = find_level_atom(manifest, raw_files)
    if 'level.dat' not in files:
        raise ToolError('This world layout is not recognised. Nothing was uploaded.')
    level_data = files['level.dat']
    try:
        summary = minecraft.world_summary(level_data)
    except Exception:
        # 1.0.17: keep the raw atom so the user can send it to us --
        # stash it in the session, save a diagnostic copy next to
        # wockcraft.log, and record both on STATE before re-raising
        # the (now diagnostic-rich) parse error.
        diag_path = save_level_diagnostic(level_data)
        SESSION['level_data_raw'] = level_data
        STATE['levelDiagnostic'] = {
            'file': diag_path, 'size': len(level_data),
            'diagnostic': minecraft.diagnostic_text(level_data)}
        raise
    summary['sizeBytes'] = sum(len(v) for v in files.values())
    set_progress('Reading player…')
    summary = _merge_leveldb_player(summary, files)
    summary['packReport'] = _downloaded_pack_report(files, manifest, unknown)
    log(summary['packReport']['text'])
    _store_downloaded_world(container_name, files, folder, manifest,
                            record, level, atom_names, embedded, unknown,
                            level_data, summary)
    for fname, fdata in files.items():   # after store: it clears previews
        if fname.replace('\\', '/').lower().rsplit('/', 1)[-1] in PREVIEW_NAMES:
            if cache_world_preview(container_name, fdata):
                STATE['selected']['preview'] = True
                STATE['selected']['previewUrl'] = world_preview_url(container_name)
            break
    finish_progress('Download complete')
    return STATE['selected']

# 1.0.47: delete a world from Xbox cloud, experimentally. No public
# prior art proves raw Connected Storage savedgames DELETE (XBsync /
# mc-xbox-dl read-only, Save Garage has no delete, Microsoft's REST
# docs only Title Storage blob DELETE with If-Match; the GDK deletes
# through its locked provider, a different route), so this is the
# symmetric DELETE /savedgames/<name> with the re-read etag and it may
# simply be refused. Cloud-only even when it works: the console's
# local copy may re-upload the world or raise a sync conflict on the
# next Minecraft launch -- unknown. The UI says all of that, a full
# verified backup is mandatory before any delete attempt, and that
# backup restores as a NEW world (restore_preview as_new), never by
# overwriting another one.
DELETED_MARKER = 'deleted-world.json'

def _deleted_marker(folder):
    """The deleted-world marker in a backup folder, or None. Written
    right after the verified backup, BEFORE the delete attempt, so a
    crash mid-delete can never leave an unmarked backup; it names the
    exact container, and backup.verify tolerates the extra file (its
    inventory is backup.json's own). A refused delete keeps the same
    backup, restorable as a new world just the same."""
    try:
        marker = json.loads((Path(folder) / DELETED_MARKER)
                            .read_text(encoding='utf-8'))
    except Exception:
        return None
    if isinstance(marker, dict) and marker.get('deletedWorldBackup') is True \
            and marker.get('container'):
        return marker
    return None

def delete_world(container_name, confirmed):
    """Delete one cloud world.  1.0.51: NO automatic backup
    (Professor's call) -- the confirm says plainly it cannot be
    undone.  Backups already on disk from older versions still
    restore as a new world.  Order: SETTINGS/unconfirmed refused
    before any storage call; exact container re-listed; lock;
    manifest/etag read under the lock; DELETE with If-Match;
    container list re-read while still locked; lock released."""
    name = str(container_name or '')
    if is_settings_container(name):
        raise ToolError('SETTINGS is not a world -- it is Minecraft\'s '
                        'options.txt, and Wockcraft will not delete it. '
                        'Nothing was deleted.')
    if confirmed is not True:
        raise ToolError('Confirm the delete first. Nothing was deleted.')
    if not name:
        raise ToolError('Choose a world to delete first. Nothing was deleted.')
    require_connection()
    storage = SESSION['storage']
    set_progress('Checking cloud…')
    containers, _pages = storage.list_containers()
    container = next((c for c in containers if c.get('fileName') == name), None)
    if container is None:
        raise ToolError('That world is not in the Xbox cloud list anymore, '
                        'so nothing was deleted. Load your worlds again.')
    display = str(container.get('displayName') or name.split(',')[0])
    locked = delete_attempted = False
    try:
        set_progress('Deleting cloud world…')
        _take_lock(storage); locked = True
        current, response = storage.manifest(name)
        etag = response.headers.get('etag')
        if not etag:
            raise ToolError('The server returned no version for that '
                            'world, so the delete was refused and '
                            'nothing was deleted.')
        delete_attempted = True
        storage.delete(container, etag)
        set_progress('Checking the cloud list…')
        try:
            latest, _pages = storage.list_containers()
        except Exception as e:
            raise ToolError('Xbox accepted the delete, but the cloud list '
                            'could not be checked afterwards (%s), so '
                            'Wockcraft cannot say the world is gone. Load '
                            'your worlds again to see.' % plain_error(e)) from e
        if any(c.get('fileName') == name for c in latest):
            raise ToolError('Xbox accepted the delete, but that world is '
                            'still in the cloud list, so Wockcraft cannot '
                            'say it is deleted.')
    finally:
        if locked or getattr(storage, 'lock_ext', None):
            try: storage.release_lock(uploaded=delete_attempted)
            except Exception: pass
    STATE['worlds'] = [w for w in (STATE.get('worlds') or [])
                       if w.get('container') != name]
    (SESSION.get('previews') or {}).pop(name, None)
    selected = STATE.get('selected') or {}
    if SESSION.get('container') == name or selected.get('container') == name:
        clear_pending_send()
        SESSION.update(manifest=None, etag=None, container=None,
                       container_record=None, level_atom=None, atom_names={},
                       embedded=False, unknown_atoms=[], edited=None,
                       files=None, folder=None, sent=False,
                       pending_files=None, import_files=None,
                       pending_seeded=None, level_data=None,
                       level_data_raw=None, import_queue={})
        STATE.update(selected=None, backup=None, changes=[],
                      levelDiagnostic=None)
    STATE.update(stage='download', error=None)
    finish_progress('Cloud world deleted')
    log('Deleted cloud world %s ("%s"). No automatic backup was made; '
        'cloud only: a console copy may bring it back.' % (name, display))
    return {'worlds': STATE['worlds'], 'backup': None,
            'deleted': name, 'displayName': display,
            'note': 'Deleted from Xbox cloud only. No automatic backup '
                    'was made, so Wockcraft cannot undo this; the copy '
                    'on your console may bring this world back when '
                    'Minecraft syncs again.'}

def _merge_leveldb_player(summary, files):
    """1.0.42: real LevelDB ~local_player into the download summary.
    No DLL / no player / unreadable db says so plainly; a fake or
    level.dat-invented player is never substituted."""
    summary = dict(summary)
    players = []
    try:
        found = leveldb_player.read_players(files)   # 1.0.45: all players
        players = [{k: v for k, v in q.items() if k != 'tags'}
                   for q in found['players']]
        player = next((q for q in players if q.get('local')), None) \
            or next((q for q in players if q.get('available')), None) \
            or {'available': False, 'source': 'leveldb',
                'detail': 'No player in this world\'s LevelDB (a world '
                          'never opened in Minecraft looks like this).'}
        player = dict(player, keys=found['keys'])
    except Exception as e:   # no DLL / corruption: exact detail, download lives
        player = {'available': False, 'source': 'leveldb',
                  'detail': plain_error(e)}
    summary['leveldbPlayers'] = players
    summary['leveldbPlayer'] = {k: player.get(k) for k in
                                ('available', 'source', 'detail', 'keys',
                                 'armor', 'offhand', 'enderChestInventory')
                                if k in player}
    summary['leveldb'] = leveldb_player.availability()
    if player.get('available'):
        summary['inventory'] = player['inventory']
        current = dict(summary.get('current') or {})
        current['player'] = player.get('player') or {}
        if (player.get('player') or {}).get('abilities'):
            current['abilities'] = player['player']['abilities']
        summary['current'] = current
    elif not (summary.get('inventory') or {}).get('available'):
        detail = player.get('detail') or 'Player data unavailable.'
        summary['inventory'] = {'available': False, 'occupied': None,
                                'free': None, 'items': [], 'detail': detail}
    return summary

PLAYER_EDIT_KEYS = ("player_stats", "inventory_items", "inventory_preset",
                    "armor_material", "gear_enchants", "abilities",
                    "xp_level", "full_health", "full_hunger",
                    "ender_chest", "teleport", "built_item",
                    "force_cheats")

def _expand_preset_package(options):
    """minecraft.PRESET_PACKAGES expanded BEFORE the player split, so
    a package's inventory/XP/abilities reach LevelDB, not level.dat.
    Same merge rule as minecraft.apply_quick_options."""
    options = dict(options or {})
    if not options.get("preset_package"):
        return options, None
    pkg = minecraft.PRESET_PACKAGES.get(options["preset_package"])
    if pkg is None:
        raise ToolError("Unknown preset package: "
                        + str(options["preset_package"]))
    merged = {k: dict(v) if isinstance(v, dict) else v
              for k, v in pkg["options"].items()}
    for k, v in options.items():
        if k == "preset_package":
            continue
        merged[k] = ({**merged[k], **v} if isinstance(v, dict)
                     and isinstance(merged.get(k), dict) else v)
    return merged, ("Preset package: " + pkg["label"]
                    + (" [experimental]" if pkg.get("experimental") else ""))

def _requested_speed(player_edits):
    """1.0.60: speed the user actually asked for, from any speed
    control in this edit (movement attribute, walk speed, preset
    stats). None when no speed control was touched."""
    vals = []
    stats = player_edits.get('player_stats') or {}
    attrs = stats.get('attributes') or {}
    if attrs.get('movement_speed') is not None:
        vals.append(float(attrs['movement_speed']))
    if stats.get('max_stats'):
        vals.append(0.2)
    abilities = player_edits.get('abilities') or {}
    if abilities.get('walkSpeed') is not None:
        vals.append(float(abilities['walkSpeed']))
    return max(vals) if vals else None

def preview_edit(options):
    if not SESSION.get('level_data'):
        raise ToolError('Download a world first.')
    options, package_label = _expand_preset_package(options)
    player_key = options.pop("player_key", None)   # 1.0.45: chosen player
    player_edits = {}
    _force_cheats = bool(options.get("force_cheats"))
    for key in PLAYER_EDIT_KEYS:
        value = options.pop(key, None)
        if value not in (None, False, '', {}, []):
            player_edits[key] = value
    if _force_cheats:
        # Force Cheats edits level.dat AND player permissions.
        options["force_cheats"] = True
    # A pending pack/import is the base (never overwritten); a pending
    # level.dat-only edit recompiles from the downloaded world.
    chained = bool(SESSION.get('pending_kind') == 'files'
                   and SESSION.get('pending_files'))
    if chained:
        base, import_world, _c = _attach_base()
    else:
        base, import_world = SESSION.get('files'), False
    if base and options.get("gamemode") in ("survival", "creative",
                                             "adventure"):
        # 1.0.60: level.dat GameType alone does not change an existing
        # player's mode -- they load PlayerGameMode from LevelDB, so a
        # World-tab gamemode edit looked like it did nothing in game.
        # Write both; the level.dat half stays in options.
        ps = dict(player_edits.get("player_stats") or {})
        ps.setdefault("gamemode", options["gamemode"])
        player_edits["player_stats"] = ps
    source = base['level.dat'] if base else SESSION['level_data']
    try:
        edited, changes = minecraft.apply_quick_options(source, options)
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    if package_label:
        changes = [package_label] + changes
    if player_edits:
        if not base:
            raise ToolError('Download a world first. Nothing was changed.')
        set_progress('Editing player…')
        try:
            result = leveldb_player.apply_player_edits(
                dict(base, **{'level.dat': edited}), player_edits,
                backup_confirmed=True,  # 1.0.51: no automatic backup
                player_key=player_key)
        except minecraft.MinecraftError as e:
            gamemode_only = (set(player_edits) == {"player_stats"}
                             and set(player_edits["player_stats"])
                             == {"gamemode"})
            if set(player_edits) != {"force_cheats"} and not gamemode_only:
                raise ToolError(str(e))
            # World half still lands; say plainly the player half did not.
            changes = changes + [
                "%s (player) skipped: %s" % (
                    "Gamemode" if gamemode_only else "Force Cheats", e)]
            result = None
        if result is not None:
            changes = changes + result['changes']
            speed_req = _requested_speed(player_edits)
            if speed_req is not None:
                # 1.0.60: saved movement/walk speed is reset by the
                # game on load; attach the live Speed effect in the
                # same pending send (or remove it at normal speed).
                try:
                    speed_files, speed_changes = \
                        powers1049.ensure_speed(result['files'],
                                                speed_req)
                except minecraft.MinecraftError as e:
                    raise ToolError(str(e))
                result = dict(result, files=speed_files,
                              changed=True)
                changes = changes + speed_changes
            if result['changed'] or chained:
                # db/ delta (changed + new + deleted) only fits the files
                # path; omission there is deletion, as proven.
                SESSION['pending_files'] = result['files']
                SESSION['edited'] = edited
                set_pending_send('files', 'World + player edit',
                                 import_world=import_world,
                                 new_world=bool(SESSION.get('pending_new')) if chained else False,
                                 duplicate=bool(SESSION.get('pending_duplicate')) if chained else False)
                STATE.update(stage='send', changes=changes)
                return changes
    if chained:
        SESSION['pending_files'] = dict(base, **{'level.dat': edited})
        SESSION['edited'] = edited
        set_pending_send('files', 'World edit', import_world=import_world,
                         new_world=bool(SESSION.get('pending_new')),
                         duplicate=bool(SESSION.get('pending_duplicate')))
        STATE.update(stage='send', changes=changes)
        return changes
    SESSION['edited'] = edited
    set_pending_send('edit', 'World edit')
    STATE.update(stage='send', changes=changes)
    return changes

def _adopt_after(journal):
    # Wockstar Controller.adopt: the verified read-back backup becomes
    # the download (downloads/<stamp> + sent.json), so the next send is
    # not refused as cloud-changed by our own send.
    after = journal.get('after')
    if not after or not SESSION.get('folder'):
        return False
    folder = DATA / 'xbox-cloud' / 'downloads' / stamp()
    workspaces.copy_workspace(Path(after), folder)
    (folder / 'sent.json').write_text(json.dumps(
        {'restore': False, 'from': SESSION['folder'].name}), 'utf-8')
    w, b = workspaces.load(folder)
    record = cloud_backup.select_container(b, SESSION['container'])
    manifest = json.loads(safe_file(folder, record['manifest_path']).read_text(encoding='utf-8'))
    files_entry = next((c['files'] for c in w['containers'] if c['name'] == SESSION['container']), None)
    if files_entry is None:
        raise ToolError('Downloaded world is missing from its backup; nothing was uploaded.')
    raw_files = {f['name']: safe_file(folder, f['path']).read_bytes() for f in files_entry}
    files, atom_names, embedded, unknown = decode_atom_files(raw_files)
    level = find_level_atom(manifest, raw_files)
    SESSION.update(folder=folder, files=files, manifest=manifest,
                   etag=record.get('etag'), container_record=record['container'],
                   level_atom=level, level_data=files['level.dat'],
                   atom_names=atom_names, embedded=embedded,
                   unknown_atoms=unknown,
                   edited=None, sent=True)
    STATE.update(backup=str(folder))
    return True

def send_back(confirmed):
    # Wockstar Controller.upload: write edits into the workspace, then
    # uploads.prepare/execute (journal, fresh before-backup under lock,
    # cloud-unchanged + etag checks, atom upload/commit, index update,
    # read-back of every atom, after-backup, lock release).
    if confirmed is not True:
        raise ToolError('xbox_confirm_needed')
    require_connection()
    if not SESSION.get('edited') or not SESSION.get('folder'):
        raise ToolError('xbox_sent_already' if SESSION.get('sent') else 'xbox_no_changes')
    folder = SESSION['folder']
    w, _b = workspaces.load(folder)
    entry = next((c for c in w['containers'] if c['name'] == SESSION['container']), None)
    if entry is None:
        raise ToolError('Downloaded world is missing from its backup; nothing was uploaded.')
    level_file = next((f for f in entry['files'] if f['name'] == SESSION['level_atom']['name']), None)
    if level_file is None:
        raise ToolError('level.dat is missing from the downloaded world; nothing was uploaded.')
    _dest = safe_file(folder, level_file['path'])
    _tmp = _dest.with_suffix(_dest.suffix + '.tmp')
    _tmp.write_bytes(SESSION['edited']); _tmp.replace(_dest)
    directory = DATA / 'xbox-cloud' / 'transfers' / uuid.uuid4().hex
    directory.parent.mkdir(parents=True, exist_ok=True)
    set_progress('Preparing send…')
    uploads.prepare(folder, [SESSION['container']], 'edited', directory)
    set_progress('Sending to Xbox…')
    # execute gives a leftover lock back itself; wait= is the same
    # counting-down lock wait the other paths use
    journal = uploads.execute(SESSION['storage'], directory, directory / 'after-upload',
                              wait=_lock_wait)
    if not journal.get('cloud_verified'):
        raise ToolError('xbox_readback_failed')
    set_progress('Checking the cloud copy…')
    try:
        _adopt_after(journal)
    except Exception as e:
        log('Send verified; download not refreshed (%s). Download again before sending more.' % e)
        SESSION['edited'] = None
    STATE.update(stage='done', error=None)
    finish_progress('Sent and checked')
    return {'verified': True, 'backup': None}  # 1.0.51: none made

def export_world():
    files = SESSION.get('files')
    if not files:
        raise ToolError('Download a world first, then export it.')
    return minecraft.build_mcworld(
        files, require_db=not any(EMBEDDED_RE.match(n) for n in files))

def preview_import(data_b64):
    try:
        raw = base64.b64decode(data_b64 or '', validate=True)
    except Exception:
        raise ToolError('Import file could not be read. Nothing was uploaded.')
    if len(raw) > 200 * 1024 * 1024:
        raise ToolError('Import file is over 200 MB. Nothing was uploaded.')
    files = minecraft.read_mcworld(raw)
    SESSION['import_files'] = files
    SESSION['pending_files'] = files
    set_pending_send('files', 'Imported world', import_world=True)
    summary = minecraft.world_summary(files['level.dat'])
    replacing = bool(SESSION.get('container') and SESSION.get('manifest'))
    return {'files': len(files), 'bytes': sum(len(v) for v in files.values()),
            'target': ('replaces the downloaded world (backup already made)'
                       if replacing else 'sent as a new world on Xbox'),
            **summary}

# 1.0.33: how many atoms may be in flight at once. Connected Storage
# calls still serialise on the broker's one pipe (native_bridge locks
# each exchange), but the direct blob uploads between them overlap
# instead of queueing behind every other file.
IMPORT_WORKERS = 6

def _upload_import_atoms(storage, encoded, baseline=None, manifest=None):
    """Upload only new/changed atoms; returns (intended, changed names).

    1.0.33, the gun-addon hang: this uploaded EVERY atom every time,
    one at a time, then _verify_imported downloaded every atom back.
    A standalone world import felt fast because a world is a handful
    of atoms (level.dat, a few db/ files, icon) and there is nothing
    else in the container. A gun addon is hundreds of small pack
    files, each costing GetBlobUri + blob PUT + commit + read-back,
    AND the old code re-uploaded and re-read the whole downloaded
    world underneath it, with no count shown -- "Sending to Xbox..."
    forever, indistinguishable from a hang.

    An atom is reused only on proof, never a guess: it must be in the
    downloaded manifest (checked unchanged under the lock by the
    caller), its manifest size (when carried) must match, and the
    bytes about to be sent must be byte-for-byte the bytes that were
    downloaded under that same atom name. Then the intended manifest
    keeps the existing cloud reference, exactly like uploads.prepare
    skipping unchanged files on the world-edit path. Everything else
    -- new pack files, changed pack JSON, anything unproven -- is
    uploaded fresh, up to IMPORT_WORKERS at a time, with the real
    x/y file count in the progress label."""
    existing = {}
    if baseline and manifest:
        for a in atoms_of(manifest):
            name = a['name']
            if (name in encoded and baseline.get(name) == encoded[name]
                    and a.get('size', len(encoded[name])) == len(encoded[name])):
                existing[name] = a
    todo = [n for n in sorted(encoded) if n not in existing]
    total = len(todo)
    done = [0]
    counter = threading.Lock()
    def report():
        set_progress('Sending to Xbox… %d of %d files' % (done[0], total),
                     int(100 * done[0] / total) if total else 100)
    report()
    def one(fname):
        new_atom = str(uuid.uuid4()).upper() + ',binary'
        storage.upload_atom(new_atom.split(',')[0], encoded[fname],
                            lambda *a, **k: None)
        with counter:
            done[0] += 1
            report()
        return fname, {'name': fname, 'atom': new_atom,
                       'size': len(encoded[fname])}
    fresh = {}
    if todo:
        with ThreadPoolExecutor(max_workers=min(IMPORT_WORKERS, total)) as pool:
            futures = [pool.submit(one, n) for n in todo]
            try:
                for fut in as_completed(futures):
                    fname, atom = fut.result()
                    fresh[fname] = atom
            except BaseException:
                for fut in futures:
                    fut.cancel()
                raise
    atoms = []
    for fname in sorted(encoded):
        if fname in existing:
            atoms.append({'name': fname, 'atom': existing[fname]['atom'],
                          'size': len(encoded[fname])})
        else:
            atoms.append(fresh[fname])
    return {'atoms': atoms}, set(todo)


def _verify_imported(storage, name, encoded, intended, changed=None):
    """Read the container back; check new/changed atoms byte-for-byte.

    1.0.33: reused atoms are not downloaded again. Their proof is the
    reference fingerprint: the returned manifest must carry exactly
    the intended references, and a reused reference is the one the
    downloaded, lock-checked manifest already had for bytes identical
    to the download. changed=None (a new container) verifies all."""
    returned, response = storage.manifest(name)
    if reference_fingerprint(returned) != reference_fingerprint(intended):
        raise ToolError('Cloud verification failed after import.')
    atoms = [a for a in atoms_of(returned)
             if changed is None or a['name'] in changed]
    total = len(atoms)
    for i, atom in enumerate(atoms):
        set_progress('Checking the cloud copy… %d of %d files' % (i, total),
                     int(100 * i / total) if total else 100)
        raw = storage.download(atom['atom'])
        if atom['name'] not in encoded or len(raw) != len(encoded[atom['name']]) \
                or sha(raw) != sha(encoded[atom['name']]):
            raise ToolError('Read-back differs from imported world.')
    set_progress('Checking the cloud copy… %d of %d files' % (total, total), 100)
    return returned, response.headers.get('etag')

_PACK_JSON = ('world_behavior_packs.json', 'world_resource_packs.json',
              'world_behavior_pack_history.json',
              'world_resource_pack_history.json')

def _downloaded_pack_report(files, manifest, unknown=()):
    """1.0.38: what the downloaded world ACTUALLY holds for packs,
    from the downloaded manifest and decoded files -- the decisive
    cloud-reconstruction evidence after opening the game. Opaque
    atoms are counted as opaque, never guessed into pack files."""
    behavior = sum(1 for n in files if n.startswith('behavior_packs/'))
    resource = sum(1 for n in files if n.startswith('resource_packs/'))
    bindings = [n for n in _PACK_JSON[:2] if n in files]
    history = [n for n in _PACK_JSON[2:] if n in files]
    try:
        bound = len(moblab.list_attached_packs(files))
    except Exception:
        bound = None
    total = len(atoms_of(manifest)) if manifest else len(files)
    text = ('Downloaded packs: %d behavior_packs + %d resource_packs '
            'atoms of %d cloud atoms, %s bound pack(s), bindings %s, '
            'history %s, %d opaque atom(s).'
            % (behavior, resource, total,
               'unreadable' if bound is None else bound,
               ', '.join(bindings) or 'none',
               ', '.join(history) or 'absent', len(unknown or ())))
    return {'text': text, 'behaviorPackAtoms': behavior,
            'resourcePackAtoms': resource, 'totalAtoms': total,
            'boundPacks': bound, 'bindings': bindings,
            'historyFiles': history, 'opaqueAtoms': len(unknown or ())}


def _pack_send_diagnostic(files, encoded, sent_names, returned):
    """1.0.35: what the read-back cloud manifest actually holds for
    packs. Professor's Arsenal addon sent and verified, then showed
    in neither pack list. Audit verdict: the binding JSON
    ([{pack_id: header uuid, version: [x,y,z]}]), 10-character pack
    folders, manifest at the folder root, EMBEDDED_<sha1(path)> names
    and wrappers all match Microsoft's exported-world format and the
    live-proven world atoms; no level.dat flag activates an ordinary
    pack, and experiments do not explain a pack missing from both
    lists. A genuine export also carries pack-history JSON (schema
    proven 1.0.38 from Mojang's creator tools, now written on attach;
    not proven Xbox requires it). Public Xbox prior art shows cloud
    worlds with binding
    JSON but no pack subfolders, so Minecraft cloud reconstruction /
    console discovery is the open question. This listing decides
    whether the atoms reached Xbox at all; re-downloading after
    opening the game decides whether Minecraft kept them."""
    present = {x['name'] for x in atoms_of(returned)}
    paths = sorted(n for n in files if n.startswith(
        ('behavior_packs/', 'resource_packs/')) or n in _PACK_JSON)
    atoms = [{'path': n, 'atom': (sent_names or {}).get(n),
              'bytes': len(encoded.get((sent_names or {}).get(n), b'')),
              'inCloudManifest': (sent_names or {}).get(n) in present}
             for n in paths]
    try:
        packs = moblab.list_attached_packs(files)
    except Exception:
        packs = []
    # 1.0.38: presence from the READ-BACK cloud manifest, not the
    # local files (sent atom name, canonical EMBEDDED name, or the
    # literal name in a literal-layout container).
    def _in_cloud(n):
        return bool({(sent_names or {}).get(n), embedded_atom_name(n), n}
                    & present)
    history = [n for n in _PACK_JSON[2:] if _in_cloud(n)]
    bindings = [n for n in _PACK_JSON[:2] if _in_cloud(n)]
    versions = moblab.pack_version_report(files)
    pack_atoms = [x for x in atoms if '_packs/' in x['path']]
    text = ('Pack diagnostic: %d bound pack(s), %d of %d pack atoms '
            'in the read-back cloud manifest, bindings %s, history %s. '
            'If Minecraft still lists none, close it, re-download this '
            'world here and check whether the pack atoms survived -- '
            'that decides cloud reconstruction vs pack discovery.'
            % (len(packs), sum(x['inCloudManifest'] for x in pack_atoms),
               len(pack_atoms),
               ', '.join(bindings) or 'none in cloud manifest',
               ', '.join(history) or 'absent from cloud manifest'))
    if versions:
        text += ' ' + ' '.join(versions)
    if 'world_icon.jpeg' in files:   # 1.0.45: decidable icon evidence
        atom = (sent_names or {}).get('world_icon.jpeg')
        blob = encoded.get(atom, b'')
        text += (' Icon diagnostic: world_icon.jpeg atom %s, %d wrapped '
                 'bytes, sha256 %s, in read-back cloud manifest: %s. '
                 'Minecraft retakes the thumbnail when the world is '
                 'saved and quit, so re-download before playing it to '
                 'check what the cloud holds.'
                 % (atom, len(blob), hashlib.sha256(blob).hexdigest()[:12],
                    atom in present))
    log(text)
    # 1.0.40: clean summary for the page; full text/list stay in Details.
    ok = sum(x['inCloudManifest'] for x in pack_atoms)
    names = []
    for pack in packs:
        label = pack.get('name') or pack.get('pack_id') or 'Pack'
        if pack.get('files') is not None:
            label += ' (%d files)' % pack['files']
        names.append(label)
    summary = ('Packs checked: %s — %d of %d files OK.'
               % ('; '.join(names), ok, len(pack_atoms))) if packs else ''
    try:
        usage, warnings = moblab.pack_usage_notes(files)
    except Exception:
        usage, warnings = [], []
    return {'text': text, 'summary': summary, 'usageNotes': usage,
            'warnings': warnings, 'packs': packs, 'packAtoms': atoms,
            'historyFiles': history, 'bindings': bindings,
            'versionReport': versions}


def send_import(confirmed):
    """Send a previewed .mcworld to Xbox.

    1.0.17: import is standalone -- it does NOT require downloading
    an existing world first. It is gated only on sign-in + chosen
    game (require_connection: storage must be set). Two paths:
      * a world was downloaded: replace that container's atoms, with
        its backup already made (the old behaviour);
      * no download: create a NEW container via Storage.create (no
        If-Match header -- a new container has no etag; If-Match: * got
        HTTP 412 live, 1.0.24). If it refuses, the error surfaces
        plain-words and nothing is half-created: atoms upload first,
        the index create is the single commit point, and no existing
        world is touched (there is no backup because nothing was
        replaced).

    1.0.25: Professor's 1.0.24 import was accepted and read back by
    Connected Storage, then Minecraft showed no new world. The audit
    found why it could not look like a Minecraft world: standalone
    import had no downloaded container to inherit a layout from, so
    it uploaded raw .mcworld bytes under literal names in a plain
    UUID container. An imported (or any new) world is now rebuilt in
    the real format first -- levelname.txt ensured, every logical
    file in the Xbox atom wrapper under EMBEDDED_<sha1(path)>, a
    WORLD<base64(internal ID)> container, display name = LevelName --
    and after create the container index is listed again so the UI
    can show the new record (or say plainly that it is not listed).
    World-derived edits keep their downloaded layout: embedded atoms
    are wrapped idempotently (untouched atoms byte-for-byte, opaque
    atoms untouched), a literal layout stays literal."""
    if confirmed is not True:
        raise ToolError('xbox_confirm_needed')
    require_connection()
    storage = SESSION.get('storage')
    files = SESSION.get('pending_files') or SESSION.get('import_files')
    if not storage or not files:
        raise ToolError('Sign in and choose Minecraft, then choose an import file first. Nothing was uploaded.')
    # Pending files are logical-keyed; atoms go back under their
    # original EMBEDDED_<sha1> names (new files get EMBEDDED_<sha1(path)>
    # in an embedded container), same atom set for world-derived edits.
    atom_names = SESSION.get('atom_names') or {}
    embedded = bool(SESSION.get('embedded'))
    original = SESSION.get('files') or {}
    # 1.0.47: that check is about THIS world's opaque atoms. A world
    # arriving as new from elsewhere (a deleted-world backup restored
    # as a new world) can carry the same opaque EMBEDDED_ name with its
    # own bytes -- comparing it with the downloaded world would refuse
    # a perfectly good restore. A duplicate is derived from the
    # downloaded world, so it keeps the check.
    foreign_new = bool(SESSION.get('pending_new')
                       and not SESSION.get('pending_duplicate'))
    for fname, data in files.items():
        if not foreign_new and EMBEDDED_RE.match(fname) and fname in original \
                and data != original[fname]:
            raise ToolError('An unrecognised world file was changed; '
                            'refusing to guess-write it. Nothing was uploaded.')
    minecraft.validate_world_files(
        files, require_db=not any(EMBEDDED_RE.match(n) for n in files))
    try:
        files = moblab.ensure_pack_histories(files)  # 1.0.40, see moblab
    except Exception as e:   # 1.0.41: history backfill never blocks a send
        log('pack history backfill skipped: %s' % e)
    if SESSION.get('pending_new') or SESSION.get('pending_duplicate'):
        # 1.0.42, BEFORE the replacing check: a duplicate (or a world
        # import the user chose as new) creates a new container even
        # while another world is downloaded. The original is untouched.
        try:
            files, encoded, sent_names = prepare_xbox_world_files(files)
        except minecraft.MinecraftError as e:
            raise ToolError(str(e))
        note = ('Copy created on Xbox — the copy is now the open world. '
                'The original was not touched.'
                if SESSION.get('pending_duplicate') else None)
        return _send_import_new(storage, files, encoded, embedded=True,
                                atom_names=sent_names, note=note)
    replacing = bool(SESSION.get('container') and SESSION.get('manifest'))
    is_import = bool(SESSION.get('pending_import')
                     or files is SESSION.get('import_files'))
    try:
        if is_import or not replacing:
            # Raw .mcworld (or anything creating a new container): the
            # full real Xbox format, never the zip's literal layout.
            files, encoded, sent_names = prepare_xbox_world_files(files)
        elif embedded:
            files, encoded, sent_names = prepare_xbox_world_files(
                files, ensure_levelname=False, atom_names=atom_names,
                canonical=False)
        else:
            sent_names = {fname: encode_atom_name(fname, atom_names, embedded)
                          for fname in files}
            encoded = {sent_names[fname]: data
                       for fname, data in files.items()}
            if len(encoded) != len(files):
                raise ToolError('World file names collide in this '
                                'container; nothing was uploaded.')
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    baseline = None
    if replacing and original:
        # 1.0.33: the downloaded atoms, encoded the same way the
        # pending files were, so _upload_import_atoms can prove which
        # atoms are byte-for-byte unchanged and reuse their cloud
        # references. Any doubt (a layout that will not re-encode)
        # means no baseline and a full upload, never a guess.
        try:
            if embedded:
                _w, baseline, _n = prepare_xbox_world_files(
                    original, ensure_levelname=False,
                    atom_names=atom_names, canonical=False)
            else:
                baseline = {encode_atom_name(n, atom_names, embedded): d
                            for n, d in original.items()}
                if len(baseline) != len(original):
                    baseline = None
        except Exception:
            baseline = None
    if replacing:
        display = SESSION.get('pending_display_name')
        if is_import and not display:
            display = (minecraft.world_summary(files['level.dat'])
                       .get('levelName') or None)
        return _send_import_replace(storage, files, encoded,
                                    display_name=display,
                                    baseline=baseline, sent_names=sent_names)
    return _send_import_new(storage, files, encoded, embedded=True,
                            atom_names=sent_names)


def _send_import_replace(storage, files, encoded, display_name=None, baseline=None, sent_names=None):
    """Replace the downloaded world's container (backup already made)."""
    manifest = SESSION['manifest']
    if not SESSION.get('container') or not SESSION.get('manifest'):
        raise ToolError('Download a world first; import refused.')
    name = SESSION['container']
    locked = updated = update_attempted = False
    try:
        set_progress('Checking cloud…')
        _take_lock(storage); locked = True
        current, response = storage.manifest(name)
        etag = response.headers.get('etag') or SESSION['etag']
        if not etag:
            raise ToolError('The server returned no version; upload refused. Nothing was uploaded.')
        if canonical(current) != canonical(manifest) or (SESSION['etag'] and etag != SESSION['etag']):
            raise ToolError('Cloud world changed since download; download a fresh copy. Nothing was uploaded.')
        set_progress('Sending to Xbox…')
        # current was just checked identical to the downloaded
        # manifest under the lock, so its references are safe to reuse.
        intended, changed = _upload_import_atoms(
            storage, encoded, baseline=baseline, manifest=current)
        again, rr = storage.manifest(name)
        if canonical(again) != canonical(current) or (rr.headers.get('etag') and rr.headers['etag'] != etag):
            raise ToolError('Cloud changed while preparing; no index update performed.')
        container = dict(SESSION.get('container_record')
                         or {'fileName': name,
                             'displayName': name.split(',')[0]})
        if display_name:
            # An import replacing this world renames the index record
            # to the imported LevelName, like Minecraft's own records.
            container['displayName'] = str(display_name)
        update_attempted = True
        storage.update(container, intended, etag); updated = True
        set_progress('Checking the cloud copy…')
        returned, new_etag = _verify_imported(storage, name, encoded, intended, changed)
        diagnostic = _pack_send_diagnostic(files, encoded, sent_names, returned)
        # 1.0.39: adopt the verified send. Before, the session kept
        # the pre-send files/manifest, so adding ANOTHER pack built
        # on the old world and its send hit "Cloud world changed
        # since download" -- changed by our own verified send -- and
        # the generic mapping dressed that up as a relogin. The edit
        # path already adopted (_adopt_after); this path never did.
        old_backup = STATE['backup']
        SESSION.update(files=dict(files), manifest=returned,
                       etag=new_etag, level_data=files['level.dat'],
                       atom_names=dict(sent_names or {}),
                       unknown_atoms=[n for n in files
                                      if EMBEDDED_RE.match(n)],
                       edited=None, sent=True, pending_files=None,
                       import_files=None)
        try:
            SESSION['level_atom'] = find_level_atom(returned)
        except Exception:
            pass
        STATE['backup'] = old_backup  # 1.0.51: no automatic snapshot
        STATE.update(stage='done', error=None)
        finish_progress('Sent and checked')
        return {'verified': True, 'imported': len(files), 'backup': None,  # 1.0.51: none made
                'diagnostic': diagnostic,
                'uploadedFiles': len(changed), 'totalFiles': len(encoded)}
    finally:
        # lock_ext: an AcquireLock that got no answer may still have
        # taken the lock, so it is given back too (Wockstar execute)
        if locked or getattr(storage, 'lock_ext', None):
            try: storage.release_lock(uploaded=updated or update_attempted)
            except Exception: pass


def _created_container_diagnostic(storage, name, display, encoded):
    """1.0.25: after a create, list the container index again and
    report the new record exactly as Xbox lists it.

    A manifest read-back only proves the atoms are stored; Professor's
    invisible 1.0.24 import passed that. This shows the index record
    Minecraft itself would see -- file name, display name, cloud time,
    atom count -- or says plainly that the new container is NOT in the
    list, instead of claiming Minecraft will show it. A listing
    failure never undoes a created, read-back-verified world."""
    base = {'container': name, 'displayName': display,
            'atoms': len(encoded), 'atomNames': sorted(encoded),
            'listed': False}
    try:
        containers, _pages = storage.list_containers()
    except Exception as e:
        base['text'] = ('Diagnostic: the world was created and read '
                        'back, but the Xbox container list could not be '
                        'checked (%s). New container: %s ("%s", %d atoms).'
                        % (plain_error(e), name, display, len(encoded)))
        log(base['text'])
        return base
    base['containers'] = [{'fileName': c.get('fileName'),
                           'displayName': c.get('displayName'),
                           'clientFileTime': c.get('clientFileTime')}
                          for c in containers]
    record = next((c for c in containers if c.get('fileName') == name), None)
    if record is None:
        base['text'] = ('Diagnostic: the world was created and read '
                        'back, but the Xbox container list does NOT show '
                        '%s ("%s", %d atoms) among its %d containers -- '
                        'Minecraft may not show it.'
                        % (name, display, len(encoded), len(containers)))
    else:
        base.update(listed=True, record={
            k: record.get(k) for k in
            ('fileName', 'displayName', 'clientFileTime', 'size',
             'totalSize', 'sizeBytes', 'fileSize') if k in record})
        when = record.get('clientFileTime')
        base['text'] = ('Diagnostic: Xbox now lists %s ("%s"%s, %d '
                        'atoms) among %d containers.'
                        % (name, record.get('displayName') or display,
                           ', cloud time ' + str(when) if when else '',
                           len(encoded), len(containers)))
    log(base['text'])
    return base


def _send_import_new(storage, files, encoded, embedded=True, atom_names=None, note=None):
    """Create a brand-new container for the imported world (1.0.17).

    No download, no backup, no existing container is touched. 1.0.25:
    the container is WORLD<base64(internal world ID)>,savedgame like
    Minecraft's own (never a plain UUID), its display name is the
    world's LevelName, and callers hand in atoms already rebuilt by
    prepare_xbox_world_files. After create + read-back verify the
    container index is listed again for the diagnostic, and the
    session adopts the new container -- wrapped files included, so a
    later edit sends Xbox atoms back, not raw .mcworld bytes."""
    summary = {}
    try:
        summary = minecraft.world_summary(files['level.dat'])
        display = str(summary.get('levelName') or '').strip() or 'Imported World'
    except Exception:
        display = 'Imported World'
    name = new_world_container_name()
    container = {'fileName': name, 'displayName': display}
    locked = created = False
    try:
        set_progress('Sending to Xbox…')
        _take_lock(storage); locked = True
        intended, _changed = _upload_import_atoms(storage, encoded)
        set_progress('Creating new world on Xbox…')
        storage.create(container, intended); created = True
        set_progress('Checking the cloud copy…')
        verified, _vetag = _verify_imported(storage, name, encoded, intended)
        returned, response = storage.manifest(name)
        diagnostic = _created_container_diagnostic(storage, name, display,
                                                   encoded)
        pack_diag = _pack_send_diagnostic(files, encoded, atom_names,
                                          verified)
        diagnostic.update(packs=pack_diag['packs'], summary=pack_diag['summary'],
                          usageNotes=pack_diag['usageNotes'], warnings=pack_diag['warnings'],
                          packAtoms=pack_diag['packAtoms'],
                          historyFiles=pack_diag['historyFiles'])
        diagnostic['text'] += ' ' + pack_diag['text']
        SESSION.update(container=name, container_record=container,
                       manifest=returned,
                       etag=response.headers.get('etag'),
                       files=dict(files), level_data=files['level.dat'],
                       atom_names=dict(atom_names or {}), embedded=embedded,
                       unknown_atoms=[n for n in files
                                      if EMBEDDED_RE.match(n)],
                       edited=None, sent=True)
        # 1.0.39: local snapshot of exactly what was verified, so a
        # pack attach right after import is not refused "No backup
        # exists" (nothing was replaced, but edits still need one).
        STATE['backup'] = None  # 1.0.51: no automatic snapshot
        STATE.update(stage='done', error=None,
                     selected={'container': name, 'levelName': display, **summary})
        finish_progress('Sent and checked')
        return {'verified': True, 'imported': len(files),
                'backup': STATE.get('backup'),
                'container': name, 'created': True,
                'diagnostic': diagnostic,
                'note': note or 'New world created on Xbox -- nothing was replaced; no automatic backup was made.'}
    finally:
        if locked or getattr(storage, 'lock_ext', None):
            try: storage.release_lock(uploaded=created)
            except Exception: pass

def preview_seeded_world(body):
    """Seeded-world upload stays unavailable (1.0.26, confirmed
    1.0.29): its level.dat was an invented minimal template, not a
    real proven world, and the template code is gone.  The Import
    tab offers only real actions: import a real .mcworld, copy a
    seed you typed, or apply that seed to a downloaded world."""
    raise ToolError('Seeded-world upload is unavailable: its level.dat '
                    'was an invented minimal template, not a real proven '
                    'world, so nothing fake, generated or guessed is '
                    'sent. Import a real .mcworld on the Import tab, or '
                    'apply a seed to a downloaded world. '
                    'Nothing was uploaded.')


def send_seeded(confirmed):
    raise ToolError('Seeded-world upload is unavailable: the template '
                    'was invented, not real. Nothing was uploaded.')


def preview_moblab(body):
    if False:
        raise ToolError('Buffed boss pack is [experimental]; tick the '
                        'experimental acknowledgement first. Nothing was uploaded.')
    # 1.0.39: same base as painting/disc (_attach_base). This read
    # SESSION files directly, so a second pack silently overwrote a
    # pending first pack/import instead of building on it.
    files, import_world, chained = _attach_base()
    pack_data = None
    if body.get('pack_data'):
        try:
            pack_data = base64.b64decode(body['pack_data'], validate=True)
        except Exception:
            raise ToolError('Pack file could not be read. Nothing was uploaded.')
    try:
        new_files, changes = moblab.apply_mob_preset(
            files, body.get('preset', ''), pack_data=pack_data,
            boss_health=body.get('boss_health', 1000),
            boss_damage=body.get('boss_damage', 25),
            pack_name=str(body.get('pack_name') or '')[:200] or None)
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    if chained:
        changes = changes + ['Built on the pending send, so nothing '
                             'already previewed was overwritten.']
    SESSION['pending_files'] = new_files
    set_pending_send('files', 'Mob Lab edit', import_world=import_world,
                     **_pending_flags(chained))
    STATE.update(stage='send', changes=changes)
    return {'changes': changes, 'files': len(new_files)}

def preview_entity_experimental(body):
    if False:
        raise ToolError('Direct mob/entity editing is [experimental]; tick '
                        'the experimental acknowledgement first. Nothing was uploaded.')
    if not SESSION.get('files'):
        raise ToolError('Download a world first.')
    try:
        return {'preview': moblab.experimental_entity_preview(
            health=body.get('health'), custom_name=body.get('custom_name'))}
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))

_ITEMS_CACHE = None
def items_catalog():
    global _ITEMS_CACHE
    if _ITEMS_CACHE is not None:
        return _ITEMS_CACHE
    icons = set()
    art = ROOT / 'ui' / 'art' / 'items'
    if art.is_dir():
        icons = {f.stem for f in art.glob('*.png')}
    items = minecraft.item_catalog()
    for e in items:
        e['icon'] = ('/art/items/%s.png' % e['id']) if e['id'] in icons else None
    ench = sorted(minecraft._enchant_map().keys())
    _ITEMS_CACHE = {'items': items, 'enchants': ench,
                    'effects': sorted(minecraft.EFFECT_IDS.keys())}
    return _ITEMS_CACHE

# 1.0.44: named custom inventory presets, saved on this PC only.
# Slots are re-validated on save against the verified catalog plus
# addon ids the open world really declares, and again at apply time
# in LevelDB -- a preset from another world refuses plainly there.
def _custom_presets_path():
    return DATA / 'custom-inventory-presets.json'

def custom_presets():
    f = _custom_presets_path()
    if not f.exists():
        return {'presets': []}
    try:
        data = json.loads(f.read_text(encoding='utf-8'))
    except Exception as e:
        raise ToolError('Saved custom presets file is unreadable (%s); '
                        'nothing was changed.' % e)
    rows = data.get('presets') if isinstance(data, dict) else None
    return {'presets': rows if isinstance(rows, list) else []}

def save_custom_preset(body):
    name = str(body.get('name') or '').strip()
    if not name or len(name) > 64:
        raise ToolError('Name the preset first (64 characters max).')
    try:
        clean = minecraft.validate_inventory_picks(
            body.get('slots') or [],
            packtools1042.list_addon_items(_need_files()),
            explicit_only=True)
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    slots = [{k: q[k] for k in ('id', 'count', 'slot')} for q in clean]
    rows = [r for r in custom_presets()['presets']
            if not (isinstance(r, dict) and r.get('name') == name)]
    rows.append({'name': name, 'slots': slots})
    f = _custom_presets_path(); f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix('.tmp')
    tmp.write_text(json.dumps({'presets': rows}, indent=1), encoding='utf-8')
    tmp.replace(f)
    return {'presets': rows}

def delete_custom_preset(body):
    name = str(body.get('name') or '')
    rows = [r for r in custom_presets()['presets']
            if not (isinstance(r, dict) and r.get('name') == name)]
    f = _custom_presets_path(); f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix('.tmp')
    tmp.write_text(json.dumps({'presets': rows}, indent=1), encoding='utf-8')
    tmp.replace(f)
    return {'presets': rows}

# 1.0.49: named OP item builds, saved on this PC only, same shape and
# validation as custom presets. The spec is re-validated on save
# against the verified catalog plus addon ids the open world really
# declares, and again at apply time in LevelDB.
def _built_items_path():
    return DATA / 'built-items.json'

def built_items():
    f = _built_items_path()
    if not f.exists():
        return {'builds': []}
    try:
        data = json.loads(f.read_text(encoding='utf-8'))
    except Exception as e:
        raise ToolError('Saved item builds file is unreadable (%s); '
                        'nothing was changed.' % e)
    rows = data.get('builds') if isinstance(data, dict) else None
    return {'builds': rows if isinstance(rows, list) else []}

def _write_built_items(rows):
    f = _built_items_path(); f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix('.tmp')
    tmp.write_text(json.dumps({'builds': rows}, indent=1), encoding='utf-8')
    tmp.replace(f)
    return {'builds': rows}

def save_built_item(body):
    name = str(body.get('name') or '').strip()
    if not name or len(name) > 64:
        raise ToolError('Name the build first (64 characters max).')
    files = _current_files()
    addon = packtools1042.list_addon_items(files) if files else []
    try:
        clean = minecraft.validate_built_item(body.get('spec') or {}, addon)
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    spec = {k: clean[k] for k in ('id', 'count', 'slot', 'name', 'lore',
                                  'enchants', 'unbreakable',
                                  'keep_on_death')}
    rows = [r for r in built_items()['builds']
            if not (isinstance(r, dict) and r.get('name') == name)]
    rows.append({'name': name, 'spec': spec})
    return _write_built_items(rows)

def delete_built_item(body):
    name = str(body.get('name') or '')
    rows = [r for r in built_items()['builds']
            if not (isinstance(r, dict) and r.get('name') == name)]
    return _write_built_items(rows)

def list_backups():
    # Wockstar downloads (xbox-cloud/downloads/<stamp>, verified backup +
    # workspace) plus Wockcraft snapshots (backups/<stamp>-snapshot-...).
    out = []
    for base in (DATA / 'xbox-cloud' / 'downloads', DATA / 'backups'):
        if not base.exists(): continue
        for d in sorted(base.iterdir(), reverse=True):
            if not d.is_dir(): continue
            try: meta = json.loads((d / 'backup.json').read_text(encoding='utf-8'))
            except Exception: continue
            if meta.get('schema') == 1 and isinstance(meta.get('containers'), list):
                marker = _deleted_marker(d)
                out.append({'name': d.name, 'path': str(d),
                            'container': ', '.join(c['container']['fileName'] for c in meta['containers']),
                            'created': meta.get('created_utc'),
                            'deletedWorld': bool(marker),
                            'displayName': (marker or {}).get('displayName'),
                            'atoms': sum(len(c.get('atoms') or []) for c in meta['containers'])})
            else:
                out.append({'name': d.name, 'path': str(d), 'container': meta.get('container'),
                            'created': meta.get('created'), 'atoms': len(meta.get('atoms') or {})})
    out.sort(key=lambda b: b.get('created') or b['name'], reverse=True)
    return {'backups': out,
            'note': 'No automatic backups (1.0.51). Save timestamped '
                    'backup makes one on demand; backups already on '
                    'disk from older versions still restore.'}

def snapshot_backup():
    files = SESSION.get('files')
    if not files or not SESSION.get('container'):
        raise ToolError('Download a world first.')
    # 1.0.51: an identical snapshot (same container, same file
    # hashes) is reused instead of copying the whole world again.
    inventory_now = {name: {'size': len(data), 'sha256': sha(data)}
                     for name, data in files.items()}
    base = DATA / 'backups'
    if base.exists():
        for d in sorted(base.iterdir(), reverse=True):
            if not d.is_dir() or '-snapshot-' not in d.name:
                continue
            try:
                meta = json.loads((d / 'backup.json').read_text(
                    encoding='utf-8'))
            except Exception:
                continue
            if (meta.get('container') == SESSION['container']
                    and meta.get('atoms') == inventory_now):
                return {'backup': str(d), 'reused': True}
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup = DATA / 'backups' / (stamp + '-snapshot-' +
             SESSION['container'].replace(',', '_').replace('/', '_'))
    backup.mkdir(parents=True, exist_ok=False)
    inventory = inventory_now
    for name, data in files.items():
        (backup / name.replace('/', '__').replace('\\', '__')).write_bytes(data)
    (backup / 'backup.json').write_text(json.dumps(
        {'container': SESSION['container'], 'etag': SESSION.get('etag'),
         'atoms': inventory, 'created': stamp}, indent=2))
    return {'backup': str(backup)}

def restore_preview(name, as_new=False):
    """Load a dated backup as pending files; Send to Xbox confirmation
    still gates the send.

    The ordinary restore replaces the currently downloaded world
    container, exactly as before. 1.0.47: a deleted-world backup
    (its marker names the exact container) can instead restore AS A
    NEW WORLD -- no downloaded world needed, nothing replaced -- over
    the same pending_new plumbing a standalone .mcworld import uses
    (proven live 2026-12-10: the new world showed in Minecraft).
    Opaque EMBEDDED_ atoms pass through byte-for-byte in
    prepare_xbox_world_files, so the backup comes back as itself,
    under a fresh WORLD<id> container: a new cloud world, not the old
    container resurrected, and the console's own copy, if it still has
    one, is a separate world again."""
    safe = Path(str(name)).name
    folder = next((b / safe for b in (DATA / 'xbox-cloud' / 'downloads', DATA / 'backups')
                   if (b / safe).is_dir()), None)
    if folder is None:
        raise ToolError('Backup not found.')
    marker = _deleted_marker(folder) if as_new else None
    if as_new:
        if marker is None:
            raise ToolError('That backup was not made by deleting a world, '
                            'so it restores the ordinary way. Nothing was '
                            'uploaded.')
        require_connection()
    else:
        if not SESSION.get('container') or not SESSION.get('storage'):
            raise ToolError('xbox_not_connected')
        pass  # 1.0.51: no automatic backup gate on restore
    try:
        meta = json.loads((folder / 'backup.json').read_text(encoding='utf-8'))
        if meta.get('schema') == 1 and isinstance(meta.get('containers'), list):
            cloud_backup.verify(folder)
            if as_new:
                record = next((c for c in meta['containers']
                               if c['container']['fileName'] == marker['container']),
                              None)
                if record is None:
                    raise ToolError('That backup does not hold the deleted '
                                    'world it names; restore refused.')
            else:
                record = next((c for c in meta['containers']
                               if c['container']['fileName'] == SESSION['container']),
                              meta['containers'][0])
            files = {a['name']: safe_file(folder, a['path']).read_bytes() for a in record['atoms']}
        elif as_new:
            raise ToolError('That deleted-world backup is not a verified '
                            'cloud backup; restore refused.')
        else:
            files = {atom: (folder / atom.replace('/', '__')).read_bytes()
                     for atom in (meta.get('atoms') or {})}
    except ToolError:
        raise
    except Exception:
        raise ToolError('Backup is incomplete; restore refused.')
    # Cloud backups carry raw EMBEDDED_ atom names; snapshots carry
    # logical names. Decoding is idempotent for the latter.
    files, _an, _emb, _unk = decode_atom_files(files)
    try:
        minecraft.validate_world_files(
            files, require_db=not any(EMBEDDED_RE.match(n) for n in files))
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    SESSION['pending_files'] = files
    if as_new:
        SESSION['import_files'] = None
        set_pending_send('files', 'Restore deleted world as new world',
                         import_world=True, new_world=True)
        changes = ['Restore deleted world "%s" as a new world (%s): Send '
                   'to Xbox creates a new cloud world and replaces nothing.'
                   % (marker.get('displayName') or marker['container'], safe)]
        STATE.update(stage='send', changes=changes)
        return {'changes': changes, 'files': len(files), 'asNew': True}
    set_pending_send('files', 'Restore backup ' + safe)
    STATE.update(stage='send', changes=['Restore backup ' + safe])
    return {'changes': STATE['changes'], 'files': len(files)}

def _current_files():
    if SESSION.get('pending_kind') == 'files' and SESSION.get('pending_files'):
        return SESSION['pending_files']
    return SESSION.get('files')

def list_packs():
    files = _current_files()
    if not files:
        raise ToolError('Download a world first.')
    try:
        return {'packs': moblab.list_attached_packs(files),
                'warning': 'Removing a pack can make its blocks, items, '
                           'entities go missing in this world.'}
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))

def remove_pack_preview(body):
    files, import_world, chained = _attach_base()
    flags = _pending_flags(chained)
    try:
        new_files, changes = moblab.remove_pack(
            files, body.get('kind', ''), body.get('pack_id', ''))
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    SESSION['pending_files'] = new_files
    set_pending_send('files', 'Pack removal', import_world=import_world, **flags)
    STATE.update(stage='send', changes=changes)
    return {'changes': changes, 'packs': moblab.list_attached_packs(new_files)}

def preview_structure(body):
    if False:
        raise ToolError('Structure import is [experimental]; tick the '
                        'experimental acknowledgement first. Nothing was uploaded.')
    files, import_world, chained = _attach_base()
    try:
        raw = base64.b64decode(body.get('data', ''), validate=True)
    except Exception:
        raise ToolError('Structure file could not be read. Nothing was uploaded.')
    try:
        new_files, changes = worldtools.import_structure(
            files, raw, body.get('filename', 'structure.mcstructure'))
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    SESSION['pending_files'] = new_files
    set_pending_send('files', 'Structure import', import_world=import_world,
                     **_pending_flags(chained))
    STATE.update(stage='send', changes=changes)
    return {'changes': changes}

def _attach_base():
    """1.0.34: the world a new pack attaches to. A pending files send
    (addon/import/structure/painting/music) is never overwritten --
    the new pack builds on those exact pending files, keeping the
    import flag; a pending level.dat edit is carried in too."""
    files = SESSION.get('files')
    if not files:
        raise ToolError('Download a world first.')
    if not SESSION.get('files'):
        raise ToolError('Download a world first.')
    if SESSION.get('pending_kind') == 'files' and SESSION.get('pending_files'):
        return SESSION['pending_files'], bool(SESSION.get('pending_import')), True
    if SESSION.get('pending_kind') == 'edit' and SESSION.get('edited'):
        return dict(files, **{'level.dat': SESSION['edited']}), False, True
    return files, False, False

def _pending_flags(chained):
    """New/duplicate/display flags survive chaining onto pending
    files, so attaching a pack to a duplicate can never turn it back
    into a replace. Read BEFORE set_pending_send."""
    if not chained:
        return {}
    return {'new_world': bool(SESSION.get('pending_new')),
            'duplicate': bool(SESSION.get('pending_duplicate')),
            'display_name': SESSION.get('pending_display_name')}

def _preview_custom_pack(body, attach, label, what):
    base, import_world, chained = _attach_base()
    try:
        raw = base64.b64decode(body.get('data', ''), validate=True)
    except Exception:
        raise ToolError(what + ' file could not be read. Nothing was uploaded.')
    try:
        new_files, changes = attach(base, str(body.get('slot', '')), raw)
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    if chained:
        changes = changes + ['Built on the pending send, so nothing '
                             'already previewed was overwritten.']
    SESSION['pending_files'] = new_files
    set_pending_send('files', label, import_world=import_world,
                     **_pending_flags(chained))
    STATE.update(stage='send', changes=changes)
    return {'changes': changes, 'files': len(new_files)}

def preview_painting(body):
    return _preview_custom_pack(body, moblab.attach_custom_painting,
                                'Custom painting', 'Painting')

def preview_disc(body):
    return _preview_custom_pack(body, moblab.attach_custom_disc,
                                'Custom disc music', 'Disc music')

# ------------------------------------------------- 1.0.42 tools + import
def _b64(value, what='File'):
    try:
        raw = base64.b64decode(value or '', validate=True)
    except Exception:
        raise ToolError(what + ' could not be read. Nothing was uploaded.')
    if len(raw) > 200 * 1024 * 1024:
        raise ToolError(what + ' is over 200 MB. Nothing was uploaded.')
    return raw

def _files_preview(label, make, display_name=None):
    """One chaining shape: _attach_base() -> (files, changes) ->
    pending 'files'. Flags survive; nothing sends here."""
    base, import_world, chained = _attach_base()
    flags = _pending_flags(chained)
    if display_name:
        flags['display_name'] = display_name
    try:
        new_files, changes = make(base)
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    if chained:
        changes = changes + ['Built on the pending send, so nothing '
                             'already previewed was overwritten.']
    SESSION['pending_files'] = new_files
    set_pending_send('files', label, import_world=import_world, **flags)
    STATE.update(stage='send', changes=changes)
    return {'changes': changes, 'files': len(new_files)}

def _need_files():
    files = _current_files()
    if not files:
        raise ToolError('Download a world first.')
    return files

def addon_items():
    return {'items': packtools1042.list_addon_items(_need_files())}

def experiments():
    try:
        return packtools1042.list_experiments(_need_files())
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))

def pack_conflicts():
    return packtools1042.pack_conflict_report(_need_files())

def preview_give_items(body):
    return _files_preview('Give me items', lambda base:
                          packtools1042.attach_give_items(
                              base, body.get('picks') or []))

def powers_state():
    """What powers this world already has, read from the pack itself."""
    try:
        return powers1049.current_powers(_need_files())
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))

def _inject_library_path():
    return DATA / 'script-injects.json'

def inject_library():
    """Saved script injects on this PC (name/code/on). Pack
    generation only -- inject code is never executed here."""
    try:
        data = json.loads(_inject_library_path().read_text(encoding='utf-8'))
        items = data.get('injects') or []
    except Exception:
        items = []
    return {'injects': [{'name': i.get('name'), 'code': i.get('code'),
                         'on': bool(i.get('on'))} for i in items
                        if isinstance(i, dict)]}

def _save_inject_library(items):
    DATA.mkdir(parents=True, exist_ok=True)
    _inject_library_path().write_text(
        json.dumps({'injects': items}, indent=2), encoding='utf-8')
    return inject_library()

def save_inject(body):
    name, code = powers1049.check_inject(body.get('name'), body.get('code'))
    ok, how, err = powers1049.syntax_check(code)
    if not ok:
        raise ToolError('Script %r failed %s: %s. Not saved.'
                        % (name, how, err))
    items = [i for i in inject_library()['injects'] if i['name'] != name]
    items.append({'name': name, 'code': code,
                  'on': body.get('on') is not False})
    if len(items) > powers1049.MAX_INJECTS:
        raise ToolError('At most %d saved injects.' % powers1049.MAX_INJECTS)
    out = _save_inject_library(items)
    out['checkedBy'] = how
    return out

def delete_inject(body):
    name = str(body.get('name') or '')
    return _save_inject_library(
        [i for i in inject_library()['injects'] if i['name'] != name])

def preview_powers(body):
    injects = body.get('injects')
    if injects is None:  # default: library entries toggled on
        injects = [{'name': i['name'], 'code': i['code']}
                   for i in inject_library()['injects'] if i['on']]
    def make(base):
        cur = powers1049.current_powers(base)
        amp = cur.get('speedAmp')
        return powers1049.apply_powers(
            base, body.get('powers') or [], injects=injects,
            morph=body.get('morph') or None,
            scale=body.get('scale') or 1,
            events=body.get('events') or [],
            freq=body.get('eventFreq') or 3,
            all_players=body.get('allPlayers') or {},
            speed_amp=amp if amp is not None else 2)
    out = _files_preview('Powers', make)
    out['powers'] = powers1049.current_powers(SESSION['pending_files'])
    return out

def preview_all_players_saved(body):
    """1.0.57: stored stats for every player already saved in the
    world. Blank fields are not sent by the UI, so nothing the user
    did not pick is touched; live effects for joiners are the
    Powers pack all-players section, a separate apply."""
    edits = {}
    stats = body.get('player_stats') or {}
    abilities = body.get('abilities') or {}
    if stats:
        edits['player_stats'] = stats
    if abilities:
        edits['abilities'] = abilities
    if not edits:
        raise ToolError('Pick at least one saved-player stat first. '
                        'Nothing was changed.')
    def make(base):
        new_files, changes = leveldb_player.apply_all_player_edits(
            base, edits, backup_confirmed=True)
        speed_req = _requested_speed(edits)
        if speed_req is not None:
            new_files, speed_changes = powers1049.ensure_speed(
                new_files, speed_req)
            changes = changes + speed_changes
        return new_files, changes
    return _files_preview('All players (saved stats)', make)

def preview_experiments(body):
    return _files_preview('Experiments', lambda base:
                          packtools1042.apply_experiments(
                              base, body.get('flips') or {}))

def preview_reorder(body):
    out = _files_preview('Pack order', lambda base:
                         packtools1042.reorder_packs(
                             base, body.get('kind', ''),
                             body.get('pack_ids') or []))
    out['packs'] = moblab.list_attached_packs(SESSION['pending_files'])
    return out

def preview_rename(body):
    name = str(body.get('name') or '').strip()
    return _files_preview('Rename world', lambda base:
                          packtools1042.rename_world(base, name),
                          display_name=name or None)

def preview_icon(body):
    raw = _b64(body.get('data'), 'World icon')
    out = _files_preview('Custom world icon', lambda base:
                         packtools1042.set_world_icon(base, raw))
    cache_world_preview(SESSION.get('container'), raw)
    return out

def preview_duplicate(body):
    base, _import, chained = _attach_base()
    try:
        result = packtools1042.duplicate_world_files(
            base, str(body.get('name') or '').strip() or None)
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    changes = result['changes'] + [
        'Send to Xbox creates the copy as a new world; the original '
        'is not touched, and the copy is then the open world.']
    SESSION['pending_files'] = result['files']
    SESSION['import_files'] = None
    set_pending_send('files', 'Duplicate world', import_world=True,
                     duplicate=True)
    STATE.update(stage='send', changes=changes)
    return {'changes': changes, 'displayName': result['displayName'],
            'files': len(result['files'])}

_IMAGE_MAGIC = ((b'\x89PNG\r\n\x1a\n', 'PNG'), (b'\xff\xd8\xff', 'JPEG'),
                (b'GIF8', 'GIF'), (b'BM', 'BMP'))

def _is_structure(data):
    try:
        r = minecraft._Reader(data)
        if r.u8() != minecraft.COMPOUND:
            return False
        r.string()
        root = minecraft._read_payload(r, minecraft.COMPOUND)
        return r.i == len(data) and bool(
            {'format_version', 'size', 'structure'} & set(root))
    except Exception:
        return False

def detect_import(name, data):
    """Type by CONTENT, never extension alone. Returns the queue-row
    meta; raises ToolError with the plain reason when unknown."""
    data = bytes(data or b'')
    if not data:
        raise ToolError('That file is empty.')
    if data[:4] in (b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08'):
        import io, zipfile
        try:
            names = [i.filename.replace('\\', '/')
                     for i in zipfile.ZipFile(io.BytesIO(data)).infolist()
                     if not i.is_dir()]
        except Exception:
            raise ToolError('That zip could not be opened.')
        if any(n == 'level.dat' or n.endswith('/level.dat') for n in names):
            files = minecraft.read_mcworld(data)   # validates world
            summary = minecraft.world_summary(files['level.dat'])
            return {'kind': 'world', 'label': 'World',
                    'detail': str(summary.get('levelName') or 'World'),
                    'files': len(files)}
        packs = moblab.read_pack(data, name)       # nested archives too
        kinds = sorted({p['kind'] for p in packs})
        return {'kind': 'pack',
                'label': 'Addon' if len(packs) > 1 else
                         kinds[0].capitalize() + ' pack',
                'detail': ' + '.join(p['name'] for p in packs),
                'packs': [{'uuid': p['uuid'], 'name': p['name'],
                           'kind': p['kind'], 'files': len(p['files']),
                           'subpacks': p.get('subpacks') or []}
                          for p in packs]}
    if data.startswith(b'OggS'):
        moblab.validate_disc_ogg(moblab.DISC_SLOTS[0], data)
        return {'kind': 'disc', 'label': 'Custom disc', 'detail': 'Ogg Vorbis'}
    if any(data.startswith(m) for m, _n in _IMAGE_MAGIC) or (
            data[:4] == b'RIFF' and data[8:12] == b'WEBP'):
        return {'kind': 'painting', 'label': 'Custom painting',
                'detail': 'Image'}
    if _is_structure(data):
        return {'kind': 'structure', 'label': 'Structure',
                'detail': '.mcstructure'}
    raise ToolError('Not a world, pack, structure, image or Ogg Vorbis '
                    'disc file Wockcraft can read.')

def preview_import_queue(body):
    """Detect + stage each chosen file server-side (bytes are sent
    once). A bad file is an error row, never a queue blocker."""
    queue = SESSION.setdefault('import_queue', {})
    rows = []
    for item in body.get('files') or []:
        name = str((item or {}).get('name') or 'file')[:200]
        try:
            raw = _b64((item or {}).get('data'), name)
            meta = detect_import(name, raw)
        except Exception as e:
            rows.append({'name': name, 'kind': 'error', 'label': 'Cannot use',
                         'detail': plain_error(e)})
            continue
        token = uuid.uuid4().hex
        queue[token] = {'name': name, 'data': raw, 'kind': meta['kind']}
        rows.append(dict(meta, id=token, name=name, bytes=len(raw)))
    return {'items': rows}

def apply_import_queue(body):
    """One apply for the whole queue. At most one world (the rest
    attach to it); otherwise everything chains onto the downloaded /
    pending world. One pending send, one Send to Xbox."""
    items = body.get('items') or []
    queue = SESSION.get('import_queue') or {}
    staged = []
    for item in items:
        entry = queue.get(str((item or {}).get('id') or ''))
        if entry is None:
            raise ToolError('A queued file is no longer staged; choose '
                            'it again. Nothing was changed.')
        staged.append((entry, item))
    if not staged:
        raise ToolError('Choose at least one file first. Nothing was changed.')
    worlds = [(e, i) for e, i in staged if e['kind'] == 'world']
    if len(worlds) > 1:
        raise ToolError('One world at a time; remove the extra world. '
                        'Nothing was changed.')
    changes, flags, import_world = [], {}, False
    if worlds:
        entry, item = worlds[0]
        try:
            files = minecraft.read_mcworld(entry['data'])
        except minecraft.MinecraftError as e:
            raise ToolError(str(e))
        import_world = True
        replacing = bool(SESSION.get('container') and SESSION.get('manifest'))
        mode = item.get('world_mode') or ('replace' if replacing else 'new')
        if mode not in ('new', 'replace'):
            raise ToolError('World must be new or replace. Nothing was changed.')
        if mode == 'replace' and not replacing:
            raise ToolError('No downloaded world to replace; send it as '
                            'a new world. Nothing was changed.')
        if mode == 'new':
            flags['new_world'] = True
        changes.append('World %s: %d files, %s.' % (
            entry['name'], len(files),
            'sent as a new world' if mode == 'new'
            else 'replaces the downloaded world (backup already made)'))
    else:
        files, import_world, chained = _attach_base()
        flags = _pending_flags(chained)
        if chained:
            changes.append('Built on the pending send, so nothing already '
                           'previewed was overwritten.')
    try:
        for entry, item in staged:
            kind = entry['kind']
            if kind == 'world':
                continue
            if kind == 'pack':
                picks = item.get('subpacks') or {}
                packs = moblab.read_pack(entry['data'], entry['name'])
                for pack in packs:
                    chosen = picks.get(pack['uuid'])
                    if chosen:
                        pack['subpack'] = str(chosen)
                files, c = moblab.attach_packs(files, packs)
            elif kind == 'painting':
                # The UI canvas centre-crops to the slot's official
                # size and sends that PNG; the engine re-checks it.
                raw = _b64(item.get('data'), entry['name']) \
                    if item.get('data') else entry['data']
                files, c = moblab.attach_custom_painting(
                    files, str(item.get('slot') or ''), raw)
            elif kind == 'disc':
                files, c = moblab.attach_custom_disc(
                    files, str(item.get('slot') or ''), entry['data'])
            elif kind == 'structure':
                files, c = worldtools.import_structure(
                    files, entry['data'], entry['name'])
            else:
                raise ToolError('Unknown queued file. Nothing was changed.')
            changes += c
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    for _e, item in staged:
        queue.pop(str(item.get('id')), None)
    SESSION['pending_files'] = files
    SESSION['import_files'] = files if worlds else SESSION.get('import_files')
    set_pending_send('files', 'Import', import_world=import_world, **flags)
    STATE.update(stage='send', changes=changes)
    return {'changes': changes, 'files': len(files)}


# ------------------------------------------------- 1.0.54 Import Package
def _package_root():
    return DATA / 'import-package'

def package_library():
    return {'items': import_package1054.library_public(_package_root())}

def scan_package(body):
    """Scan one package zip. Writes nothing: items stage in memory
    until Confirm; Cancel discards them."""
    raw = _b64(body.get('data'), 'Package file')
    existing = import_package1054.load_library(_package_root())
    try:
        items, report = import_package1054.scan_package(
            body.get('name') or 'package.zip', raw, existing)
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    token = uuid.uuid4().hex
    SESSION['package_scan'] = {'token': token, 'items': items}
    report['token'] = token
    return report

def confirm_package(body):
    staged = SESSION.get('package_scan') or {}
    if not staged or body.get('token') != staged.get('token'):
        raise ToolError('That package scan is no longer staged; scan '
                        'the zip again. Nothing was saved.')
    items = import_package1054.confirm_library(
        _package_root(), staged['items'])
    SESSION['package_scan'] = None
    return {'items': items, 'added': len(staged['items'])}

def cancel_package(body):
    SESSION['package_scan'] = None
    return {'cancelled': True}

def delete_package_item(body):
    try:
        items = import_package1054.delete_item(
            _package_root(), body.get('id'))
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    return {'items': items}

def apply_package_item(body):
    """Apply one library item through the existing paths: scripts go
    to the Script Injects library; everything else stages into the
    normal Import queue (slot / new-vs-replace / subpack choices and
    the one Apply + Send to Xbox stay exactly as they were)."""
    try:
        meta, raw = import_package1054.item_payload(
            _package_root(), body.get('id'))
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    if meta['kind'] == 'script':
        try:
            code = raw.decode('utf-8-sig')
        except Exception:
            raise ToolError('That script is not UTF-8 text.')
        out = save_inject({'name': meta['name'], 'code': code, 'on': True})
        return {'applied': 'script', 'injects': out['injects'],
                'changes': ['Script %r added to Script Injects and '
                            'switched on. Apply powers + injects on '
                            'the Player tab to pack it into a world.'
                            % meta['name']]}
    name = meta.get('payloadName') or meta['name']
    try:
        detected = detect_import(name, raw)
    except Exception as e:
        raise ToolError(plain_error(e))
    token = uuid.uuid4().hex
    queue = SESSION.setdefault('import_queue', {})
    queue[token] = {'name': name, 'data': raw, 'kind': detected['kind']}
    row = dict(detected, id=token, name=name, bytes=len(raw),
               libraryId=meta['id'])
    return {'applied': 'queue', 'item': row,
            'changes': ['%s queued in Import. Pick any options on its '
                        'row, then Apply.' % meta['name']]}

def send_pending(confirmed, options=None):
    """The single Send to Xbox button: sends the last previewed edit,
    whichever page previewed it. Confirmation still gates the send.

    1.0.19: no dead end. Professor hit "Nothing to send yet: preview
    an edit first" because Go to Send back / the top tabs reach this
    page without Preview ever running (preview_edit itself queues
    pending correctly when it runs). So when nothing is pending and
    a world is downloaded, Send first previews/recompiles the
    current edits the UI sent along, then sends that."""
    if confirmed is not True:
        raise ToolError('xbox_confirm_needed')
    kind = SESSION.get('pending_kind')
    if kind not in ('edit', 'files', 'seeded') and SESSION.get('level_data'):
        preview_edit(options or {})
        kind = SESSION.get('pending_kind')
    if kind == 'edit':
        result = send_back(True)
    elif kind == 'files':
        result = send_import(True)
    elif kind == 'seeded':
        result = send_seeded(True)
    else:
        raise ToolError('Nothing to send yet: download a world or '
                        'import one on the Import tab first. '
                        'Nothing was uploaded.')
    clear_pending_send()
    return result

# Scheduled backup: in-app timer only, while Wockcraft is running.
SCHEDULE = {'minutes': 0, 'timer': None, 'gen': 0, 'last': None, 'error': None}
def _schedule_tick(gen, minutes, seconds):
    with LOCK:
        if gen != SCHEDULE['gen']:
            return
        try:
            if SESSION.get('files') and SESSION.get('container'):
                SCHEDULE['last'] = snapshot_backup()['backup']
                SCHEDULE['error'] = None
        except Exception as e:
            SCHEDULE['error'] = plain_error(e)
        if gen == SCHEDULE['gen'] and SCHEDULE['minutes']:
            timer = threading.Timer(seconds, _schedule_tick, args=(gen, minutes, seconds))
            timer.daemon = True
            SCHEDULE['timer'] = timer
            timer.start()

def set_backup_schedule(minutes, _seconds=None):
    minutes = int(minutes or 0)
    if minutes:
        raise ToolError('No automatic backups in 1.0.51; use Save '
                        'timestamped backup when you want one.')
    SCHEDULE['gen'] += 1
    if SCHEDULE['timer']:
        SCHEDULE['timer'].cancel()
    SCHEDULE.update(minutes=minutes, timer=None)
    if minutes:
        seconds = _seconds if _seconds is not None else minutes * 60
        timer = threading.Timer(seconds, _schedule_tick,
                                args=(SCHEDULE['gen'], minutes, seconds))
        timer.daemon = True
        SCHEDULE['timer'] = timer
        timer.start()
    return {'minutes': 0, 'last': SCHEDULE['last'],
            'note': 'No automatic backups; Save timestamped backup '
                    'makes one on demand.'}

# 1.0.56: Servers tab (in Edit). Standalone -- no sign-in, no world.
# The LAN proxy is FlowLabsWorks/NetherNetProxy (MIT, pinned in
# servers1056), built in CI; this only starts/stops it.
SERVER_STORE = servers1056.ServerStore(DATA / 'servers.json')
SERVER_PROXY = servers1056.ProxyManager(ROOT, DATA)
SERVER_IMAGES = servers1056.ServerImageCache(DATA / 'server-images')

def servers_state():
    stored = SERVER_STORE.state()
    return {'curated': servers1056.CURATED, 'featured': servers1056.FEATURED,
            'custom': stored['custom'], 'favorites': stored['favorites'],
            'proxy': SERVER_PROXY.status()}

def servers_check(body):
    s = servers1056.validate_server(body or {})
    return {'check': servers1056.check_server(
        s['address'], s['port'], https_hint=s['https'])}

def servers_join(body):
    picked = (body or {}).get('servers')
    if not isinstance(picked, list) or not picked:
        raise ToolError('Pick at least one server first.')
    return {'proxy': SERVER_PROXY.start(picked[:20])}


def public_state():
    return {**STATE, 'step': ui_step(STATE.get('stage')),
            'version': VERSION, 'update': UPDATER.public(),
            'logPath': str(DATA / 'wockcraft.log')}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, body, ctype='application/json', extra_headers=None):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(raw)))
        # 1.0.37: no-store unless a route sets its own caching (item
        # art). The WebView2 profile is persistent across builds, and
        # a cached index/API answer must never masquerade as the new
        # engine's -- the unversioned stale SETTINGS report lesson.
        if not any(n.lower() == 'cache-control' for n, _v in (extra_headers or [])):
            self.send_header('Cache-Control', 'no-store')
        for name, value in (extra_headers or []):
            self.send_header(name, value)
        self.end_headers(); self.wfile.write(raw)
    def _auth_ok(self):
        # The shell loads /?sg_token=... once; subresources (banner/icon
        # <img>) and fetch() calls carry no token, so the index response
        # sets a session cookie that authenticates them (see do_GET).
        if not TOKEN:
            return True
        if self.headers.get('X-Wockcraft-Token') == TOKEN:
            return True
        if ('sg_token=' + TOKEN) in self.path:
            return True
        cookies = self.headers.get('Cookie', '')
        return any(part.strip() == 'wockcraft_token=' + TOKEN
                   for part in cookies.split(';'))
    def do_GET(self):
        if not self._auth_ok(): return self._send(403, {'error': 'forbidden'})
        path = self.path.split('?')[0]
        if path in ('/', '/index.html'):
            headers = []
            if TOKEN:
                headers.append(('Set-Cookie',
                                'wockcraft_token=%s; Path=/; HttpOnly; SameSite=Strict' % TOKEN))
            return self._send(200, (ROOT / 'ui' / 'index.html').read_bytes(),
                              'text/html; charset=utf-8', headers)
        if path == '/art/wockcraft-banner.jpg':
            return self._send(200, (ROOT / 'ui' / 'art' / 'wockcraft-banner.jpg').read_bytes(), 'image/jpeg')
        if path == '/art/icon.png':
            return self._send(200, (ROOT / 'ui' / 'art' / 'icon.png').read_bytes(), 'image/png')
        if path.startswith('/art/items/') and path.endswith('.png'):
            name = path[len('/art/items/'):-4]
            if name and all(c.islower() or c.isdigit() or c == '_' for c in name):
                f = ROOT / 'ui' / 'art' / 'items' / (name + '.png')
                if f.is_file():
                    return self._send(200, f.read_bytes(), 'image/png',
                                      [('Cache-Control', 'private, max-age=86400')])
            return self._send(404, {'error': 'not found'})
        if path == '/api/export':
            try:
                data = export_world()
            except Exception as e:
                return self._send(400, {'error': plain_error(e)})
            self.send_response(200)
            self.send_header('Content-Type', 'application/octet-stream')
            self.send_header('Content-Disposition', 'attachment; filename="wockcraft-world.mcworld"')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers(); self.wfile.write(data); return
        if path == '/api/level-diagnostic':
            # 1.0.17: download the raw level.dat atom bytes (the
            # downloaded world, or the raw atom stashed when its parse
            # failed) so the user can send the file to us.
            data = level_diagnostic_bytes()
            if not data:
                return self._send(404, {'error': 'No level.dat downloaded yet. Download a world first -- if its level.dat will not parse, this download appears.'})
            self.send_response(200)
            self.send_header('Content-Type', 'application/octet-stream')
            self.send_header('Content-Disposition', 'attachment; filename="level.dat-diagnostic.bin"')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers(); self.wfile.write(data); return
        if path == '/api/world-preview':
            container = (parse_qs(urlsplit(self.path).query).get('container') or [''])[0]
            cached = (SESSION.get('previews') or {}).get(container)
            if not cached:
                return self._send(404, {'error': 'no preview'})
            data, ctype = cached
            return self._send(200, data, ctype,
                              [('Cache-Control', 'private, no-store')])
        if path == '/api/items':
            return self._send(200, items_catalog())
        if path == '/api/custom-presets':
            try:
                return self._send(200, custom_presets())
            except Exception as e:
                return self._send(400, {'error': plain_error(e)})
        if path == '/api/built-items':
            try:
                return self._send(200, built_items())
            except Exception as e:
                return self._send(400, {'error': plain_error(e)})
        if path == '/api/injects':
            try:
                return self._send(200, inject_library())
            except Exception as e:
                return self._send(400, {'error': plain_error(e)})
        if path == '/api/package/library':
            try:
                return self._send(200, package_library())
            except Exception as e:
                return self._send(400, {'error': plain_error(e)})
        if path == '/api/package/scan-thumb':
            q = parse_qs(urlsplit(self.path).query)
            staged = SESSION.get('package_scan') or {}
            if (q.get('token') or [''])[0] != staged.get('token'):
                return self._send(404, {'error': 'no scan'})
            for it in staged.get('items') or []:
                if it['id'] == (q.get('id') or [''])[0] and it.get('thumb'):
                    kind = import_package1054.image_type(it['thumb'])
                    if kind:
                        return self._send(200, it['thumb'], kind[0],
                                          [('Cache-Control',
                                            'private, no-store')])
            return self._send(404, {'error': 'no image'})
        if path in ('/api/package/thumb', '/api/package/payload'):
            item_id = (parse_qs(urlsplit(self.path).query).get('id')
                       or [''])[0]
            try:
                if path.endswith('/thumb'):
                    found = import_package1054.item_thumb(
                        _package_root(), item_id)
                    if not found:
                        return self._send(404, {'error': 'no image'})
                    return self._send(200, found[0], found[1],
                                      [('Cache-Control',
                                        'private, no-store')])
                _meta, raw = import_package1054.item_payload(
                    _package_root(), item_id)
                return self._send(200, raw, 'application/octet-stream',
                                  [('Cache-Control',
                                    'private, no-store')])
            except Exception as e:
                return self._send(400, {'error': plain_error(e)})
        if path == '/api/servers':
            try:
                return self._send(200, servers_state())
            except Exception as e:
                return self._send(400, {'error': plain_error(e)})
        if path == '/api/servers/image':
            # Runtime-fetched from the server's own site, cached on
            # this PC; 404 -> the UI shows a letter tile.
            q = parse_qs(urlsplit(self.path).query)
            found = SERVER_IMAGES.get(
                (q.get('address') or [''])[0],
                (q.get('site') or [None])[0],
                [x for x in (q.get('sites') or [''])[0].split(',')
                 if x])
            if not found:
                return self._send(404, {'error': 'no image'})
            return self._send(200, found[0], found[1],
                              [('Cache-Control', 'private, max-age=86400'),
                               ('X-Server-Image-Source', found[2])])
        if path == '/api/powers':
            try:
                return self._send(200, powers_state())
            except Exception as e:
                return self._send(400, {'error': plain_error(e)})
        if path == '/api/backups':
            return self._send(200, list_backups())
        if path == '/api/packs':
            try:
                return self._send(200, list_packs())
            except Exception as e:
                return self._send(400, {'error': plain_error(e)})
        if path == '/api/settings-diagnostic':
            try:
                return self._send(200, settings_diagnostic())
            except Exception as e:
                return self._send(400, {'error': plain_error(e)})
        if path in ('/api/addon-items', '/api/experiments', '/api/packs/conflicts'):
            try:
                return self._send(200, {'/api/addon-items': addon_items,
                                        '/api/experiments': experiments,
                                        '/api/packs/conflicts': pack_conflicts}[path]())
            except Exception as e:
                return self._send(400, {'error': plain_error(e)})
        if path == '/api/state':
            return self._send(200, public_state())
        if path == '/api/progress':
            # 1.0.14: polled by the UI while an action is busy.
            return self._send(200, get_progress())
        return self._send(404, {'error': 'not found'})
    def do_POST(self):
        if not self._auth_ok(): return self._send(403, {'error': 'forbidden'})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get('Content-Length', 0))) or b'{}')
        except Exception:
            body = {}
        path = self.path.split('?')[0]
        try:
            with LOCK:
                if path == '/api/open-xbox-app':
                    if os.name != 'nt': raise ValueError('The Xbox app opens on Windows. Sign in there, then check the account here.')
                    os.startfile(r'shell:AppsFolder\Microsoft.GamingApp_8wekyb3d8bbwe!Microsoft.Xbox.App')
                    result = {'ok': True}
                elif path == '/api/navigate': result = navigate(body.get('step', ''))
                elif path == '/api/sign-in': result = sign_in()
                elif path == '/api/choose-game': result = {'worlds': choose_game(body.get('index'))}
                elif path == '/api/download': result = {'world': download_world(body.get('container', ''))}
                elif path == '/api/world/delete': result = delete_world(body.get('container', ''), body.get('confirmed') is True)
                elif path == '/api/edit': result = {'changes': preview_edit(body.get('options'))}
                elif path == '/api/send': result = send_back(body.get('confirmed') is True)
                elif path == '/api/send-pending': result = send_pending(body.get('confirmed') is True, body.get('options'))
                elif path == '/api/import/preview': result = preview_import(body.get('data', ''))
                elif path == '/api/import/send': result = send_import(body.get('confirmed') is True)
                elif path == '/api/seeds/add-preview': result = preview_seeded_world(body)
                elif path == '/api/seeds/send': result = send_seeded(body.get('confirmed') is True)
                elif path == '/api/moblab/preview': result = preview_moblab(body)
                elif path == '/api/moblab/send': result = send_import(body.get('confirmed') is True)
                elif path == '/api/moblab/entity-preview': result = preview_entity_experimental(body)
                elif path == '/api/packs/remove': result = remove_pack_preview(body)
                elif path == '/api/packs/send': result = send_import(body.get('confirmed') is True)
                elif path == '/api/painting/preview': result = preview_painting(body)
                elif path == '/api/disc/preview': result = preview_disc(body)
                elif path == '/api/structure/preview': result = preview_structure(body)
                elif path == '/api/structure/send': result = send_import(body.get('confirmed') is True)
                elif path == '/api/import/detect': result = preview_import_queue(body)
                elif path == '/api/import/apply': result = apply_import_queue(body)
                elif path == '/api/package/scan': result = scan_package(body)
                elif path == '/api/package/confirm': result = confirm_package(body)
                elif path == '/api/package/cancel': result = cancel_package(body)
                elif path == '/api/package/delete': result = delete_package_item(body)
                elif path == '/api/package/apply': result = apply_package_item(body)
                elif path == '/api/servers/check': result = servers_check(body)
                elif path == '/api/servers/join': result = servers_join(body)
                elif path == '/api/servers/stop': result = {'proxy': SERVER_PROXY.stop()}
                elif path == '/api/servers/custom': result = {'stored': SERVER_STORE.save_custom(body)}
                elif path == '/api/servers/custom/delete': result = {'stored': SERVER_STORE.delete_custom(body)}
                elif path == '/api/servers/favorite': result = {'stored': SERVER_STORE.toggle_favorite(body)}
                elif path == '/api/give-items': result = preview_give_items(body)
                elif path == '/api/powers': result = preview_powers(body)
                elif path == '/api/all-players-saved':
                    result = preview_all_players_saved(body)
                elif path == '/api/injects': result = save_inject(body)
                elif path == '/api/injects/delete': result = delete_inject(body)
                elif path == '/api/built-items': result = save_built_item(body)
                elif path == '/api/built-items/delete': result = delete_built_item(body)
                elif path == '/api/custom-presets': result = save_custom_preset(body)
                elif path == '/api/custom-presets/delete': result = delete_custom_preset(body)
                elif path == '/api/experiments': result = preview_experiments(body)
                elif path == '/api/packs/reorder': result = preview_reorder(body)
                elif path == '/api/world/rename': result = preview_rename(body)
                elif path == '/api/world/icon': result = preview_icon(body)
                elif path == '/api/world/duplicate': result = preview_duplicate(body)
                elif path == '/api/backups/schedule': result = set_backup_schedule(body.get('minutes', 0))
                elif path == '/api/backups/snapshot': result = snapshot_backup()
                elif path == '/api/backups/restore': result = restore_preview(body.get('name', ''), as_new=body.get('asNew') is True)
                elif path == '/api/update/check':
                    UPDATER.check_now(); result = {'update': UPDATER.public()}
                elif path == '/api/update/install':
                    updater.request_apply(UPDATER.dir, UPDATER.public().get('latest'))
                    result = {'restart': True}
                elif path == '/api/update/rollback':
                    result = {'rolledBackTo': updater.request_rollback(UPDATER.dir), 'restart': True}
                elif path == '/api/quit':
                    SERVER_PROXY.stop()
                    threading.Thread(target=lambda: os._exit(0), daemon=True).start()
                    result = {'bye': True}
                else:
                    return self._send(404, {'error': 'not found'})
            STATE['error'] = None
            finish_progress()
            return self._send(200, {**result, 'state': public_state()})
        except Exception as e:
            # 1.0.14: every failed call is logged to wockcraft.log with
            # its traceback, and the error text is never empty -- the
            # UI shows it in a toast + status text, with the log path.
            STATE['error'] = plain_error(e)
            finish_progress(error=STATE['error'])
            log_error(e)
            return self._send(400, {'error': plain_error(e), 'state': public_state()})

def main():
    DATA.mkdir(parents=True, exist_ok=True)
    if os.environ.get('WOCKCRAFT_LIFELINE') == 'stdin':
        threading.Thread(target=lambda: (sys.stdin.read(), os._exit(0)), daemon=True).start()
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    log('Wockcraft %s on http://%s:%d' % (VERSION, HOST, PORT))
    if not os.environ.get('WOCKCRAFT_NO_BROWSER') and '--no-browser' not in sys.argv:
        import webbrowser; webbrowser.open('http://%s:%d' % (HOST, PORT))
    server.serve_forever()

if __name__ == '__main__':
    main()
