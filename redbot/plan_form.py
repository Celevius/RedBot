"""The "Plan a session" form: game, day and time picked from lists, so a wrong date can't be typed.

Discord forms (modals) have no date picker and always close when sent. So the day and time are dropdowns
(nothing to mistype), and the one thing that can still be wrong after sending (a time that already passed today)
is answered with a "Fix it" button that opens the form again, filled in as before.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import discord
from discord import ui

from .timeparse import zone_label

FORM_DAYS = 25        # a dropdown holds at most 25 entries
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
# Typical gaming times. Times after midnight belong to the night of the chosen day.
TIMES = ["10:00", "11:00", "12:00", "13:00", "14:00", "15:00", "16:00", "16:30", "17:00", "17:30", "18:00", "18:30",
         "19:00", "19:30", "20:00", "20:30", "21:00", "21:30", "22:00", "22:30", "23:00", "23:30", "00:00", "00:30",
         "01:00"]
AFTER_MIDNIGHT = {"00:00", "00:30", "01:00"}
DEFAULT_TIME = "20:00"


@dataclass
class FormValues:
    """What a member entered, so the form can be reopened filled in."""
    game: str = ""
    day: str | None = None      # ISO date
    time: str = DEFAULT_TIME
    note: str = ""
    slots: str = "none"         # only set from /session (the form has no room for it, see PlanModal)
    remind: bool = False        # DM everyone signed up shortly before the start
    hours: str = "2"            # duration


DURATIONS = ["1", "2", "3", "4", "5", "6", "7", "8", "10", "12"]


def duration_options(selected: str) -> list[discord.SelectOption]:
    return [discord.SelectOption(label=f"{h} hour{'s' if h != '1' else ''}", value=h, default=h == selected)
            for h in DURATIONS]


def day_options(today: date, selected: str | None) -> list[discord.SelectOption]:
    options = []
    for i in range(FORM_DAYS):
        d = today + timedelta(days=i)
        label = f"{WEEKDAYS[d.weekday()]}, {d:%d.%m.}"
        if i == 0:
            label = f"Today ({label})"
        elif i == 1:
            label = f"Tomorrow ({label})"
        options.append(discord.SelectOption(label=label, value=d.isoformat(), default=d.isoformat() == selected))
    return options


def time_options(selected: str) -> list[discord.SelectOption]:
    return [discord.SelectOption(label=t + (" (after midnight)" if t in AFTER_MIDNIGHT else ""), value=t,
                                 default=t == selected) for t in TIMES]


def start_time(day_iso: str, clock: str, tz: ZoneInfo) -> datetime:
    """The chosen day and time as a moment in the server's time zone. 00:00-01:00 = the night after that day."""
    day = date.fromisoformat(day_iso)
    hour, minute = map(int, clock.split(":"))
    if clock in AFTER_MIDNIGHT:
        day += timedelta(days=1)
    return datetime.combine(day, time(hour, minute), tz)


class PlanModal(ui.Modal, title="Plan an event"):
    def __init__(self, cog: Any, values: FormValues | None = None, today: date | None = None,
                 tz: ZoneInfo | None = None) -> None:
        """tz: the member's own time zone (/timezone), else the server's."""
        super().__init__(timeout=900)
        self.cog = cog
        tz = tz or cog.tz
        v = values or FormValues()
        today = today or datetime.now(tz).date()
        self.game = ui.TextInput(max_length=100, placeholder="e.g. World of Warcraft", default=v.game or None)
        self.day = ui.Select(options=day_options(today, v.day), placeholder="Pick the day")
        self.time = ui.Select(options=time_options(v.time))
        # A form holds at most 5 fields. Dominik's picks: the reminder checkbox took the place of "Max. players"
        # (still /event slots), and the duration took the place of the note (added with a button after planning,
        # or /event note). Values set via /event survive "Fix it".
        self.hours = ui.Select(options=duration_options(v.hours if v.hours in DURATIONS else "2"))
        self.note_value = v.note
        self.slots_value = v.slots
        self.remind = ui.Checkbox(default=v.remind)
        self.add_item(ui.Label(text="Game", component=self.game))
        self.add_item(ui.Label(text="Day", component=self.day))
        self.add_item(ui.Label(text="Time", description=(f"In your time zone: {zone_label(tz)}" if tz.key != cog.tz.key
                                            else f"In {zone_label(tz)}. Other zone? Use /timezone"), component=self.time))
        self.add_item(ui.Label(text="Duration", description="About how long it goes", component=self.hours))
        self.add_item(ui.Label(text="🔔 Reminder", description="DM everyone signed up shortly before it starts",
                               component=self.remind))

    def values(self) -> FormValues:
        return FormValues(game=self.game.value.strip(), day=(self.day.values or [None])[0],
                          time=(self.time.values or [DEFAULT_TIME])[0], note=self.note_value,
                          slots=self.slots_value, remind=bool(self.remind.value),
                          hours=(self.hours.values or ["2"])[0])

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.plan_from_form(interaction, self.values())


class FixItView(ui.View):
    """Under an error message: reopens the form with everything the member already entered."""

    def __init__(self, cog: Any, values: FormValues) -> None:
        super().__init__(timeout=900)
        self.cog = cog
        self.form_values = values

    @ui.button(label="Fix it", emoji="✏️", style=discord.ButtonStyle.primary)
    async def fix(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await interaction.response.send_modal(PlanModal(self.cog, self.form_values,
                                                        tz=await self.cog.user_tz(interaction.user.id)))


# ---------------------------------------------------------------- time zone, asked once
# Discord doesn't tell bots a member's time zone. The first time someone plans a session the bot asks once
# (prefilled from their Discord language) and remembers it; /timezone changes it later. Seeing times needs no
# setup: Discord timestamps already show everyone their own time.
COMMON_ZONES = [
    ("Europe/London", "UK, Ireland, Portugal"),
    ("Europe/Berlin", "Germany, most of Europe"),
    ("Europe/Helsinki", "Finland, Greece, Romania, Ukraine"),
    ("Europe/Istanbul", "Turkey"),
    ("Europe/Moscow", "Moscow"),
    ("Asia/Dubai", "Dubai"),
    ("Asia/Kolkata", "India"),
    ("Asia/Bangkok", "Thailand, Vietnam, Jakarta"),
    ("Asia/Shanghai", "China, Singapore, Perth"),
    ("Asia/Tokyo", "Japan, Korea"),
    ("Australia/Sydney", "Sydney, Melbourne"),
    ("Pacific/Auckland", "New Zealand"),
    ("America/Sao_Paulo", "Brazil"),
    ("America/New_York", "US & Canada East"),
    ("America/Chicago", "US & Canada Central"),
    ("America/Denver", "US & Canada Mountain"),
    ("America/Los_Angeles", "US & Canada West"),
    ("UTC", "UTC"),
]
# Discord language -> likely time zone. en-US is left out on purpose: many Europeans use it.
LOCALE_ZONES = {
    "en-GB": "Europe/London", "de": "Europe/Berlin", "fr": "Europe/Berlin", "nl": "Europe/Berlin",
    "it": "Europe/Berlin", "es-ES": "Europe/Berlin", "pl": "Europe/Berlin", "cs": "Europe/Berlin",
    "da": "Europe/Berlin", "no": "Europe/Berlin", "sv-SE": "Europe/Berlin", "hu": "Europe/Berlin",
    "hr": "Europe/Berlin", "fi": "Europe/Helsinki", "el": "Europe/Helsinki", "bg": "Europe/Helsinki",
    "ro": "Europe/Helsinki", "lt": "Europe/Helsinki", "uk": "Europe/Helsinki", "tr": "Europe/Istanbul",
    "ru": "Europe/Moscow", "hi": "Asia/Kolkata", "th": "Asia/Bangkok", "vi": "Asia/Bangkok", "id": "Asia/Bangkok",
    "zh-CN": "Asia/Shanghai", "zh-TW": "Asia/Shanghai", "ja": "Asia/Tokyo", "ko": "Asia/Tokyo",
    "pt-BR": "America/Sao_Paulo",
}


def guess_zone(locale: Any, server_zone: str) -> str:
    """The zone to suggest, from the member's Discord language; the server's zone if the language says nothing."""
    return LOCALE_ZONES.get(str(getattr(locale, "value", locale) or ""), server_zone)


def zone_title(zone: str, now: datetime | None = None) -> str:
    """'London (UK, Ireland, Portugal) · now 23:48'."""
    tz = ZoneInfo(zone)
    where = dict(COMMON_ZONES).get(zone)
    city = zone.split("/")[-1].replace("_", " ")
    clock = (now or datetime.now(tz)).astimezone(tz)
    return f"{city}" + (f" ({where})" if where and where != city else "") + f" · now {clock:%H:%M}"


class ZonePickView(ui.View):
    """Shown once, before the first "Plan a session" form: confirm the guessed time zone or pick another."""

    def __init__(self, cog: Any, guess: str) -> None:
        super().__init__(timeout=600)
        self.cog = cog
        self.guess = guess
        self.confirm.label = f"Yes, {zone_title(guess)}"[:80]
        zones = [z for z, _ in COMMON_ZONES]
        if guess not in zones:
            zones.insert(0, guess)
        self.other.options = [discord.SelectOption(label=zone_title(z)[:100], value=z) for z in zones[:25]]

    async def _pick(self, interaction: discord.Interaction, zone: str) -> None:
        await self.cog.bot.db.set_user_timezone(interaction.user.id, zone)
        await interaction.response.send_modal(PlanModal(self.cog, tz=ZoneInfo(zone)))

    @ui.button(label="Yes", emoji="✅", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await self._pick(interaction, self.guess)

    @ui.select(placeholder="Somewhere else? Pick your time zone")
    async def other(self, interaction: discord.Interaction, select: ui.Select) -> None:
        await self._pick(interaction, select.values[0])


def zone_question(guess: str) -> str:
    return (f"🌍 **Which time zone do you plan in?** Is it **{zone_title(guess)}**?\n"
            "-# I only ask once. Everyone else sees your event in their own time. Change it later with "
            "`/timezone`.")


class NoteModal(ui.Modal, title="Note for your event"):
    def __init__(self, cog: Any, session_id: int, current: str | None) -> None:
        super().__init__(timeout=900)
        self.cog, self.session_id = cog, session_id
        self.note = ui.TextInput(required=False, max_length=150, placeholder="e.g. raid, need a healer",
                                 default=current or None)
        self.add_item(ui.Label(text="Note", description="Leave empty to remove it", component=self.note))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.set_note(interaction, self.session_id, self.note.value.strip() or None)


class AddNoteView(ui.View):
    """Under the "Planned ..." confirmation: the note left the form to make room for the duration."""

    def __init__(self, cog: Any, session_id: int, current: str | None) -> None:
        super().__init__(timeout=900)
        self.cog, self.session_id, self.current = cog, session_id, current
        self.note.label = "Edit the note" if current else "Add a note"

    @ui.button(label="Add a note", emoji="📝", style=discord.ButtonStyle.secondary)
    async def note(self, interaction: discord.Interaction, button: ui.Button) -> None:
        s = await self.cog.bot.db.get_planned(self.session_id)
        await interaction.response.send_modal(NoteModal(self.cog, self.session_id, s.note if s else self.current))
