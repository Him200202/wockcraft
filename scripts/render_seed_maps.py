#!/usr/bin/env python3
"""Render the REAL biome map for every Seeds & Maps seed (dev only).

1.0.21 replaces the generated biome clip-art Professor rejected.
Each picture is computed from that world's own seed with cubiomes
(the open-source MIT reimplementation of Minecraft world generation,
via the dev-only `active-cubiomes` bindings): surface biomes at
1:4 sampling, 2560x1440 blocks centred on spawn, Minecraft-style
biome colours, coastline/relief shading and a spawn marker.
Since 1.18 Java and Bedrock share (almost) the same biome layout
for a seed, so the 1.21 generator is the Bedrock biome map too;
structure markers are deliberately NOT drawn, because Bedrock
places structures differently and a Java marker would lie.

Guide screenshots are not bundled: they belong to the sites that
published them (no reuse licence; credit alone is not a licence),
and Mojang's terms bar commercial use of game captures.  These
renders are our own computation -- no game or publisher assets.

Dev only:  pip install active-cubiomes pillow
The app ships the finished JPGs and stays stdlib-only.
"""
import sys
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.seed_maps import image_name, parse_seeds  # noqa: E402

W, H, SCALE = 640, 360, 4          # samples; 2560x1440 blocks
OUT_W, OUT_H = 1280, 720

# Minecraft-style biome colours (our palette, Chunkbase/Amidst-like
# hues so the map reads at a glance: plains light green, desert sand,
# oceans blue by depth/temperature, snow white, badlands rust).
C = {
 0:(38,84,164),1:(141,196,99),2:(232,214,150),3:(128,138,132),
 4:(74,140,72),5:(58,112,92),6:(84,118,88),7:(52,104,190),
 8:(96,40,32),9:(210,210,170),10:(150,190,220),11:(180,216,238),
 12:(240,246,250),13:(214,228,238),14:(176,140,176),15:(190,160,190),
 16:(238,224,176),17:(222,200,140),18:(84,148,78),19:(66,120,98),
 20:(110,122,116),21:(38,132,62),22:(44,142,70),23:(96,160,86),
 24:(22,52,128),25:(140,146,148),26:(226,238,244),27:(128,188,110),
 28:(136,196,116),29:(46,92,58),30:(196,222,226),31:(204,230,232),
 32:(74,108,84),33:(80,116,90),34:(104,142,104),35:(196,186,118),
 36:(202,192,126),37:(202,122,72),38:(186,132,88),39:(212,140,88),
 40:(200,200,160),41:(206,206,166),42:(214,214,176),43:(190,190,150),
 44:(30,150,190),45:(44,128,198),46:(42,92,172),47:(18,110,160),
 48:(24,76,156),49:(20,58,140),50:(96,140,190),127:(20,20,24),
 129:(170,210,100),130:(226,208,150),131:(150,156,150),132:(96,172,96),
 133:(64,118,96),134:(90,126,94),140:(230,242,248),149:(42,138,66),
 151:(100,166,90),155:(140,200,120),156:(146,206,126),157:(52,100,64),
 158:(210,234,236),160:(66,100,78),161:(72,108,84),162:(158,164,158),
 163:(210,198,130),164:(216,204,138),165:(216,132,80),166:(194,140,96),
 167:(220,148,96),168:(70,170,80),169:(76,178,86),170:(110,92,78),
 171:(150,52,52),172:(44,140,140),173:(80,80,92),174:(140,122,100),
 175:(90,170,110),177:(150,206,128),178:(120,160,140),179:(226,238,246),
 180:(200,216,232),181:(236,244,250),182:(150,150,146),183:(36,52,64),
 184:(62,116,86),185:(242,176,204),186:(150,158,150),187:(196,186,110),
 188:(110,170,92),
}
WATER = {0,7,10,11,24,44,45,46,47,48,49,50}
# Relative relief class per biome, only to shade the map so coasts,
# hills and peaks read as terrain (not claimed block heights).
HIGH = {3,13,17,18,19,20,22,28,31,33,34,36,38,39,131,133,140,156,
        157,158,161,162,163,164,165,167,178,179,180,181,182}
FOREST = {4,5,6,18,19,21,22,27,28,29,30,32,33,38,132,133,149,155,
          156,157,160,161,168,169,178,184,185,186,188}

def shade(c, f):
    return tuple(max(0, min(255, round(v * f))) for v in c)

def render(seed):
    from cubiomes import Dimension, Generator, MCVersion
    from PIL import Image, ImageDraw, ImageFilter
    seed = int(seed)
    g = Generator(MCVersion.MC_1_21_11)
    g.apply_seed(Dimension.DIM_OVERWORLD, seed)
    try:
        sx, sz = g.get_spawn()
    except Exception:
        sx, sz = 0, 0
    # A wild Java spawn (ocean worlds) would lose the sourced area
    # around the origin; keep the frame near the origin then.
    if abs(sx) > 1200 or abs(sz) > 1200:
        sx, sz = 0, 0
    x0 = round(sx / SCALE) - W // 2
    z0 = round(sz / SCALE) - H // 2
    ids = g.gen_biomes(x0, z0, W, H, scale=SCALE, y=63)
    img = Image.new("RGB", (W, H))
    px = img.load()
    for z in range(H):
        row = z * W
        for x in range(W):
            b = ids[row + x]
            c = C.get(b, (110, 160, 100))
            # deterministic per-sample texture (hash, not RNG state)
            h = (x * 374761393 + z * 668265263 + (seed & 0xffff) * 974634) & 0xffffffff
            h = (h ^ (h >> 13)) * 1274126177 & 0xffffffff
            f = 0.97 + (h % 7) / 100.0
            if b in FOREST and h % 5 == 0:
                f *= 0.78            # tree canopy speckle
            if b in WATER and h % 17 == 0:
                f *= 1.12            # water glint
            # coastline + relief shading from the real biome grid
            left = ids[row + x - 1] if x else b
            up = ids[row - W + x] if z else b
            if (b in WATER) != (left in WATER) or (b in WATER) != (up in WATER):
                f *= 0.72 if b not in WATER else 1.28
            elif b != left or b != up:
                f *= 0.90
            if b in HIGH and left not in HIGH:
                f *= 1.14            # sunlit west slopes
            if b not in HIGH and left in HIGH:
                f *= 0.84            # shaded east slopes
            px[x, z] = shade(c, f)
    img = img.resize((OUT_W, OUT_H), Image.NEAREST)
    img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=60))
    d = ImageDraw.Draw(img, "RGBA")
    # spawn marker (centre, or origin when spawn was wild)
    cx, cy = OUT_W // 2, OUT_H // 2
    d.ellipse([cx-13, cy-13, cx+13, cy+13], fill=(0,0,0,120))
    d.ellipse([cx-9, cy-9, cx+9, cy+9], outline=(255,255,255), width=3)
    d.ellipse([cx-3, cy-3, cx+3, cy+3], fill=(255,64,64))
    out = ROOT / "ui" / "art" / "maps" / image_name(seed)
    img.save(out, "JPEG", quality=84, optimize=True)
    return str(seed), sx, sz, out.stat().st_size

if __name__ == "__main__":
    entries, _ = parse_seeds((ROOT / "SEEDS.md").read_text(encoding="utf-8"))
    seeds = [e["seed"] for e in entries if e.get("kind") != "build"]
    with Pool(4) as p:
        done = p.map(render, seeds)
    print("rendered %d real biome maps, %d bytes total"
          % (len(done), sum(d[3] for d in done)))
