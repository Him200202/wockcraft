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
def _safe_name(name):
    slug = re.sub(r'[^A-Za-z0-9._-]+', '-', name or 'pack').strip('-') or 'pack'
    return slug[:64]

def read_pack(data):
    """Parse .mcpack/.mcaddon/zip bytes -> list of validated packs.
    Each: {kind: behavior|resource, name, uuid, version, files:{path:bytes}}"""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        raise MinecraftError('That file is not a .mcpack/.mcaddon/zip. Nothing was uploaded.')
    if len(data) > 200 * 1024 * 1024:
        raise MinecraftError('Pack file is over 200 MB. Nothing was uploaded.')
    raw = {}
    for info in z.infolist():
        if info.is_dir():
            continue
        name = info.filename.replace('\\', '/')
        if name.startswith('/') or '..' in name.split('/'):
            raise MinecraftError('Pack has an unsafe path: %s. Nothing was uploaded.' % name)
        raw[name] = z.read(info)
    manifests = [n for n in raw if n == 'manifest.json' or n.endswith('/manifest.json')]
    if not manifests:
        raise MinecraftError('No manifest.json in that pack. Nothing was uploaded.')
    packs = []
    for mpath in sorted(manifests):
        prefix = mpath[:-len('manifest.json')]
        # skip nested manifests inside an already-claimed pack folder
        if any(prefix.startswith(p['_prefix']) and prefix != p['_prefix'] for p in packs):
            continue
        try:
            manifest = json.loads(raw[mpath].decode('utf-8-sig'))
        except Exception:
            raise MinecraftError('Pack manifest.json is not valid JSON. Nothing was uploaded.')
        header = manifest.get('header') or {}
        puuid, version = header.get('uuid'), header.get('version')
        try:
            uuid.UUID(str(puuid))
        except Exception:
            raise MinecraftError('Pack manifest has no valid header uuid. Nothing was uploaded.')
        if not (isinstance(version, list) and len(version) == 3
                and all(isinstance(v, int) and v >= 0 for v in version)):
            raise MinecraftError('Pack manifest header version must be [x, y, z]. Nothing was uploaded.')
        modules = manifest.get('modules') or []
        types = {m.get('type') for m in modules if isinstance(m, dict)}
        if types & {'data', 'script'}:
            kind = 'behavior'
        elif 'skin_pack' in types:
            kind = 'skin'
        elif 'resources' in types:
            kind = 'resource'
        else:
            raise MinecraftError('Pack manifest module type is not data/script/resources/skin_pack. Nothing was uploaded.')
        files = {n[len(prefix):]: v for n, v in raw.items()
                 if n.startswith(prefix) and n != prefix}
        if 'manifest.json' not in files:
            raise MinecraftError('Pack layout not recognised. Nothing was uploaded.')
        if kind == 'skin' and 'skins.json' not in files:
            raise MinecraftError('Skin pack has no skins.json. Nothing was uploaded.')
        packs.append({'kind': kind, 'name': str(header.get('name') or 'Pack'),
                      'uuid': str(puuid), 'version': version, 'files': files,
                      '_prefix': prefix})
    for p in packs:
        del p['_prefix']
    return packs

def attach_packs(world_files, packs):
    """Return (new_files, change labels). Validates world + packs, updates
    world_behavior_packs.json / world_resource_packs.json, dedupes by uuid."""
    minecraft.validate_world_files(world_files)
    files = dict(world_files)
    changes = []
    for pack in packs:
        folder = ('behavior_packs/' if pack['kind'] == 'behavior' else 'resource_packs/')
        # skin packs attach like resource packs (world_resource_packs.json)
        dest = folder + _safe_name(pack['name']) + '/'
        for path, data in pack['files'].items():
            files[dest + path] = data
        bind_name = ('world_behavior_packs.json' if pack['kind'] == 'behavior'
                     else 'world_resource_packs.json')
        entries = []
        if bind_name in files:
            try:
                entries = json.loads(files[bind_name].decode('utf-8-sig'))
                if not isinstance(entries, list):
                    raise ValueError
            except Exception:
                raise MinecraftError(bind_name + ' in this world is not valid JSON; nothing was changed')
        entries = [e for e in entries if not (isinstance(e, dict) and e.get('pack_id') == pack['uuid'])]
        entries.append({'pack_id': pack['uuid'], 'version': pack['version']})
        files[bind_name] = json.dumps(entries, indent=2).encode()
        changes.append('Attached %s pack: %s v%s' % (pack['kind'], pack['name'],
                                                     '.'.join(map(str, pack['version']))))
    minecraft.validate_world_files(files)
    return files, changes

# ---------------------------------------------------------------- presets
# Fixed UUIDs for Wockcraft's own generated pack so re-applying replaces it.
BOSS_BP_UUID = '7c0ffee0-0000-4000-8000-000000000001'
BOSS_BP_MODULE_UUID = '7c0ffee0-0000-4000-8000-000000000002'

def buffed_boss_pack(health=1000, damage=25):
    """Generated behavior pack overriding wither + ender dragon stats.
    Experimental: vanilla entity override; achievements will be off with
    packs attached. Backup + Send to Xbox confirmation still gate the send."""
    health = max(1, min(int(health), 100000))
    damage = max(0, min(int(damage), 10000))
    manifest = {'format_version': 2,
                'header': {'name': 'Wockcraft Buffed Bosses',
                           'description': 'Buffed wither and ender dragon (Wockcraft Mob Lab)',
                           'uuid': BOSS_BP_UUID, 'version': [1, 0, 0],
                           'min_engine_version': [1, 21, 0]},
                'modules': [{'type': 'data', 'uuid': BOSS_BP_MODULE_UUID,
                             'version': [1, 0, 0]}]}
    files = {'manifest.json': json.dumps(manifest, indent=2).encode()}
    for ident, fname in (('minecraft:wither', 'wither.json'),
                         ('minecraft:ender_dragon', 'ender_dragon.json')):
        entity = {'format_version': '1.21.0',
                  'minecraft:entity': {
                      'description': {'identifier': ident, 'is_spawnable': True,
                                      'is_summonable': True},
                      'components': {
                          'minecraft:health': {'value': health, 'max': health},
                          'minecraft:attack': {'damage': damage}}}}
        files['entities/' + fname] = json.dumps(entity, indent=2).encode()
    return {'kind': 'behavior', 'name': 'Wockcraft Buffed Bosses',
            'uuid': BOSS_BP_UUID, 'version': [1, 0, 0], 'files': files}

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
        files, c = attach_packs(files, [buffed_boss_pack(boss_health, boss_damage)])
        changes += c + ['Mob Lab: buffed bosses [experimental] (packs disable achievements)']
    elif preset == 'custom_pack':
        if not pack_data:
            raise MinecraftError('Choose a .mcpack/.mcaddon file first. Nothing was uploaded.')
        files, c = attach_packs(files, read_pack(pack_data))
        changes += c + ['Mob Lab: custom pack attached (packs disable achievements)']
    elif preset == 'skin_pack':
        if not pack_data:
            raise MinecraftError('Choose a skin pack .mcpack file first. Nothing was uploaded.')
        packs = read_pack(pack_data)
        if not any(pk['kind'] == 'skin' for pk in packs):
            raise MinecraftError('That pack is not a skin pack (manifest module '
                                 'type skin_pack). Nothing was uploaded.')
        files, c = attach_packs(files, packs)
        changes += c + ['Mob Lab: skin pack attached like a resource pack '
                        '(packs disable achievements)']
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
        try:
            entries = json.loads(files[bind].decode('utf-8-sig'))
            if not isinstance(entries, list):
                raise ValueError
        except Exception:
            raise MinecraftError(bind + ' in this world is not valid JSON; nothing was changed')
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
    try:
        entries = json.loads(files[bind].decode('utf-8-sig'))
        if not isinstance(entries, list):
            raise ValueError
    except Exception:
        raise MinecraftError(bind + ' in this world is not valid JSON; nothing was changed')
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
                 'entities, skins) may go missing or show as unknown in '
                 'this world. Backup is kept; Restore puts it back.']
