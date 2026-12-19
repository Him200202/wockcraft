# Wockcraft 1.0.56: Servers tab -- join popular/custom Bedrock servers
# from Xbox through a LAN NetherNet transfer proxy running on this PC.
#
# The proxy itself is FlowLabsWorks/NetherNetProxy (MIT), pinned to
# v0.2.1 and built in CI (see .github/workflows/build-windows-exe.yml);
# it is NOT reimplemented here. This module only: lists curated/custom
# servers, checks them over /v1/join, writes the proxy config, and
# starts/stops the bundled binary. If the binary is missing (a local
# build without the CI proxy step), Join says so plainly and nothing
# else in Wockcraft is affected.
#
# How joining works (proxy README): the proxy advertises each server
# as a LAN world (UDP 7551). The Xbox joins that LAN world, the proxy
# sends a Transfer packet, and the Xbox reconnects to the real server
# as a remote server with its own identity -- so the console connects
# twice in a row, which is normal. Game traffic then runs directly
# between Xbox and server; the proxy can be stopped once in-game.
# Since Minecraft 26.70 an Xbox needs HTTPS to reach a server, so a
# server that only answers /v1/join over plain HTTP may fail after
# the transfer -- the check below reports exactly which it answered.
import hashlib
import http.client
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urljoin, urlsplit

PROXY_REPO = 'https://github.com/FlowLabsWorks/NetherNetProxy'
PROXY_VERSION = 'v0.2.1'  # pinned; tested by upstream on Xbox 26.70
PROXY_BINARY = 'nethernet-proxy.exe' if os.name == 'nt' else 'nethernet-proxy'

# Curated servers. Addresses from public Bedrock listings/official
# sites, then each one checked live on 2026-12-18 against
# GET /v1/join (HTTPS first, then HTTP) on the listed port: only
# servers that actually answered are listed. 'https' True only
# where HTTPS answered -- Xbox 26.70+ needs HTTPS, so HTTP-only
# servers may fail after the transfer. PikaNetwork, Hyperlands,
# CatCraft, FlameFrags, TrappedMC, EarthVision, Blockdrop,
# UniversoCraft, EaseCation, BrokenLens, PixelParadise, Crafty.gg
# and EarthMC gave no NetherNet answer at their listed Bedrock
# addresses that day, so they are dropped, not guessed. Hypixel
# is Java-only and is never listed. 'site' is the server's own
# website domain, used only to fetch its icon at runtime (see
# fetch_server_image); no logos are bundled in Wockcraft.
def _srv(name, address, site, https, note, image_sites=None):
    # image_sites: other official domains of the same server
    # (store/rules/...) verified 2026-12-18 to serve its real
    # icon when the main site does not. Runtime fetch only.
    return {'name': name, 'address': address, 'port': 19132,
            'site': site, 'https': https, 'note': note,
            'image_sites': image_sites or []}

CURATED = [
    _srv('DonutSMP', 'donutsmp.net', 'donutsmp.net', True,
         'SMP / lifesteal. Answered HTTPS check.',
         image_sites=['rules.donutsmp.net']),
    _srv('AkumaMC', 'bedrock.akumamc.net', 'akumamc.net', False,
         'OP prison / skyblock / gens. HTTP check only.'),
    _srv('ManaCube', 'play.manacube.com', 'manacube.com', True,
         'Skyblock / survival / parkour. Answered HTTPS check.'),
    _srv('InPVP', 'play.inpvp.net', 'inpvp.net', False,
         'Minigames / PvP. HTTP check only.'),
    _srv('OPBlocks', 'bedrock.opblocks.com', 'opblocks.com', False,
         'Skyblock / prison / SMP. HTTP check only.'),
    _srv('Complex', 'mp.mc-complex.com', 'mc-complex.com', True,
         'Skyblock / SMP / factions. Answered HTTPS check.'),
    _srv('Minecadia', 'play.minecadia.com', 'minecadia.com', False,
         'Skyblock / prison. HTTP check only.'),
    _srv('BagelSMP', 'bagelsmp.com', 'bagelsmp.com', False,
         'SMP / economy. HTTP check only.'),
    _srv('TalonMC', 'bedrock.talonmc.net', 'talonmc.net', True,
         'Skyblock / prison / SMP. Answered HTTPS check.'),
    _srv('Zeqa', 'zeqa.net', 'zeqa.net', False,
         'Practice / PvP. HTTP check only.',
         image_sites=['store.zeqa.net']),
    _srv('JartexNetwork', 'bedrock.jartex.fun', 'jartexnetwork.com',
         False, 'BedWars / skyblock / prison. HTTP check only.'),
    _srv('Hoplite', 'hoplite.gg', 'hoplite.gg', False,
         'Battle royale / PvP. HTTP check only.'),
    _srv('FadeCloud', 'play.fadecloud.com', 'fadecloud.com', False,
         'Skyblock / prison / SMP. HTTP check only.'),
    _srv('LemonCloud', 'one.lemoncloud.net', 'lemoncloud.net', False,
         'Skyblock / prison / SMP. HTTP check only.'),
    _srv('SunRealms', 'bedrock.sunrealms.net', 'sunrealms.net', False,
         'Gens / prison / dungeons. HTTP check only.'),
    _srv('Mineplex', 'play.mineplex.com', 'mineplex.com', True,
         'Minigames. Answered HTTPS check.'),
    _srv('VortexNetwork', 'bedrock.vortexnetwork.net',
         'vortexnetwork.net', True,
         'Skyblock / prison. Answered HTTPS check.'),
    _srv('Lifesteal', 'bedrock.lifesteal.net', 'lifesteal.net', False,
         'Lifesteal SMP. HTTP check only.'),
    _srv('CherryCraft', 'mc.cherrycraft.co', 'cherrycraft.co', True,
         'Survival SMP. Answered HTTPS check.'),
    _srv('NetherGames', 'play.nethergames.org', 'nethergames.org', True,
         'BedWars / SkyWars minigames. Answered HTTPS check.'),
    _srv('Advancius', 'play.advancius.net', 'advancius.net', False,
         'Survival / skyblock. HTTP check only.'),
    _srv('SimpleSurvival', 'msl.simplesurvival.gg',
         'simplesurvival.gg', False,
         'Vanilla-style survival. HTTP check only.'),
    _srv('BlockRealms', 'play.blockrealms.net', 'blockrealms.net',
         True, 'Lifesteal / OneBlock. Answered HTTPS check.'),
    _srv('BlossomCraft', 'play.blossomcraft.org', 'blossomcraft.org',
         False, 'Survival SMP. HTTP check only.'),
]

# Already in the game (Play > Servers on Xbox) -- no proxy needed.
# Professor 2026-12-18: only servers with a real image are listed
# (curated and featured); EnchantedMC, MellowCraft and Venity were
# removed after their official sites/store/support domains served
# no usable icon. Custom/favorite servers keep the letter tile.
FEATURED = [
    {'name': 'The Hive', 'site': 'playhive.com'},
    {'name': 'CubeCraft', 'site': 'cubecraft.net'},
    {'name': 'Lifeboat', 'site': 'lbsg.net',
     'image_sites': []},
    {'name': 'Mineville', 'site': 'mineville.gg',
     'image_sites': ['inpvp.net']},
    {'name': 'Galaxite', 'site': 'galaxite.net'},
    {'name': 'Enchanted', 'site': 'enchanted.gg',
     'image_sites': []},
]

_HOST_RE = re.compile(r'^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?$')
_MC_CODE_RE = re.compile(r'§.')


def clean_text(value, limit=80):
    text = _MC_CODE_RE.sub('', str(value or '')).strip()
    return text[:limit]


def validate_server(body):
    """One server dict from the UI, or raise ValueError plain-words."""
    if not isinstance(body, dict):
        raise ValueError('Server details are missing.')
    name = clean_text(body.get('name'), 48)
    address = str(body.get('address') or '').strip().lower()
    if '://' in address or '/' in address or ':' in address \
            or not _HOST_RE.match(address) or '..' in address \
            or len(address) > 253:
        raise ValueError('Enter a server address like play.example.com '
                         '(no http://, no port in the address).')
    try:
        raw_port = body.get('port')
        port = int(19132 if raw_port in (None, '') else raw_port)
    except (TypeError, ValueError):
        raise ValueError('Port must be a number, usually 19132.')
    if not 1 <= port <= 65535:
        raise ValueError('Port must be between 1 and 65535.')
    site = str(body.get('site') or '').strip().lower()
    if site and ('://' in site or '/' in site or ':' in site
                 or not _HOST_RE.match(site) or '..' in site):
        site = ''
    return {'name': name or address, 'address': address, 'port': port,
            'site': site or None,
            'https': body.get('https') is True}


def _join_url(scheme, address, port):
    return '%s://%s:%d/v1/join' % (scheme, address, port)


def check_server(address, port=19132, https_hint=False, opener=None,
                 timeout=5):
    """Live /v1/join check. Tries the hinted scheme first, then the
    other. Returns a plain status dict; never raises for a dead or
    non-NetherNet server."""
    server = validate_server({'address': address, 'port': port})
    address, port = server['address'], server['port']
    # HTTPS first always: Xbox 26.70+ needs it, and the proxy
    # config flag must reflect HTTPS when the server offers it.
    schemes = ['https', 'http']
    errors = []
    for scheme in schemes:
        try:
            req = urllib.request.Request(
                _join_url(scheme, address, port),
                headers={'User-Agent': 'Wockcraft server check'})
            open_fn = opener or urllib.request.urlopen
            with open_fn(req, timeout=timeout) as resp:
                raw = resp.read(65536)
            info = json.loads(raw.decode('utf-8', 'replace'))
            if not isinstance(info, dict) or 'name' not in info:
                errors.append('%s: answered, but not server info' % scheme)
                continue
            return {'online': True, 'scheme': scheme,
                    'https': scheme == 'https',
                    'name': clean_text(info.get('name')),
                    'version': clean_text(info.get('version'), 24),
                    'players': info.get('players'),
                    'maxPlayers': info.get('maxPlayers'),
                    'detail': 'Online — %s/%s players, Minecraft %s, '
                              'answered over %s.' % (
                                  info.get('players'),
                                  info.get('maxPlayers'),
                                  clean_text(info.get('version'), 24)
                                  or 'unknown version',
                                  scheme.upper())}
        except urllib.error.HTTPError as e:
            errors.append('%s: HTTP %d' % (scheme, e.code))
        except Exception as e:
            errors.append('%s: %s' % (scheme, type(e).__name__))
    return {'online': False, 'scheme': None, 'https': False,
            'detail': 'No NetherNet answer (%s). It may be offline, '
                      'not a Bedrock server, or not on this port.'
                      % '; '.join(errors)}


# --- Server images -------------------------------------------------
# Fetched at runtime from the server's OWN website (favicon, then
# apple-touch-icon, then the homepage's icon links / og:image),
# validated by magic bytes, and cached on this PC only. No server
# logos are bundled in the Wockcraft repo or zip. No image found
# means the UI shows a plain initial-letter tile -- never fake art.
IMAGE_MAX = 512 * 1024
IMAGE_TTL = 7 * 24 * 3600       # re-fetch a cached icon weekly
IMAGE_MISS_TTL = 24 * 3600      # retry a miss daily, not every open
_IMAGE_MAGIC = [
    (b'\x89PNG\r\n\x1a\n', 'image/png', '.png'),
    (b'\xff\xd8\xff', 'image/jpeg', '.jpg'),
    (b'GIF87a', 'image/gif', '.gif'),
    (b'GIF89a', 'image/gif', '.gif'),
    (b'\x00\x00\x01\x00', 'image/x-icon', '.ico'),
    (b'\x00\x00\x02\x00', 'image/x-icon', '.ico'),
]
_SITE_PREFIXES = ('play', 'bedrock', 'mc', 'mp', 'msl', 'one', 'www',
                  'join', 'hub', 'go', 'best', 'geo', 'asia', 'br',
                  'fun', 'mcsl', 'ms')


def image_type(data):
    """(content type, extension) for real image bytes, else None.
    Magic bytes only -- an HTML error page named .ico is refused.
    SVG is refused on purpose (it can carry script)."""
    data = bytes(data or b'')
    if len(data) < 32 or len(data) > IMAGE_MAX:
        return None
    for magic, ctype, ext in _IMAGE_MAGIC:
        if data.startswith(magic):
            # Refuse truncated downloads (a partial PNG will not
            # render): each format must carry its end marker.
            if ctype == 'image/png' and b'IEND' not in data[-16:]:
                return None
            if ctype == 'image/jpeg' and not data.endswith(
                    b'\xff\xd9'):
                return None
            if ctype == 'image/gif' and not data.endswith(b';'):
                return None
            return ctype, ext
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        if int.from_bytes(data[4:8], 'little') + 8 > len(data):
            return None
        return 'image/webp', '.webp'
    return None


def site_for(address, site=None):
    """Website domain for a server address: the curated 'site' when
    known, else the address with a join-prefix subdomain stripped
    (bedrock.example.com -> example.com)."""
    site = str(site or '').strip().lower()
    if site and _HOST_RE.match(site) and '..' not in site:
        return site
    host = str(address or '').strip().lower()
    if not _HOST_RE.match(host) or '..' in host:
        return None
    labels = host.split('.')
    if len(labels) > 2 and labels[0] in _SITE_PREFIXES:
        labels = labels[1:]
    return '.'.join(labels)


def _read_capped(resp, cap):
    # IncompleteRead propagates: a truncated image must be
    # retried/refused, never cached as if whole.
    return resp.read(cap + 1)


def _fetch_bytes(url, opener, timeout, cap=IMAGE_MAX):
    req = urllib.request.Request(url, headers={
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                      'Wockcraft server image',
        'Accept': 'image/*,*/*;q=0.5'})
    open_fn = opener or urllib.request.urlopen
    last = None
    for _attempt in range(2):
        try:
            with open_fn(req, timeout=timeout) as resp:
                return _read_capped(resp, cap)
        except (http.client.IncompleteRead,
                http.client.RemoteDisconnected) as e:
            last = e
    raise last


def _homepage_image_urls(site, opener, timeout, scheme=None):
    """Icon links + og:image from the server's homepage, in order."""
    for scheme in ((scheme,) if scheme else ('https', 'http')):
        try:
            raw = _fetch_bytes('%s://%s/' % (scheme, site), opener,
                               timeout, cap=1024 * 1024)
        except Exception:
            continue
        html = raw.decode('utf-8', 'replace')
        base = '%s://%s/' % (scheme, site)
        urls = []
        for tag in re.findall(r'<link[^>]+>', html, re.I):
            if not re.search(r'rel=["\'][^"\']*icon', tag, re.I):
                continue
            m = re.search(r'href=["\']([^"\']+)', tag, re.I)
            if m:
                urls.append(urljoin(base, m.group(1)))
        for pat in (r'(?:property|name)=["\'](?:og:image|'
                    r'twitter:image|msapplication-TileImage)["\']'
                    r'[^>]*content=["\']([^"\']+)',
                    r'content=["\']([^"\']+)["\'][^>]*'
                    r'(?:property|name)=["\'](?:og:image|'
                    r'twitter:image)'):
            for m in re.finditer(pat, html, re.I):
                urls.append(urljoin(base, m.group(1)))
        for tag in re.findall(r'<link[^>]+>', html, re.I):
            if re.search(r'rel=["\'][^"\']*manifest', tag, re.I):
                m = re.search(r'href=["\']([^"\']+)', tag, re.I)
                if m:
                    urls.append(urljoin(base, m.group(1)))
        for m in re.finditer(
                r'<img[^>]+src=["\']([^"\']*(?:logo|icon)'
                r'[^"\']*)', html, re.I):
            urls.append(urljoin(base, m.group(1)))
        out = []
        for u in urls:
            if urlsplit(u).scheme in ('http', 'https') \
                    and u not in out:
                out.append(u)
        return out[:10]
    return []


def fetch_server_image(site, opener=None, timeout=6):
    """(bytes, content type, source url) from the server's own
    site, or None. HTTPS first (icon paths, then homepage icon
    links / og:image / manifest / logo), then HTTP."""
    if not site or not _HOST_RE.match(site):
        return None
    sites = [site] if site.startswith('www.') else [site,
                                                    'www.' + site]
    paths = ('/favicon.ico', '/apple-touch-icon.png',
             '/apple-touch-icon-precomposed.png', '/favicon.png',
             '/icon.png', '/logo.png',
             '/android-chrome-192x192.png',
             '/android-chrome-512x512.png')
    seen = set()

    def try_url(url):
        if url in seen:
            return None
        seen.add(url)
        try:
            data = _fetch_bytes(url, opener, timeout)
        except Exception:
            return None
        kind = image_type(data)
        if kind:
            return data, kind[0], url
        if urlsplit(url).path.endswith(
                ('.webmanifest', 'manifest.json')):
            try:
                manifest = json.loads(data.decode('utf-8',
                                                  'replace'))
                for icon in manifest.get('icons') or []:
                    if isinstance(icon, dict) and icon.get('src'):
                        found = try_url(urljoin(url, icon['src']))
                        if found:
                            return found
            except Exception:
                pass
        return None

    for scheme in ('https', 'http'):
        for host in sites:
            for path in paths:
                found = try_url('%s://%s%s' % (scheme, host, path))
                if found:
                    return found
            for url in _homepage_image_urls(host, opener, timeout,
                                            scheme=scheme):
                found = try_url(url)
                if found:
                    return found
    return None


def fetch_server_image_any(sites, opener=None, timeout=6):
    """First real image from any of the server's own official
    sites, in order, or None."""
    for site in sites or []:
        if site and _HOST_RE.match(site) and '..' not in site:
            found = fetch_server_image(site, opener=opener,
                                       timeout=timeout)
            if found:
                return found
    return None


class ServerImageCache:
    """Runtime-fetched server icons cached on this PC only
    (DATA/server-images). Positive entries live a week, misses a
    day. The source URL is kept in the sidecar meta."""

    def __init__(self, cache_dir, opener=None, clock=None):
        self.dir = Path(cache_dir)
        self._opener = opener
        self._clock = clock or time.time
        self._locks = {}
        self._locks_guard = threading.Lock()

    def _paths(self, site):
        key = hashlib.sha256(site.encode()).hexdigest()[:24]
        return (self.dir / (key + '.img'),
                self.dir / (key + '.json'))

    def _lock_for(self, site):
        with self._locks_guard:
            return self._locks.setdefault(site, threading.Lock())

    def get(self, address, site=None, sites=None):
        """(bytes, content type, source url) or None. sites are
        other official domains of the same server, tried first
        (they are the ones verified to serve the icon)."""
        site = site_for(address, site)
        if not site:
            return None
        alts = [str(x).strip().lower() for x in (sites or [])
                if x and _HOST_RE.match(str(x).strip().lower())
                and '..' not in str(x)][:4]
        key = '|'.join(alts + [site])
        with self._lock_for(key):
            img_path, meta_path = self._paths(key)
            meta = {}
            try:
                meta = json.loads(meta_path.read_text(
                    encoding='utf-8'))
            except Exception:
                meta = {}
            age = self._clock() - float(meta.get('fetched') or 0)
            if meta.get('source') and img_path.is_file() \
                    and age < IMAGE_TTL:
                try:
                    data = img_path.read_bytes()
                    kind = image_type(data)
                    if kind:
                        return data, kind[0], meta['source']
                except Exception:
                    pass
            if meta.get('miss') and age < IMAGE_MISS_TTL:
                return None
            found = fetch_server_image_any(alts + [site],
                                       opener=self._opener)
            self.dir.mkdir(parents=True, exist_ok=True)
            if not found:
                meta_path.write_text(json.dumps(
                    {'site': site, 'miss': True,
                     'fetched': self._clock()}), encoding='utf-8')
                return None
            data, ctype, source = found
            img_path.write_bytes(data)
            meta_path.write_text(json.dumps(
                {'site': site, 'source': source,
                 'fetched': self._clock()}), encoding='utf-8')
            return data, ctype, source



class ServerStore:
    """Custom servers + favorites, saved on this PC only."""

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                return {'custom': data.get('custom') or [],
                        'favorites': data.get('favorites') or []}
        except Exception:
            pass
        return {'custom': [], 'favorites': []}

    def _save(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, indent=1), encoding='utf-8')
        tmp.replace(self.path)

    @staticmethod
    def _key(server):
        return '%s:%d' % (server['address'], server['port'])

    def state(self):
        with self._lock:
            return self._load()

    def save_custom(self, body):
        server = validate_server(body)
        with self._lock:
            data = self._load()
            data['custom'] = [s for s in data['custom']
                              if self._key(s) != self._key(server)]
            data['custom'].append(server)
            self._save(data)
            return data

    def delete_custom(self, body):
        server = validate_server(body)
        with self._lock:
            data = self._load()
            data['custom'] = [s for s in data['custom']
                              if self._key(s) != self._key(server)]
            data['favorites'] = [f for f in data['favorites']
                                 if f != self._key(server)]
            self._save(data)
            return data

    def toggle_favorite(self, body):
        server = validate_server(body)
        key = self._key(server)
        with self._lock:
            data = self._load()
            if key in data['favorites']:
                data['favorites'].remove(key)
            else:
                data['favorites'].append(key)
            self._save(data)
            return data


def proxy_config(servers):
    """NetherNetProxy JSON config. Several worlds announce at once."""
    worlds = []
    for body in servers:
        s = validate_server(body)
        worlds.append({'name': s['name'], 'host': s['address'],
                       'port': s['port'], 'https': s['https']})
    if not worlds:
        raise ValueError('Pick at least one server first.')
    return {'bind': ':7551', 'worlds': worlds}


def find_proxy(root, environ=None):
    """Bundled proxy binary, or None. CI puts it in _internal next to
    the engine data; a dev build may point WOCKCRAFT_NETHERNET_PROXY
    at one. Never downloads anything."""
    environ = os.environ if environ is None else environ
    candidates = []
    override = environ.get('WOCKCRAFT_NETHERNET_PROXY')
    if override:
        candidates.append(Path(override))
    root = Path(root)
    candidates += [root / PROXY_BINARY,
                   root / '_internal' / PROXY_BINARY,
                   root.parent / PROXY_BINARY,
                   root / 'build_out' / 'proxy' / PROXY_BINARY]
    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except Exception:
            continue
    return None


class ProxyManager:
    """Starts/stops the bundled NetherNetProxy. One proxy announces
    every chosen server at once; Join again replaces the set."""

    def __init__(self, root, data_dir, popen=None):
        self.root = Path(root)
        self.data_dir = Path(data_dir)
        self._popen = popen or subprocess.Popen
        self._proc = None
        self._servers = []
        self._lock = threading.Lock()

    def status(self):
        with self._lock:
            running = self._proc is not None and self._proc.poll() is None
            if not running:
                self._proc = None
                self._servers = []
            binary = find_proxy(self.root)
            return {'running': running,
                    'servers': list(self._servers),
                    'proxyFound': binary is not None,
                    'proxyVersion': PROXY_VERSION,
                    'detail': ('Advertising %s on your LAN. On Xbox: '
                               'Play > Worlds > LAN Games, tap the '
                               'server. It connects twice — that is '
                               'normal.' % ', '.join(
                                   s['name'] for s in self._servers))
                    if running else
                    ('Proxy ready. Pick a server and press Join.'
                     if binary else
                     'Server proxy is missing from this build, so '
                     'Join cannot work here. Reinstall the full '
                     'Wockcraft download.')}

    def start(self, servers):
        config = proxy_config(servers)
        binary = find_proxy(self.root)
        if binary is None:
            raise ValueError('Server proxy is missing from this build, '
                             'so Join cannot work here. Reinstall the '
                             'full Wockcraft download.')
        with self._lock:
            self._stop_locked()
            self.data_dir.mkdir(parents=True, exist_ok=True)
            config_path = self.data_dir / 'nethernet-proxy-config.json'
            config_path.write_text(json.dumps(config, indent=1),
                                   encoding='utf-8')
            log_path = self.data_dir / 'nethernet-proxy.log'
            log_file = open(log_path, 'ab')
            try:
                proc = self._popen(
                    [str(binary), '-config', str(config_path)],
                    stdout=log_file, stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL, cwd=str(self.data_dir))
                log_file.close()  # child keeps its own handle
            except OSError as e:
                log_file.close()
                raise ValueError('Could not start the server proxy: %s'
                                 % e)
            # Give it a moment: a bad config / busy UDP 7551 exits
            # straight away, and that must be said now, not discovered
            # on the Xbox.
            for _ in range(12):
                if proc.poll() is not None:
                    break
                time.sleep(0.05)
            if proc.poll() is not None:
                tail = ''
                try:
                    tail = log_path.read_bytes()[-600:].decode(
                        'utf-8', 'replace').strip()
                except Exception:
                    pass
                raise ValueError(
                    'Server proxy stopped straight away (UDP 7551 may '
                    'already be in use). %s' % tail)
            self._proc = proc
            self._servers = [{'name': w['name'], 'address': w['host'],
                              'port': w['port'], 'https': w['https']}
                             for w in config['worlds']]
            return self._status_locked()

    def _status_locked(self):
        return {'running': self._proc is not None
                and self._proc.poll() is None,
                'servers': list(self._servers),
                'proxyFound': True, 'proxyVersion': PROXY_VERSION,
                'detail': 'Advertising %s on your LAN. On Xbox: Play > '
                          'Worlds > LAN Games, tap the server. It '
                          'connects twice — that is normal.'
                          % ', '.join(s['name'] for s in self._servers)}

    def _stop_locked(self):
        proc, self._proc, self._servers = self._proc, None, []
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def stop(self):
        with self._lock:
            self._stop_locked()
            return {'running': False, 'servers': [],
                    'proxyFound': find_proxy(self.root) is not None,
                    'proxyVersion': PROXY_VERSION,
                    'detail': 'Proxy stopped. Servers no longer show '
                              'in LAN Games.'}
