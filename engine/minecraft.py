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
# Achievement eligibility is world-side; earned achievements themselves are
# Xbox-profile/server-side and cannot be unlocked from level.dat. These are
# the documented/community-verified blocking flags in level.dat.
ACHIEVEMENT_BLOCKER_FLAGS = (
    "hasBeenLoadedInCreative", "commandsEnabled", "cheatsEnabled",
    "hasLockedBehaviorPack", "hasLockedResourcePack", "isFromLockedTemplate",
    "isWorldTemplateOptionLocked", "isWorldTemplate", "IsWorldTemplate",
    "isTemplate", "lockedTemplate", "educationFeaturesEnabled",
)
ACHIEVEMENT_EXPERIMENT_FLAGS = ("experiments_ever_used",
                                "saved_with_toggled_experiments")

# Bedrock level.dat GameType: 0 Survival, 1 Creative, 2 Adventure,
# 5 Default, 6 Spectator. Hardcore is not a GameType: it is the separate
# IsHardcore Byte on a Survival world (minecraft.wiki Bedrock level format).
GAME_MODES = {0: "Survival", 1: "Creative", 2: "Adventure",
              5: "Default", 6: "Spectator"}
DIFFICULTIES = {0: "Peaceful", 1: "Easy", 2: "Normal", 3: "Hard"}

def _truthy(root, *names):
    for name in names:
        t = root.get(name)
        if t is not None and t.type in (BYTE, INT) and t.value:
            return True
    return False

def game_mode(root):
    """(label, is_hardcore) from level.dat; label None if GameType absent."""
    hardcore = _truthy(root, "IsHardcore", "isHardcore", "hardcore")
    gt = root.get("GameType")
    if hardcore:
        return "Hardcore", True
    if gt is None or gt.type not in (BYTE, INT):
        return None, False
    return GAME_MODES.get(gt.value, "Unknown mode (GameType %s)" % gt.value), False

def achievement_status(root):
    """Likely eligibility from level.dat only. Packs in the world files and
    Xbox profile state are not visible here, so this is never a guarantee."""
    blockers = []
    for name in ACHIEVEMENT_BLOCKER_FLAGS:
        t = root.get(name)
        if t is not None and t.type in (BYTE, INT) and t.value:
            blockers.append(name)
    gt = root.get("GameType")
    if gt is not None and gt.value == 1:
        blockers.append("GameType=creative")
    elif gt is not None and gt.value not in (0, 2):
        blockers.append("GameType=%s (not survival/adventure)" % gt.value)
    gen = root.get("Generator")
    if gen is not None and gen.value == 2:
        blockers.append("Generator=flat (flat worlds cannot earn achievements)")
    exp = root.get("experiments")
    if exp is not None and exp.type == COMPOUND:
        for name, t in exp.value.items():
            if t.type in (BYTE, INT) and t.value:
                blockers.append("experiments." + name)
    return {"eligibleLikely": not blockers, "blockers": blockers,
            "note": "level.dat only; behavior packs, templates and Xbox "
                    "profile state can still block earning. Earned "
                    "achievements are Xbox-profile-side and cannot be "
                    "unlocked by editing a world."}


def apply_quick_options(data, options):
    """options: dict of selected quick options. Returns (new_bytes, [change labels])."""
    options = dict(options or {})
    package_label = None
    if options.get("preset_package"):
        pkg = PRESET_PACKAGES.get(options["preset_package"])
        if pkg is None:
            raise MinecraftError("Unknown preset package: " + str(options["preset_package"]))
        if pkg.get("experimental") and not options.get("experimental_ack"):
            raise MinecraftError(pkg["label"] + " is [experimental]; tick the "
                                 "experimental acknowledgement first. Nothing was changed")
        merged = {}
        for k, v in pkg["options"].items():
            merged[k] = dict(v) if isinstance(v, dict) else v
        for k, v in options.items():
            if k == "preset_package":
                continue
            if isinstance(v, dict) and isinstance(merged.get(k), dict):
                merged[k] = {**merged[k], **v}
            else:
                merged[k] = v
        options = merged
        package_label = "Preset package: " + pkg["label"] + \
            (" [experimental]" if pkg.get("experimental") else "")
    version, root = parse_level_dat(data)
    changes = []
    if package_label:
        changes.append(package_label)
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
        # [experimental] UNPROVEN on Xbox cloud worlds until live-tested.
        # Clears every documented level.dat blocker and forces Survival.
        # It cannot unlock achievements (Xbox-profile/server-side) and
        # cannot keep achievements while cheats/creative stay on.
        require_exp("Re-enable achievements")
        if options.get("enable_cheats") or options.get("gamemode") == "creative":
            raise MinecraftError("Re-enable achievements conflicts with cheats/"
                "creative in the same edit: achievements cannot stay on "
                "while cheats or creative are enabled. Nothing was changed")
        cleared = []
        for name in ACHIEVEMENT_BLOCKER_FLAGS:
            t = root.get(name)
            if t is not None and t.type in (BYTE, INT) and t.value:
                root[name] = Tag(t.type, 0); cleared.append(name)
        exp = root.get("experiments")
        if exp is not None and exp.type == COMPOUND:
            for name, t in list(exp.value.items()):
                if t.type in (BYTE, INT) and t.value:
                    exp.value[name] = Tag(t.type, 0)
                    cleared.append("experiments." + name)
        gt = root.get("GameType")
        if gt is not None and gt.value != 0:
            _set(root, "GameType", INT, 0, changes,
                 "Gamemode forced to survival for achievements")
        if cleared:
            changes.append("Achievement blockers cleared [experimental]: "
                           + ", ".join(cleared))
        else:
            changes.append("No achievement blocker flags found in level.dat")
        status = achievement_status(root)
        if status["blockers"]:
            changes.append("WARNING: still blocked by " +
                           ", ".join(status["blockers"]) +
                           "; flat worlds cannot be converted safely")
        changes.append("WARNING: achievements re-enable is UNPROVEN on Xbox "
            "cloud worlds until live-tested. It does NOT unlock achievements "
            "(Xbox-profile-side) and behavior packs still block earning - "
            "remove packs first. Cheats/creative/inventory edits remain an "
            "achievement grey area")
    if options.get("armor_material") or options.get("gear_enchants"):
        changes.extend(apply_gear(root, options.get("armor_material") or "diamond",
                                  options.get("gear_enchants") or {},
                                  experimental_ack=exp_ack))
    if options.get("template_unlock"):
        require_exp("World template unlock")
        changes.extend(unlock_world_template(root))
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
    mode, hardcore = game_mode(root)
    cheats = _truthy(root, "commandsEnabled", "cheatsEnabled")
    return {"levelName": val("LevelName"), "gameType": val("GameType"),
            "gameMode": mode, "isHardcore": hardcore,
            "difficulty": val("Difficulty"),
            "difficultyLabel": DIFFICULTIES.get(val("Difficulty")),
            "commandsEnabled": val("commandsEnabled"),
            "cheatsEnabled": cheats,
            "lastPlayed": val("LastPlayed"), "seed": val("RandomSeed"),
            "achievements": achievement_status(root)}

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


# ---- 1.0.7: preset packages, enchant/armor gear, scoreboard, template ----
PRESET_PACKAGES = {
    "survival_starter": {"label": "Survival Starter", "options": {
        "gamemode": "survival", "difficulty": "normal",
        "inventory_preset": "starter_kit", "time_preset": "day",
        "weather": "clear",
        "gamerules": {"keepinventory": True, "showcoordinates": True}}},
    "maxed_survival": {"label": "Maxed Survival", "experimental": True, "options": {
        "gamemode": "survival", "difficulty": "hard",
        "inventory_preset": "enchanted_gear", "xp_level": 100,
        "full_health": True, "full_hunger": True, "time_preset": "day",
        "weather": "clear",
        "gamerules": {"keepinventory": True, "showcoordinates": True,
                      "naturalregeneration": True},
        "abilities": {"mayfly": True, "invulnerable": True}}},
    "creative_builder": {"label": "Creative Builder", "options": {
        "gamemode": "creative", "enable_cheats": True,
        "inventory_preset": "builder_blocks", "time_preset": "day",
        "time_lock": True, "weather": "clear", "weather_lock": True,
        "gamerules": {"showcoordinates": True, "mobgriefing": False}}},
    "horror_night": {"label": "Horror Night", "options": {
        "gamemode": "survival", "difficulty": "hard",
        "time_preset": "night", "time_lock": True, "weather": "thunder",
        "gamerules": {"mobgriefing": True, "naturalregeneration": False,
                      "doinsomnia": True, "showcoordinates": False,
                      "keepinventory": False}}},
    "peaceful_farm": {"label": "Peaceful Farm", "options": {
        "gamemode": "survival", "difficulty": "peaceful",
        "time_preset": "day", "weather": "clear",
        "gamerules": {"keepinventory": True, "mobgriefing": False,
                      "naturalregeneration": True, "falldamage": False,
                      "showcoordinates": True}}},
}

ENCHANT_CAPS = {"protection": 4, "fire_protection": 4, "feather_falling": 4,
                "blast_protection": 4, "projectile_protection": 4, "thorns": 3,
                "respiration": 3, "depth_strider": 3, "aqua_affinity": 1,
                "sharpness": 5, "smite": 5, "bane_of_arthropods": 5,
                "knockback": 2, "fire_aspect": 2, "looting": 3,
                "efficiency": 5, "silk_touch": 1, "unbreaking": 3,
                "fortune": 3, "power": 5, "punch": 2, "flame": 1,
                "infinity": 1, "mending": 1}
ARMOR_MATERIALS = ("leather", "chainmail", "iron", "golden", "diamond", "netherite")
_ARMOR_ENCH = ("protection", "fire_protection", "blast_protection",
               "projectile_protection", "thorns", "unbreaking", "mending")
def apply_gear(root, material, enchants, experimental_ack=False):
    """Armor set (material) + sword + pickaxe with chosen enchant levels.
    Vanilla caps enforced; over-cap is [experimental] + ack, hard cap 10.
    Skips plainly when player data is not in level.dat."""
    if material not in ARMOR_MATERIALS:
        raise MinecraftError("Unknown armor material: " + str(material))
    clean = {}
    for name, lvl in (enchants or {}).items():
        if name not in ENCHANT_CAPS:
            raise MinecraftError("Unknown enchantment: " + str(name))
        lvl = int(lvl)
        if lvl <= 0:
            continue
        if lvl > ENCHANT_CAPS[name]:
            if not experimental_ack:
                raise MinecraftError("%s %d is over the vanilla cap %d "
                    "[experimental]; tick the experimental acknowledgement "
                    "first. Nothing was changed" % (name, lvl, ENCHANT_CAPS[name]))
            if lvl > 10:
                raise MinecraftError("%s level %d is over the hard cap 10" % (name, lvl))
        clean[name] = lvl
    player = root.get("Player")
    if player is None or player.type != COMPOUND:
        return ["Enchant/armor gear skipped: player data is not in level.dat "
                "on this world (it lives in LevelDB)"]
    p = player.value
    inv = p.get("Inventory")
    if inv is None:
        inv = Tag(LIST, (COMPOUND, [])); p["Inventory"] = inv
    if inv.type != LIST:
        raise MinecraftError("Player Inventory has an unexpected type; nothing was changed")
    def pick(names):
        return [(n, clean[n]) for n in names if n in clean]
    gear = [("minecraft:%s_%s" % (material, piece),
             pick(_ARMOR_ENCH + (("feather_falling", "depth_strider") if piece == "boots" else ())
                  + (("respiration", "aqua_affinity") if piece == "helmet" else ())))
            for piece in ("helmet", "chestplate", "leggings", "boots")]
    tool_mat = "golden" if material == "golden" else \
        ("iron" if material in ("leather", "chainmail") else material)
    gear.append(("minecraft:%s_sword" % tool_mat,
                 pick(("sharpness", "smite", "bane_of_arthropods", "knockback",
                       "fire_aspect", "looting", "unbreaking", "mending"))))
    gear.append(("minecraft:%s_pickaxe" % tool_mat,
                 pick(("efficiency", "silk_touch", "fortune", "unbreaking", "mending"))))
    items = inv.value[1]
    used = {it.value["Slot"].value for it in items
            if it.type == COMPOUND and "Slot" in it.value}
    free = [s for s in range(36) if s not in used]
    if len(free) < len(gear):
        raise MinecraftError("Not enough free inventory slots (%d free, %d needed); "
                             "nothing was changed" % (len(free), len(gear)))
    for slot, (name, ench) in zip(free, gear):
        items.append(_item(name, 1, slot, ench or None))
    over = [n for n, l in clean.items() if l > ENCHANT_CAPS[n]]
    label = "Gear added: %s armor set + %s sword/pickaxe" % (material, tool_mat)
    if clean:
        label += " (" + ", ".join("%s %d" % kv for kv in sorted(clean.items())) + ")"
    if over:
        label += " [experimental over-cap: %s; game may clamp]" % ", ".join(sorted(over))
    return [label + ". WARNING: inventory edits are an achievement grey area"]

TEMPLATE_FLAGS = ("isWorldTemplate", "IsWorldTemplate", "isTemplate",
                  "lockedTemplate", "isLockedTemplate", "worldTemplateLocked",
                  "templateLocked", "lockedWorldTemplate",
                  "isWorldTemplateOptionLocked", "worldTemplateOptionLocked")
def unlock_world_template(root):
    """[experimental] Clear template/locked flags present in level.dat."""
    cleared = []
    for name in TEMPLATE_FLAGS:
        t = root.get(name)
        if t is not None and t.type in (BYTE, INT) and t.value:
            root[name] = Tag(t.type, 0)
            cleared.append(name)
    if not cleared:
        return ["World template unlock [experimental] skipped: no template/"
                "locked flag present in level.dat"]
    return ["World template unlock [experimental]: cleared " + ", ".join(cleared) +
            ". WARNING: template worlds may re-lock or lose marketplace "
            "content; backup + Send to Xbox confirmation still gate the send"]

def _nbt_plain(tag, depth=0):
    if depth > 6:
        return "..."
    if tag.type == COMPOUND:
        return {k: _nbt_plain(v, depth + 1) for k, v in list(tag.value.items())[:50]}
    if tag.type == LIST:
        return [_nbt_plain(i, depth + 1) for i in tag.value[1][:50]]
    if tag.type == BYTE_ARRAY:
        return "<%d bytes>" % len(tag.value)
    return tag.value

def scoreboard_summary(files):
    """Read-only: objectives/scores from level.dat if present, else the
    world's scoreboard.dat. Never writes. Direct scoreboard writes stay
    blocked (LevelDB/native route)."""
    found = []
    if "level.dat" in files:
        _v, root = parse_level_dat(files["level.dat"])
        for name, tag in root.items():
            low = name.lower()
            if "score" in low or "objective" in low:
                found.append((name, tag))
    if not found and "scoreboard.dat" in files:
        raw = files["scoreboard.dat"]
        root = None
        for candidate in (raw, None):
            try:
                if candidate is None:
                    _v, root = parse_level_dat(raw)
                else:
                    r = _Reader(candidate)
                    if r.u8() != COMPOUND:
                        raise MinecraftError("not a compound")
                    r.string(); root = _read_payload(r, COMPOUND)
                break
            except Exception:
                root = None
        if root is not None:
            found = list(root.items())
    if not found:
        return {"present": False, "objectives": [],
                "detail": "No scoreboard/objectives found in level.dat or "
                          "scoreboard.dat (they may live in LevelDB). "
                          "Read-only viewer; no writes."}
    objectives, scores = [], 0
    for name, tag in found:
        plain = _nbt_plain(tag)
        def walk(x):
            nonlocal scores
            if isinstance(x, dict):
                if "Name" in x or "name" in x:
                    objectives.append({k: x[k] for k in
                        ("Name", "name", "Criteria", "criteria", "DisplayName",
                         "displayName", "Score", "score") if k in x})
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        walk(plain)
        if "score" in name.lower() and isinstance(plain, list):
            scores = len(plain)
    return {"present": True, "objectives": objectives[:100], "scores": scores,
            "fields": [n for n, _t in found],
            "detail": "Read-only viewer; direct scoreboard writes are blocked "
                      "(LevelDB/native route)."}
