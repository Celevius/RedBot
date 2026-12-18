"""The activity recap: a post about what the server played, on a schedule admins pick (/redbot recap).

Admins set four things per server:
- how often it's posted: every week, every 2 weeks or every month, on a weekday / day of the month, at a time,
- how far back it looks: a number of days, or (default) everything since the previous recap,
- how long the post stays up: deleted after some minutes/hours/days, or kept.

This module holds the schedule maths, the settings, the recap's numbers and the message. The picture is drawn by
recap_image.py, the posting and deleting is done by cogs/recap.py.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import discord
from discord import ui

from .db import PlayEntry
from .nice import COLOR_NICE, Award, nice_duration
from .stats import Stats, aggregate, fmt_duration

COLOR_RECAP = 0xFF4B55
RECAP_FILE = "recap.png"
MEDAL_FILE = "nice.png"
MEDAL_PATH = Path(__file__).parent / "assets" / "nice-medal.png"
MAX_AWARD_LINES = 10
TOP_GAMES = 5
TOP_PLAYERS = 5
MAX_NEW_GAMES = 3

EVERY = {"week": "every week", "2weeks": "every 2 weeks", "month": "every month"}
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MAX_MONTH_DAY = 28            # every month has it
MAX_LOOKBACK_DAYS = 366
MIN_KEEP_MINUTES = 5
MAX_KEEP_MINUTES = 60 * 24 * 60  # 60 days


@dataclass
class RecapConfig:
    channel_id: int
    every: str = "week"          # week | 2weeks | month
    weekday: int = 0             # 0 = Monday (week, 2weeks)
    month_day: int = 1           # 1-28 (month)
    hour: int = 10
    minute: int = 0
    lookback_days: int | None = None   # None = since the previous recap
    keep_minutes: int = 0              # 0 = keep the post
    anchor: str | None = None          # 2weeks: ISO date of one posting day, so the bot knows which weeks

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, text: str | None) -> "RecapConfig | None":
        if not text:
            return None
        try:
            data = json.loads(text)
            return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})
        except (ValueError, TypeError):
            return None


# ---------------------------------------------------------------------------- schedule
def _at(day: date, cfg: RecapConfig, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, time(cfg.hour, cfg.minute), tz)


def _on_schedule(day: date, cfg: RecapConfig) -> bool:
    if cfg.every == "month":
        return day.day == cfg.month_day
    if day.weekday() != cfg.weekday:
        return False
    if cfg.every == "2weeks" and cfg.anchor:
        return ((day - date.fromisoformat(cfg.anchor)).days // 7) % 2 == 0
    return True


def next_slot(after: datetime, cfg: RecapConfig, tz: ZoneInfo) -> datetime:
    """The first posting time strictly after `after`."""
    day = after.astimezone(tz).date()
    for _ in range(400):
        if _on_schedule(day, cfg):
            slot = _at(day, cfg, tz)
            if slot > after:
                return slot
        day += timedelta(days=1)
    raise ValueError("no posting day within a year")  # can't happen with valid settings


def previous_slot(slot: datetime, cfg: RecapConfig, tz: ZoneInfo) -> datetime:
    """The posting time before `slot` (one week, two weeks or one month earlier)."""
    local = slot.astimezone(tz)
    if cfg.every == "month":
        year, month = (local.year, local.month - 1) if local.month > 1 else (local.year - 1, 12)
        return _at(date(year, month, cfg.month_day), cfg, tz)
    return _at(local.date() - timedelta(days=14 if cfg.every == "2weeks" else 7), cfg, tz)


def latest_due(last_done: datetime, now: datetime, cfg: RecapConfig, tz: ZoneInfo) -> datetime | None:
    """The most recent posting time after `last_done` that has passed, or None. After a long downtime this is only
    the newest missed one, so the bot posts once instead of catching up on every missed recap."""
    due = None
    slot = next_slot(last_done, cfg, tz)
    while slot <= now:
        due = slot
        slot = next_slot(slot, cfg, tz)
    return due


def window(slot: datetime, cfg: RecapConfig, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """The days a recap posted at `slot` covers: whole days, ending at midnight before the post."""
    until = datetime.combine(slot.astimezone(tz).date(), time(0), tz)
    if cfg.lookback_days:
        return until - timedelta(days=cfg.lookback_days), until
    since = datetime.combine(previous_slot(slot, cfg, tz).date(), time(0), tz)
    return since, until


def default_days(cfg: RecapConfig) -> int:
    """How many days the recap covers (for a preview, where there's no previous post)."""
    if cfg.lookback_days:
        return cfg.lookback_days
    return {"week": 7, "2weeks": 14}.get(cfg.every, 30)


# ---------------------------------------------------------------------------- typed settings
_KEEP = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*(m|min|mins|minutes?|h|hrs?|hours?|std|stunden?|d|days?|tage?|w|weeks?|wochen?)\s*$",
                   re.IGNORECASE)
_KEEP_FOREVER = {"", "0", "keep", "forever", "never", "always", "immer", "behalten", "nie"}


def parse_keep(text: str | None) -> int:
    """'2h', '90 min', '3 days', '1w' -> minutes. 'keep' / 'forever' / '0' -> 0 (never delete).
    Raises ValueError with a message for members."""
    text = (text or "").strip().lower()
    if text in _KEEP_FOREVER:
        return 0
    m = _KEEP.match(text)
    if not m:
        raise ValueError("I didn't understand how long the post should stay up. Try `2h`, `90m`, `3d`, `1w` or `keep`.")
    amount = float(m.group(1).replace(",", "."))
    unit = m.group(2)[0]
    minutes = round(amount * {"m": 1, "h": 60, "s": 60, "d": 1440, "t": 1440, "w": 10080}[unit])
    if minutes < MIN_KEEP_MINUTES:
        raise ValueError(f"A recap has to stay up at least {MIN_KEEP_MINUTES} minutes.")
    if minutes > MAX_KEEP_MINUTES:
        raise ValueError("A recap can stay up at most 60 days. Use `keep` to never delete it.")
    return minutes


def fmt_keep(minutes: int) -> str:
    if not minutes:
        return "stays up"
    if minutes % 1440 == 0:
        n = minutes // 1440
        return f"stays up {n} day{'s' if n != 1 else ''}"
    if minutes % 60 == 0:
        n = minutes // 60
        return f"stays up {n} hour{'s' if n != 1 else ''}"
    return f"stays up {minutes} minutes"


def parse_clock(text: str | None) -> tuple[int, int]:
    """'10:00', '20', '8.30', '20 Uhr' -> (hour, minute)."""
    text = (text or "").strip().lower().removesuffix("uhr").strip()
    m = re.match(r"^(\d{1,2})(?:[:.](\d{2}))?$", text)
    if not m or int(m.group(1)) > 23 or int(m.group(2) or 0) > 59:
        raise ValueError("I didn't understand the time. Use 24-hour time like `10:00` or `20:30`.")
    return int(m.group(1)), int(m.group(2) or 0)


def describe(cfg: RecapConfig, tz_label: str) -> str:
    """'Every Monday at 10:00 (Berlin time), looks back 7 days, stays up 2 hours'."""
    clock = f"{cfg.hour:02d}:{cfg.minute:02d}"
    if cfg.every == "month":
        when = f"Every month on the {_ordinal(cfg.month_day)} at {clock}"
    elif cfg.every == "2weeks":
        when = f"Every other {WEEKDAYS[cfg.weekday]} at {clock}"
    else:
        when = f"Every {WEEKDAYS[cfg.weekday]} at {clock}"
    back = (f"looks back {cfg.lookback_days} day{'s' if cfg.lookback_days != 1 else ''}" if cfg.lookback_days
            else "covers everything since the previous recap")
    return f"{when} ({tz_label}), {back}, {fmt_keep(cfg.keep_minutes)}"


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


# ---------------------------------------------------------------------------- numbers
@dataclass
class NewGame:
    game_key: str
    game_name: str
    first_played: float
    first_user: int
    players: int
    seconds: float


@dataclass
class Recap:
    since: datetime
    until: datetime
    stats: Stats
    new_games: list[NewGame] = field(default_factory=list)
    events: int = 0
    label: str | None = None  # fixed title, e.g. "Last 7 days" for /stats
    easter_eggs: bool = False  # the 69 easter eggs (nice.py) are on for this server
    awards: list[Award] = field(default_factory=list)

    @property
    def nice_total(self) -> bool:
        """The server's total play time reads 69 h (or 6 h 9 min): the poster's PLAYED number turns gold."""
        return self.easter_eggs and nice_duration(self.stats.total_seconds)

    @property
    def days(self) -> int:
        return max(1, round((self.until - self.since).total_seconds() / 86400))

    @property
    def whole_month(self) -> bool:
        s, u = self.since, self.until
        return s.day == 1 and u.day == 1 and s.hour == 0 and (u.year * 12 + u.month) - (s.year * 12 + s.month) == 1

    @property
    def title(self) -> str:
        """Short title for the picture: 'December recap', 'Week 51 recap', 'Last 7 days' (from /stats)."""
        if self.label:
            return self.label
        if self.whole_month:
            return f"{self.since:%B} recap"
        if self.days == 7 and self.since.weekday() == 0:
            return f"Week {self.since.isocalendar()[1]} recap"
        return f"{self.period_word.capitalize()} recap" if self.days in (7, 14) else f"{self.days}-day recap"

    @property
    def period_word(self) -> str:
        if self.whole_month or 28 <= self.days <= 31:
            return "month"
        return {7: "week", 14: "two weeks"}.get(self.days, f"{self.days} days")

    @property
    def period_phrase(self) -> str:
        """'this month', 'this week', 'in the last two weeks', 'in the last 7 days' (/stats)."""
        if self.label:
            return f"in the {self.label[0].lower()}{self.label[1:]}" if self.label.lower().startswith("last") else ""
        word = self.period_word
        return f"this {word}" if word in ("month", "week") else f"in the last {word}"

    @property
    def range_label(self) -> str:
        midnight = self.until.hour == self.until.minute == self.until.second == 0
        last = self.until - timedelta(days=1) if midnight else self.until  # /stats runs up to now
        if self.since.year == last.year:
            return f"{self.since.day} {self.since:%b} – {last.day} {last:%b} {last.year}"
        return f"{self.since.day} {self.since:%b} {self.since.year} – {last.day} {last:%b} {last.year}"


def build_recap(entries: list[PlayEntry], played_before: set[str], since: datetime, until: datetime,
                events: int, history_before: bool) -> Recap:
    """The recap's numbers.

    played_before: games played on this server before `since`. A game is "new" when it's not among them.
    history_before: whether any play time was recorded before `since`. Without it every game would count as new
    (the first recap after the bot started counting), so new games are left out then.
    """
    stats = aggregate(entries, since.timestamp(), until.timestamp())
    new: list[NewGame] = []
    if history_before:
        first: dict[str, PlayEntry] = {}
        for e in entries:
            if e.game_key in played_before or e.ended_at <= since.timestamp() or e.started_at >= until.timestamp():
                continue
            if e.game_key not in first or e.started_at < first[e.game_key].started_at:
                first[e.game_key] = e
        totals = {g.game_key: g for g in stats.games}
        for key, e in first.items():
            g = totals.get(key)
            if g is None:
                continue
            new.append(NewGame(key, g.game_name, max(e.started_at, since.timestamp()), e.user_id, len(g.players),
                               g.seconds))
        new.sort(key=lambda n: (-n.players, -n.seconds, n.game_name.lower()))
    return Recap(since=since, until=until, stats=stats, new_games=new, events=events)


# ---------------------------------------------------------------------------- the message
def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' if n != 1 else ''}"


def render_recap(recap: Recap, with_image: bool, delete_at: float | None, footer: str | None = None,
                 with_medal: bool = False) -> ui.LayoutView:
    """The recap message: the poster picture (recap_image.py), the most active members as clickable names, and
    when the post disappears. Without the picture (no Attach Files permission) the same numbers come as text.
    With Nice awards (nice.py) a gold award card follows; with_medal: the medal picture (MEDAL_FILE) is attached."""
    s = recap.stats
    container = ui.Container(accent_colour=COLOR_RECAP)
    if with_image:
        container.add_item(ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{RECAP_FILE}",
                                                                    description=recap.title)))
    else:
        container.add_item(ui.TextDisplay(f"-# REDEMPTION · {recap.range_label.upper()}\n## 📅 {recap.title}"))
        container.add_item(ui.TextDisplay(_text_body(recap)))
    lines = []
    if s.players:
        medals = ["🥇", "🥈", "🥉"]
        lines.append("**Most active:** " + " ".join(f"{medals[i]} <@{p.user_id}>"
                                                    for i, p in enumerate(s.players[:3])))
    if recap.new_games:
        lines.append("**New:** " + " · ".join(
            f"{discord.utils.escape_markdown(n.game_name)} (first played by <@{n.first_user}>)"
            for n in recap.new_games[:MAX_NEW_GAMES]))
    small = [f"Covers {recap.range_label}"]
    if delete_at:
        small.append(f"this post disappears <t:{int(delete_at)}:R>")
    lines.append("-# " + " · ".join(small))
    lines.append("-# " + (footer or "Your own numbers: /stats member:@you"))
    container.add_item(ui.TextDisplay("\n".join(lines)))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    award_card = render_awards(recap, with_medal)
    if award_card is not None:
        view.add_item(award_card)
    return view


def award_lines(recap: Recap) -> list[str]:
    lines = [f"• <@{a.user_id}> {a.text}" for a in recap.awards[:MAX_AWARD_LINES]]
    if len(recap.awards) > MAX_AWARD_LINES:
        lines.append(f"• … and {len(recap.awards) - MAX_AWARD_LINES} more.")
    if recap.nice_total:
        lines.append(f"• The whole server played **{fmt_duration(recap.stats.total_seconds)}**.")
    return lines


def render_awards(recap: Recap, with_medal: bool) -> ui.Container | None:
    """The gold "Nice award" card under the poster (design C, Dominik 2026-12-18). None when nothing was nice."""
    if not recap.easter_eggs:
        return None
    lines = award_lines(recap)
    if not lines:
        return None
    card = ui.Container(accent_colour=COLOR_NICE)
    head = ui.TextDisplay(f"-# THE NICE AWARD\n### Some numbers {recap.period_phrase} were very nice.".replace("  ", " "))
    if with_medal:
        card.add_item(ui.Section(head, accessory=ui.Thumbnail(f"attachment://{MEDAL_FILE}")))
    else:
        card.add_item(head)
    card.add_item(ui.TextDisplay("\n".join(lines) + "\n-# nice."))
    return card


def _text_body(recap: Recap) -> str:
    s = recap.stats
    if not s.games:
        return "Nothing recorded for this period. Play time comes from the games Discord detects."
    parts = [f"**{fmt_duration(s.total_seconds)}**{' (nice)' if recap.nice_total else ''} played · {_plural(len(s.players), 'member')} · "
             f"{_plural(len(s.games), 'game')} · {_plural(recap.events, 'event')}", "### 🎮 Top games"]
    for i, g in enumerate(s.games[:TOP_GAMES], 1):
        parts.append(f"`{i}.` **{discord.utils.escape_markdown(g.game_name)}** · {fmt_duration(g.seconds)} · "
                     f"{_plural(len(g.players), 'player')}")
    return "\n".join(parts)
