# Wockcraft - GNU GPL v3; see LICENSE. Based on Save Garage by NotHGM.
"""Mob Lab: behavior/resource pack attachment, mob presets, catalog parsing,
and entity-NBT editing helpers.

LevelDB entity editing assessment (researched 2026-12-09):
Bedrock entities (actors) since 1.18.30 live in the world's LevelDB (db/)
under `actorprefix<ActorUniqueID>` keys, with per-chunk `digp<chunk key>`
digests listing actor keys (Microsoft Learn: Actor Storage; minecraft.wiki
Bedrock level format). Values are little-endian NBT compounds — the same NBT
our level.dat code already reads/writes, so entity *payload* editing is easy.
The blocker is the database itself: Mojang's LevelDB fork uses zlib/raw-deflate
block compression, an LSM tree (CURRENT/MANIFEST/*.ldb/*.log) with sequence
numbers and masked CRCs, and actor/digest consistency must be maintained.
A pure-Python *reader* is feasible; a safe pure-Python *writer* that the game
will accept without corruption risk is not something to ship unproven against
customer worlds. Native route needed: bundle Mojang's leveldb-mcpe (or
Amulet's leveldb bindings) as a Windows binary dependency and open db/ through
it. Until then, mob changes ship via behavior packs (custom/overridden mobs),
gamerules/difficulty, and pack attachment — all plain files in the world.
Entity NBT helpers below are ready for that native route and unit-tested.
"""
import io
import json
import re
import uuid
import zipfile
import zlib

from . import minecraft
from .minecraft import MinecraftError, Tag, COMPOUND, STRING, FLOAT, LIST

# ---------------------------------------------------------------- packs
# 1.0.26: real crazy-addon import. A .mcaddon commonly holds nested
# .mcpack zips (BP + RP), so archives are opened recursively under
# hard budgets. Microsoft Learn (world templates) says pack folder
# names must be 10 characters or shorter because of Xbox long paths,
# so folders are deterministic wc+8 hex of the pack uuid. A world
# pack cannot grant or change a profile skin on Xbox (console custom
# skin import is unsupported), so skin packs are refused plainly --
# never attached as if they worked, and no paid entitlement is touched.
PACK_MAX_DEPTH = 3
PACK_MAX_FILES = 20000
PACK_MAX_UNCOMPRESSED = 500 * 1024 * 1024
SKIN_REFUSAL = ('Skin packs do not work this way on Xbox: a world pack '
                'cannot grant or change your profile skin, and Xbox does '
                'not support custom skin import. Nothing was uploaded.')

def _unsafe_pack_path(name):
    return (not name or name.startswith('/') or '..' in name.split('/')
            or ':' in name.split('/')[0]
            or any(ord(c) < 32 for c in name))


def _bedrock_json(data):
    """(object, repaired) for creator JSON. 1.0.41: Bedrock's own
    parser tolerates // and /* */ comments in pack JSON (vanilla
    files carry them), and creators ship manifests with trailing
    commas, UTF-8/UTF-16 BOMs and raw control characters in strings
    that Minecraft accepts but strict json.loads refused -- with a
    bare "manifest.json is not valid JSON" at Send. Strict parse is
    tried first and untouched when it passes; only then are comments
    and trailing commas (outside strings, positions preserved so
    error line/column stay real) blanked. Nothing else is repaired:
    single quotes, unquoted keys and truncated files still fail."""
    data = bytes(data or b'')
    encoding, repaired = 'utf-8-sig', False
    if data.startswith((b'\xff\xfe\x00\x00', b'\x00\x00\xfe\xff')):
        encoding, repaired = 'utf-32', True
    elif data.startswith((b'\xff\xfe', b'\xfe\xff')):
        encoding, repaired = 'utf-16', True
    elif data[:2] in (b'{\x00', b'[\x00'):
        encoding, repaired = 'utf-16-le', True
    elif data[:2] in (b'\x00{', b'\x00['):
        encoding, repaired = 'utf-16-be', True
    elif data.startswith(b'\xef\xbb\xbf'):
        repaired = True
    text = data.decode(encoding)
    try:
        return json.loads(text), repaired
    except Exception:
        pass
    out, i, n, in_str = list(text), 0, len(text), False
    while i < n:
        c = text[i]
        if in_str:
            if c == '\\': i += 2; continue
            if c == '"': in_str = False
            i += 1; continue
        if c == '"': in_str = True; i += 1; continue
        if text.startswith('//', i):
            while i < n and text[i] not in '\r\n':
                out[i] = ' '; i += 1
            continue
        if text.startswith('/*', i):
            end = text.find('*/', i + 2)
            end = n if end < 0 else end + 2
            for j in range(i, end):
                if out[j] not in '\r\n': out[j] = ' '
            i = end; continue
        i += 1
    text, i, in_str = ''.join(out), 0, False
    out = list(text)
    while i < n:
        c = text[i]
        if in_str:
            if c == '\\': i += 2; continue
            if c == '"': in_str = False
        elif c == '"': in_str = True
        elif c == ',':
            j = i + 1
            while j < n and text[j] in ' \t\r\n': j += 1
            if j < n and text[j] in ']}': out[i] = ' '
        i += 1
    return json.loads(''.join(out), strict=False), True

def _repair_extra_closers(files):
    """1.0.43: CBS Better Skies shipped biomes_client.json and its fog
    file with extra trailing } after a complete JSON document.
    Deterministic repair only: if strict JSON parses one complete
    document, keep the
    document verbatim. Comments etc are untouched (Bedrock accepts
    them); anything else is left exactly as shipped."""
    notes=[]
    for name,data in list(files.items()):
        if not name.lower().endswith('.json'): continue
        try: text=data.decode('utf-8-sig')
        except Exception: continue
        try: json.loads(text); continue
        except Exception: pass
        try: _obj,end=json.JSONDecoder().raw_decode(text.lstrip())
        except Exception: continue
        lead=len(text)-len(text.lstrip()); rest=text[lead+end:]
        if rest.strip():
            files[name]=text[:lead+end].encode()
            notes.append('%s garbage after complete JSON removed'%name)
    return notes

def _flatten_subpack(pack):
    """1.0.43: Xbox did not list CBS in Resource Packs at all. Its
    manifest used non-official memory_tier (Microsoft: memory_
    performance_tier), almost all textures lived under subpacks/*,
    and the world-binding subpack field is BDS-documented only.
    So never ask Xbox to honour any of it: selected (or first
    declared) subpack files go to the pack root, other subpacks and
    manifest subpacks[] are dropped, no binding field is written.
    Uuid/version/name unchanged."""
    if not pack.get('subpacks'): return None
    chosen=pack.get('subpack') or pack['subpacks'][0]['folder_name']
    pack['subpack']=chosen
    pre='subpacks/'+chosen+'/'
    files={n:v for n,v in pack['files'].items() if not n.startswith('subpacks/')}
    moved=0
    for n,v in pack['files'].items():
        if n.startswith(pre): files[n[len(pre):]]=v; moved+=1
    try:
        man=_bedrock_json(files['manifest.json'])[0]; man.pop('subpacks',None)
        files['manifest.json']=json.dumps(man,indent=2,ensure_ascii=False).encode()
    except Exception: pass
    pack['files']=files
    return 'subpack %s flattened into the pack root (%d files; no subpack binding for Xbox to reject)'%(chosen,moved)

def _collect_archives(data, depth, budget, label=None):
    """Zip bytes -> list of ({path: bytes}, repairs), one per (nested)
    archive. Nested .mcpack/.mcaddon/.zip outside a claimed pack
    folder are opened; an archive inside a pack stays that pack's file.

    1.0.34 pack repair, deterministic only: strip leading ./ prefixes,
    ignore __MACOSX/.DS_Store junk, and normalise a manifest filename
    whose only fault is letter case to manifest.json. Wrapper-folder,
    nested-archive and backslash handling are the existing ones. A
    manifest, uuid or version is never invented, and a repair that
    would collide with a file already present is refused, never an
    overwrite. repairs is [(path or None, text)]; None means the
    repair belongs to the archive as a whole."""
    if depth > PACK_MAX_DEPTH:
        raise MinecraftError('Pack archives are nested too deep (over %d '
                             'levels). Nothing was uploaded.' % PACK_MAX_DEPTH)
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        raise MinecraftError('That file is not a .mcpack/.mcaddon/zip. Nothing was uploaded.')
    raw, repairs, repaired_names = {}, [], set()
    dotted = junk = 0
    for info in z.infolist():
        if info.is_dir():
            continue
        name = info.filename.replace('\\', '/')
        repaired = name.startswith('./')
        if repaired:
            dotted += 1
            while name.startswith('./'):
                name = name[2:]
        if _unsafe_pack_path(name):
            raise MinecraftError('Pack has an unsafe path: %s. Nothing was uploaded.' % name)
        budget['files'] += 1
        budget['bytes'] += max(0, info.file_size)
        if budget['files'] > PACK_MAX_FILES:
            raise MinecraftError('Pack has over %d files. Nothing was uploaded.' % PACK_MAX_FILES)
        if budget['bytes'] > PACK_MAX_UNCOMPRESSED:
            raise MinecraftError('Pack uncompresses to over 500 MB (zip-bomb '
                                 'guard). Nothing was uploaded.')
        parts = name.split('/')
        if '__MACOSX' in parts or parts[-1] == '.DS_Store':
            junk += 1
            continue
        if parts[-1].lower() == 'manifest.json' and parts[-1] != 'manifest.json':
            fixed = '/'.join(parts[:-1] + ['manifest.json'])
            repairs.append((fixed, 'renamed %s to %s' % (name, fixed)))
            name, repaired = fixed, True
        if name in raw and (repaired or name in repaired_names):
            raise MinecraftError('Pack has two files for %s after repair; '
                                 'refusing to guess which one is real. '
                                 'Nothing was uploaded.' % name)
        try:
            raw[name] = z.read(info)
        except Exception:
            raise MinecraftError('Pack file %s could not be read (corrupt or '
                                 'password-protected). Nothing was uploaded.' % name)
        if repaired:
            repaired_names.add(name)
        if len(raw[name]) != info.file_size:
            raise MinecraftError('Pack file %s size does not match its zip '
                                 'entry. Nothing was uploaded.' % name)
    if dotted:
        repairs.append((None, 'stripped a ./ prefix from %d path%s'
                        % (dotted, '' if dotted == 1 else 's')))
    if junk:
        repairs.append((None, 'ignored %d __MACOSX/.DS_Store junk file%s'
                        % (junk, '' if junk == 1 else 's')))
    prefixes = [n[:-len('manifest.json')] for n in raw
                if n == 'manifest.json' or n.endswith('/manifest.json')]
    out, nested = [(raw, repairs, label)], []
    for name in list(raw):
        if name.lower().endswith(('.mcpack', '.mcaddon', '.zip')) \
                and not any(name.startswith(px) for px in prefixes):
            nested.append((name, raw.pop(name)))
    for name, blob in nested:
        out.extend(_collect_archives(
            blob, depth + 1, budget,
            '%s > %s' % (label, name) if label else name))
    return out

def _manifest_roots(raw, source=None):
    """[(manifest path, folder prefix, manifest, repaired)] for every
    pack root in one archive. 1.0.41: shallowest root first, so a
    pack's own inner manifest.json (e.g. dialogue/manifest.json,
    which sorts before manifest.json) is that pack's file, never a
    second "pack"."""
    manifests = [n for n in raw if n == 'manifest.json' or n.endswith('/manifest.json')]
    roots = []
    for mpath in sorted(manifests, key=lambda m: (m.count('/'), m)):
        prefix = mpath[:-len('manifest.json')]
        if any(prefix.startswith(p) and prefix != p for _m, p, _d, _r in roots):
            continue
        try:
            manifest, repaired = _bedrock_json(raw[mpath])
        except Exception as e:
            detail = ('line %d column %d: %s' % (e.lineno, e.colno, e.msg)
                      if isinstance(e, json.JSONDecodeError) else str(e))
            raise MinecraftError(
                '%s%s is not valid JSON (%s). Nothing was uploaded.'
                % ((source + ': ') if source else '', mpath, detail))
        if not isinstance(manifest, dict):
            raise MinecraftError('Pack manifest.json is not an object. Nothing was uploaded.')
        roots.append((mpath, prefix, manifest, repaired))
    return roots

def _packs_in(raw, repairs=(), source=None):
    packs = []
    for mpath, prefix, manifest, manifest_repaired in _manifest_roots(raw, source):
        header = manifest.get('header') or {}
        puuid, version = header.get('uuid'), header.get('version')
        uuid_text = str(puuid)
        try:
            puuid = str(uuid.UUID(uuid_text))
        except Exception:
            raise MinecraftError('Pack manifest has no valid header uuid. Nothing was uploaded.')
        if not (isinstance(version, list) and len(version) == 3
                and all(isinstance(v, int) and v >= 0 for v in version)):
            raise MinecraftError('Pack manifest header version must be [x, y, z]. Nothing was uploaded.')
        modules = manifest.get('modules') or []
        types = {m.get('type') for m in modules if isinstance(m, dict)}
        # 1.0.35 audit: Microsoft requires every module uuid to differ
        # from the header and the other modules. A collision can make
        # Bedrock reject the pack outright, so refuse it plainly
        # instead of sending a pack that cannot be discovered.
        seen_uuids = {puuid}
        for mod in modules:
            if isinstance(mod, dict) and mod.get('uuid'):
                try:
                    mu = str(uuid.UUID(str(mod['uuid'])))
                except Exception:
                    raise MinecraftError('Pack manifest has an invalid module uuid. Nothing was uploaded.')
                if mu in seen_uuids:
                    raise MinecraftError('Pack manifest reuses a uuid for the header/modules; Bedrock requires each to be different. Nothing was uploaded.')
                seen_uuids.add(mu)
        if 'skin_pack' in types:
            raise MinecraftError(SKIN_REFUSAL)
        if types & {'data', 'script'}:
            kind = 'behavior'
        elif 'resources' in types:
            kind = 'resource'
        else:
            raise MinecraftError('Pack manifest module type is not data/script/resources. Nothing was uploaded.')
        files = {n[len(prefix):]: v for n, v in raw.items()
                 if n.startswith(prefix) and n != prefix}
        if 'manifest.json' not in files:
            raise MinecraftError('Pack layout not recognised. Nothing was uploaded.')
        pack_repairs = []
        if manifest_repaired:
            # Sent as strict UTF-8 JSON, same data, so Xbox never has
            # to tolerate what the creator shipped.
            files['manifest.json'] = json.dumps(
                manifest, indent=2, ensure_ascii=False).encode()
            pack_repairs.append('%s comments/trailing commas/encoding '
                                'normalised to strict JSON' % mpath)
        deps = [d for d in (manifest.get('dependencies') or [])
                if isinstance(d, dict)]
        # 1.0.42 subpacks. Manifest schema: Microsoft Learn, "Building
        # Sub-Packs" (learn.microsoft.com/en-us/minecraft/creator/
        # documents/buildingsubpacks) -- subpacks[] entries carry
        # folder_name (folder under subpacks/) and name. Only entries
        # whose folder is actually in the pack are offered.
        subpacks = []
        for sp in manifest.get('subpacks') or []:
            if not isinstance(sp, dict):
                continue
            folder = sp.get('folder_name')
            if (isinstance(folder, str) and folder
                    and '/' not in folder and '\\' not in folder
                    and folder not in ('.', '..')
                    and any(n.startswith('subpacks/' + folder + '/')
                            for n in files)
                    and folder not in [x['folder_name'] for x in subpacks]):
                subpacks.append({'folder_name': folder,
                                 'name': str(sp.get('name') or folder)})
        mev = header.get('min_engine_version')
        packs.append({'kind': kind, 'name': str(header.get('name') or 'Pack'),
                      'header_name': header.get('name') if isinstance(header.get('name'), str) else None,
                      'uuid': puuid, 'uuid_text': uuid_text,
                      'format_version': manifest.get('format_version'),
                      'pack_scope': header.get('pack_scope'),
                      'version': version, 'files': files,
                      'dependencies': deps,
                      'min_engine_version': mev if isinstance(mev, list) else None,
                      'module_types': sorted(str(t) for t in types),
                      'subpacks': subpacks,
                      'repairs': pack_repairs, '_prefix': prefix})
    for path, text in repairs:
        # A repair with a path goes to the pack that owns that path
        # (longest matching folder); archive-wide repairs are
        # reported once, on the first pack, never duplicated.
        owners = [p for p in packs if path and path.startswith(p['_prefix'])]
        if packs:
            (max(owners, key=lambda p: len(p['_prefix'])) if owners
             else packs[0])['repairs'].append(text)
    for p in packs:
        del p['_prefix']
    return packs

def read_pack(data, source=None):
    """Parse .mcpack/.mcaddon/zip bytes -> validated behavior/resource
    packs, opening nested .mcpack/.mcaddon/.zip archives recursively.
    Skin packs are refused (they cannot change an Xbox profile skin)."""
    if len(data) > 200 * 1024 * 1024:
        raise MinecraftError('Pack file is over 200 MB. Nothing was uploaded.')
    packs, seen = [], set()
    for raw, repairs, label in _collect_archives(bytes(data), 0, {'files': 0, 'bytes': 0}, source):
        for pack in _packs_in(raw, repairs, label):
            if pack['uuid'] not in seen:   # same pack twice in one upload
                seen.add(pack['uuid']); packs.append(pack)
    if not packs:
        raise MinecraftError('No manifest.json in that pack (nested '
                             '.mcpack/.mcaddon/.zip files were checked too). '
                             'Nothing was uploaded.')
    return packs

def _read_bindings(files, bind):
    """Binding entries; a downloaded Xbox atom is unwrapped first."""
    if bind not in files:
        return []
    data = files[bind]
    unwrapped = minecraft.unwrap_xbox_atom(data)
    if unwrapped is not None:
        data = unwrapped[1]
    try:
        entries = _bedrock_json(data)[0]
        if not isinstance(entries, list):
            raise ValueError
    except Exception:
        raise MinecraftError(bind + ' in this world is not valid JSON; nothing was changed')
    return entries

def _pack_folder(pack, occupied):
    """Deterministic <=10-char folder (Xbox long-path rule), skipping
    names another visible pack already occupies."""
    hexs = pack['uuid'].replace('-', '')
    for i in (0, 8, 16, 24):
        name = 'wc' + hexs[i:i + 8]
        if occupied.get(name) in (None, pack['uuid']):
            return name
    raise MinecraftError('No free 10-character pack folder name for %s; '
                         'nothing was changed.' % pack['name'])

def _detected(pack):
    def count(*prefixes, suffixes=None):
        return sum(1 for n in pack['files'] if n.startswith(prefixes)
                   and (suffixes is None or n.lower().endswith(suffixes)))
    found = []
    for label, n in (('entities', count('entities/', suffixes=('.json',))),
                     ('items', count('items/', suffixes=('.json',))),
                     ('blocks', count('blocks/', suffixes=('.json',))),
                     ('scripts', count('scripts/', suffixes=('.js', '.ts', '.mjs'))),
                     ('functions', count('functions/', suffixes=('.mcfunction',)))):
        if n:
            found.append('%d %s' % (n, label))
    if 'script' in pack.get('module_types', []) and not any('scripts' in f for f in found):
        found.append('a script module')
    return ', '.join(found) if found else 'no entities/items/blocks/scripts folders detected'

# 1.0.38: pack-history files, proven schema (not a proven Xbox fix).
# Microsoft's world-template doc and Mojang's minecraft-creator-tools
# sample world carry world_behavior_pack_history.json /
# world_resource_pack_history.json at the world root beside the
# bindings: {"packs": [{"can_be_redownloaded": false, "name": <plain
# string, or {"en_US": "..."}>, "uuid": <header uuid>, "version":
# [x,y,z]}]}. Mojang's MCWorld.ts writer adds such an entry when
# ensuring a pack (can_be_redownloaded false, plain-string name) and
# deletes the file when packs is empty; its sample resolves
# header.name "pack.name" through texts/en_US.lang into {"en_US": ...}.
# Sources: learn.microsoft.com/en-us/minecraft/creator/documents/
# createaworldtemplate; github.com/Mojang/minecraft-creator-tools
# (IPackHistory.ts, IPackHistoryItem.ts, MCWorld.ts, samplecontent
# aop_mobwt world_behavior_pack_history.json). NOT proven Xbox
# requires history. valid_known_packs.json is client/server-root and
# world_known_packs.json has no evidence: neither is ever created.
_PACK_HISTORY = {'behavior': 'world_behavior_pack_history.json',
                 'resource': 'world_resource_pack_history.json'}

def _read_history(files, fname):
    """Parsed history object, or None when absent. Unparseable or
    wrong-shaped history refuses plainly: overwriting it silently
    could drop real entries Wockcraft cannot read."""
    if fname not in files:
        return None
    data = files[fname]
    unwrapped = minecraft.unwrap_xbox_atom(data)
    if unwrapped is not None:
        data = unwrapped[1]
    try:
        obj = _bedrock_json(data)[0]
        if not isinstance(obj, dict) or not isinstance(obj.get('packs'), list):
            raise ValueError
    except Exception:
        raise MinecraftError(fname + ' in this world is not valid pack-'
                             'history JSON ({"packs": [...]}); refusing '
                             'to overwrite it. Nothing was changed.')
    return obj

def _history_name(pack):
    """Exactly what the manifest gives, never an invented display
    name: a literal header.name stays a plain string; "pack.name"
    with a real texts/en_US.lang pack.name= becomes {"en_US": exact
    value} (Mojang sample); unresolvable stays Mojang-writer plain
    string (the manifest's own text, or empty when it gives none)."""
    raw = pack.get('header_name', pack.get('name'))
    if raw == 'pack.name':
        lang = (pack.get('files') or {}).get('texts/en_US.lang')
        if lang is not None:
            try:
                text = lang.decode('utf-8-sig')
            except Exception:
                text = ''
            for line in text.splitlines():
                if line.startswith('pack.name='):
                    value = line[len('pack.name='):]
                    if value:
                        return {'en_US': value}
                    break
    return raw if isinstance(raw, str) else ''

def _upsert_history(histories, pack):
    """Upsert by uuid into histories[kind] (a history object), moving
    a same-uuid entry out of the other file. Unknown entries and
    unknown fields survive verbatim; only the proven fields of this
    pack's own entry are set."""
    if histories.get(pack['kind']) is False:
        return   # unreadable history kept untouched, never a blocker
    uid = str(pack['uuid']).lower()
    entry = None
    for obj in histories.values():
        if not obj:
            continue
        for e in list(obj['packs']):
            if isinstance(e, dict) and str(e.get('uuid')).lower() == uid:
                entry = e if entry is None else entry
                obj['packs'].remove(e)
    if entry is None:
        entry = {}
    entry['can_be_redownloaded'] = False   # custom pack, proven value
    entry['name'] = _history_name(pack)
    entry['uuid'] = pack.get('uuid_text') or pack['uuid']
    entry['version'] = pack['version']
    # Proven key order for a fresh entry; preserved extras follow.
    ordered = {k: entry[k] for k in
               ('can_be_redownloaded', 'name', 'uuid', 'version')}
    ordered.update({k: v for k, v in entry.items() if k not in ordered})
    if histories[pack['kind']] is None:
        histories[pack['kind']] = {'packs': []}
    histories[pack['kind']]['packs'].append(ordered)

def _histories_best_effort(files):
    """(histories, unreadable names). 1.0.41: history is a proven
    schema but not a proven Xbox requirement, so an unreadable one
    is preserved untouched (False) and never blocks a valid pack
    attach/send -- superseding the 1.0.38 refusal."""
    histories, bad = {}, []
    for kind, fname in _PACK_HISTORY.items():
        try:
            histories[kind] = _read_history(files, fname)
        except Exception:
            histories[kind] = False; bad.append(fname)
    return histories, bad

def _write_histories(files, histories):
    for kind, obj in histories.items():
        fname = _PACK_HISTORY[kind]
        if not obj:
            continue
        if obj['packs']:
            files[fname] = json.dumps(obj, indent=2).encode()
        else:
            files.pop(fname, None)   # Mojang writer: empty -> deleted

def _world_base_version(files):
    """(display, int tuple or None) from level.dat baseGameVersion
    when present, else (None, None). String ("1.21.50") and int-list
    tags are both read as stored; nothing is guessed."""
    try:
        _v, root = minecraft.parse_level_dat(files['level.dat'])
    except Exception:
        return None, None
    tag = root.get('baseGameVersion')
    if tag is None:
        return None, None
    value = tag.value
    if isinstance(value, str) and value:
        parts = value.split('.')
        nums = tuple(int(p) for p in parts) if all(p.isdigit() for p in parts) else None
        return value, nums
    if tag.type == LIST:
        nums = tuple(i.value for i in value[1]
                     if isinstance(i.value, int))
        if nums:
            return '.'.join(map(str, nums)), nums
    return str(value), None

def _version_note(name, mev, deps, base):
    display, nums = base
    scripts = ['%s %s' % (d['module_name'], d['version']) if d.get('version')
               else str(d['module_name']) for d in (deps or [])
               if isinstance(d, dict) and d.get('module_name')]
    note = ('Version check: %s min_engine_version %s; script module '
            'dependencies %s; world level.dat baseGameVersion %s.'
            % (name, '.'.join(map(str, mev)) if mev else 'absent',
               ', '.join(scripts) or 'none',
               display or 'absent (nothing to compare)'))
    if mev and nums:
        width = max(len(mev), len(nums))
        pad = lambda v: tuple(v) + (0,) * (width - len(v))
        if pad(mev) > pad(nums):
            note += (' WARNING: this pack requires a newer Minecraft '
                     'than the world version recorded in level.dat. The '
                     'world version may lag the console, so the send is '
                     'not blocked and incompatibility is not proven.')
    return note

def pack_version_report(files):
    """Version-honesty notes for the pack manifests actually in this
    world (diagnostic): min_engine_version + script modules vs
    level.dat baseGameVersion. Unreadable manifests are said so."""
    base, notes = _world_base_version(files), []
    for fname in sorted(files):
        parts = fname.split('/')
        if len(parts) != 3 or parts[0] not in ('behavior_packs', 'resource_packs') \
                or parts[2] != 'manifest.json':
            continue
        data = files[fname]
        unwrapped = minecraft.unwrap_xbox_atom(data)
        if unwrapped is not None:
            data = unwrapped[1]
        try:
            manifest = _bedrock_json(data)[0]
            header = manifest.get('header') or {}
        except Exception:
            notes.append('Version check: %s is not readable JSON.' % fname)
            continue
        mev = header.get('min_engine_version')
        notes.append(_version_note(
            str(header.get('name') or fname),
            mev if isinstance(mev, list) else None,
            manifest.get('dependencies') or [], base))
    return notes


def attach_packs(world_files, packs, creator_notes=True):
    """Return (new_files, change labels). Validates everything before
    changing anything: 10-char folders, 255-byte Xbox wrapper paths,
    wrapped binding files unwrapped, same UUID replaced cleanly.
    New pack files stay logical raw bytes; the send path wraps them
    as Xbox atoms (app.prepare_xbox_world_files)."""
    minecraft.validate_world_files(world_files)
    if not packs:
        raise MinecraftError('No packs to attach. Nothing was changed.')
    for pack in packs:
        if pack.get('subpack') and pack['subpack'] not in [
                x['folder_name'] for x in pack.get('subpacks') or []]:
            raise MinecraftError(
                'Subpack %r is not declared (with its folder) in %s; '
                'refusing to guess. Nothing was changed.'
                % (pack['subpack'], pack.get('name') or 'that pack'))
        if pack.get('kind') not in ('behavior', 'resource'):
            raise MinecraftError(SKIN_REFUSAL if pack.get('kind') == 'skin'
                                 else 'Unknown pack kind. Nothing was changed.')
        note=_flatten_subpack(pack)
        if note: pack.setdefault('repairs',[]).append(note)
        pack.setdefault('repairs',[]).extend(_repair_extra_closers(pack['files']))
    files = dict(world_files)
    bindings = {bind: _read_bindings(files, bind)
                for _k, bind, _f in _PACK_BINDINGS}
    # Both histories read before anything changes; unreadable ones
    # are preserved untouched (1.0.41), never a blocker.
    histories, bad_histories = _histories_best_effort(files)
    base_version = _world_base_version(files)
    existing_ids = {str(e['pack_id']) for es in bindings.values() for e in es
                    if isinstance(e, dict) and e.get('pack_id')}
    upload_ids = {p['uuid'] for p in packs}
    visible = _pack_folder_names(files)   # uuid -> (folder, name)
    # Plan first (folders + path lengths), mutate only if all valid.
    occupied = {'behavior': {}, 'resource': {}}
    for name in files:
        parts = name.split('/')
        if len(parts) >= 3 and parts[0] in ('behavior_packs', 'resource_packs'):
            kind = 'behavior' if parts[0] == 'behavior_packs' else 'resource'
            occupied[kind].setdefault(parts[1], 'unknown')
    for puuid, (folder, _n) in visible.items():
        kind = 'behavior' if folder.startswith('behavior_packs/') else 'resource'
        occupied[kind][folder.split('/')[1]] = puuid
    plan = []
    for pack in packs:
        # A replaced pack frees its old visible folder name.
        occ = {k: v for k, v in occupied[pack['kind']].items()
               if v != pack['uuid']}
        folder_name = _pack_folder(pack, occ)
        occupied[pack['kind']][folder_name] = pack['uuid']
        dest = ('behavior_packs/' if pack['kind'] == 'behavior'
                else 'resource_packs/') + folder_name + '/'
        for path in pack['files']:
            if _unsafe_pack_path(path):
                raise MinecraftError('Pack has an unsafe path: %s. Nothing was uploaded.' % path)
            if len((dest + path).encode('utf-8')) > 255:
                raise MinecraftError(
                    'Pack path is too long for Xbox (over 255 UTF-8 bytes '
                    'in the atom wrapper): %s. Nothing was uploaded.'
                    % (dest + path))
        plan.append((pack, dest))
    changes = []
    for pack, dest in plan:
        replaced = pack['uuid'] in existing_ids
        old_folder = visible.get(pack['uuid'], (None, None))[0]
        if old_folder:
            for fname in [n for n in files if n.startswith(old_folder)]:
                del files[fname]
        for bind in bindings:   # drop the old entry from either file
            bindings[bind] = [e for e in bindings[bind]
                              if not (isinstance(e, dict)
                                      and str(e.get('pack_id')) == pack['uuid'])]
        for path, data in pack['files'].items():
            files[dest + path] = data
        bind = ('world_behavior_packs.json' if pack['kind'] == 'behavior'
                else 'world_resource_packs.json')
        entry = {'pack_id': pack.get('uuid_text') or pack['uuid'],
                 'version': pack['version']}
        # 1.0.43: no subpack binding field (flattened above).
        bindings[bind].append(entry)
        _upsert_history(histories, pack)
        label = ('%s %s pack: %s v%s — %d files in %s (folder name %d '
                 'characters, Xbox limit 10); detected: %s'
                 % ('Replaced' if replaced else 'Attached', pack['kind'],
                    pack['name'], '.'.join(map(str, pack['version'])),
                    len(pack['files']), dest, len(dest.split('/')[1]),
                    _detected(pack)))
        if pack.get('min_engine_version'):
            label += '; min_engine_version %s' % '.'.join(
                map(str, pack['min_engine_version']))
        if not pack.get('min_engine_version'):
            label += '; WARNING: manifest has no min_engine_version (Microsoft requires it for behavior/resource packs)'
        if pack.get('pack_scope') == 'global':
            label += '; WARNING: pack_scope is global, so Minecraft may not list it in a world'
        if pack.get('subpack'):
            label += '; subpack %s flattened to pack root' % pack['subpack']
        elif pack.get('subpacks'):
            label += ('; %d subpacks flattened' % len(pack['subpacks']))
        if pack.get('repairs'):
            label += '; repaired: ' + '; '.join(pack['repairs'])
        changes.append(label)
        changes.append(_version_note(pack['name'],
                                     pack.get('min_engine_version'),
                                     pack.get('dependencies'), base_version))
        for dep in pack.get('dependencies') or []:
            if dep.get('uuid'):
                dep_pack = next((p for p in packs
                                 if p['uuid'] == str(dep['uuid']).lower()), None)
                if dep_pack is not None and isinstance(dep.get('version'), list) \
                        and dep['version'] != dep_pack['version']:
                    changes.append(
                        'WARNING: %s depends on %s v%s but the upload '
                        'carries v%s.' % (pack['name'], dep_pack['name'],
                            '.'.join(map(str, dep['version'])),
                            '.'.join(map(str, dep_pack['version']))))
                if str(dep['uuid']).lower() not in {x.lower() for x in upload_ids | existing_ids}:
                    changes.append(
                        'WARNING: %s depends on pack %s%s, which is NOT in '
                        'this upload and NOT already bound to this world. '
                        'It will probably not work until that pack is '
                        'attached too.' % (pack['name'], dep['uuid'],
                            ' v' + '.'.join(map(str, dep['version']))
                            if isinstance(dep.get('version'), list) else ''))
            elif dep.get('module_name'):
                changes.append(
                    '%s declares script module dependency %s%s; Wockcraft '
                    'cannot verify the Xbox game provides that version.'
                    % (pack['name'], dep['module_name'],
                       ' ' + str(dep['version']) if dep.get('version') else ''))
    for bind, entries in bindings.items():
        if entries or bind in files:
            files[bind] = json.dumps(entries, indent=2).encode()
    _write_histories(files, histories)
    for fname in bad_histories:
        changes.append('WARNING: %s in this world is not readable pack-'
                       'history JSON, so it was left exactly as it was; '
                       'the pack itself still attaches.' % fname)
    changes.append('Pack history written beside the bindings (proven '
                   'exported-world schema); not proven Xbox requires it, '
                   'so this is not claimed as a fix.')
    if any(p['kind'] == 'behavior' for p in packs):
        changes.append('Achievements: behavior packs disable earning on '
                       'this world.')
    if creator_notes:
        changes.append('The creator may require experiment toggles or a '
                       'specific Minecraft version — check their page. '
                       'Wockcraft does not auto-enable unknown experiments.')
        changes.append('Test on a backup/burner world first: the Xbox atom '
                       'format is proven for world import, but Minecraft '
                       'loading this addon on Xbox is not proven until you '
                       'open the world.')
    minecraft.validate_world_files(files)
    return files, changes

def _visible_packs(files):
    """Bound, visible packs parsed from their own in-world manifests."""
    bound={}
    for kind,bind,_f in _PACK_BINDINGS:
        try: entries=_read_bindings(files,bind)
        except Exception: continue   # diagnostic/history never block a send
        for e in entries:
            if isinstance(e,dict) and e.get('pack_id'): bound[str(e['pack_id']).lower()]=kind
    out=[]
    for fname,data in sorted(files.items()):
        parts=fname.split('/')
        if len(parts)!=3 or parts[0] not in ('behavior_packs','resource_packs') or parts[2]!='manifest.json': continue
        unwrapped=minecraft.unwrap_xbox_atom(data); raw=unwrapped[1] if unwrapped else data
        try: manifest=_bedrock_json(raw)[0]
        except Exception: continue
        h=manifest.get('header') or {}; uid=str(h.get('uuid') or '')
        if uid.lower() not in bound: continue
        folder='/'.join(parts[:2])+'/'
        out.append({'kind':bound[uid.lower()],'name':str(h.get('name') or parts[1]),
          'header_name':h.get('name') if isinstance(h.get('name'),str) else None,
          'uuid':uid.lower(),'uuid_text':uid,'version':h.get('version'),
          'dependencies':manifest.get('dependencies') or [],'folder':folder,
          'files':{n[len(folder):]:(minecraft.unwrap_xbox_atom(d) or (None,d))[1]
                   for n,d in files.items() if n.startswith(folder)}})
    return out

def ensure_pack_histories(files):
    """1.0.40: backfill history for bound visible packs at send time.

    Professor's proven 1.0.39 send read back 231/231 RP atoms but
    "history absent": verified fingerprint equality proves history
    was not in the pending files, so that send was not a fresh
    attach_packs run (which always writes it). Worlds downloaded,
    imported or restored with packs already inside now get history
    from the packs' own manifests before encoding -- never invented.
    """
    packs=[p for p in _visible_packs(files) if isinstance(p['version'],list) and len(p['version'])==3]
    if not packs: return files
    files=dict(files); histories,_bad=_histories_best_effort(files)
    for pack in packs: _upsert_history(histories,pack)
    _write_histories(files,histories); return files

def pack_usage_notes(files):
    """Short, file-proven where-is-it notes + missing-dependency warnings."""
    packs=_visible_packs(files); ids={p['uuid'] for p in packs}
    # Bound ids count even if a folder is opaque/missing.
    for _k,bind,_f in _PACK_BINDINGS:
        try: ids|={str(e['pack_id']).lower() for e in _read_bindings(files,bind) if isinstance(e,dict) and e.get('pack_id')}
        except Exception: pass
    notes=[]; warnings=[]
    for pack in packs:
        for dep in pack['dependencies']:
            if isinstance(dep,dict) and dep.get('uuid') and str(dep['uuid']).lower() not in ids:
                warnings.append('%s needs another pack (%s) that is not in this world — attach the full .mcaddon, not one half.'%(pack['name'],dep['uuid']))
        if pack['kind']!='behavior': continue
        items=[]; cats=set(); tags=set(); recipes=0
        for name,data in sorted(pack['files'].items()):
            if not name.endswith('.json'): continue
            try: obj=_bedrock_json(data)[0]
            except Exception: continue
            if name.startswith('items/'):
                d=((obj.get('minecraft:item') or {}).get('description') or {})
                if d.get('identifier'): items.append(str(d['identifier']))
                c=(d.get('menu_category') or {}).get('category')
                if c and c!='none': cats.add(str(c))
            elif name.startswith('recipes/'):
                recipes+=1
                for v in obj.values():
                    if isinstance(v,dict): tags|={str(t) for t in v.get('tags') or []}
        if not items: continue
        note='%s: %d items'%(pack['name'],len(items))
        if recipes: note+=', %d recipes (%s)'%(recipes,', '.join(sorted(tags)) or 'recipe tags not listed')
        note+='. Survival does not put addon items in your inventory'
        note+=' — craft them' if recipes else ''
        if cats: note+='; in Creative look under '+', '.join(sorted(c.title() for c in cats))
        note+='; with cheats: /give @s '+items[0]+'.'
        notes.append(note)
    if packs and not any(p['kind']=='behavior' for p in packs):
        warnings.append('Resource pack only: textures/sounds, no items. Guns/items live in the behavior pack.')
    return notes,warnings

# ------------------------------------------- custom painting / disc music
# 1.0.34. Paintings: Microsoft Learn, "Overwriting paintings"
# (learn.microsoft.com/en-us/minecraft/creator/documents/
# overwritingpaintings) -- the newer paintings are individual
# textures/painting/<file> textures and the replacement must match
# the original pixel size, so the sizes below are the official ones,
# not a choice. Minecraft picks a painting at random for the space,
# so it may need replacing a few times before this one shows.
PAINTING_SLOTS = {
    'baroque': (32, 32), 'humble': (32, 32), 'meditative': (16, 16),
    'prairie_ride': (16, 32), 'unpacked': (64, 64), 'backyard': (48, 64),
    'bouquet': (48, 48), 'cavebird': (48, 48), 'changing': (64, 32),
    'cotan': (48, 48), 'endboss': (48, 48), 'fern': (48, 48),
    'finding': (64, 32), 'lowmist': (64, 32), 'orb': (64, 64),
    'owlemons': (48, 48), 'passage': (64, 32), 'pond': (48, 64),
    'sunflowers': (48, 48), 'tides': (48, 48)}
# Music discs: Bedrock disc audio is Ogg Vorbis under
# sounds/music/game/records/ (minecraft.wiki, Music Disc), and
# Microsoft's overwriting-assets rule replaces a vanilla file by
# shipping the same path in a resource pack. Slot names are the disc
# sound events verified on bedrock.dev (1.20). No
# sound_definitions.json is written: its parameters are not something
# to invent, and same-path overwrite does not need one. Whether a
# world pack beats the game's built-in vanilla_music on Xbox is
# unproven until a world is opened there and the disc played.
DISC_SLOTS = ('13', 'cat', 'blocks', 'chirp', 'far', 'mall', 'mellohi',
              'stal', 'strad', 'ward', '11', 'wait', 'pigstep',
              'otherside', '5', 'relic')
PAINTING_MAX_BYTES = 1024 * 1024
DISC_MAX_BYTES = 50 * 1024 * 1024
_PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'

def _custom_resource_pack(name, files, description=None):
    """One real resource pack: the manifest shape the existing pack
    fixtures and Microsoft's pack docs use (format_version 2, header
    name/uuid/version, one resources module), fresh uuids every time.
    No min_engine_version: nothing here proves one is needed, and a
    guessed one could lock the pack out of a real game version."""
    header_uuid, module_uuid = str(uuid.uuid4()), str(uuid.uuid4())
    header = {'name': name}
    if description:
        header['description'] = description
    header.update(uuid=header_uuid, version=[1, 0, 0])
    manifest = {'format_version': 2,
                'header': header,
                'modules': [{'type': 'resources', 'uuid': module_uuid,
                             'version': [1, 0, 0]}]}
    return {'kind': 'resource', 'name': name, 'header_name': name, 'uuid': header_uuid,
            'version': [1, 0, 0], 'dependencies': [],
            'min_engine_version': None, 'module_types': ['resources'],
            'repairs': [],
            'files': dict({'manifest.json':
                           json.dumps(manifest, indent=2).encode()},
                          **files)}

def validate_painting_png(slot, data):
    """(width, height) of a PNG that is exactly the official size for
    this painting slot, or a plain refusal. The UI canvas already
    centre-crops/resizes; the engine trusts nothing it was sent."""
    if slot not in PAINTING_SLOTS:
        raise MinecraftError('Unknown painting: %s. Nothing was uploaded.' % slot)
    data = bytes(data or b'')
    if len(data) > PAINTING_MAX_BYTES:
        raise MinecraftError('Painting image is over 1 MB after resizing; '
                             'that is not a %dx%d PNG. Nothing was uploaded.'
                             % PAINTING_SLOTS[slot])
    if len(data) < 33 or not data.startswith(_PNG_SIGNATURE) \
            or int.from_bytes(data[8:12], 'big') != 13 \
            or data[12:16] != b'IHDR':
        raise MinecraftError('That image is not a PNG (no PNG signature / '
                             'IHDR header). Nothing was uploaded.')
    size = (int.from_bytes(data[16:20], 'big'),
            int.from_bytes(data[20:24], 'big'))
    if size != PAINTING_SLOTS[slot]:
        raise MinecraftError('Painting image is %dx%d pixels; %s must be '
                             'exactly %dx%d, the official size. '
                             'Nothing was uploaded.'
                             % (size + (slot,) + PAINTING_SLOTS[slot]))
    return size

def custom_painting_pack(slot, data):
    validate_painting_png(slot, data)
    return _custom_resource_pack(
        'Wockcraft painting: ' + slot,
        {'textures/painting/%s.png' % slot: bytes(data)})

def attach_custom_painting(world_files, slot, data):
    width, height = validate_painting_png(slot, data)
    files, changes = attach_packs(world_files,
                                  [custom_painting_pack(slot, data)],
                                  creator_notes=False)
    return files, changes + [
        'Custom painting: your image replaces textures/painting/%s.png '
        'at the official %dx%d pixels. That is the real vanilla size, '
        'so it will look low-resolution in game.' % (slot, width, height),
        'Minecraft picks a painting at random for the space, so you may '
        'have to place and replace it a few times before this one shows.',
        'Unproven on Xbox until you open the world there and see it. '
        'Backup is kept; nothing is sent until Send to Xbox.']

def validate_disc_ogg(slot, data):
    """(channels, sample_rate) of a real Ogg Vorbis file, or a plain
    refusal: OggS page header plus the Vorbis identification header
    packet. An .mp3 renamed .ogg, or Ogg Opus, does not pass."""
    if slot not in DISC_SLOTS:
        raise MinecraftError('Unknown music disc: %s. Nothing was uploaded.' % slot)
    data = bytes(data or b'')
    if len(data) > DISC_MAX_BYTES:
        raise MinecraftError('Disc music file is over 50 MB. Nothing was uploaded.')
    refusal = ('That file is not Ogg Vorbis. Minecraft disc audio is '
               'Ogg Vorbis (.ogg) only, so convert MP3 or other audio '
               'to Ogg Vorbis first. Nothing was uploaded.')
    if len(data) < 27 or not data.startswith(b'OggS') or data[4] != 0:
        raise MinecraftError(refusal)
    payload = 27 + data[26]   # page header + segment table
    packet = data[payload:payload + 30]
    if len(packet) < 30 or packet[:7] != b'\x01vorbis' \
            or int.from_bytes(packet[7:11], 'little') != 0 \
            or packet[11] == 0 \
            or int.from_bytes(packet[12:16], 'little') == 0:
        raise MinecraftError(refusal)
    return packet[11], int.from_bytes(packet[12:16], 'little')

def custom_disc_pack(slot, data):
    validate_disc_ogg(slot, data)
    return _custom_resource_pack(
        'Wockcraft disc: ' + slot,
        {'sounds/music/game/records/%s.ogg' % slot: bytes(data)})

def attach_custom_disc(world_files, slot, data):
    channels, rate = validate_disc_ogg(slot, data)
    files, changes = attach_packs(world_files,
                                  [custom_disc_pack(slot, data)],
                                  creator_notes=False)
    return files, changes + [
        'Custom disc music: your Ogg Vorbis file (%d channel%s, %d Hz) '
        'replaces sounds/music/game/records/%s.ogg.'
        % (channels, '' if channels == 1 else 's', rate, slot),
        'Unproven on Xbox: whether a world resource pack wins over the '
        'game\'s built-in music is not proven until you open the world '
        'there and play the %s disc. Backup is kept; nothing is sent '
        'until Send to Xbox.' % slot]

# ----------------------------------------------------------- world skin
# 1.0.47. There is no evidence the Xbox cloud installs a Dressing Room
# skin pack, so this never claims to: one picked skin-pack character
# ships as an ordinary world resource pack replacing the vanilla
# player default texture, textures/entity/steve.png (Steve is
# geometry.humanoid.custom; Microsoft Learn gives skin textures as
# 64x64 / 128x128, legacy 64x32, and geometry.humanoid.customSlim as
# Alex). Whether Xbox shows it is unproven until a world is opened
# there wearing Steve/default. read_pack() still refuses a skin pack
# as a direct pack attach, and no SETTINGS long-shot is attempted.
WORLD_SKIN_MARKER = 'Wockcraft world skin v1'
_SKIN_SIZES = {(64, 64): None, (128, 128): None,
               (64, 32): ('Legacy 64x32 skin layout, sent exactly as '
                          'shipped; it may not map like a modern 64x64 '
                          'skin, and that is unproven on Xbox.'),
               (256, 256): ('HD 256x256 skin, above Microsoft\'s '
                            'documented 64x64/128x128 skin sizes; sent '
                            'exactly as shipped with no downscale, so '
                            'Xbox may ignore or downscale it. '
                            'Experimental.')}

def _png_dimensions(data):
    """(width, height) of a REAL PNG, else ValueError with the plain
    reason. Stdlib only, and a header is not enough: every chunk's
    bounds and CRC, a valid IHDR first, IDAT that really inflates to
    exactly the scanlines the IHDR promises (Adam7 included), and
    IEND last with nothing after it."""
    data = bytes(data or b'')
    if not data.startswith(_PNG_SIGNATURE):
        raise ValueError('no PNG signature')
    pos, ihdr, idat, palette, ended = 8, None, [], False, False
    while pos < len(data):
        if ended:
            raise ValueError('bytes after IEND')
        if len(data) - pos < 8:
            raise ValueError('truncated chunk header')
        length = int.from_bytes(data[pos:pos + 4], 'big')
        kind = data[pos + 4:pos + 8]
        if not all(65 <= c <= 90 or 97 <= c <= 122 for c in kind):
            raise ValueError('bad chunk type')
        if length > len(data) - pos - 12:
            raise ValueError('truncated %s chunk' % kind.decode())
        body = data[pos + 8:pos + 8 + length]
        if zlib.crc32(kind + body) & 0xffffffff != \
                int.from_bytes(data[pos + 8 + length:pos + 12 + length], 'big'):
            raise ValueError('%s chunk CRC mismatch' % kind.decode())
        pos += 12 + length
        if ihdr is None and kind != b'IHDR':
            raise ValueError('first chunk is not IHDR')
        if kind == b'IHDR':
            if ihdr is not None or length != 13:
                raise ValueError('bad IHDR chunk')
            ihdr = body
        elif kind == b'PLTE':
            palette = True
        elif kind == b'IDAT':
            idat.append(body)
        elif kind == b'IEND':
            if length:
                raise ValueError('IEND chunk is not empty')
            ended = True
    if ihdr is None:
        raise ValueError('no IHDR chunk')
    if not idat:
        raise ValueError('no IDAT image data')
    if not ended:
        raise ValueError('no IEND chunk')
    width = int.from_bytes(ihdr[0:4], 'big')
    height = int.from_bytes(ihdr[4:8], 'big')
    depth, colour, compression, filtering, interlace = ihdr[8:13]
    depths = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8),
              4: (8, 16), 6: (8, 16)}
    if not 1 <= width <= 4096 or not 1 <= height <= 4096:
        raise ValueError('%dx%d is not a usable image size' % (width, height))
    if depth not in depths.get(colour, ()) or compression or filtering \
            or interlace not in (0, 1):
        raise ValueError('IHDR bit depth/colour type/method is not valid PNG')
    if colour == 3 and not palette:
        raise ValueError('palette image with no PLTE chunk')
    bits = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[colour] * depth
    passes = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
              (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)) if interlace \
        else ((0, 0, 1, 1),)
    rows = []
    for x0, y0, xstep, ystep in passes:
        pw = (width - x0 + xstep - 1) // xstep if width > x0 else 0
        ph = (height - y0 + ystep - 1) // ystep if height > y0 else 0
        if pw and ph:
            rows += [1 + (pw * bits + 7) // 8] * ph
    expected = sum(rows)
    stream = zlib.decompressobj()
    try:
        raw = stream.decompress(b''.join(idat), expected + 1)
    except Exception:
        raise ValueError('IDAT image data does not inflate')
    if len(raw) != expected or not stream.eof or stream.unused_data:
        raise ValueError('IDAT image data is not the %dx%d pixels the '
                         'header promises' % (width, height))
    at = 0
    for row in rows:
        if raw[at] > 4:
            raise ValueError('bad PNG scanline filter')
        at += row
    return width, height

def _lang_entries(files):
    """texts/en_US.lang key -> value ({} when absent/unreadable: a
    broken lang file never blocks skins whose names skins.json has)."""
    name = 'texts/en_US.lang' if 'texts/en_US.lang' in files else next(
        (n for n in sorted(files) if n.lower() == 'texts/en_us.lang'), None)
    if name is None:
        return {}
    try:
        text = files[name].decode('utf-8-sig')
    except Exception:
        return {}
    out = {}
    for line in text.splitlines():
        if '=' not in line or line.lstrip().startswith('#'):
            continue
        key, value = (part.strip() for part in line.split('=', 1))
        if key and value:
            out.setdefault(key, value)
    return out

def read_skin_pack(data, source=None):
    """Skin .mcpack bytes -> {'name', 'skins', 'files', ...}, or None
    when the archive holds no skin_pack at all. Content decides, a
    wrapper folder is fine, and every skin is judged on its own: one
    slim/broken/odd-sized skin is unusable with its reason, never a
    whole-pack refusal. A skin pack mixed with other packs (or a
    second skin pack) is refused plainly, because exactly one skin
    from one pack gets picked. The original header uuid/version are
    not needed and not reused: the world pack gets fresh uuids."""
    if len(data) > 200 * 1024 * 1024:
        raise MinecraftError('Pack file is over 200 MB. Nothing was uploaded.')
    roots = []
    for raw, _repairs, label in _collect_archives(
            bytes(data), 0, {'files': 0, 'bytes': 0}, source):
        for _mpath, prefix, manifest, _repaired in _manifest_roots(raw, label):
            types = {m.get('type') for m in manifest.get('modules') or []
                     if isinstance(m, dict)}
            roots.append((types, manifest,
                          {n[len(prefix):]: v for n, v in raw.items()
                           if n.startswith(prefix) and n != prefix}))
    skin_roots = [r for r in roots if 'skin_pack' in r[0]]
    if not skin_roots:
        return None
    if len(skin_roots) > 1:
        raise MinecraftError('That file holds %d skin packs. Import one '
                             'skin pack at a time so one skin can be '
                             'picked. Nothing was uploaded.' % len(skin_roots))
    types, manifest, files = skin_roots[0]
    if len(roots) > 1 or types != {'skin_pack'}:
        raise MinecraftError('That file mixes a skin pack with other '
                             'packs. Import the skin pack separately so '
                             'one skin can be picked. Nothing was uploaded.')
    where = (source + ': ') if source else ''
    if 'skins.json' not in files:
        raise MinecraftError(where + 'that skin pack has no skins.json, '
                             'so its skins cannot be listed. Nothing was uploaded.')
    try:
        doc = _bedrock_json(files['skins.json'])[0]
    except Exception as e:
        detail = ('line %d column %d: %s' % (e.lineno, e.colno, e.msg)
                  if isinstance(e, json.JSONDecodeError) else str(e))
        raise MinecraftError('%sskins.json is not valid JSON (%s). '
                             'Nothing was uploaded.' % (where, detail))
    if not isinstance(doc, dict) or not isinstance(doc.get('skins'), list):
        raise MinecraftError(where + 'skins.json has no skins list. '
                             'Nothing was uploaded.')
    lang = _lang_entries(files)
    header = manifest.get('header') or {}
    # Lang keys are skinpack.<serialize_name> / skin.<serialize_name>.
    # <localization_name> in the real pack; localization_name is tried
    # too, serialize first, so neither spelling is guessed at.
    keys = []
    for key in (doc.get('serialize_name'), doc.get('localization_name')):
        if isinstance(key, str) and key.strip() and key.strip() not in keys:
            keys.append(key.strip())
    head_name = header.get('name') if isinstance(header.get('name'), str) else ''
    name = next((lang['skinpack.' + k] for k in keys
                 if 'skinpack.' + k in lang), None) \
        or (lang.get('pack.name') if head_name == 'pack.name' else None) \
        or (head_name if head_name and head_name != 'pack.name' else None) \
        or (keys[-1] if keys else None) or 'Skin pack'
    skins = []
    for index, entry in enumerate(doc['skins']):
        skin = {'id': str(index), 'name': 'Skin %d' % (index + 1),
                'usable': False, 'reason': None, 'warning': None,
                'width': None, 'height': None, 'texture': None,
                'geometry': None}
        skins.append(skin)
        if not isinstance(entry, dict):
            skin['reason'] = 'its skins.json entry is not an object'
            continue
        local = entry.get('localization_name')
        local = local.strip() if isinstance(local, str) else ''
        texture = entry.get('texture')
        texture = texture.replace('\\', '/').strip() \
            if isinstance(texture, str) else ''
        while texture.startswith('./'):
            texture = texture[2:]
        skin['texture'] = texture or None
        geometry = entry.get('geometry')
        geometry = geometry.strip() if isinstance(geometry, str) else ''
        skin['geometry'] = geometry or None
        # Real names only, lang first: skin.<pack>.<localization_name>.
        skin['name'] = next((lang['skin.%s.%s' % (k, local)] for k in keys
                             if local and 'skin.%s.%s' % (k, local) in lang),
                            None) or local or (
            texture.rsplit('/', 1)[-1].rsplit('.', 1)[0] if texture
            else skin['name'])
        reasons = []
        if geometry == 'geometry.humanoid.customSlim':
            reasons.append('slim (Alex) geometry '
                           'geometry.humanoid.customSlim; a world skin '
                           'replaces Steve, who is classic '
                           'geometry.humanoid.custom')
        elif geometry != 'geometry.humanoid.custom':
            reasons.append('geometry %s is not classic '
                           'geometry.humanoid.custom (Steve)' % geometry
                           if geometry else
                           'skins.json lists no geometry, and only '
                           'classic geometry.humanoid.custom (Steve) '
                           'can be a world skin')
        if not texture:
            reasons.append('skins.json lists no texture for it')
        elif _unsafe_pack_path(texture):
            reasons.append('its texture path %r is unsafe' % texture)
        elif texture not in files:
            reasons.append('its texture %s is not in the pack' % texture)
        else:
            try:
                skin['width'], skin['height'] = _png_dimensions(files[texture])
            except ValueError as e:
                reasons.append('its texture %s is not a valid PNG (%s)'
                               % (texture, e))
            else:
                size = (skin['width'], skin['height'])
                if size not in _SKIN_SIZES:
                    reasons.append('%dx%d is not a usable skin size '
                                   '(64x64, 128x128, legacy 64x32, or '
                                   'HD 256x256)' % size)
        skin['reason'] = reasons[0] if reasons else None
        skin['usable'] = not reasons
        if skin['usable']:
            skin['warning'] = _SKIN_SIZES[(skin['width'], skin['height'])]
    return {'name': name, 'skins': skins, 'files': files,
            'manifest': manifest,
            'serialize_name': keys[0] if keys else None}

def _world_skin_folders(files):
    """Earlier Wockcraft world skins, identified deterministically:
    our manifest description marker AND textures/entity/steve.png in
    that folder. A creator pack that merely ships steve.png is never
    ours, and a bound pack whose folder is gone carries no steve.png
    to conflict with (and no manifest to identify it by)."""
    out = []
    for fname, data in sorted(files.items()):
        parts = fname.split('/')
        if len(parts) != 3 or parts[0] not in ('behavior_packs',
                                               'resource_packs') \
                or parts[2] != 'manifest.json':
            continue
        folder = '/'.join(parts[:2]) + '/'
        if folder + 'textures/entity/steve.png' not in files:
            continue
        unwrapped = minecraft.unwrap_xbox_atom(data)
        try:
            header = (_bedrock_json(unwrapped[1] if unwrapped else data)[0]
                      .get('header') or {})
        except Exception:
            continue
        description = header.get('description')
        if isinstance(description, str) \
                and description.startswith(WORLD_SKIN_MARKER):
            out.append({'folder': folder,
                        'uuid': str(header.get('uuid') or ''),
                        'name': str(header.get('name') or parts[1])})
    return out

def _drop_world_skins(files):
    """(files without earlier Wockcraft world skins, what went). The
    folder goes bound or not; its binding and history entries go by
    uuid. Nothing else is rewritten."""
    old = _world_skin_folders(files)
    if not old:
        return files, old
    files, ids = dict(files), {o['uuid'].lower() for o in old if o['uuid']}
    for folder in [o['folder'] for o in old]:
        for fname in [n for n in files if n.startswith(folder)]:
            del files[fname]
    if ids:
        for _kind, bind, _folder in _PACK_BINDINGS:
            if bind in files:
                entries = _read_bindings(files, bind)
                kept = [e for e in entries if not (
                    isinstance(e, dict)
                    and str(e.get('pack_id')).lower() in ids)]
                if len(kept) != len(entries):
                    files[bind] = json.dumps(kept, indent=2).encode()
        histories, _bad = _histories_best_effort(files)
        for kind, obj in histories.items():
            if obj:
                kept = [e for e in obj['packs'] if not (
                    isinstance(e, dict)
                    and str(e.get('uuid')).lower() in ids)]
                if len(kept) != len(obj['packs']):
                    obj['packs'] = kept
                    _write_histories(files, {kind: obj})
    return files, old

def attach_world_skin(world_files, data, pick, source=None):
    """One picked skin (by read_skin_pack id) as a normal world
    resource pack through attach_packs, so bindings, pack history,
    the attached-pack preview and Remove all work as they do for any
    pack. The PNG is the skin pack's exact bytes -- never resized,
    downscaled or re-encoded -- and an earlier Wockcraft world skin
    is replaced rather than stacked. Creator packs are untouched."""
    minecraft.validate_world_files(world_files)
    pack = read_skin_pack(data, source)
    if pack is None:
        raise MinecraftError('That file is not a skin pack (no skin_pack '
                             'module). Nothing was changed.')
    if pick is None or str(pick).strip() == '':
        raise MinecraftError('Pick one skin from %s first. Nothing was '
                             'changed.' % pack['name'])
    skin = next((s for s in pack['skins'] if s['id'] == str(pick)), None)
    if skin is None:
        raise MinecraftError('That skin is not in %s; pick one from the '
                             'list again. Nothing was changed.' % pack['name'])
    if not skin['usable']:
        raise MinecraftError('%s cannot be a world skin: %s. Nothing was '
                             'changed.' % (skin['name'], skin['reason']))
    shipped = {'textures/entity/steve.png':
               bytes(pack['files'][skin['texture']])}
    notes = []
    icon = pack['files'].get('pack_icon.png')
    if icon is not None:
        try:
            _png_dimensions(icon)
        except ValueError as e:
            notes.append('The skin pack\'s pack_icon.png is not a valid '
                         'PNG (%s), so it was left out; the skin itself '
                         'still attaches.' % e)
        else:
            shipped['pack_icon.png'] = bytes(icon)
    files, old = _drop_world_skins(dict(world_files))
    names = {folder: name for folder, name in _pack_folder_names(files).values()}
    rivals = sorted({names.get('/'.join(n.split('/')[:2]) + '/',
                                n.split('/')[1])
                     for n in files
                     if len(n.split('/')) == 5
                     and n.startswith('resource_packs/')
                     and n.endswith('/textures/entity/steve.png')})
    files, changes = attach_packs(
        files,
        [_custom_resource_pack(
            'Wockcraft world skin: ' + skin['name'], shipped,
            description=WORLD_SKIN_MARKER + ': one skin-pack character '
                        'as textures/entity/steve.png. Not a Dressing '
                        'Room skin pack.')],
        creator_notes=False)
    changes += [
        'World skin: %s from %s (%dx%d) replaces '
        'textures/entity/steve.png with the skin pack\'s exact PNG bytes.'
        % (skin['name'], pack['name'], skin['width'], skin['height']),
        'World skin — one character. Equip Steve/default skin. '
        'Custom/Marketplace skins may override it. Not Dressing Room.',
        'Experimental and unproven on Xbox until you open this world '
        'there wearing Steve/default and see it; no evidence says the '
        'Xbox cloud installs Dressing Room skin packs, so this is the '
        'world resource pack route only. Nothing is sent until Send '
        'to Xbox.']
    if old:
        changes.append('Replaced the earlier Wockcraft world skin (%s) '
                       'instead of stacking two steve.png packs.'
                       % ', '.join(o['name'] for o in old))
    if rivals:
        changes.append('WARNING: %s also ships textures/entity/steve.png '
                       'and was left exactly as it was; pack order may '
                       'decide which Steve shows.' % ', '.join(rivals))
    if skin['warning']:
        changes.append('WARNING: ' + skin['warning'])
    return files, changes + notes

# ---------------------------------------------------------------- presets
# 1.0.26: the generated buffed-boss pack is REMOVED. It replaced the
# vanilla wither/ender dragon with only health+attack components --
# an incomplete guessed override, not a real entity definition.
# Nothing fake, generated or guessed (Professor, 2026-12-10).

MOB_PRESETS = ('buffed_boss', 'passive_mobs', 'no_hostile_spawns', 'custom_pack', 'skin_pack')

def apply_mob_preset(world_files, preset, pack_data=None, boss_health=1000, boss_damage=25, pack_name=None):
    """Returns (new_files, changes). Level.dat edits + optional pack attach.
    Caller must have a backup; send still requires Send to Xbox confirmation."""
    if preset not in MOB_PRESETS:
        raise MinecraftError('Unknown Mob Lab preset: ' + str(preset))
    files = dict(world_files)
    minecraft.validate_world_files(files)
    changes = []
    if preset == 'passive_mobs':
        files['level.dat'], c = minecraft.apply_quick_options(
            files['level.dat'], {'difficulty': 'peaceful', 'mob_griefing_off': True})
        changes += c + ['Mob Lab: passive mobs (peaceful, mob griefing off)']
    elif preset == 'no_hostile_spawns':
        files['level.dat'], c = minecraft.apply_quick_options(
            files['level.dat'], {'mob_spawning_off': True, 'mob_griefing_off': True})
        changes += c + ['Mob Lab: mob spawning off (existing mobs remain)']
    elif preset == 'buffed_boss':
        raise MinecraftError('Buffed bosses was removed: it was an '
                             'incomplete guessed entity override, not a '
                             'real wither/dragon definition. Attach a real '
                             'creator addon instead. Nothing was uploaded.')
    elif preset == 'custom_pack':
        if not pack_data:
            raise MinecraftError('Choose a .mcpack/.mcaddon file first. Nothing was uploaded.')
        files, c = attach_packs(files, read_pack(pack_data, pack_name))
        changes += c
    elif preset == 'skin_pack':
        raise MinecraftError(SKIN_REFUSAL)
    minecraft.validate_world_files(files)
    return files, changes

EXPERIMENTAL_TAG = '[experimental]'

def experimental_entity_preview(health=None, custom_name=None):
    """[experimental] Direct mob/entity editing preview. Dry-run only:
    entity payloads live in Mojang LevelDB and safe writing needs the
    verified native leveldb-mcpe route, so this never writes or uploads.
    Backup + Send to Xbox confirmation gates will apply when that route is verified."""
    changes = []
    if custom_name:
        changes.append('Direct mob rename to %s %s' % (str(custom_name)[:64], EXPERIMENTAL_TAG))
    if health is not None:
        h = float(health)
        if not 0 < h <= 100000:
            raise MinecraftError('Mob health out of range')
        changes.append('Direct mob health set to %g %s' % (h, EXPERIMENTAL_TAG))
    if not changes:
        changes.append('Direct mob/entity editing %s' % EXPERIMENTAL_TAG)
    return {'experimental': True, 'dryRun': True, 'changes': changes,
            'warning': '[experimental] Direct mob/entity editing is preview '
                       'only until the native LevelDB route is verified. '
                       'Nothing was written or uploaded; backup + Send to Xbox '
                       'confirmation will gate any future experimental write.'}

# ------------------------------------------------- entity NBT (native route)
def parse_actor(data):
    """Actor value bytes (little-endian NBT root compound, no level.dat header)
    -> root dict. Ready for the native LevelDB route; not wired to upload."""
    r = minecraft._Reader(data)
    t = r.u8()
    if t != COMPOUND:
        raise MinecraftError('Actor data root is not a compound')
    r.string()
    root = minecraft._read_payload(r, COMPOUND)
    if r.i != len(data):
        raise MinecraftError('Actor data has trailing bytes')
    return root

def build_actor(root):
    payload = bytearray(b'\x0a\x00\x00')
    return bytes(minecraft._write_payload(payload, COMPOUND, root))

def actor_summary(root):
    def val(name):
        t = root.get(name)
        return t.value if t else None
    health = None
    attrs = root.get('Attributes')
    if attrs is not None and attrs.type == LIST:
        for item in attrs.value[1]:
            if item.type == COMPOUND and item.value.get('Name') and \
               item.value['Name'].value == 'minecraft:health':
                health = item.value.get('Current').value if 'Current' in item.value else None
    return {'identifier': val('identifier'), 'customName': val('CustomName'),
            'health': health, 'uniqueId': val('UniqueID')}

def edit_actor(root, health=None, custom_name=None):
    changes = []
    if custom_name is not None:
        root['CustomName'] = Tag(STRING, str(custom_name)[:64])
        root['CustomNameVisible'] = Tag(minecraft.BYTE, 1)
        changes.append('Mob renamed to ' + str(custom_name)[:64] + ' [experimental]')
    if health is not None:
        h = float(health)
        if not 0 < h <= 100000:
            raise MinecraftError('Mob health out of range')
        attrs = root.get('Attributes')
        done = False
        if attrs is not None and attrs.type == LIST:
            for item in attrs.value[1]:
                if item.type == COMPOUND and item.value.get('Name') and \
                   item.value['Name'].value == 'minecraft:health':
                    item.value['Current'] = Tag(FLOAT, h)
                    item.value['DefaultMax'] = Tag(FLOAT, h)
                    done = True
        if not done:
            raise MinecraftError('This mob has no health attribute to edit')
        changes.append('Mob health set to %g [experimental]' % h)
    return changes

# ---------------------------------------------------------------- catalog
def parse_addon_catalog(text):
    entries, category = [], ''
    for line in text.splitlines():
        if line.startswith('### '):
            category = line[4:].strip(); continue
        m = re.match(r'^\d+\.\s+(.+?)\s+—\s+(.+?)\s+—\s+(https?://\S+)$', line.strip())
        if m:
            entries.append({'name': m.group(1), 'detail': m.group(2),
                            'url': m.group(3), 'category': category})
    return entries

def parse_catalog(text):
    """Parse WORLD-CATALOG.md numbered entries -> [{name, creator, category,
    url, terms}]. Catalog links out; .mcworld files are never bundled/hosted."""
    entries, category = [], ''
    for line in text.splitlines():
        if line.startswith('### '):
            category = line[4:].strip()
            continue
        m = re.match(r'^\d+\.\s+(.+?)\s+—\s+(.+?)\s+—\s+(.+?)\s+—\s+(https?://\S+)\s+—\s+(.+)$', line.strip())
        if m:
            entries.append({'name': m.group(1), 'creator': m.group(2),
                            'detail': m.group(3), 'url': m.group(4),
                            'terms': m.group(5), 'category': category})
    return entries


# ------------------------------------------------- attached pack removal
_PACK_BINDINGS = (('behavior', 'world_behavior_packs.json', 'behavior_packs/'),
                  ('resource', 'world_resource_packs.json', 'resource_packs/'))
def _pack_folder_names(files):
    """uuid -> (folder prefix, display name) from in-world pack manifests."""
    out = {}
    for name, data in files.items():
        parts = name.split('/')
        if len(parts) == 3 and parts[0] in ('behavior_packs', 'resource_packs') \
                and parts[2] == 'manifest.json':
            unwrapped = minecraft.unwrap_xbox_atom(data)
            if unwrapped is not None:
                data = unwrapped[1]
            try:
                header = (_bedrock_json(data)[0].get('header') or {})
                out[str(header.get('uuid'))] = ('/'.join(parts[:2]) + '/',
                                                str(header.get('name') or parts[1]))
            except Exception:
                continue
    return out

def list_attached_packs(files):
    """[{kind, pack_id, version, name}] from world_*_packs.json.
    1.0.34: real files/bytes too, but only when the pack folder is
    actually visible in this world (Xbox atom wrappers unwrapped, so
    the bytes are the pack's own). A bound pack whose folder is not
    here gets no count, and no date is ever invented."""
    folders = _pack_folder_names(files)
    out = []
    for kind, bind, _folder in _PACK_BINDINGS:
        if bind not in files:
            continue
        entries = _read_bindings(files, bind)
        for order, e in enumerate(entries):
            if isinstance(e, dict) and e.get('pack_id'):
                folder, name = folders.get(str(e['pack_id']), (None, None))
                pack = {'kind': kind, 'pack_id': str(e['pack_id']),
                        'version': e.get('version'), 'name': name,
                        'order': order, 'subpack': e.get('subpack')}
                if folder:
                    owned = [data for fname, data in files.items()
                             if fname.startswith(folder)]
                    pack['files'] = len(owned)
                    pack['bytes'] = sum(
                        len((minecraft.unwrap_xbox_atom(data) or (None, data))[1])
                        for data in owned)
                out.append(pack)
    return out

def remove_pack(files, kind, pack_id):
    """Remove one attached pack entry (+ its in-world folder when the
    manifest uuid matches). Returns (new_files, changes) with a
    missing-content warning. Backup + preview + send flow gate it."""
    minecraft.validate_world_files(files)
    bind = next((b for k, b, _f in _PACK_BINDINGS if k == kind), None)
    if bind is None:
        raise MinecraftError('Pack kind must be behavior or resource. Nothing was changed.')
    if bind not in files:
        raise MinecraftError('No %s packs are attached to this world. Nothing was changed.' % kind)
    entries = _read_bindings(files, bind)
    kept = [e for e in entries
            if not (isinstance(e, dict) and str(e.get('pack_id')) == str(pack_id))]
    if len(kept) == len(entries):
        raise MinecraftError('That pack is not attached to this world. Nothing was changed.')
    try:
        history = _read_history(files, _PACK_HISTORY[kind])
    except Exception:
        history = None   # unreadable: left untouched, removal still works
    new = dict(files)
    new[bind] = json.dumps(kept, indent=2).encode()
    if history is not None:
        history['packs'] = [e for e in history['packs']
                            if not (isinstance(e, dict)
                                    and str(e.get('uuid')).lower()
                                    == str(pack_id).lower())]
        _write_histories(new, {kind: history})
    folder, name = _pack_folder_names(files).get(str(pack_id), (None, None))
    removed_files = 0
    if folder:
        for fname in [n for n in new if n.startswith(folder)]:
            del new[fname]; removed_files += 1
    minecraft.validate_world_files(new)
    label = 'Removed %s pack: %s (%s)' % (kind, name or pack_id, pack_id)
    if removed_files:
        label += ', %d pack files removed' % removed_files
    return new, [label,
                 'WARNING: content from the removed pack (blocks, items, '
                 'entities) may go missing or show as unknown in '
                 'this world. Backup is kept; Restore puts it back.']
