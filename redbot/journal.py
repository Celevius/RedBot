"""Admin event journal (/redbot events journal): every event in a date range, who signed up, switched or dropped out,
and when. Design B (Dominik's pick): an overview with a menu to open one event's timeline, plus a CSV download.

History: the event_log table started with v0.11. For older events only each member's final status and the time
they set it are known (planned_signups.signed_at); those lines are marked as such.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import discord
from discord import ui

from .db import PlannedSession

COLOR = 0xFF4B55
MAX_OVERVIEW_LINES = 20     # then "+N more" (everything is in the CSV)
MAX_TIMELINE_LINES = 40
MAX_TIMELINE_CHARS = 2400
MAX_FINAL_NAMES = 20
DEFAULT_RANGE_DAYS = 30
MAX_RANGE_DAYS = 366

ACTION_TEXT = {
    "going": "→ ✅ Going",
    "maybe": "→ 🤔 Maybe",
    "out": "→ ✖ Can't make it",
}


class RangeError(ValueError):
    pass


def parse_day(text: str, today: date) -> date:
    """'01.12.', '1.12.2026', '2026-12-01', 'today'/'heute', 'yesterday'/'gestern'."""
    t = text.strip().lower()
    if t in ("today", "heute"):
        return today
    if t in ("yesterday", "gestern"):
        return today - timedelta(days=1)
    if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t):
        y, mo, d = map(int, m.groups())
    elif m := re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.?(\d{2,4})?", t):
        d, mo = int(m[1]), int(m[2])
        y = int(m[3]) if m[3] else today.year
        if m[3] and y < 100:
            y += 2000
    else:
        raise RangeError(f"I can't read the date **{discord.utils.escape_markdown(text)}**. Try `01.12.` or "
                         "`2026-12-01`.")
    try:
        day = date(y, mo, d)
        if not re.search(r"\d{4}|\.\d{2,4}$", t) and day > today:  # "20.12." in January means last December
            day = date(y - 1, mo, d)
        return day
    except ValueError:
        raise RangeError(f"**{discord.utils.escape_markdown(text)}** isn't a real date.") from None


def date_range(start: str | None, end: str | None, now: datetime) -> tuple[float, float, date, date]:
    """Start of the first day to end of the last day, in the server's time zone. Default: the last 30 days."""
    today = now.date()
    last = parse_day(end, today) if end else today
    first = parse_day(start, today) if start else last - timedelta(days=DEFAULT_RANGE_DAYS - 1)
    if first > last:
        first, last = last, first
    if (last - first).days >= MAX_RANGE_DAYS:
        raise RangeError(f"Please pick at most {MAX_RANGE_DAYS} days.")
    tz = now.tzinfo
    return (datetime.combine(first, time.min, tz).timestamp(),
            datetime.combine(last + timedelta(days=1), time.min, tz).timestamp(), first, last)


@dataclass
class JournalEvent:
    s: PlannedSession
    log: list[tuple[int | None, str, str | None, float]]     # (user_id, action, detail, at)
    signups: list[tuple[int, str, float]]                      # current (user_id, status, signed_at)
    lines: list[tuple[float, int | None, str, str | None, bool]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.lines = timeline(self)

    def state(self, now: float) -> str:
        if self.s.status == "cancelled":
            return "cancelled"
        return "upcoming" if self.s.ends_at > now else "happened"

    def final(self, status: str) -> list[int]:
        return [u for u, st, _ in self.signups if st == status]

    def dropped(self) -> list[int]:
        """Members who signed up at some point and ended as "can't make it"."""
        current = {u for u, _, _ in self.signups}
        seen = []
        for u, action, _, _ in self.log:
            if u is not None and action in ("going", "maybe", "out") and u not in current and u not in seen:
                seen.append(u)
        return seen


def timeline(e: JournalEvent) -> list[tuple[float, int | None, str, str | None, bool]]:
    """(at, user_id, action, detail, from_old_data). Uses the journal; for events from before it, the organizer's
    planning time and each member's final status with the time they set it."""
    logged_users = {u for u, a, _, _ in e.log if a in ("going", "maybe", "out", "planned")}
    lines = [(at, u, a, d, False) for u, a, d, at in e.log]
    if not any(a == "planned" for _, a, _, _ in e.log):
        lines.append((e.s.created_at, e.s.organizer_id, "planned", "reminder" if e.s.remind else None, True))
    for u, status, at in e.signups:
        if u not in logged_users and not (u == e.s.organizer_id and status == "going" and abs(at - e.s.created_at) < 5):
            lines.append((at, u, status, None, True))
    return sorted(lines, key=lambda x: x[0])


def _ts(at: float) -> str:
    return f"<t:{int(at)}:d> <t:{int(at)}:t>"


def _icon(state: str) -> str:
    return {"cancelled": "🗑️", "upcoming": "🗓️"}.get(state, "✅")


def _line_text(at: float, uid: int | None, action: str, detail: str | None, old: bool) -> str:
    who = f"<@{uid}>" if uid else "RedBot"
    if action == "planned":
        text = f"{who} planned it" + (" (🔔 reminder on)" if detail == "reminder" else
                                      " in Raid-Helper" if detail and "raidhelper" in detail else "")
    elif action == "cancelled":
        text = f"🗑️ {who} cancelled it" + (f" ({detail})" if detail and "Raid-Helper" in detail else "")
    elif action == "moved":
        text = f"🗓️ {who} moved it to " + (f"<t:{detail}:f>" if detail and detail.isdigit() else "another time")
    elif action == "reminded":
        text = f"🔔 Reminder DM sent to {detail or 0} member{'s' if detail != '1' else ''}"
    else:
        text = f"{who} {ACTION_TEXT.get(action, action)}"
    return f"{_ts(at)} · {text}" + (" *(from before the journal started)*" if old else "")


def render_overview(events: list[JournalEvent], first: date, last: date, now: float, view: ui.LayoutView) -> None:
    states = [e.state(now) for e in events]
    happened, cancelled = states.count("happened"), states.count("cancelled")
    upcoming = states.count("upcoming")
    head = f"-# EVENT JOURNAL · {first:%d.%m.%Y} – {last:%d.%m.%Y}\n## 📒 {len(events)} event{'s' if len(events) != 1 else ''}"
    parts = [f"{happened} happened", f"{cancelled} cancelled"] + ([f"{upcoming} upcoming"] if upcoming else [])
    head += " · " + " · ".join(parts)
    container = ui.Container(accent_colour=COLOR)
    container.add_item(ui.TextDisplay(head))
    if not events:
        container.add_item(ui.TextDisplay("No events in this range."))
    else:
        lines = []
        for e, state in zip(events[:MAX_OVERVIEW_LINES], states):
            lines.append(f"{_icon(state)} **{_ts(e.s.starts_at)}** · {discord.utils.escape_markdown(e.s.game_name)}"
                         f" · by <@{e.s.organizer_id}> · ✅ {len(e.final('going'))} · 🤔 {len(e.final('maybe'))}"
                         f" · ✖ {len(e.dropped())}")
        if len(events) > MAX_OVERVIEW_LINES:
            lines.append(f"-# + {len(events) - MAX_OVERVIEW_LINES} more, all of them are in the CSV")
        lines.append("-# ✅ going · 🤔 maybe · ✖ dropped out · times in your own time zone")
        container.add_item(ui.TextDisplay("\n".join(lines)))
    view.add_item(container)


def render_timeline(e: JournalEvent, now: float, container: ui.Container) -> None:
    state = e.state(now)
    s = e.s
    head = (f"-# EVENT JOURNAL · {state.upper()}\n## {_icon(state)} {discord.utils.escape_markdown(s.game_name)}\n"
            f"<t:{int(s.starts_at)}:F> – <t:{int(s.ends_at)}:t>")
    if s.note:
        head += f"\n📝 {discord.utils.escape_markdown(s.note)}"
    container.add_item(ui.TextDisplay(head))
    # Discord allows 4000 characters of text per message: keep the timeline well below that.
    body, shown = "", 0
    for line in e.lines[:MAX_TIMELINE_LINES]:
        text = _line_text(*line)
        if len(body) + len(text) > MAX_TIMELINE_CHARS:
            break
        body += ("\n" if body else "") + text
        shown += 1
    body = body or "-# Nothing recorded."
    if len(e.lines) > shown:
        body += f"\n-# + {len(e.lines) - shown} more lines in the CSV"
    container.add_item(ui.TextDisplay(body))
    container.add_item(ui.Separator())
    going, maybe, dropped = e.final("going"), e.final("maybe"), e.dropped()
    def names(ids: list[int]) -> str:
        shown = " ".join(f"<@{u}>" for u in ids[:MAX_FINAL_NAMES])
        return shown + (f" +{len(ids) - MAX_FINAL_NAMES}" if len(ids) > MAX_FINAL_NAMES else "")

    final = [f"**Final:** ✅ Going {len(going)} " + (names(going) or "-")]
    if maybe:
        final.append(f"🤔 Maybe {len(maybe)} " + names(maybe))
    if dropped:
        final.append(f"✖ Dropped out {len(dropped)} " + names(dropped))
    container.add_item(ui.TextDisplay("\n".join(final)))


def journal_csv(events: list[JournalEvent], names: dict[int, str], tz: ZoneInfo, now: float) -> bytes:
    """One row per journal line. Times in the server's time zone (named in the header)."""
    def t(at: float) -> str:
        return datetime.fromtimestamp(at, tz).strftime("%Y-%m-%d %H:%M:%S")

    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["event_id", f"start ({tz.key})", f"end ({tz.key})", "game", "organizer", "organizer_id", "status",
                "note", f"at ({tz.key})", "member", "member_id", "action", "detail", "from_old_data"])
    for e in events:
        s = e.s
        base = [s.id, t(s.starts_at), t(s.ends_at), s.game_name, names.get(s.organizer_id, ""), s.organizer_id,
                e.state(now), s.note or ""]
        for at, uid, action, detail, old in e.lines:
            w.writerow(base + [t(at), names.get(uid, "") if uid else "RedBot", uid or "", action, detail or "",
                               "yes" if old else ""])
    return ("\ufeff" + out.getvalue()).encode("utf-8")  # BOM so Excel reads umlauts correctly


WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


class JournalView(ui.LayoutView):
    """Private to the admin who asked. The overview with a menu, or one event's timeline with a Back button."""

    def __init__(self, cog, guild_id: int, events: list[JournalEvent], first: date, last: date, now: float,
                 selected: JournalEvent | None = None) -> None:
        super().__init__(timeout=1800)
        self.cog, self.guild_id, self.events = cog, guild_id, events
        self.first, self.last, self.now = first, last, now
        csv_button = ui.Button(label="Download CSV", emoji="📄", style=discord.ButtonStyle.secondary)
        csv_button.callback = self._csv
        if selected is None:
            render_overview(events, first, last, now, self)
            if events:
                pick = ui.Select(placeholder="Pick an event to see its journal", options=self._options())
                pick.callback = lambda i, pick=pick: self._open(i, int(pick.values[0]))
                self.add_item(ui.ActionRow(pick))
            self.add_item(ui.ActionRow(csv_button))
        else:
            container = ui.Container(accent_colour=COLOR)
            render_timeline(selected, now, container)
            self.add_item(container)
            back = ui.Button(label="Back to the list", emoji="◀️", style=discord.ButtonStyle.secondary)
            back.callback = self._back
            self.add_item(ui.ActionRow(back, csv_button))

    def _options(self) -> list[discord.SelectOption]:
        options = []
        tz = self.cog.tz
        for e in self.events[:25]:
            when = datetime.fromtimestamp(e.s.starts_at, tz)
            state = e.state(self.now)
            options.append(discord.SelectOption(
                label=f"{WEEKDAYS[when.weekday()]} {when:%d.%m.} · {e.s.game_name}"[:100], value=str(e.s.id),
                emoji=_icon(state),
                description=f"{state} · ✅ {len(e.final('going'))} · 🤔 {len(e.final('maybe'))} · "
                            f"✖ {len(e.dropped())}"[:100]))
        return options

    async def _open(self, interaction: discord.Interaction, event_id: int) -> None:
        selected = next((e for e in self.events if e.s.id == event_id), None)
        await interaction.response.edit_message(view=JournalView(self.cog, self.guild_id, self.events, self.first,
                                                                 self.last, self.now, selected))

    async def _back(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(view=JournalView(self.cog, self.guild_id, self.events, self.first,
                                                                 self.last, self.now))

    async def _csv(self, interaction: discord.Interaction) -> None:
        data = await self.cog.journal_csv(self.guild_id, self.events, self.now)
        name = f"event-journal_{self.first:%Y-%m-%d}_{self.last:%Y-%m-%d}.csv"
        await interaction.response.send_message(
            f"📄 {len(self.events)} event{'s' if len(self.events) != 1 else ''}, every sign-up change with its time. "
            f"Times in {self.cog.tz.key.replace('_', ' ')} time.", file=discord.File(io.BytesIO(data), name),
            ephemeral=True)
