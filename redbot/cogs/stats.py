"""/stats, plus the heartbeat that ends stale play-time entries after a restart. The scheduled summary post is the
activity recap (cogs/recap.py). Play time comes from the now-playing board's entries."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands, tasks

from ..members import display_names
from ..stats import aggregate, render_member_stats, render_stats

log = logging.getLogger(__name__)

HEARTBEAT_KEY = "heartbeat"

PERIODS = {
    "week": ("Last 7 days", 7),
    "month": ("Last 30 days", 30),
    "all": ("All time", None),
}


class Stats(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.bot.config.timezone)

    async def cog_load(self) -> None:
        self.loop.start()

    async def cog_unload(self) -> None:
        self.loop.cancel()

    @app_commands.command(name="stats", description="Most played games and most active members")
    @app_commands.describe(period="Which time span (default: last 7 days)",
                           member="Show one member's games instead of the whole server")
    @app_commands.choices(period=[app_commands.Choice(name=label, value=key) for key, (label, _) in PERIODS.items()])
    async def stats(self, interaction: discord.Interaction, period: str = "week",
                    member: discord.Member | None = None) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("This only works inside a server.", ephemeral=True)
            return
        await interaction.response.defer()
        label, days = PERIODS.get(period, PERIODS["week"])
        until = time.time()
        since = until - days * 86400 if days else 0
        view = await self.build(interaction.guild_id, since, until, label, member)
        await interaction.followup.send(view=view, allowed_mentions=discord.AllowedMentions.none())

    async def build(self, guild_id: int, since: float, until: float, label: str,
                    member: discord.Member | None = None, footer: str | None = None):
        entries = await self.bot.db.play_entries(guild_id, since, until)
        result = aggregate(entries, since, until)
        if member is not None:
            return render_member_stats(result, label, member.display_name, member.id)
        names = await display_names(self.bot, guild_id, {p.user_id for p in result.players[:5]})
        return render_stats(result, label, names, footer)

    @tasks.loop(minutes=1)
    async def loop(self) -> None:
        now = datetime.now(timezone.utc)
        try:
            await self.bot.db.set_meta(HEARTBEAT_KEY, str(now.timestamp()))
        except Exception:
            log.exception("Stats loop failed")

    @loop.before_loop
    async def _before_loop(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot) -> None:
    await bot.add_cog(Stats(bot))
