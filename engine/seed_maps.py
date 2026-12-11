# Wockcraft - GNU GPL v3; see LICENSE.
"""Seeds & Maps menu data (1.0.19).

The seeds themselves are real, sourced Bedrock seeds parsed from
SEEDS.md.  1.0.22: curated to 46 cool maps only, each with its own
proper name in SEEDS.md (no generated "Biome Structure 2" labels),
a biome theme and a bundled picture.  1.0.21: the picture is the
REAL biome map of
that seed, computed with cubiomes (scripts/render_seed_maps.py) --
2560x1440 blocks around spawn.  Guide screenshots were not
bundled: they belong to the sites that published them (no reuse
licence; credit alone is not a licence), so the detail view
credits and links the source instead.
"""
import hashlib
import re

# (needles, theme, title words) -- first match wins for the theme, so
# the rarest/most recognisable thing in the highlights leads.
THEMES = [
    (("pale garden", "pale-garden", "pale oak", "pale-oak"), "pale_garden"),
    (("cherry",), "cherry"),
    (("mushroom",), "mushroom"),
    (("ice spike", "ice-spike", "jagged peaks", "frozen", "snowy",
      "snow ", "tundra", "igloo"), "snow"),
    (("badlands", "mesa", "hoodoo"), "badlands"),
    (("desert",), "desert"),
    (("mangrove", "swamp"), "swamp"),
    (("bamboo", "jungle"), "jungle"),
    (("coral", "ocean monument", "ocean", "shipwreck", "island",
      "coastal", "beach", "seaside", "reef"), "ocean"),
    (("ancient city", "ancient cities", "deep dark", "deep-dark"), "deep_dark"),
    (("lush cave", "dripstone", "cave", "cavern", "ravine", "sinkhole"), "cave"),
    (("dark forest", "dark-forest", "dark oak", "mansion"), "dark_forest"),
    (("taiga", "pine", "spruce"), "taiga"),
    (("savanna",), "savanna"),
    (("birch",), "birch"),
    (("mountain", "peaks", "cliff", "ridge", "stony", "windswept"), "mountains"),
    (("sunflower", "meadow", "plains", "valley", "village"), "plains"),
]

FEATURES = [
    (("woodland mansion", "mansion"), "Mansion"),
    (("ancient cit",), "Ancient City"),
    (("trial chamber",), "Trial Chambers"),
    (("stronghold",), "Stronghold"),
    (("ocean monument",), "Ocean Monument"),
    (("desert pyramid", "desert temple"), "Desert Temple"),
    (("jungle temple", "jungle pyramid"), "Jungle Temple"),
    (("pillager outpost", "outpost"), "Outpost"),
    (("igloo",), "Igloo"),
    (("shipwreck",), "Shipwreck"),
    (("trail ruins",), "Trail Ruins"),
    (("ruined portal", "broken portal", "nether portal"), "Portal"),
    (("village",), "Village"),
    (("buried treasure", "treasure"), "Treasure"),
    (("mineshaft",), "Mineshaft"),
    (("diamonds", "diamond level"), "Diamonds"),
    (("cave", "cavern"), "Caves"),
    (("island",), "Island"),
]

THEME_NAMES = {
    "pale_garden": "Pale Garden", "cherry": "Cherry Grove",
    "mushroom": "Mushroom Fields", "snow": "Frozen Peaks",
    "badlands": "Badlands", "desert": "Desert", "swamp": "Mangrove Swamp",
    "jungle": "Jungle", "ocean": "Coast", "deep_dark": "Deep Dark",
    "cave": "Lush Caves", "dark_forest": "Dark Forest", "taiga": "Taiga",
    "savanna": "Savanna", "birch": "Birch Forest",
    "mountains": "Highlands", "plains": "Plains", "forest": "Forest",
}


# Unambiguous source pages only (URLs verbatim from SEEDS.md Sources);
# Sportskeeda seeds came from three pages, so no guessed link there.
SOURCE_URLS = {
    "Minecraft Wiki — Seed Templates": "https://minecraft.wiki/w/Seed_templates",
    "Pro Game Guides": "https://progameguides.com/minecraft/minecraft-bedrock-seeds/",
    "Pro Game Guides — Village Seeds": "https://progameguides.com/minecraft/minecraft-village-seeds",
    "Sparked Host": "https://blog.sparkedhost.com/minecraft/best-minecraft-seeds-for-bedrock-1dot21dot130",
    "Screen Rant": "https://screenrant.com/minecraft-best-seeds-bedrock-edition/",
    "GameSkinny": "https://www.gameskinny.com/tips/top-best-minecraft-121-seeds/",
    "9Minecraft": "https://www.9minecraft.net/11-rare-woodland-mansion-forest-village-seeds-for-minecraft-26-3-bedrock-edition/",
    "Dexerto": "https://www.dexerto.com/minecraft/best-minecraft-seeds-codes-1494121/",
    "Beebom": "https://beebom.com/best-minecraft-seeds/",
    "Minecraft Wiki — Anomalous World Seeds": "https://minecraft.wiki/w/Anomalous_world_seeds",
    "Game Rant": "https://gamerant.com/minecraft-best-weirdest-seeds/",
    "CraftMC": "https://www.craftmc.net/blog/top-4-minecraft-seeds-february-2025",
    "Beebom — PS4 and Xbox": "https://beebom.com/best-minecraft-seeds-ps4-xbox-one/",
}

def theme_of(highlights):
    text = (highlights or "").lower()
    for needles, theme in THEMES:
        if any(n in text for n in needles):
            return theme
    return "forest"


def features_of(highlights):
    text = (highlights or "").lower()
    return [label for needles, label in FEATURES
            if any(n in text for n in needles)]


def image_name(seed):
    return "map-%s.jpg" % hashlib.sha1(str(seed).encode()).hexdigest()[:12]


def enrich(entries):
    """Add theme / features / image to parsed seed entries.

    1.0.22: the name is the curated proper name from SEEDS.md.
    Only a legacy row with no name column gets a generated label.
    """
    seen = {}
    for e in entries:
        e["theme"] = theme_of(e.get("highlights"))
        e["features"] = features_of(e.get("highlights"))[:4]
        if not e.get("name"):
            base = THEME_NAMES[e["theme"]]
            head = next((f for f in e["features"]
                         if f.lower() not in base.lower()), None)
            name = "%s %s" % (base, head) if head else base
            seen[name] = seen.get(name, 0) + 1
            if seen[name] > 1:
                name = "%s %d" % (name, seen[name])
            e["name"] = name
        if e.get("kind") == "build":
            # 1.0.23 Custom Builds: creator .mcworld maps, no seed
            # render and no publisher screenshot -- clean themed
            # CSS card in the UI, link to the creator page.
            e["image"] = None
            e["imageKind"] = "themed card"
            e["id"] = "build-" + hashlib.sha1(
                e["downloadUrl"].encode()).hexdigest()[:12]
        else:
            e["kind"] = "seed"
            e["image"] = "/art/maps/" + image_name(e["seed"])
            e["imageKind"] = "real biome map"
            e["id"] = e["seed"]
            e["sourceUrl"] = SOURCE_URLS.get(e.get("source"))
    return entries


def parse_seeds(text):
    entries, maps, category = [], [], None
    for line in (text or "").splitlines():
        if line.startswith("## "):
            category = re.sub(r"\s*\(\d+\)\s*$", "", line[3:]).strip()
            continue
        if category and category.startswith("Maps"):
            m = re.match(r"- \*\*(.+?)\*\* — (https://\S+) — (.+)", line)
            if m:
                maps.append({"name": m.group(1), "url": m.group(2),
                             "detail": m.group(3)})
            continue
        if category and not category.startswith("Sources"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            # 1.0.22: Name | Seed | Version | Why it's cool | Source
            # (legacy 4-cell rows without a name still parse)
            if (category == "Custom Builds" and len(cells) == 6
                    and cells[5].startswith("https://")):
                entries.append({"name": cells[0], "creator": cells[1],
                                "version": cells[2],
                                "highlights": cells[3],
                                "source": cells[4],
                                "downloadUrl": cells[5],
                                "sourceUrl": cells[5], "seed": "",
                                "kind": "build", "category": category})
            elif len(cells) == 5 and re.fullmatch(r"`-?\d+`", cells[1]):
                entries.append({"name": cells[0],
                                "seed": cells[1].strip("`"),
                                "version": cells[2],
                                "highlights": cells[3],
                                "source": cells[4],
                                "category": category})
            elif len(cells) == 4 and re.fullmatch(r"`-?\d+`", cells[0]):
                entries.append({"seed": cells[0].strip("`"),
                                "version": cells[1],
                                "highlights": cells[2],
                                "source": cells[3],
                                "category": category})
    return enrich(entries), maps
