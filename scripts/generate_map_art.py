#!/usr/bin/env python3
"""Generate original biome-themed Seeds & Maps preview art (dev only).

Not screenshots and no game/publisher assets: a deterministic blocky
landscape per seed, themed from what the sourced highlights say is in
that world.  Requires Pillow at generation time only; the app ships
the finished JPGs and stays stdlib-only.
"""
import random
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.seed_maps import image_name, parse_seeds  # noqa: E402

# sky top/bottom, far ridge, ground, ground dark, foliage, trunk, accent
PALETTES = {
    "pale_garden": ((38, 44, 62), (116, 122, 126), (70, 78, 82), (104, 112, 104), (62, 70, 66), (150, 158, 148), (58, 54, 52), (214, 116, 64)),
    "cherry": ((92, 156, 214), (214, 202, 220), (104, 128, 116), (92, 150, 82), (70, 102, 66), (238, 166, 192), (92, 62, 52), (255, 210, 226)),
    "mushroom": ((88, 140, 190), (190, 206, 214), (96, 110, 116), (128, 118, 128), (92, 82, 98), (178, 62, 58), (196, 178, 160), (240, 230, 214)),
    "snow": ((104, 158, 210), (210, 230, 242), (150, 176, 198), (232, 240, 246), (176, 198, 216), (52, 92, 82), (70, 56, 44), (255, 255, 255)),
    "badlands": ((96, 150, 196), (238, 196, 146), (154, 92, 66), (196, 118, 72), (138, 76, 54), (116, 96, 62), (90, 62, 44), (232, 172, 112)),
    "desert": ((92, 158, 216), (244, 214, 160), (206, 178, 122), (232, 206, 148), (198, 168, 112), (84, 128, 72), (120, 94, 62), (216, 178, 104)),
    "swamp": ((76, 116, 120), (170, 188, 166), (66, 92, 78), (76, 108, 76), (52, 78, 60), (58, 104, 66), (76, 62, 48), (112, 150, 128)),
    "jungle": ((84, 160, 210), (196, 226, 198), (62, 110, 84), (72, 138, 72), (48, 98, 58), (42, 116, 54), (104, 76, 48), (140, 196, 92)),
    "ocean": ((78, 150, 216), (198, 228, 238), (104, 142, 150), (214, 196, 150), (176, 158, 118), (72, 132, 76), (96, 72, 50), (38, 116, 176)),
    "deep_dark": ((18, 22, 38), (42, 52, 72), (34, 42, 58), (48, 58, 72), (30, 38, 52), (36, 92, 96), (44, 48, 58), (64, 220, 208)),
    "cave": ((34, 40, 48), (78, 92, 92), (62, 72, 74), (86, 104, 88), (58, 72, 66), (86, 168, 92), (72, 64, 56), (238, 150, 190)),
    "dark_forest": ((54, 76, 104), (140, 164, 158), (54, 82, 72), (66, 104, 70), (46, 78, 56), (38, 82, 50), (70, 54, 42), (196, 84, 66)),
    "taiga": ((92, 148, 198), (206, 226, 228), (92, 122, 118), (96, 140, 96), (70, 106, 78), (46, 96, 72), (82, 62, 44), (220, 236, 240)),
    "savanna": ((96, 158, 210), (240, 216, 170), (168, 150, 102), (178, 168, 104), (140, 132, 82), (116, 140, 76), (112, 82, 54), (226, 190, 116)),
    "birch": ((96, 164, 218), (214, 234, 224), (112, 150, 124), (104, 166, 92), (78, 128, 76), (122, 184, 96), (226, 224, 208), (255, 244, 190)),
    "mountains": ((88, 146, 204), (208, 226, 236), (118, 136, 150), (104, 140, 104), (76, 106, 86), (62, 116, 72), (84, 66, 50), (240, 246, 248)),
    "plains": ((92, 164, 222), (210, 236, 230), (126, 166, 132), (112, 178, 92), (84, 140, 76), (76, 146, 72), (100, 76, 52), (250, 220, 120)),
    "forest": ((88, 152, 210), (204, 230, 220), (92, 132, 108), (92, 152, 88), (68, 118, 72), (60, 128, 66), (92, 70, 50), (190, 220, 140)),
}
W, H, B = 160, 90, 4  # low-res canvas, 4x nearest = 640x360


def mix(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def shade(c, f):
    return tuple(max(0, min(255, round(v * f))) for v in c)


def ridge(rng, base, amp, step=8):
    pts, y = [], base + rng.randint(-amp, amp)
    for x in range(0, W + step, step):
        y = max(base - amp * 2, min(base + amp, y + rng.randint(-amp, amp)))
        pts.append((x, y))
    return pts


def height_at(pts, x):
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        if x1 <= x <= x2:
            return round(y1 + (y2 - y1) * (x - x1) / max(1, x2 - x1))
    return pts[-1][1]


def tree(d, rng, x, y, theme, pal, s=1):
    fol, trunk = pal[5], pal[6]
    h = rng.randint(7, 12) * s
    if theme == "desert":  # cactus
        d.rectangle([x, y - h, x + 1, y], fill=fol)
        d.rectangle([x - 2, y - h + 3, x - 1, y - h + 6], fill=fol)
        d.rectangle([x + 3, y - h + 2, x + 4, y - h + 5], fill=fol)
        return
    d.rectangle([x, y - h + 4, x + max(1, s), y], fill=trunk)
    if theme == "mushroom":
        d.rectangle([x - 4 * s, y - h, x + 5 * s, y - h + 3], fill=fol)
        for _ in range(5):
            d.point((x + rng.randint(-4, 5) * s, y - h + rng.randint(0, 3)),
                    fill=pal[7])
        return
    w = (3 if theme in ("taiga", "snow") else 5) * s
    for i in range(5):
        ww = w - (i // 2 if theme in ("taiga", "snow", "pale_garden") else 0)
        yy = y - h + i * 2
        d.rectangle([x - ww, yy, x + ww, yy + 1],
                    fill=shade(fol, rng.uniform(.82, 1.12)))
    if theme == "cherry":
        for _ in range(7):
            d.point((x + rng.randint(-7, 7), y - h + rng.randint(2, 13)),
                    fill=pal[7])


def house(d, x, y, wall=(206, 182, 146), roof=(128, 86, 58), w=12, h=9):
    d.rectangle([x, y - h, x + w, y], fill=wall)
    d.polygon([(x - 2, y - h), (x + w // 2, y - h - 5), (x + w + 2, y - h)],
              fill=roof)
    d.rectangle([x + w // 2 - 1, y - 5, x + w // 2 + 1, y], fill=(74, 54, 40))
    d.rectangle([x + 2, y - h + 2, x + 4, y - h + 4], fill=(250, 214, 130))
    d.rectangle([x + w - 4, y - h + 2, x + w - 2, y - h + 4],
                fill=(250, 214, 130))


def structure(d, rng, feat, x, y, theme, pal):
    if feat == "Mansion":
        house(d, x - 14, y, (112, 88, 74), (62, 50, 46), 30, 18)
        house(d, x - 5, y - 15, (126, 100, 82), (62, 50, 46), 13, 8)
    elif feat in ("Desert Temple", "Jungle Temple"):
        c = (222, 198, 142) if feat.startswith("Desert") else (122, 126, 110)
        for i in range(4):
            d.rectangle([x - 14 + i * 3, y - 4 - i * 4, x + 14 - i * 3,
                         y - i * 4], fill=shade(c, 1 - i * .06))
        d.rectangle([x - 2, y - 8, x + 2, y], fill=(52, 44, 38))
        d.rectangle([x - 17, y - 15, x - 13, y], fill=c)
        d.rectangle([x + 13, y - 15, x + 17, y], fill=c)
    elif feat == "Outpost":
        d.rectangle([x - 3, y - 20, x + 3, y], fill=(116, 92, 70))
        house(d, x - 8, y - 18, (150, 122, 92), (78, 60, 48), 17, 8)
    elif feat == "Igloo":
        d.pieslice([x - 11, y - 12, x + 11, y + 8], 180, 360,
                   fill=(238, 246, 250))
        d.rectangle([x - 2, y - 6, x + 2, y], fill=(90, 110, 128))
    elif feat == "Portal":
        c = (52, 46, 66)
        d.rectangle([x - 7, y - 18, x - 4, y], fill=c)
        d.rectangle([x + 5, y - 15, x + 8, y], fill=c)
        d.rectangle([x - 7, y - 18, x + 3, y - 15], fill=c)
        d.rectangle([x - 3, y - 14, x + 4, y - 1], fill=(128, 72, 190))
    elif feat == "Shipwreck":
        d.polygon([(x - 16, y - 3), (x + 15, y - 6), (x + 10, y + 2),
                   (x - 10, y + 2)], fill=(110, 82, 60))
        d.rectangle([x, y - 22, x + 1, y - 4], fill=(84, 64, 48))
        d.polygon([(x + 2, y - 21), (x + 12, y - 12), (x + 2, y - 10)],
                  fill=(226, 220, 204))
    elif feat in ("Ancient City", "Stronghold", "Trial Chambers",
                  "Ocean Monument"):
        c = (72, 88, 92) if feat == "Ocean Monument" else (66, 74, 88)
        for dx, h in ((-16, 12), (-6, 19), (5, 15), (13, 9)):
            d.rectangle([x + dx, y - h, x + dx + 7, y], fill=c)
            d.rectangle([x + dx + 2, y - h + 3, x + dx + 4, y - h + 5],
                        fill=pal[7])
    elif feat == "Village":
        house(d, x - 20, y + 2, w=11, h=8)
        house(d, x - 4, y, w=14, h=10)
        house(d, x + 13, y + 3, w=10, h=7)
    else:
        house(d, x - 7, y, w=14, h=10)


def render(entry):
    rng = random.Random(int(entry["seed"]) ^ 0x50C4)
    theme, pal = entry["theme"], PALETTES[entry["theme"]]
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    for y in range(H):
        d.line([(0, y), (W, y)], fill=mix(pal[0], pal[1], y / H))
    dark = theme in ("deep_dark", "cave", "pale_garden")
    sx, sy = rng.randint(18, 140), rng.randint(8, 20)
    d.rectangle([sx, sy, sx + 7, sy + 7],
                fill=(226, 232, 240) if dark else (255, 226, 150))
    if dark:
        for _ in range(45):
            d.point((rng.randrange(W), rng.randrange(42)),
                    fill=(190, 205, 225))
    else:
        for _ in range(6):  # blocky clouds
            cx, cy, cw = rng.randrange(W), rng.randint(5, 26), rng.randint(12, 30)
            d.rectangle([cx, cy, cx + cw, cy + 3], fill=(244, 248, 250))
            d.rectangle([cx + 4, cy - 2, cx + cw - 6, cy], fill=(244, 248, 250))
    far = ridge(rng, 46, 7, 8)
    d.polygon(far + [(W, H), (0, H)], fill=pal[2])
    if theme in ("snow", "mountains", "cherry"):
        for x, y in far:
            d.polygon([(x - 6, y + 5), (x, y - 2), (x + 6, y + 5)],
                      fill=(240, 246, 250))
    ground = ridge(rng, 64, 4, 8)
    d.polygon(ground + [(W, H), (0, H)], fill=pal[4])
    for x in range(W):  # lit top blocks + texture
        y = height_at(ground, x)
        d.line([(x, y), (x, y + 3)], fill=shade(pal[3], rng.uniform(.9, 1.1)))
        for _ in range(3):
            d.point((x, rng.randint(y + 4, H - 1)),
                    fill=shade(pal[4], rng.uniform(.7, 1.25)))
    if theme in ("ocean", "swamp", "mushroom") or "island" in \
            entry["highlights"].lower():
        wy = 78
        d.rectangle([0, wy, W, H], fill=(36, 108, 168))
        for _ in range(90):
            x, y = rng.randrange(W), rng.randint(wy, H - 1)
            d.line([(x, y), (x + rng.randint(2, 5), y)],
                   fill=(110, 190, 226))
    if theme in ("cave", "deep_dark"):
        cx = rng.randint(55, 105)
        d.pieslice([cx - 20, 48, cx + 20, 96], 180, 360, fill=(16, 20, 28))
        for _ in range(26):
            d.point((cx + rng.randint(-17, 17), rng.randint(58, 86)),
                    fill=pal[7])
    xs = sorted(rng.sample(range(4, W - 4), 15))
    for x in xs:
        if abs(x - 80) > 20:
            tree(d, rng, x, height_at(ground, x) + rng.randint(2, 8),
                 theme, pal, 1)
    feat = (entry["features"] or ["Village"])[0]
    fx = rng.randint(62, 98)
    structure(d, rng, feat, fx, height_at(ground, fx) + 9, theme, pal)
    for x in rng.sample(range(2, W - 2), 5):  # foreground framing
        if abs(x - fx) > 28:
            tree(d, rng, x, H - rng.randint(0, 5), theme, pal, 2)
    return img.resize((W * B, H * B), Image.NEAREST).filter(
        ImageFilter.GaussianBlur(.4))


def main():
    entries, _ = parse_seeds((ROOT / "SEEDS.md").read_text())
    out = ROOT / "ui" / "art" / "maps"
    out.mkdir(parents=True, exist_ok=True)
    keep = set()
    for e in entries:
        name = image_name(e["seed"])
        keep.add(name)
        render(e).save(out / name, quality=86)
    for old in out.glob("map-*.jpg"):
        if old.name not in keep:
            old.unlink()
    print("wrote %d map previews to %s" % (len(entries), out))


if __name__ == "__main__":
    main()
