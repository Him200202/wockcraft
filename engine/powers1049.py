# Wockcraft - GNU GPL v3; see LICENSE. Based on Save Garage by NotHGM.
"""1.0.49 Powers pack: Wockcraft's own script behavior pack.

One generated behavior pack ("Wockcraft Powers") with stable header /
module UUIDs, so re-applying replaces the pack in place through
moblab.attach_packs (same UUID = replaced cleanly) instead of stacking
copies, and turning every toggle off detaches it through
moblab.remove_pack. Only the powers the user picked are written into
scripts/main.js -- a power that is off is not in the file at all, and
the first line is a machine-readable marker
(// wockcraft-powers: double_jump,vein_miner) so the UI can show what
is attached when a world loads, read from the pack itself.

Script API routes (Microsoft Learn Script API, stable @minecraft/server;
checked 2026-12-18):
  * Manifest: format_version 2, header min_engine_version, a "data"
    module plus a "script" module (language javascript, entry
    scripts/main.js), dependencies [{module_name: "@minecraft/server",
    version: "2.12.0"}]. 2.12.0 is the stable @minecraft/server
    released with Bedrock 26.70 (26.71 hotfix keeps it); the 26.70
    changelog's Script API changes are additive (new classes/APIs
    released from beta, error-context improvements) with no removal
    or change to any API used here. Every API used
    here (world.afterEvents.playerBreakBlock, world.beforeEvents.
    entityHurt, system.runInterval, Entity.applyImpulse/addEffect/
    getVelocity/isOnGround/isJumping/isSneaking, Dimension.getEntities/
    runCommand, Block.typeId/location) exists in the stable API, so no
    Beta APIs experiment is needed. min_engine_version [1, 26, 70] is
    the floor that ships @minecraft/server 2.12.0; on an older game
    the pack is refused plainly instead of half-loading. 1.0.50 bumped
    this from 2.0.0/[1,21,0] so the pack asks for the current stable
    API on Professor's 26.71 instead of a years-old one.
  * Double jump: the Script API has no jump-button event. The standard
    route (used by public double-jump addons) is polling
    player.isJumping / isOnGround every tick: leaving the ground arms
    the second jump once the button is released (or the player starts
    falling), and the next isJumping rising edge in mid-air fires an
    upward applyImpulse that first cancels downward velocity.
  * Vein miner / tree feller: world.afterEvents.playerBreakBlock
    gives the broken block's typeId (brokenBlockPermutation.type.id)
    and location; connected blocks of the same type are flood-filled
    (26 neighbours, hard cap) and broken with the server command
    `setblock x y z air destroy`, which drops their loot like a normal
    break. Sneaking while breaking disables both, the usual opt-out.
    Honest edge: the extra blocks do not get Fortune/Silk Touch from
    the tool, and tool durability is only spent on the first block.
  * Item magnet: every 2 ticks, item entities within 6 blocks are
    teleported part-way to the player until vanilla pickup takes them.
  * Super speed: the vanilla speed effect (amplifier 2 = Speed III),
    refreshed before it expires, no particles.
  * No fall damage: world.beforeEvents.entityHurt with
    damageSource.cause "fall" is cancelled for players.

Every power registers inside its own try/catch and every tick/event
body is wrapped, so one failing power cannot kill the pack or the
others. A behavior pack disables achievement earning on the world;
the UI and the change labels say so plainly.

UNPROVEN LIVE: no powers pack has been opened in Minecraft on Xbox
yet. The pack/container format is the proven attach route; the game
running this script there is not claimed until Professor opens a
world with it.
"""
import json
import re
import uuid

from . import moblab
from .minecraft import MinecraftError

POWERS = (
    ('double_jump', 'Double jump',
     'Press jump again in mid-air for a second jump.'),
    ('vein_miner', 'Vein miner',
     'Breaking an ore breaks the whole connected vein (max 64). '
     'Sneak to break just one.'),
    ('tree_feller', 'Tree feller',
     'Breaking a log fells the whole connected tree (max 128 logs). '
     'Sneak to break just one.'),
    ('item_magnet', 'Item magnet',
     'Dropped items within 6 blocks fly to you.'),
    ('super_speed', 'Super speed',
     'Permanent Speed III, no particles.'),
    ('no_fall_damage', 'No fall damage',
     'Falls never hurt you.'),
)
POWER_IDS = tuple(p[0] for p in POWERS)
POWER_LABELS = {p[0]: p[1] for p in POWERS}

PACK_NAME = 'Wockcraft Powers'
# Stable UUIDs (uuid5 of fixed names): re-applying replaces this pack
# instead of stacking a second copy, on every world, forever.
_NS = uuid.UUID('8f3a2c1e-5b6d-4a7f-9c0e-1d2b3a4f5e6d')
HEADER_UUID = str(uuid.uuid5(_NS, 'wockcraft-powers-header'))
DATA_UUID = str(uuid.uuid5(_NS, 'wockcraft-powers-data'))
SCRIPT_UUID = str(uuid.uuid5(_NS, 'wockcraft-powers-script'))
PACK_VERSION = [1, 0, 0]
MIN_ENGINE_VERSION = [1, 26, 70]
SERVER_MODULE_VERSION = '2.12.0'
MARKER_RE = re.compile(r'// wockcraft-powers:([a-z_,]*)')
ACHIEVEMENTS_WARNING = ('Achievements: this is a behavior pack, so '
                        'achievement earning is disabled on this world.')


def _check_enabled(enabled):
    if enabled is None:
        enabled = []
    if not isinstance(enabled, (list, tuple)):
        raise MinecraftError('Powers must be a list of power names. '
                             'Nothing was changed.')
    out = []
    for name in enabled:
        if name not in POWER_IDS:
            raise MinecraftError('Unknown power %r; Wockcraft only has: '
                                 '%s. Nothing was changed.'
                                 % (name, ', '.join(POWER_IDS)))
        if name not in out:
            out.append(name)
    # Canonical order, whatever order the UI sent.
    return [p for p in POWER_IDS if p in out]


# ------------------------------------------------------------- script
_PREAMBLE = '''import { world, system } from "@minecraft/server";

// Wockcraft Powers -- generated by Wockcraft. Only the powers picked
// in Wockcraft are in this file. Each power is wrapped so one failing
// power cannot kill the pack or the others.
function safe(name, fn) {
  try { fn(); } catch (e) { console.warn("[Wockcraft Powers] " + name + ": " + e); }
}
'''

_DOUBLE_JUMP = '''
// Double jump: no jump-button event exists in the Script API, so poll
// isJumping/isOnGround. Leaving the ground arms the second jump once
// the button is released (or the fall starts); the next jump press in
// mid-air fires an upward impulse that cancels downward velocity.
safe("double_jump", () => {
  const state = new Map();
  system.runInterval(() => {
    for (const player of world.getAllPlayers()) {
      safe("double_jump tick", () => {
        let s = state.get(player.id);
        if (!s) { s = { armed: false, wasJumping: false, used: false }; state.set(player.id, s); }
        if (player.isOnGround) { s.armed = false; s.used = false; s.wasJumping = false; return; }
        if (player.isFlying || player.isGliding || player.isInWater || player.isClimbing) return;
        const vy = player.getVelocity().y;
        if (!s.used && !s.armed && (!player.isJumping || vy < -0.05)) s.armed = true;
        if (s.armed && player.isJumping && !s.wasJumping) {
          s.armed = false; s.used = true;
          player.applyImpulse({ x: 0, y: Math.min(0.95, 0.55 - Math.min(vy, 0)), z: 0 });
        }
        s.wasJumping = !!player.isJumping;
      });
    }
  }, 1);
});
'''

_BREAK_HELPER = '''
// Shared flood-fill break for vein miner / tree feller. Extra blocks
// break via the server setblock-destroy command so their loot drops;
// they do not get Fortune/Silk Touch and cost no extra durability.
function breakConnected(event, matches, cap) {
  const start = event.block.location;
  const typeId = event.brokenBlockPermutation.type.id;
  if (!matches(typeId)) return;
  const dim = event.dimension;
  const seen = new Set([start.x + "," + start.y + "," + start.z]);
  const queue = [start];
  const found = [];
  while (queue.length && found.length < cap) {
    const at = queue.shift();
    for (let dx = -1; dx <= 1; dx++) for (let dy = -1; dy <= 1; dy++) for (let dz = -1; dz <= 1; dz++) {
      if (!dx && !dy && !dz) continue;
      const p = { x: at.x + dx, y: at.y + dy, z: at.z + dz };
      const key = p.x + "," + p.y + "," + p.z;
      if (seen.has(key)) continue;
      seen.add(key);
      let block;
      try { block = dim.getBlock(p); } catch (e) { continue; }
      if (block && block.typeId === typeId) { found.push(p); queue.push(p); }
    }
  }
  for (const p of found.slice(0, cap)) {
    safe("breakConnected setblock", () => {
      dim.runCommand("setblock " + p.x + " " + p.y + " " + p.z + " air destroy");
    });
  }
}
'''

_VEIN_MINER = '''
// Vein miner: breaking an ore breaks the connected vein (max 64).
// Sneak while breaking for a single block.
safe("vein_miner", () => {
  world.afterEvents.playerBreakBlock.subscribe((event) => {
    safe("vein_miner break", () => {
      if (event.player.isSneaking) return;
      breakConnected(event,
        (id) => id.endsWith("_ore") || id === "minecraft:ancient_debris", 64);
    });
  });
});
'''

_TREE_FELLER = '''
// Tree feller: breaking a log fells the connected trunk (max 128).
// Leaves are left to decay. Sneak while breaking for a single log.
safe("tree_feller", () => {
  world.afterEvents.playerBreakBlock.subscribe((event) => {
    safe("tree_feller break", () => {
      if (event.player.isSneaking) return;
      breakConnected(event,
        (id) => id.endsWith("_log") || id.endsWith("_stem"), 128);
    });
  });
});
'''

_ITEM_MAGNET = '''
// Item magnet: dropped items within 6 blocks slide to the player
// until vanilla pickup takes them.
safe("item_magnet", () => {
  system.runInterval(() => {
    for (const player of world.getAllPlayers()) {
      safe("item_magnet tick", () => {
        const at = player.location;
        const items = player.dimension.getEntities({
          type: "minecraft:item", location: at, maxDistance: 6 });
        for (const item of items) {
          safe("item_magnet pull", () => {
            const p = item.location;
            const dx = at.x - p.x, dy = (at.y + 0.5) - p.y, dz = at.z - p.z;
            const dist = Math.sqrt(dx * dx + dy * dy + dz * dz);
            if (dist < 1.2) return;
            const step = Math.min(0.6, dist - 0.8);
            item.teleport({ x: p.x + dx / dist * step,
                            y: p.y + dy / dist * step,
                            z: p.z + dz / dist * step });
          });
        }
      });
    }
  }, 2);
});
'''

_SUPER_SPEED = '''
// Super speed: vanilla Speed III, refreshed before it expires.
safe("super_speed", () => {
  system.runInterval(() => {
    for (const player of world.getAllPlayers()) {
      safe("super_speed tick", () => {
        player.addEffect("speed", 60, { amplifier: 2, showParticles: false });
      });
    }
  }, 20);
});
'''

_NO_FALL_DAMAGE = '''
// No fall damage: cancel fall hurt before it lands, players only.
safe("no_fall_damage", () => {
  world.beforeEvents.entityHurt.subscribe((event) => {
    safe("no_fall_damage hurt", () => {
      if (event.hurtEntity.typeId === "minecraft:player" &&
          String(event.damageSource.cause) === "fall") {
        event.cancel = true;
      }
    });
  });
});
'''

_SECTIONS = {
    'double_jump': _DOUBLE_JUMP,
    'vein_miner': _VEIN_MINER,
    'tree_feller': _TREE_FELLER,
    'item_magnet': _ITEM_MAGNET,
    'super_speed': _SUPER_SPEED,
    'no_fall_damage': _NO_FALL_DAMAGE,
}


def build_script(enabled):
    """scripts/main.js for exactly the enabled powers, marker first."""
    enabled = _check_enabled(enabled)
    parts = ['// wockcraft-powers:' + ','.join(enabled), _PREAMBLE]
    if 'vein_miner' in enabled or 'tree_feller' in enabled:
        parts.append(_BREAK_HELPER)
    for power in enabled:
        parts.append(_SECTIONS[power])
    return '\n'.join(parts)


def build_powers_pack(enabled):
    """The pack dict moblab.attach_packs takes, stable UUIDs."""
    enabled = _check_enabled(enabled)
    if not enabled:
        raise MinecraftError('No powers picked; turning every power off '
                             'removes the pack instead. Nothing was '
                             'changed.')
    labels = ', '.join(POWER_LABELS[p] for p in enabled)
    manifest = {
        'format_version': 2,
        'header': {'name': PACK_NAME,
                   'description': 'Powers picked in Wockcraft: ' + labels,
                   'uuid': HEADER_UUID, 'version': PACK_VERSION,
                   'min_engine_version': MIN_ENGINE_VERSION},
        'modules': [
            {'type': 'data', 'uuid': DATA_UUID, 'version': PACK_VERSION},
            {'type': 'script', 'language': 'javascript',
             'uuid': SCRIPT_UUID, 'version': PACK_VERSION,
             'entry': 'scripts/main.js'}],
        'dependencies': [{'module_name': '@minecraft/server',
                          'version': SERVER_MODULE_VERSION}]}
    return {'kind': 'behavior', 'name': PACK_NAME,
            'header_name': PACK_NAME, 'uuid': HEADER_UUID,
            'version': PACK_VERSION,
            'dependencies': manifest['dependencies'],
            'min_engine_version': MIN_ENGINE_VERSION,
            'module_types': ['data', 'script'], 'repairs': [],
            'powers': enabled, 'warning': ACHIEVEMENTS_WARNING,
            'files': {'manifest.json': json.dumps(manifest, indent=2).encode(),
                      'scripts/main.js': build_script(enabled).encode()}}


def current_powers(files):
    """{'attached', 'powers', 'detectable'} read from the world itself:
    bound in world_behavior_packs.json, and the enabled list from the
    marker line in the pack's own script when its folder is visible.
    A bound pack whose folder is not in the download is attached but
    not detectable -- said so, never guessed."""
    bound = False
    try:
        entries = moblab._read_bindings(files, 'world_behavior_packs.json')
    except Exception:
        entries = []
    for e in entries:
        if isinstance(e, dict) and \
                str(e.get('pack_id')).lower() == HEADER_UUID:
            bound = True
    if not bound:
        return {'attached': False, 'powers': [], 'detectable': True}
    for pack in moblab._visible_packs(files):
        if pack['uuid'] != HEADER_UUID:
            continue
        script = (pack.get('files') or {}).get('scripts/main.js') or b''
        m = MARKER_RE.search(script.decode('utf-8', 'replace'))
        if m:
            powers = [p for p in m.group(1).split(',') if p in POWER_IDS]
            return {'attached': True, 'powers': powers, 'detectable': True}
        return {'attached': True, 'powers': [], 'detectable': False}
    return {'attached': True, 'powers': [], 'detectable': False}


def apply_powers(files, enabled):
    """(new_files, changes): attach/replace the powers pack with
    exactly the enabled powers, or detach it when all are off.
    Chaining onto a pending send is the coordinator's job, exactly
    like give-items."""
    enabled = _check_enabled(enabled)
    if not enabled:
        if not current_powers(files)['attached']:
            return dict(files), [
                'Powers: all off, and no Wockcraft Powers pack is '
                'attached to this world, so nothing changed.']
        new, changes = moblab.remove_pack(files, 'behavior', HEADER_UUID)
        return new, ['Powers: all off -- Wockcraft Powers pack removed '
                     'from this world.'] + changes
    pack = build_powers_pack(enabled)
    new, changes = moblab.attach_packs(files, [pack], creator_notes=False)
    changes.append('Powers on: %s. One Wockcraft Powers pack; applying '
                   'again replaces it, turning all off removes it. '
                   'Vein miner / tree feller extra blocks drop their '
                   'loot but get no Fortune/Silk Touch, and sneak '
                   'breaks a single block.'
                   % ', '.join(POWER_LABELS[p] for p in enabled))
    changes.append(ACHIEVEMENTS_WARNING)
    changes.append('Unproven on Xbox until you open the world there and '
                   'the powers work. Backup is kept; nothing is sent '
                   'until Send to Xbox.')
    return new, changes
