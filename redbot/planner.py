"""Planned sessions: the calendar message, the per-session card and their buttons.

The sessions channel holds ONE calendar message that the bot edits in place, so new sessions never push older ones
out of sight:

    ┌────────────────────────────────────────────────────┐
    │ 📅 Session calendar                                │
    │ ┌────────────────────────────────────────────────┐ │
    │ │ picture: this week & next as day tiles with    │ │
    │ │ coloured session chips (calendar_image.py)     │ │
    │ └────────────────────────────────────────────────┘ │
    │ Who's coming                                       │
    │ Friday, 18.12. · tomorrow                          │
    │ 20:00 World of Warcraft · 4/5 going · by @UseLess  │
    │ ✅ @Luna @garkan17 @Seraneri  ·  🤔 @Dominik        │
    │ ────────────────────────────────────────────────── │
    │ [ Pick a session to sign up or see who's coming ▾] │
    │ [➕ Plan an event] [🗓️ My events] [📋 All upcoming]  │
    └────────────────────────────────────────────────────┘

Picking a session opens its card just for you (with Going / Maybe / Can't make it buttons).
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import discord
from discord import ui

from .db import Game, PlannedSession
from .nice import COLOR_NICE

COLOR_SESSION = 0xFF4B55
COLOR_RUNNING = 0x3DDC84
MAX_CALENDAR_TEXT = 3400
MAX_LIST_TEXT = 3400       # Discord allows 4000 characters of text per message
WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _esc(text: str) -> str:
    return discord.utils.escape_markdown(text)


def _who(user_id: int, names: dict[int, str]) -> str:
    name = names.get(user_id)
    return f"**{_esc(name)}**" if name else f"<@{user_id}>"


def local(ts: float, tz: ZoneInfo) -> datetime:
    return datetime.fromtimestamp(ts, tz)


def day_label(day: datetime, today: datetime) -> str:
    label = f"{WEEKDAY_NAMES[day.weekday()]}, {day:%d.%m.}"
    delta = (day.date() - today.date()).days
    if delta == 0:
        label += " · today"
    elif delta == 1:
        label += " · tomorrow"
    return label


def going_text(s: PlannedSession, going: int) -> str:
    return f"{going}/{s.slots} going" if s.slots else f"{going} going"


WHO_DAYS = 7               # the "Who's coming" list covers the next week
MAX_NAMES = 15             # per session and status, then "+N"
CALENDAR_FILE = "calendar.png"
SERVER_STATUS_AHEAD = 24 * 3600  # the game server status is only interesting for sessions that start soon


def _mentions(user_ids: list[int]) -> str:
    """Clickable names. The message is sent without pings and edited with user mentions allowed (edits never
    notify), so every Discord app can resolve the names."""
    shown = " ".join(f"<@{u}>" for u in user_ids[:MAX_NAMES])
    return shown + (f" +{len(user_ids) - MAX_NAMES}" if len(user_ids) > MAX_NAMES else "")


def render_calendar(sessions: list[PlannedSession], signups: dict[int, dict[str, list[int]]], now: float,
                    tz: ZoneInfo, with_image: bool = True,
                    server_lines: dict[str, str] | None = None, private: bool = False) -> ui.LayoutView:
    """The calendar message: the calendar picture (calendar_image.py), who's coming with clickable names,
    the session picker and the buttons. signups: session id -> {"going": [...], "maybe": [...]}.
    server_lines: game key -> game server status ("🟢 Server online"), shown for sessions in the next 24 hours."""
    today = local(now, tz)
    week_end = datetime.combine((today + timedelta(days=WHO_DAYS)).date(), datetime.min.time(), tz).timestamp()
    soon = [s for s in sessions if s.starts_at < week_end]
    running = any(s.starts_at <= now for s in sessions)

    lines: list[str] = []
    current_day = None
    for s in soon:
        day = local(s.starts_at, tz)
        if day.date() != current_day:
            current_day = day.date()
            lines.append(f"**{day_label(day, today)}**")
        people = signups.get(s.id, {})
        going, maybe = people.get("going", []), people.get("maybe", [])
        # Discord timestamp: every member sees the time in their own time zone (Luna in Scotland sees 19:00
        # for a 20:00 Berlin session).
        when = "🔴 now" if s.starts_at <= now else f"<t:{int(s.starts_at)}:t>"
        count = going_text(s, len(going)) + (" · **full**" if s.slots and len(going) >= s.slots else "")
        line = f"{when} **{_esc(s.game_name)}**{' 🔔' if s.remind else ''} · {count} · by <@{s.organizer_id}>"
        if s.note:
            line += f" · {_esc(s.note)}"
        if server_lines and s.game_key in server_lines and s.starts_at < now + SERVER_STATUS_AHEAD:
            line += f" · {server_lines[s.game_key]}"
        line += "\n-# ✅ " + (_mentions(going) or "nobody yet")
        if maybe:
            line += "  ·  🤔 " + _mentions(maybe)
        lines.append(line)
    later = len(sessions) - len(soon)

    body = ""
    for line in lines:
        if len(body) + len(line) > MAX_CALENDAR_TEXT:
            body += "\n-# … and more, pick an event from the list below"
            break
        body += ("\n" if body else "") + line
    if not sessions:
        body = "Nothing planned yet. Press **➕ Plan an event** or use `/event` to plan one."
    elif not soon:
        body = "Nothing in the next 7 days."
    if later and sessions:
        body += f"\n-# + {later} more event{'s' if later != 1 else ''} later, see the calendar and the list below"

    container = ui.Container(accent_colour=COLOR_RUNNING if running else COLOR_SESSION)
    container.add_item(ui.TextDisplay("-# UPCOMING EVENTS\n## 📅 Event calendar"))
    if with_image:
        container.add_item(ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{CALENDAR_FILE}",
                                                                    description="Event calendar")))
    else:
        body += ("\n" if body else "") + ("-# The calendar picture needs the **Attach Files** permission for the bot "
                                          "in this channel.")
    container.add_item(ui.TextDisplay("### Who's coming\n-# Times are shown in your own time zone.\n" + body
                                      if sessions else body))
    container.add_item(ui.Separator())
    pickable = sessions[:25]
    if pickable:
        counts = {s.id: (len(signups.get(s.id, {}).get("going", [])), 0) for s in pickable}
        container.add_item(ui.ActionRow(PickSession(_options(pickable, counts, tz, clock=private))))
    container.add_item(ui.ActionRow(CalendarButton("new"), CalendarButton("mine"), CalendarButton("all")))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


def _options(sessions: list[PlannedSession], counts: dict[int, tuple[int, int]], tz: ZoneInfo,
             clock: bool = False):
    """Menu entries are plain text, where Discord can't show each member their own time. So the shared calendar's
    menu shows only day and game (the list above it has everyone's local time); a private view (clock=True,
    tz = the member's zone) also shows the time."""
    options = []
    for s in sessions:
        going, _ = counts.get(s.id, (0, 0))
        when = local(s.starts_at, tz)
        day = f"{WEEKDAY_NAMES[when.weekday()][:3]} {when:%d.%m.}"
        if clock:
            day += f" {when:%H:%M}"
        label = f"{day} · {s.game_name}" + (" 🔔" if s.remind else "")
        description = going_text(s, going) + (f" · {s.note}" if s.note else "")
        if clock:
            description = f"{tz.key.split('/')[-1].replace('_', ' ')} time · " + description
        options.append(discord.SelectOption(label=label[:100], value=str(s.id), description=description[:100]))
    return options


def render_session_card(s: PlannedSession, game: Game | None, signups: dict[str, list[int]],
                        names: dict[int, str], now: float, can_cancel: bool,
                        server_line: str | None = None, number_69: bool = False) -> ui.LayoutView:
    """A single session, shown just to the member who picked it, with sign-up buttons.
    server_line: the game server's status right now (e.g. "🟢 Server online · 3/10 players"), if it has one.
    number_69: the server's 69th planned event, with the easter eggs on (nice.py): gold frame."""
    going, maybe = signups.get("going", []), signups.get("maybe", [])
    running = s.starts_at <= now < s.ends_at
    if s.status == "cancelled":
        state = "CANCELLED"
    elif s.ends_at <= now:
        state = "OVER"
    elif running:
        state = "HAPPENING NOW"
    else:
        state = "PLANNED EVENT"
    title = f"[{_esc(s.game_name)}]({game.store_url})" if game and game.store_url else _esc(s.game_name)
    if number_69:
        state += " · #69, NICE."
    header = ui.TextDisplay(f"-# {state}\n## {title}\n🗓️ <t:{int(s.starts_at)}:F> · <t:{int(s.starts_at)}:R>")

    container = ui.Container(accent_colour=COLOR_NICE if number_69 else COLOR_RUNNING if running else COLOR_SESSION)
    if game and game.wide_picture:  # an admin's picture (/redbot board game-icon) wins
        container.add_item(header)
        container.add_item(ui.MediaGallery(discord.MediaGalleryItem(game.wide_picture, description=s.game_name[:100])))
    elif game and game.icon_url:
        container.add_item(ui.Section(header, accessory=ui.Thumbnail(game.icon_url)))
    else:
        container.add_item(header)

    lines = [f"Planned by {_who(s.organizer_id, names)}" + (" in **Raid-Helper**" if s.imported else "")]
    if s.note:
        lines.append(f"📝 {_esc(s.note)}")
    hours = (s.ends_at - s.starts_at) / 3600
    lines.append(f"⏱️ about {hours:g} hour{'s' if hours != 1 else ''}")
    if s.remind:
        lines.append("🔔 Everyone signed up gets a DM reminder shortly before it starts")
    if server_line and s.status == "planned" and s.ends_at > now:
        lines.append(f"{server_line} right now")
    head = f"✅ **Going ({len(going)}{'/' + str(s.slots) if s.slots else ''})**"
    lines.append(f"\n{head}\n" + (" · ".join(_who(u, names) for u in going) or "-# nobody yet"))
    if maybe:
        lines.append(f"🤔 **Maybe ({len(maybe)})**\n" + " · ".join(_who(u, names) for u in maybe))
    container.add_item(ui.TextDisplay("\n".join(lines)))

    if s.imported and s.status == "planned" and s.ends_at > now:
        # Raid-Helper events: sign-ups (and changes) happen in Raid-Helper, RedBot just shows them.
        container.add_item(ui.Separator())
        container.add_item(ui.TextDisplay("-# Sign-ups for this event are in Raid-Helper. Changes there show up "
                                          "here within a few minutes."))
        if s.external_url:
            container.add_item(ui.ActionRow(ui.Button(label="Sign up in Raid-Helper", emoji="📝",
                                                      style=discord.ButtonStyle.link, url=s.external_url)))
    elif s.status == "planned" and s.ends_at > now:
        container.add_item(ui.Separator())
        buttons = [SessionButton("going", s.id), SessionButton("maybe", s.id), SessionButton("out", s.id)]
        container.add_item(ui.ActionRow(*buttons))
        if can_cancel:
            container.add_item(ui.ActionRow(SessionButton("move", s.id), SessionButton("cancel", s.id)))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


def view_hash(view: ui.LayoutView) -> str:
    payload = json.dumps(view.to_components(), sort_keys=True, default=str)
    return hashlib.sha1(payload.encode()).hexdigest()


def _cog(interaction: discord.Interaction):
    return interaction.client.get_cog("Sessions")


def my_events_picker(sessions: list[PlannedSession], signups: dict[int, dict[str, list[int]]],
                     tz: ZoneInfo) -> ui.View:
    """Under "Your events": reopens an event's card (Going / Maybe / Can't make it) after the member dismissed it.
    Uses the member's own time zone, since the list is private."""
    counts = {s.id: (len(signups.get(s.id, {}).get("going", [])), 0) for s in sessions[:25]}
    view = ui.View(timeout=None)
    view.add_item(PickSession(_options(sessions[:25], counts, tz, clock=True),
                              placeholder="Change your sign-up: pick an event"))
    return view


MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December"]


def render_all_upcoming(sessions: list[PlannedSession], signups: dict[int, dict[str, list[int]]], now: float,
                        tz: ZoneInfo, month: str | None = None) -> ui.LayoutView:
    """ "All upcoming" (Luna): every planned event, not just the calendar's two weeks, grouped by month, private
    and in the member's own time zone. A select menu holds 25 entries, so with more events a month list comes
    first and the event list shows the picked month ("2027-06")."""
    months: dict[str, list[PlannedSession]] = {}
    for s in sessions:
        months.setdefault(f"{local(s.starts_at, tz):%Y-%m}", []).append(s)
    many = len(sessions) > 25
    if month not in months:
        month = next(iter(months), None) if many else None
    shown = months.get(month, []) if month else sessions

    container = ui.Container(accent_colour=COLOR_SESSION)
    head = f"-# ALL UPCOMING EVENTS · {len(sessions)}"
    if not sessions:
        container.add_item(ui.TextDisplay(head + "\nNothing planned yet. Press **➕ Plan an event** to plan one."))
    else:
        body, current, left = "", None, 0
        for i, s in enumerate(shown):
            when = local(s.starts_at, tz)
            line = ""
            if (when.year, when.month) != current:
                current = (when.year, when.month)
                line += f"{chr(10) if body else ''}### {MONTH_NAMES[when.month - 1]} {when.year}\n"
            going = len(signups.get(s.id, {}).get("going", []))
            clock = "🔴 now" if s.starts_at <= now else f"{when:%H:%M}"
            line += (f"**{WEEKDAY_NAMES[when.weekday()][:3]} {when:%d.%m.}** · {clock} · **{_esc(s.game_name)}**"
                     f"{' 🔔' if s.remind else ''} · {going_text(s, going)} · by <@{s.organizer_id}>")
            if len(body) + len(line) > MAX_LIST_TEXT:
                left = len(shown) - i
                break
            body += ("\n" if body else "") + line
        if left:
            body += f"\n-# … and {left} more, pick a month below."
        zone = tz.key.split("/")[-1].replace("_", " ")
        container.add_item(ui.TextDisplay(f"{head}\n{body}\n-# Times in your time zone ({zone} time). "
                                          "Pick one to sign up or see who's coming."))
        container.add_item(ui.Separator())
        if many:
            options = [discord.SelectOption(
                label=f"{MONTH_NAMES[int(m[5:]) - 1]} {m[:4]}", value=m, default=m == month,
                description=f"{len(items)} event{'s' if len(items) != 1 else ''}") for m, items in months.items()]
            container.add_item(ui.ActionRow(AllMonthPick(options[:25])))
        pickable = shown[:25]
        counts = {s.id: (len(signups.get(s.id, {}).get("going", [])), 0) for s in pickable}
        container.add_item(ui.ActionRow(PickSession(_options(pickable, counts, tz, clock=True),
                                                    placeholder="Pick an event to sign up or see who's coming")))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


class AllMonthPick(ui.DynamicItem[ui.Select], template=r"cal:allmonth"):
    """Month list in "All upcoming" when there are more than 25 events."""

    def __init__(self, options: list[discord.SelectOption] | None = None) -> None:
        super().__init__(ui.Select(custom_id="cal:allmonth", placeholder="Pick a month",
                                   options=options or [discord.SelectOption(label="-", value="-")]))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Select, match: re.Match[str], /):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get("values") or [None]
        await _cog(interaction).show_all_upcoming(interaction, month=values[0], edit=True)


class PickSession(ui.DynamicItem[ui.Select], template=r"cal:pick"):
    """The dropdown under the calendar. Persistent: works after restarts."""

    def __init__(self, options: list[discord.SelectOption] | None = None,
                 placeholder: str = "Pick an event to sign up or see who's coming") -> None:
        super().__init__(ui.Select(custom_id="cal:pick", placeholder=placeholder,
                                   options=options or [discord.SelectOption(label="-", value="0")]))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Select, match: re.Match[str], /):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get("values") or ["0"]
        await _cog(interaction).show_session(interaction, int(values[0]))


class CalendarButton(ui.DynamicItem[ui.Button], template=r"cal:(?P<action>new|mine|all)"):
    LABELS = {"new": ("Plan an event", "➕", discord.ButtonStyle.success),
              "mine": ("My events", "🗓️", discord.ButtonStyle.secondary),
              "all": ("All upcoming", "📋", discord.ButtonStyle.secondary)}

    def __init__(self, action: str) -> None:
        label, emoji, style = self.LABELS[action]
        super().__init__(ui.Button(label=label, emoji=emoji, style=style, custom_id=f"cal:{action}"))
        self.action = action

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match: re.Match[str], /):
        return cls(match["action"])

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = _cog(interaction)
        if self.action == "new":
            await cog.open_plan_form(interaction)
        elif self.action == "all":
            await cog.show_all_upcoming(interaction)
        else:
            await cog.show_my_sessions(interaction)


class SessionButton(ui.DynamicItem[ui.Button], template=r"ps:(?P<action>going|maybe|out|move|cancel):(?P<id>\d+)"):
    LABELS = {
        "going": ("Going", "✅", discord.ButtonStyle.success),
        "maybe": ("Maybe", "🤔", discord.ButtonStyle.secondary),
        "out": ("Can't make it", None, discord.ButtonStyle.secondary),
        "move": ("Change date or time", "🗓️", discord.ButtonStyle.secondary),
        "cancel": ("Cancel event", "🗑️", discord.ButtonStyle.danger),
    }

    def __init__(self, action: str, session_id: int) -> None:
        label, emoji, style = self.LABELS[action]
        super().__init__(ui.Button(label=label, emoji=emoji, style=style, custom_id=f"ps:{action}:{session_id}"))
        self.action = action
        self.session_id = session_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match: re.Match[str], /):
        return cls(match["action"], int(match["id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await _cog(interaction).handle_session_button(interaction, self.action, self.session_id)
