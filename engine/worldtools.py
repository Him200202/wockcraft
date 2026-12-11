# Wockcraft - GNU GPL v3; see LICENSE. Based on Save Garage by NotHGM.
"""World rescue, seed info, chunk-reset feasibility.

Chunk reset assessment: resetting chunks means deleting/rewriting LevelDB
records (subchunks, digp digests, actorprefix entries) in Mojang's modified
LevelDB. Same blocker as entity editing (see moblab.py): a pure-Python reader
is feasible, a safe pure-Python writer is not shippable unproven against
customer worlds. Native route: bundle Mojang leveldb-mcpe / Amulet bindings.
Until then chunk reset is a validated dry-run plan only — it never writes.
"""
import re

from . import minecraft
from .minecraft import MinecraftError, Tag, COMPOUND, LIST, DOUBLE, INT

def rescue_report(files):
    """Read-only health checks. Returns {checks:[{name, ok, detail}]}."""
    checks = []
    def add(name, ok, detail):
        checks.append({'name': name, 'ok': bool(ok), 'detail': detail})
    add('level.dat present', 'level.dat' in files,
        'found' if 'level.dat' in files else 'MISSING — world will not load')
    add('db/ LevelDB present', any(n.startswith('db/') for n in files),
        '%d db files' % sum(1 for n in files if n.startswith('db/')))
    root = None
    if 'level.dat' in files:
        try:
            _v, root = minecraft.parse_level_dat(files['level.dat'])
            add('level.dat parses', True, 'NBT structure valid')
        except MinecraftError as e:
            add('level.dat parses', False, str(e))
    if root is not None:
        for field in ('LevelName', 'GameType', 'Difficulty', 'SpawnX', 'SpawnY', 'SpawnZ'):
            add('field ' + field, field in root,
                str(root[field].value) if field in root else 'missing')
        player = root.get('Player')
        add('player data in level.dat', player is not None and player.type == COMPOUND,
            'present' if player is not None else 'not in level.dat (Wockcraft cannot read LevelDB player data)')
        if player is not None and player.type == COMPOUND:
            p = player.value
            pos = p.get('Pos')
            add('player position', pos is not None,
                str([t.value for t in pos.value[1]]) if pos is not None and pos.type == LIST else 'missing')
            death = p.get('LastDeathPosition') or p.get('DeathPosition')
            add('death location recorded', death is not None,
                'present' if death is not None else 'not recorded in level.dat')
    for bind in ('world_behavior_packs.json', 'world_resource_packs.json'):
        if bind in files:
            import json
            try:
                data = files[bind]
                unwrapped = minecraft.unwrap_xbox_atom(data)
                entries = json.loads((unwrapped[1] if unwrapped else data).decode('utf-8-sig'))
                add(bind, isinstance(entries, list), '%d packs bound' % len(entries))
            except Exception:
                add(bind, False, 'invalid JSON — packs will not load')
    return {'checks': checks, 'healthy': all(c['ok'] for c in checks
            if c['name'] in ('level.dat present', 'db/ LevelDB present', 'level.dat parses'))}

def teleport_player_to_spawn(files):
    """Stuck-player rescue: set Player Pos to world spawn. Returns
    (new_files, changes). Skips plainly if player data is in LevelDB."""
    minecraft.validate_world_files(files)
    _detailed = minecraft.parse_level_dat_detailed(files['level.dat'])
    version, root, trailing, _declared, _hb, _off, _nlen = _detailed
    player = root.get('Player')
    if player is None or player.type != COMPOUND:
        raise MinecraftError('Player data is not in level.dat on this world '
                             '(it lives in LevelDB); teleport needs the native '
                             'LevelDB route. Nothing was changed.')
    if any(root.get(a) is None for a in ('SpawnX', 'SpawnY', 'SpawnZ')):
        raise MinecraftError('World spawn is not in level.dat; Wockcraft '
                             'will not guess it. Nothing was changed.')
    spawn = [float(root[a].value) for a in ('SpawnX', 'SpawnY', 'SpawnZ')]
    p = player.value
    p['Pos'] = Tag(LIST, (DOUBLE, [Tag(DOUBLE, spawn[0]), Tag(DOUBLE, spawn[1] + 1),
                                   Tag(DOUBLE, spawn[2])]))
    # Clear fall damage / motion so rescue does not kill on load.
    p['FallDistance'] = Tag(minecraft.FLOAT, 0.0)
    p['Motion'] = Tag(LIST, (DOUBLE, [Tag(DOUBLE, 0.0)] * 3))
    new = dict(files)
    new['level.dat'] = minecraft.build_level_dat(version, root, trailing,
                                                 header_bytes=_hb,
                                                 original_nbt_len=_nlen,
                                                 codec=getattr(_detailed, "codec", None),
                                                 codec_trailing=getattr(_detailed, "codec_trailing", b""),
                                                 original_encoded_len=getattr(_detailed, "encoded_len", None),
                                                 wrapper_prefix=getattr(_detailed, "wrapper_prefix", b""))
    minecraft.validate_world_files(new)
    return new, ['Player teleported to spawn (%g, %g, %g)' % tuple(spawn)]

def death_location(files):
    """Where data allows: read death position from level.dat player data."""
    if 'level.dat' not in files:
        return {'found': False, 'detail': 'level.dat missing'}
    _v, root = minecraft.parse_level_dat(files['level.dat'])
    player = root.get('Player')
    if player is None or player.type != COMPOUND:
        return {'found': False, 'detail': 'player data not in level.dat (LevelDB)'}
    p = player.value
    for key in ('LastDeathPosition', 'DeathPosition'):
        t = p.get(key)
        if t is not None and t.type == COMPOUND:
            xyz = [t.value.get(a).value if t.value.get(a) else None for a in ('x', 'y', 'z')]
            return {'found': True, 'position': xyz, 'source': key}
        if t is not None and t.type == LIST:
            return {'found': True, 'position': [i.value for i in t.value[1]], 'source': key}
    return {'found': False, 'detail': 'no death position recorded in level.dat'}

def seed_info(files):
    if 'level.dat' not in files:
        raise MinecraftError('level.dat missing; nothing was changed')
    summary = minecraft.world_summary(files['level.dat'])
    return {'seed': summary.get('seed'), 'levelName': summary.get('levelName'),
            'viewer': 'https://www.chunkbase.com/apps/seed-map',
            'guidance': 'Open the seed map viewer and enter the seed + Bedrock '
                        'version. Wockcraft does not fake biome rendering; '
                        'external viewers compute it from the seed.'}

def chunk_reset_plan(x, z, dimension=0, radius=0):
    """Dry-run only. Validates coordinates and explains the native route.
    Never writes: pure-Python LevelDB writing is not safe to ship unproven."""
    x, z, dimension, radius = int(x), int(z), int(dimension), int(radius)
    if dimension not in (0, 1, 2):
        raise MinecraftError('Dimension must be 0 overworld, 1 nether, 2 end')
    if not 0 <= radius <= 16:
        raise MinecraftError('Radius must be 0-16 chunks')
    chunks = [(x + dx, z + dz) for dx in range(-radius, radius + 1)
              for dz in range(-radius, radius + 1)]
    return {'dryRun': True, 'experimental': True, 'chunks': chunks, 'count': len(chunks),
            'dimension': dimension,
            'feasibility': '[experimental] Dry-run/preview only, not a write: chunk data lives in '
                           'Mojang LevelDB (subchunk/digp/actorprefix records). '
                           'Safe reset needs the native leveldb-mcpe route; '
                           'pure-Python writing risks corrupting the world. '
                           'Backup + Send to Xbox confirmation will gate any future '
                           'experimental write once the native route is verified.'}


def import_structure(files, data, filename='structure.mcstructure'):
    """[experimental] Validate a .mcstructure (little-endian NBT root
    compound: format_version / size / structure) and store it under
    structures/ in the world. Placement is in-game via a structure block
    (Load, name = file name without extension). Returns (new, changes)."""
    minecraft.validate_world_files(files)
    if not data or len(data) > 200 * 1024 * 1024:
        raise MinecraftError('Structure file is empty or over 200 MB. Nothing was uploaded.')
    try:
        r = minecraft._Reader(data)
        if r.u8() != minecraft.COMPOUND:
            raise MinecraftError('root is not a compound')
        r.string()
        root = minecraft._read_payload(r, minecraft.COMPOUND)
        if r.i != len(data):
            raise MinecraftError('trailing bytes')
    except MinecraftError as e:
        raise MinecraftError('That file is not a valid .mcstructure NBT (%s). '
                             'Nothing was uploaded.' % e)
    if not ({'format_version', 'size', 'structure'} & set(root)):
        raise MinecraftError('That NBT has no format_version/size/structure, so '
                             'it is not a .mcstructure. Nothing was uploaded.')
    stem = re.sub(r'[^A-Za-z0-9._-]+', '_',
                  str(filename or 'structure').replace('\\', '/').rsplit('/', 1)[-1])
    stem = stem[:-len('.mcstructure')] if stem.lower().endswith('.mcstructure') else stem
    stem = stem.strip('._')[:64] or 'structure'
    dest = 'structures/' + stem + '.mcstructure'
    new = dict(files)
    replaced = dest in new
    new[dest] = bytes(data)
    minecraft.validate_world_files(new)
    return new, ['Structure imported [experimental]: %s%s (%d bytes). Place it '
                 'in-game with a structure block: Load, structure name "%s". '
                 'Wockcraft does not place blocks directly (chunk writes are '
                 'blocked).' % (dest, ' (replaced existing)' if replaced else '',
                                len(data), stem)]
