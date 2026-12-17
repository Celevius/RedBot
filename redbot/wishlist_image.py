"""Draws the game wishlist as a release timeline (design B): one row per game, the next 12 months as columns,
and a dot for each date (beta, early access, release, DLC). Vague dates ("Q3 2027", "Summer") get a soft bar over
the months they could fall in; dates further out and "TBA" go into the "Later" column.

Discord can't draw this itself, so the bot renders a PNG and puts it into the wishlist message. The text under the
picture (wishlist.py) has the clickable names of who will buy what.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .wishdates import KIND_LABELS, MONTH_SHORT, Milestone, date_text, next_milestone

FONT_DIR = Path(__file__).parent / "assets" / "fonts"
SCALE = 2           # drawn at twice the size so it stays sharp on high-resolution screens
WIDTH = 600         # points
MONTHS_SHOWN = 12   # this month + 11, then "Later"
MAX_ROWS = 12       # more games are only in the list below the picture
ROW = 44
LABEL_W = 150

BG = (30, 31, 34)
GRID = (45, 47, 52)
TXT = (242, 243, 245)
MUTED = (148, 155, 164)
RED = (255, 75, 85)
GREEN = (61, 220, 132)
KIND_COLOURS = {"beta": (170, 110, 240), "early_access": (245, 150, 50), "release": GREEN, "dlc": (60, 160, 250)}


@dataclass
class TimelineRow:
    name: str
    milestones: list[Milestone]
    buyers: int


@lru_cache(maxsize=None)
def _font(size: float, weight: str = "Regular") -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / f"Inter-{weight}.otf"), int(size * SCALE))


def _months(today: date) -> list[date]:
    out, y, m = [], today.year, today.month
    for _ in range(MONTHS_SHOWN):
        out.append(date(y, m, 1))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def _dim(c: tuple[int, int, int], k: float) -> tuple[int, int, int]:
    return tuple(int(v * k) for v in c)


def render_wishlist_png(rows: list[TimelineRow], today: date) -> bytes:
    shown = rows[:MAX_ROWS]
    months = _months(today)
    grid_x = LABEL_W
    col_w = (WIDTH - grid_x - 12) / (MONTHS_SHOWN + 1)   # + the "Later" column
    later_x = grid_x + col_w * MONTHS_SHOWN
    top = 50
    height = top + ROW * max(len(shown), 1) + (22 if len(rows) > len(shown) else 0) + 34

    img = Image.new("RGB", (int(WIDTH * SCALE), int(height * SCALE)), BG)
    d = ImageDraw.Draw(img)

    def px(v: float) -> int:
        return int(round(v * SCALE))

    def text(x, y, s, f, fill=TXT, anchor="la"):
        d.text((px(x), px(y)), s, font=f, fill=fill, anchor=anchor)

    def tw(s, f) -> float:
        return d.textlength(s, font=f) / SCALE

    def x_of(day: date) -> float:
        """Position of a day on the month axis (may lie beyond the last month)."""
        i = (day.year - months[0].year) * 12 + day.month - months[0].month
        days = (date(day.year + (day.month == 12), day.month % 12 + 1, 1) - date(day.year, day.month, 1)).days
        return grid_x + col_w * (i + (day.day - 1) / days)

    text(14, 12, "Release timeline", _font(14, "Bold"))
    last = months[-1]
    text(WIDTH - 12, 14, f"{MONTH_SHORT[months[0].month - 1]} {months[0].year} – {MONTH_SHORT[last.month - 1]} "
         f"{last.year}", _font(10), MUTED, "ra")
    # Month axis; the year is written under January.
    for i, m in enumerate(months):
        x = grid_x + i * col_w
        label = MONTH_SHORT[m.month - 1] if m.month != 1 or i == 0 else f"Jan '{m.year % 100:02d}"
        bold = m.month == 1 and i != 0
        text(x + col_w / 2, top - 16, label, _font(9, "Bold" if bold else "SemiBold"),
             RED if i == 0 else (TXT if bold else MUTED), "ma")
        if i:
            d.line([(px(x), px(top)), (px(x), px(height - 34))], fill=GRID, width=1)
    d.line([(px(later_x), px(top)), (px(later_x), px(height - 34))], fill=GRID, width=1)
    text(later_x + col_w / 2, top - 16, "Later", _font(9, "SemiBold"), MUTED, "ma")
    today_x = x_of(today)
    d.line([(px(today_x), px(top - 2)), (px(today_x), px(height - 34))], fill=RED, width=2 * SCALE)

    if not shown:
        text(grid_x + 8, top + 14, "No games yet. Press \"Add a game\" below.", _font(11), MUTED)

    for r, row in enumerate(shown):
        y = top + r * ROW
        name_f = _font(11.5, "SemiBold")
        name = row.name
        if tw(name, name_f) > LABEL_W - 22:
            while name and tw(name + "…", name_f) > LABEL_W - 22:
                name = name[:-1]
            name = name.rstrip() + "…"
        text(14, y + 8, name, name_f)
        text(14, y + 24, f"{row.buyers} will buy" if row.buyers else "nobody yet", _font(9.5),
             GREEN if row.buyers else MUTED)
        mid = y + 16
        if next_milestone(row.milestones, today) is None and row.milestones:
            # Everything announced is out: a small "Out now" chip at the start.
            f = _font(9.5, "Bold")
            w = tw("Out now", f) + 12
            d.rounded_rectangle([px(grid_x + 4), px(mid - 8), px(grid_x + 4 + w), px(mid + 8)], radius=px(8),
                                fill=_dim(GREEN, .3))
            text(grid_x + 10, mid - 6, "Out now", f, GREEN)
            continue
        labels_right = grid_x  # labels never overlap: each one starts after the previous one
        later_items = []
        for m in row.milestones:
            colour = KIND_COLOURS[m.kind]
            s, e = m.start_date(), m.end_date()
            if s is None or e is None or s >= date(last.year + (last.month == 12), last.month % 12 + 1, 1):
                later_items.append(m)
                continue
            if e < months[0]:
                continue  # passed before this month
            x0, x1 = max(x_of(s), grid_x), min(x_of(e) + col_w / 31, later_x - 2)
            if m.precision != "day":
                d.rounded_rectangle([px(x0), px(mid - 8), px(max(x1, x0 + 16)), px(mid + 8)], radius=px(8),
                                    fill=_dim(colour, .35))
            cx = (x0 + x1) / 2 if m.precision != "day" else x_of(s)
            passed = e < today
            d.ellipse([px(cx - 6), px(mid - 6), px(cx + 6), px(mid + 6)],
                      fill=_dim(colour, .55) if passed else colour)
            label = date_text(m, short=True)
            f = _font(9.5, "SemiBold")
            lx = cx + 9
            if lx >= labels_right and lx + tw(label, f) < later_x - 2:
                text(lx, mid - 6, label, f, MUTED if passed else TXT)
                labels_right = lx + tw(label, f) + 4
            elif cx - 8 >= labels_right:
                # No room on the right: write it below the dot.
                text(cx, mid + 8, label, _font(8.5), MUTED, "ma")
        if later_items:
            m = later_items[0]
            colour = KIND_COLOURS[m.kind]
            label = "TBA" if m.start is None else str(m.start_date().year)
            f = _font(9, "Bold")
            x0, x1 = later_x + 3, later_x + col_w - 1
            d.rounded_rectangle([px(x0), px(mid - 9), px(x1), px(mid + 9)], radius=px(4), outline=colour,
                                width=max(1, int(1.5 * SCALE)))
            text((x0 + x1) / 2, mid - 6, label, f, colour, "ma")

    y = top + ROW * max(len(shown), 1)
    if len(rows) > len(shown):
        text(14, y + 4, f"+ {len(rows) - len(shown)} more in the list below", _font(10), MUTED)
        y += 22
    # Legend
    lx = 14
    for kind, colour in KIND_COLOURS.items():
        d.ellipse([px(lx), px(y + 12), px(lx + 9), px(y + 21)], fill=colour)
        text(lx + 13, y + 10, KIND_LABELS[kind], _font(10), MUTED)
        lx += 13 + tw(KIND_LABELS[kind], _font(10)) + 16
    d.rounded_rectangle([px(lx), px(y + 10), px(lx + 24), px(y + 23)], radius=px(6), fill=(64, 66, 72))
    text(lx + 30, y + 10, "= rough date", _font(10), MUTED)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
