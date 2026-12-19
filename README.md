# Wockcraft

Xbox-only Minecraft Bedrock cloud world editor. Pitch black, Minecraft
accents, static banner. Subtitle: Minecraft Xbox World Modification.

Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage),
GNU GPL v3.0 — see LICENSE, NOTICE, CREDITS.md. Not affiliated with
Mojang or Microsoft. Not an official Minecraft product.

## What it does
- Sign in through the Windows Xbox app (broker), list Minecraft cloud
  worlds (TitleId 1828326430, SCID resolved via TitleHub) with each
  world's `world_icon.jpeg` thumbnail when the cloud container carries
  one (best-effort: no icon atom, no thumbnail, sign-in still works).
- Download a world with a timestamped backup before any edit.
- Item/mob thumbnails in the editor (inventory kits, mob presets,
  world/player fields) from minecraft.wiki inventory icons and mob
  renders, bundled in ui/art/items/ (Minecraft artwork (c) Mojang).
- Quick options on level.dat: gamemode, cheats/commands, keep
  inventory and other gamerules, time of day, clear weather, XP level
  and health when player data is in level.dat.
- Export the downloaded world as a .mcworld file.
- Import a .mcworld (validated: level.dat + db/ LevelDB) replacing an
  existing world, backup + Send to Xbox confirmation confirmation. Creating a brand
  new cloud container is unproven in Connected Storage, so import
  targets an existing world.
- Send back: Send to Xbox confirmation, lock, upload, commit, index update,
  read-back verify, release lock. Unexpected layouts stop plain-words
  with nothing uploaded.
- Self-update from Him200202/wockcraft releases only, signed with
  Wockcraft's own key; offline rollback to the previous version.

## Build / release
GitHub Actions "Build Wockcraft.exe (Windows)" builds the desktop app
(C# WebView2 shell + engine). Tag v1.0.60 to publish; sign
SHA256SUMS.txt locally with scripts/sign_release.py and the private key
kept outside the repo (~/workspace/wockcraft-update-private.key).

## Mob Lab, catalog, inventory, rescue (post-1.0.0, unreleased)
- Mob Lab: attach behavior/resource packs (.mcpack/.mcaddon, manifest
  uuid/version validated, world_*_packs.json updated), presets passive
  mobs / no hostile spawns / buffed boss pack [experimental]. Packs
  disable achievements. Backup + Send to Xbox confirmation unchanged; [experimental]
  options need the experimental acknowledgement checkbox first.
- Direct mob/entity editing [experimental]: actors live in Mojang
  LevelDB (`actorprefix`/`digp` keys, NBT values). Entity NBT helpers
  are implemented and tested, but writing LevelDB safely needs the
  native leveldb-mcpe route — pure-Python writing is not shipped
  (corruption risk), so this is experimental dry-run/preview only with
  a clear warning. Same for chunk reset [experimental]: dry-run plan
  only until the native route is verified. Backup + Send to Xbox confirmation will
  gate any future experimental write; nothing experimental writes
  silently.
- Addon catalog in-app from ADDON-CATALOG.md (mob mods, furniture,
  guns, vehicles, magic, QoL): source link per addon, attach via Mobs tab.
- World catalog in-app from WORLD-CATALOG.md: categories, creator
  credit, official source links, download-fresh-per-job guidance.
  No .mcworld files bundled or hosted.
- Inventory presets (starter kit, enchanted gear, spawn eggs, builder
  blocks) when player data is in level.dat; skipped plainly when it
  lives in LevelDB. Achievement grey area warning + acknowledgement.
- Achievements re-enable [experimental]: clears creative/cheat,
  locked-pack, template and experiment flags, forces Survival, and
  reports remaining blockers (flat worlds stay blocked). UNPROVEN on
  Xbox cloud worlds until live test. It cannot unlock achievements
  (Xbox-profile/server-side) or keep them on with cheats/creative;
  behavior packs still block earning and must be removed.
- World rescue: health checks, stuck-player teleport to spawn,
  death-location read where recorded, seed info + external seed-map
  viewer guidance (no fake biome rendering).
- Backups manager: dated backups list, snapshot, restore preview
  (Send to Xbox confirmation to send). Automatic backup on every download;
  scheduled backups cannot run while the app is closed.
- Not built by design: customer portal, cross-platform export
  (existing .mcworld export stays as-is).

## 1.0.7 additions
- Skin pack attach (.mcpack, manifest module type `skin_pack` + skins.json
  validated, attaches like a resource pack) in the Mobs tab.
- Attached-pack list + removal (world_behavior_packs.json /
  world_resource_packs.json entry + in-world folder), missing-content
  warning, backup + preview + Send to Xbox flow.
- Preset packages in the World tab: Survival Starter, Maxed Survival
  [experimental], Creative Builder, Horror Night, Peaceful Farm —
  combos of existing options, previewed before send.
- Seed shown with Copy seed + Chunkbase seed-map viewer link.
- Enchant + armor editor (armor material, enchant levels capped at
  vanilla; over-cap [experimental] + acknowledgement) when player data
  is in level.dat; skipped plainly otherwise.
- Scoreboard/objectives read-only viewer (level.dat / scoreboard.dat).
- World template unlock [experimental]: clears isWorldTemplate /
  locked-template flags if present, acknowledgement-gated.
- Structure import [experimental]: validated .mcstructure stored into
  structures/; place in-game with a structure block.
- Scheduled backup timer (off/15/30/60 min) while the app is open.
- Still blocked, not faked: direct LevelDB entity/chunk/scoreboard
  writes, chunk reset write, item-by-item inventory editor beyond
  presets, generator/biome change.

## 1.0.8 additions
- Achievement status in world summary (level.dat blockers listed) and
  expanded re-enable [experimental] above. No unlock-all: earned
  achievements live on the Xbox profile, not in the world.

## 1.0.9 additions

- Fix "No Minecraft cloud storage metadata was found for this account":
  discovery now accepts Minecraft when any strong identifier matches
  (title ID, SCID suffix, or Microsoft.Minecraft PFN) instead of
  requiring all three, fills known defaults for decorations TitleHub
  omits, searches nested TitleHub fields, and lists the titles found
  (names/IDs only) in the error when nothing matches.
- Wockstar-style game picker: account check lists all cloud-storage
  titles found (icon/name), Minecraft highlighted; choosing it runs
  the Minecraft guard before any world download/send.

## 1.0.10 additions

- Worlds list shows each world's mode up front: the level.dat atom is
  read best-effort per container at list stage (name, Survival /
  Creative / Adventure / Hardcore badge from GameType + IsHardcore,
  last played, difficulty, cheats on/off, achievement blockers, total
  size, cloud time, thumbnail). If that read fails the row says mode
  loads on download, and the editor header + World tab show the mode
  after download either way.
- Every world is selectable for editing regardless of mode
  ("Download & edit" on every row; no mode filter).
- World tab Game mode (GameType) is now a prominent group at the top
  showing the current mode, with Keep / Survival / Creative / Adventure.
- Exactly one Send to Xbox button in the whole app, on the Send back
  page. Import / Mob Lab / pack removal / structure / rescue / restore
  previews no longer carry their own send buttons; the last previewed
  edit is tracked server-side (pendingSend) and the single button sends
  it via /api/send-pending, still confirmation-gated. Rescue page has
  no send button.

## 1.0.11 additions

- Inventory: full item picker — literally any Bedrock item (1,833 ids
  sourced from Microsoft's official item listings + minecraft.wiki,
  `engine/items_data.py`), searchable grid with icons where available,
  count, slot (auto / hotbar / inventory / armor / offhand),
  enchantments (full Bedrock list incl. wind_burst/density/breach),
  variant/data-value for potion/bed/banner-style variants. Kits stay
  below as shortcuts. Writes the level.dat Player tag [experimental];
  if Xbox player data lives in LevelDB (~local_player) it is skipped
  plainly, never guessed.
- Mob Lab tab removed, replaced by Seeds & Maps: 104 sourced Bedrock
  seeds (`SEEDS.md`, categorized spawn/structures/biomes/loot with
  version + highlights + source), copy button, Apply-to-world seed
  field [experimental], seed-map tool links (Chunkbase etc.).
  Pack attach + attached packs moved to the Catalog tab.
- Player tab: MAX STATS button + health/max health, hunger/saturation,
  XP level/progress, movement/attack/knockback/luck attributes,
  position/spawn, effects [experimental, LevelDB caveat as above].
- No "Keep current" anywhere: every editor field is prefilled with the
  world's actual current value; only changed fields are written.
- Preset buttons instead of typing (walk speed Normal / Fast /
  Super Fast / Insane, health, XP, fly speed, nether scale, etc.);
  typing remains as advanced.
- No acknowledgement checkboxes: experimental mods show a quick
  "Experimental" toast when turned on. Backup + Send to Xbox
  confirmation still gate every send.

## 1.0.12 additions

- CRITICAL Xbox layout fix: real Minecraft Xbox containers name atoms
  `EMBEDDED_<sha1(logical path)>` (live-proven on a real account:
  `level.dat`, `level.dat_old`, `levelname.txt`, `world_icon.jpeg`,
  `world_behavior_packs.json`, `world_resource_packs.json`, `db/CURRENT`, `db/MANIFEST-000002`,
  `db/000003.log` all matched), not literal file names -- 1.0.11 and
  earlier refused every real world as "layout not recognised".
  Wockcraft now decodes atoms by that hash dictionary (incl. generated
  `db/MANIFEST-*` / `db/*.log` / `db/*.ldb` names), falls back to a
  content scan (level.dat 8-byte header + NBT world keys, JPEG/PNG
  magic, LevelDB CURRENT/table magic; newest LastPlayed wins over a
  level.dat_old lookalike) for hash-unknown atoms, and edits level.dat
  in place under its original atom name. Send-back preserves the same
  atom-name set; new files in an embedded container are named
  `EMBEDDED_<sha1(path)>`. Atoms that still cannot be identified stay
  opaque: preserved byte-for-byte, and a changed opaque atom is refused
  rather than guess-written. Worlds-list metadata (mode/name/thumbnail)
  uses the same hash lookup + bounded content scan.

## 1.0.13 additions

- Free tab navigation: the six top tabs (Connect / Sign in / Download /
  Operations / Edit / Send back) are always clickable, in any order,
  as many times as the user likes -- no lockout, no forced order.
  Clicking a tab only hides/shows cards; the server keeps the sign-in,
  the chosen game, the downloaded world and any previewed edits, and
  form values stay in the page, so going back finds everything exactly
  as left. The tab is persisted server-side (`POST /api/navigate`, and
  `GET /api/state` reports `step`), so a reload resumes on the same
  tab. The only prompt is leaving Edit with edits that have not been
  previewed yet -- those are the only edits that could be lost -- with
  one confirm; previewing re-baselines the form so it no longer
  prompts. Flow buttons (Continue, Open editor, Go to Send back,
  Preview edits) all go through the same navigation.

## 1.0.14 additions

- Loading feedback everywhere: every async action -- Download & edit,
  Preview (recompile), Send to Xbox, Check Xbox account, sign-in,
  choose-game / world list load, import/pack/structure previews,
  rescue, backups, update checks -- shows a visible blue spinner +
  status text in a global busy bar at the bottom of the window, with
  a progress bar (determinate where the server reports a percentage,
  indeterminate otherwise), and disables its own button with a
  spinner while busy, so a second click cannot queue a duplicate.
  The server reports stages over `GET /api/progress` (e.g.
  "Backing up world…", "Reading level.dat…", "Sending to Xbox…",
  "Loading worlds… 3 of 7"). No action silently does nothing: every
  failure surfaces as an error toast + inline status text, not just
  a console error, and every failed API call is logged with its
  traceback to `wockcraft.log` in the data folder (`GET /api/state`
  reports its path as `logPath`).
- Download fix (root cause, found by audit + reproduction against a
  fake Xbox storage): downloading one world used to back up EVERY
  world on the account first, so a single broken atom in an unrelated
  world -- or just a big library -- made the chosen world's download
  fail (or sit silent for minutes with no feedback), and the error
  was written only to a hidden element on the Sign in tab while the
  click handler threw an uncaught rejection. Download now backs up
  only the chosen world (`backup(..., only=[container])`); other
  worlds can neither block nor slow it. The verified backup of the
  chosen world itself is unchanged. Bare `next()` lookups in the
  download/send path (which surfaced as empty error strings) now
  raise plain-words `ToolError`s, and `plain_error` never returns an
  empty string.

## 1.0.15 additions

- level.dat length-mismatch fix (Professor's live error: "level.dat
  length mismatch; world format not recognised, nothing was changed").
  The parser no longer refuses a file solely because its declared
  payload length disagrees with the bytes on disk, or because bytes
  follow the NBT. `parse_level_dat_full` tries, in order: the
  declared-length slice parsed exactly (anything after it is trailing
  data), the whole payload parsed exactly (the declared length was
  wrong), and the NBT at the start of the payload parsed as a prefix
  (the rest is trailing data). Only genuinely unreadable NBT is still
  refused. The header version is preserved as-is on write (any u32,
  so old/newer versions are not refused), the rewritten header length
  is the new NBT payload length, and trailing bytes are preserved
  verbatim through edits (`apply_quick_options`, rescue teleport) and
  verified by round-trip. The Xbox content scan that identifies
  level.dat inside EMBEDDED atoms benefits from the same tolerance.
  Tests: `tests/test_leveldat1015.py` (trailing bytes, declared length
  too small / too large, mismatch + trailing combined, versions 3/9/10/99,
  corrupt NBT still refused, teleport preserves trailing).

## 1.0.31 additions
- Choose File buttons fixed (Professor: none of them work). The editor
  gate disabled the addon/structure pickers until a world was
  downloaded, so they looked dead; file pickers and their check
  buttons are now never disabled, no accept filter hides files in the
  Windows dialog (the server validates), native visible inputs with
  explicit clickable styling in WebView2, and choosing a file shows
  its name. Checking a pack/structure without a world says download
  a world first, plainly.
- Preview edits button and text removed, survival worlds warning
  removed (Professor). Send to Xbox recompiles current edits
  automatically; leaving Edit no longer prompts.

## 1.0.30 additions
- Worlds tab removed from the editor (Professor: no need for it there).
  Editor tabs are World / Player / Inventory / Import. World choice
  lives on the Download step, with the level.dat diagnostic under the
  worlds list; the duplicate Export button is gone (Operations keeps
  Export .mcworld). Import stays standalone.

## 1.0.29 additions

- Computed biome renders and seed cards removed entirely (Professor:
  we don't want those; nothing fake, generated or guessed), and the
  Seeds & Maps tab removed with them. `ui/art/maps`, the seed parser
  and renderer, `/api/seeds` and the invented seeded-world template
  are gone; bundle checks expect exactly 0 map pictures.
- Rescue replaced by one Import tab with all import options in one
  place: .mcworld world import (standalone), the map site links
  Professor gave for importing worlds (MinecraftMaps, MinecraftMaps
  search, his CurseForge worlds link labelled Java, CurseForge
  Bedrock maps, MCPEDL maps; images stay on the sites), crazy addon /
  pack import (.mcaddon/.mcpack/.zip), attached packs, verified
  texture/resource-pack and addon/behavior-pack site links
  (CurseForge Bedrock texture-packs/addons, MCPEDL categories),
  structure import, and a
  custom seed you type yourself (copy, or apply to a downloaded
  world [experimental — new chunks only]; seeded upload stays
  unavailable). World-requiring imports stay gated until a world is
  downloaded. Backup restore stays on the Send back page. Tests:
  `tests/test_import1029.py`.

## 1.0.28 additions

- Imageless Custom Build cards removed from Seeds & Maps (Professor:
  no point adding maps with no images). The menu is image cards only:
  59 sourced seeds (Spawn starts 11, Structures 12, Biomes 13, Loot
  10, Weird 13), each with its computed biome render; badge 59,
  bundle check still exactly 59 map pictures. The Custom Builds
  table, build-card UI/CSS and parser branch are gone, and the
  parser skips a Custom Builds section outright so an imageless card
  cannot come back. A clean Map sites links section stays at the
  bottom of the tab with the sites Professor gave (MinecraftMaps,
  MinecraftMaps search, his CurseForge worlds link) plus the Bedrock
  notes (MinecraftMaps: no Bedrock section found, Bedrock
  Edition/.mcworld listings only; CurseForge worlds is Java, Bedrock
  maps linked separately), because the images are visible on those
  sites; download a .mcworld there, then Worlds -> Import. Tests:
  `tests/test_image_cards1028.py`.

## 1.0.27 additions

- CurseForge checked (Professor's link was the Java /minecraft/
  worlds section; Bedrock is /minecraft-bedrock/maps). Four verified
  Bedrock Custom Builds added link-only: Lucky Skyblock V5, OP Tool
  Smith + Mod, Biome Spiral Parkour, Little Land SMP, plus a Browse
  CurseForge Bedrock maps link. 79 maps (59 seeds + 20 builds).
- No CurseForge thumbnails. The official 3rd-party API requires an
  Overwolf-reviewed unique API key, non-transferable and not to be
  disclosed (a shipped desktop binary cannot keep it secret),
  forbids saving/caching API data and using it for a competing
  product, may require a paid written licence past a quota, and
  grants no express thumbnail licence. Wockcraft has no approved
  key or written licence, so nothing was scraped, bundled or
  hotlinked; screenshots stay on the creator pages. Legit route if
  wanted later: apply to Overwolf, disclose commercial use, and
  only display what an approved agreement permits, live and uncached.
  Tests: `tests/test_curseforge1027.py`.

## 1.0.26 additions

- Crazy addons — guns, cars, mobs: real .mcaddon import. Nested
  .mcpack/.mcaddon/.zip archives open recursively (depth/file-count/
  uncompressed-size/unsafe-path guards), Xbox-wrapped binding files
  are unwrapped before parsing, pack folders are deterministic
  10 characters or shorter (Microsoft Learn Xbox long-path rule),
  paths over the 255-byte atom wrapper are refused at preview, and
  the preview shows BP/RP names, file counts, detected
  entities/items/blocks/scripts, missing dependencies, script-module
  dependencies, min_engine_version, achievements, experiments and a
  burner/backup test note. Same UUID replaces cleanly. Skin packs are
  refused plainly: a world pack cannot change an Xbox profile skin.
  No paid content or entitlements are touched.
- Inventory fixed: Bedrock placeholder slots (empty Name / air /
  Count 0) no longer count as full. The real level.dat inventory is
  shown, or plainly unavailable when player data is in LevelDB.
  Downloading a world clears stale edits/queues (unique downloadId).
- Nothing fake, generated or guessed (Professor, 2026-12-10),
  highest-priority pass: 89 unverified pattern-filled item ids
  removed (bundles/trial keys/wind_charge verified and kept), fake
  fire_resistance_potion removed, generated Buffed Bosses override
  removed, fake XP-points conversion removed, unverified effects
  write removed, missing attributes never invented, full health uses
  the existing max, cheats/time/weather toggles work both ways,
  absent level.dat fields show blank/"Not in level.dat", achievement
  "likely" claims replaced with blockers actually present, biome
  pictures labelled computed renders (cubiomes Java 1.21.11, not
  screenshots), custom builds show no image, static badges/progress
  percentages removed, import target stated honestly, and
  seeded-world upload DISABLED until a real proven template exists
  (browsing/copy/apply-seed/real .mcworld import still work).
  Remaining explicitly: content-scan fallback for hash-unknown
  unwrapped atoms, opaque atoms in .mcworld export, identity
  overwrite path, catalog/seed highlights are source claims not
  verified in game, inherited upstream credits/CSS, and unproven
  experimental level.dat edits remain labelled experimental.
- Three verified MinecraftMaps Bedrock Custom Builds, link-only
  (personal non-commercial; screenshots on their pages, none bundled
  or hotlinked) + Browse MinecraftMaps link. 75 maps (59 seeds + 16
  builds). Tests: `tests/test_addons1026.py`.

## 1.0.25 additions

- Invisible imported world fixed (Professor's 1.0.24 import said
  "New world created on Xbox", then Minecraft showed no new world).
  The audit found three format errors: standalone import uploaded
  the .mcworld's raw bytes with no Xbox atom wrapper, under literal
  names ("level.dat", "db/...") instead of EMBEDDED_<sha1(path)>, in
  a plain-UUID container. Connected Storage stored and read that
  back happily; it just was not a Minecraft world. Now every
  imported file is rebuilt in the real format -- levelname.txt
  ensured from LevelName, each logical file in the proven Xbox atom
  wrapper (13-byte prefix + one-byte path length + logical path)
  under EMBEDDED_<sha1(path)> -- in a
  WORLD<base64(internal world ID)>,savedgame container like
  Minecraft's own, display name = LevelName. Replace-imports and
  seeded worlds (now level.dat + levelname.txt) get the same
  treatment; downloaded layouts still round-trip, untouched and
  opaque atoms byte-for-byte, wrapping idempotent. After a create,
  Wockcraft lists the container index again and shows the new record
  exactly as Xbox lists it (or says plainly that it is not listed),
  in the UI and wockcraft.log. Caveats: the WORLD... shape is
  evidenced by open-source Xbox downloader data and the wrapper by
  Professor's real level.dat, but Wockcraft generating an internal
  ID and Minecraft accepting the result still need the on-device
  import test; seeded worlds remain [experimental] (no db/ until
  Minecraft generates it). Tests: `tests/test_import1025.py`.

## 1.0.24 additions

- Import / seeded-world create fixed: CreateSavedGame no longer
  sends `If-Match: *` (that requires an existing resource, so the
  live service answered HTTP 412 / service code 2008). A new
  container has no etag, so no If-Match header is sent at all;
  endpoint and atom-list body are unchanged. A 409/412 at
  CreateSavedGame now says Xbox refused to create the new world
  and that no existing world was replaced -- never "download it
  again". Live create still needs an on-device test.

## 1.0.23 additions

- Seeds & Maps gains Weird (13 crazy/glitched Bedrock seeds: the
  diagonal repeat glitch, floating jungle temple, bastion in a
  fortress, shipwreck through a mansion...) with real cubiomes
  biome renders, and Custom Builds (13 creator .mcworld maps:
  Bikini Bottom, Springfield, Hogwarts, Titanic, Backrooms,
  Squid Game, Disneyland, New York, Earth...). No serious Bedrock
  Shrek house exists; the Shrek pick is a labelled meme swamp.
  Custom Builds use clean themed cards (no publisher screenshots),
  link to the creator download page, then Worlds -> Import --
  Wockcraft does not rehost files. 72 maps total; bundle check
  expects exactly 59 seed pictures. Weird-seed version risk and
  old/huge custom-build caveats are stated in SEEDS.md.

## 1.0.22 additions

- Seeds & Maps curated: 132 seeds cut to 46 cool maps only
  (Spawn starts 11, Structures 12, Biomes 13, Loot 10) -- no filler,
  no ton of extra seeds. Every map has a proper name (The Buried
  Mansion, Shipwreck in the Outpost, Five Pale Gardens, A Dozen
  Ancient Cities...), a short why-it's-cool line from its sourced
  highlights, its real cubiomes biome map, category, seed, version
  and source credit. Names live in SEEDS.md itself (Name column);
  the old generated "Biome Structure 2" labels are gone. Uncurated
  map pictures deleted (32 MB of renders down to about 11 MB);
  the workflow bundle check now expects exactly 46 map pictures.
  Custom seed stays at the bottom of the tab.

## 1.0.21 additions

- Seeds & Maps pictures are now the REAL biome map of each seed,
  not generated clip-art: computed per seed with cubiomes (the
  open-source MIT world-generation library; dev-only
  scripts/render_seed_maps.py), surface biomes at 1:4 sampling,
  2560x1440 blocks centred on spawn, Minecraft-style biome
  colours, coastline/relief shading and a spawn marker, 1280x720.
  Since 1.18 Java and Bedrock share (almost) the same biome layout
  for a seed, so the 1.21 generator is the Bedrock biome map too.
  Structure markers are deliberately not drawn -- Bedrock places
  structures differently, so a Java marker would lie. Guide
  screenshots are still not bundled: they belong to the sites that
  published them (no reuse licence; credit alone is not a licence)
  and Mojang's terms bar commercial use of game captures. The
  detail view credits the seed's source and links it where the
  page is unambiguous. Shading is cartographic, not claimed block
  heights.

## 1.0.20 additions

- Seeds & Maps empty in the built exe, fixed at the root: SEEDS.md was
  not in PyInstaller's --add-data list (scripts/build_windows.bat), so
  1.0.19 shipped all 132 map pictures in _internal/ui/art/maps but no
  map data, and seeds_catalog() silently returned an empty menu
  ("0 of 0 maps"). SEEDS.md is bundled now; the build script and the
  GitHub workflow both fail if SEEDS.md, the UI, the map art (132) or
  the Xbox broker are missing from _internal; and a missing/empty
  SEEDS.md is a loud exact error from /api/seeds, shown in the grid --
  never an empty menu again. Verified against a simulated frozen
  _internal layout (tests/test_frozen1020.py).
- Seeds & Maps layout: the map grid is the first thing on the tab --
  one short line, search, then big image cards; the wall of text is
  deleted and Custom seed + seed-map tools sit at the bottom. The tab
  badge reads 132 (JS overwrites it with the real count). Picking a
  map carries its own world-name + Survival/Creative choice.

## 1.0.19 additions

- Catalog tab removed entirely (world/addon catalog UI and API);
  pack attach + attached packs now live on the Worlds tab. Proof
  cards removed entirely (UI, endpoint and engine/proof.py).
- Seeds & Maps is a full visual map menu: 132 real sourced Bedrock
  seeds (28 more Bedrock-marked seeds researched for 1.0.19), grid
  cards with a picture, name, category, seed and highlights; click a
  map for the big detail view with Add seeded world to Xbox
  [experimental], Copy seed, Apply to downloaded world and a seed-map
  link. Standalone, no download needed. Pictures are original
  biome-themed preview art generated per seed
  (scripts/generate_map_art.py -> ui/art/maps/), themed from the
  sourced highlights -- NOT screenshots: guide screenshots belong to
  their publishers and hotlinks break offline, and the UI says so.
- Send to Xbox has no dead end: preview_edit always queued pending
  correctly, but Go to Send back / the top tabs reached Send without
  Preview ever running. Now Send first previews/recompiles the
  current edits itself when nothing is pending or the form changed,
  and the server does the same as a fallback. Preview button is big
  and labelled "Preview edits — recompile save".

## 1.0.18 additions

- level.dat SOLVED from the real diagnostic bytes: no encryption or
  compression. An Xbox level.dat atom is a wrapper prefix
  (`00 02 00 00 00 00 01 00 00 00 00 00` + filename length), the
  ASCII filename, then a completely normal Bedrock level.dat (8-byte
  LE header + NBT; live file: version 10, NBT 3045 bytes at offset
  31, exact to end of file). `parse_level_dat_detailed` detects it
  filename-anchored in the first 256 bytes (level.dat_old too), or
  by a bounded scan for a plausible inner header + world-keyed NBT,
  records `.wrapper_prefix`, and `build_level_dat` writes prefix +
  filename back verbatim, updating only the inner length field when
  the NBT length changes. Verified locally against the real
  diagnostic file (parse, summary, byte-identical rebuild, same- and
  changed-length edit round-trips); the file itself is NOT in the
  repo -- tests are synthetic. The 1.0.17 codec candidates stay as a
  fallback, after the proven form.
- Seeds & Maps and Catalog are standalone: browsing/copying seeds
  and browsing the catalog need no download (only World / Player /
  Inventory / Rescue, pack attach and Apply-seed stay gated on a
  downloaded world). **Add seeded world to Xbox [experimental]**
  builds a fresh level.dat (RandomSeed, name, Survival/Creative) in
  the proven Xbox atom form under `EMBEDDED_<sha1("level.dat")>` and
  creates a NEW container, gated only on sign-in + Minecraft, never
  replacing a downloaded world. Unproven live: the container carries
  only level.dat, so Minecraft generating db/ on first load still
  needs a burner-account test, and the container-create step itself
  is still unproven. Catalog worlds are not auto-added (creator
  files are not bundled or rehosted); download the .mcworld from the
  creator page, then Worlds -> Import sends it standalone.
  Tests: `tests/test_leveldat1018.py` (synthetic wrapper parse /
  round-trips / scan / level.dat_old / corrupt refused, seeded
  preview + new-container send with fake storage, never-replace,
  sign-in gate, standalone UI gate).

## 1.0.17 additions

- level.dat wrapped-file pipeline (Professor's live error: "level.dat
  could not be parsed (header bytes 0002000000000100 ... no NBT root
  compound found at offset 0, 8, or in the first 16 bytes)"). The wiki
  spec says level.dat is uncompressed NBT after an 8-byte header
  (version 2/3), so an Xbox titlestorage atom with no plain NBT must be
  wrapped by the storage layer. `parse_level_dat_detailed` now also
  tries, in order: zlib / gzip / raw-deflate / LZ4-frame / zstd / bzip2
  / LZMA decompression at offsets 8 (titlestorage wrapper stripped)
  and 0, single-byte and repeating-key XOR (key derived from the known
  NBT prefix 0x0A 0x00 0x00), and 16/32-bit word-swap transforms --
  accepting a candidate only when it yields NBT with >= 2 world keys.
  The winning wrap is recorded on the parse result (`.codec`) and
  `build_level_dat` re-applies exactly that same wrap on write, so
  download -> decrypt -> edit -> rebuild -> send round-trips in the
  format the cloud gave us (LZ4 frames are re-emitted pure-Python;
  zstd needs the `zstandard` package to re-compress, otherwise the
  edit is refused rather than written wrong). Parse failures now
  report a diagnostic (first 64 bytes hex, size, entropy, magic
  guesses) and the raw atom is saved next to wockcraft.log
  (`diagnostics/level-<stamp>.bin`); the Worlds panel has a "Save
  diagnostic copy of level.dat" button (`GET /api/level-diagnostic`)
  so the file can be sent to us.
- Standalone import: importing a .mcworld no longer requires
  downloading an existing world first -- it is gated only on sign-in
  + chosen game. Pick a file -> Check import file -> Send to Xbox
  creates a NEW container (fresh UUID + ',savedgame', display name =
  the imported world's LevelName) via `Storage.create`
  (PUT /savedgames/<name>, `If-Match: *`). That create step is
  unproven against the live service; if it refuses, the error
  surfaces plain-words and nothing is half-created (atoms upload
  first, the index create is the single commit point, no existing
  world is touched, and there is no backup because nothing was
  replaced). If a world WAS downloaded, import still replaces that
  container with its backup, as before.
  Tests: `tests/test_leveldat1017.py` (zlib/gzip/raw-deflate/LZ4/
  XOR1/wrap round-trips, diagnostic text, corrupt still refused),
  `tests/test_import1017.py` (standalone create with a fake storage,
  replace path still requires a download+backup, no-storage gate).

## 1.0.16 additions

- level.dat weird-header fix (Professor's live error: "level.dat
  could not be parsed (header version 512, declared length 65536,
  3068 bytes after the header); world format not recognised"). The
  header bytes `00 02 00 00 00 00 01 00` read LE as version 512 /
  length 65536 and BE as version 131072 / length 256, and neither
  length matches the payload -- so the header cannot be trusted to
  locate the NBT. `parse_level_dat_detailed` now tries, in order:
  the offset-8 declared-length slice (LE length, then BE length),
  the whole payload, the NBT as a prefix, raw NBT at offset 0, and
  a scan of the first 16 bytes for the 0x0A root-compound marker
  (world-keys required, so a stray 0x0A cannot be mistaken for a
  world). Any header version is accepted when the NBT itself parses.
  Writes preserve the original header bytes verbatim when the NBT
  length is unchanged; when it changed, the version bytes stay
  exactly as read and only the length field is rewritten, as a
  little-endian u32. Trailing bytes and any prefix bytes before the
  NBT survive edits and rescue teleport, verified by round-trip.
  Tests: `tests/test_leveldat1016.py` (Professor's exact header,
  edit round-trip, changed-length version-bytes, offset-12 scan,
  BE header, raw NBT, teleport, corrupt still refused).

## 1.0.39 additions

- No false relogin (Professor, already logged in, was told "failed,
  check that the Xbox app is signed in" when adding a new pack).
  Audited causes, all real: (1) errors.classify falls back to
  xbox_cloud_failed for ANY unrecognised ToolError, including purely
  local ones -- pack preview touches no cloud at all -- so every
  exact cause was prefixed with sign-in/close-and-reopen wording.
  Unrecognised errors now show the exact cause alone; sign-in wording
  only comes from a real auth code, and a broker timeout says it is
  a timeout, not a sign-in problem. (2) "Cloud world changed since
  download" was not in the CHANGED list ("Cloud save..." was), so it
  too became the generic relogin. (3) A verified pack/import replace
  send was never adopted: the session kept the pre-send files and
  manifest, so the NEXT pack built on the old world and its send hit
  cloud-changed -- changed by our own verified send. The verified
  read-back manifest, etag and files are now adopted (like the edit
  path), with a local snapshot of the new state; a newly created
  world gets that snapshot too, so a pack attach right after import
  is not refused for no backup. (4) Pack preview read the downloaded
  files directly, silently overwriting a pending pack/import; it now
  shares _attach_base and chains. (5) A broker pipe poisoned by a
  timeout or dropped mid-request stayed dead all session; at the
  start of an operation only (never a mid-operation retry, so an
  unknown-outcome request is never repeated) Wockcraft reconnects a
  fresh broker for the same target, whose connect refuses any account
  but that xuid, and manifest/etag checks still gate every write.
  Honest caveat: which of these was Professor's exact live failure is
  not proven (the old message hid it); each was a proven code path,
  and the real cause will now be shown if anything else fails.

## 1.0.38 additions

- Pack-history files written on attach (addon import and the custom
  painting/disc packs, which share the attach path): a genuine
  exported world carries world_behavior_pack_history.json and
  world_resource_pack_history.json at the world root beside the
  bindings, {"packs": [{"can_be_redownloaded": false, "name": <plain
  string, or {"en_US": "..."}>, "uuid": <header uuid>, "version":
  [x,y,z]}]}. Sources: Microsoft Learn, createaworldtemplate
  (learn.microsoft.com/en-us/minecraft/creator/documents/
  createaworldtemplate) and Mojang's minecraft-creator-tools
  (github.com/Mojang/minecraft-creator-tools: IPackHistory.ts,
  IPackHistoryItem.ts, the MCWorld.ts writer, and the sample world
  aop_mobwt). Existing entries and unknown fields are preserved,
  upsert is by uuid, a literal manifest name stays a plain string,
  "pack.name" resolves through a real texts/en_US.lang, nothing is
  invented, and unreadable history refuses plainly instead of being
  overwritten. Removing a pack removes its entry; an empty history
  file is deleted, as Mojang's writer does. Honest caveat: it is NOT
  proven Xbox requires history, so this is not claimed as the fix
  for an addon Minecraft does not list. valid_known_packs.json is
  client/server-root and world_known_packs.json has no evidence;
  neither is created. History atoms go through the normal
  EMBEDDED/wrapper send and changed-atom logic, and the post-send
  diagnostic reports bindings/history from the read-back cloud
  manifest, not the local files.
- Version honesty in the pack preview and diagnostic: each pack's
  min_engine_version and script module dependencies against the
  world's level.dat baseGameVersion, with a plain warning when the
  pack requires newer. The world version may lag the console, so
  the send is never blocked and incompatibility is not claimed.
- Download stuck on backup: audited, not guessed. Every atom
  download is a titlestorage GET through the Xbox app broker's one
  lock-serialised pipe (downloads get no direct blob URL, unlike
  upload PUTs), so parallel threads could not overlap the network;
  backup was serial with no count shown, and each request is bounded
  at 75 s. A world carrying hundreds of pack atoms therefore looked
  hung while working -- that code cause is proven; whether it was
  the whole of any one live hang is not. Backup now shows a real
  "Backing up world... x of y files" count, a failure names the file
  it died on, and no overall cap kills a legitimately big world.
  On download the world summary reports the actual pack atoms
  (behavior_packs/resource_packs counts, bound packs, bindings,
  history, opaque atoms) from the downloaded manifest/files.

## 1.0.37 additions

- SETTINGS is not a world: its Download-page row now says so and
  offers only the read-only Download SETTINGS diagnostic (no
  Download & edit, no level.dat meta fetch; download_world refuses
  it plainly). Professor got the pre-1.0.36 "not downloaded
  (diagnostic cap)" line back; 1.0.36's code cannot skip a sole
  unsized atom and there is only one diagnostic path, but the
  report carried no version and responses had no Cache-Control
  while the WebView2 profile persists across builds, so a stale or
  old-build answer was indistinguishable. Now the report starts
  with the engine version, every response is no-store unless a
  route sets its own caching, the diagnostic fetch is no-store
  with a cache-buster, the old report is cleared first, and a
  broker/download failure is written into the report plainly.
  Values stay redacted; no lock, upload or write. Skins still not
  claimed until the versioned report lands.

## 1.0.36 additions

- SETTINGS diagnostic fixed: live manifests carry no atom size, and
  the old cap refused to download an unsized atom, so it decided
  nothing. Unknown size now downloads anyway (only a known oversize
  is skipped; analysis is bounded and truncation is reported), the
  atom is unwrapped, and the report shows logical path, type/magic
  and skin-related key names with all values redacted. The live
  SETTINGS atom EMBEDDED_edc81a17eb9eeb987698fa5ca845254e61b8eae2
  is sha1("options.txt") exactly, so SETTINGS is the options file,
  not a skin pack container; what skin-related keys it holds is
  what the fixed diagnostic reports. Skins are still not claimed.

## 1.0.35 additions

- Invisible-addon audit (Professor's Arsenal test: sent and verified,
  listed in neither pack list nor creative). The exact file was
  tested locally, not bundled: format_version 2 BP+RP, 90+231 files,
  correct header uuids/versions/dependencies, min_engine_version
  1.26.40 / 1.21.100, no pack_scope. Wockcraft's output matched
  Microsoft's exported-world format -- world_*_packs.json as
  [{pack_id, version:[x,y,z]}], 10-character pack folders, manifest
  at the folder root, EMBEDDED_<sha1(path)> atoms with correct
  wrappers (321 pack atoms, none bad). No level.dat flag activates an
  ordinary pack; experiments do not explain missing from both lists.
  A genuine export also carries pack-history JSON, whose schema
  Microsoft does not publish, so it is reported, never invented;
  valid_known_packs.json is client-level, not a world file. Public
  Xbox prior art shows cloud worlds with binding JSON but no pack
  subfolders, so Minecraft cloud reconstruction / console discovery
  remains the open, unproven question.
- Real faults fixed: binding pack_id keeps the manifest's exact uuid
  spelling; header/module uuid collisions refused; global pack_scope,
  missing min_engine_version and dependency-version mismatches
  warned; pack-history and CLOUD_* atoms recognised by hash.
- Post-send pack diagnostic on the Send back page: bound packs, x/y
  pack atoms in the read-back cloud manifest, bindings/history, and
  the full atom listing (path, EMBEDDED name, bytes, OK/MISSING).
  Decisive next test: open the world on Xbox, close Minecraft,
  re-download here -- atoms gone means cloud reconstruction filtered
  them; atoms kept means console pack discovery/registration.

## 1.0.34 additions

- Custom painting (Import tab, downloaded world required): your own
  image replaces one of the newer individual paintings
  (textures/painting/<name>.png), centre-cropped in the UI to the
  exact official pixel size from Microsoft Learn's "Overwriting
  paintings" (16x16 up to 64x64 — that is the real vanilla size, so
  it looks low-resolution in game). The engine re-checks the PNG
  signature and IHDR dimensions, builds a real resource pack with
  fresh uuids (no guessed min_engine_version) and attaches it as a
  pending send, on top of anything already previewed. Minecraft
  picks a painting at random for the space, so it may need replacing
  a few times before yours shows. Unproven on Xbox until the world
  is opened there.
- Custom disc music (Import tab, downloaded world required): your
  own Ogg Vorbis file replaces one verified Bedrock disc
  (sounds/music/game/records/<disc>.ogg, same-path overwrite; no
  sound_definitions.json is invented). The engine checks the OggS
  page and the Vorbis identification header, so MP3 (even renamed)
  and Ogg Opus are refused plainly — convert to Ogg Vorbis first.
  50 MB limit. Unproven on Xbox: whether a world resource pack wins
  over the game's built-in music is not proven until the world is
  opened there and the disc played.
- Pack repair, deterministic only, reported in the attach changes:
  leading ./ prefixes stripped, __MACOSX/.DS_Store junk ignored, a
  manifest filename wrong only in letter case renamed to
  manifest.json. Wrapper folders, nested archives and backslashes
  already worked. A manifest, uuid or version is never invented, and
  a repair that would collide with another file is refused.
- Attached packs library: search by name/type/pack id, sort by name
  or type, and the real file count and bytes when the pack folder is
  visible in the world (omitted when it is not; no date is invented).
  No removed-pack archive: the dated backups already put a removed
  pack back, and nothing here is AES-encrypted.
- SETTINGS diagnostic (Download page, read-only): GETs only — list,
  manifest, bounded atoms, Xbox wrappers unwrapped — reporting
  container/atom names, logical paths, sizes, types and skin-related
  key names with every value redacted. No lock, upload or write, and
  no options/account value is printed. Skins are not claimed: there
  is no public evidence SETTINGS contains skins (real skin packs are
  local com.mojang/skin_packs; a world carries behavior/resource
  packs only), a world player-model resource pack is unproven and no
  guessed player.entity.json ships — the diagnostic decides what
  SETTINGS actually holds.
- ModMate comparison, honestly (modmate.dev feature list): the Pack
  Unlocker is NOT done and will not be — Wockcraft does not bypass a
  paid entitlement or achievements. Skin editing is not done either,
  for the reasons above; only the read-only diagnostic is. Painting/music are the basic
  same-path replacements above, not full editors, and both are
  unproven on Xbox. The addon splitter and auto repack were already
  here (nested .mcaddon/.mcpack/.zip opened recursively, packs
  re-wrapped as Xbox atoms at send). Downloads are the existing
  creator/site links on the Import tab — download the file there,
  then attach it; there is no in-app MEGA/ModBay downloader. Phone
  transfer, Discord, masking, performance modes, notifications and
  a stop switch are not in Wockcraft.

## 1.0.33 additions

- Addon send no longer loads forever: only new/changed atoms are
  uploaded (unchanged downloaded atoms keep their cloud references,
  proven byte-for-byte against the lock-checked manifest), up to six
  at a time, read-back checks only what changed, and the busy bar
  shows the real x/y file count. A broker request that gets no
  answer in 75 s stops with a plain error instead of waiting on the
  pipe forever. Why a world import was fast and a gun addon was not:
  a world is a handful of atoms; a pack is hundreds of small files,
  and the old code re-uploaded and re-read the whole world under it,
  serially, with no count shown.

## 1.0.32 additions

- Addon send fixed: a pending pack/import is never overwritten by
  auto-recompiling form edits at Send (the "No local changes to
  upload" failure); a chosen-but-unchecked pack attaches itself
  first. Truly nothing changed now says so plainly.

## 1.0.40 additions

- Addon send proven in game by Professor (2026-12-10): Arsenal resource pack 231/231 read back and confirmed in Minecraft. That send had no behavior pack or history in its pending files, so no guns in survival.
- A chosen pack file is never silently skipped at Send when another files send is pending; it chains onto the pending files. Full .mcaddon attach counts both behavior and resource halves.
- Pack history is backfilled at send time from bound packs' own manifests for downloaded/imported/restored worlds.
- Clean Send back: short pack summary and file-proven usage note (craft / Creative category / /give example), missing-half warnings, full diagnostic collapsed behind Details, proper Send to Xbox spacing. Survival does not auto-give addon items.

## 1.0.41 additions

- "Pack manifest.json is not valid JSON" at Send: that message only came from parsing the uploaded archive (in-world manifests were already unwrapped and skipped on failure), and Professor's exact Arsenal file is strict-valid, so the live chosen file or a stray inner manifest was the trigger -- not proven which. Creator JSON Minecraft tolerates (comments, trailing commas, BOM/UTF-16, raw control characters) now parses and is normalised to strict JSON with the repair reported; a pack's inner manifest.json (e.g. dialogue/) is its file, not a second pack; genuinely broken JSON names the chosen file, the manifest inside it, and the line.
- History/diagnostic parsing never blocks a valid attach or send: unreadable pack history is preserved untouched with a warning (superseding the 1.0.38 refusal), and send-time backfill is best-effort.

## 1.0.42 additions

- Import is one button: pick or drop worlds, addons/packs, structures, custom paintings (image) and custom discs (Ogg Vorbis) together; files are detected by content, queued as minimal rows (painting/disc slot, subpack, new vs replace only when needed), applied once, sent with the one Send to Xbox button. One description, links in a collapsed dropdown, custom seed and attached packs folded below.
- Subpacks: manifest subpacks whose folder is really in the pack (Microsoft Learn, Building Sub-Packs) can be selected; the choice is written as "subpack": "<folder_name>" in the world binding, as on BDS (basalt-bds.com/docs/server/resource-packs/). Xbox honouring it is unproven until a world opens there.
- Real player editing through Mojang LevelDB (~local_player, leveldb-mcpe built in CI, ctypes): download reads the real player/inventory, Player/Inventory edits (preset packages included) write only that key with the full db/ delta, other keys verified unchanged. No DLL says so plainly; no fake fallback. Mobs/chunks are not edited.
- Give me items (vanilla + addon items, once per player, survival OK), experiments toggles for keys the world already carries, pack order up/down with overlap report (no winner claimed), duplicate world as a new container (never a replace; the copy becomes the open world), rename sync (level.dat + levelname.txt + cloud display name), custom world icon (JPEG from the UI canvas).
- Unproven live until Professor opens a world on Xbox: the CI Windows LevelDB DLL compile, game acceptance of player edits, give pack, experiments, duplicate, subpack choice, reorder and icon.

## 1.0.43 additions

- Texture packs with subpacks: selected (or first) subpack flattened into the pack root, manifest subpacks and world-binding subpack field dropped (CBS used non-official memory_tier and was not listed on Xbox at all); extra trailing JSON closers repaired deterministically. Unsaved Player/LevelDB edits at Send now chain onto pending packs instead of being skipped.
- Full survival presets (Starter/Iron/Diamond/Netherite max): all 36 inventory slots + armor + offhand via LevelDB, verified ids/max stacks, vanilla enchant caps.
- LevelDB proven live by Professor 2026-12-11; flattened texture and full presets unproven live until his Xbox test.

## 1.0.44 additions

- Inventory is kit shortcuts plus a custom preset: the 1,000-plus item list is gone (catalog data is search-only, 24 results max while typing). Tap any of 36 slots + armor + offhand, search verified vanilla or this world's addon items, pick + count; filled slots replace what is there via LevelDB at Send, empty slots untouched. Named presets save on this PC and are re-validated at apply time. Enchant/armor and give-items folded below.
- Spawn eggs kit also carries the gear to kill what it spawns: max netherite sword, power/infinity bow + arrows, shield, full protection netherite armor, totem, cooked beef and golden apples, all original eggs kept (19 free slots; adds to inventory, does not replace equipped gear).
- Texture pack proven working in game by Professor 2026-12-11 (flattened Better Skies). Custom preset unproven live until his Xbox test.

## 1.0.45 additions

- Ender chest editor: the chosen player's real 27-slot `EnderChestInventory`, same tap-a-slot search as the custom preset, clear a slot, untouched slots unchanged. Verified vanilla or exact bound-addon ids, max stacks.
- Simple teleport buttons only: Overworld spawn (the world's own level.dat spawn), Nether (the player's recorded Nether spawn when the save has one, else world spawn X/Z divided by 8 at Y 80), End (just above the vanilla platform spot, 100, 49, 0). Writes `DimensionId`/`Pos` and zeroes `Motion`/`FallDistance` where present. Terrain is not checked and no destination is claimed safe: the Nether can be inside netherrack or over lava, and the End platform only generates on portal entry.
- Other players: every real LevelDB player in the world (`~local_player` plus `player_*` keys read from the database, never constructed) in one picker; Player, Inventory and Ender chest edit the chosen player, and the other-key digest proves only that key changed. Names only where the NBT really carries one (Bedrock normally stores no gamertag), otherwise You / Player N with dimension and XP. Unreadable player records are listed disabled with the reason.
- World icon audit (Professor's JPG did not show): send pipeline was correct (changed/new icon atom uploads and read-back verifies; wrapper/EMBEDDED name live-shaped; UI already re-encodes any decodable image to 800x450 baseline JPEG, so format/progressive was not the cause). Fixed the real holes: a chosen-but-not-applied icon is applied at Send, never silently skipped; transparent images get a white background instead of black; the app thumbnail cache unwraps Xbox atoms (it threw every real thumbnail away); send diagnostic names the icon atom/hash. Honest limitation: Minecraft retakes the thumbnail on save-and-quit, so a custom icon lasts until the world is next played; console thumbnail cache/sync is also unproven. No guessed custom-thumbnail flag is written.
- Unproven live until Professor's Xbox test.

## 1.0.46 additions

- New approved banner at full 2352x1008 resolution (was 1600x900): no downscale, mild sharpening, high-quality 4:4:4 JPEG, `.b64` carrier regenerated exact. Same static banner strip and crop, no text over it. Not true 4K -- 2352 wide is the approved source.

## 1.0.47 additions

- Delete a world, experimentally and cloud only: a Delete button on each world row (never SETTINGS). Honest status: no public prior art proves raw Connected Storage savedgames DELETE — XBsync and mc-xbox-dl are read-only, Save Garage has no delete, Microsoft's REST docs only document Title Storage blob DELETE with If-Match, and the GDK's `XGameSaveDeleteContainer` works through its locked game-save provider, not this request. Wockcraft sends the symmetric `DELETE /savedgames/<name>` (no query, no body) with the manifest etag re-read under the lock as `If-Match`; Xbox may refuse it outright, and a 404 (already gone), 412 (changed) or any other refusal is reported as exactly that.
- Nothing is deleted blind: the exact container is re-listed, a full verified backup of that world only is made first under `backups/<stamp>-deleted-<world>` (a backup failure means no delete), the manifest/etag are re-checked under the lock so a changed world is never the one deleted, and the cloud list is read again while still locked — if Xbox accepts the delete but still lists the world, Wockcraft says so instead of claiming success. The lock is always released, and deleting the open world clears its edit session.
- Cloud only, never "delete everywhere": fully quit Minecraft first, and the console's local copy may re-upload the world or raise a sync conflict on the next launch — unknown until a throwaway-world live test. The broker's DELETE gate widened only to the lock release or one saved game (single segment, no query, SETTINGS refused there too).
- The backup is genuinely restorable: List dated backups marks it a deleted-world backup and offers Restore as new world, which sends it over the standalone-import new-container plumbing (proven live 2026-12-10) under a fresh `WORLD<id>` container — no downloaded world needed, nothing replaced, opaque atoms byte-for-byte. It is a new cloud world, not the old container resurrected. Ordinary backup restore is unchanged.
- Unproven live until Professor's throwaway-world Xbox test: make a disposable world, let it sync, fully quit Minecraft, delete it in Wockcraft, check the cloud list, then launch Minecraft and see whether the console copy brings it back.

## 1.0.60 additions
- Fix: movement speed set extremely high still moved slow in game. Root cause: Bedrock resets abilities walkSpeed/flySpeed to 0.1/0.05 on load (minecraft.wiki: "always 0.1" / "always 0.05") and derives player movement from them, so the saved movement attribute + walkSpeed fields sent and read back fine and were ignored in game. The movement-speed control (and walk speed, preset stats, All players saved speed) now attaches the live Speed effect in the one Wockcraft Powers pack in the same Send, scaled to the requested value (0.2 = Speed V/2x, 0.6 = Speed XXV/6x, capped Speed L/11x), refreshed every second and on spawn, preserving other powers/effects/injects. Setting movement back to 0.1 and Sending removes it. Behavior pack disables achievement earning; the label says so. Powers/All-players toggles changed then Send alone now apply themselves first instead of sending nothing.

## 1.0.59 additions
- Fix: player/inventory/world mods sent and read-back verified but not showing in game. Audited against a real 26.71 Xbox player: Armor/Offhand are positional lists whose entries carry no Slot tag (Armor has 5 entries), but the editor searched by Slot and appended equipped items past the entries the game reads -- armor/offhand picks now replace by index, keep list length, and carry no Slot tag. Inventory/ender-chest items now replace in place in slot order instead of being moved to the end of the list. Mainhand (the game's copy of the selected slot) is synced when the selected slot is edited, so a stale held item cannot come back. Movement speed now also writes abilities walkSpeed (the attribute alone did not move the player; Powers super speed stays the reliable route and the label says so). World-tab gamemode now also writes the player's PlayerGameMode (level.dat GameType alone only sets the default for new players). Attribute fields prefill from Base when the game wrote no Current (health/movement/attack), instead of showing blank. Post-send copy now says fully quit Minecraft (not Quick Resume) and pick the cloud/newer save if Xbox asks -- a suspended game overwriting the cloud edit with its old local copy is the other way a verified send can look like it did nothing. Send itself was audited end to end: edits queue, delta uploads changed atoms, index updates, read-back verifies byte-for-byte, leveldb_mcpe.dll is present and current in the shipped zip.

## 1.0.58 additions

- Fix: Servers tab Join said "Server proxy is missing" in 1.0.56/1.0.57 -- the shipped zip had no nethernet-proxy.exe. Root cause: the proxy build steps added to the GitHub workflow file in the source tree never reached GitHub (tree-swap shipping does not update .github/workflows), so CI ran the old workflow with no proxy build and a verify list that did not check for it, and build_windows.bat only warned and skipped bundling it. Now scripts/build_proxy.ps1 builds the pinned NetherNetProxy v0.2.1 inside build_windows.bat itself (downloading the tag source if needed) and the build fails without it; package_windows_app.bat re-checks after the shell publish, and the workflow verifies the final release zip contents (proxy + licence files) before upload. Includes everything from 1.0.57 (All players).

## 1.0.57 additions

- All players (Player tab): speed etc. for everyone in the world, not just the picked player, in two clearly separate kinds. Live effects (Speed, Jump boost, Regeneration, Strength, Resistance, Haste, Night vision, Fire resistance, Water breathing, Slow falling; level 1-5 each) ride the same one Wockcraft Powers pack -- no second pack -- and the script applies them on join/respawn plus a refresh every second for every player, so people who join later get them too. Behavior pack: achievement earning is disabled; all effects and powers off + Apply removes the pack. What is on reads back from the pack marker on world load.
- All players, saved players: stored stats (movement speed, max health, attack damage, knockback resistance, luck, walk/fly speed, may fly, invulnerable, instant build) written into every player already saved in the world (~local_player + player_*) in one LevelDB pass, with the same read-back and other-keys-unchanged proofs as a single-player edit. Blank fields are untouched, only fields the game already wrote are changed (never invented; attribute caps raised, never lowered), an unreadable player record is skipped and named, and walk/fly speed may still reset on load -- live Speed is the reliable route. Joiners are not in the save yet, so saved stats cannot cover them; live effects do.
- Unproven on Xbox until Professor opens a world there with a second player joining.

## 1.0.56 additions

- Servers tab (in Edit, after Import; standalone — no sign-in, no downloaded world): join popular/custom Bedrock servers from Xbox. Short in-app tutorial: 1 Xbox on Minecraft, same Wi-Fi as PC, Game Pass needed; 2 hit Join (Allow firewall first time); 3 Xbox Play > Worlds > LAN Games, tap the server; 4 connects twice, normal, you're in. Unofficial, may break on Minecraft updates. Join opens a live popup (server image/name, pulsing LIVE dot, LAN steps, Stop); Keep running minimizes it to a LIVE pill. Join all lists every live favorite in the popup.
- How: Wockcraft starts a bundled LAN transfer proxy on this PC — FlowLabsWorks/NetherNetProxy (MIT), pinned to v0.2.1 and built in CI from that tag, never reimplemented here. It advertises each chosen server as a LAN world (UDP 7551); the Xbox joins it, gets transferred, and reconnects to the real server with its own identity. Game traffic then runs Xbox-to-server directly. Several favorites can advertise at once. Xbox and PC must be on the same network; online play needs Game Pass; first Join may prompt Windows Firewall to allow UDP. Unofficial; may break on Minecraft updates. A local build without the proxy binary says so plainly instead of pretending.
- Curated servers (24, all port 19132, only ones with a real image): DonutSMP, AkumaMC, ManaCube, InPVP, OPBlocks, Complex, Minecadia, BagelSMP, TalonMC, Zeqa, JartexNetwork, Hoplite, FadeCloud, LemonCloud, SunRealms, Mineplex, VortexNetwork, Lifesteal, CherryCraft, NetherGames, Advancius, SimpleSurvival, BlockRealms, BlossomCraft. Addresses from public Bedrock listings, each checked live 2026-12-18 via GET /v1/join (HTTPS first, then HTTP) — only servers that answered are listed; PikaNetwork, Hyperlands and others with no NetherNet answer were dropped, and EnchantedMC/MellowCraft/Venity were removed because no official site served a real icon. Search box filters the list. Check re-checks live; HTTP-only may fail on Xbox 26.70+ (needs HTTPS). Hypixel is Java-only, never listed.
- Server images: fetched at runtime from each server's own official site(s) — favicon/apple-touch/icon/logo paths, homepage icon links, og:image/twitter:image, web-manifest icons, logo images; alternate official domains where the main site serves none (DonutSMP rules., Zeqa store., Mineville inpvp.net). Bytes validated (magic + end marker, 512 KB cap, no SVG, truncated refused), cached on this PC only, source kept, weekly re-fetch, daily miss retry. No logos bundled. Custom/favorite servers with no image get a plain letter tile.
- Join all button starts the proxy for every favorite at once; single Join per server otherwise.
- Custom servers (name/address/port) and favorites save on this PC only (servers.json). Featured servers (The Hive, CubeCraft, Lifeboat, Mineville, Galaxite, Enchanted — all with real images) are labelled already in game under Play > Servers. Fallback panel: BedrockConnect add-friend method (BCMain gamertags); DNS method warned broken since Minecraft 26.70.

## 1.0.55 additions

- Speed, fastest-to-fix wins only: LevelDB player scans copy only player values out of the database (chunk/actor values stay put; the other-keys digest proof is unchanged); the world-list metadata cache loads once and saves once per list instead of reading+rewriting per world; Import Package intermediate payloads are stored, not recompressed, since they are only unzipped again; packaging drops dead bundle weight (ui/art *.b64 GitHub carriers and WebView2 *.xml docs, neither loaded at runtime).

## 1.0.54 additions

- Import Package (Import tab): import one zip holding your own packages (a single .mcaddon/.mcpack/.mcworld also works). Scan first -- it writes nothing and reports counts, duplicates, refused and unreadable entries; Confirm import saves the library to the app data folder (`import-package/`), Cancel discards the scan. The library persists across restarts.
- Classification is by content, recursively: worlds (.mcworld or level.dat folders), behavior/resource packs, addons (nested packs), structures (.mcstructure), script injects (.js), custom paintings (loose images) and custom discs (.ogg).
- Package images are real images extracted from the package only: `pack_icon.png`, `world_icon.jpeg/png`, manifest name/description/version, and loose preview/screenshot images matched by folder or name. Cards show thumbnail, name, type, version and size; no image in the package means a plain "No image in package" placeholder, never a generated picture. Image magic bytes and a 5 MB cap are checked.
- Library search + filter (Worlds/Packs/Addons/Structures/Scripts/Paintings/Discs), delete from library, dedupe by file hash and by pack uuid+version. Apply reuses the existing paths: packs/addons/worlds/structures/paintings/discs stage into the normal Import queue (slot, new-vs-replace and subpack choices unchanged, one Apply + Send to Xbox), scripts go to the Script Injects library switched on.
- Guards match the existing import: 200 MB input, 20,000 files, 500 MB uncompressed zip-bomb cap, path-traversal entries skipped and reported. Skin packs and Java mods (.jar / Fabric / Forge markers) are refused plainly.
- Minecraft auto-select: the profile check no longer shows the rest of the account's games. One confident Minecraft match -- TitleId 1828326430, SCID ending 6cfa0c1e, or a Microsoft.Minecraft package family name (any one; TitleHub omits identifiers, and the name alone never decides) -- skips the game picker and loads worlds directly. The full title list is only a fallback when nothing matches confidently, several distinct Minecraft candidates are ambiguous, or the matched worlds fail to load, labelled plainly with why.
- Removed the "Skip to content" link and its CSS.

## 1.0.53 additions

- Script Injects (Player tab): paste or import your own Bedrock Script API JavaScript, save it in a library on this PC (name/save/load/delete, toggle each on/off), and it is packed as its own module alongside Powers, loaded by dynamic import inside try/catch so a bad inject cannot kill Powers. Syntax-checked before save/send (node --check when node is on the PC, else a bracket/string balance check, labelled which), 256 KB cap, max 20. Never executed on the PC -- pack generation only. Achievements off; a bad script can break world behavior, only inject scripts you trust. What is attached reads back on world load from the pack markers, like Powers.
- Morph pack: pick a mob (bat/ghasts/dolphin/spider/enderman/zombie/skeleton/iron golem/bee/wolf) for its abilities plus a named companion mob that follows you. Honest limit: Bedrock scripts cannot swap the player model or hitbox (true morph addons override vanilla entity files in a behavior+resource pair with Mojang models Wockcraft does not bundle), so your model does not change.
- Giant/Tiny player: 0.25x/0.5x/1x/2x/4x presets. Bedrock has no Java minecraft:scale player attribute; the script tries the scale component if the game exposes one and tells you in chat if it does not. Hitbox/camera/doors may not follow. Reset by picking Normal and applying again.
- World Events: blood moon (crimson fog via /fog, buffed monsters, bonus loot from kills), meteor shower (fireballs near players at night -- can damage blocks, play on a copy first), mob invasion (hostile waves at night), treasure hunt (daily loot chest, coordinates in chat); frequency every night / 1 in 3 / 1 in 7. All unproven on Xbox until Professor opens a world with them.

## 1.0.52 additions

- Powers round 2 (Player tab, same one pack): auto-smelt (mined ores drop the ingot; Silk Touch left alone, no furnace XP, vein-miner extra blocks still drop raw), XP magnet, wall climb (hold jump facing a wall, sneak to cling), night vision, grave on death (dropped items into a chest where you died, second chest over 27 stacks, XP stays dropped, keepInventory = no grave), backpack (sneak + use a chest swaps your first 27 slots with ender storage -- Bedrock has no script API to open a chest screen from a held item, so no fake chest UI). All unproven on Xbox until Professor opens a world with them.
- UI simplify: same Wockstar layout/flow, pitch black, World/Player/Inventory/Import tabs, banner unchanged. Shorter pages: tighter headings/spacing, diagnostics collapsed on the Worlds screen, repeated backup/recompile copy trimmed. No control moved or removed. Screenshots for Professor's verdict before shipping.

## 1.0.51 additions

- Force Cheats (World tab, Professor's name): for imported maps that will not let you switch survival to creative in-game. Turns commandsEnabled/cheatsEnabled on, raises player permissions to operator (permissionsLevel/playerPermissionsLevel/abilities.op where present), and clears ForceGameType / IsHardcore / immutableWorld / locked-template flags where present. Gamemode itself is left alone -- switch in-game after sending. Cheats on disables achievement earning.
- No automatic backups (Professor's call): download, edit, send, import and delete make no backup and wait for none; delete/import-replace confirms say plainly it cannot be undone. Save timestamped backup still makes a full backup on demand, and backups already on disk from older versions still restore (including deleted-world backups as a new world).
- Speed: send no longer re-downloads every world before/after (manifest+etag check under lock, read-back of changed atoms only, after-state built locally); re-downloading an unchanged open world reuses the local copy; incremental download reuses identical atom references from the last download; world-list metadata + thumbnails are cached on disk keyed by cloud time; item catalog cached.

## 1.0.50 additions

- Lock orphan fix: a ReleaseLock answer that is not a definitive success (404/409/429/5xx/no answer) no longer forgets the lock id, and remembered locks no longer expire after 7 days; the release is retried on the next send and the log names leftover-lock state without the id. Only a 2xx release forgets it.
- Player attribute caps: editing movement speed / attack damage / etc. now raises Max and DefaultMax to at least the edited value (never lowers them), so the game cannot clamp the edit back on load.
- Abilities honesty: walk/fly speed labels and preset-stats copy now say the game may reset ability speeds and that Powers pack super speed is the reliable route; preset copy reflects the LevelDB player route.
- Player key safety: when a world carries both ~local_player and player_* keys, the change labels name the key edited and the ones left alone.
- Powers pack manifest now asks for @minecraft/server 2.12.0 with min_engine_version [1, 26, 70] (Bedrock 26.70/26.71); the 26.70 Script API changes are additive for the APIs used.

## 1.0.49 additions

- Powers pack (Player tab): toggle double jump, vein miner, tree feller, item magnet, super speed and no fall damage. Wockcraft generates one "Wockcraft Powers" script behavior pack (stable UUIDs, only the picked powers in scripts/main.js, @minecraft/server 2.0.0 as shipped in 1.0.49 (2.12.0 from 1.0.50), no Beta APIs experiment); applying again replaces it and all-off removes it. The toggles show what is attached when a world loads, read from the pack itself. Behavior pack = achievement earning disabled on that world. Vein/tree extra blocks drop loot but get no Fortune/Silk Touch; sneak breaks a single block. Unproven on Xbox until Professor opens a world with it.
- OP item builder (Inventory tab): pick a vanilla/addon item, count, exact slot (hotbar/inventory/armor/offhand), custom name, lore (max 8 lines), any Bedrock enchantment up to level 255, unbreakable and keep-on-death [unproven], delivered to the picked player through the LevelDB route with other slots untouched. Named builds save on this PC (built-items.json) and load+queue in one tap. Not offered: potion effects on armor / custom potions / attribute modifiers -- no verified Bedrock item-NBT route.

## 1.0.48 additions

- Xbox lock handling ported from Wockstar 1.57.0 (Professor's 409/2019 "locked by another client"): a lock Wockcraft may still hold is remembered in `xbox-cloud/locks.json` and given back first; when Minecraft holds the lock, sends, imports and delete wait and ask again (30/30/60/60 s, or the answer's Retry-After within 5 s-2 min) with a per-second countdown and try count in the progress label, so fully quitting Minecraft lets the operation go on by itself. Never `breakLock=true`. Still locked after the waits: plain error telling you to fully quit Minecraft on Xbox (Xbox button > Minecraft > Quit -- Quick Resume keeps the lock) and close PC Minecraft; edits, pending send and (for delete) the full backup are kept. No cancel button: Wockcraft has no job-cancel system. Unproven live until Professor's Xbox test.

