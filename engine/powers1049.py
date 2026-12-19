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
    ('auto_smelt', 'Auto-smelt',
     'Mined ores drop the smelted ingot instead of raw ore.'),
    ('xp_magnet', 'XP magnet',
     'XP orbs within 8 blocks fly to you.'),
    ('wall_climb', 'Wall climb',
     'Hold jump facing a wall to climb it; sneak to cling.'),
    ('night_vision', 'Night vision',
     'Permanent night vision, no particles.'),
    ('grave', 'Grave on death',
     'Your dropped items go into a chest where you died.'),
    ('backpack', 'Backpack',
     'Sneak + use a chest to swap your inventory with your '
     '27-slot ender storage.'),
)
POWER_IDS = tuple(p[0] for p in POWERS)
POWER_LABELS = {p[0]: p[1] for p in POWERS}

# 1.0.57 All players: live effects for EVERY player in the world,
# including people who join later. Same one Powers pack (no second
# pack, no conflict): the script applies each picked effect on
# playerSpawn (join + respawn) and refreshes it every second for
# world.getAllPlayers(), so a new joiner gets it within a second
# even if a spawn event is missed. Effect names are the vanilla
# Bedrock effect ids Entity.addEffect already uses above (speed,
# night_vision, slow_falling, strength, resistance, jump_boost,
# fire_resistance, water_breathing) plus regeneration/haste, the
# same vanilla ids in minecraft.EFFECT_IDS. Amplifier = level - 1.
ALL_PLAYER_EFFECTS = (
    ('speed', 'Speed'),
    ('jump_boost', 'Jump boost'),
    ('regeneration', 'Regeneration'),
    ('strength', 'Strength'),
    ('resistance', 'Resistance'),
    ('haste', 'Haste'),
    ('night_vision', 'Night vision'),
    ('fire_resistance', 'Fire resistance'),
    ('water_breathing', 'Water breathing'),
    ('slow_falling', 'Slow falling'),
)
ALL_PLAYER_EFFECT_IDS = tuple(e[0] for e in ALL_PLAYER_EFFECTS)
ALL_PLAYER_LABELS = dict(ALL_PLAYER_EFFECTS)
MAX_EFFECT_LEVEL = 5


def _check_all_players(all_players):
    """{effect: level 1..5} canonical order, or a plain refusal."""
    if not all_players:
        return {}
    if not isinstance(all_players, dict):
        raise MinecraftError('All-players effects must be a set of '
                             'effect levels. Nothing was changed.')
    out = {}
    for name, level in all_players.items():
        if name not in ALL_PLAYER_EFFECT_IDS:
            raise MinecraftError(
                'Unknown all-players effect %r; Wockcraft only has: %s. '
                'Nothing was changed.'
                % (name, ', '.join(ALL_PLAYER_EFFECT_IDS)))
        try:
            level = int(level)
        except (TypeError, ValueError):
            raise MinecraftError('All-players %s level must be 1-%d. '
                                 'Nothing was changed.'
                                 % (name, MAX_EFFECT_LEVEL))
        if not 1 <= level <= MAX_EFFECT_LEVEL:
            raise MinecraftError('All-players %s level must be 1-%d. '
                                 'Nothing was changed.'
                                 % (name, MAX_EFFECT_LEVEL))
        out[name] = level
    return {e: out[e] for e in ALL_PLAYER_EFFECT_IDS if e in out}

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
_PREAMBLE = '''import { world, system, ItemStack } from "@minecraft/server";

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
// Super speed: vanilla Speed effect, refreshed every second and on
// spawn. Amplifier is set by Wockcraft (2 = Speed III by default;
// the movement-speed control scales it, see ensure_speed).
safe("super_speed", () => {
  function give(player) {
    safe("super_speed tick", () => {
      player.addEffect("speed", 60, { amplifier: __AMP__, showParticles: false });
    });
  }
  world.afterEvents.playerSpawn.subscribe((event) => give(event.player));
  system.runInterval(() => {
    for (const player of world.getAllPlayers()) give(player);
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

_AUTO_SMELT = """
// Auto-smelt: cancel the ore break and do it ourselves -- block to
// air (no raw drop), smelted item spawned, tool takes 1 durability.
// Silk Touch tools are left alone (vanilla ore drop). No XP orb is
// spawned (the furnace XP is not reproduced). Vein miner's extra
// blocks still drop raw -- only the block you break is smelted.
safe("auto_smelt", () => {
  const SMELT = {
    "minecraft:iron_ore": "minecraft:iron_ingot",
    "minecraft:deepslate_iron_ore": "minecraft:iron_ingot",
    "minecraft:gold_ore": "minecraft:gold_ingot",
    "minecraft:deepslate_gold_ore": "minecraft:gold_ingot",
    "minecraft:nether_gold_ore": "minecraft:gold_ingot",
    "minecraft:copper_ore": "minecraft:copper_ingot",
    "minecraft:deepslate_copper_ore": "minecraft:copper_ingot",
    "minecraft:ancient_debris": "minecraft:netherite_scrap",
    "minecraft:sand": "minecraft:glass",
    "minecraft:red_sand": "minecraft:glass",
    "minecraft:cobblestone": "minecraft:stone",
    "minecraft:netherrack": "minecraft:nether_brick",
    "minecraft:clay": "minecraft:terracotta"
  };
  world.beforeEvents.playerBreakBlock.subscribe((event) => {
    safe("auto_smelt break", () => {
      const out = SMELT[event.block.typeId];
      if (!out) return;
      const tool = event.itemStack;
      try {
        const ench = tool && tool.getComponent("minecraft:enchantable");
        if (ench && ench.getEnchantment("silk_touch")) return;
      } catch (e) {}
      event.cancel = true;
      const dim = event.dimension, at = event.block.location;
      const player = event.player;
      system.run(() => safe("auto_smelt do", () => {
        dim.runCommand("setblock " + at.x + " " + at.y + " " + at.z + " air");
        dim.spawnItem(new ItemStack(out, 1),
                      { x: at.x + 0.5, y: at.y + 0.5, z: at.z + 0.5 });
        try {
          const inv = player.getComponent("minecraft:inventory").container;
          const held = inv.getItem(player.selectedSlotIndex);
          const dur = held && held.getComponent("minecraft:durability");
          if (dur && dur.maxDurability - dur.damage > 1) {
            dur.damage += 1; inv.setItem(player.selectedSlotIndex, held);
          }
        } catch (e) {}
      }));
    });
  });
});
"""

_XP_MAGNET = """
// XP magnet: same pull as item magnet, XP orbs within 8 blocks.
safe("xp_magnet", () => {
  system.runInterval(() => {
    for (const player of world.getAllPlayers()) {
      safe("xp_magnet tick", () => {
        const at = player.location;
        const orbs = player.dimension.getEntities({
          type: "minecraft:xp_orb", location: at, maxDistance: 8 });
        for (const orb of orbs) {
          safe("xp_magnet pull", () => {
            const p = orb.location;
            const dx = at.x - p.x, dy = (at.y + 0.5) - p.y, dz = at.z - p.z;
            const dist = Math.sqrt(dx * dx + dy * dy + dz * dz);
            if (dist < 1.2) return;
            const step = Math.min(0.8, dist - 0.8);
            orb.teleport({ x: p.x + dx / dist * step,
                           y: p.y + dy / dist * step,
                           z: p.z + dz / dist * step });
          });
        }
      });
    }
  }, 2);
});
"""

_WALL_CLIMB = """
// Wall climb: no climb state exists for players in the Script API,
// so poll: holding jump while facing a solid block close in front
// pushes you up it; sneaking against a wall cancels the fall (cling).
safe("wall_climb", () => {
  system.runInterval(() => {
    for (const player of world.getAllPlayers()) {
      safe("wall_climb tick", () => {
        if (player.isFlying || player.isGliding || player.isInWater) return;
        if (!player.isJumping && !player.isSneaking) return;
        const hit = player.getBlockFromViewDirection({ maxDistance: 1.6 });
        if (!hit || !hit.block || hit.block.isAir) return;
        const vy = player.getVelocity().y;
        if (player.isJumping && vy < 0.22) {
          player.applyImpulse({ x: 0, y: 0.22 - vy, z: 0 });
        } else if (player.isSneaking && vy < 0) {
          player.applyImpulse({ x: 0, y: -vy, z: 0 });
        }
      });
    }
  }, 1);
});
"""

_NIGHT_VISION = """
// Night vision: permanent effect, refreshed before it expires.
safe("night_vision", () => {
  system.runInterval(() => {
    for (const player of world.getAllPlayers()) {
      safe("night_vision tick", () => {
        player.addEffect("night_vision", 400,
                         { amplifier: 0, showParticles: false });
      });
    }
  }, 100);
});
"""

_GRAVE = """
// Grave on death: after a player dies, their dropped item entities
// near the death spot are moved into a chest placed there (a second
// chest beside it if more than 27 stacks). Only items the chest
// actually took are removed from the ground; anything that does not
// fit stays dropped. XP orbs are left where they fell. With
// keepInventory on nothing drops, so no grave is made.
safe("grave", () => {
  world.afterEvents.entityDie.subscribe((event) => {
    safe("grave die", () => {
      const dead = event.deadEntity;
      if (!dead || dead.typeId !== "minecraft:player") return;
      const dim = dead.dimension, at = dead.location;
      system.runTimeout(() => safe("grave collect", () => {
        const drops = dim.getEntities({ type: "minecraft:item",
          location: at, maxDistance: 4 });
        if (!drops.length) return;
        const base = { x: Math.floor(at.x), y: Math.floor(at.y),
                       z: Math.floor(at.z) };
        const spots = [base, { x: base.x + 1, y: base.y, z: base.z },
                       { x: base.x, y: base.y + 1, z: base.z },
                       { x: base.x, y: base.y, z: base.z + 1 }];
        const chests = [];
        for (const spot of spots) {
          if (chests.length >= 2) break;
          try {
            const block = dim.getBlock(spot);
            if (block && (block.isAir || block.typeId === "minecraft:water" ||
                          block.typeId === "minecraft:lava")) {
              dim.runCommand("setblock " + spot.x + " " + spot.y + " " +
                             spot.z + " chest");
              const placed = dim.getBlock(spot);
              const inv = placed && placed.getComponent("minecraft:inventory");
              if (inv && inv.container) chests.push(inv.container);
            }
          } catch (e) {}
        }
        if (!chests.length) return;
        for (const drop of drops) {
          safe("grave store", () => {
            const comp = drop.getComponent("minecraft:item");
            const stack = comp && comp.itemStack;
            if (!stack) return;
            for (const chest of chests) {
              if (!chest.addItem(stack.clone())) { drop.remove(); return; }
            }
          });
        }
      }), 2);
    });
  });
});
"""

_BACKPACK = """
// Backpack: Bedrock has no script API to open a chest screen from a
// held item, so this swaps instead -- sneak + use a chest in hand
// swaps your first 27 inventory slots with your ender storage (the
// same 27 slots an ender chest shows; survives death). Sneak + use
// again to swap back. The chest in hand is not placed or used up.
safe("backpack", () => {
  world.beforeEvents.itemUse.subscribe((event) => {
    safe("backpack use", () => {
      const player = event.source;
      if (!player || player.typeId !== "minecraft:player") return;
      if (!event.itemStack || event.itemStack.typeId !== "minecraft:chest") return;
      if (!player.isSneaking) return;
      event.cancel = true;
      system.run(() => safe("backpack swap", () => {
        const inv = player.getComponent("minecraft:inventory").container;
        const ender = player.getComponent("minecraft:ender_inventory").container;
        if (!inv || !ender) return;
        const held = player.selectedSlotIndex;
        for (let i = 0; i < 27; i++) {
          if (i === held) continue;
          const a = inv.getItem(i), b = ender.getItem(i);
          inv.setItem(i, b ? b.clone() : undefined);
          ender.setItem(i, a ? a.clone() : undefined);
        }
        player.sendMessage("Backpack: inventory swapped with ender storage.");
      }));
    });
  });
});
"""

_SECTIONS = {
    'double_jump': _DOUBLE_JUMP,
    'vein_miner': _VEIN_MINER,
    'tree_feller': _TREE_FELLER,
    'item_magnet': _ITEM_MAGNET,
    'super_speed': _SUPER_SPEED,
    'no_fall_damage': _NO_FALL_DAMAGE,
    'auto_smelt': _AUTO_SMELT,
    'xp_magnet': _XP_MAGNET,
    'wall_climb': _WALL_CLIMB,
    'night_vision': _NIGHT_VISION,
    'grave': _GRAVE,
    'backpack': _BACKPACK,
}


_ALL_PLAYERS_JS = '''
// All players: picked effects for everyone in the world, including
// people who join later. Applied on spawn (join + respawn) and
// refreshed every second for every player, no particles.
safe("all_players", () => {
  const EFFECTS = __EFFECTS__;
  function give(player) {
    safe("all_players give", () => {
      for (const [fx, amp] of EFFECTS) {
        player.addEffect(fx, 60, { amplifier: amp, showParticles: false });
      }
    });
  }
  world.afterEvents.playerSpawn.subscribe((event) => give(event.player));
  system.runInterval(() => {
    for (const player of world.getAllPlayers()) give(player);
  }, 20);
});
'''


def build_script(enabled, injects=None, morph=None, scale=1,
                 events=None, freq=3, all_players=None, speed_amp=2):
    """scripts/main.js: markers first, powers, crazy pack, injects
    loaded by dynamic import so one bad inject cannot kill Powers."""
    enabled = _check_enabled(enabled)
    all_players = _check_all_players(all_players)
    injects, morph, scale, events, freq = _check_crazy(
        injects, morph, scale, events, freq)
    parts = ['// wockcraft-powers:' + ','.join(enabled),
             '// wockcraft-all-players:' + ','.join(
                 '%s:%d' % kv for kv in all_players.items()),
             '// wockcraft-injects:' + ','.join(
                 i['name'].replace(',', ' ') for i in injects),
             '// wockcraft-morph:' + (morph or ''),
             '// wockcraft-scale:' + str(scale),
             '// wockcraft-events:' + ','.join(events) + ':' + str(freq),
             '// wockcraft-speed-amp:' + str(int(speed_amp)),
             _PREAMBLE]
    if 'vein_miner' in enabled or 'tree_feller' in enabled:
        parts.append(_BREAK_HELPER)
    for power in enabled:
        section = _SECTIONS[power]
        if power == 'super_speed':
            section = section.replace('__AMP__', str(int(speed_amp)))
        parts.append(section)
    if all_players:
        parts.append(_ALL_PLAYERS_JS.replace('__EFFECTS__', json.dumps(
            [[fx, level - 1] for fx, level in all_players.items()])))
    if morph:
        parts.append(_MORPH_JS.replace('__MORPH__', json.dumps(morph)))
    if scale != 1:
        parts.append(_SCALE_JS.replace('__SCALE__', str(scale)))
    if events:
        parts.append(_EVENTS_JS.replace('__EVENTS__', json.dumps(events))
                     .replace('__FREQ__', str(freq)))
    for i, inj in enumerate(injects):
        parts.append(
            'safe("inject %s", () => { import("./inject_%d.js")'
            '.catch(e => console.warn("[Wockcraft inject %s] " + e)); });'
            % (inj['name'].replace('"', "'"), i,
               inj['name'].replace('"', "'")))
    return '\n'.join(parts)


def build_powers_pack(enabled, injects=None, morph=None, scale=1,
                      events=None, freq=3, all_players=None, speed_amp=2):
    """The pack dict moblab.attach_packs takes, stable UUIDs."""
    enabled = _check_enabled(enabled)
    all_players = _check_all_players(all_players)
    injects, morph, scale, events, freq = _check_crazy(
        injects, morph, scale, events, freq)
    if not enabled and not injects and not morph and scale == 1 \
            and not events and not all_players:
        raise MinecraftError('Nothing picked; turning everything off '
                             'removes the pack instead. Nothing was '
                             'changed.')
    labels = ', '.join(
        [POWER_LABELS[p] for p in enabled] +
        ['All players %s %d' % (ALL_PLAYER_LABELS[fx], level)
         for fx, level in all_players.items()])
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
            'powers': enabled, 'all_players': all_players,
            'warning': ACHIEVEMENTS_WARNING,
            'files': dict(
                {'manifest.json': json.dumps(manifest, indent=2).encode(),
                 'scripts/main.js': build_script(
                     enabled, injects, morph, scale, events, freq,
                     all_players, speed_amp).encode()},
                **{'scripts/inject_%d.js' % i: inj['code'].encode()
                   for i, inj in enumerate(injects)})}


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
        return {'attached': False, 'powers': [], 'detectable': True,
                'injects': [], 'morph': None, 'scale': 1,
                'events': [], 'eventFreq': 3, 'allPlayers': {}, 'speedAmp': None}
    for pack in moblab._visible_packs(files):
        if pack['uuid'] != HEADER_UUID:
            continue
        script = (pack.get('files') or {}).get('scripts/main.js') or b''
        text = script.decode('utf-8', 'replace')
        m = MARKER_RE.search(text)
        if m:
            powers = [p for p in m.group(1).split(',') if p in POWER_IDS]
            def marker(key):
                mm = re.search(r'// wockcraft-' + key + r':(.*)', text)
                return mm.group(1).strip() if mm else ''
            ap = {}
            for item in marker('all-players').split(','):
                fx, _, lvl = item.partition(':')
                if fx in ALL_PLAYER_EFFECT_IDS and lvl.isdigit():
                    ap[fx] = max(1, min(MAX_EFFECT_LEVEL, int(lvl)))
            ev = marker('events')
            ev_list, _, ev_freq = ev.rpartition(':')
            return {'attached': True, 'powers': powers, 'detectable': True,
                    'injects': [x for x in marker('injects').split(',')
                                if x],
                    'morph': marker('morph') or None,
                    'scale': float(marker('scale') or 1),
                    'events': [x for x in ev_list.split(',') if x in EVENTS],
                    'eventFreq': int(ev_freq or 3), 'allPlayers': ap,
                    'speedAmp': (int(marker('speed-amp'))
                                 if marker('speed-amp').isdigit()
                                 else None)}
        return {'attached': True, 'powers': [], 'detectable': False,
                    'injects': [], 'morph': None, 'scale': 1,
                    'events': [], 'eventFreq': 3, 'allPlayers': {}, 'speedAmp': None}
    return {'attached': True, 'powers': [], 'detectable': False,
                    'injects': [], 'morph': None, 'scale': 1,
                    'events': [], 'eventFreq': 3, 'allPlayers': {}, 'speedAmp': None}


def apply_powers(files, enabled, injects=None, morph=None,
                 scale=1, events=None, freq=3, all_players=None,
                 speed_amp=2):
    """(new_files, changes): attach/replace the powers pack with
    exactly the enabled powers, or detach it when all are off.
    Chaining onto a pending send is the coordinator's job, exactly
    like give-items."""
    enabled = _check_enabled(enabled)
    all_players = _check_all_players(all_players)
    injects, morph, scale, events, freq = _check_crazy(
        injects, morph, scale, events, freq)
    if not enabled and not injects and not morph and scale == 1 \
            and not events and not all_players:
        if not current_powers(files)['attached']:
            return dict(files), [
                'Powers: all off, and no Wockcraft Powers pack is '
                'attached to this world, so nothing changed.']
        new, changes = moblab.remove_pack(files, 'behavior', HEADER_UUID)
        return new, ['Powers: all off -- Wockcraft Powers pack removed '
                     'from this world.'] + changes
    pack = build_powers_pack(enabled, injects, morph, scale,
                             events, freq, all_players, speed_amp)
    new, changes = moblab.attach_packs(files, [pack], creator_notes=False)
    changes.append('Powers on: %s. One Wockcraft Powers pack; applying '
                   'again replaces it, turning all off removes it. '
                   'Vein miner / tree feller extra blocks drop their '
                   'loot but get no Fortune/Silk Touch, and sneak '
                   'breaks a single block.'
                   % (', '.join(POWER_LABELS[p] for p in enabled)
                      or 'no powers, all-players effects only'))
    if all_players:
        changes.append(
            'All players (live effects): %s -- everyone in the world, '
            'including people who join later, on join/respawn and '
            'refreshed every second. Same one Wockcraft Powers pack; '
            'turning every effect and power off removes it. Stored '
            'stats for players already saved in the world are the '
            'separate All players (saved players) section.'
            % ', '.join('%s %d' % (ALL_PLAYER_LABELS[fx], level)
                        for fx, level in all_players.items()))
    if injects:
        changes.append('Script injects on: %s (syntax-checked by %s; '
                       'never run on this PC). A bad script can break '
                       'world behavior -- only inject scripts you trust.'
                       % (', '.join(i['name'] for i in injects),
                          injects[0]['how']))
    if morph:
        changes.append('Morph: %s -- abilities (%s) + companion mob. '
                       'Your model and hitbox do not change; Bedrock '
                       'scripts cannot swap them.'
                       % (MORPHS[morph][0], MORPHS[morph][1]))
    if scale != 1:
        changes.append('Giant/Tiny: %sx -- tries the scale component '
                       'if the game exposes one and says so in chat '
                       'if not. Hitbox/camera/doors may not follow.'
                       % scale)
    if events:
        changes.append('World events: %s (every %s night(s) where '
                       'nightly). Meteor shower fireballs can damage '
                       'blocks -- play on a copy first.'
                       % (', '.join(EVENT_LABELS[e] for e in events), freq))
    changes.append(ACHIEVEMENTS_WARNING)
    changes.append('Unproven on Xbox until you open the world there and '
                   'the powers work. Nothing is sent until Send to Xbox.')
    return new, changes

def speed_amplifier_for(movement):
    """Movement-speed value -> Speed effect amplifier.

    Vanilla Speed adds +20% per level, so matching a requested
    multiple of the 0.1 normal speed needs level
    round((movement/0.1 - 1) / 0.2): 0.2 -> Speed V (2x),
    0.35 -> Speed XII (3.4x), 0.6 -> Speed XXV (6x). Capped at
    amplifier 49 (Speed L, 11x) so an extreme typed value stays
    fast instead of unplayable. None at/below normal speed.
    """
    try:
        v = float(movement)
    except (TypeError, ValueError):
        return None
    if v <= 0.1:
        return None
    level = round((v / 0.1 - 1) / 0.2)
    return max(0, min(49, level - 1))


def _recover_injects(files):
    """Inject scripts already in the attached pack, so rebuilding it
    for speed never drops them."""
    for pack in moblab._visible_packs(files):
        if pack['uuid'] != HEADER_UUID:
            continue
        out = []
        pfiles = pack.get('files') or {}
        script = (pfiles.get('scripts/main.js') or b'').decode(
            'utf-8', 'replace')
        m = re.search(r'// wockcraft-injects:(.*)', script)
        names = [x for x in (m.group(1).strip().split(',')
                             if m else []) if x]
        for i, name in enumerate(names):
            code = pfiles.get('scripts/inject_%d.js' % i)
            if code is not None:
                out.append({'name': name, 'code': code.decode(
                    'utf-8', 'replace'), 'how': 'already in pack'})
        return out
    return []


def ensure_speed(files, movement):
    """1.0.60: the movement-speed control, wired to what works.

    Bedrock resets abilities walkSpeed/flySpeed to 0.1/0.05 on load
    (minecraft.wiki: "always 0.1" / "always 0.05") and derives the
    player's movement from them, so saved movement/walk fields sent
    fine and still moved slow in game (Professor, 26.71, 1.0.59).
    The live route is the Speed effect re-applied every second.
    movement > 0.1 attaches/replaces the one Powers pack with
    super_speed at the scaled amplifier, preserving every other
    power/effect/inject already on the world. movement <= 0.1
    removes only a speed this route added (marker present); a
    manually toggled Super speed is left alone.
    Returns (new_files, changes).
    """
    cur = current_powers(files)
    if cur['attached'] and not cur['detectable']:
        raise MinecraftError(
            'A Wockcraft Powers pack is attached but its contents '
            'are not in this download, so speed cannot be added '
            'without risking the powers already on it. Nothing '
            'was changed.')
    amp = speed_amplifier_for(movement)
    if amp is None:
        if cur.get('speedAmp') is None or \
                'super_speed' not in cur['powers']:
            return dict(files), []
        enabled = [p for p in cur['powers'] if p != 'super_speed']
        new, changes = apply_powers(
            files, enabled, injects=_recover_injects(files),
            morph=cur['morph'], scale=cur['scale'],
            events=cur['events'], freq=cur['eventFreq'],
            all_players=cur['allPlayers'])
        return new, ['Movement speed back to normal: the Speed '
                     'effect pack speed was removed.'] + changes
    enabled = list(cur['powers'])
    if 'super_speed' not in enabled:
        enabled.append('super_speed')
    new, changes = apply_powers(
        files, enabled, injects=_recover_injects(files),
        morph=cur['morph'], scale=cur['scale'],
        events=cur['events'], freq=cur['eventFreq'],
        all_players=cur['allPlayers'], speed_amp=amp)
    return new, [
        'Movement speed %g: the game resets saved walk/movement '
        'speed on load, so Wockcraft attached the Speed effect '
        '(Speed level %d, about %gx normal, refreshed every '
        'second) in the Wockcraft Powers pack. Set movement speed '
        'back to 0.1 and Send to remove it. A behavior pack '
        'disables achievement earning on this world.'
        % (float(movement), amp + 1, 1 + 0.2 * (amp + 1))] + changes


# ------------------------------------------------- 1.0.54 crazy pack
# Script Injects + Morph + Giant/Tiny + World Events, same pack.
# Honest limits (researched 2026-12-18): Bedrock has no Java-style
# minecraft:scale player attribute and no script API to swap the
# player model; true morph/scale addons override vanilla entity
# files in a behavior+resource pack pair. Wockcraft ships one
# behavior pack and bundles no Mojang models/textures, so Morph is
# abilities + a companion mob beside you (your model/hitbox do not
# change) and Giant/Tiny tries the scale component if the game
# exposes one to scripts, saying so in chat if it does not.
MORPHS = {
    'bat': ('Bat', 'slow falling, night vision, speed'),
    'ghast': ('Ghast', 'fire resistance, slow falling'),
    'dolphin': ('Dolphin', 'water breathing, dolphin grace'),
    'spider': ('Spider', 'wall climb, speed, night vision'),
    'enderman': ('Enderman', 'speed, strength'),
    'zombie': ('Zombie', 'strength, resistance, slow'),
    'skeleton': ('Skeleton', 'speed, jump boost'),
    'iron_golem': ('Iron Golem', 'strength II, resistance II, slow'),
    'bee': ('Bee', 'slow falling, speed, jump boost'),
    'wolf': ('Wolf', 'speed, strength, night vision'),
}
SCALES = (0.25, 0.5, 1, 2, 4)
EVENTS = ('blood_moon', 'meteor_shower', 'mob_invasion', 'treasure_hunt')
EVENT_LABELS = {'blood_moon': 'Blood moon',
                'meteor_shower': 'Meteor shower',
                'mob_invasion': 'Mob invasion',
                'treasure_hunt': 'Treasure hunt'}
MAX_INJECT_BYTES = 256 * 1024
MAX_INJECTS = 20


def check_inject(name, code):
    """Validate one inject without executing it. Returns (name, code).
    Syntax: node --check when node is on this PC, else a bracket/
    string balance check -- the label says which ran."""
    name = str(name or '').strip()
    if not name or len(name) > 60:
        raise MinecraftError('Give the script a name (max 60 chars).')
    if not isinstance(code, str) or not code.strip():
        raise MinecraftError('Script %r is empty.' % name)
    if len(code.encode()) > MAX_INJECT_BYTES:
        raise MinecraftError('Script %r is over the %d KB cap.'
                             % (name, MAX_INJECT_BYTES // 1024))
    return name, code


def syntax_check(code):
    """(ok, how, error). Never executes the code."""
    import shutil, subprocess, tempfile, os
    node = shutil.which('node')
    if node:
        with tempfile.NamedTemporaryFile('w', suffix='.mjs',
                                         delete=False) as f:
            f.write(code); path = f.name
        try:
            r = subprocess.run([node, '--check', path],
                               capture_output=True, text=True, timeout=20)
            if r.returncode:
                err = (r.stderr or 'syntax error').strip().splitlines()
                return False, 'node --check', err[0][:200] if err else 'syntax error'
            return True, 'node --check', ''
        finally:
            os.unlink(path)
    # Balance check: brackets outside strings/comments/template lits.
    stack, i, n = [], 0, len(code)
    pairs = {')': '(', ']': '[', '}': '{'}
    while i < n:
        c = code[i]
        if code.startswith('//', i):
            j = code.find('\n', i); i = n if j < 0 else j
        elif code.startswith('/*', i):
            j = code.find('*/', i + 2)
            if j < 0: return False, 'balance check', 'unterminated comment'
            i = j + 2
        elif c in '"\'`':
            j = i + 1
            while j < n and code[j] != c:
                j += 2 if code[j] == '\\' else 1
            if j >= n: return False, 'balance check', 'unterminated string'
            i = j + 1
        elif c in '([{':
            stack.append(c); i += 1
        elif c in ')]}':
            if not stack or stack.pop() != pairs[c]:
                return False, 'balance check', 'unbalanced %r' % c
            i += 1
        else:
            i += 1
    if stack:
        return False, 'balance check', 'unclosed %r' % stack[-1]
    return True, 'balance check (no node on this PC)', ''


_MORPH_JS = '''
// Morph (abilities + companion): Bedrock scripts cannot swap the
// player model or hitbox. You get the mob's abilities and a named
// companion mob that follows you; your own model does not change.
safe("morph", () => {
  const MORPH = __MORPH__;
  const EFFECTS = {
    bat: [["slow_falling",0],["night_vision",0],["speed",1]],
    ghast: [["fire_resistance",0],["slow_falling",0]],
    dolphin: [["water_breathing",0],["dolphins_grace",0]],
    spider: [["speed",1],["night_vision",0]],
    enderman: [["speed",1],["strength",0]],
    zombie: [["strength",0],["resistance",0],["slowness",0]],
    skeleton: [["speed",1],["jump_boost",1]],
    iron_golem: [["strength",1],["resistance",1],["slowness",0]],
    bee: [["slow_falling",0],["speed",1],["jump_boost",1]],
    wolf: [["speed",1],["strength",0],["night_vision",0]]
  };
  const companions = new Map();
  system.runInterval(() => {
    for (const player of world.getAllPlayers()) {
      safe("morph tick", () => {
        for (const [fx, amp] of (EFFECTS[MORPH] || [])) {
          player.addEffect(fx, 60, { amplifier: amp, showParticles: false });
        }
        if (MORPH === "spider" && player.isJumping &&
            !player.isFlying && !player.isInWater) {
          const hit = player.getBlockFromViewDirection({ maxDistance: 1.6 });
          const vy = player.getVelocity().y;
          if (hit && hit.block && !hit.block.isAir && vy < 0.22) {
            player.applyImpulse({ x: 0, y: 0.22 - vy, z: 0 });
          }
        }
        let mate = companions.get(player.id);
        if (!mate || !mate.isValid) {
          mate = player.dimension.spawnEntity("minecraft:" + MORPH,
            { x: player.location.x + 1.5, y: player.location.y,
              z: player.location.z });
          mate.nameTag = player.name + " (morph)";
          companions.set(player.id, mate);
        } else {
          const p = player.location, m = mate.location;
          const dx = p.x - m.x, dy = p.y - m.y, dz = p.z - m.z;
          if (dx*dx + dy*dy + dz*dz > 100) {
            mate.teleport({ x: p.x + 1.5, y: p.y, z: p.z });
          }
        }
      });
    }
  }, 20);
});
'''

_SCALE_JS = '''
// Giant/Tiny: Bedrock has no Java minecraft:scale player attribute.
// This tries the scale component if scripts can reach one and tells
// you in chat if the game does not expose it. Hitbox/camera/doors
// may not follow the visual size. Unproven on Xbox.
safe("scale", () => {
  const SCALE = __SCALE__;
  const told = new Set();
  system.runInterval(() => {
    for (const player of world.getAllPlayers()) {
      safe("scale tick", () => {
        let done = false;
        for (const id of ["minecraft:scale", "minecraft:attribute.scale"]) {
          try {
            const comp = player.getComponent(id);
            if (comp && comp.setCurrentValue) {
              comp.setCurrentValue(SCALE); done = true; break;
            }
            if (comp && "value" in comp) { comp.value = SCALE; done = true; break; }
          } catch (e) {}
        }
        if (!done && !told.has(player.id)) {
          told.add(player.id);
          player.sendMessage("Wockcraft Giant/Tiny: this game does not " +
            "expose player scale to scripts, so size did not change.");
        }
      });
    }
  }, 100);
});
'''

_EVENTS_JS = '''
// World Events: checked every 5 seconds against time of day.
// Blood moon: crimson fog, buffed monsters, bonus loot from kills.
// Meteor shower: fireballs fall near players at night (no block
// damage is NOT guaranteed -- play on a copy first).
// Mob invasion: waves of hostile mobs near players at night.
// Treasure hunt: a buried chest near a random player each day,
// coordinates in chat.
safe("world_events", () => {
  const EVENTS = __EVENTS__;
  const FREQ = __FREQ__;
  let active = false, lastDay = -1, huntDay = -1;
  function isNight() {
    const t = world.getTimeOfDay();
    return t >= 13000 && t <= 23000;
  }
  function day() { return Math.floor(world.getAbsoluteTime() / 24000); }
  system.runInterval(() => {
    safe("world_events tick", () => {
      const night = isNight();
      const tonight = night && (day() % FREQ === 0);
      if (tonight && !active) {
        active = true;
        for (const p of world.getAllPlayers()) {
          safe("event start", () => {
            if (EVENTS.includes("blood_moon")) {
              p.runCommand("fog @s push minecraft:fog_crimson_forest wockcraft_blood_moon");
            }
            p.sendMessage("\\u00a74\\u00a7lWorld event tonight: " +
              EVENTS.map(e => e.replaceAll("_", " ")).join(", ") + "!");
          });
        }
      }
      if (!night && active) {
        active = false;
        for (const p of world.getAllPlayers()) {
          safe("event end", () => {
            p.runCommand("fog @s remove wockcraft_blood_moon");
            p.sendMessage("The world event is over. Dawn breaks.");
          });
        }
      }
      if (active && EVENTS.includes("blood_moon")) {
        for (const p of world.getAllPlayers()) {
          safe("blood buff", () => {
            const mobs = p.dimension.getEntities({ location: p.location,
              maxDistance: 48, families: ["monster"] });
            for (const m of mobs) {
              m.addEffect("strength", 120, { amplifier: 0, showParticles: false });
              m.addEffect("speed", 120, { amplifier: 0, showParticles: false });
            }
          });
        }
      }
      if (active && EVENTS.includes("meteor_shower")) {
        for (const p of world.getAllPlayers()) {
          safe("meteor", () => {
            if (Math.random() < 0.5) return;
            const a = p.location;
            const x = a.x + (Math.random() * 40 - 20);
            const z = a.z + (Math.random() * 40 - 20);
            p.dimension.spawnEntity("minecraft:fireball",
              { x: x, y: a.y + 30, z: z });
          });
        }
      }
      if (active && EVENTS.includes("mob_invasion")) {
        for (const p of world.getAllPlayers()) {
          safe("invasion", () => {
            const kinds = ["zombie", "skeleton", "spider", "creeper"];
            for (let i = 0; i < 2; i++) {
              const a = p.location;
              const ang = Math.random() * Math.PI * 2;
              p.dimension.spawnEntity(
                "minecraft:" + kinds[Math.floor(Math.random() * kinds.length)],
                { x: a.x + Math.cos(ang) * 20, y: a.y + 1,
                  z: a.z + Math.sin(ang) * 20 });
            }
          });
        }
      }
      if (EVENTS.includes("treasure_hunt") && !night && huntDay !== day()) {
        huntDay = day();
        const players = world.getAllPlayers();
        if (players.length) {
          safe("treasure", () => {
            const p = players[Math.floor(Math.random() * players.length)];
            const a = p.location;
            const x = Math.floor(a.x + (Math.random() * 200 - 100));
            const z = Math.floor(a.z + (Math.random() * 200 - 100));
            const y = Math.floor(a.y);
            p.dimension.runCommand("setblock " + x + " " + y + " " + z + " chest");
            const block = p.dimension.getBlock({ x: x, y: y, z: z });
            const inv = block && block.getComponent("minecraft:inventory");
            if (inv && inv.container) {
              inv.container.addItem(new ItemStack("minecraft:emerald", 4));
              inv.container.addItem(new ItemStack("minecraft:gold_ingot", 8));
              inv.container.addItem(new ItemStack("minecraft:diamond", 2));
            }
            world.sendMessage("Treasure hunt: a chest appeared near " +
              x + ", " + y + ", " + z + "!");
          });
        }
      }
    });
  }, 100);
  if (EVENTS.includes("blood_moon")) {
    world.afterEvents.entityDie.subscribe((event) => {
      safe("blood loot", () => {
        if (!active) return;
        const dead = event.deadEntity;
        if (!dead || dead.typeId === "minecraft:player") return;
        const loot = ["minecraft:iron_ingot", "minecraft:gold_ingot",
                      "minecraft:emerald"];
        dead.dimension.spawnItem(
          new ItemStack(loot[Math.floor(Math.random() * loot.length)], 1),
          dead.location);
      });
    });
  }
});
'''


def _check_crazy(injects, morph, scale, events, freq):
    injects = list(injects or [])
    if len(injects) > MAX_INJECTS:
        raise MinecraftError('At most %d script injects per world.'
                             % MAX_INJECTS)
    clean = []
    for item in injects:
        name, code = check_inject(item.get('name'), item.get('code'))
        ok, how, err = syntax_check(code)
        if not ok:
            raise MinecraftError('Script %r failed %s: %s. Nothing '
                                 'was changed.' % (name, how, err))
        clean.append({'name': name, 'code': code, 'how': how})
    if morph is not None and morph not in MORPHS:
        raise MinecraftError('Unknown morph %r.' % (morph,))
    if scale is None:
        scale = 1
    if scale not in SCALES:
        raise MinecraftError('Scale must be one of %s.'
                             % (', '.join(str(s) for s in SCALES),))
    events = [e for e in EVENTS if e in (events or [])]
    if freq not in (1, 3, 7):
        freq = 3
    return clean, morph, scale, events, freq
