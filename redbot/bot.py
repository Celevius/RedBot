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
        await self.load_extension("redbot.cogs.playing")
        if self.config.dev_guild_id:
            guild = discord.Object(id=self.config.dev_guild_id)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()
        self.board.start()

    async def on_ready(self) -> None:
        log.info("Logged in as %s (%s) in %d server(s)", self.user, self.user.id, len(self.guilds))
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
