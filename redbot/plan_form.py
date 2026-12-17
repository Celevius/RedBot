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


class PlanModal(ui.Modal, title="Plan a session"):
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
        self.note = ui.TextInput(required=False, max_length=150, placeholder="e.g. raid, need a healer",
                                 default=v.note or None)
        # A form holds at most 5 fields, so the reminder checkbox took the place of "Max. players"
        # (still available as /session slots). A limit set there survives "Fix it".
        self.slots_value = v.slots
        self.remind = ui.Checkbox(default=v.remind)
        self.add_item(ui.Label(text="Game", component=self.game))
        self.add_item(ui.Label(text="Day", component=self.day))
        self.add_item(ui.Label(text="Time", description=(f"In your time zone: {zone_label(tz)}" if tz.key != cog.tz.key
                                            else f"In {zone_label(tz)}. Other zone? Use /timezone"), component=self.time))
        self.add_item(ui.Label(text="Note (optional)", component=self.note))
        self.add_item(ui.Label(text="🔔 Reminder", description="DM everyone signed up shortly before it starts",
                               component=self.remind))

    def values(self) -> FormValues:
        return FormValues(game=self.game.value.strip(), day=(self.day.values or [None])[0],
                          time=(self.time.values or [DEFAULT_TIME])[0], note=self.note.value.strip(),
                          slots=self.slots_value, remind=bool(self.remind.value))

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
