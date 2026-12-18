"""The 69 easter eggs ("nice."), Dominik 2026-12-18, to match the Redemption guild's vibe.

Rules that keep it tasteful in shared channels:
- the only joke word is "nice." and a gold 69 medal, nothing cruder,
- nobody gets pinged for it (names are clickable but silent, like the rest of the recap),
- admins can switch all of it off with /redbot easter-eggs.

Where it shows:
- recap: a gold "Nice award" card under the poster (design C) when a member's time reads 69 h or 6 h 9 min, when a member crosses 69 h (or 690 h) in one game all time, or starts their 69th (690th) game
  session; the poster's PLAYED number turns gold when the server total reads 69 h.
- /stats: "(nice)" after any time that reads 69, and a member's collected awards.
- events calendar: 6 September (6.9.) is Nice Day, a gold tile.
- blackboard: a Steam price of exactly -69% or ending in 69 cents gets a "nice price" tag.

Exactly 69 is rare, so "reads 69" uses the rounded number the members actually see, and the all-time milestones
make sure every regular gets one eventually. Each award is given once per member and reason.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

import discord
from discord import ui

from .db import PlayEntry
from .stats import Stats, aggregate, fmt_duration, reads_69

SETTING = "easter_eggs"            # guild_settings column: NULL / 1 = on, 0 = off
GAME_HOURS = (69, 690)             # all-time hours in one game
SESSION_COUNTS = (69, 690)         # all-time detected game sessions
NICE_DAY = (9, 6)                  # (month, day): 6 September, written 6.9. in German
GOLD = (245, 196, 66)
COLOR_NICE = 0xF5C442


async def enabled(db, guild_id: int | None) -> bool:
    """Easter eggs are on unless an admin switched them off."""
    if guild_id is None:
        return False
    return await db.get_setting(guild_id, SETTING) != 0


nice_duration = reads_69  # '69 h' or '6 h 9 min', as the members see it


def is_nice_day(day: date) -> bool:
    return (day.month, day.day) == NICE_DAY


_CENTS_69 = re.compile(r"[.,]69(?!\d)")


def nice_price(discount: int, prices: list[str]) -> bool:
    """-69 % off, or a price like 6,69€ / £0.69."""
    return discount == 69 or any(_CENTS_69.search(p) for p in prices)


@dataclass
class Award:
    user_id: int
    key: str      # what it's for; the same member never gets the same key twice
    text: str     # Markdown after the member's name: "played exactly **69 h**."


def _hours(seconds: float) -> float:
    return seconds / 3600


def find_awards(entries: list[PlayEntry], stats: Stats, since: float, until: float, period: str,
                period_key: str, milestones: bool = True) -> list[Award]:
    """Awards for one recap period.

    entries: every detected play up to `until` (all time), needed for the milestones.
    stats: the period's numbers (aggregate over [since, until)).
    period: 'this month', 'in the last 7 days', ... for the text. period_key: makes the exact-time award unique per period.
    milestones: False for /stats, which only shows what's visible in its own numbers.
    """
    awards: list[Award] = []
    for p in stats.players:
        if nice_duration(p.seconds):
            awards.append(Award(p.user_id, f"time:{period_key}",
                                f"played exactly **{fmt_duration(p.seconds)}** {period}".rstrip() + "."))
    if not milestones:
        return awards
    before = aggregate(entries, 0, since)
    after = aggregate(entries, 0, until)
    old = {p.user_id: p for p in before.players}
    for p in after.players:
        prev = old.get(p.user_id)
        for game_key, seconds in sorted(p.per_game.items(), key=lambda kv: -kv[1]):
            was = prev.per_game.get(game_key, 0) if prev else 0
            for mark in GAME_HOURS:
                if _hours(was) < mark <= _hours(seconds):
                    awards.append(Award(p.user_id, f"game:{game_key}:{mark}",
                                        f"crossed **{mark} h** in {after.names[game_key]} (all time)."))
    counts_before: dict[int, int] = {}
    counts_after: dict[int, int] = {}
    for e in entries:
        if e.started_at < until:
            counts_after[e.user_id] = counts_after.get(e.user_id, 0) + 1
            if e.started_at < since:
                counts_before[e.user_id] = counts_before.get(e.user_id, 0) + 1
    for uid, n in counts_after.items():
        for mark in SESSION_COUNTS:
            if counts_before.get(uid, 0) < mark <= n:
                awards.append(Award(uid, f"sessions:{mark}", f"started their **{mark}th** game session."))
    return awards


# ---------------------------------------------------------------------------------------------- /nice
HALL_TOP = 10
HALL_MEDAL_FILE = "nice.png"


def render_hall_of_fame(rows: list[tuple[int, int, str, float]], viewer_id: int,
                        with_medal: bool) -> ui.LayoutView:
    """/nice: the server's Nice hall of fame (design A, Dominik 2026-12-18), shown only to whoever asked.
    rows: (user id, awards, latest award's text, when) from db.hall_of_fame, most awards first."""
    total = sum(r[1] for r in rows)
    card = ui.Container(accent_colour=COLOR_NICE)
    if total:
        head = (f"-# REDEMPTION · NICE HALL OF FAME\n## {total} nice award{'s' if total != 1 else ''} so far\n"
                "Exact 69s, 69 h in one game, 69th sessions.")
    else:
        head = ("-# REDEMPTION · NICE HALL OF FAME\n## No nice awards yet\n"
                "They come with the recap: exact 69s, 69 h in one game, 69th sessions.")
    card.add_item(ui.Section(ui.TextDisplay(head), accessory=ui.Thumbnail(f"attachment://{HALL_MEDAL_FILE}"))
                  if with_medal else ui.TextDisplay(head))
    marks = ["**1st**", "**2nd**", "**3rd**"]
    lines = []
    for i, (uid, count, latest, at) in enumerate(rows[:HALL_TOP]):
        mark = marks[i] if i < len(marks) else f"`{i + 1}.`"
        # The award texts end with "." and use Markdown bold; the latest line is small, so strip the bold.
        lines.append(f"{mark} <@{uid}> · **{count} award{'s' if count != 1 else ''}**\n"
                     f"-# latest: {latest.replace('**', '').rstrip('.')} · <t:{int(at)}:R>")
    if len(rows) > HALL_TOP:
        lines.append(f"-# … and {len(rows) - HALL_TOP} more members with awards")
    if lines:
        card.add_item(ui.TextDisplay("\n".join(lines)))
    mine = next((r[1] for r in rows if r[0] == viewer_id), 0)
    card.add_item(ui.TextDisplay(f"-# Your own: {mine} award{'s' if mine != 1 else ''} · nice."))
    view = ui.LayoutView(timeout=None)
    view.add_item(card)
    return view
