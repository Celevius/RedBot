"""Imports Raid-Helper events into the event calendar. Settings: /redbot events raid-helper.

How it stays up to date:
- every POLL_MINUTES the events of every server with an API key are fetched (redbot/raidhelper.py);
- when Raid-Helper posts a message, or edits or deletes the post of an imported event (someone signed up, the
  event was changed or deleted), the server is fetched again a few seconds later. These Discord events arrive
  without the Message Content intent, RedBot only looks at who posted and which message it was.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

import discord
from discord.ext import commands, tasks

from ..raidhelper import RAIDHELPER_BOT_ID, SOURCE, ImportedEvent, RaidHelperError, fetch_events
from ..vault import Vault, load_key

log = logging.getLogger(__name__)

POLL_MINUTES = 5
SOON_SECONDS = 5          # wait after a Raid-Helper post/edit, so a burst of sign-ups is fetched once
MIN_GAP_SECONDS = 30      # never fetch one server more often than this
PAUSE_AFTER_LIMIT = 15 * 60   # Raid-Helper said "too many requests"
NO_GAME = "raidhelper"    # game key of imported events when no game is set (no picture, one calendar colour)


@dataclass
class SyncResult:
    events: int = 0
    new: int = 0
    changed: int = 0
    cancelled: int = 0
    signups: int = 0
    error: str | None = None
    at: float = 0.0

    @property
    def anything(self) -> bool:
        return bool(self.new or self.changed or self.cancelled or self.signups)


class RaidHelper(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.vault = Vault(load_key(bot.config.server_secret_key, bot.config.database_path))
        self.last: dict[int, SyncResult] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        self._last_fetch: dict[int, float] = {}
        self._paused_until: dict[int, float] = {}
        self._soon: dict[int, asyncio.Task] = {}
        self._warned: dict[int, str] = {}
        self._details: dict[int, dict] = {}   # per server: sign-ups fetched one event at a time (raidhelper.py)

    async def cog_load(self) -> None:
        self.loop.start()

    async def cog_unload(self) -> None:
        self.loop.cancel()
        for task in self._soon.values():
            task.cancel()

    # ------------------------------------------------------------------ settings
    async def api_key(self, guild_id: int) -> str | None:
        return self.vault.decrypt(await self.bot.db.get_setting(guild_id, "raidhelper_key"))

    async def configure(self, interaction: discord.Interaction, api_key: str | None, channel: Any,
                        all_channels: bool, game: str | None, stop: bool) -> None:
        """/redbot events raid-helper. Without options: shows the status and fetches right away."""
        await interaction.response.defer(ephemeral=True)
        gid = interaction.guild_id
        db = self.bot.db
        if stop:
            await db.set_setting(gid, "raidhelper_key", None)
            removed = await self._cancel_missing(gid, set(), why="Raid-Helper import turned off")
            self.last.pop(gid, None)
            if removed:
                await self._calendar(gid)
            await interaction.followup.send(
                "Raid-Helper import is off. "
                + (f"I took {removed} upcoming Raid-Helper event{'s' if removed != 1 else ''} off the calendar. "
                   if removed else "")
                + "Turn it on again any time with `/redbot events raid-helper api_key:...`.", ephemeral=True)
            return
        notes = []
        if channel is not None:
            await db.set_setting(gid, "raidhelper_channel_id", channel.id)
            notes.append(f"Only events posted in <#{channel.id}> are imported.")
        elif all_channels:
            await db.set_setting(gid, "raidhelper_channel_id", None)
            notes.append("Events from every channel are imported.")
        if game is not None:
            if game.strip().lower() in ("none", "-", "reset"):
                await db.set_setting(gid, "raidhelper_game", None)
                notes.append("Imported events no longer use a game's picture.")
            else:
                resolved = await self.bot.resolver.resolve(game)
                await db.set_setting(gid, "raidhelper_game", resolved.game_key)
                notes.append(f"Imported events use the picture of **{discord.utils.escape_markdown(resolved.display_name)}**.")
        if api_key is not None:
            api_key = api_key.strip()
            try:  # check it before saving, so a typo doesn't replace a working key
                await fetch_events(self.bot.http_session, gid, api_key,
                                   await db.get_setting(gid, "raidhelper_channel_id"))
            except RaidHelperError as e:
                log.warning("Raid-Helper key check for server %s failed: %s", gid, e.message)
                await interaction.followup.send(
                    f"⚠️ {e.message}\nThe key was **not** saved." + _key_help(), ephemeral=True)
                return
            await db.set_setting(gid, "raidhelper_key", self.vault.encrypt(api_key))
            notes.insert(0, "🔑 API key saved (encrypted).")
        if not await db.get_setting(gid, "raidhelper_key"):
            await interaction.followup.send(
                "\n".join(notes + ["Raid-Helper import is **off**: no API key yet." + _key_help()]), ephemeral=True)
            return
        result = await self.sync_guild(gid, force=True)
        await interaction.followup.send("\n".join(notes + [await self.status_text(gid, result)]), ephemeral=True)

    async def status_text(self, guild_id: int, result: SyncResult) -> str:
        if result.error:
            return f"⚠️ Raid-Helper import is on, but the last check failed: {result.error}"
        channel_id = await self.bot.db.get_setting(guild_id, "sessions_channel_id")
        where = f"the calendar in <#{channel_id}>" if channel_id else (
            "the calendar, but there is no events channel yet. Pick one with `/redbot events channel`")
        changes = ", ".join(f"{n} {label}" for n, label in ((result.new, "new"), (result.changed, "changed"),
                                                             (result.cancelled, "removed")) if n)
        return (f"✅ Raid-Helper import is on. I see **{result.events}** upcoming Raid-Helper "
                f"event{'s' if result.events != 1 else ''}" + (f" ({changes})" if changes else "")
                + f"; they're in {where}. I check again every {POLL_MINUTES} minutes and right after Raid-Helper "
                "posts or someone signs up.")

    # ------------------------------------------------------------------ syncing
    async def sync_guild(self, guild_id: int, force: bool = False) -> SyncResult:
        lock = self._locks.setdefault(guild_id, asyncio.Lock())
        async with lock:
            now = time.time()
            if not force and now < self._paused_until.get(guild_id, 0):
                return self.last.get(guild_id, SyncResult(at=now))
            key = await self.api_key(guild_id)
            if not key:
                return SyncResult(error="No API key set (or it can't be decrypted any more, set it again).", at=now)
            self._last_fetch[guild_id] = now
            try:
                events = await fetch_events(self.bot.http_session, guild_id, key,
                                            await self.bot.db.get_setting(guild_id, "raidhelper_channel_id"), now,
                                            details=self._details.setdefault(guild_id, {}))
            except RaidHelperError as e:
                if e.status == 429:
                    self._paused_until[guild_id] = now + PAUSE_AFTER_LIMIT
                if self._warned.get(guild_id) != e.message:
                    self._warned[guild_id] = e.message
                    log.warning("Raid-Helper import for server %s: %s", guild_id, e.message)
                result = SyncResult(error=e.message, at=now)
                self.last[guild_id] = result
                return result
            self._warned.pop(guild_id, None)
            result = await self._save(guild_id, events, now)
            self.last[guild_id] = result
        if result.anything:
            log.info("Raid-Helper import for server %s: %d new, %d changed, %d removed, %d sign-up changes",
                     guild_id, result.new, result.changed, result.cancelled, result.signups)
            await self._calendar(guild_id)
        return result

    async def _save(self, guild_id: int, events: list[ImportedEvent], now: float) -> SyncResult:
        db = self.bot.db
        result = SyncResult(at=now)
        game_key = await db.get_setting(guild_id, "raidhelper_game") or NO_GAME
        fallback_organizer = self.bot.user.id if self.bot.user else 0
        for event in events:
            if event.ends_at <= now:
                continue
            result.events += 1
            s, what = await db.save_imported(
                guild_id, SOURCE, event.id, event.url(guild_id), event.leader_id or fallback_organizer, game_key,
                event.title, event.note, event.starts_at, event.ends_at)
            if what == "new":
                result.new += 1
            elif what != "same":
                result.changed += 1
            current = {uid: status for status, uids in (await db.signups(s.id)).items() for uid in uids}
            for uid in current.keys() | event.signups.keys():
                if current.get(uid) != event.signups.get(uid):
                    await db.set_signup(s.id, uid, event.signups.get(uid))
                    result.signups += 1
        result.cancelled = await self._cancel_missing(guild_id, {e.id for e in events}, now)
        return result

    async def _cancel_missing(self, guild_id: int, keep: set[str], now: float | None = None,
                              why: str = "removed in Raid-Helper") -> int:
        """Imported events that haven't started and aren't in Raid-Helper any more (deleted there, or the import
        was turned off) leave the calendar. Running ones stay until they end."""
        removed = 0
        for s in await self.bot.db.upcoming_imported(guild_id, SOURCE, now or time.time()):
            if s.external_id not in keep:
                await self.bot.db.update_planned(s.id, status="cancelled")
                await self.bot.db.log_event(s.id, None, "cancelled", why)
                removed += 1
        return removed

    async def _calendar(self, guild_id: int) -> None:
        sessions = self.bot.get_cog("Sessions")
        if sessions is not None:
            await sessions.sync_calendar(guild_id)

    def sync_soon(self, guild_id: int) -> None:
        """Fetch this server again in a few seconds (once, however many triggers arrive meanwhile)."""
        task = self._soon.get(guild_id)
        if task is not None and not task.done():
            return

        async def later() -> None:
            wait = max(SOON_SECONDS, self._last_fetch.get(guild_id, 0) + MIN_GAP_SECONDS - time.time())
            await asyncio.sleep(wait)
            try:
                await self.sync_guild(guild_id)
            except Exception:
                log.exception("Raid-Helper import for server %s failed", guild_id)

        self._soon[guild_id] = asyncio.create_task(later())

    async def _is_imported(self, guild_id: int | None, message_id: int) -> bool:
        if guild_id is None:
            return False
        return await self.bot.db.get_imported(guild_id, SOURCE, str(message_id)) is not None

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.guild is None or message.author.id != RAIDHELPER_BOT_ID:
            return
        if await self.bot.db.get_setting(message.guild.id, "raidhelper_key"):
            self.sync_soon(message.guild.id)

    @commands.Cog.listener()
    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        if await self._is_imported(payload.guild_id, payload.message_id):
            self.sync_soon(payload.guild_id)

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        if await self._is_imported(payload.guild_id, payload.message_id):
            self.sync_soon(payload.guild_id)

    @tasks.loop(minutes=POLL_MINUTES)
    async def loop(self) -> None:
        for gid, _ in await self.bot.db.guilds_with("raidhelper_key"):
            try:
                await self.sync_guild(gid)
            except Exception:
                log.exception("Raid-Helper import for server %s failed", gid)

    @loop.before_loop
    async def _before_loop(self) -> None:
        await self.bot.wait_until_ready()


def _key_help() -> str:
    return ("\n-# The key comes from Raid-Helper: a server admin can get it with Raid-Helper's `/apikey` command "
            "or on the Raid-Helper website (raid-helper.dev → your server → settings). Treat it like a password.")


async def setup(bot) -> None:
    await bot.add_cog(RaidHelper(bot))
