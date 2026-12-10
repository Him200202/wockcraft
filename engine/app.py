# Wockcraft - GNU GPL v3; see LICENSE. Based on Save Garage by NotHGM
# (https://github.com/NotHGM/save-garage). Not affiliated with Mojang or Microsoft.
"""Wockcraft engine: Xbox-only Minecraft Bedrock cloud world editor.

Flow: Connect -> Sign in (Windows Xbox app broker) -> Download world
(timestamped backup first) -> Edit level.dat quick options -> Send back
(typed UPLOAD confirmation, lock, upload, commit, index update,
read-back verify, release lock). Any unexpected world/container layout
stops plain-words with nothing uploaded.
"""
import base64
import json
import os
import sys
import threading
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = '1.0.3'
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
STATE = {'stage': 'connect', 'identity': None, 'worlds': [], 'selected': None,
         'backup': None, 'changes': [], 'error': None, 'supported': os.name == 'nt'}
SESSION = {'broker': None, 'storage': None, 'target': None, 'manifest': None,
           'etag': None, 'container': None, 'level_atom': None, 'edited': None}

try:
    from . import minecraft, moblab, updater, worldtools
    from .xbox_cloud import discovery, native_bridge
    from .xbox_cloud.common import ToolError, canonical, require_minecraft, sha
    from .xbox_cloud.storage import Storage, atoms_of, rebuild_manifest, reference_fingerprint
    from .xbox_cloud.transport import Transport
except ImportError:  # run as script
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from engine import minecraft, moblab, updater, worldtools
    from engine.xbox_cloud import discovery, native_bridge
    from engine.xbox_cloud.common import ToolError, canonical, require_minecraft, sha
    from engine.xbox_cloud.storage import Storage, atoms_of, rebuild_manifest, reference_fingerprint
    from engine.xbox_cloud.transport import Transport

UPDATER = updater.Updater(VERSION, updater.detect(ROOT, VERSION, DESKTOP))
try:
    updater.record_current(UPDATER.dir, UPDATER.layout)
except Exception:
    pass

def log(msg):
    print('[Wockcraft]', msg, flush=True)

def broker_for(target=None):
    return native_bridge.start(target, data_dir=DATA / 'xbox-cloud',
                               scripts_dir=Path(__file__).parent / 'xbox_cloud' / 'windows', log=log)

def sign_in():
    if os.name != 'nt':
        raise ToolError('Xbox cloud worlds need Windows with the Xbox app signed in.')
    broker = broker_for()
    try:
        games = [g for g in discovery.discover(broker) if g['ready']]
        if not games:
            raise ToolError('Minecraft was not found in this Xbox account history.')
        target = require_minecraft(games[0]['target'])
        identity = {'gamertag': broker.state.get('gamertag', ''), 'xuid': broker.state['xuid']}
    finally:
        broker.close()
    broker = broker_for(target)
    try:
        storage = Storage(Transport(broker), native_bridge.NativeIdentity(broker), target)
        containers, _pages = storage.list_containers()
    except Exception:
        broker.close(); raise
    SESSION.update(broker=broker, storage=storage, target=target)
    worlds = []
    for c in containers:
        worlds.append({'container': c.get('fileName'), 'displayName': c.get('displayName') or c.get('fileName')})
    STATE.update(stage='download', identity=identity, worlds=worlds, error=None)
    return worlds

def find_level_atom(manifest):
    """The level.dat atom, or fail-safe stop. Layout varies; never guess."""
    names = [a['name'] for a in atoms_of(manifest)]
    exact = [n for n in names if n == 'level.dat' or n.endswith('/level.dat')]
    if len(exact) != 1:
        raise ToolError('This world layout is not recognised (level.dat atoms: %s). '
                        'Nothing was uploaded.' % (', '.join(names[:12]) or 'none'))
    return next(a for a in atoms_of(manifest) if a['name'] == exact[0])

def download_world(container_name):
    storage = SESSION['storage']
    if not storage:
        raise ToolError('Sign in first.')
    manifest, response = storage.manifest(container_name)
    level = find_level_atom(manifest)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    backup = DATA / 'backups' / (stamp + '-' + container_name.replace(',', '_').replace('/', '_'))
    backup.mkdir(parents=True, exist_ok=False)
    inventory = {}
    for atom in atoms_of(manifest):
        data = storage.download(atom['atom'])
        if 'size' in atom and atom['size'] != len(data):
            raise ToolError('Download size mismatch; backup incomplete, nothing was changed.')
        safe = atom['name'].replace('/', '__').replace('\\', '__')
        (backup / safe).write_bytes(data)
        inventory[atom['name']] = {'size': len(data), 'sha256': sha(data)}
    (backup / 'manifest.json').write_text(json.dumps(manifest, indent=2))
    (backup / 'backup.json').write_text(json.dumps(
        {'container': container_name, 'etag': response.headers.get('etag'),
         'atoms': inventory, 'created': stamp}, indent=2))
    level_data = (backup / level['name'].replace('/', '__')).read_bytes()
    summary = minecraft.world_summary(level_data)
    SESSION['files'] = {a['name']: (backup / a['name'].replace('/', '__')).read_bytes() for a in atoms_of(manifest)}
    SESSION.update(manifest=manifest, etag=response.headers.get('etag'),
                   container=container_name, level_atom=level, edited=None,
                   level_data=level_data)
    STATE.update(stage='edit', selected={'container': container_name, **summary},
                 backup=str(backup), changes=[], error=None)
    return STATE['selected']

def preview_edit(options):
    if not SESSION.get('level_data'):
        raise ToolError('Download a world first.')
    edited, changes = minecraft.apply_quick_options(SESSION['level_data'], options or {})
    SESSION['edited'] = edited
    STATE.update(stage='send', changes=changes)
    return changes

def send_back(confirm):
    if confirm != 'UPLOAD':
        raise ToolError('Type UPLOAD to send the edited world back. Nothing was uploaded.')
    storage, manifest = SESSION['storage'], SESSION['manifest']
    if not storage or not SESSION.get('edited'):
        raise ToolError('Nothing edited to send. Nothing was uploaded.')
    name, level = SESSION['container'], SESSION['level_atom']
    edited = SESSION['edited']
    locked = updated = False
    try:
        storage.acquire_lock(); locked = True
        current, response = storage.manifest(name)
        etag = response.headers.get('etag') or SESSION['etag']
        if canonical(current) != canonical(manifest) or (SESSION['etag'] and etag != SESSION['etag']):
            raise ToolError('Cloud world changed since download; download a fresh copy. Nothing was uploaded.')
        new_atom = str(uuid.uuid4()).upper() + ',binary'
        storage.upload_atom(new_atom.split(',')[0], edited, lambda *a, **k: None)
        intended = rebuild_manifest(current, {level['name']: {'atom': new_atom, 'size': len(edited)}})
        again, rr = storage.manifest(name)
        if canonical(again) != canonical(current):
            raise ToolError('Cloud changed while preparing; no index update performed.')
        container = {'fileName': name, 'displayName': name.split(',')[0]}
        updated = True
        storage.update(container, intended, etag)
        returned, _ = storage.manifest(name)
        if reference_fingerprint(returned) != reference_fingerprint(intended):
            raise ToolError('Cloud verification failed after update; backup kept at ' + str(STATE['backup']))
        for atom in atoms_of(returned):
            raw = storage.download(atom['atom'])
            if atom['name'] == level['name'] and sha(raw) != sha(edited):
                raise ToolError('Read-back differs from edited world; backup kept.')
        STATE.update(stage='done', error=None)
        return {'verified': True, 'backup': STATE['backup']}
    finally:
        if locked:
            try: storage.release_lock(uploaded=updated)
            except Exception: pass


def export_world():
    files = SESSION.get('files')
    if not files:
        raise ToolError('Download a world first, then export it.')
    return minecraft.build_mcworld(files)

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
    summary = minecraft.world_summary(files['level.dat'])
    return {'files': len(files), 'bytes': sum(len(v) for v in files.values()), **summary}

def send_import(confirm):
    """Replace the downloaded world's atoms with the imported world.
    New-container creation in Connected Storage is unproven, so import
    targets an existing world container, with its backup already made."""
    if confirm != 'UPLOAD':
        raise ToolError('Type UPLOAD to replace this world with the imported one. Nothing was uploaded.')
    storage, manifest, files = SESSION['storage'], SESSION['manifest'], SESSION.get('pending_files') or SESSION.get('import_files')
    if not storage or not files or not SESSION.get('container'):
        raise ToolError('Download a world and choose an import file first. Nothing was uploaded.')
    if not STATE.get('backup'):
        raise ToolError('No backup exists for this world; import refused.')
    minecraft.validate_world_files(files)
    name = SESSION['container']
    locked = updated = False
    try:
        storage.acquire_lock(); locked = True
        current, response = storage.manifest(name)
        etag = response.headers.get('etag') or SESSION['etag']
        if canonical(current) != canonical(manifest):
            raise ToolError('Cloud world changed since download; download a fresh copy. Nothing was uploaded.')
        atoms = []
        for fname in sorted(files):
            new_atom = str(uuid.uuid4()).upper() + ',binary'
            storage.upload_atom(new_atom.split(',')[0], files[fname], lambda *a, **k: None)
            atoms.append({'name': fname, 'atom': new_atom, 'size': len(files[fname])})
        intended = {'atoms': atoms}
        again, _rr = storage.manifest(name)
        if canonical(again) != canonical(current):
            raise ToolError('Cloud changed while preparing; no index update performed.')
        container = {'fileName': name, 'displayName': name.split(',')[0]}
        updated = True
        storage.update(container, intended, etag)
        returned, _ = storage.manifest(name)
        if reference_fingerprint(returned) != reference_fingerprint(intended):
            raise ToolError('Cloud verification failed after import; backup kept at ' + str(STATE['backup']))
        for atom in atoms_of(returned):
            raw = storage.download(atom['atom'])
            if sha(raw) != sha(files[atom['name']]):
                raise ToolError('Read-back differs from imported world; backup kept.')
        STATE.update(stage='done', error=None)
        return {'verified': True, 'imported': len(files), 'backup': STATE['backup']}
    finally:
        if locked:
            try: storage.release_lock(uploaded=updated)
            except Exception: pass

def preview_moblab(body):
    if body.get('preset') == 'buffed_boss' and not body.get('experimental_ack'):
        raise ToolError('Buffed boss pack is [experimental]; tick the '
                        'experimental acknowledgement first. Nothing was uploaded.')
    files = SESSION.get('files')
    if not files:
        raise ToolError('Download a world first.')
    if not STATE.get('backup'):
        raise ToolError('No backup exists for this world; Mob Lab refused.')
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
            boss_damage=body.get('boss_damage', 25))
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    SESSION['pending_files'] = new_files
    STATE.update(stage='send', changes=changes)
    return {'changes': changes, 'files': len(new_files)}

def preview_entity_experimental(body):
    if not body.get('experimental_ack'):
        raise ToolError('Direct mob/entity editing is [experimental]; tick '
                        'the experimental acknowledgement first. Nothing was uploaded.')
    if not STATE.get('backup'):
        raise ToolError('No backup exists for this world; [experimental] '
                        'direct mob/entity editing refused.')
    try:
        return {'preview': moblab.experimental_entity_preview(
            health=body.get('health'), custom_name=body.get('custom_name'))}
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))

def catalog():
    path = ROOT / 'WORLD-CATALOG.md'
    entries = moblab.parse_catalog(path.read_text()) if path.exists() else []
    return {'entries': entries,
            'guidance': 'Download fresh from the official creator page per job, '
                        'credit the creator, charge for the import service only. '
                        'Wockcraft does not bundle or host .mcworld files. '
                        'Check terms before a paid job; non-commercial worlds '
                        'need creator permission.'}

def rescue(body):
    if body.get('action') == 'chunk_reset_plan' and not body.get('experimental_ack'):
        raise ToolError('Chunk reset is [experimental]; tick the '
                        'experimental acknowledgement first. Nothing was uploaded.')
    files = SESSION.get('files')
    if not files:
        raise ToolError('Download a world first.')
    action = body.get('action', 'report')
    try:
        if action == 'report':
            return {'report': worldtools.rescue_report(files),
                    'death': worldtools.death_location(files),
                    'seed': worldtools.seed_info(files)}
        if action == 'teleport_spawn':
            if not STATE.get('backup'):
                raise ToolError('No backup exists; rescue refused.')
            new_files, changes = worldtools.teleport_player_to_spawn(files)
            SESSION['pending_files'] = new_files
            STATE.update(stage='send', changes=changes)
            return {'changes': changes}
        if action == 'chunk_reset_plan':
            if not body.get('experimental_ack'):
                raise ToolError('Chunk reset is [experimental]; tick the '
                                'experimental acknowledgement first. Nothing was uploaded.')
            if not STATE.get('backup'):
                raise ToolError('No backup exists; [experimental] chunk reset refused.')
            return {'plan': worldtools.chunk_reset_plan(
                body.get('x', 0), body.get('z', 0),
                body.get('dimension', 0), body.get('radius', 0))}
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    raise ToolError('Unknown rescue action.')

def list_backups():
    base = DATA / 'backups'
    out = []
    if base.exists():
        for d in sorted(base.iterdir(), reverse=True):
            if d.is_dir():
                meta = {}
                try:
                    meta = json.loads((d / 'backup.json').read_text())
                except Exception:
                    pass
                out.append({'name': d.name, 'container': meta.get('container'),
                            'created': meta.get('created'),
                            'atoms': len(meta.get('atoms') or {})})
    return {'backups': out,
            'note': 'Backups are dated and made automatically on every '
                    'download; snapshot makes another dated copy. Wockcraft '
                    'cannot run scheduled backups while closed.'}

def snapshot_backup():
    files = SESSION.get('files')
    if not files or not SESSION.get('container'):
        raise ToolError('Download a world first.')
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    backup = DATA / 'backups' / (stamp + '-snapshot-' +
             SESSION['container'].replace(',', '_').replace('/', '_'))
    backup.mkdir(parents=True, exist_ok=False)
    inventory = {}
    for name, data in files.items():
        (backup / name.replace('/', '__').replace('\\', '__')).write_bytes(data)
        inventory[name] = {'size': len(data), 'sha256': sha(data)}
    (backup / 'backup.json').write_text(json.dumps(
        {'container': SESSION['container'], 'etag': SESSION.get('etag'),
         'atoms': inventory, 'created': stamp}, indent=2))
    return {'backup': str(backup)}

def restore_preview(name):
    """Load a dated backup as pending files; send still needs typed UPLOAD
    and replaces the currently downloaded world container."""
    if not SESSION.get('container') or not SESSION.get('storage'):
        raise ToolError('Sign in and download the target world first.')
    if not STATE.get('backup'):
        raise ToolError('No fresh backup of the target world; restore refused.')
    safe = Path(str(name)).name
    folder = DATA / 'backups' / safe
    if not folder.is_dir():
        raise ToolError('Backup not found.')
    try:
        meta = json.loads((folder / 'backup.json').read_text())
        files = {atom: (folder / atom.replace('/', '__')).read_bytes()
                 for atom in (meta.get('atoms') or {})}
    except Exception:
        raise ToolError('Backup is incomplete; restore refused.')
    try:
        minecraft.validate_world_files(files)
    except minecraft.MinecraftError as e:
        raise ToolError(str(e))
    SESSION['pending_files'] = files
    STATE.update(stage='send', changes=['Restore backup ' + safe])
    return {'changes': STATE['changes'], 'files': len(files)}

def public_state():
    return {**STATE, 'version': VERSION, 'update': UPDATER.public()}

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, code, body, ctype='application/json', extra_headers=None):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(raw)))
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
        if path == '/api/export':
            try:
                data = export_world()
            except Exception as e:
                return self._send(400, {'error': str(e)})
            self.send_response(200)
            self.send_header('Content-Type', 'application/octet-stream')
            self.send_header('Content-Disposition', 'attachment; filename="wockcraft-world.mcworld"')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers(); self.wfile.write(data); return
        if path == '/api/catalog':
            return self._send(200, catalog())
        if path == '/api/backups':
            return self._send(200, list_backups())
        if path == '/api/state':
            return self._send(200, public_state())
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
                elif path == '/api/sign-in': result = {'worlds': sign_in()}
                elif path == '/api/download': result = {'world': download_world(body.get('container', ''))}
                elif path == '/api/edit': result = {'changes': preview_edit(body.get('options'))}
                elif path == '/api/send': result = send_back(body.get('confirm', ''))
                elif path == '/api/import/preview': result = preview_import(body.get('data', ''))
                elif path == '/api/import/send': result = send_import(body.get('confirm', ''))
                elif path == '/api/moblab/preview': result = preview_moblab(body)
                elif path == '/api/moblab/send': result = send_import(body.get('confirm', ''))
                elif path == '/api/moblab/entity-preview': result = preview_entity_experimental(body)
                elif path == '/api/rescue': result = rescue(body)
                elif path == '/api/rescue/send': result = send_import(body.get('confirm', ''))
                elif path == '/api/backups/snapshot': result = snapshot_backup()
                elif path == '/api/backups/restore': result = restore_preview(body.get('name', ''))
                elif path == '/api/update/check':
                    UPDATER.check_now(); result = {'update': UPDATER.public()}
                elif path == '/api/update/install':
                    updater.request_apply(UPDATER.dir, UPDATER.public().get('latest'))
                    result = {'restart': True}
                elif path == '/api/update/rollback':
                    result = {'rolledBackTo': updater.request_rollback(UPDATER.dir), 'restart': True}
                elif path == '/api/quit':
                    threading.Thread(target=lambda: os._exit(0), daemon=True).start()
                    result = {'bye': True}
                else:
                    return self._send(404, {'error': 'not found'})
            STATE['error'] = None
            return self._send(200, {**result, 'state': public_state()})
        except Exception as e:
            STATE['error'] = str(e)
            return self._send(400, {'error': str(e), 'state': public_state()})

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
