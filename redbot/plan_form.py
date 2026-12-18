"""Planning an event: a private date picker first, then a short form (Dominik picked design C, 2026-12-18).

Discord forms (modals) have no date picker, can't check anything before they close, and their menus hold at most
25 entries (the old form's Day list reached only 25 days ahead and its Time list started at 10:00). So "Plan an
event" first shows a private message with a picture of the month (past days dimmed, a dot on days that already
have events, the picked day in red) and four menus: month (the next 12), day (a Discord menu holds 25 entries, so
in a month with more days left the last entry "More days: 25-31 →" switches to the rest), hour (00-23, 24-hour
clock) and minutes (5-minute steps). Nothing can be mistyped, and
a time that has already passed is caught right there, before the form opens. "Next" opens the form with what can't
be wrong: game, duration, reminder and the note. "Change date or time" moves an event with the same picker.
"""

from __future__ import annotations

import calendar
import io
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import discord
from discord import ui

from .month_image import MONTH_NAMES, render_month_png
from .timeparse import TimeParseError, check_future, zone_label

PICKER_FILE = "month.png"
PICKER_MONTHS = 12
DAY_MENU_MAX = 25   # entries a Discord menu can hold
MINUTES = list(range(0, 60, 5))  # Dominik 2026-12-18: 5-minute steps (12 entries)
DEFAULT_TIME = "20:00"
WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
COLOR = 0xFF4B55


@dataclass
class FormValues:
    """What a member picked and entered, so the picker and form can be reopened filled in."""
    game: str = ""
    day: str | None = None      # ISO date picked in the date picker
    time: str = DEFAULT_TIME    # "HH:MM"
    note: str = ""
    slots: str = "none"         # only set from /event (the form has no room for it)
    remind: bool = False        # DM everyone signed up shortly before the start
    hours: str = "2"            # duration
    session_id: int | None = None  # set when an existing event is moved ("Change date or time")
    note_id: int | None = None     # set when a blackboard note is planned: everyone in it gets signed up


DURATIONS = ["1", "2", "3", "4", "5", "6", "7", "8", "10", "12"]


def duration_options(selected: str) -> list[discord.SelectOption]:
    """The duration list; an event's own duration (e.g. 9 hours via /event) is added so it is kept."""
    hours = DURATIONS if selected in DURATIONS else sorted([*DURATIONS, selected], key=float)
    return [discord.SelectOption(label=f"{h} hour{'s' if h != '1' else ''}", value=h, default=h == selected)
            for h in hours]


def start_of(values: FormValues, tz: ZoneInfo) -> datetime:
    """The picked day and time as a moment in the member's time zone."""
    hour, minute = map(int, values.time.split(":"))
    return datetime.combine(date.fromisoformat(values.day), time(hour, minute), tz)


def spelled_out(when: datetime) -> str:
    """'Monday, 14 June 2027 at 20:30': weekday, month and year, so the date can't be misread."""
    return f"{WEEKDAY_NAMES[when.weekday()]}, {when.day} {MONTH_NAMES[when.month - 1]} {when.year} at {when:%H:%M}"


class DatePicker(ui.LayoutView):
    """The private date picker. Each pick redraws the month picture; "Next" opens the form (or moves the event).
    Lives as long as the message (15 minutes), it isn't needed after a restart: "Plan an event" opens a new one."""

    def __init__(self, cog: Any, values: FormValues, tz: ZoneInfo, today: date, busy: set[date],
                 error: str | None = None) -> None:
        super().__init__(timeout=900)
        self.cog, self.values, self.tz, self.today, self.busy, self.error = cog, values, tz, today, busy, error
        self.months = [_add_months(today.replace(day=1), i) for i in range(PICKER_MONTHS)]
        picked = date.fromisoformat(values.day) if values.day else None
        last = _month_end(self.months[-1])
        self.picked = picked if picked and today <= picked <= last else None
        self.month = (self.picked or today).replace(day=1)
        # A Discord menu holds 25 entries and a month has up to 31 days (Dominik picked option 1, 2026-12-18): if
        # more days are left, the Day menu shows the first 24 plus "More days: 25-31 →", which switches it to the
        # rest (with "← Back"). more=True: the second view.
        self.more = bool(self.picked and self.picked not in self._first_days())
        hour, minute = map(int, (values.time or DEFAULT_TIME).split(":"))
        self.hour, self.minute = hour, minute
        self.build()

    @property
    def moving(self) -> bool:
        return self.values.session_id is not None

    def png(self) -> bytes:
        return render_month_png(self.month.year, self.month.month, self.today, self.picked, self.busy,
                                zone_label(self.tz))

    def _days(self) -> list[date]:
        """The days of the shown month that can still be picked."""
        return [d for d in (self.month + timedelta(days=n) for n in range(31))
                if d.month == self.month.month and d >= self.today]

    def _first_days(self) -> list[date]:
        days = self._days()
        return days if len(days) <= DAY_MENU_MAX else days[:DAY_MENU_MAX - 1]

    def file(self) -> discord.File:
        return discord.File(io.BytesIO(self.png()), filename=PICKER_FILE)

    def picked_values(self) -> FormValues:
        v = self.values
        return FormValues(game=v.game, day=self.picked.isoformat() if self.picked else None,
                          time=f"{self.hour:02d}:{self.minute:02d}", note=v.note, slots=v.slots, remind=v.remind,
                          hours=v.hours, session_id=v.session_id, note_id=v.note_id)

    def build(self) -> None:
        self.clear_items()
        zone = zone_label(self.tz)
        head = "-# CHANGE DATE OR TIME" if self.moving else "-# PLAN AN EVENT"
        if self.values.game:
            head += f" · {discord.utils.escape_markdown(self.values.game)}"
        if self.picked:
            when = datetime.combine(self.picked, time(self.hour, self.minute))
            line = f"Picked: **{spelled_out(when)}** ({zone})"
        else:
            line = f"Pick the month and the day, then the time ({zone})."
        if self.error:
            line = f"⚠️ **{self.error}**\n" + line
        container = ui.Container(accent_colour=COLOR)
        container.add_item(ui.TextDisplay(f"{head}\n## 📅 When is it?\n{line}"))
        container.add_item(ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{PICKER_FILE}",
                                                                    description="Month calendar")))

        month = ui.Select(placeholder="Month", options=[
            discord.SelectOption(label=f"{MONTH_NAMES[m.month - 1]} {m.year}", value=m.isoformat(),
                                 default=m == self.month) for m in self.months])
        month.callback = self._on_month
        container.add_item(ui.ActionRow(month))

        days, first = self._days(), self._first_days()
        rest = days[len(first):]
        shown = rest if self.more and rest else first
        options = [discord.SelectOption(label=f"{d.day} · {WEEKDAY_NAMES[d.weekday()]}"
                                        + (" · today" if d == self.today else ""),
                                        value=d.isoformat(), default=d == self.picked) for d in shown]
        if rest and shown is first:
            options.append(discord.SelectOption(label=f"More days: {rest[0].day}-{rest[-1].day} →", value="more"))
        elif rest:
            options.insert(0, discord.SelectOption(label=f"← Back to {first[0].day}-{first[-1].day}", value="back"))
        day = ui.Select(placeholder="Day", options=options)
        day.callback = self._on_day
        container.add_item(ui.ActionRow(day))

        hour = ui.Select(placeholder="Hour", options=[
            discord.SelectOption(label=f"{h} hr", value=str(h), default=h == self.hour) for h in range(24)])
        hour.callback = self._on_hour
        container.add_item(ui.ActionRow(hour))
        minutes = sorted({*MINUTES, self.minute})
        minute = ui.Select(placeholder="Minutes", options=[
            discord.SelectOption(label=f"{m} min", value=str(m), default=m == self.minute)
            for m in minutes])
        minute.callback = self._on_minute
        container.add_item(ui.ActionRow(minute))

        go = ui.Button(label="Move it" if self.moving else "Next: game and details",
                       emoji="🗓️" if self.moving else "➡️", style=discord.ButtonStyle.primary,
                       disabled=self.picked is None)
        go.callback = self._on_next
        cancel = ui.Button(label="Cancel", style=discord.ButtonStyle.secondary)
        cancel.callback = self._on_cancel
        container.add_item(ui.ActionRow(go, cancel))
        self.add_item(container)

    async def refresh(self, interaction: discord.Interaction) -> None:
        self.build()
        await interaction.response.edit_message(view=self, attachments=[self.file()])

    @staticmethod
    def _value(interaction: discord.Interaction) -> str:
        return ((interaction.data or {}).get("values") or [""])[0]

    async def _on_month(self, interaction: discord.Interaction) -> None:
        self.month = date.fromisoformat(self._value(interaction))
        if self.picked and self.picked.replace(day=1) != self.month:
            self.picked = None  # a day of another month would be confusing under this month's picture
        self.more = bool(self.picked and self.picked not in self._first_days())
        self.error = None
        await self.refresh(interaction)

    async def _on_day(self, interaction: discord.Interaction) -> None:
        value = self._value(interaction)
        if value in ("more", "back"):  # switch the Day menu to the other days of the month
            self.more = value == "more"
        else:
            self.picked = date.fromisoformat(value)
        self.error = None
        await self.refresh(interaction)

    async def _on_hour(self, interaction: discord.Interaction) -> None:
        self.hour, self.error = int(self._value(interaction)), None
        await self.refresh(interaction)

    async def _on_minute(self, interaction: discord.Interaction) -> None:
        self.minute, self.error = int(self._value(interaction)), None
        await self.refresh(interaction)

    async def _on_next(self, interaction: discord.Interaction) -> None:
        values = self.picked_values()
        if values.day is None:
            self.error = "Please pick a day first."
            await self.refresh(interaction)
            return
        start = start_of(values, self.tz)
        try:
            check_future(start, datetime.now(self.tz))
        except TimeParseError:  # caught before the form opens, nothing to retype
            self.error = f"{spelled_out(start)} has already passed. Pick a later time or another day."
            await self.refresh(interaction)
            return
        if self.moving:
            await self.cog.reschedule(interaction, values.session_id, start, float(values.hours))
        else:
            await interaction.response.send_modal(PlanModal(self.cog, values, tz=self.tz))

    async def _on_cancel(self, interaction: discord.Interaction) -> None:
        done = ui.LayoutView()
        done.add_item(ui.TextDisplay("Cancelled, nothing was changed." if self.moving
                                     else "Cancelled, nothing was planned."))
        await interaction.response.edit_message(view=done, attachments=[])
        self.stop()


def _month_end(first: date) -> date:
    return first.replace(day=calendar.monthrange(first.year, first.month)[1])


def _add_months(first: date, months: int) -> date:
    month = first.month - 1 + months
    return date(first.year + month // 12, month % 12 + 1, 1)


class PlanModal(ui.Modal):
    """The form after the date picker: only what can't be wrong (game, duration, reminder, note)."""

    def __init__(self, cog: Any, values: FormValues, tz: ZoneInfo | None = None) -> None:
        super().__init__(title="Plan an event", timeout=900)
        self.cog = cog
        tz = tz or cog.tz
        self.form = values
        when = spelled_out(start_of(values, tz)) if values.day else "no day picked"
        # A form holds at most 5 items: the picked date (text), game, duration, reminder, note.
        self.add_item(ui.TextDisplay(f"📅 **{when}** ({zone_label(tz)})\n"
                                     "-# Wrong day? Close this form and pick again above."))
        self.game = ui.TextInput(max_length=100, placeholder="e.g. World of Warcraft", default=values.game or None)
        self.hours = ui.Select(options=duration_options(values.hours or "2"))
        self.remind = ui.Checkbox(default=values.remind)
        self.note = ui.TextInput(required=False, max_length=150, placeholder="e.g. raid, need a healer",
                                 default=values.note or None)
        self.add_item(ui.Label(text="Game", component=self.game))
        self.add_item(ui.Label(text="Duration", description="About how long it goes", component=self.hours))
        self.add_item(ui.Label(text="🔔 Reminder", description="DM everyone signed up shortly before it starts",
                               component=self.remind))
        self.add_item(ui.Label(text="Note", description="Optional", component=self.note))

    def values(self) -> FormValues:
        v = self.form
        return FormValues(game=self.game.value.strip(), day=v.day, time=v.time, note=self.note.value.strip(),
                          slots=v.slots, remind=bool(self.remind.value), hours=(self.hours.values or [v.hours])[0],
                          session_id=v.session_id, note_id=v.note_id)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.plan_from_form(interaction, self.values())


class FixItView(ui.View):
    """Under an error message: reopens the date picker with everything the member already entered."""

    def __init__(self, cog: Any, values: FormValues, error: str | None = None) -> None:
        super().__init__(timeout=900)
        self.cog = cog
        self.form_values = values
        self.error = error

    @ui.button(label="Fix it", emoji="✏️", style=discord.ButtonStyle.primary)
    async def fix(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await self.cog.open_picker(interaction, self.form_values, error=self.error, edit=True)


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

    def __init__(self, cog: Any, guess: str, values: FormValues | None = None) -> None:
        super().__init__(timeout=600)
        self.cog = cog
        self.guess = guess
        self.form_values = values or FormValues()  # e.g. the game of a blackboard note, kept for the picker
        self.confirm.label = f"Yes, {zone_title(guess)}"[:80]
        zones = [z for z, _ in COMMON_ZONES]
        if guess not in zones:
            zones.insert(0, guess)
        self.other.options = [discord.SelectOption(label=zone_title(z)[:100], value=z) for z in zones[:25]]

    async def _pick(self, interaction: discord.Interaction, zone: str) -> None:
        await self.cog.bot.db.set_user_timezone(interaction.user.id, zone)
        await self.cog.open_picker(interaction, self.form_values, edit=True)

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
    """Under the "Planned ..." confirmation: move it to another date or time, and add or edit the note."""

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
