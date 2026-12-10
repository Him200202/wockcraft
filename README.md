# Wockcraft

Xbox-only Minecraft Bedrock cloud world editor. Pitch black, Minecraft
accents, static banner. Subtitle: Minecraft Xbox World Modification.

Based on Save Garage by NotHGM (https://github.com/NotHGM/save-garage),
GNU GPL v3.0 — see LICENSE, NOTICE, CREDITS.md. Not affiliated with
Mojang or Microsoft. Not an official Minecraft product.

## What it does
- Sign in through the Windows Xbox app (broker), list Minecraft cloud
  worlds (TitleId 1828326430, SCID resolved via TitleHub).
- Download a world with a timestamped backup before any edit.
- Quick options on level.dat: gamemode, cheats/commands, keep
  inventory and other gamerules, time of day, clear weather, XP level
  and health when player data is in level.dat.
- Export the downloaded world as a .mcworld file.
- Import a .mcworld (validated: level.dat + db/ LevelDB) replacing an
  existing world, backup + typed UPLOAD confirmation. Creating a brand
  new cloud container is unproven in Connected Storage, so import
  targets an existing world.
- Send back: typed UPLOAD, lock, upload, commit, index update,
  read-back verify, release lock. Unexpected layouts stop plain-words
  with nothing uploaded.
- Self-update from Him200202/wockcraft releases only, signed with
  Wockcraft's own key; offline rollback to the previous version.

## Build / release
GitHub Actions "Build Wockcraft.exe (Windows)" builds the desktop app
(C# WebView2 shell + engine). Tag v1.0.0 to publish; sign
SHA256SUMS.txt locally with scripts/sign_release.py and the private key
kept outside the repo (~/workspace/wockcraft-update-private.key).
