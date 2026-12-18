"""Planned sessions (/session), the session calendar, reminders and Discord events. Settings: /redbot sessions."""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands, tasks

from ..board import NO_PING, RESOLVE_MENTIONS, get_text_channel, card_game
from .. import nice
from ..calendar_image import CalendarEntry, render_calendar_png
from ..members import display_names
from ..db import PlannedSession
from ..server_cards import server_status_line
from ..planner import (CALENDAR_FILE, my_events_picker, render_all_upcoming, render_calendar, render_session_card,
                       view_hash)
from ..plan_form import (AddNoteView, DatePicker, FixItView, FormValues, ZonePickView, guess_zone, start_of,
                         zone_question)
from ..timeparse import TimeParseError, all_zones, check_future, find_zone, parse_when, zone_label
from ..journal import JournalEvent, JournalView, RangeError, date_range, journal_csv as build_journal_csv
from .playing import NOT_IN_SERVER

log = logging.getLogger(__name__)

DEFAULT_SESSION_HOURS = 2
LOOP_SECONDS = 30
NEEDED_PERMISSIONS = (("View Channel", "view_channel"), ("Send Messages", "send_messages"),
                      ("Embed Links", "embed_links"), ("Read Message History", "read_message_history"))
CALENDAR_PERMISSIONS = NEEDED_PERMISSIONS + (("Attach Files", "attach_files"),)  # the calendar picture
IMPORTED_CHANGE = "This event comes from Raid-Helper. Change or cancel it there, the calendar follows within a few minutes."


async def check_channel(bot, guild: discord.Guild | None, channel_id: int,
                        needed=NEEDED_PERMISSIONS) -> tuple[Any, str | None]:
    """The text channel if the bot can post there, else (None, a message saying what to fix)."""
    if guild is None:
        return None, NOT_IN_SERVER
    target = await get_text_channel(bot, channel_id)
    if target is None:
        return None, (f"I can't see <#{channel_id}>. Give my role (or me) **View Channel** there "
                      "(channel settings → Permissions), then try again.")
    perms = target.permissions_for(guild.me)
    missing = [label for label, attr in needed if not getattr(perms, attr)]
    if missing:
        return None, (f"I'm missing these permissions in {target.mention}: **{', '.join(missing)}**. "
                      "Add them for my role in the channel settings → Permissions, then run this again.")
    return target, None


def _png_file(png: bytes) -> discord.File:
    return discord.File(io.BytesIO(png), filename=CALENDAR_FILE)


class Sessions(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        self._locks: dict[int, asyncio.Lock] = {}
        self._warned: dict[int, set[str]] = {}  # problems already logged per server

    @property
    def tz(self) -> ZoneInfo:
        """The server's time zone (TIMEZONE)."""
        return ZoneInfo(self.bot.config.timezone)

    async def user_tz(self, user_id: int) -> ZoneInfo:
        """The member's own time zone from /timezone, else the server's. Used for what they type or pick and for
        their private calendar; everything public uses Discord timestamps."""
        zone = await self.bot.db.get_user_timezone(user_id)
        if zone:
            try:
                return ZoneInfo(zone)
            except (KeyError, ValueError):
                pass
        return self.tz

    async def open_plan_form(self, interaction: discord.Interaction, values: FormValues | None = None) -> None:
        """The "Plan a session" form. The very first time, the member is asked for their time zone first.
        values: prefilled, e.g. from a blackboard note."""
        values = values or FormValues()
        if await self.bot.db.get_user_timezone(interaction.user.id) is None:
            guess = guess_zone(interaction.locale, self.tz.key)
            await interaction.response.send_message(zone_question(guess), view=ZonePickView(self, guess, values),
                                                    ephemeral=True)
            return
        await self.open_picker(interaction, values)

    async def open_picker(self, interaction: discord.Interaction, values: FormValues, error: str | None = None,
                          edit: bool = False) -> None:
        """The private date picker (design C). edit=True turns the message the button was on into the picker."""
        tz = await self.user_tz(interaction.user.id)
        busy: set = set()
        if interaction.guild_id is not None:
            busy = {datetime.fromtimestamp(s.starts_at, tz).date()
                    for s in await self.bot.db.upcoming_planned(interaction.guild_id, time.time())
                    if s.id != values.session_id}
        view = DatePicker(self, values, tz, datetime.now(tz).date(), busy, error)
        file = await asyncio.to_thread(view.file)
        if edit:
            await interaction.response.edit_message(content=None, view=view, attachments=[file])
        else:
            await interaction.response.send_message(view=view, file=file, ephemeral=True)

    # ------------------------------------------------------------------ /timezone
    @app_commands.command(name="timezone", description="Set your time zone for planning events")
    @app_commands.describe(zone="e.g. Europe/London, London, Scotland. Leave empty to see yours, 'reset' for server time")
    async def timezone_command(self, interaction: discord.Interaction,
                               zone: app_commands.Range[str, 1, 60] | None = None) -> None:
        uid = interaction.user.id
        if zone and zone.strip().lower() in ("reset", "server", "default"):
            await self.bot.db.set_user_timezone(uid, self.tz.key)  # saved, so the form doesn't ask again
            await interaction.response.send_message(
                f"Back to server time ({zone_label(self.tz)}) for planning.", ephemeral=True)
            return
        if zone:
            found = find_zone(zone)
            if not found:
                await interaction.response.send_message(
                    f"I don't know the time zone **{discord.utils.escape_markdown(zone)}**. Pick one from the list "
                    "while typing, e.g. `Europe/London`.", ephemeral=True)
                return
            await self.bot.db.set_user_timezone(uid, found)
        tz = await self.user_tz(uid)
        now = datetime.now(tz)
        own = tz.key != self.tz.key
        await interaction.response.send_message(
            (f"Your time zone: **{zone_label(tz, now)}** (`{tz.key}`), it's {now:%H:%M} there.\n"
             if own else f"You use server time: **{zone_label(tz, now)}**, it's {now:%H:%M}.\n")
            + "Times you type in `/event` or pick in **Plan an event**, and your `/events` calendar, use it. "
            "Everyone always *sees* event times in their own time zone anyway (Discord shows them that way)."
            + ("" if own else "\n-# Somewhere else? `/timezone zone:Europe/London`"), ephemeral=True)

    @timezone_command.autocomplete("zone")
    async def _zone_autocomplete(self, interaction: discord.Interaction, current: str):
        wanted = current.strip().lower().replace(" ", "_")
        zones = all_zones()
        hits = [z for z in zones if wanted in z.lower()] if wanted else ["Europe/London", "Europe/Berlin", "UTC"]
        hits.sort(key=lambda z: (not z.split("/")[-1].lower().startswith(wanted), z))
        return [app_commands.Choice(name=z.replace("_", " "), value=z) for z in hits[:25]]

    async def cog_load(self) -> None:
        self.loop.start()

    async def cog_unload(self) -> None:
        self.loop.cancel()

    # ------------------------------------------------------------------ /session
    @app_commands.command(name="event", description="Plan a gaming event, others can sign up")
    @app_commands.describe(
        game="What do you want to play?",
        when="When? e.g. 'Friday 20:00', 'tomorrow 19:30', '24.12. 18:00', '20:00' (server time)",
        note="Optional: e.g. 'raid, need a healer'",
        slots="Optional: max. number of players",
        hours="About how long (default 2 hours)",
        reminder="DM everyone who signs up a reminder shortly before it starts (default: no)",
    )
    async def session(self, interaction: discord.Interaction, game: app_commands.Range[str, 1, 100],
                      when: app_commands.Range[str, 1, 60], note: app_commands.Range[str, 1, 150] | None = None,
                      slots: app_commands.Range[int, 1, 100] | None = None,
                      hours: app_commands.Range[int, 1, 12] | None = None, reminder: bool = False) -> None:
        await self.plan(interaction, game, when, note, slots, hours, remind=reminder)

    @session.autocomplete("game")
    async def _game_autocomplete(self, interaction: discord.Interaction, current: str):
        playing = self.bot.get_cog("Playing")
        return await playing.game_autocomplete(interaction, current) if playing else []

    async def plan(self, interaction: discord.Interaction, game: str, when: str | datetime, note: str | None,
                   slots: int | None, hours: int | None, remind: bool = False, note_id: int | None = None) -> None:
        """when: what was typed in /session, or the moment picked in the form.
        note_id: the blackboard note this event comes from (everyone in it is signed up)."""
        if interaction.guild_id is None:
            await interaction.response.send_message("This only works inside a server.", ephemeral=True)
            return
        gid = interaction.guild_id
        channel_id = await self.bot.db.get_setting(gid, "sessions_channel_id")
        if not channel_id:
            await interaction.response.send_message(
                "There is no events channel yet. An admin can pick one with `/redbot events channel`.",
                ephemeral=True)
            return
        tz = await self.user_tz(interaction.user.id)
        try:
            if isinstance(when, datetime):
                start = check_future(when, datetime.now(timezone.utc).astimezone(tz))
            else:
                start = parse_when(when, datetime.now(timezone.utc), tz)
        except TimeParseError as e:
            # Not a dead end: "Fix it" opens the form again with everything filled in.
            values = FormValues(game=game, note=note or "", slots=str(slots) if slots else "none", remind=remind,
                                hours=str(hours or DEFAULT_SESSION_HOURS), note_id=note_id)
            if isinstance(when, datetime):
                local_when = when.astimezone(tz)
                values.day, values.time = local_when.date().isoformat(), f"{local_when:%H:%M}"
            await self._offer_fix(interaction, values, str(e))
            return
        await interaction.response.defer(ephemeral=True)
        resolved = await self.bot.resolver.resolve(game)
        starts_at = start.timestamp()
        ends_at = starts_at + (hours or DEFAULT_SESSION_HOURS) * 3600
        planned = await self.bot.db.create_planned(gid, interaction.user.id, resolved.game_key,
                                                   resolved.display_name, note, starts_at, ends_at, slots,
                                                   remind=remind)
        log.info("%s planned %s for %s (event %s)", interaction.user, resolved.display_name,
                 start.isoformat(), planned.id)
        blackboard = self.bot.get_cog("Blackboard")
        from_note = await blackboard.note_planned(note_id, planned) if note_id and blackboard else ""
        event_note = await self._create_event(planned, channel_id)
        await self.sync_calendar(gid)
        if not isinstance(when, datetime) and await self.bot.db.get_user_timezone(interaction.user.id) is None:
            event_note += f"\n-# I read the time as {zone_label(tz)}. Somewhere else? Set it with `/timezone`."
        reminder_note = (f" 🔔 Everyone who signs up gets a DM {self.bot.config.session_reminder_minutes} "
                         "minutes before it starts." if remind else "")
        await interaction.followup.send(
            f"Planned **{resolved.display_name}** for <t:{int(starts_at)}:F> (<t:{int(starts_at)}:R>). "
            f"You're signed up. It's in the calendar in <#{channel_id}>." + from_note + reminder_note + event_note
            + "\n-# Not the day you meant? Press **Change date or time**.",
            view=AddNoteView(self, planned.id, note), ephemeral=True)

    async def _offer_fix(self, interaction: discord.Interaction, values: FormValues, error: str) -> None:
        """Nothing is saved: the member gets the reason and a button that reopens the date picker filled in."""
        await interaction.response.send_message(
            f"⚠️ {error}\n**Nothing was saved.** Press **Fix it** to pick the date and time.",
            view=FixItView(self, values, error), ephemeral=True)

    async def plan_from_form(self, interaction: discord.Interaction, values: FormValues) -> None:
        if not values.day:
            await self._offer_fix(interaction, values, "Please pick a day.")
            return
        slots = None if values.slots == "none" else int(values.slots)
        await self.plan(interaction, values.game, start_of(values, await self.user_tz(interaction.user.id)),
                        values.note or None, slots, int(values.hours), remind=values.remind, note_id=values.note_id)

    # ------------------------------------------------------------------ moving an event
    async def _movable(self, interaction: discord.Interaction, session_id: int) -> PlannedSession | None:
        """The event, if it can still be moved by this member; otherwise answers and returns None."""
        s = await self.bot.db.get_planned(session_id)
        if s is None or s.guild_id != interaction.guild_id or s.status != "planned" or s.ends_at <= time.time():
            await interaction.response.send_message("That event doesn't exist any more or is already over.",
                                                    ephemeral=True)
            return None
        if s.imported:
            await interaction.response.send_message(IMPORTED_CHANGE, ephemeral=True)
            return None
        if not self._can_cancel(interaction, s):
            await interaction.response.send_message("Only the organizer or an admin can move this event.",
                                                    ephemeral=True)
            return None
        return s

    async def open_move_form(self, interaction: discord.Interaction, session_id: int) -> None:
        """ "Change date or time": the date picker, set to the event's current date and time."""
        s = await self._movable(interaction, session_id)
        if s is None:
            return
        when = datetime.fromtimestamp(s.starts_at, await self.user_tz(interaction.user.id))
        values = FormValues(game=s.game_name, day=when.date().isoformat(), time=f"{when:%H:%M}", note=s.note or "",
                            remind=s.remind, hours=f"{(s.ends_at - s.starts_at) / 3600:g}", session_id=s.id)
        await self.open_picker(interaction, values)

    async def reschedule(self, interaction: discord.Interaction, session_id: int, start: datetime,
                         hours: float) -> None:
        s = await self._movable(interaction, session_id)
        if s is None:
            return
        await interaction.response.defer(ephemeral=True)
        starts_at = start.timestamp()
        ends_at = starts_at + hours * 3600
        moved = abs(starts_at - s.starts_at) >= 60
        # reminded=0: the reminder DM goes out again before the new start.
        await self.bot.db.update_planned(s.id, starts_at=starts_at, ends_at=ends_at, reminded=0)
        if moved:
            await self.bot.db.log_event(s.id, interaction.user.id, "moved", str(int(starts_at)))
        log.info("%s moved event %s (%s) to %s", interaction.user, s.id, s.game_name, start.isoformat())
        s = await self.bot.db.get_planned(s.id)
        await self._move_event(s)
        await self.sync_calendar(s.guild_id)
        told = 0
        if moved:
            signups = await self.bot.db.signups(s.id)
            for uid in {*signups.get("going", []), *signups.get("maybe", [])} - {interaction.user.id}:
                told += await self._dm(uid, f"🗓️ **{s.game_name}** was moved to <t:{int(starts_at)}:F> "
                                            f"(<t:{int(starts_at)}:R>). You're still signed up.")
        await interaction.followup.send(
            f"🗓️ **{discord.utils.escape_markdown(s.game_name)}** is now on <t:{int(starts_at)}:F> "
            f"(<t:{int(starts_at)}:R>), about {hours:g} hour{'s' if hours != 1 else ''}."
            + (f" I sent a DM to {told} member{'s' if told != 1 else ''} who signed up." if told else ""),
            view=AddNoteView(self, s.id, s.note), ephemeral=True)

    async def set_note(self, interaction: discord.Interaction, session_id: int, note: str | None) -> None:
        """From the "Add a note" button under the confirmation (organizer only)."""
        s = await self.bot.db.get_planned(session_id)
        if s is None or s.guild_id != interaction.guild_id or s.status != "planned":
            await interaction.response.send_message("That event doesn't exist any more.", ephemeral=True)
            return
        if s.imported:
            await interaction.response.send_message(IMPORTED_CHANGE, ephemeral=True)
            return
        if interaction.user.id != s.organizer_id and not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("Only the organizer or an admin can change the note.",
                                                    ephemeral=True)
            return
        await self.bot.db.update_planned(s.id, note=note)
        await interaction.response.send_message(
            f"📝 Note saved: {discord.utils.escape_markdown(note)}" if note else "📝 Note removed.", ephemeral=True)
        await self.sync_calendar(s.guild_id)
        await self._update_event_description(await self.bot.db.get_planned(s.id))

    @app_commands.command(name="events", description="Show the upcoming planned events (just for you)")
    async def sessions(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("This only works inside a server.", ephemeral=True)
            return
        view, png = await self.calendar(interaction.guild_id, tz=await self.user_tz(interaction.user.id))
        await interaction.response.send_message(view=view, file=_png_file(png), ephemeral=True)

    # ------------------------------------------------------------------ calendar
    async def calendar(self, guild_id: int, with_image: bool = True,
                       tz: ZoneInfo | None = None) -> tuple[discord.ui.LayoutView, bytes | None]:
        """The calendar message's components and its picture (None for the text-only fallback).
        tz: a member's own time zone for their private /sessions view; the channel calendar uses server time."""
        private = tz is not None
        tz = tz or self.tz
        now = time.time()
        planned = await self.bot.db.upcoming_planned(guild_id, now)
        signups = {s.id: await self.bot.db.signups(s.id) for s in planned}
        png = None
        if with_image:
            entries = [CalendarEntry(s.starts_at, s.ends_at, s.game_key, s.game_name,
                                     len(signups[s.id].get("going", [])), s.slots) for s in planned]
            png = await asyncio.to_thread(render_calendar_png, entries, now, tz,
                                          await nice.enabled(self.bot.db, guild_id))
        # Only online/offline here, no player count: the calendar is edited only when the status flips.
        server_lines = {s.game_key: line for s in planned
                        if (line := server_status_line(self.bot, guild_id, s.game_key, players=False))}
        return render_calendar(planned, signups, now, tz, with_image=with_image,
                               server_lines=server_lines, private=private), png

    async def sync_calendar(self, guild_id: int) -> bool:
        """Edit the calendar message in place (silently, edits never notify); post it if it's missing.

        Never raises: a calendar that can't be updated must not break /session or the sign-up buttons. Problems
        are logged once per server until they're fixed."""
        try:
            await self._sync_calendar(guild_id)
        except discord.HTTPException as e:
            self._warn_once(guild_id, f"http:{e.status}:{getattr(e, 'code', 0)}",
                            "Could not update the event calendar in server %s: %s. Check my permissions in the "
                            "events channel (View Channel, Send Messages, Embed Links, Attach Files, Read Message "
                            "History).", guild_id, e)
            return False
        # Working again: warn again if it breaks later.
        self._warned[guild_id] = {k for k in self._warned.get(guild_id, set()) if not k.startswith("http:")}
        return True

    def _warn_once(self, guild_id: int, key: str, msg: str, *args) -> None:
        keys = self._warned.setdefault(guild_id, set())
        if key not in keys:
            keys.add(key)
            log.warning(msg, *args)

    async def _sync_calendar(self, guild_id: int) -> None:
        lock = self._locks.setdefault(guild_id, asyncio.Lock())
        async with lock:
            channel_id = await self.bot.db.get_setting(guild_id, "sessions_channel_id")
            if not channel_id:
                return
            channel = await get_text_channel(self.bot, channel_id)
            if channel is None:
                self._warn_once(guild_id, "channel", "Events channel %s in server %s is gone or hidden from me",
                                channel_id, guild_id)
                return
            me = getattr(channel.guild, "me", None)
            can_attach = me is None or channel.permissions_for(me).attach_files
            if can_attach:
                self._warned.get(guild_id, set()).discard("attach")
            else:
                self._warn_once(guild_id, "attach", "No Attach Files permission in #%s (server %s): showing the "
                                "event calendar as text. Give my role Attach Files there for the calendar picture.",
                                channel, guild_id)
            view, png = await self.calendar(guild_id, with_image=can_attach)
            digest = ("img:" + view_hash(view) + hashlib.sha1(png).hexdigest()[:16]) if png else "txt:" + view_hash(view)
            files = [_png_file(png)] if png else []
            message_id = await self.bot.db.get_setting(guild_id, "calendar_message_id")
            if message_id and digest == await self.bot.db.get_setting(guild_id, "calendar_hash"):
                return
            if message_id:
                try:
                    await channel.get_partial_message(message_id).edit(
                        view=view, attachments=files, allowed_mentions=RESOLVE_MENTIONS)
                    await self.bot.db.set_setting(guild_id, "calendar_hash", digest)
                    return
                except discord.NotFound:
                    pass  # deleted by someone: post a new one
            # Post without pings, then edit with user mentions allowed so the names become clickable.
            kwargs = {"file": files[0]} if files else {}
            msg = await channel.send(view=view, allowed_mentions=NO_PING, silent=True, **kwargs)
            await self.bot.db.set_setting(guild_id, "calendar_message_id", msg.id)
            await msg.edit(view=view, attachments=[_png_file(png)] if png else [], allowed_mentions=RESOLVE_MENTIONS)
            await self.bot.db.set_setting(guild_id, "calendar_hash", digest)

    # ------------------------------------------------------------------ session card + buttons
    def _can_cancel(self, interaction: discord.Interaction, s: PlannedSession) -> bool:
        if interaction.user.id == s.organizer_id:
            return True
        perms = getattr(interaction.user, "guild_permissions", None)
        return bool(perms and (perms.manage_guild or perms.manage_events))

    async def _card(self, interaction: discord.Interaction, s: PlannedSession):
        signups = await self.bot.db.signups(s.id)
        ids = {s.organizer_id, *signups.get("going", []), *signups.get("maybe", [])}
        names = await display_names(self.bot, s.guild_id, ids)
        game = await card_game(self.bot, s.game_key)
        number_69 = (await nice.enabled(self.bot.db, s.guild_id)
                     and await self.bot.db.event_number(s.guild_id, s.id) == 69)
        return render_session_card(s, game, signups, names, time.time(), self._can_cancel(interaction, s),
                                   server_line=server_status_line(self.bot, s.guild_id, s.game_key),
                                   number_69=number_69)

    async def show_session(self, interaction: discord.Interaction, session_id: int) -> None:
        s = await self.bot.db.get_planned(session_id)
        if s is None or s.guild_id != interaction.guild_id:
            await interaction.response.send_message("That event doesn't exist any more.", ephemeral=True)
            return
        await interaction.response.send_message(view=await self._card(interaction, s), ephemeral=True)

    async def show_my_sessions(self, interaction: discord.Interaction) -> None:
        mine = await self.bot.db.planned_for_user(interaction.guild_id, interaction.user.id)
        view = discord.utils.MISSING
        if not mine:
            text = "You're not signed up for anything. Pick an event from the calendar to join one."
        else:
            signups = {s.id: await self.bot.db.signups(s.id) for s in mine}
            lines = []
            for s in mine:
                status = "going" if interaction.user.id in signups[s.id].get("going", []) else "maybe"
                lines.append(f"• <t:{int(s.starts_at)}:f> **{discord.utils.escape_markdown(s.game_name)}** "
                             f"({status})")
            text = ("**Your events**\n" + "\n".join(lines)
                    + "\n-# Pick one below to change your sign-up (Going, Maybe, Can't make it).")
            # Luna: once the event card is dismissed there was no way back to its buttons.
            view = my_events_picker(mine, signups, await self.user_tz(interaction.user.id))
        await interaction.response.send_message(text, view=view, ephemeral=True)

    async def show_all_upcoming(self, interaction: discord.Interaction, month: str | None = None,
                                edit: bool = False) -> None:
        """ "All upcoming": every planned event, not just the calendar's two weeks, in the member's time zone.
        month ("2027-06"): only that month (offered when there are more events than fit in one list)."""
        if interaction.guild_id is None:
            await interaction.response.send_message("This only works inside a server.", ephemeral=True)
            return
        planned = await self.bot.db.upcoming_planned(interaction.guild_id, time.time())
        signups = {s.id: await self.bot.db.signups(s.id) for s in planned}
        view = render_all_upcoming(planned, signups, time.time(), await self.user_tz(interaction.user.id), month)
        if edit:
            await interaction.response.edit_message(view=view)
        else:
            await interaction.response.send_message(view=view, ephemeral=True)

    async def handle_session_button(self, interaction: discord.Interaction, action: str, session_id: int) -> None:
        s = await self.bot.db.get_planned(session_id)
        if s is None or s.guild_id != interaction.guild_id:
            await interaction.response.send_message("That event doesn't exist any more.", ephemeral=True)
            return
        if s.status != "planned" or s.ends_at <= time.time() or s.imported:
            # Imported events have no RedBot sign-up buttons; an old card just shows the current one.
            await interaction.response.edit_message(view=await self._card(interaction, s))
            return
        uid = interaction.user.id
        if action == "going":
            signups = await self.bot.db.signups(s.id)
            going = signups.get("going", [])
            if s.slots and uid not in going and len(going) >= s.slots:
                await interaction.response.send_message(
                    f"Sorry, **{s.game_name}** is full ({s.slots} players). Press **Maybe** to be next in line "
                    "if someone drops out.", ephemeral=True)
                return
            await self.bot.db.set_signup(s.id, uid, "going")
        elif action == "maybe":
            await self.bot.db.set_signup(s.id, uid, "maybe")
        elif action == "out":
            await self.bot.db.set_signup(s.id, uid, None)
        elif action == "move":
            await self.open_move_form(interaction, s.id)
            return
        elif action == "cancel":
            if not self._can_cancel(interaction, s):
                await interaction.response.send_message("Only the organizer or an admin can cancel this.",
                                                        ephemeral=True)
                return
            await self.cancel(s, interaction.user)
            s = await self.bot.db.get_planned(s.id)
        await interaction.response.edit_message(view=await self._card(interaction, s))
        await self.sync_calendar(s.guild_id)

    async def cancel(self, s: PlannedSession, by: discord.abc.User) -> None:
        await self.bot.db.update_planned(s.id, status="cancelled")
        await self.bot.db.log_event(s.id, by.id, "cancelled")
        log.info("%s cancelled event %s (%s)", by, s.id, s.game_name)
        await self._cancel_event(s)
        signups = await self.bot.db.signups(s.id)
        for uid in {*signups.get("going", []), *signups.get("maybe", [])} - {by.id}:
            await self._dm(uid, f"**{s.game_name}** on <t:{int(s.starts_at)}:F> was cancelled by "
                                f"{discord.utils.escape_markdown(getattr(by, 'display_name', str(by)))}.")
        await self._tidy_reminders()

    async def _dm(self, user_id: int, text: str) -> bool:
        try:
            user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
            await user.send(text)
            return True
        except discord.HTTPException:  # DMs closed: nothing we can do
            return False

    # ------------------------------------------------------------------ Discord events
    async def _create_event(self, s: PlannedSession, channel_id: int) -> str:
        """Mirror the session as a Discord scheduled event (shows in the server's Events list)."""
        guild = self.bot.get_guild(s.guild_id)
        if guild is None or guild.me is None:
            return ""
        perms = guild.me.guild_permissions
        if not (getattr(perms, "create_events", False) or perms.manage_events):
            return ("\n-# Tip for admins: give my role the **Create Events** permission and events also show up "
                    "in the server's Events list.")
        channel = guild.get_channel(channel_id)
        location = f"Sign up in #{channel.name}" if channel else "Discord"
        description = self._event_description(s)
        kwargs: dict[str, Any] = {}
        game = await card_game(self.bot, s.game_key)
        image = await self._fetch_image(game.wide_picture if game else None)
        if image:
            kwargs["image"] = image
        try:
            event = await guild.create_scheduled_event(
                name=s.game_name[:100], start_time=datetime.fromtimestamp(s.starts_at, timezone.utc),
                end_time=datetime.fromtimestamp(s.ends_at, timezone.utc), entity_type=discord.EntityType.external,
                privacy_level=discord.PrivacyLevel.guild_only, location=location[:100],
                description=description[:1000], reason=f"Planned event {s.id}", **kwargs)
        except discord.HTTPException:
            log.exception("Could not create a Discord event for planned event %s", s.id)
            return "\n-# (I couldn't add it to the server's Events list, the reason is in the bot's log.)"
        await self.bot.db.update_planned(s.id, event_id=event.id)
        return " It's in the server's **Events** list too."

    async def _fetch_image(self, url: str | None) -> bytes | None:
        if not url or not self.bot.http_session:
            return None
        try:
            async with self.bot.http_session.get(url, timeout=10) as resp:
                if resp.status == 200 and resp.content_type in ("image/jpeg", "image/png", "image/gif"):
                    data = await resp.read()
                    return data if len(data) < 8_000_000 else None
        except Exception:
            log.info("Could not download event image %s", url)
        return None

    def _event_description(self, s: PlannedSession) -> str:
        return (s.note + "\n\n" if s.note else "") + ("Sign up in the event calendar to get a DM reminder before it starts."
                                                    if s.remind else "Sign up in the event calendar.")

    async def _update_event_description(self, s: PlannedSession | None) -> None:
        guild = self.bot.get_guild(s.guild_id) if s else None
        if not s or not s.event_id or guild is None:
            return
        try:
            event = guild.get_scheduled_event(s.event_id) or await guild.fetch_scheduled_event(s.event_id)
            await event.edit(description=self._event_description(s)[:1000])
        except discord.HTTPException:
            log.info("Could not update Discord event %s", s.event_id)

    async def refresh_event_pictures(self, guild_id: int, game_key: str) -> int:
        """After an admin sets a game's picture (/redbot board game-icon): put it on the Discord events already
        planned for that game. Returns how many events were updated."""
        guild = self.bot.get_guild(guild_id)
        planned = [s for s in await self.bot.db.upcoming_planned(guild_id) if s.game_key == game_key and s.event_id]
        if guild is None or not planned:
            return 0
        game = await card_game(self.bot, game_key)
        image = await self._fetch_image(game.wide_picture if game else None)
        if not image:
            return 0
        done = 0
        for s in planned:
            try:
                event = guild.get_scheduled_event(s.event_id) or await guild.fetch_scheduled_event(s.event_id)
                await event.edit(image=image)
                done += 1
            except discord.HTTPException:
                log.info("Could not change the picture of Discord event %s", s.event_id)
        return done

    async def _move_event(self, s: PlannedSession) -> None:
        guild = self.bot.get_guild(s.guild_id)
        if not s.event_id or guild is None:
            return
        try:
            event = guild.get_scheduled_event(s.event_id) or await guild.fetch_scheduled_event(s.event_id)
            await event.edit(start_time=datetime.fromtimestamp(s.starts_at, timezone.utc),
                             end_time=datetime.fromtimestamp(s.ends_at, timezone.utc))
        except discord.HTTPException:
            log.info("Could not move Discord event %s", s.event_id)

    async def _cancel_event(self, s: PlannedSession) -> None:
        guild = self.bot.get_guild(s.guild_id)
        if not s.event_id or guild is None:
            return
        try:
            event = guild.get_scheduled_event(s.event_id) or await guild.fetch_scheduled_event(s.event_id)
            await event.cancel(reason="Event cancelled")
        except discord.HTTPException:
            log.info("Could not cancel Discord event %s (already gone?)", s.event_id)

    # ------------------------------------------------------------------ reminders + refresh
    @tasks.loop(seconds=LOOP_SECONDS)
    async def loop(self) -> None:
        try:
            await self._send_reminders()
            await self._tidy_reminders()
            for gid, _ in await self.bot.db.guilds_with("sessions_channel_id"):
                await self.sync_calendar(gid)  # cheap: only edits when something changed (e.g. a day passed)
        except Exception:
            log.exception("Event calendar loop failed")

    @loop.before_loop
    async def _before_loop(self) -> None:
        await self.bot.wait_until_ready()

    async def _send_reminders(self) -> None:
        """A DM to everyone signed up, for sessions whose organizer ticked "Reminder". No channel ping, so nobody
        else gets a notification."""
        window = self.bot.config.session_reminder_minutes * 60
        for s in await self.bot.db.planned_due_for_reminder(time.time() + window):
            await self.bot.db.update_planned(s.id, reminded=1)
            if s.created_at > s.starts_at - window:
                continue  # planned at short notice: everyone just saw it, no reminder needed
            signups = await self.bot.db.signups(s.id)
            channel_id = await self.bot.db.get_setting(s.guild_id, "sessions_channel_id")
            guild = self.bot.get_guild(s.guild_id)
            where = f" on **{discord.utils.escape_markdown(guild.name)}**" if guild else ""
            base = (f"⏰ **{discord.utils.escape_markdown(s.game_name)}** starts <t:{int(s.starts_at)}:R>"
                    f" (<t:{int(s.starts_at)}:t>){where}.")
            if s.note:
                base += f"\n📝 {discord.utils.escape_markdown(s.note)}"
            if channel_id:
                base += f"\nCalendar: <#{channel_id}>"
            failed = sent = 0
            for status in ("going", "maybe"):
                for uid in signups.get(status, []):
                    text = base + ("\n-# You said maybe." if status == "maybe" else "")
                    if await self._dm(uid, text):
                        sent += 1
                    else:
                        failed += 1
            await self.bot.db.log_event(s.id, None, "reminded", str(sent))
            if failed:  # DMs closed for this server: nothing we can do, one line per session
                log.info("Reminder for event %s: %d member(s) don't accept DMs from the bot", s.id, failed)

    async def _tidy_reminders(self) -> None:
        """Reminder pings are deleted once the session is over, so the channel stays just the calendar."""
        for s in await self.bot.db.planned_finished_with_reminder():
            channel = await get_text_channel(self.bot, s.reminder_channel_id) if s.reminder_channel_id else None
            if channel is not None:
                try:
                    await channel.get_partial_message(s.reminder_message_id).delete()
                except discord.HTTPException:
                    pass
            await self.bot.db.update_planned(s.id, reminder_message_id=None)

    # ------------------------------------------------------------------ settings (/redbot sessions …)
    # ------------------------------------------------------------------ admin journal
    async def journal(self, interaction: discord.Interaction, start: str | None, end: str | None) -> None:
        """/redbot events journal: every event in a date range with who signed up, switched, dropped out, and when."""
        try:
            lo, hi, first, last = date_range(start, end, datetime.now(timezone.utc).astimezone(self.tz))
        except RangeError as e:
            await interaction.response.send_message(str(e), ephemeral=True)
            return
        now = time.time()
        events = [JournalEvent(s, await self.bot.db.event_log(s.id), await self.bot.db.signup_rows(s.id))
                  for s in await self.bot.db.planned_in_range(interaction.guild_id, lo, hi)]
        await interaction.response.send_message(view=JournalView(self, interaction.guild_id, events, first, last, now),
                                                ephemeral=True)

    async def journal_csv(self, guild_id: int, events: list[JournalEvent], now: float) -> bytes:
        ids = {s for e in events for s in [e.s.organizer_id, *(line[1] for line in e.lines)] if s}
        names = await display_names(self.bot, guild_id, ids)
        return build_journal_csv(events, names, self.tz, now)

    async def configure_channel(self, interaction: discord.Interaction, channel: Any) -> None:
        await interaction.response.defer(ephemeral=True)
        gid = interaction.guild_id
        target, error = await check_channel(self.bot, self.bot.get_guild(gid), channel.id, CALENDAR_PERMISSIONS)
        if error:
            await interaction.followup.send(error, ephemeral=True)
            return
        old_channel = await self.bot.db.get_setting(gid, "sessions_channel_id")
        old_message = await self.bot.db.get_setting(gid, "calendar_message_id")
        if old_channel and old_message:
            old = await get_text_channel(self.bot, old_channel)
            if old is not None:
                try:
                    await old.get_partial_message(old_message).delete()
                except discord.HTTPException:
                    pass
        await self.bot.db.set_setting(gid, "sessions_channel_id", target.id)
        await self.bot.db.set_setting(gid, "calendar_message_id", None)
        await self.bot.db.set_setting(gid, "calendar_hash", None)
        await self.sync_calendar(gid)
        await interaction.followup.send(
            f"The event calendar now lives in {target.mention}. Members plan events with `/event` or the "
            "**Plan an event** button there. Tip: let only the bot post in that channel so the calendar stays "
            "on screen.", ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(Sessions(bot))
