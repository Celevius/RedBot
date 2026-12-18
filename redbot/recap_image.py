"""The recap poster (design B, Dominik 2026-12-18): one picture with the big numbers, a podium of the three most
played games with their artwork, the most active members and the new games.

    ┌──────────────────────────────────────────────┐
    │ REDEMPTION                                    │
    │ DECEMBER RECAP                                │
    │ 412 h      14        23        6              │
    │ PLAYED     MEMBERS   GAMES     EVENTS         │
    │            ┌──────┐                           │
    │ ┌──────┐   │ #1   │   ┌──────┐                │
    │ │ #2   │   │      │   │ #3   │                │
    │ └──────┘   └──────┘   └──────┘                │
    │ MOST ACTIVE ▇▇▇▇ 88 h   NEW THIS MONTH        │
    └──────────────────────────────────────────────┘

Game art comes in as the board's same-size banners (banner_image.py, 1200x480) and is cropped to the tiles.
"""

from __future__ import annotations

import io
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .recap import MAX_NEW_GAMES, Recap
from .stats import fmt_duration

W = 1200
PAD = 48
FONT_DIR = Path(__file__).parent / "assets" / "fonts"
BG = (24, 25, 28)
TILE = (43, 45, 49)
TXT = (242, 243, 245)
MUTED = (148, 155, 164)
RED = (255, 75, 85)
GREEN = (61, 220, 132)
GREEN_DARK = (36, 128, 70)
TRACK = (78, 80, 88)
GOLD = (245, 196, 66)  # the 69 easter egg (nice.py)


@lru_cache(maxsize=None)
def _font(size: int, weight: str = "Regular") -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / f"Inter-{weight}.otf"), size)


def _fit(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, width: float) -> str:
    if draw.textlength(text, font=font) <= width:
        return text
    while len(text) > 1 and draw.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _cover(img: Image.Image, w: int, h: int) -> Image.Image:
    scale = max(w / img.width, h / img.height)
    resized = img.resize((max(w, round(img.width * scale)), max(h, round(img.height * scale))), Image.LANCZOS)
    left, top = (resized.width - w) // 2, (resized.height - h) // 2
    return resized.crop((left, top, left + w, top + h))


def _art(png: bytes | None, w: int, h: int, name: str) -> Image.Image:
    if png:
        try:
            return _cover(Image.open(io.BytesIO(png)).convert("RGB"), w, h)
        except Exception:  # unreadable picture: plain tile below
            pass
    tile = Image.new("RGB", (w, h), (55, 58, 64))
    d = ImageDraw.Draw(tile)
    d.text((w // 2, h // 2), _fit(d, name, _font(30, "Bold"), w - 30), font=_font(30, "Bold"), fill=TXT, anchor="mm")
    return tile


def render_recap_png(recap: Recap, names: dict[int, str], art: dict[str, bytes | None]) -> bytes:
    """The poster as PNG bytes. names: user id -> display name, art: game key -> banner PNG (top 3 games)."""
    s = recap.stats
    has_games = bool(s.games)
    height = 1080 if has_games else 420
    img = Image.new("RGB", (W, height), BG)
    d = ImageDraw.Draw(img)

    # Title and big numbers
    d.text((PAD, 40), "REDEMPTION", font=_font(26, "Bold"), fill=RED)
    d.text((PAD, 74), _fit(d, recap.title.upper(), _font(66, "Bold"), W - 2 * PAD), font=_font(66, "Bold"), fill=TXT)
    numbers = [(fmt_duration(s.total_seconds), "played"), (str(len(s.players)), "members" if len(s.players) != 1 else "member"),
               (str(len(s.games)), "games" if len(s.games) != 1 else "game"),
               (str(recap.events), "events" if recap.events != 1 else "event")]
    col = (W - 2 * PAD) / 4
    for i, (value, label) in enumerate(numbers):
        x = PAD + i * col
        nice = i == 0 and recap.nice_total  # the server played 69 h: gold, and the label says so
        d.text((x, 176), _fit(d, value, _font(54, "Bold"), col - 16), font=_font(54, "Bold"),
               fill=GOLD if nice else RED if i == 0 else TXT)
        d.text((x, 244), "PLAYED · NICE." if nice else label.upper(), font=_font(22, "SemiBold"),
               fill=GOLD if nice else MUTED)

    if not has_games:
        d.text((PAD, 320), "Nothing recorded for this period.", font=_font(30, "SemiBold"), fill=TXT)
        d.text((PAD, 362), "Play time comes from the games Discord detects.", font=_font(24), fill=MUTED)
        return _png(img)

    # Podium: #2 left, #1 middle (tallest), #3 right. Fewer than 3 games: only those, centred.
    gap, tile_w, label_h, base = 24, 352, 84, 724
    art_heights = {1: 300, 2: 236, 3: 196}
    top = s.games[:3]
    order = [r for r in (2, 1, 3) if r <= len(top)]
    start = (W - (len(order) * tile_w + (len(order) - 1) * gap)) / 2
    for slot, rank in enumerate(order):
        g = top[rank - 1]
        x = round(start + slot * (tile_w + gap))
        ah = art_heights[rank]
        y = base - label_h - ah
        img.paste(_art(art.get(g.game_key), tile_w, ah, g.game_name), (x, y))
        d.rectangle((x, base - label_h, x + tile_w, base), fill=TILE)
        if rank == 1:
            d.rectangle((x, base - label_h, x + tile_w, base - label_h + 4), fill=RED)
        d.text((x + 18, base - label_h + 14), _fit(d, f"#{rank} {g.game_name}", _font(28, "Bold"), tile_w - 36),
               font=_font(28, "Bold"), fill=TXT)
        players = len(g.players)
        d.text((x + 18, base - label_h + 50), f"{fmt_duration(g.seconds)} · {players} player{'s' if players != 1 else ''}",
               font=_font(22), fill=MUTED)

    # Most active (left) and new games, or the next games when nothing is new (right)
    y0 = base + 40
    left_w = (W - 2 * PAD) * 0.5
    d.text((PAD, y0), "MOST ACTIVE", font=_font(22, "Bold"), fill=MUTED)
    best = s.players[0].seconds if s.players else 1
    y = y0 + 40
    for p in s.players[:5]:
        name = names.get(p.user_id, "Someone")
        d.text((PAD, y), _fit(d, name, _font(26, "SemiBold"), 180), font=_font(26, "SemiBold"), fill=TXT)
        bx, bw = PAD + 196, left_w - 196 - 110
        d.rounded_rectangle((bx, y + 9, bx + bw, y + 25), radius=8, fill=TRACK)
        d.rounded_rectangle((bx, y + 9, bx + max(16, bw * p.seconds / best), y + 25), radius=8, fill=GREEN)
        d.text((bx + bw + 16, y), fmt_duration(p.seconds), font=_font(24), fill=MUTED)
        y += 46

    rx = PAD + left_w + 40
    rw = W - PAD - rx
    y = y0 + 40
    if recap.new_games:
        d.text((rx, y0), f"NEW THIS {recap.period_word.upper()}", font=_font(22, "Bold"), fill=MUTED)
        for n in recap.new_games[:MAX_NEW_GAMES]:
            label = _fit(d, f"NEW  {n.game_name}", _font(24, "Bold"), rw - 30)
            tw = d.textlength(label, font=_font(24, "Bold"))
            d.rounded_rectangle((rx, y, rx + tw + 30, y + 40), radius=20, fill=GREEN_DARK)
            d.text((rx + 15, y + 6), label, font=_font(24, "Bold"), fill=TXT)
            who = names.get(n.first_user)
            sub = f"{n.players} player{'s' if n.players != 1 else ''} · first played by {who}" if who else \
                f"{n.players} player{'s' if n.players != 1 else ''}"
            d.text((rx, y + 48), _fit(d, sub, _font(22), rw), font=_font(22), fill=MUTED)
            y += 92
    elif len(s.games) > 3:
        d.text((rx, y0), "ALSO PLAYED", font=_font(22, "Bold"), fill=MUTED)
        for i, g in enumerate(s.games[3:7], 4):
            d.text((rx, y), _fit(d, f"#{i} {g.game_name}", _font(26, "SemiBold"), rw - 110), font=_font(26, "SemiBold"),
                   fill=TXT)
            d.text((W - PAD, y), fmt_duration(g.seconds), font=_font(24), fill=MUTED, anchor="ra")
            y += 46
    return _png(img)


def _png(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()
