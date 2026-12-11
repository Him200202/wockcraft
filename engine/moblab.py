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

def _collect_archives(data, depth, budget):
    """Zip bytes -> list of {path: bytes}, one per (nested) archive.
    Nested .mcpack/.mcaddon/.zip outside a claimed pack folder are
    opened; an archive inside a pack stays that pack's file."""
    if depth > PACK_MAX_DEPTH:
        raise MinecraftError('Pack archives are nested too deep (over %d '
                             'levels). Nothing was uploaded.' % PACK_MAX_DEPTH)
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        raise MinecraftError('That file is not a .mcpack/.mcaddon/zip. Nothing was uploaded.')
    raw = {}
    for info in z.infolist():
        if info.is_dir():
            continue
        name = info.filename.replace('\\', '/')
        if _unsafe_pack_path(name):
            raise MinecraftError('Pack has an unsafe path: %s. Nothing was uploaded.' % name)
        budget['files'] += 1
        budget['bytes'] += max(0, info.file_size)
        if budget['files'] > PACK_MAX_FILES:
            raise MinecraftError('Pack has over %d files. Nothing was uploaded.' % PACK_MAX_FILES)
        if budget['bytes'] > PACK_MAX_UNCOMPRESSED:
            raise MinecraftError('Pack uncompresses to over 500 MB (zip-bomb '
                                 'guard). Nothing was uploaded.')
        try:
            raw[name] = z.read(info)
        except Exception:
            raise MinecraftError('Pack file %s could not be read (corrupt or '
                                 'password-protected). Nothing was uploaded.' % name)
        if len(raw[name]) != info.file_size:
            raise MinecraftError('Pack file %s size does not match its zip '
                                 'entry. Nothing was uploaded.' % name)
    prefixes = [n[:-len('manifest.json')] for n in raw
                if n == 'manifest.json' or n.endswith('/manifest.json')]
    out, nested = [raw], []
    for name in list(raw):
        if name.lower().endswith(('.mcpack', '.mcaddon', '.zip')) \
                and not any(name.startswith(px) for px in prefixes):
            nested.append(raw.pop(name))
    for blob in nested:
        out.extend(_collect_archives(blob, depth + 1, budget))
    return out

def _packs_in(raw):
    manifests = [n for n in raw if n == 'manifest.json' or n.endswith('/manifest.json')]
    packs = []
    for mpath in sorted(manifests):
        prefix = mpath[:-len('manifest.json')]
        if any(prefix.startswith(p['_prefix']) and prefix != p['_prefix'] for p in packs):
            continue
        try:
            manifest = json.loads(raw[mpath].decode('utf-8-sig'))
        except Exception:
            raise MinecraftError('Pack manifest.json is not valid JSON. Nothing was uploaded.')
        if not isinstance(manifest, dict):
            raise MinecraftError('Pack manifest.json is not an object. Nothing was uploaded.')
        header = manifest.get('header') or {}
        puuid, version = header.get('uuid'), header.get('version')
        try:
            puuid = str(uuid.UUID(str(puuid)))
        except Exception:
            raise MinecraftError('Pack manifest has no valid header uuid. Nothing was uploaded.')
        if not (isinstance(version, list) and len(version) == 3
                and all(isinstance(v, int) and v >= 0 for v in version)):
            raise MinecraftError('Pack manifest header version must be [x, y, z]. Nothing was uploaded.')
        modules = manifest.get('modules') or []
        types = {m.get('type') for m in modules if isinstance(m, dict)}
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
        deps = [d for d in (manifest.get('dependencies') or [])
                if isinstance(d, dict)]
        mev = header.get('min_engine_version')
        packs.append({'kind': kind, 'name': str(header.get('name') or 'Pack'),
                      'uuid': puuid, 'version': version, 'files': files,
                      'dependencies': deps,
                      'min_engine_version': mev if isinstance(mev, list) else None,
                      'module_types': sorted(str(t) for t in types),
                      '_prefix': prefix})
    for p in packs:
        del p['_prefix']
    return packs

def read_pack(data):
    """Parse .mcpack/.mcaddon/zip bytes -> validated behavior/resource
    packs, opening nested .mcpack/.mcaddon/.zip archives recursively.
    Skin packs are refused (they cannot change an Xbox profile skin)."""
    if len(data) > 200 * 1024 * 1024:
        raise MinecraftError('Pack file is over 200 MB. Nothing was uploaded.')
    packs, seen = [], set()
    for raw in _collect_archives(bytes(data), 0, {'files': 0, 'bytes': 0}):
        for pack in _packs_in(raw):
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
        entries = json.loads(data.decode('utf-8-sig'))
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

def attach_packs(world_files, packs):
    """Return (new_files, change labels). Validates everything before
    changing anything: 10-char folders, 255-byte Xbox wrapper paths,
    wrapped binding files unwrapped, same UUID replaced cleanly.
    New pack files stay logical raw bytes; the send path wraps them
    as Xbox atoms (app.prepare_xbox_world_files)."""
    minecraft.validate_world_files(world_files)
    if not packs:
        raise MinecraftError('No packs to attach. Nothing was changed.')
    for pack in packs:
        if pack.get('kind') not in ('behavior', 'resource'):
            raise MinecraftError(SKIN_REFUSAL if pack.get('kind') == 'skin'
                                 else 'Unknown pack kind. Nothing was changed.')
    files = dict(world_files)
    bindings = {bind: _read_bindings(files, bind)
                for _k, bind, _f in _PACK_BINDINGS}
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
        bindings[bind].append({'pack_id': pack['uuid'],
                               'version': pack['version']})
        label = ('%s %s pack: %s v%s — %d files in %s (folder name %d '
                 'characters, Xbox limit 10); detected: %s'
                 % ('Replaced' if replaced else 'Attached', pack['kind'],
                    pack['name'], '.'.join(map(str, pack['version'])),
                    len(pack['files']), dest, len(dest.split('/')[1]),
                    _detected(pack)))
        if pack.get('min_engine_version'):
            label += '; min_engine_version %s' % '.'.join(
                map(str, pack['min_engine_version']))
        changes.append(label)
        for dep in pack.get('dependencies') or []:
            if dep.get('uuid'):
                if str(dep['uuid']) not in upload_ids | existing_ids:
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
    if any(p['kind'] == 'behavior' for p in packs):
        changes.append('Achievements: behavior packs disable earning on '
                       'this world.')
    changes.append('The creator may require experiment toggles or a '
                   'specific Minecraft version — check their page. '
                   'Wockcraft does not auto-enable unknown experiments.')
    changes.append('Test on a backup/burner world first: the Xbox atom '
                   'format is proven for world import, but Minecraft '
                   'loading this addon on Xbox is not proven until you '
                   'open the world.')
    minecraft.validate_world_files(files)
    return files, changes

# ---------------------------------------------------------------- presets
# 1.0.26: the generated buffed-boss pack is REMOVED. It replaced the
# vanilla wither/ender dragon with only health+attack components --
# an incomplete guessed override, not a real entity definition.
# Nothing fake, generated or guessed (Professor, 2026-12-10).

MOB_PRESETS = ('buffed_boss', 'passive_mobs', 'no_hostile_spawns', 'custom_pack', 'skin_pack')

def apply_mob_preset(world_files, preset, pack_data=None, boss_health=1000, boss_damage=25):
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
        files, c = attach_packs(files, read_pack(pack_data))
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
                header = (json.loads(data.decode('utf-8-sig')).get('header') or {})
                out[str(header.get('uuid'))] = ('/'.join(parts[:2]) + '/',
                                                str(header.get('name') or parts[1]))
            except Exception:
                continue
    return out

def list_attached_packs(files):
    """[{kind, pack_id, version, name}] from world_*_packs.json."""
    folders = _pack_folder_names(files)
    out = []
    for kind, bind, _folder in _PACK_BINDINGS:
        if bind not in files:
            continue
        entries = _read_bindings(files, bind)
        for e in entries:
            if isinstance(e, dict) and e.get('pack_id'):
                out.append({'kind': kind, 'pack_id': str(e['pack_id']),
                            'version': e.get('version'),
                            'name': folders.get(str(e['pack_id']), (None, None))[1]})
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
    new = dict(files)
    new[bind] = json.dumps(kept, indent=2).encode()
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
