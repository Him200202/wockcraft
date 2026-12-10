# Wockcraft - GNU GPL v3; see LICENSE. Based on Save Garage by NotHGM.
"""Minecraft Bedrock level.dat editing: pure-Python little-endian NBT, no deps.

Bedrock level.dat = 8-byte header (version u32 LE, payload length u32 LE)
followed by little-endian NBT whose root is an unnamed compound.
Fail-safe: anything unexpected raises MinecraftError and nothing is written.
"""
import struct

class MinecraftError(RuntimeError):
    pass

# tag ids
END, BYTE, SHORT, INT, LONG, FLOAT, DOUBLE, BYTE_ARRAY, STRING, LIST, COMPOUND, INT_ARRAY, LONG_ARRAY = range(13)

class Tag:
    __slots__ = ("type", "value")
    def __init__(self, type_, value):
        self.type, self.value = type_, value
    def __repr__(self):
        return "Tag(%d, %r)" % (self.type, self.value)

class _Reader:
    def __init__(self, data):
        self.d, self.i = data, 0
    def take(self, n):
        if self.i + n > len(self.d):
            raise MinecraftError("level.dat is truncated; nothing was changed")
        b = self.d[self.i:self.i+n]; self.i += n; return b
    def u8(self): return self.take(1)[0]
    def i8(self): return struct.unpack("<b", self.take(1))[0]
    def i16(self): return struct.unpack("<h", self.take(2))[0]
    def i32(self): return struct.unpack("<i", self.take(4))[0]
    def i64(self): return struct.unpack("<q", self.take(8))[0]
    def f32(self): return struct.unpack("<f", self.take(4))[0]
    def f64(self): return struct.unpack("<d", self.take(8))[0]
    def string(self):
        n = struct.unpack("<H", self.take(2))[0]
        return self.take(n).decode("utf-8", "surrogateescape")

def _read_payload(r, t):
    if t == BYTE: return r.i8()
    if t == SHORT: return r.i16()
    if t == INT: return r.i32()
    if t == LONG: return r.i64()
    if t == FLOAT: return r.f32()
    if t == DOUBLE: return r.f64()
    if t == BYTE_ARRAY:
        n = r.i32()
        if n < 0: raise MinecraftError("Bad byte array in level.dat")
        return r.take(n)
    if t == STRING: return r.string()
    if t == LIST:
        et = r.u8(); n = r.i32()
        if n < 0 or et > LONG_ARRAY: raise MinecraftError("Bad list in level.dat")
        return (et, [Tag(et, _read_payload(r, et)) for _ in range(n)])
    if t == COMPOUND:
        out = {}
        while True:
            ct = r.u8()
            if ct == END: return out
            if ct > LONG_ARRAY: raise MinecraftError("Unknown NBT tag in level.dat")
            name = r.string()
            out[name] = Tag(ct, _read_payload(r, ct))
    if t == INT_ARRAY:
        n = r.i32(); return [r.i32() for _ in range(n)]
    if t == LONG_ARRAY:
        n = r.i32(); return [r.i64() for _ in range(n)]
    raise MinecraftError("Unknown NBT tag in level.dat")

def parse_level_dat(data):
    """Return (header_version, root_compound_dict)."""
    if len(data) < 9:
        raise MinecraftError("level.dat too small; world format not recognised, nothing was changed")
    version, length = struct.unpack("<II", data[:8])
    payload = data[8:]
    if length != len(payload):
        # Some writers pad; only accept exact or longer-declared mismatch as fatal.
        raise MinecraftError("level.dat length mismatch; world format not recognised, nothing was changed")
    r = _Reader(payload)
    t = r.u8()
    if t != COMPOUND:
        raise MinecraftError("level.dat root is not a compound; nothing was changed")
    _name = r.string()
    root = _read_payload(r, COMPOUND)
    if r.i != len(payload):
        raise MinecraftError("level.dat has trailing data; nothing was changed")
    return version, root

def _write_payload(out, t, v):
    if t == BYTE: out += struct.pack("<b", v)
    elif t == SHORT: out += struct.pack("<h", v)
    elif t == INT: out += struct.pack("<i", v)
    elif t == LONG: out += struct.pack("<q", v)
    elif t == FLOAT: out += struct.pack("<f", v)
    elif t == DOUBLE: out += struct.pack("<d", v)
    elif t == BYTE_ARRAY: out += struct.pack("<i", len(v)) + v
    elif t == STRING:
        b = v.encode("utf-8", "surrogateescape"); out += struct.pack("<H", len(b)) + b
    elif t == LIST:
        et, items = v; out += bytes([et]) + struct.pack("<i", len(items))
        for it in items: _write_payload(out, et, it.value)
    elif t == COMPOUND:
        for name, tag in v.items():
            out += bytes([tag.type])
            b = name.encode("utf-8", "surrogateescape"); out += struct.pack("<H", len(b)) + b
            _write_payload(out, tag.type, tag.value)
        out += b"\x00"
    elif t == INT_ARRAY:
        out += struct.pack("<i", len(v))
        for x in v: out += struct.pack("<i", x)
    elif t == LONG_ARRAY:
        out += struct.pack("<i", len(v))
        for x in v: out += struct.pack("<q", x)
    else: raise MinecraftError("Cannot write unknown NBT tag")
    return out

def build_level_dat(version, root):
    payload = bytearray(b"\x0a\x00\x00")
    payload = _write_payload(payload, COMPOUND, root)
    return struct.pack("<II", version, len(payload)) + bytes(payload)

def _set(root, name, type_, value, changes, label):
    old = root.get(name)
    if old is not None and old.type != type_:
        raise MinecraftError("%s has an unexpected type in level.dat; nothing was changed" % name)
    if old is None or old.value != value:
        changes.append(label)
    root[name] = Tag(type_, value)

GAMERULES = {  # option key -> (level.dat tag, value when enabled)
    "keep_inventory": ("keepInventory", 1),
    "mob_griefing_off": ("mobGriefing", 0),
    "daylight_cycle_off": ("doDaylightCycle", 0),
    "weather_cycle_off": ("doWeatherCycle", 0),
    "fall_damage_off": ("fallDamage", 0),
    "fire_tick_off": ("doFireTick", 0),
    "tnt_explodes_off": ("tntExplodes", 0),
    "show_coordinates": ("showCoordinates", 1),
    "natural_regeneration": ("naturalRegeneration", 1),
    "mob_spawning_off": ("doMobSpawning", 0),
    "mob_loot_off": ("doMobLoot", 0),
    "entity_drops_off": ("doEntityDrops", 0),
    "tile_drops_off": ("doTileDrops", 0),
}

def apply_quick_options(data, options):
    """options: dict of selected quick options. Returns (new_bytes, [change labels])."""
    version, root = parse_level_dat(data)
    changes = []
    if options.get("gamemode") in ("creative", "survival", "adventure"):
        mode = {"survival": 0, "creative": 1, "adventure": 2}[options["gamemode"]]
        _set(root, "GameType", INT, mode, changes, "Gamemode: " + options["gamemode"])
    if options.get("enable_cheats"):
        _set(root, "commandsEnabled", BYTE, 1, changes, "Cheats/commands enabled")
        if "cheatsEnabled" in root:
            _set(root, "cheatsEnabled", BYTE, 1, changes, "Cheats enabled")
    for key, (tag, val) in GAMERULES.items():
        if options.get(key):
            _set(root, tag, BYTE, val, changes, "Gamerule %s=%d" % (tag, val))
    if options.get("set_time_day"):
        t = root.get("Time")
        if t is None or t.type != LONG:
            raise MinecraftError("No Time field in level.dat; nothing was changed")
        _set(root, "Time", LONG, (t.value // 24000) * 24000 + 1000, changes, "Time set to day")
    if options.get("clear_weather"):
        for name, type_, val in (("rainTime", INT, 0), ("lightningTime", INT, 0),
                                 ("rainLevel", FLOAT, 0.0), ("lightningLevel", FLOAT, 0.0)):
            if name in root:
                _set(root, name, type_, val, changes, "Weather cleared")
    # Player fields only when present in level.dat (often in LevelDB on Xbox).
    player = root.get("Player")
    if player is not None and player.type == COMPOUND:
        p = player.value
        if options.get("xp_level") is not None:
            lvl = int(options["xp_level"])
            if not 0 <= lvl <= 10000: raise MinecraftError("XP level out of range")
            _set(p, "PlayerLevel", INT, lvl, changes, "XP level %d" % lvl)
        if options.get("full_health"):
            # Bedrock stores health in Attributes list when present.
            attrs = p.get("Attributes")
            if attrs is not None and attrs.type == LIST:
                for item in attrs.value[1]:
                    if item.type == COMPOUND and item.value.get("Name") and \
                       item.value["Name"].value == "minecraft:health":
                        _set(item.value, "Current", FLOAT, 20.0, changes, "Health full")
                        _set(item.value, "DefaultMax", FLOAT, 20.0, changes, "Health max 20")
    elif options.get("xp_level") is not None or options.get("full_health"):
        changes.append("XP/health skipped: player data is not in level.dat on this world")
    if options.get("difficulty") in ("peaceful", "easy", "normal", "hard"):
        d = {"peaceful": 0, "easy": 1, "normal": 2, "hard": 3}[options["difficulty"]]
        _set(root, "Difficulty", INT, d, changes, "Difficulty: " + options["difficulty"])
    if options.get("inventory_preset"):
        changes.extend(apply_inventory_preset(root, options["inventory_preset"]))
    if options.get("achievements_reenable"):
        # UNPROVEN until live test: clearing creative/cheat flags may or may
        # not restore achievements; Xbox may track it server-side.
        for name in ("hasBeenLoadedInCreative", "commandsEnabled", "cheatsEnabled"):
            if name in root:
                _set(root, name, BYTE, 0, changes, "Achievement flag cleared: " + name)
        changes.append("WARNING: achievements re-enable is UNPROVEN until live-tested; "
                       "cheats/creative/inventory edits are an achievement grey area")
    new = build_level_dat(version, root)
    # Round-trip verify before anything leaves this function.
    v2, root2 = parse_level_dat(new)
    if build_level_dat(v2, root2) != new:
        raise MinecraftError("level.dat repack verification failed; nothing was changed")
    return new, changes

def world_summary(data):
    _v, root = parse_level_dat(data)
    def val(name):
        t = root.get(name); return t.value if t else None
    return {"levelName": val("LevelName"), "gameType": val("GameType"),
            "difficulty": val("Difficulty"), "commandsEnabled": val("commandsEnabled"),
            "lastPlayed": val("LastPlayed"), "seed": val("RandomSeed")}

import io, zipfile

def validate_world_files(files):
    """files: {path: bytes}. Refuse anything that is not a Bedrock world."""
    names = set(files)
    if 'level.dat' not in names:
        raise MinecraftError('Not a Minecraft world: level.dat missing. Nothing was uploaded.')
    parse_level_dat(files['level.dat'])  # raises plain-words if malformed
    if not any(n.startswith('db/') for n in names):
        raise MinecraftError('Not a Minecraft world: db/ folder (LevelDB) missing. Nothing was uploaded.')
    for n in names:
        if n.startswith('/') or '..' in n.split('/'):
            raise MinecraftError('World file has an unsafe path: %s. Nothing was uploaded.' % n)
    return True

def read_mcworld(data):
    """Parse .mcworld / world zip bytes -> {path: bytes}, validated."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except Exception:
        raise MinecraftError('That file is not a .mcworld/zip. Nothing was uploaded.')
    files = {}
    for info in z.infolist():
        if info.is_dir():
            continue
        name = info.filename.replace('\\', '/')
        # Strip a single wrapping folder if present.
        files[name] = z.read(info)
    if 'level.dat' not in files:
        roots = {n.split('/')[0] for n in files if '/' in n}
        if len(roots) == 1:
            root = roots.pop() + '/'
            files = {n[len(root):]: v for n, v in files.items() if n.startswith(root)}
    validate_world_files(files)
    return files

def build_mcworld(files):
    validate_world_files(files)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as z:
        for name in sorted(files):
            z.writestr(name, files[name])
    return buf.getvalue()


# ---- Inventory editor (player data in level.dat; on Xbox it often lives in
# LevelDB ~local_player instead, in which case we report skipped, never guess)
ENCHANT = {"protection": 0, "fire_protection": 1, "feather_falling": 2,
           "blast_protection": 3, "projectile_protection": 4, "thorns": 5,
           "respiration": 6, "depth_strider": 7, "aqua_affinity": 8,
           "sharpness": 9, "smite": 10, "bane_of_arthropods": 11,
           "knockback": 12, "fire_aspect": 13, "looting": 14,
           "efficiency": 15, "silk_touch": 16, "unbreaking": 17,
           "fortune": 18, "power": 19, "punch": 20, "flame": 21,
           "infinity": 22, "mending": 26}
def _item(name, count=1, slot=0, enchants=None):
    item = {"Name": Tag(STRING, name), "Count": Tag(BYTE, count),
            "Damage": Tag(SHORT, 0), "Slot": Tag(BYTE, slot),
            "WasPickedUp": Tag(BYTE, 0)}
    if enchants:
        lst = []
        for en, lvl in enchants:
            if en not in ENCHANT: raise MinecraftError("Unknown enchantment: " + en)
            lst.append(Tag(COMPOUND, {"id": Tag(SHORT, ENCHANT[en]),
                                      "lvl": Tag(SHORT, int(lvl))}))
        item["tag"] = Tag(COMPOUND, {"ench": Tag(LIST, (COMPOUND, lst))})
    return Tag(COMPOUND, item)

INVENTORY_PRESETS = {
    "starter_kit": [("minecraft:diamond_sword", 1, None), ("minecraft:diamond_pickaxe", 1, None),
                    ("minecraft:diamond_axe", 1, None), ("minecraft:shield", 1, None),
                    ("minecraft:cooked_beef", 64, None), ("minecraft:torch", 64, None),
                    ("minecraft:oak_planks", 64, None), ("minecraft:bed", 1, None)],
    "enchanted_gear": [("minecraft:netherite_sword", 1, [("sharpness", 5), ("looting", 3), ("unbreaking", 3), ("mending", 1)]),
                       ("minecraft:netherite_pickaxe", 1, [("efficiency", 5), ("fortune", 3), ("unbreaking", 3), ("mending", 1)]),
                       ("minecraft:netherite_helmet", 1, [("protection", 4), ("unbreaking", 3), ("mending", 1)]),
                       ("minecraft:netherite_chestplate", 1, [("protection", 4), ("unbreaking", 3), ("mending", 1)]),
                       ("minecraft:netherite_leggings", 1, [("protection", 4), ("unbreaking", 3), ("mending", 1)]),
                       ("minecraft:netherite_boots", 1, [("protection", 4), ("feather_falling", 4), ("unbreaking", 3), ("mending", 1)]),
                       ("minecraft:elytra", 1, [("unbreaking", 3), ("mending", 1)]),
                       ("minecraft:totem_of_undying", 3, None)],
    "spawn_eggs": [("minecraft:zombie_spawn_egg", 16, None), ("minecraft:skeleton_spawn_egg", 16, None),
                   ("minecraft:creeper_spawn_egg", 16, None), ("minecraft:villager_spawn_egg", 16, None),
                   ("minecraft:cow_spawn_egg", 16, None), ("minecraft:pig_spawn_egg", 16, None),
                   ("minecraft:warden_spawn_egg", 4, None), ("minecraft:ender_dragon_spawn_egg", 1, None)],
    "builder_blocks": [("minecraft:diamond_block", 64, None), ("minecraft:netherite_block", 16, None),
                       ("minecraft:beacon", 4, None), ("minecraft:enchanting_table", 1, None),
                       ("minecraft:anvil", 4, None), ("minecraft:ender_chest", 4, None)],
}

def apply_inventory_preset(root, preset):
    if preset not in INVENTORY_PRESETS:
        raise MinecraftError("Unknown inventory preset: " + str(preset))
    player = root.get("Player")
    if player is None or player.type != COMPOUND:
        return ["Inventory skipped: player data is not in level.dat on this world "
                "(it lives in LevelDB; editing that needs the native LevelDB route)"]
    p = player.value
    inv = p.get("Inventory")
    if inv is None:
        inv = Tag(LIST, (COMPOUND, [])); p["Inventory"] = inv
    if inv.type != LIST:
        raise MinecraftError("Player Inventory has an unexpected type; nothing was changed")
    items = inv.value[1]
    used = {it.value["Slot"].value for it in items
            if it.type == COMPOUND and "Slot" in it.value}
    free = [s for s in range(36) if s not in used]
    wanted = INVENTORY_PRESETS[preset]
    if len(free) < len(wanted):
        raise MinecraftError("Not enough free inventory slots (%d free, %d needed); "
                             "nothing was changed" % (len(free), len(wanted)))
    for slot, (name, count, ench) in zip(free, wanted):
        items.append(_item(name, count, slot, ench))
    return ["Inventory preset added: %s (%d items). WARNING: inventory edits are "
            "an achievement grey area" % (preset, len(wanted))]
