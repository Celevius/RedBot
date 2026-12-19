"""Blackboard: members pin "I'd like to play X, who's in?" notes; others join; "Plan event" makes it an event.
Replaces the board's old "Looking for players" flag (Dominik, 0.24). Settings: /redbot blackboard channel.
Design and layout: blackboard.py."""

from __future__ import annotations

import asyncio
import io
import logging
import time
from typing import Any

import discord
from discord.ext import commands, tasks

from .. import nice
from ..blackboard import (NOTE_DAYS, NoteValues, PinModal, RemoveNoteView, count_text,
                          is_ready, parse_players, render_footer, render_note, sale_badge)
from ..banner_image import Banners, file_name, strip
from ..board import NO_PING, RESOLVE_MENTIONS, card_game, card_picture, get_text_channel
from ..db import BlackboardNote, PlannedSession
from ..plan_form import FormValues
from ..prices import fetch
from .sessions import CALENDAR_PERMISSIONS, check_channel

log = logging.getLogger(__name__)

LOOP_SECONDS = 30 * 60
PRICE_REFRESH = 6 * 3600   # prices are checked again this often (sales start and end)
PRICE_RETRY = 30 * 60     # after a store didn't answer
PRICES_PER_LOOP = 10       # notes whose prices are checked per loop, to stay friendly with the store API


class FixNoteView(discord.ui.View):
    """"Fix it": opens the Pin a note form again, filled in as before."""

    def __init__(self, cog: "Blackboard", values: NoteValues) -> None:
        super().__init__(timeout=900)
        self.cog, self.values = cog, values

    @discord.ui.button(label="Fix it", emoji="✏️", style=discord.ButtonStyle.primary)
    async def fix(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(PinModal(self.cog, self.values))


class Blackboard(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        self._locks: dict[int, asyncio.Lock] = {}
        self._banners: Banners | None = None

    async def cog_load(self) -> None:
        self.loop.start()

    async def cog_unload(self) -> None:
        self.loop.cancel()

    def _lock(self, guild_id: int) -> asyncio.Lock:
        return self._locks.setdefault(guild_id, asyncio.Lock())

    async def _channel(self, guild_id: int):
        channel_id = await self.bot.db.get_setting(guild_id, "blackboard_channel_id")
        return await get_text_channel(self.bot, channel_id) if channel_id else None

    # ------------------------------------------------------------------ messages
    def _banner_maker(self) -> Banners:
        if self._banners is None:  # the web session exists only once the bot has started
            self._banners = Banners(getattr(self.bot, "http_session", None))
        return self._banners

    async def _view(self, n: BlackboardNote, channel) -> tuple[discord.ui.LayoutView, discord.File | None]:
        """The note's card and its picture strip (Dominik picked design B: every note equally wide). Without the
        Attach Files permission the card shows the game's picture small instead."""
        game = await card_game(self.bot, n.game_key)
        me = getattr(getattr(channel, "guild", None), "me", None)
        attach = not isinstance(me, discord.Member) or channel.permissions_for(me).attach_files
        file = name = None
        if attach:
            _, banner = await self._banner_maker().get(card_picture(game), game.display_name if game else n.game_name)
            png = await asyncio.to_thread(strip, banner, sale_badge(n.prices))
            name = file_name(png)
            file = discord.File(io.BytesIO(png), filename=name)
        view = render_note(n, game, await self.bot.db.note_joins(n.id),
                           nice=await nice.enabled(self.bot.db, n.guild_id),
                           number_69=await self.bot.db.is_note_69(n.guild_id, n.id), banner=name)
        return view, file

    async def _post_note(self, channel, n: BlackboardNote, silent: bool) -> None:
        """A new message for the note. Not silent for new notes: Dominik wants members notified. Names are
        mentions without pings (posted with no mentions allowed, then edited so they become clickable)."""
        view, file = await self._view(n, channel)
        msg = await channel.send(view=view, allowed_mentions=NO_PING, silent=silent, **({"file": file} if file else {}))
        await self.bot.db.update_note(n.id, message_id=msg.id)
        await msg.edit(view=view, allowed_mentions=RESOLVE_MENTIONS)

    async def refresh_note(self, note_id: int) -> None:
        """Edit the note's message in place. Never raises."""
        n = await self.bot.db.get_note(note_id)
        if n is None:
            return
        try:
            channel = await self._channel(n.guild_id)
            if channel is None:
                return
            if n.message_id:
                try:
                    view, file = await self._view(n, channel)
                    await channel.get_partial_message(n.message_id).edit(
                        view=view, attachments=[file] if file else [], allowed_mentions=RESOLVE_MENTIONS)
                    return
                except discord.NotFound:
                    pass
            async with self._lock(n.guild_id):  # deleted by someone: post it again, keep the button at the bottom
                await self._post_note(channel, n, silent=True)
                await self._move_footer(n.guild_id, channel)
        except discord.HTTPException as e:
            log.warning("Could not update blackboard note %s in server %s: %s", n.id, n.guild_id, e)

    async def _move_footer(self, guild_id: int, channel) -> None:
        """Dominik: the "Pin a note" button is always at the bottom. Discord can't move messages, so the old one
        is deleted and a new one posted (silently). Call with the server's lock held."""
        old = await self.bot.db.get_setting(guild_id, "blackboard_footer_id")
        if old:
            try:
                await channel.get_partial_message(old).delete()
            except discord.HTTPException:
                pass
        msg = await channel.send(view=render_footer(), allowed_mentions=NO_PING, silent=True)
        await self.bot.db.set_setting(guild_id, "blackboard_footer_id", msg.id)

    async def _take_down(self, n: BlackboardNote) -> None:
        """Delete the note's message and the note."""
        channel = await self._channel(n.guild_id)
        if channel is not None and n.message_id:
            try:
                await channel.get_partial_message(n.message_id).delete()
            except discord.HTTPException:
                pass
        await self.bot.db.delete_note(n.id)

    # ------------------------------------------------------------------ pinning
    async def pin(self, interaction: discord.Interaction, values: NoteValues) -> None:
        gid = interaction.guild_id
        if gid is None:
            await interaction.response.send_message("This only works inside a server.", ephemeral=True)
            return
        if not values.game:
            await interaction.response.send_message("Please type the name of the game.", ephemeral=True)
            return
        try:
            players = parse_players(values.players)
        except ValueError as e:
            await interaction.response.send_message(f"⚠️ {e}\nPress **Fix it**, nothing is lost.",
                                                    view=FixNoteView(self, values), ephemeral=True)
            return
        channel = await self._channel(gid)
        if channel is None:
            await interaction.response.send_message(
                "There is no blackboard channel yet. An admin can pick one with `/redbot blackboard channel`.",
                ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        game = await self.bot.resolver.resolve(values.game)
        n = await self.bot.db.add_note(gid, game.game_key, game.display_name, interaction.user.id,
                                       values.time_frame or None, players, values.note or None,
                                       time.time() + NOTE_DAYS * 86400)
        await self._update_prices(n)
        n = await self.bot.db.get_note(n.id)
        log.info("%s pinned a blackboard note for %s", interaction.user, game.display_name)
        try:
            async with self._lock(gid):
                await self._post_note(channel, n, silent=False)
                await self._move_footer(gid, channel)
        except discord.HTTPException as e:
            log.warning("Could not post blackboard note %s in server %s: %s", n.id, gid, e)
            await self.bot.db.delete_note(n.id)
            await interaction.followup.send(
                f"I couldn't post in {channel.mention} ({e.status}). An admin should check my permissions there "
                "(View Channel, Send Messages, Embed Links, Read Message History).", ephemeral=True)
            return
        n = await self.bot.db.get_note(n.id)
        link = f"https://discord.com/channels/{gid}/{channel.id}/{n.message_id}"
        await interaction.followup.send(
            f"📌 Pinned your note for **{discord.utils.escape_markdown(n.game_name)}**: {link}\nYou're in. When "
            "enough people have joined, press **📅 Plan event** on it.", ephemeral=True)

    # ------------------------------------------------------------------ buttons
    async def _get(self, interaction: discord.Interaction, note_id: int) -> BlackboardNote | None:
        n = await self.bot.db.get_note(note_id)
        if n is None or n.guild_id != interaction.guild_id:
            await interaction.response.send_message("This note isn't on the blackboard any more.", ephemeral=True)
            return None
        return n

    def _is_admin(self, interaction: discord.Interaction) -> bool:
        perms = getattr(interaction.user, "guild_permissions", None)
        return bool(perms and perms.manage_guild)

    async def handle_button(self, interaction: discord.Interaction, action: str, note_id: int) -> None:
        n = await self._get(interaction, note_id)
        if n is None:
            return
        uid = interaction.user.id
        name = discord.utils.escape_markdown(n.game_name)
        joined = await self.bot.db.note_joins(n.id)
        if action == "join":
            if uid in joined:
                await interaction.response.send_message(f"You're already in for **{name}**.", ephemeral=True)
                return
            await self.bot.db.set_note_join(n.id, uid, True)
            ready = is_ready(n, len(joined) + 1)
            await interaction.response.send_message(
                f"✋ You're in for **{name}**." + (" That's enough players: anyone who's in can press "
                                                   "**📅 Plan event**." if ready else ""), ephemeral=True)
            await self.refresh_note(n.id)
            await self._tell_author(n, uid, len(joined) + 1)
        elif action == "leave":
            if uid == n.author_id:
                await interaction.response.send_message(
                    "You pinned this note. To take it down, press **🗑️ Remove**.", ephemeral=True)
                return
            if uid not in joined:
                await interaction.response.send_message("You're not in on this note.", ephemeral=True)
                return
            await self.bot.db.set_note_join(n.id, uid, False)
            await interaction.response.send_message(f"Okay, you're out of **{name}**.", ephemeral=True)
            await self.refresh_note(n.id)
        elif action == "remove":
            if uid != n.author_id and not self._is_admin(interaction):
                await interaction.response.send_message("Only whoever pinned this note and admins can remove it.",
                                                        ephemeral=True)
                return
            await interaction.response.send_message(f"Take the note for **{name}** off the blackboard?",
                                                    view=RemoveNoteView(self, n.id), ephemeral=True)
        elif action == "plan":
            await self.start_planning(interaction, n, joined)

    async def remove(self, interaction: discord.Interaction, note_id: int) -> None:
        n = await self._get(interaction, note_id)
        if n is None:
            return
        if interaction.user.id != n.author_id and not self._is_admin(interaction):
            await interaction.response.send_message("Only whoever pinned this note and admins can remove it.",
                                                    ephemeral=True)
            return
        await self._take_down(n)
        log.info("%s removed the blackboard note for %s", interaction.user, n.game_name)
        await interaction.response.edit_message(
            content=f"Took the note for **{discord.utils.escape_markdown(n.game_name)}** down.", view=None)

    async def start_planning(self, interaction: discord.Interaction, n: BlackboardNote, joined: list[int]) -> None:
        """"Plan event": the usual date picker, filled with the game and note. Saving it signs everyone who is in
        up as Going (note_planned)."""
        if interaction.user.id not in joined and not self._is_admin(interaction):
            await interaction.response.send_message("Press **✋ I'm in** first: whoever is in can plan it.",
                                                    ephemeral=True)
            return
        sessions = self.bot.get_cog("Sessions")
        if not await self.bot.db.get_setting(n.guild_id, "sessions_channel_id"):
            await interaction.response.send_message(
                "There is no events channel yet. An admin can pick one with `/redbot events channel`.",
                ephemeral=True)
            return
        await sessions.open_plan_form(interaction, FormValues(game=n.game_name, note=n.note or "", note_id=n.id))

    async def note_planned(self, note_id: int, s: PlannedSession) -> str:
        """Called once the event from a note is saved: sign everyone who's in up as Going, tell them by DM, take
        the note down. Returns a line for the organizer's confirmation."""
        n = await self.bot.db.get_note(note_id)
        if n is None or n.guild_id != s.guild_id:
            return ""
        joined = [uid for uid in await self.bot.db.note_joins(n.id) if uid != s.organizer_id]
        for uid in joined:
            await self.bot.db.set_signup(s.id, uid, "going")
        channel_id = await self.bot.db.get_setting(s.guild_id, "sessions_channel_id")
        name = discord.utils.escape_markdown(n.game_name)
        for uid in joined:
            await self._dm(uid, f"📅 <@{s.organizer_id}> planned **{name}** for <t:{int(s.starts_at)}:F> "
                                    f"(<t:{int(s.starts_at)}:R>). You were in on the blackboard note, so you're "
                                    f"signed up as **Going**. Can't make it? Change it in <#{channel_id}>.")
        await self._take_down(n)
        log.info("Blackboard note for %s became event %s with %d people", n.game_name, s.id, len(joined) + 1)
        if not joined:
            return ""
        return f"\n✋ Everyone from the blackboard note ({len(joined)}) is signed up as Going and got a DM."

    async def _tell_author(self, n: BlackboardNote, joiner_id: int, count: int) -> None:
        """Dominik: whoever pinned the note gets a DM when someone joins, so they can talk and start playing."""
        channel_id = await self.bot.db.get_setting(n.guild_id, "blackboard_channel_id")
        link = f"https://discord.com/channels/{n.guild_id}/{channel_id}/{n.message_id}" \
            if channel_id and n.message_id else ""
        ready = is_ready(n, count)
        text = (f"✋ <@{joiner_id}> is in for **{discord.utils.escape_markdown(n.game_name)}** "
                f"({count_text(count, n.players)}). Click the name to send them a message."
                + (" That's enough players: press **📅 Plan event** on your note to pick a time." if ready else "")
                + (f"\n{link}" if link else ""))
        await self._dm(n.author_id, text)

    async def _dm(self, user_id: int, text: str) -> bool:
        try:
            user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
            await user.send(text)
            return True
        except discord.HTTPException:  # DMs closed: they still see the event in the calendar
            return False

    async def show_mine(self, interaction: discord.Interaction) -> None:
        gid, uid = interaction.guild_id, interaction.user.id
        channel_id = await self.bot.db.get_setting(gid, "blackboard_channel_id") if gid else None
        lines = []
        for n in await self.bot.db.guild_notes(gid or 0):
            joined = await self.bot.db.note_joins(n.id)
            if uid not in joined:
                continue
            what = "pinned by you" if n.author_id == uid else "you're in"
            link = f" · [open](https://discord.com/channels/{gid}/{channel_id}/{n.message_id})" \
                if n.message_id and channel_id else ""
            lines.append(f"• **{discord.utils.escape_markdown(n.game_name)}** · {count_text(len(joined), n.players)} · "
                         f"{what}{link}")
        text = ("**Your blackboard notes**\n" + "\n".join(lines)) if lines else \
            "You're not on any note yet. Press **✋ I'm in** on one, or **📌 Pin a note**."
        await interaction.response.send_message(text[:2000], ephemeral=True)

    # ------------------------------------------------------------------ prices
    async def _update_prices(self, n: BlackboardNote) -> bool:
        """Fetch the note's prices (Steam, GOG, Microsoft Store, Battle.net link; prices.py). True if they changed.
        Also kept for the board's "All prices" list, which reads the shared price table."""
        game = await self.bot.db.get_game(n.game_key)
        now = time.time()
        if game is None:
            await self.bot.db.update_note(n.id, prices_checked_at=now)
            return False
        shared = await self.bot.db.get_prices(n.game_key)
        if shared and shared[0] and now - shared[1] < PRICE_REFRESH:  # the board (or another note) just checked
            prices, checked = shared
        else:
            prices, answered = await fetch(self.bot.http_session, self.bot.db, game, n.prices)
            checked = now if answered else now - PRICE_REFRESH + PRICE_RETRY
            await self.bot.db.save_prices(n.game_key, prices, checked)
        await self.bot.db.update_note(n.id, prices=prices, prices_checked_at=checked)
        return prices != n.prices

    # ------------------------------------------------------------------ background + settings
    @tasks.loop(seconds=LOOP_SECONDS)
    async def loop(self) -> None:
        try:
            now = time.time()
            due = []
            for n in await self.bot.db.all_notes():
                if n.expires_at <= now:
                    log.info("Blackboard note for %s expired", n.game_name)
                    await self._take_down(n)
                elif now - (n.prices_checked_at or 0) > PRICE_REFRESH:
                    due.append(n)
            for n in due[:PRICES_PER_LOOP]:
                if await self._update_prices(n):
                    await self.refresh_note(n.id)
            for gid, _ in await self.bot.db.guilds_with("blackboard_channel_id"):
                await self._ensure_footer(gid)
        except Exception:
            log.exception("Blackboard loop failed")

    @loop.before_loop
    async def _before_loop(self) -> None:
        await self.bot.wait_until_ready()

    async def _ensure_footer(self, guild_id: int) -> None:
        """Post the "Pin a note" message again if someone deleted it."""
        channel = await self._channel(guild_id)
        if channel is None:
            return
        footer = await self.bot.db.get_setting(guild_id, "blackboard_footer_id")
        try:
            if footer:
                await channel.fetch_message(footer)
                return
        except discord.NotFound:
            pass
        except discord.HTTPException:
            return
        async with self._lock(guild_id):
            await self._move_footer(guild_id, channel)

    async def configure_channel(self, interaction: discord.Interaction, channel: Any) -> None:
        await interaction.response.defer(ephemeral=True)
        gid = interaction.guild_id
        target, error = await check_channel(self.bot, self.bot.get_guild(gid), channel.id, CALENDAR_PERMISSIONS)
        if error:
            await interaction.followup.send(error, ephemeral=True)
            return
        old = await self._channel(gid)
        notes = await self.bot.db.guild_notes(gid)
        async with self._lock(gid):
            if old is not None and old.id != target.id:  # move everything over
                for message_id in [n.message_id for n in notes] + \
                        [await self.bot.db.get_setting(gid, "blackboard_footer_id")]:
                    if message_id:
                        try:
                            await old.get_partial_message(message_id).delete()
                        except discord.HTTPException:
                            pass
                await self.bot.db.set_setting(gid, "blackboard_footer_id", None)
            await self.bot.db.set_setting(gid, "blackboard_channel_id", target.id)
            if old is None or old.id != target.id:
                for n in notes:
                    await self._post_note(target, n, silent=True)
            await self._move_footer(gid, target)
        await interaction.followup.send(
            f"The blackboard now lives in {target.mention}. Members pin notes there with **📌 Pin a note**. "
            "Tip: let only the bot post in that channel, so the button stays at the bottom.", ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(Blackboard(bot))
