"""RedBot Discord profile banner options.

Renders each option at 1500x600 (5:2, high-res) and 600x240 (Discord minimum),
plus a mock of the Discord profile popout showing where the avatar overlaps.
Run: python3 banner.py [outdir]
"""
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent
ICON = Path(__file__).parent.parent / "icon" / "redbot-icon-bot-1024.png"
W, H = 1500, 600
F = "/usr/share/fonts/opentype/inter/"
RED, RED_D, RED_DD = (255, 75, 85), (184, 16, 28), (155, 15, 26)
GREEN = (61, 220, 132)
BG1, BG2 = (43, 45, 56), (20, 21, 27)
WHITE = (255, 255, 255)


def font(name, size):
    return ImageFont.truetype(F + name, size)


def radial_bg(w, h, c1, c2, cx=0.5, cy=0.5):
    # computed small and upscaled (smooth anyway)
    sw, sh = w // 6, h // 6
    img = Image.new("RGB", (sw, sh))
    px = img.load()
    rmax = math.hypot(max(cx, 1 - cx) * sw, max(cy, 1 - cy) * sh)
    for y in range(sh):
        for x in range(sw):
            t = min(1, math.hypot(x - cx * sw, y - cy * sh) / rmax)
            px[x, y] = tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))
    return img.resize((w, h), Image.BICUBIC)


def glow(base, draw_fn, radius=30, strength=1.0):
    layer = Image.new("RGBA", (base.width // 4, base.height // 4), (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(layer), 0.25)
    layer = layer.filter(ImageFilter.GaussianBlur(radius / 4)).resize(base.size, Image.BICUBIC)
    if strength != 1.0:
        a = layer.getchannel("A").point(lambda v: min(255, int(v * strength)))
        layer.putalpha(a)
    base.alpha_composite(layer)


def plus(d, cx, cy, size, fill, s=1.0):
    t = size * 0.32
    d.rounded_rectangle([(cx - size / 2) * s, (cy - t / 2) * s, (cx + size / 2) * s, (cy + t / 2) * s], radius=t * 0.33 * s, fill=fill)
    d.rounded_rectangle([(cx - t / 2) * s, (cy - size / 2) * s, (cx + t / 2) * s, (cy + size / 2) * s], radius=t * 0.33 * s, fill=fill)


def dot(d, cx, cy, r, fill, s=1.0):
    d.ellipse([(cx - r) * s, (cy - r) * s, (cx + r) * s, (cy + r) * s], fill=fill)


def wordmark(img, x, y, size, tagline=None, tag_size=None, red_color=RED, align="left"):
    d = ImageDraw.Draw(img)
    f = font("InterDisplay-Black.otf", size)
    red_w = d.textlength("Red", font=f)
    bot_w = d.textlength("Bot", font=f)
    total = red_w + bot_w
    if align == "right":
        x = x - total
    d.text((x, y), "Red", font=f, fill=red_color)
    d.text((x + red_w, y), "Bot", font=f, fill=WHITE)
    if tagline:
        tf = font("Inter-SemiBold.otf", tag_size or size // 4)
        tw = d.textlength(tagline, font=tf)
        tx = x + total - tw if align == "right" else x
        d.text((tx, y + size * 1.12), tagline, font=tf, fill=(200, 202, 212))
    return x, total


# ---------------------------------------------------------------- Option A
def option_a():
    """Arcade grid: dark sky, red neon perspective floor, wordmark right."""
    img = radial_bg(W, H, (52, 30, 40), BG2, cx=0.62, cy=0.95).convert("RGBA")
    d = ImageDraw.Draw(img)
    horizon = 330
    vx = W * 0.62
    # horizon glow
    glow(img, lambda g, s: g.rectangle([0, (horizon - 18) * s, W * s, (horizon + 18) * s], fill=RED + (200,)), radius=60)

    def grid(g, s):
        for i in range(-30, 31):
            x_bottom = vx + i * 120
            g.line([(vx + i * 8) * s, horizon * s, x_bottom * s, H * s], fill=RED + (150,), width=max(1, int(3 * s)))
        for k in range(1, 14):
            t = (k / 13) ** 2.2
            y = horizon + (H - horizon) * t
            g.line([0, y * s, W * s, y * s], fill=RED + (int(70 + 110 * t),), width=max(1, int((1 + 3 * t) * s)))

    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    grid(ImageDraw.Draw(layer), 1)
    img.alpha_composite(layer)
    glow(img, grid, radius=16, strength=0.9)
    # fade floor to the left so the avatar area stays calm
    fade = Image.new("L", (W, H), 0)
    fp = ImageDraw.Draw(fade)
    for x in range(0, 700, 4):
        fp.rectangle([x, 0, x + 4, H], fill=int(150 * (1 - x / 700)))
    shade = Image.new("RGBA", (W, H), BG2 + (255,))
    shade.putalpha(fade)
    img.alpha_composite(shade)
    # stars
    import random
    rnd = random.Random(7)
    for _ in range(70):
        x, y = rnd.randint(0, W), rnd.randint(10, horizon - 30)
        r = rnd.choice([1.5, 2, 2.5, 3])
        dot(d, x, y, r, (255, 255, 255, rnd.randint(60, 170)))
    # green "antenna" sun
    glow(img, lambda g, s: dot(g, 1180, 150, 55, GREEN + (255,), s), radius=70, strength=0.8)
    dot(d, 1180, 150, 30, GREEN)
    wordmark(img, 1430, 175, 150, "Who's playing? Jump in.", 42, align="right")
    return img.convert("RGB")


# ---------------------------------------------------------------- Option B
def option_b():
    """Bold red: icon-red gradient, white wordmark, pattern of the face symbols."""
    img = Image.new("RGBA", (W, H))
    d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / H
        c = tuple(int(RED[i] + (RED_D[i] - RED[i]) * t) for i in range(3))
        d.line([0, y, W, y], fill=c)
    # tiled plus/circle pattern, very subtle
    pat = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    pd = ImageDraw.Draw(pat)
    step = 110
    for row, y in enumerate(range(-20, H + step, step)):
        for col, x in enumerate(range(-40 + (row % 2) * step // 2, W + step, step)):
            if (row + col) % 2:
                plus(pd, x, y, 38, (255, 255, 255, 26))
            else:
                dot(pd, x, y, 16, (255, 255, 255, 26))
    img.alpha_composite(pat)
    # dark visor band, like the robot's face plate
    band = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bd = ImageDraw.Draw(band)
    bd.rounded_rectangle([540, 150, 1440, 450], radius=150, fill=(26, 10, 14, 255))
    shadow = band.filter(ImageFilter.GaussianBlur(20))
    sa = shadow.getchannel("A").point(lambda v: int(v * 0.5))
    shadow.putalpha(sa)
    img.alpha_composite(shadow, (0, 14))
    img.alpha_composite(band)
    d = ImageDraw.Draw(img)
    plus(d, 670, 300, 92, WHITE)
    wordmark(img, 775, 205, 150, None, red_color=RED)
    tf = font("Inter-SemiBold.otf", 38)
    d.text((783, 380), "See who's playing. Find your squad.", font=tf, fill=(220, 200, 205))
    # green antenna dot top
    dot(d, 1250, 95, 26, GREEN)
    d.rounded_rectangle([1242, 120, 1258, 150], radius=8, fill=RED_DD)
    return img.convert("RGB")


# ---------------------------------------------------------------- Option C
def option_c():
    """Minimal dark: icon background, dot grid, big soft controller symbols."""
    img = radial_bg(W, H, BG1, BG2, cx=0.7, cy=0.4).convert("RGBA")
    d = ImageDraw.Draw(img)
    for y in range(30, H, 40):
        for x in range(30, W, 40):
            if not (440 < x < 1050 and 130 < y < 400):
                dot(d, x, y, 2.2, (255, 255, 255, 22))
    # big symbols on the right, red plus + white circle (from the face)
    glow(img, lambda g, s: plus(g, 1150, 300, 260, RED + (255,), s), radius=80, strength=0.55)
    plus(d, 1150, 300, 260, RED)
    d.ellipse([1290, 220, 1450, 380], outline=WHITE, width=30)
    dot(d, 1370, 120, 20, GREEN)
    # wordmark on the upper left-middle, away from the avatar corner
    wordmark(img, 470, 150, 132, None)
    f2 = font("Inter-SemiBold.otf", 36)
    d.text((476, 305), "Games  ·  Squads  ·  Sessions", font=f2, fill=(160, 163, 176))
    d.rounded_rectangle([476, 372, 556, 380], radius=4, fill=RED)
    return img.convert("RGB")


# ---------------------------------------------------------------- preview
def profile_preview(banner, label):
    """Mock of a Discord profile popout (dark theme) to show the avatar overlap."""
    s = 3  # render scale
    cw = 340 * s
    bh = cw * 2 // 5
    card = Image.new("RGBA", (cw, bh + 210 * s), (35, 36, 40, 255))
    card.alpha_composite(banner.resize((cw, bh), Image.LANCZOS).convert("RGBA"))
    d = ImageDraw.Draw(card)
    av = 80 * s
    ax, ay = 16 * s, bh - av // 2
    ring = 6 * s
    d.ellipse([ax - ring, ay - ring, ax + av + ring, ay + av + ring], fill=(35, 36, 40))
    icon = Image.open(ICON).convert("RGBA").resize((av, av), Image.LANCZOS)
    m = Image.new("L", (av, av), 0)
    ImageDraw.Draw(m).ellipse([0, 0, av, av], fill=255)
    card.paste(icon, (ax, ay), m)
    # status dot
    dot(d, ax + av - 10 * s, ay + av - 10 * s, 11 * s, (35, 36, 40))
    dot(d, ax + av - 10 * s, ay + av - 10 * s, 7 * s, (35, 165, 90))
    y = bh + 50 * s
    d.text((16 * s, y), "RedBot", font=font("Inter-Bold.otf", 20 * s), fill=WHITE)
    tw = d.textlength("RedBot", font=font("Inter-Bold.otf", 20 * s))
    d.rounded_rectangle([16 * s + tw + 8 * s, y + 4 * s, 16 * s + tw + 48 * s, y + 22 * s], radius=4 * s, fill=(88, 101, 242))
    d.text((16 * s + tw + 13 * s, y + 5 * s), "APP", font=font("Inter-Bold.otf", 12 * s), fill=WHITE)
    d.text((16 * s, y + 30 * s), "redbot#0000", font=font("Inter-Medium.otf", 14 * s), fill=(181, 186, 193))
    d.rounded_rectangle([12 * s, y + 62 * s, cw - 12 * s, y + 140 * s], radius=8 * s, fill=(43, 45, 49))
    d.text((24 * s, y + 72 * s), "ABOUT ME", font=font("Inter-Bold.otf", 12 * s), fill=(181, 186, 193))
    d.text((24 * s, y + 92 * s), "Shows who plays what on Redemption.", font=font("Inter-Medium.otf", 13 * s), fill=(219, 222, 225))
    out = Image.new("RGB", (cw + 40 * s, card.height + 80 * s), (17, 18, 20))
    out.paste(card.convert("RGB"), (20 * s, 60 * s))
    ImageDraw.Draw(out).text((20 * s, 18 * s), label, font=font("Inter-Bold.otf", 18 * s), fill=WHITE)
    return out


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    opts = {"A-arcade-grid": option_a, "B-bold-red": option_b, "C-minimal-dark": option_c}
    previews = []
    for name, fn in opts.items():
        big = fn()
        big.save(OUT / f"option-{name}-1500x600.png")
        big.resize((600, 240), Image.LANCZOS).save(OUT / f"option-{name}-600x240.png")
        previews.append(profile_preview(big, "Option " + name.replace("-", " ", 1).replace("-", " ").title()))
    gap = 30
    sheet = Image.new("RGB", (sum(p.width for p in previews) + gap * 2, max(p.height for p in previews)), (17, 18, 20))
    x = 0
    for p in previews:
        sheet.paste(p, (x, 0))
        x += p.width + gap
    sheet.save(OUT / "profile-preview-all.png")
    print("done")
