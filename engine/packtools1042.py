# Wockcraft - GNU GPL v3; see LICENSE. Based on Save Garage by NotHGM.
"""1.0.42 backend pack/world tools: give-me-items behavior pack,
experiments toggles, pack order + conflicts, duplicate world, rename
sync, custom world icon. Pure stdlib, no cloud code: every helper
takes the logical world files dict ({path: bytes}, Xbox atoms still
wrapped where the download wrapped them) and returns a new dict plus
change labels, exactly like moblab/worldtools. Nothing here uploads;
the coordinator wires results into the one Send to Xbox button.

Nothing fake, generated or guessed: the only pack Wockcraft authors
is its own tiny give-items function pack, built to Microsoft's
documented schema (sources below); experiment keys, pack bindings,
addon item ids and world names are read from the world itself and
anything absent is refused plainly, never invented.

Give-items schema sources (checked 2026-12-11):
  * tick.json: Microsoft Learn, "Introduction to tick.json"
    (learn.microsoft.com/en-us/minecraft/creator/documents/
    tickjsonintroduction) -- functions/tick.json in a behavior pack,
    only the "values" key, function names without .mcfunction, runs
    every gameplay tick, additive across packs, and may run before
    the world has fully loaded (so the once-guard below simply finds
    no players and retries next tick; it never fires into the void).
  * Manifest: Microsoft Learn, "Comprehensive List of Pack Contents"
    (learn.microsoft.com/en-us/minecraft/creator/documents/
    comprehensivepackcontents) -- behavior pack format_version 2,
    header name/uuid/version/min_engine_version, one "data" module
    with its own uuid. min_engine_version also sets the command
    version MCFunctions/tick.json run at (Microsoft Learn, "Latest
    Platform Version Guidance", .../documents/practices/
    latestplatformversion), so attach_give_items uses the world's
    own level.dat baseGameVersion when present and only falls back
    to the documented example [1, 16, 0].
  * Commands: minecraft.wiki/w/Commands -- a "cheats only" command
    executed by the server is available whether or not cheats are
    enabled, and commands from a ticking function are executed by
    the server. That is why this works in survival with cheats off
    (Microsoft's tutorial asks for a cheats world to *test* in; the
    tick function itself is server-run). /give syntax
    (minecraft.wiki/w/Commands/give): give <player: target>
    <itemName: Item> [amount: int 1-32767]. Selector tag=!x means
    "without tag x" (Microsoft Learn target selectors,
    .../documents/targetselectors; wiki.bedrock.dev commands/
    selectors). /tag <target> add <tag> is the persistent
    per-player once-guard.
  * Achievements: a behavior pack disables earning on the world
    (same warning moblab.attach_packs already emits).

UNPROVEN LIVE: no give pack, experiment flip, reorder, duplicate,
rename or icon from this module has been opened in Minecraft on
Xbox yet. The atom/container formats are the proven ones; the game
accepting these contents is not claimed until Professor opens a
world there.
"""
import json
import re
import uuid

from . import items_data, minecraft, moblab
from .minecraft import MinecraftError, Tag, BYTE, COMPOUND, INT, STRING

ACHIEVEMENTS_WARNING = ('Achievements: this is a behavior pack, so '
                        'achievement earning is disabled on this world.')
GIVE_MAX_PICKS = 64            # Wockcraft limit, not a game limit
GIVE_MAX_AMOUNT = 32767        # documented /give amount ceiling
ICON_MAX_BYTES = 5 * 1024 * 1024   # same cap as app.PREVIEW_MAX_BYTES
NAME_MAX_CHARS = 64            # same cap minecraft.apply_quick_options uses
# Namespaced identifier only: no spaces, quotes, brackets or command
# punctuation can ever reach a .mcfunction line through an item id.
_ID_RE = re.compile(r'^[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+$')
_VANILLA_RE = re.compile(r'^[a-z0-9_.-]+$')
_EMBEDDED_RE = re.compile(r'^EMBEDDED_[0-9a-f]{40}$')
_VANILLA = {i: (n, c, m) for i, n, c, m in items_data.BEDROCK_ITEMS}


def _validate(files):
    """app.send_import's rule: a downloaded embedded container may
    hold its LevelDB as opaque EMBEDDED_ atoms, so db/ is only
    required when no opaque atoms are present."""
    minecraft.validate_world_files(
        files, require_db=not any(_EMBEDDED_RE.match(str(n)) for n in files))


def _edit_level_dat(files, mutate):
    """Parse level.dat with the detailed parser, mutate(root) ->
    change labels, rebuild in the exact wrap the cloud gave us
    (worldtools.teleport_player_to_spawn pattern). Returns
    (new_level_dat_bytes, changes)."""
    detailed = minecraft.parse_level_dat_detailed(files['level.dat'])
    version, root, trailing, _declared, hb, _off, nlen = detailed
    changes = mutate(root)
    return minecraft.build_level_dat(
        version, root, trailing, header_bytes=hb, original_nbt_len=nlen,
        codec=getattr(detailed, 'codec', None),
        codec_trailing=getattr(detailed, 'codec_trailing', b''),
        original_encoded_len=getattr(detailed, 'encoded_len', None),
        wrapper_prefix=getattr(detailed, 'wrapper_prefix', b'')), changes


# ------------------------------------------------------- give me items
def _identifiers(pack, folder, root_key):
    """[(identifier, pack-relative file)] actually declared under
    folder/ in one visible pack, Bedrock-tolerant JSON. Unreadable
    files and ids that fail the strict identifier regex are skipped
    (never repaired into a guess); the conflict report still sees
    the file path itself."""
    out = []
    for name, data in sorted((pack.get('files') or {}).items()):
        if not name.startswith(folder) or not name.lower().endswith('.json'):
            continue
        try:
            obj = moblab._bedrock_json(data)[0]
            ident = ((obj.get(root_key) or {}).get('description') or {}
                     ).get('identifier')
        except Exception:
            continue
        if isinstance(ident, str) and _ID_RE.match(ident):
            out.append((ident, name))
    return out


def list_addon_items(files):
    """[{'id', 'pack', 'packId', 'folder', 'file'}] for every item
    identifier declared by a bound, visible behavior pack in this
    world (items/*.json, minecraft:item description.identifier).
    Bound packs whose folder is not in the download contribute
    nothing -- their items cannot be read, so they are not listed."""
    out = []
    for pack in moblab._visible_packs(files):
        if pack['kind'] != 'behavior':
            continue
        for ident, name in _identifiers(pack, 'items/', 'minecraft:item'):
            out.append({'id': ident, 'pack': pack['name'],
                        'packId': pack['uuid'], 'folder': pack['folder'],
                        'file': name})
    return out


def _check_picks(picks, addon_items):
    """Validated [{'id', 'count', 'source'}] or a plain refusal.
    Vanilla: bare id or minecraft:<id>, must be in items_data.
    Addon: the exact namespaced id a pack in this world declares."""
    if not isinstance(picks, (list, tuple)) or not picks:
        raise MinecraftError('Pick at least one item first. Nothing was changed.')
    if len(picks) > GIVE_MAX_PICKS:
        raise MinecraftError('Wockcraft gives at most %d item kinds in one '
                             'pack. Nothing was changed.' % GIVE_MAX_PICKS)
    addon = {}
    for item in addon_items or ():
        if isinstance(item, dict) and isinstance(item.get('id'), str):
            addon.setdefault(item['id'], item.get('pack') or 'addon pack')
    checked, seen = [], set()
    for pick in picks:
        if not isinstance(pick, dict):
            raise MinecraftError('Each item pick must be {"id": ..., '
                                 '"count": ...}. Nothing was changed.')
        raw, count = pick.get('id'), pick.get('count', 1)
        if isinstance(count, bool) or not isinstance(count, int) \
                or not 1 <= count <= GIVE_MAX_AMOUNT:
            raise MinecraftError('Item count must be a whole number from 1 '
                                 'to %d (the /give limit). Nothing was '
                                 'changed.' % GIVE_MAX_AMOUNT)
        if not isinstance(raw, str) or not raw:
            raise MinecraftError('An item pick has no id. Nothing was changed.')
        if raw in addon:
            ident, source = raw, addon[raw]
        elif _VANILLA_RE.match(raw) and raw in _VANILLA:
            ident, source = 'minecraft:' + raw, 'vanilla'
        elif raw.startswith('minecraft:') and raw[10:] in _VANILLA \
                and _ID_RE.match(raw):
            ident, source = raw, 'vanilla'
        else:
            raise MinecraftError(
                'Item %r is not a vanilla id Wockcraft knows and no pack '
                'in this world declares it; refusing to guess. Nothing '
                'was changed.' % raw)
        if not _ID_RE.match(ident):   # belt and braces before a command line
            raise MinecraftError('Item id %r is not a safe identifier. '
                                 'Nothing was changed.' % raw)
        if ident in seen:
            raise MinecraftError('Item %s was picked twice; set one count '
                                 'for it. Nothing was changed.' % ident)
        seen.add(ident)
        checked.append({'id': ident, 'count': count, 'source': source})
    return checked


def build_give_items_pack(picks, addon_items=(), min_engine_version=None):
    """Wockcraft's own tiny behavior pack, in the exact dict shape
    moblab.attach_packs takes (kind/name/header_name/uuid/version/
    files/dependencies/min_engine_version/module_types/repairs),
    plus 'give_tag', 'give_items' and 'warning' for the coordinator.

    Fresh header+module uuids and a once-tag/function name derived
    from the header uuid every call, so a second give pack never
    collides with the first (same function path across packs would
    resolve to one pack; same tag would never fire again). The tick
    function gives to every player WITHOUT the tag, then tags them,
    in the same tick: once per player, survival and cheats-off OK
    (server-run), and a player who has not loaded yet simply gets
    theirs on a later tick. Honest edges: every player who ever
    joins this world gets the items once, not only the owner; a
    full inventory drops the overflow like any /give; the pack
    stays attached ticking one cheap selector check until removed
    on the packs list."""
    items = _check_picks(picks, addon_items)
    mev = list(min_engine_version) if min_engine_version else [1, 16, 0]
    if len(mev) != 3 or not all(isinstance(v, int) and not isinstance(v, bool)
                                and v >= 0 for v in mev):
        raise MinecraftError('min_engine_version must be [x, y, z]. '
                             'Nothing was changed.')
    header_uuid, module_uuid = str(uuid.uuid4()), str(uuid.uuid4())
    stamp = header_uuid.replace('-', '')[:16]
    tag = 'wockcraft_give_' + stamp
    function = 'wockcraft/give_' + stamp
    lines = ['# Wockcraft give-me-items: once per player, then the tag '
             'stops it forever.']
    lines += ['give @a[tag=!%s] %s %d' % (tag, i['id'], i['count'])
              for i in items]
    lines.append('tag @a[tag=!%s] add %s' % (tag, tag))
    name = 'Wockcraft items'
    manifest = {'format_version': 2,
                'header': {'name': name,
                           'description': 'Gives the items you picked in '
                                          'Wockcraft, once per player.',
                           'uuid': header_uuid, 'version': [1, 0, 0],
                           'min_engine_version': mev},
                'modules': [{'type': 'data', 'uuid': module_uuid,
                             'version': [1, 0, 0]}]}
    return {'kind': 'behavior', 'name': name, 'header_name': name,
            'uuid': header_uuid, 'version': [1, 0, 0], 'dependencies': [],
            'min_engine_version': mev, 'module_types': ['data'],
            'repairs': [], 'give_tag': tag, 'give_items': items,
            'warning': ACHIEVEMENTS_WARNING,
            'files': {'manifest.json': json.dumps(manifest, indent=2).encode(),
                      'functions/tick.json': json.dumps(
                          {'values': [function]}, indent=2).encode(),
                      'functions/%s.mcfunction' % function:
                          ('\n'.join(lines) + '\n').encode()}}


def attach_give_items(world_files, picks):
    """(new_files, changes): validate picks against items_data plus
    the addon items actually in this world, then attach through the
    proven moblab.attach_packs pipeline (10-char folder, bindings,
    pack history). min_engine_version is the world's own
    baseGameVersion when level.dat carries one."""
    _display, nums = moblab._world_base_version(world_files)
    mev = (list(nums[:3]) + [0, 0, 0])[:3] if nums else None
    pack = build_give_items_pack(picks, list_addon_items(world_files), mev)
    files, changes = moblab.attach_packs(world_files, [pack],
                                         creator_notes=False)
    changes.append('Give me items: %s -- once per player when the world '
                   'loads, survival OK, no cheats needed (the tick '
                   'function runs as the server). Every player who joins '
                   'gets them once; a full inventory drops the overflow.'
                   % ', '.join('%d x %s' % (i['count'], i['id'])
                               for i in pack['give_items']))
    changes.append(ACHIEVEMENTS_WARNING)
    changes.append('Unproven on Xbox until you open the world there and '
                   'the items land. Backup is kept; nothing is sent until '
                   'Send to Xbox. Remove the Wockcraft items pack any '
                   'time after they land.')
    return files, changes


# ---------------------------------------------------------- experiments
def list_experiments(files):
    """{'present': bool, 'experiments': [{'key', 'value', 'enabled',
    'editable', 'tagType'}], 'note': str}. ONLY keys actually in
    this world's level.dat experiments compound, in stored order;
    a world without the compound lists none, never a known-keys
    menu. Non-integer tags are shown uneditable, not coerced."""
    if 'level.dat' not in files:
        raise MinecraftError('level.dat missing; nothing was changed.')
    _v, root = minecraft.parse_level_dat(files['level.dat'])
    exp = root.get('experiments')
    note = ('Only experiment keys this world already carries. '
            'Wockcraft never adds a key the game did not write, and '
            'flipping one here is unproven on Xbox until the world '
            'opens there; experiments can also block achievements.')
    if exp is None or exp.type != COMPOUND:
        return {'present': False, 'experiments': [], 'note': note}
    out = []
    for key, tag in exp.value.items():
        editable = tag.type in (BYTE, INT)
        out.append({'key': key,
                    'value': tag.value if editable else None,
                    'enabled': bool(tag.value) if editable else None,
                    'editable': editable, 'tagType': tag.type})
    return {'present': True, 'experiments': out, 'note': note}


def apply_experiments(files, flips):
    """(new_files, changes). flips: {key: bool} for keys present in
    the experiments compound only; an absent or non-integer key
    refuses the whole edit. Tag types are preserved. No companion
    flag (experiments_ever_used etc.) is touched unless the caller
    flips that exact present key -- nothing guessed."""
    _validate(files)
    if not isinstance(flips, dict) or not flips:
        raise MinecraftError('No experiment changes were picked. '
                             'Nothing was changed.')
    for key, value in flips.items():
        if not isinstance(value, bool) and value not in (0, 1):
            raise MinecraftError('Experiment %s must be true or false. '
                                 'Nothing was changed.' % key)
    def mutate(root):
        exp = root.get('experiments')
        if exp is None or exp.type != COMPOUND:
            raise MinecraftError('This world has no experiments compound '
                                 'in level.dat; Wockcraft will not invent '
                                 'one. Nothing was changed.')
        for key in flips:   # validate everything before changing anything
            tag = exp.value.get(key)
            if tag is None:
                raise MinecraftError('Experiment %r is not in this world; '
                                     'only keys the game already wrote can '
                                     'be flipped. Nothing was changed.' % key)
            if tag.type not in (BYTE, INT):
                raise MinecraftError('Experiment %s is not an on/off tag in '
                                     'this world. Nothing was changed.' % key)
        changes = []
        for key, value in flips.items():
            tag, want = exp.value[key], 1 if value else 0
            if bool(tag.value) != bool(want):
                exp.value[key] = Tag(tag.type, want)
                changes.append('Experiment %s %s [experimental]'
                               % (key, 'on' if want else 'off'))
        return changes or ['Experiments already set that way; no change.']
    new = dict(files)
    new['level.dat'], changes = _edit_level_dat(files, mutate)
    _validate(new)
    return new, changes


# ----------------------------------------------- pack order + conflicts
def _bindings(files, kind):
    bind = next((b for k, b, _f in moblab._PACK_BINDINGS if k == kind), None)
    if bind is None:
        raise MinecraftError('Pack kind must be behavior or resource. '
                             'Nothing was changed.')
    return bind, moblab._read_bindings(files, bind)


def reorder_packs(files, kind, pack_ids):
    """(new_files, changes): rewrite one bindings file in exactly
    the given order. pack_ids must be a permutation of the pack_ids
    already bound (same ids, each once); entry dicts survive
    verbatim. Refuses when an entry carries a 'priority' field:
    whether that overrides array order is not verified, so silently
    reordering under it could claim a change that never happens."""
    _validate(files)
    bind, entries = _bindings(files, kind)
    if not entries:
        raise MinecraftError('No %s packs are attached to this world. '
                             'Nothing was changed.' % kind)
    if any(not isinstance(e, dict) or not e.get('pack_id') for e in entries):
        raise MinecraftError('%s has an entry with no pack_id; refusing to '
                             'reorder what Wockcraft cannot identify. '
                             'Nothing was changed.' % bind)
    if any('priority' in e for e in entries):
        raise MinecraftError('%s entries carry a priority field, and '
                             'whether it overrides list order is not '
                             'verified; refusing to fake a reorder. '
                             'Nothing was changed.' % bind)
    current = [str(e['pack_id']) for e in entries]
    if len(set(i.lower() for i in current)) != len(current):
        raise MinecraftError('%s binds the same pack twice; fix that first. '
                             'Nothing was changed.' % bind)
    wanted = [str(i) for i in (pack_ids or ())]
    by_id = {i.lower(): e for i, e in zip(current, entries)}
    if len(wanted) != len(current) \
            or {i.lower() for i in wanted} != set(by_id):
        raise MinecraftError('The new %s order must list every attached '
                             'pack exactly once. Nothing was changed.' % kind)
    new = dict(files)
    new[bind] = json.dumps([by_id[i.lower()] for i in wanted],
                           indent=2).encode()
    _validate(new)
    names = {str(p['pack_id']).lower(): p.get('name')
             for p in moblab.list_attached_packs(files)}
    return new, ['%s pack order: %s. Which end of %s Minecraft treats as '
                 'the top of the stack is not verified (see the conflict '
                 'report), so check the world in game. [experimental]'
                 % (kind.capitalize(),
                    ' > '.join(names.get(i.lower()) or i for i in wanted),
                    bind)]


def pack_conflict_report(files):
    """{'packs': [...], 'fileConflicts': [...], 'itemConflicts': [...],
    'entityConflicts': [...], 'notChecked': [...], 'priorityNote': str}

    Bound, visible packs only; a bound pack with no folder in the
    download is named in notChecked, never assumed clean. File
    conflicts are the same pack-relative path in 2+ packs of the
    same kind (manifest.json/pack_icon.png excluded -- every pack
    owns those; functions/tick.json is flagged additive per
    Microsoft). Identifier conflicts are behavior-pack items/
    entities declaring the same id.

    Winner: NOT claimed. The in-game rule is documented (top of the
    Active list wins; minecraft.wiki Behavior Pack: bottom-most
    loads first), but sources disagree on how the bindings JSON
    array maps to that list (checked 2026-12-11: server guides say
    both "last pack wins" and "packs listed higher in the file take
    priority"), and no Xbox world has proven it here. Each conflict
    therefore carries every pack's array index and winner=None."""
    packs, not_checked, order = [], [], {}
    for kind, bind, _f in moblab._PACK_BINDINGS:
        try:
            entries = moblab._read_bindings(files, bind)
        except Exception:
            not_checked.append({'kind': kind, 'packId': None, 'name': None,
                                'reason': bind + ' is not readable JSON'})
            continue
        for i, e in enumerate(entries):
            if isinstance(e, dict) and e.get('pack_id'):
                order[(kind, str(e['pack_id']).lower())] = i
    visible = moblab._visible_packs(files)
    for pack in visible:
        pack['order'] = order.get((pack['kind'], pack['uuid']))
        packs.append({'kind': pack['kind'], 'name': pack['name'],
                      'packId': pack['uuid'], 'folder': pack['folder'],
                      'order': pack['order'], 'files': len(pack['files'])})
    seen = {(p['kind'], p['uuid']) for p in visible}
    for (kind, pid), i in sorted(order.items()):
        if (kind, pid) not in seen:
            not_checked.append({'kind': kind, 'packId': pid, 'name': None,
                                'reason': 'bound at index %d but its folder '
                                          'is not in this download' % i})
    def ref(pack):
        return {'name': pack['name'], 'packId': pack['uuid'],
                'order': pack['order']}
    file_conflicts = []
    for kind in ('behavior', 'resource'):
        paths = {}
        for pack in visible:
            if pack['kind'] != kind:
                continue
            for path in pack['files']:
                if path not in ('manifest.json', 'pack_icon.png'):
                    paths.setdefault(path, []).append(pack)
        for path, owners in sorted(paths.items()):
            if len(owners) > 1:
                entry = {'kind': kind, 'path': path, 'winner': None,
                         'packs': [ref(p) for p in owners]}
                if path == 'functions/tick.json':
                    entry['note'] = ('tick.json is additive (Microsoft): '
                                     'every pack\'s tick functions run, so '
                                     'this overlap is normally harmless.')
                file_conflicts.append(entry)
    def ident_conflicts(folder, root_key):
        found = {}
        for pack in visible:
            if pack['kind'] != 'behavior':
                continue
            for ident, name in _identifiers(pack, folder, root_key):
                found.setdefault(ident, []).append((pack, name))
        return [{'id': ident, 'winner': None,
                 'packs': [dict(ref(p), file=n) for p, n in owners]}
                for ident, owners in sorted(found.items())
                if len({p['uuid'] for p, _n in owners}) > 1]
    return {'packs': packs, 'fileConflicts': file_conflicts,
            'itemConflicts': ident_conflicts('items/', 'minecraft:item'),
            'entityConflicts': ident_conflicts('entities/', 'minecraft:entity'),
            'notChecked': not_checked,
            'priorityNote': ('In game the pack at the top of the Active '
                             'list wins, but which end of the bindings '
                             'file is the top is not verified, so no '
                             'winner is claimed; order is each pack\'s '
                             'index in its bindings file.')}


# ------------------------------------------------------ rename / duplicate
def _check_name(new_name):
    if not isinstance(new_name, str):
        raise MinecraftError('World name must be text. Nothing was changed.')
    name = new_name.strip()
    if not name or len(name) > NAME_MAX_CHARS \
            or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise MinecraftError('World name must be 1-%d characters with no '
                             'line breaks or control characters. Nothing '
                             'was changed.' % NAME_MAX_CHARS)
    return name


def rename_world(files, new_name):
    """(new_files, changes): level.dat LevelName AND levelname.txt,
    together, the pair Minecraft maintains (app.prepare_xbox_world_
    files). levelname.txt is written raw UTF-8; the send path wraps
    logical files as Xbox atoms. Coordinator note: the cloud index
    displayName is app.py's job -- a replace send must pass
    display_name=new_name (today _send_import_replace only gets one
    for imports, and the level.dat-only send_back path does not set
    it at all), or the Xbox list may keep the old label until
    Minecraft rewrites it."""
    _validate(files)
    name = _check_name(new_name)
    def mutate(root):
        tag = root.get('LevelName')
        if tag is None or tag.type != STRING:
            raise MinecraftError('level.dat has no LevelName string to '
                                 'rename; refusing to invent one. Nothing '
                                 'was changed.')
        old = tag.value
        root['LevelName'] = Tag(STRING, name)
        return ['World renamed: %s -> %s (level.dat LevelName + '
                'levelname.txt together)' % (old, name)]
    new = dict(files)
    new['level.dat'], changes = _edit_level_dat(files, mutate)
    new['levelname.txt'] = name.encode('utf-8')
    _validate(new)
    return new, changes


def duplicate_world_files(files, new_name=None):
    """Pure file-set transform for Duplicate world. Returns
    {'files', 'displayName', 'changes', 'integration'}.

    Every downloaded file carries over byte-for-byte except the
    rename pair (opaque EMBEDDED_ atoms, db/, packs, CLOUD_* --
    nothing dropped on a guess; level.dat_old keeps the old name
    inside it, as a real copy would). Default name is "<old> copy",
    trimmed to the 64-char cap.

    Container naming is deliberately NOT reimplemented here: the
    proven 1.0.25 route is app.new_world_container_name() (WORLD<
    base64(12-char internal id)>,savedgame) inside
    app._send_import_new, with displayName read from LevelName.
    See 'integration' for the exact coordinator wiring -- in
    particular a duplicate must never ride the replace path."""
    _validate(files)
    if new_name is None:
        _v, root = minecraft.parse_level_dat(files['level.dat'])
        tag = root.get('LevelName')
        if tag is None or tag.type != STRING or not str(tag.value).strip():
            raise MinecraftError('level.dat has no LevelName to copy a '
                                 'name from; type the duplicate\'s name. '
                                 'Nothing was changed.')
        base = str(tag.value).strip()
        new_name = (base[:NAME_MAX_CHARS - 5].rstrip() + ' copy')
    new, changes = rename_world(files, new_name)
    name = _check_name(new_name)
    return {'files': new, 'displayName': name,
            'changes': ['Duplicate world prepared as "%s": %d files copied '
                        'byte-for-byte except the name. The original world '
                        'is not touched.' % (name, len(new))] + changes + [
                        'Unproven on Xbox until the copy shows in '
                        'Minecraft there; the new-container format is the '
                        'proven 1.0.25 import one.'],
            'integration': (
                'Coordinator: files, encoded, sent = '
                'app.prepare_xbox_world_files(result["files"])  # '
                'canonical=True, ensure_levelname default; then '
                'app._send_import_new(storage, files, encoded, '
                'embedded=True, atom_names=sent). Do NOT set '
                'pending_import and call send_import while a world is '
                'downloaded: send_import sees container+manifest and '
                'REPLACES the downloaded world. A duplicate needs its '
                'own pending flag/route that branches to '
                '_send_import_new before the replacing check. '
                '_send_import_new generates the WORLD<base64 internal '
                'id>,savedgame name, sets displayName from LevelName, '
                'creates with no If-Match, read-back verifies, lists '
                'the index, and adopts the NEW container as the '
                'session (UI must say the copy is now the open world).')}


# ------------------------------------------------------------ world icon
def validate_world_icon(data):
    """{'format': 'jpeg', 'width', 'height', 'bytes'} for a real JPEG,
    or a plain refusal. world_icon.jpeg must be JPEG; the engine is
    stdlib-only and cannot encode JPEG, so a PNG is refused, never
    silently renamed (the UI canvas can export JPEG before upload).
    Dimensions come from the JPEG start-of-frame marker; nothing is
    cropped or resized here and no such claim is made."""
    data = bytes(data or b'')
    if len(data) > ICON_MAX_BYTES:
        raise MinecraftError('World icon is over 5 MB. Nothing was changed.')
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        raise MinecraftError('That image is a PNG; world_icon.jpeg must be '
                             'a JPEG and the engine cannot convert it. '
                             'Export it as JPEG first. Nothing was changed.')
    if len(data) < 4 or not data.startswith(b'\xff\xd8\xff') \
            or not data.endswith(b'\xff\xd9'):
        raise MinecraftError('That image is not a complete JPEG (no JPEG '
                             'start/end markers). Nothing was changed.')
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            break
        marker = data[i + 1]
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7 or marker == 0x01:
            i += 2; continue
        size = int.from_bytes(data[i + 2:i + 4], 'big')
        if size < 2 or i + 2 + size > len(data):
            break
        # Start of frame (baseline/progressive etc.), not DHT/JPG/DAC.
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC) \
                and size >= 7:
            height = int.from_bytes(data[i + 5:i + 7], 'big')
            width = int.from_bytes(data[i + 7:i + 9], 'big')
            if width and height:
                return {'format': 'jpeg', 'width': width, 'height': height,
                        'bytes': len(data)}
            break
        i += 2 + size
    raise MinecraftError('That JPEG has no readable picture frame; '
                         'refusing it. Nothing was changed.')


def set_world_icon(files, data):
    """(new_files, changes): world_icon.jpeg replaced with the exact
    bytes given (raw; the send path wraps it). Stale world_icon.png/
    .jpg entries are dropped so two icons never compete, and that is
    said out loud. Vanilla thumbnails are 800x450 (app.py); another
    size is accepted with a warning, not resized behind your back."""
    _validate(files)
    info = validate_world_icon(data)
    new = dict(files)
    dropped = [n for n in ('world_icon.png', 'world_icon.jpg') if n in new]
    for n in dropped:
        del new[n]
    new['world_icon.jpeg'] = bytes(data)
    _validate(new)
    changes = ['Custom world icon: world_icon.jpeg (%dx%d, %d bytes). '
               'The app converts any image it can open to an 800x450 '
               'JPEG first. Minecraft retakes this picture every time '
               'you save and quit the world, so a custom icon lasts '
               'until the world is next played -- send it last, with '
               'Minecraft fully closed on the Xbox.'
               % (info['width'], info['height'], info['bytes'])]
    if (info['width'], info['height']) != (800, 450):
        changes.append('Minecraft\'s own thumbnails are 800x450; yours is '
                       '%dx%d, so the game may stretch or ignore it -- '
                       'unproven until you see it on Xbox.'
                       % (info['width'], info['height']))
    if dropped:
        changes.append('Removed the old %s so two icons do not compete.'
                       % ' and '.join(dropped))
    return new, changes
