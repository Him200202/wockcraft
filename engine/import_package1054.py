# Wockcraft - GNU GPL v3; see LICENSE. Based on Save Garage by NotHGM
# (https://github.com/NotHGM/save-garage). Not affiliated with Mojang or Microsoft.
"""1.0.54 Import Package: one zip of the user's own packages -> library.

Scan first, writes nothing. Items are classified by content,
recursively: worlds, behavior/resource packs, addons (nested packs),
structures, script injects, custom paintings/discs. Thumbnails are
real images extracted from the package only -- pack_icon.png,
world_icon.jpeg/png, or a loose preview/screenshot matched by folder
or name. No image in the package means a plain placeholder in the UI,
never a generated or guessed picture. Confirm saves payloads +
thumbnails under the app data folder; the library persists across
restarts. Skin packs and Java mods are refused plainly.
"""
import hashlib
import io
import json
import re
import shutil
import zipfile
from pathlib import Path

from . import minecraft, moblab, powers1049
from .minecraft import MinecraftError

MAX_INPUT = 200 * 1024 * 1024        # same as existing import
MAX_FILES = 20000                    # same as moblab pack guard
MAX_UNCOMPRESSED = 500 * 1024 * 1024  # zip-bomb guard, same as packs
MAX_DEPTH = 4
MAX_ITEMS = 500
IMAGE_MAX = 5 * 1024 * 1024          # same cap as world icon / preview
JAVA_REFUSAL = ('Java mods do not run on Xbox Bedrock. Nothing was '
                'added for that file.')
LABELS = {'world': 'World', 'behavior': 'Behavior pack',
          'resource': 'Resource pack', 'addon': 'Addon',
          'structure': 'Structure', 'script': 'Script inject',
          'painting': 'Custom painting', 'disc': 'Custom disc'}
_IMAGE_MAGIC = ((b'\x89PNG\r\n\x1a\n', 'image/png', '.png'),
                (b'\xff\xd8\xff', 'image/jpeg', '.jpg'),
                (b'GIF8', 'image/gif', '.gif'),
                (b'BM', 'image/bmp', '.bmp'))


def image_type(data):
    """(content type, extension) for real image bytes, else None.
    Magic bytes only; a renamed text file is not an image."""
    data = bytes(data or b'')
    if not data or len(data) > IMAGE_MAX:
        return None
    for magic, ctype, ext in _IMAGE_MAGIC:
        if data.startswith(magic):
            return ctype, ext
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp', '.webp'
    return None


def _unsafe(name):
    return (not name or name.startswith('/') or '\\' in name
            or '..' in name.split('/') or ':' in name.split('/')[0]
            or any(ord(c) < 32 for c in name))


def _stem(path):
    base = path.rsplit(' > ', 1)[-1].rsplit('/', 1)[-1]
    return base.rsplit('.', 1)[0] if '.' in base else base


def _zip_bytes(files):
    # 1.0.55: ZIP_STORED -- these payloads are only ever unzipped again
    # (moblab.read_pack / library apply), so recompressing subfolder
    # payloads on scan was pure waste.  Same entries, same order.
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_STORED) as z:
        for name in sorted(files):
            z.writestr(name, files[name])
    return buf.getvalue()


def _item(kind, name, payload, payload_name, source, files=1,
          description='', version='', uuids=(), packs=(), thumb=None,
          thumb_source=''):
    digest = hashlib.sha256(payload).hexdigest()
    return {'id': digest[:16], 'kind': kind, 'label': LABELS[kind],
            'name': str(name or LABELS[kind])[:120],
            'description': str(description or '')[:300],
            'version': str(version or ''), 'size': len(payload),
            'files': files, 'source': source, 'hash': digest,
            'uuids': list(uuids), 'packs': list(packs),
            'payload': payload, 'payload_name': payload_name,
            'thumb': thumb, 'thumb_source': thumb_source}


def _plain_text(value):
    """Manifest name/description, only when it is real text and not a
    lang key like pack.name that would show as gibberish."""
    if not isinstance(value, str):
        return ''
    value = value.strip()
    if re.fullmatch(r'[a-z0-9_.-]+\.[a-z0-9_.-]+', value) and ' ' not in value:
        return ''
    return value


def _pack_meta(packs):
    return [{'uuid': p['uuid'], 'name': p['name'], 'kind': p['kind'],
             'version': p['version'],
             'subpacks': p.get('subpacks') or []} for p in packs]


def _pack_item(packs, payload, payload_name, source, force_addon=False):
    if len(packs) == 1 and not force_addon:
        p = packs[0]
        kind = p['kind']
        name = _plain_text(p.get('header_name')) or p['name']
        version = '.'.join(str(v) for v in p['version'])
        desc = ''
        try:
            man = moblab._bedrock_json(p['files']['manifest.json'])[0]
            desc = _plain_text((man.get('header') or {}).get('description'))
        except Exception:
            pass
        thumb, tsrc = None, ''
        icon = p['files'].get('pack_icon.png')
        if icon and image_type(icon):
            thumb, tsrc = icon, 'pack_icon.png'
        return _item(kind, name, payload, payload_name, source,
                     files=len(p['files']), description=desc,
                     version=version, uuids=[p['uuid']],
                     packs=_pack_meta(packs), thumb=thumb,
                     thumb_source=tsrc)
    name = _stem(payload_name) or 'Addon'
    thumb, tsrc = None, ''
    for p in packs:
        icon = p['files'].get('pack_icon.png')
        if icon and image_type(icon):
            thumb, tsrc = icon, 'pack_icon.png'
            break
    return _item('addon', name, payload, payload_name, source,
                 files=sum(len(p['files']) for p in packs),
                 description=' + '.join(p['name'] for p in packs),
                 uuids=[p['uuid'] for p in packs],
                 packs=_pack_meta(packs), thumb=thumb, thumb_source=tsrc)


def _world_item(files, payload, payload_name, source):
    minecraft.validate_world_files(files)
    name = ''
    if 'levelname.txt' in files:
        try:
            name = files['levelname.txt'].decode('utf-8-sig').strip()
        except Exception:
            pass
    summary = {}
    try:
        summary = minecraft.world_summary(files['level.dat'])
    except Exception:
        pass
    name = name or summary.get('levelName') or _stem(payload_name) or 'World'
    version = ''
    current = summary.get('current') or {}
    if current.get('baseGameVersion'):
        version = str(current['baseGameVersion'])
    thumb, tsrc = None, ''
    for cand in ('world_icon.jpeg', 'world_icon.jpg', 'world_icon.png'):
        if cand in files and image_type(files[cand]):
            thumb, tsrc = files[cand], cand
            break
    return _item('world', name, payload, payload_name, source,
                 files=len(files), version=version, thumb=thumb,
                 thumb_source=tsrc)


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


class _Scan:
    def __init__(self):
        self.items = []
        self.refused = []
        self.unreadable = []
        self.budget = {'files': 0, 'bytes': 0}

    def refuse(self, source, reason):
        self.refused.append({'name': source, 'reason': reason})

    def unread(self, source, reason):
        self.unreadable.append({'name': source, 'reason': reason})


def _read_archive(scan, data, source):
    """{path: bytes} for one zip, guards applied. Unsafe entries are
    reported and skipped; zip-bomb caps refuse the whole package."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        scan.unread(source, 'That zip could not be opened.')
        return None
    entries = {}
    for info in z.infolist():
        if info.is_dir():
            continue
        name = info.filename.replace('\\', '/')
        while name.startswith('./'):
            name = name[2:]
        parts = name.split('/')
        if '__MACOSX' in parts or parts[-1] == '.DS_Store':
            continue
        scan.budget['files'] += 1
        scan.budget['bytes'] += max(0, info.file_size)
        if scan.budget['files'] > MAX_FILES:
            raise MinecraftError('Package has over %d files. Nothing '
                                 'was added.' % MAX_FILES)
        if scan.budget['bytes'] > MAX_UNCOMPRESSED:
            raise MinecraftError('Package uncompresses to over 500 MB '
                                 '(zip-bomb guard). Nothing was added.')
        if _unsafe(name):
            scan.unread(source + ' > ' + name,
                        'Unsafe path in zip; skipped.')
            continue
        if name in entries:
            scan.unread(source + ' > ' + name,
                        'Duplicate path in zip; first copy kept.')
            continue
        try:
            raw = z.read(info)
        except Exception:
            scan.unread(source + ' > ' + name,
                        'Could not be read (corrupt or password-protected).')
            continue
        if len(raw) != info.file_size:
            scan.unread(source + ' > ' + name,
                        'Size does not match its zip entry; skipped.')
            continue
        entries[name] = raw
    return entries


def _roots(entries, leaf):
    """Shallowest folders holding `leaf`, nested ones claimed by them."""
    found = sorted({n[:-len(leaf)] for n in entries
                    if n == leaf or n.endswith('/' + leaf)},
                   key=lambda p: (p.count('/'), p))
    roots = []
    for root in found:
        if not any(root.startswith(r) and root != r for r in roots):
            roots.append(root)
    return roots


def _match_images(scan, items, images):
    """Loose images matched by folder/name become thumbnails; the
    rest are custom paintings. A matched preview/screenshot beats a
    pack/world icon; an unmatched image is never forced onto a card."""
    used = set()
    for path, raw, *_ok in images:
        if not image_type(raw):
            scan.unread(path, 'Image file is not a real PNG/JPEG/GIF/'
                              'BMP/WebP (magic bytes checked), or is '
                              'over 5 MB.')
            used.add(path)
    for item in items:
        src = item['source']
        src_dir = src.rsplit('/', 1)[0] if '/' in src else ''
        src_stem = _stem(src).lower()
        folder = src.rstrip('/').rsplit('/', 1)[-1].lower()
        best = None
        for path, raw, *_ok in images:
            if path in used or not image_type(raw):
                continue
            pdir = path.rsplit('/', 1)[0] if '/' in path else ''
            pstem = _stem(path).lower()
            score = 0
            if pstem == src_stem and pdir == src_dir:
                score = 3
            elif pstem in ('preview', 'screenshot', 'thumbnail', 'icon',
                           'pack_icon', 'world_icon') and \
                    (pdir == src_dir or pdir.rsplit('/', 1)[-1].lower()
                     in (src_stem, folder)):
                score = 2
            elif pdir.rsplit('/', 1)[-1].lower() in (src_stem, folder) \
                    and pstem in ('preview', 'screenshot', 'thumbnail'):
                score = 2
            if score and (best is None or score > best[0]):
                best = (score, path, raw)
        if best and (best[0] >= 2):
            # Preview/screenshot wins over the built-in icon; a
            # same-stem image only fills a missing thumbnail.
            if best[0] == 3 and item['thumb']:
                continue
            item['thumb'] = best[2]
            item['thumb_source'] = best[1].rsplit(' > ', 1)[-1].rsplit('/', 1)[-1]
            used.add(best[1])
    for path, raw, *ok in images:
        if path in used or (ok and not ok[0]):
            continue
        scan.items.append(_item(
            'painting', _stem(path) or 'Painting', raw,
            path.rsplit('/', 1)[-1], path, thumb=raw,
            thumb_source=path.rsplit(' > ', 1)[-1].rsplit('/', 1)[-1]))


def _scan_loose(scan, path, raw):
    """One loose file. Returns an item or None (reported)."""
    lower = path.lower()
    name = path.rsplit('/', 1)[-1]
    if lower.endswith('.jar'):
        scan.refuse(path, JAVA_REFUSAL)
        return None
    if lower.endswith('.mcstructure'):
        if _is_structure(raw):
            return _item('structure', _stem(path), raw, name, path)
        scan.unread(path, 'Not a valid .mcstructure.')
        return None
    if lower.endswith(('.js', '.mjs')):
        try:
            code = raw.decode('utf-8-sig')
            sname, code = powers1049.check_inject(_stem(path)[:60], code)
        except Exception as e:
            scan.unread(path, str(e))
            return None
        ok, _how, err = powers1049.syntax_check(code)
        if not ok:
            scan.unread(path, 'Script failed syntax check: %s' % err)
            return None
        return _item('script', sname, raw, name, path,
                     description='Adds to Script Injects.')
    if lower.endswith('.ogg'):
        try:
            moblab.validate_disc_ogg(moblab.DISC_SLOTS[0], raw)
        except Exception as e:
            scan.unread(path, str(e))
            return None
        return _item('disc', _stem(path), raw, name, path)
    if lower.endswith(('.txt', '.md')):
        return None  # creator notes: ignored, not unreadable
    scan.unread(path, 'Not a world, pack, addon, structure, script, '
                      'painting or disc Wockcraft can read.')
    return None


def _scan_archive(scan, name, data, source, depth):
    """Classify one archive into scan.items (recursive)."""
    if depth > MAX_DEPTH:
        scan.unread(source, 'Nested too deep (over %d levels).' % MAX_DEPTH)
        return
    lower = name.lower()
    # Single-item archives by extension: still content-validated.
    if lower.endswith('.mcworld'):
        try:
            files = minecraft.read_mcworld(data)
            scan.items.append(_world_item(files, data, name, source))
        except Exception as e:
            scan.unread(source, str(e))
        return
    if lower.endswith(('.mcpack', '.mcaddon')):
        try:
            packs = moblab.read_pack(data, name)
        except Exception as e:
            if 'Skin packs' in str(e):
                scan.refuse(source, str(e))
            else:
                scan.unread(source, str(e))
            return
        scan.items.append(_pack_item(
            packs, data, name, source,
            force_addon=lower.endswith('.mcaddon')))
        return
    entries = _read_archive(scan, data, source)
    if entries is None:
        return
    # Java mod markers anywhere at this level.
    if any(n.endswith(('fabric.mod.json', 'mods.toml')) or
           n.startswith('META-INF/') and n.endswith('.class')
           for n in entries):
        scan.refuse(source, JAVA_REFUSAL)
        return
    world_roots = _roots(entries, 'level.dat')
    pack_roots = [r for r in _roots(entries, 'manifest.json')
                  if not any(r.startswith(w) for w in world_roots)]
    claimed = world_roots + pack_roots
    local_items = []

    def under_claimed(path):
        return any(path.startswith(r) for r in claimed if r)

    # A zip that is itself one world / one pack (root claimed, and
    # nothing else major beside images/notes).
    others = [n for n in entries if not under_claimed(n)]
    major = [n for n in others
             if not n.lower().endswith(('.png', '.jpg', '.jpeg', '.gif',
                                         '.bmp', '.webp', '.txt', '.md'))]
    if '' in world_roots and not major:
        try:
            files = {n: v for n, v in entries.items()
                     if not n.lower().endswith(('.txt', '.md'))
                     or n in ('levelname.txt',)}
            local_items.append(_world_item(files, data, name, source))
        except Exception as e:
            scan.unread(source, str(e))
        images = [(source + ' > ' + n, entries[n]) for n in others
                  if image_type(entries[n]) is not None or
                  n.lower().endswith(('.png', '.jpg', '.jpeg', '.gif',
                                       '.bmp', '.webp'))]
        _match_images(scan, local_items, images)
        scan.items.extend(local_items)
        return
    if '' in pack_roots and not major:
        try:
            packs = moblab.read_pack(data, name)
            local_items.append(_pack_item(packs, data, name, source))
        except Exception as e:
            if 'Skin packs' in str(e):
                scan.refuse(source, str(e))
            else:
                scan.unread(source, str(e))
        images = [(source + ' > ' + n, entries[n]) for n in others
                  if n.lower().endswith(('.png', '.jpg', '.jpeg', '.gif',
                                          '.bmp', '.webp'))]
        _match_images(scan, local_items, images)
        scan.items.extend(local_items)
        return

    for root in world_roots:
        files = {n[len(root):]: v for n, v in entries.items()
                 if n.startswith(root)}
        label = (root.rstrip('/').rsplit('/', 1)[-1] or _stem(name))
        try:
            local_items.append(_world_item(
                files, _zip_bytes(files), label + '.mcworld',
                source + ' > ' + (root.rstrip('/') or label)))
        except Exception as e:
            scan.unread(source + ' > ' + (root or label), str(e))
    for root in pack_roots:
        if root == '':
            continue
        files = {n[len(root):]: v for n, v in entries.items()
                 if n.startswith(root)}
        label = root.rstrip('/').rsplit('/', 1)[-1] or 'pack'
        payload = _zip_bytes(files)
        try:
            packs = moblab.read_pack(payload, label)
            local_items.append(_pack_item(
                packs, payload, label + '.mcpack',
                source + ' > ' + root.rstrip('/')))
        except Exception as e:
            if 'Skin packs' in str(e):
                scan.refuse(source + ' > ' + root.rstrip('/'), str(e))
            else:
                scan.unread(source + ' > ' + root.rstrip('/'), str(e))

    images = []
    for path in sorted(entries):
        if under_claimed(path):
            if _stem(path).lower() in ('preview', 'screenshot',
                                       'thumbnail') and \
                    path.lower().endswith(('.png', '.jpg', '.jpeg',
                                           '.gif', '.bmp', '.webp')):
                images.append((source + ' > ' + path, entries[path],
                               False))
            continue
        raw = entries[path]
        plower = path.lower()
        if plower.endswith(('.zip', '.mcpack', '.mcaddon', '.mcworld')):
            before = len(scan.items)
            _scan_archive(scan, path.rsplit('/', 1)[-1], raw,
                          source + ' > ' + path, depth + 1)
            local_items.extend(scan.items[before:])
            del scan.items[before:]
        elif plower.endswith(('.png', '.jpg', '.jpeg', '.gif', '.bmp',
                               '.webp')):
            images.append((source + ' > ' + path, raw))
        else:
            item = _scan_loose(scan, source + ' > ' + path, raw)
            if item:
                local_items.append(item)
    _match_images(scan, local_items, images)
    scan.items.extend(local_items)


def scan_package(name, data, existing=()):
    """Scan one package file. Writes nothing. Returns (items, report)
    where items are internal dicts ready for confirm_library()."""
    data = bytes(data or b'')
    name = str(name or 'package.zip').replace('\\', '/').rsplit('/', 1)[-1]
    if not data:
        raise MinecraftError('That package file is empty.')
    if len(data) > MAX_INPUT:
        raise MinecraftError('Package file is over 200 MB. Nothing '
                             'was added.')
    scan = _Scan()
    if name.lower().endswith(('.zip', '.mcpack', '.mcaddon', '.mcworld')) \
            or data[:4] in (b'PK\x03\x04', b'PK\x05\x06', b'PK\x07\x08'):
        _scan_archive(scan, name, data, name, 0)
    else:
        item = _scan_loose(scan, name, data)
        if item:
            scan.items.append(item)
    if len(scan.items) > MAX_ITEMS:
        raise MinecraftError('Package holds over %d items. Nothing was '
                             'added.' % MAX_ITEMS)
    # Dedupe: same payload hash, or same pack uuid+version, within
    # the scan and against the saved library.
    seen_hash = {i.get('hash') for i in existing}
    seen_pack = set()
    for i in existing:
        for p in i.get('packs') or []:
            seen_pack.add((p.get('uuid'), tuple(p.get('version') or ())))
    kept, duplicates = [], []
    for item in scan.items:
        pack_keys = [(p['uuid'], tuple(p['version']))
                     for p in item['packs']]
        if item['hash'] in seen_hash or \
                any(k in seen_pack for k in pack_keys):
            duplicates.append({'name': item['name'],
                               'kind': item['kind'],
                               'source': item['source'],
                               'reason': 'Already in your library '
                                         '(same file or pack '
                                         'uuid + version).'})
            continue
        seen_hash.add(item['hash'])
        seen_pack.update(pack_keys)
        kept.append(item)
    counts = {}
    for item in kept:
        counts[item['kind']] = counts.get(item['kind'], 0) + 1
    report = {'name': name, 'counts': counts, 'total': len(kept),
              'withImages': sum(1 for i in kept if i['thumb']),
              'duplicates': duplicates, 'refused': scan.refused,
              'unreadable': scan.unreadable,
              'items': [public_item(i) for i in kept]}
    return kept, report


def public_item(item):
    thumb = item.get('thumb')
    return {'id': item['id'], 'kind': item['kind'],
            'label': item['label'], 'name': item['name'],
            'description': item.get('description') or '',
            'version': item.get('version') or '',
            'size': item['size'], 'files': item.get('files') or 1,
            'source': item.get('source') or '',
            'packs': item.get('packs') or [],
            'hasImage': bool(thumb),
            'imageSource': item.get('thumb_source') or '',
            'thumbUrl': ('/api/package/thumb?id=' + item['id']
                         if thumb else '')}


# ------------------------------------------------------------- library
def _library_file(root):
    return Path(root) / 'library.json'


def load_library(root):
    """Saved library metadata (no payloads), newest last."""
    try:
        data = json.loads(_library_file(root).read_text(encoding='utf-8'))
        items = data.get('items') or []
    except Exception:
        return []
    return [i for i in items if isinstance(i, dict) and i.get('id')]


def _save_library(root, items):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    tmp = root / 'library.json.tmp'
    tmp.write_text(json.dumps({'items': items}, indent=2),
                   encoding='utf-8')
    tmp.replace(_library_file(root))


def confirm_library(root, items):
    """Save scanned items into the library. Returns public library."""
    root = Path(root)
    saved = load_library(root)
    known = {i['id'] for i in saved}
    for item in items:
        if item['id'] in known:
            continue
        folder = root / 'items' / item['id']
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'payload.bin').write_bytes(item['payload'])
        meta = public_item(item)
        meta.update({'hash': item['hash'],
                     'payloadName': item['payload_name'],
                     'thumbExt': ''})
        if item.get('thumb'):
            kind = image_type(item['thumb'])
            if kind:
                meta['thumbExt'] = kind[1]
                (folder / ('thumb' + kind[1])).write_bytes(item['thumb'])
            else:
                meta['hasImage'] = False
                meta['thumbUrl'] = ''
        saved.append(meta)
        known.add(item['id'])
    _save_library(root, saved)
    return [public_item({**i, 'thumb': b'x' if i.get('hasImage') else None})
            for i in saved]


def library_public(root):
    return [public_item({**i, 'thumb': b'x' if i.get('hasImage') else None})
            for i in load_library(root)]


def _find(root, item_id):
    if not re.fullmatch(r'[0-9a-f]{16}', str(item_id or '')):
        raise MinecraftError('Unknown library item.')
    for item in load_library(root):
        if item['id'] == item_id:
            return item
    raise MinecraftError('That library item is gone. Refresh the library.')


def item_payload(root, item_id):
    meta = _find(root, item_id)
    path = Path(root) / 'items' / meta['id'] / 'payload.bin'
    if not path.is_file():
        raise MinecraftError('Library file for %r is missing on disk.'
                             % meta.get('name'))
    return meta, path.read_bytes()


def item_thumb(root, item_id):
    meta = _find(root, item_id)
    ext = meta.get('thumbExt') or ''
    if not ext:
        return None
    path = Path(root) / 'items' / meta['id'] / ('thumb' + ext)
    if not path.is_file():
        return None
    data = path.read_bytes()
    kind = image_type(data)
    return (data, kind[0]) if kind else None


def delete_item(root, item_id):
    meta = _find(root, item_id)
    saved = [i for i in load_library(root) if i['id'] != meta['id']]
    _save_library(root, saved)
    shutil.rmtree(Path(root) / 'items' / meta['id'], ignore_errors=True)
    return library_public(root)
