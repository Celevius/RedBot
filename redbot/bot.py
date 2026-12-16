from __future__ import annotations

import logging

import aiohttp
import discord
from discord.ext import commands

from .board import BoardManager, GameResolver
from .config import Config
from .db import Database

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
        self.board = BoardManager(self, self.db, config.refresh_seconds)
        self._scanned = False

    async def setup_hook(self) -> None:
        await self.db.connect()
        self.http_session = aiohttp.ClientSession(headers={"User-Agent": "RedBot (Discord community bot)"})
        self.resolver = GameResolver(self.db, self.http_session)
        self.tree.on_error = self.on_app_command_error
        await self.load_extension("redbot.cogs.playing")
        if self.config.dev_guild_id:
            guild = discord.Object(id=self.config.dev_guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()
        self.board.start()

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
        log.info("Logged in as %s (%s) in %d server(s): %s", self.user, self.user.id, len(self.guilds),
                 ", ".join(g.name for g in self.guilds) or "none")
        if not self.guilds:
            log.warning("The bot isn't in any server yet. Invite it with: "
                        "https://discord.com/oauth2/authorize?client_id=%s&scope=bot+applications.commands"
                        "&permissions=84992", self.user.id)
        if self._scanned:
            return
        self._scanned = True
        cog = self.get_cog("Playing")
        for guild in self.guilds:
            try:
                await cog.scan_guild(guild)
            except Exception:
                log.exception("Initial scan of %s failed", guild.id)
            self.board.mark_dirty(guild.id)

    async def close(self) -> None:
        await self.board.stop()
        if self.http_session:
            await self.http_session.close()
        await self.db.close()
        await super().close()
