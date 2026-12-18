"""Draws the session calendar as a picture (design B, "two-week tiles"): the current and the next week as day
tiles, each listing its sessions as coloured chips with time, game and how many are going.

Discord can't show a real calendar grid, so the bot renders this PNG and puts it into the calendar message.
Names can't be clickable inside a picture; the "Who's coming" list under it (planner.py) has the clickable names.
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

from .timeparse import zone_label

FONT_DIR = Path(__file__).parent / "assets" / "fonts"
SCALE = 2            # drawn at twice the size so it stays sharp on high-resolution screens
WIDTH = 560          # in points; Discord shows images up to about this wide
MAX_CHIPS = 3        # per day; more are summed up as "+N more"

BG = (30, 31, 34)
TILE = (43, 45, 49)
TILE_PAST = (24, 25, 28)
TXT = (242, 243, 245)
MUTED = (148, 155, 164)
RED = (255, 75, 85)
GREEN = (61, 220, 132)
FULL_TXT = (255, 190, 190)
GOLD = (245, 196, 66)  # Nice Day, 6 September (the 69 easter eggs, nice.py)
# Colours for games, picked by a hash of the game so a game always keeps its colour.
PALETTE = [(0, 140, 255), (205, 140, 60), (240, 180, 40), (90, 180, 80), (230, 90, 50), (60, 170, 200),
           (170, 90, 200), (220, 80, 140), (120, 130, 240), (60, 190, 150), (200, 200, 70), (160, 110, 80)]
WEEKDAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


@dataclass
class CalendarEntry:
    starts_at: float
    ends_at: float
    game_key: str
    game_name: str
    going: int
    slots: int | None


@lru_cache(maxsize=None)
def _font(size: float, weight: str = "Regular") -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / f"Inter-{weight}.otf"), int(size * SCALE))


def game_colour(game_key: str) -> tuple[int, int, int]:
    return PALETTE[int(hashlib.md5(game_key.encode()).hexdigest(), 16) % len(PALETTE)]


def _mix(a, b, k):
    return tuple(int(a[i] * (1 - k) + b[i] * k) for i in range(3))


def first_day(now: datetime) -> date:
    """Monday of the current week."""
    return (now - timedelta(days=now.weekday())).date()


def render_calendar_png(entries: list[CalendarEntry], now_ts: float, tz: ZoneInfo, nice: bool = False) -> bytes:
    """nice: the 69 easter eggs are on, so 6 September (6.9.) is drawn as a gold "Nice Day" tile."""
    now = datetime.fromtimestamp(now_ts, tz)
    today = now.date()
    start = first_day(now)
    days = [start + timedelta(days=i) for i in range(14)]
    by_day: dict[date, list[CalendarEntry]] = {d: [] for d in days}
    for e in sorted(entries, key=lambda e: e.starts_at):
        d = datetime.fromtimestamp(e.starts_at, tz).date()
        if d in by_day:
            by_day[d].append(e)

    pad, gap, head = 16, 6, 30
    cw = (WIDTH - 2 * pad - 6 * gap) / 7
    chip_h, chip_gap = 44, 4

    def row_height(week: int) -> float:
        most = max(min(len(by_day[d]), MAX_CHIPS) + (1 if len(by_day[d]) > MAX_CHIPS else 0)
                   for d in days[week * 7:week * 7 + 7])
        return max(head + 2 * (chip_h + chip_gap) + 6, head + most * (chip_h + chip_gap) + 6)

    rows = [row_height(0), row_height(1)]
    height = 44 + rows[0] + gap + 6 + rows[1] + 26
    img = Image.new("RGB", (int(WIDTH * SCALE), int(height * SCALE)), BG)
    d = ImageDraw.Draw(img)

    def box(x0, y0, x1, y1, r, **kw):
        if "width" in kw:
            kw["width"] = int(kw["width"] * SCALE)
        d.rounded_rectangle([int(x0 * SCALE), int(y0 * SCALE), int(x1 * SCALE), int(y1 * SCALE)],
                            radius=int(r * SCALE), **kw)

    def text(x, y, s, font, fill=TXT, anchor="la"):
        d.text((x * SCALE, y * SCALE), s, font=font, fill=fill, anchor=anchor)

    def fit(s, font, w):
        if d.textlength(s, font=font) / SCALE <= w:
            return s
        while s and d.textlength(s + "…", font=font) / SCALE > w:
            s = s[:-1]
        return s + "…"

    end = days[-1]
    text(pad, 14, "This week & next", _font(15, "Bold"))
    # One picture for everyone, so it states its time zone. The text list below it shows each member's own time.
    text(WIDTH - pad, 16, f"{MONTHS[start.month - 1]} {start.day} – {MONTHS[end.month - 1]} {end.day}"
         f" · {zone_label(tz, now)}",
         _font(11), MUTED, "ra")

    y = 44
    for week in range(2):
        for i in range(7):
            day = days[week * 7 + i]
            x = pad + i * (cw + gap)
            past, is_today = day < today, day == today
            nice_day = nice and (day.month, day.day) == (9, 6)
            box(x, y, x + cw, y + rows[week], 8, fill=TILE_PAST if past else TILE,
                outline=RED if is_today else (GOLD if nice_day else None), width=2)
            text(x + 8, y + 7, WEEKDAYS[i], _font(9, "SemiBold"), RED if is_today else MUTED)
            text(x + cw - 8, y + 5, str(day.day), _font(14, "Bold"),
                 RED if is_today else (GOLD if nice_day else MUTED if past else TXT), "ra")
            if nice_day:
                text(x + 8, y + 18, "nice.", _font(8, "Bold"), GOLD)
            cy = y + head
            todays = by_day[day]
            for e in todays[:MAX_CHIPS]:
                colour = game_colour(e.game_key)
                running = e.starts_at <= now_ts < e.ends_at
                over = e.ends_at <= now_ts
                fill = _mix(TILE, colour, 0.18 if over else 0.35)
                box(x + 4, cy, x + cw - 4, cy + chip_h, 6, fill=fill,
                    outline=GREEN if running else None, width=1.5)
                d.rectangle([int((x + 4) * SCALE), int((cy + 4) * SCALE), int((x + 7) * SCALE),
                             int((cy + chip_h - 4) * SCALE)], fill=colour)
                when = "NOW" if running else datetime.fromtimestamp(e.starts_at, tz).strftime("%H:%M")
                text(x + 11, cy + 5, when, _font(10, "Bold"), GREEN if running else TXT)
                text(x + 11, cy + 18, fit(e.game_name, _font(9), cw - 18), _font(9), (230, 232, 236))
                full = bool(e.slots) and e.going >= e.slots
                count = f"FULL {e.going}/{e.slots}" if full else (
                    f"{e.going}/{e.slots} going" if e.slots else f"{e.going} going")
                text(x + 11, cy + 30, fit(count, _font(8, "SemiBold"), cw - 18), _font(8, "SemiBold"),
                     FULL_TXT if full else GREEN)
                cy += chip_h + chip_gap
            if len(todays) > MAX_CHIPS:
                text(x + cw / 2, cy + 6, f"+{len(todays) - MAX_CHIPS} more", _font(9, "SemiBold"), MUTED, "ma")
        y += rows[week] + gap + 6

    text(WIDTH - pad, height - 10, f"Times in {zone_label(tz, now)}. Your own time: see the list below.",
         _font(10), MUTED, "rs")
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()
