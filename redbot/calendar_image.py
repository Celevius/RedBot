"""Draws the session calendar as a picture (design A of the 2026-12 PC redesign, "day list"): this week and next,
one full-width row per day, each session as a coloured one-line chip with time, the whole game name and how many
are going.

Discord shows the picture at most about 565 px wide on PC, so the earlier seven tiles per row were about 75 px each
and cut every game name. One row per day gives each event the full width and room for bigger text.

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
WIDTH = 560          # in points; Discord on PC shows the picture about 565 px wide, never wider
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
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December"]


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

    pad, row_gap, label_w = 14, 5, 118
    chip_h, chip_gap, empty_h, week_head = 46, 4, 32, 18

    def shown(day: date) -> int:
        """Chip slots of a day: up to MAX_CHIPS events plus one "+N more" line."""
        n = len(by_day[day])
        return min(n, MAX_CHIPS) + (1 if n > MAX_CHIPS else 0)

    def row_height(day: date) -> float:
        n = shown(day)
        return empty_h if n == 0 else n * chip_h + (n - 1) * chip_gap + 10

    rows = [row_height(day) for day in days]

    def section(i: int) -> str | None:
        """The small heading above day i: "NEXT WEEK" and/or the new month's name where the month changes (the
        rows show only the day number, the month is the title)."""
        parts = (["NEXT WEEK"] if i == 7 else []) + (
            [MONTH_NAMES[days[i].month - 1].upper()] if i and days[i].month != days[i - 1].month else [])
        return " · ".join(parts) or None

    heads = sum(1 for i in range(14) if section(i))
    height = 46 + sum(rows) + row_gap * 14 + week_head * heads + 28
    img = Image.new("RGB", (int(WIDTH * SCALE), int(height * SCALE)), BG)
    d = ImageDraw.Draw(img)

    def box(x0, y0, x1, y1, r, **kw):
        if "width" in kw:
            kw["width"] = int(kw["width"] * SCALE)
        d.rounded_rectangle([int(x0 * SCALE), int(y0 * SCALE), int(x1 * SCALE), int(y1 * SCALE)],
                            radius=int(r * SCALE), **kw)

    def text(x, y, s, font, fill=TXT, anchor="la"):
        d.text((x * SCALE, y * SCALE), s, font=font, fill=fill, anchor=anchor)

    def width_of(s, font):
        return d.textlength(s, font=font) / SCALE

    def fit(s, font, w):
        if width_of(s, font) <= w:
            return s
        while s and width_of(s + "…", font) > w:
            s = s[:-1]
        return s + "…"

    end = days[-1]
    # The month is the title; the rows show only the day number. Two months when the two weeks cross into the next.
    title = f"{MONTH_NAMES[start.month - 1]} {start.year}"
    if (end.year, end.month) != (start.year, start.month):
        title = (f"{MONTH_NAMES[start.month - 1]} – {MONTH_NAMES[end.month - 1]} {end.year}" if end.year == start.year
                 else f"{title} – {MONTH_NAMES[end.month - 1]} {end.year}")
    text(pad, 15, title, _font(18, "Bold"))
    # One picture for everyone, so it states its time zone. The text list below it shows each member's own time.
    text(WIDTH - pad, 19, f"This week & next · {zone_label(tz, now)}", _font(12), MUTED, "ra")

    time_font, game_font, count_font = _font(15, "Bold"), _font(15), _font(13, "SemiBold")
    chip_x0, chip_x1 = pad + label_w, WIDTH - pad - 5
    time_w = width_of("00:00", time_font) + 14
    y = 46
    for i, day in enumerate(days):
        if heading := section(i):
            text(pad, y + 2, heading, _font(12, "Bold"), MUTED)
            y += week_head
        h = rows[i]
        past, is_today = day < today, day == today
        nice_day = nice and (day.month, day.day) == (9, 6)
        todays = by_day[day]
        box(pad, y, WIDTH - pad, y + h, 8, fill=TILE_PAST if past else TILE,
            outline=RED if is_today else (GOLD if nice_day else None), width=2)
        label_y = y + 16 if todays else y + h / 2
        text(pad + 12, label_y, WEEKDAYS[day.weekday()], _font(14, "Bold"),
             RED if is_today else (GOLD if nice_day else MUTED if past else TXT), "lm")
        text(pad + 60, label_y, str(day.day), _font(14, "Bold"),
             RED if is_today else (GOLD if nice_day else MUTED), "lm")
        if is_today or nice_day:
            tag = "TODAY" if is_today else "nice."
            tag_y = y + 36 if todays else label_y
            text(pad + 12 if todays else pad + 104, tag_y, tag, _font(11, "Bold"), RED if is_today else GOLD, "lm")
        cy = y + 5
        for e in todays[:MAX_CHIPS]:
            colour = game_colour(e.game_key)
            running = e.starts_at <= now_ts < e.ends_at
            over = e.ends_at <= now_ts
            box(chip_x0, cy, chip_x1, cy + chip_h, 7, fill=_mix(TILE, colour, 0.18 if over else 0.35),
                outline=GREEN if running else None, width=1.5)
            d.rectangle([int((chip_x0 + 4) * SCALE), int((cy + 5) * SCALE), int((chip_x0 + 8) * SCALE),
                         int((cy + chip_h - 5) * SCALE)], fill=colour)
            mid = cy + chip_h / 2
            when = "NOW" if running else datetime.fromtimestamp(e.starts_at, tz).strftime("%H:%M")
            text(chip_x0 + 16, mid, when, time_font, GREEN if running else TXT, "lm")
            full = bool(e.slots) and e.going >= e.slots
            count = f"FULL {e.going}/{e.slots}" if full else (
                f"{e.going}/{e.slots} going" if e.slots else f"{e.going} going")
            text(chip_x1 - 12, mid, count, count_font, FULL_TXT if full else GREEN, "rm")
            name_x = chip_x0 + 16 + time_w
            text(name_x, mid, fit(e.game_name, game_font, chip_x1 - 24 - width_of(count, count_font) - name_x),
                 game_font, (230, 232, 236), "lm")
            cy += chip_h + chip_gap
        if len(todays) > MAX_CHIPS:
            text(chip_x0 + (chip_x1 - chip_x0) / 2, cy + chip_h / 2, f"+{len(todays) - MAX_CHIPS} more",
                 _font(13, "SemiBold"), MUTED, "mm")
        y += h + row_gap

    text(WIDTH - pad, height - 10, f"Times in {zone_label(tz, now)}. Your own time: see the list below.",
         _font(11), MUTED, "rs")
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()
