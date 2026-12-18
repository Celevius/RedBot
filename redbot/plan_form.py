"""The "Plan an event" form: date and time are typed, then checked by the bot.

Discord forms (modals) have no date picker, can't check anything before they close, and their dropdowns hold at
most 25 entries (the old Day list reached only 25 days ahead, the Time list started at 10:00). So the date and time
are typed (any day up to 400 days ahead, any minute), and read only after sending. If they can't be read, NOTHING is
saved and no default is guessed (Dominik: nobody would fix a wrong default): the member gets a "Fix it" button that
reopens the form filled in as before, with the problem written under the wrong field. A planned event says its date in full
(weekday, month, year), and the organizer can move it with "Change date or time".
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import discord
from discord import ui

from .timeparse import zone_label


@dataclass
class FormValues:
    """What a member entered, so the form can be reopened filled in."""
    game: str = ""
    date: str = ""              # as typed, e.g. "25.12." or "Friday"
    time: str = ""              # as typed, e.g. "20:00" or "8pm"
    note: str = ""
    slots: str = "none"         # only set from /event (the form has no room for it, see PlanModal)
    remind: bool = False        # DM everyone signed up shortly before the start
    hours: str = "2"            # duration
    session_id: int | None = None  # set when an existing event is moved ("Change date or time")


DURATIONS = ["1", "2", "3", "4", "5", "6", "7", "8", "10", "12"]
DATE_HINT = "e.g. 25.12. · 25.12.2027 · 25 Dec · Friday · tomorrow · in 3 weeks"


def duration_options(selected: str) -> list[discord.SelectOption]:
    """The duration list; an event's own duration (e.g. 9 hours via /event) is added so moving keeps it."""
    hours = DURATIONS if selected in DURATIONS else sorted([*DURATIONS, selected], key=float)
    return [discord.SelectOption(label=f"{h} hour{'s' if h != '1' else ''}", value=h, default=h == selected)
            for h in hours]


def form_values_for(when: datetime) -> tuple[str, str]:
    """A moment as the form's Date and Time text, e.g. ("25.12.2026", "20:00")."""
    return f"{when:%d.%m.%Y}", f"{when:%H:%M}"


class PlanModal(ui.Modal):
    def __init__(self, cog: Any, values: FormValues | None = None, tz: ZoneInfo | None = None,
                 error: str | None = None, error_field: str = "date") -> None:
        """tz: the member's own time zone (/timezone), else the server's. error: why the last try wasn't saved,
        shown in place of the hint under the wrong field ("date" or "time"; a form holds only 5 items, so there's
        no room for a separate line). With values.session_id the form moves that event and only asks for date,
        time and duration."""
        v = values or FormValues()
        moving = v.session_id is not None
        super().__init__(title="Change date or time" if moving else "Plan an event", timeout=900)
        self.cog = cog
        tz = tz or cog.tz
        self.form = v
        self.game = ui.TextInput(max_length=100, placeholder="e.g. World of Warcraft", default=v.game or None)
        self.date = ui.TextInput(max_length=40, placeholder="e.g. 25.12. or Friday", default=v.date or None)
        self.time = ui.TextInput(max_length=20, placeholder="e.g. 20:00 or 8pm", default=v.time or None)
        self.hours = ui.Select(options=duration_options(v.hours or "2"))
        self.remind = ui.Checkbox(default=v.remind)
        zone = (f"In your time zone: {zone_label(tz)}" if tz.key != cog.tz.key
                else f"In {zone_label(tz)}. Other zone? Use /timezone")
        # A form holds at most 5 fields. Dominik's picks: the reminder checkbox took the place of "Max. players"
        # (still /event slots), and the duration took the place of the note (added with a button after planning,
        # or /event note). Values set via /event survive "Fix it".
        if not moving:
            self.add_item(ui.Label(text="Game", component=self.game))
        date_hint, time_hint = DATE_HINT, f"{zone} · e.g. 20:00, 8pm"
        problem = f"⚠️ {error.replace('`', '')}"[:100] if error else None
        self.add_item(ui.Label(text="Date", description=problem if problem and error_field != "time" else date_hint,
                               component=self.date))
        self.add_item(ui.Label(text="Time", description=problem if problem and error_field == "time" else time_hint,
                               component=self.time))
        self.add_item(ui.Label(text="Duration", description="About how long it goes", component=self.hours))
        if not moving:
            self.add_item(ui.Label(text="🔔 Reminder", description="DM everyone signed up shortly before it starts",
                                   component=self.remind))

    def values(self) -> FormValues:
        v = self.form
        moving = v.session_id is not None
        return FormValues(game=v.game if moving else self.game.value.strip(), date=self.date.value.strip(),
                          time=self.time.value.strip(), note=v.note, slots=v.slots,
                          remind=v.remind if moving else bool(self.remind.value),
                          hours=(self.hours.values or [v.hours or "2"])[0], session_id=v.session_id)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.plan_from_form(interaction, self.values())


class FixItView(ui.View):
    """Under an error message: reopens the form with everything the member already entered and the problem on
    top."""

    def __init__(self, cog: Any, values: FormValues, error: str | None = None, error_field: str = "date") -> None:
        super().__init__(timeout=900)
        self.cog = cog
        self.form_values = values
        self.error, self.error_field = error, error_field

    @ui.button(label="Fix it", emoji="✏️", style=discord.ButtonStyle.primary)
    async def fix(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await interaction.response.send_modal(PlanModal(self.cog, self.form_values,
                                                        tz=await self.cog.user_tz(interaction.user.id),
                                                        error=self.error, error_field=self.error_field))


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
    """Under the "Planned ..." confirmation: move it if the date was misread, and add a note (the note left the
    form to make room for the duration)."""

    def __init__(self, cog: Any, session_id: int, current: str | None) -> None:
        super().__init__(timeout=900)
        self.cog, self.session_id, self.current = cog, session_id, current
        self.note.label = "Edit the note" if current else "Add a note"

    @ui.button(label="Change date or time", emoji="🗓️", style=discord.ButtonStyle.primary)
    async def move(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await self.cog.open_move_form(interaction, self.session_id)

    @ui.button(label="Add a note", emoji="📝", style=discord.ButtonStyle.secondary)
    async def note(self, interaction: discord.Interaction, button: ui.Button) -> None:
        s = await self.cog.bot.db.get_planned(self.session_id)
        await interaction.response.send_modal(NoteModal(self.cog, self.session_id, s.note if s else self.current))
