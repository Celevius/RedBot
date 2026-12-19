from __future__ import annotations

import logging
import os
import time

import aiohttp
import discord
from discord.ext import commands

from .prices import PricesButton
from .backup import BackupManager
from .blackboard import FooterButton, NoteButton
from .board import BoardManager, GameResolver
from .cards import AddGameButton, BoardButton, JoinPick, StillPlayingButton
from .planner import AllMonthPick, CalendarButton, PickSession, SessionButton
from .server_cards import AddServerButton, ServerButton
from .wishlist import PickWish, WishButton, WishlistButton
from . import __version__
from .config import Config
from .db import Database
from .health import Health, default_health_file
from .private_replies import PrivateReplyCleanup, install as install_private_reply_cleanup

log = logging.getLogger(__name__)


class RedBot(commands.Bot):
    def __init__(self, config: Config):
        # The bot never joins voice channels, so discord.py's "PyNaCl/davey is not installed, voice will NOT be
        # supported" warnings at startup are just noise.
        discord.VoiceClient.warn_nacl = False
        if hasattr(discord.VoiceClient, "warn_dave"):
            discord.VoiceClient.warn_dave = False
        intents = discord.Intents.default()
        if config.auto_detect:
            # Both are "privileged" intents: enable them in the Discord Developer Portal (Bot tab).
            intents.presences = True
            intents.members = True
        super().__init__(command_prefix=commands.when_mentioned, intents=intents,
                         allowed_mentions=discord.AllowedMentions.none())
        self.config = config
        self.db = Database(config.database_path)
        self.http_session: aiohttp.ClientSession | None = None
        self.resolver: GameResolver | None = None
        self.health = Health(
            self, version=__version__, refresh_seconds=config.refresh_seconds,
            health_file=config.health_file or default_health_file(config.database_path),
            alert_webhook_url=config.alert_webhook_url, alert_mention=config.alert_mention,
            heartbeat_url=config.heartbeat_url,
        )
        self.board = BoardManager(self, self.db, config.refresh_seconds, self.health)
        self.backups = BackupManager(self)
        # Deletes private ("Only you can see this") replies after a few minutes so they don't cover the cards.
        self.private_replies = PrivateReplyCleanup(config.private_reply_minutes, self.db.get_meta)
        self._scanned = False
        self.started_at = time.time()
        # When the bot was last seen running before this start (for play-time stats), if it was down for a while.
        self.offline_since: float | None = None

    async def setup_hook(self) -> None:
        await self.db.connect()
        install_private_reply_cleanup(self.private_replies)
        heartbeat = await self.db.get_meta("heartbeat")
        if heartbeat and time.time() - float(heartbeat) > 300:
            self.offline_since = float(heartbeat)
        self.http_session = aiohttp.ClientSession(headers={"User-Agent": "RedBot (Discord community bot)"})
        self.resolver = GameResolver(self.db, self.http_session)
        self.tree.on_error = self.on_app_command_error
        await self.load_extension("redbot.cogs.playing")
        await self.load_extension("redbot.cogs.sessions")
        await self.load_extension("redbot.cogs.raidhelper")
        await self.load_extension("redbot.cogs.stats")
        await self.load_extension("redbot.cogs.recap")
        await self.load_extension("redbot.cogs.servers")
        await self.load_extension("redbot.cogs.wishlist")
        await self.load_extension("redbot.cogs.blackboard")
        await self.load_extension("redbot.cogs.prices")
        await self.load_extension("redbot.cogs.backup")
        await self.load_extension("redbot.cogs.admin")
        # Buttons and menus keep working after restarts.
        self.add_dynamic_items(BoardButton, AddGameButton, JoinPick, StillPlayingButton, CalendarButton, PickSession,
                               AllMonthPick, SessionButton, ServerButton, AddServerButton, PickWish, WishlistButton, WishButton,
                               FooterButton, NoteButton, PricesButton)
        self.board.start()
        self.backups.start()
        # Commands are registered per server once we know the servers (see on_ready / on_guild_join).

    async def sync_commands(self, guild: discord.abc.Snowflake) -> None:
        """Register the commands directly in a server. Unlike global commands, changes there apply instantly,
        so members never see "This command is outdated" after an update."""
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)

    async def sync_all_commands(self) -> None:
        guild_ids = [self.config.dev_guild_id] if self.config.dev_guild_id else [g.id for g in self.guilds]
        for gid in guild_ids:
            try:
                await self.sync_commands(discord.Object(id=gid))
            except discord.HTTPException:
                log.exception("Could not register commands in server %s", gid)
        # Remove the old global registration (versions up to 0.1.2), otherwise every command shows up twice.
        # This only touches Discord's side; the local command tree stays as it is for on_guild_join.
        try:
            await self.http.bulk_upsert_global_commands(self.application_id, [])
        except discord.HTTPException:
            log.exception("Could not remove global commands")
        log.info("Commands registered in %d server(s): %s", len(guild_ids),
                 ", ".join(sorted(self._command_names())))

    def _command_names(self) -> list[str]:
        def walk(cmd) -> list[str]:
            subs = getattr(cmd, "commands", None)
            if not subs:
                return [f"/{cmd.qualified_name}"]
            return [name for sub in subs for name in walk(sub)]

        return [name for cmd in self.tree.get_commands() for name in walk(cmd)]

    async def on_guild_join(self, guild: discord.Guild) -> None:
        if not self.config.dev_guild_id:
            await self.sync_commands(guild)

    async def on_app_command_error(self, interaction: discord.Interaction,
                                   error: discord.app_commands.AppCommandError) -> None:
        """Always answer the member instead of leaving Discord's "The application did not respond"."""
        if isinstance(error, discord.app_commands.MissingPermissions):
            text = "You need the **Manage Server** permission for this."
        elif isinstance(error, discord.app_commands.BotMissingPermissions):
            text = f"I'm missing these permissions: {', '.join(error.missing_permissions)}."
        elif isinstance(error, discord.app_commands.CommandOnCooldown):
            text = f"Slow down a little, try again in {error.retry_after:.0f} s."
        elif isinstance(error, discord.app_commands.TransformerError):
            text = f"I couldn't understand `{error.value}`. Please pick it from the list Discord suggests."
        else:
            log.error("Command %s failed", interaction.command and interaction.command.qualified_name,
                      exc_info=error)
            text = "Something went wrong on my side. The error is in the bot's log."
        try:
            if interaction.response.is_done():
                await interaction.followup.send(text, ephemeral=True)
            else:
                await interaction.response.send_message(text, ephemeral=True)
        except discord.HTTPException:
            pass

    async def on_ready(self) -> None:
        log.info("Database: %s", os.path.abspath(self.config.database_path))
        log.info("RedBot %s logged in as %s (%s) in %d server(s): %s", __version__, self.user, self.user.id,
                 len(self.guilds),
                 ", ".join(g.name for g in self.guilds) or "none")
        if not self.guilds:
            log.warning("The bot isn't in any server yet. Invite it with: "
                        "https://discord.com/oauth2/authorize?client_id=%s&scope=bot+applications.commands"
                        "&permissions=117760", self.user.id)
        if self._scanned:
            return
        self._scanned = True
        await self.sync_all_commands()
        cog = self.get_cog("Playing")
        for guild in self.guilds:
            if not await self.db.get_board_channel(guild.id):
                log.warning("No board channel set in %s: nothing is detected or shown there. "
                            "Run /redbot board channel in Discord.", guild.name)
            try:
                await cog.scan_guild(guild)
            except Exception:
                log.exception("Initial scan of %s failed", guild.id)
            self.board.mark_dirty(guild.id)
        self.offline_since = None  # only the first scan after a restart ends stale entries in the past

    async def close(self) -> None:
        await self.board.stop()
        self.backups.stop()
        self.private_replies.stop()
        if self.http_session:
            await self.http_session.close()
        await self.db.close()
        await super().close()
