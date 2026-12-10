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

# Bedrock level.dat gamerule tags are LOWERCASE root Byte/Int tags
# (verified against public Bedrock level-format docs / leveldat schemas).
# Earlier camelCase writes would be ignored by the game; fixed here.
BOOL_GAMERULES = {
    "keepinventory", "mobgriefing", "dodaylightcycle", "doweathercycle",
    "falldamage", "dofiretick", "tntexplodes", "showcoordinates",
    "naturalregeneration", "domobspawning", "domobloot", "doentitydrops",
    "dotiledrops", "firedamage", "drowningdamage", "freezedamage",
    "commandblocksenabled", "commandblockoutput", "sendcommandfeedback",
    "doimmediaterespawn", "doinsomnia", "pvp", "showdeathmessages",
    "showtags", "dolimitedcrafting", "projectilescanbreakblocks",
    "respawnblocksexplode",
}
INT_GAMERULES = {  # tag -> (min, max)
    "spawnradius": (0, 128), "randomtickspeed": (0, 4096),
    "maxcommandchainlength": (0, 10000000),
    "functioncommandlimit": (0, 10000000),
}
GAMERULES = {  # legacy option key -> (level.dat tag, value when enabled)
    "keep_inventory": ("keepinventory", 1),
    "mob_griefing_off": ("mobgriefing", 0),
    "daylight_cycle_off": ("dodaylightcycle", 0),
    "weather_cycle_off": ("doweathercycle", 0),
    "fall_damage_off": ("falldamage", 0),
    "fire_tick_off": ("dofiretick", 0),
    "tnt_explodes_off": ("tntexplodes", 0),
    "show_coordinates": ("showcoordinates", 1),
    "natural_regeneration": ("naturalregeneration", 1),
    "mob_spawning_off": ("domobspawning", 0),
    "mob_loot_off": ("domobloot", 0),
    "entity_drops_off": ("doentitydrops", 0),
    "tile_drops_off": ("dotiledrops", 0),
}
ABILITIES = {  # root "abilities" compound Byte fields
    "mayfly", "flying", "invulnerable", "build", "mine",
    "doorsandswitches", "opencontainers", "attackmobs", "attackplayers",
    "teleport", "op", "instabuild", "lightning",
}
# Root Byte world flags safely writable in level.dat.
WORLD_FLAGS = {
    "ForceGameType", "LANBroadcast", "MultiplayerGame", "XBLBroadcast",
    "texturePacksRequired", "bonusChestEnabled", "startWithMapEnabled",
    "spawnMobs", "immutableWorld", "educationFeaturesEnabled",
    "CenterMapsToOrigin", "useMsaGamertagsOnly",
}
EXPERIMENTAL_FLAGS = {"immutableWorld", "educationFeaturesEnabled"}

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
    # ---- Expanded editor (1.0.3): full gamerules, world, player ----
    exp_ack = bool(options.get("experimental_ack"))
    def require_exp(what):
        if not exp_ack:
            raise MinecraftError(what + " is [experimental]; tick the "
                                 "experimental acknowledgement first. Nothing was changed")
    for tag, val in (options.get("gamerules") or {}).items():
        tag = str(tag).lower()
        if tag in BOOL_GAMERULES:
            _set(root, tag, BYTE, 1 if val else 0, changes,
                 "Gamerule %s=%s" % (tag, "true" if val else "false"))
        elif tag in INT_GAMERULES:
            lo, hi = INT_GAMERULES[tag]; v = int(val)
            if not lo <= v <= hi:
                raise MinecraftError("Gamerule %s out of range %d-%d" % (tag, lo, hi))
            _set(root, tag, INT, v, changes, "Gamerule %s=%d" % (tag, v))
        else:
            raise MinecraftError("Unknown gamerule: " + tag)
    if options.get("world_name"):
        name = str(options["world_name"]).strip()[:64]
        if name:
            _set(root, "LevelName", STRING, name, changes, "World name: " + name)
    for key, tag in (("spawn_x", "SpawnX"), ("spawn_y", "SpawnY"), ("spawn_z", "SpawnZ")):
        if options.get(key) is not None:
            v = int(options[key])
            if not -30000000 <= v <= 30000000:
                raise MinecraftError("Spawn coordinate out of range")
            _set(root, tag, INT, v, changes, "%s=%d" % (tag, v))
    if options.get("time_preset") in ("sunrise", "day", "noon", "sunset", "night", "midnight"):
        tick = {"sunrise": 0, "day": 1000, "noon": 6000, "sunset": 12000,
                "night": 13000, "midnight": 18000}[options["time_preset"]]
        t = root.get("Time")
        base = (t.value // 24000) * 24000 if t is not None and t.type == LONG else 0
        _set(root, "Time", LONG, base + tick, changes,
             "Time set to " + options["time_preset"])
    if options.get("time_lock"):
        _set(root, "dodaylightcycle", BYTE, 0, changes, "Time locked (daylight cycle off)")
    if options.get("weather") in ("clear", "rain", "thunder"):
        w = options["weather"]
        vals = {"clear": (0, 0, 0.0, 0.0), "rain": (12000, 0, 1.0, 0.0),
                "thunder": (12000, 12000, 1.0, 1.0)}[w]
        for nm, tp, v in zip(("rainTime", "lightningTime", "rainLevel", "lightningLevel"),
                             (INT, INT, FLOAT, FLOAT), vals):
            _set(root, nm, tp, v, changes, "Weather: " + w)
    if options.get("weather_lock"):
        _set(root, "doweathercycle", BYTE, 0, changes, "Weather locked (weather cycle off)")
    if options.get("seed") is not None and str(options["seed"]).strip() != "":
        require_exp("Seed change")
        _set(root, "RandomSeed", LONG, int(options["seed"]), changes,
             "Seed changed [experimental]: only affects newly generated chunks; "
             "existing terrain does not change")
    for tag, val in (options.get("world_flags") or {}).items():
        if tag not in WORLD_FLAGS:
            raise MinecraftError("Unknown world flag: " + str(tag))
        if tag in EXPERIMENTAL_FLAGS and val:
            require_exp(tag)
        _set(root, tag, BYTE, 1 if val else 0, changes,
             "World flag %s=%s" % (tag, "on" if val else "off"))
    if options.get("nether_scale") is not None:
        v = int(options["nether_scale"])
        if not 1 <= v <= 64: raise MinecraftError("Nether scale out of range")
        _set(root, "NetherScale", INT, v, changes, "NetherScale=%d" % v)
    if options.get("server_chunk_tick_range") is not None:
        v = int(options["server_chunk_tick_range"])
        if not 0 <= v <= 64: raise MinecraftError("Chunk tick range out of range")
        _set(root, "serverChunkTickRange", INT, v, changes,
             "serverChunkTickRange=%d" % v)
    # Player abilities: root "abilities" compound (default-player template;
    # on Xbox ~local_player in LevelDB may override, hence the warning).
    abilities = options.get("abilities") or {}
    if abilities:
        if any(abilities.get(k) for k in ("op", "invulnerable", "mayfly", "instabuild")):
            require_exp("Operator/invulnerable/fly abilities")
        ab = root.get("abilities")
        if ab is None:
            ab = Tag(COMPOUND, {}); root["abilities"] = ab
        if ab.type != COMPOUND:
            raise MinecraftError("abilities has an unexpected type; nothing was changed")
        for tag, val in abilities.items():
            if tag in ABILITIES:
                _set(ab.value, tag, BYTE, 1 if val else 0, changes,
                     "Ability %s=%s" % (tag, "on" if val else "off"))
            elif tag in ("flySpeed", "walkSpeed"):
                v = float(val)
                if not 0 <= v <= 10: raise MinecraftError(tag + " out of range")
                _set(ab.value, tag, FLOAT, v, changes, "%s=%s" % (tag, v))
            elif tag in ("permissionsLevel", "playerPermissionsLevel"):
                v = int(val)
                if not 0 <= v <= 4: raise MinecraftError(tag + " out of range")
                _set(ab.value, tag, INT, v, changes, "%s=%d" % (tag, v))
            else:
                raise MinecraftError("Unknown ability: " + str(tag))
        changes.append("Abilities written to level.dat; if Xbox player data "
                       "lives in LevelDB (~local_player) they may be overridden")
    # Hunger/saturation via Attributes when player data is present.
    if options.get("full_hunger"):
        player = root.get("Player")
        done = False
        if player is not None and player.type == COMPOUND:
            attrs = player.value.get("Attributes")
            if attrs is not None and attrs.type == LIST:
                for item in attrs.value[1]:
                    if item.type == COMPOUND and item.value.get("Name") and \
                       item.value["Name"].value in ("minecraft:player.hunger",
                                                    "minecraft:player.saturation"):
                        _set(item.value, "Current", FLOAT, 20.0, changes, "Hunger full")
                        done = True
        if not done:
            changes.append("Hunger skipped: player data is not in level.dat on this world")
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
    "redstone_kit": [("minecraft:redstone", 64, None), ("minecraft:repeater", 16, None),
                     ("minecraft:comparator", 16, None), ("minecraft:piston", 16, None),
                     ("minecraft:sticky_piston", 16, None), ("minecraft:observer", 16, None),
                     ("minecraft:hopper", 16, None), ("minecraft:tnt", 16, None)],
    "nether_kit": [("minecraft:obsidian", 64, None), ("minecraft:flint_and_steel", 1, None),
                   ("minecraft:golden_apple", 8, None), ("minecraft:fire_resistance_potion", 3, None),
                   ("minecraft:ender_pearl", 16, None), ("minecraft:blaze_rod", 16, None)],
    "ocean_kit": [("minecraft:conduit", 1, None), ("minecraft:heart_of_the_sea", 1, None),
                  ("minecraft:nautilus_shell", 8, None), ("minecraft:trident", 1, None),
                  ("minecraft:turtle_helmet", 1, None), ("minecraft:sponge", 16, None)],
    "max_tools": [("minecraft:netherite_axe", 1, [("efficiency", 5), ("unbreaking", 3), ("mending", 1)]),
                  ("minecraft:netherite_shovel", 1, [("efficiency", 5), ("unbreaking", 3), ("mending", 1)]),
                  ("minecraft:netherite_hoe", 1, [("efficiency", 5), ("unbreaking", 3), ("mending", 1)]),
                  ("minecraft:bow", 1, [("power", 5), ("infinity", 1), ("unbreaking", 3)]),
                  ("minecraft:arrow", 64, None), ("minecraft:crossbow", 1, [("unbreaking", 3), ("mending", 1)])],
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
