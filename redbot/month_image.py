"""Draws one month as a calendar grid for the "Plan an event" date picker (Dominik picked design C).

Discord has no date picker, so the picker message shows this picture above its menus: past days dimmed, today
outlined, the picked day filled red, and a dot under every day that already has an event.
"""

from __future__ import annotations

import calendar
import io
from datetime import date

from PIL import Image, ImageDraw

from .calendar_image import BG, GREEN, MUTED, RED, TILE, TXT, _font

SCALE = 2
WIDTH = 420
ROW = 44
MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December"]
WEEKDAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
PAST = (90, 94, 102)


def render_month_png(year: int, month: int, today: date, picked: date | None, busy: set[date],
                     zone: str = "", pickable: tuple[date, date] | None = None) -> bytes:
    """busy: days that already have an event (in the viewer's time zone). pickable: first and last day the Day
    menu offers right now (the half month); the other days are drawn without a tile."""
    weeks = calendar.Calendar().monthdatescalendar(year, month)
    height = 72 + len(weeks) * ROW
    im = Image.new("RGB", (WIDTH * SCALE, height * SCALE), BG)
    d = ImageDraw.Draw(im)

    def p(v: float) -> int:
        return int(v * SCALE)

    def text(x, y, s, font, fill=TXT, anchor="la"):
        d.text((p(x), p(y)), s, font=font, fill=fill, anchor=anchor)

    text(16, 14, f"{MONTH_NAMES[month - 1]} {year}", _font(17, "Bold"))
    text(WIDTH - 16, 18, "• = events planned" + (f" · {zone}" if zone else ""), _font(10), MUTED, "ra")
    cw = (WIDTH - 32) / 7
    for i, wd in enumerate(WEEKDAYS):
        text(16 + i * cw + cw / 2, 48, wd, _font(10.5, "SemiBold"), MUTED, "ma")
    rh = ROW
    for r, week in enumerate(weeks):
        for c, day in enumerate(week):
            if day.month != month:
                continue
            x, y = 16 + c * cw, 68 + r * rh
            box = [p(x + 3), p(y), p(x + cw - 3), p(y + rh - 4)]
            past = day < today
            offered = pickable is None or pickable[0] <= day <= pickable[1]
            if day == picked:
                d.rounded_rectangle(box, radius=p(6), fill=RED)
            elif day == today:
                d.rounded_rectangle(box, radius=p(6), fill=TILE, outline=RED, width=p(1.5))
            elif not past and offered:
                d.rounded_rectangle(box, radius=p(6), fill=TILE)
            colour = TXT if not past or day == picked else PAST
            text(x + cw / 2, y + 7, str(day.day), _font(13, "Bold" if day in (picked, today) else "Regular"),
                 colour, "ma")
            if day in busy:
                cx, cy = x + cw / 2, y + rh - 11
                d.ellipse([p(cx - 2.6), p(cy - 2.6), p(cx + 2.6), p(cy + 2.6)],
                          fill=TXT if day == picked else (PAST if past else GREEN))
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()
