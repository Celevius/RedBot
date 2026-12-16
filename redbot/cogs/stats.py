"""/stats and the weekly summary post. Play time comes from the now-playing board's entries."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import discord
from discord import app_commands
from discord.ext import commands, tasks

from ..board import get_text_channel
from ..members import display_names
from ..stats import aggregate, last_week_range, render_member_stats, render_stats, week_id

log = logging.getLogger(__name__)

WEEKLY_POST_HOUR = 10  # Monday 10:00 server time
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

    # ------------------------------------------------------------------ weekly post
    async def configure_weekly(self, interaction: discord.Interaction, channel: Any | None) -> None:
        from .sessions import check_channel  # avoid an import cycle

        await interaction.response.defer(ephemeral=True)
        gid = interaction.guild_id
        if channel is None:
            await self.bot.db.set_setting(gid, "stats_channel_id", None)
            await interaction.followup.send("The weekly stats post is off.", ephemeral=True)
            return
        target, error = await check_channel(self.bot, self.bot.get_guild(gid), channel.id)
        if error:
            await interaction.followup.send(error, ephemeral=True)
            return
        await self.bot.db.set_setting(gid, "stats_channel_id", target.id)
        # Start with next Monday instead of posting last week's summary right away.
        await self.bot.db.set_setting(gid, "stats_last_week", week_id(datetime.now(timezone.utc), self.tz))
        await interaction.followup.send(
            f"Every Monday at {WEEKLY_POST_HOUR}:00 I'll post last week's stats in {target.mention}. "
            "Turn it off with `/redbot stats weekly` without a channel.", ephemeral=True)

    async def post_weekly(self, guild_id: int, channel_id: int, now: datetime) -> bool:
        channel = await get_text_channel(self.bot, channel_id)
        if channel is None:
            log.warning("Weekly stats channel %s in server %s is gone or hidden from me", channel_id, guild_id)
            return False
        start, end = last_week_range(now, self.tz)
        last_day = end - timedelta(days=1)
        label = f"Week {start.isocalendar()[1]} · {start:%d.%m.} – {last_day:%d.%m.}"
        view = await self.build(guild_id, start.timestamp(), end.timestamp(), label,
                                footer="Your own numbers: /stats member:@you")
        await channel.send(view=view, allowed_mentions=discord.AllowedMentions.none())
        return True

    @tasks.loop(minutes=1)
    async def loop(self) -> None:
        now = datetime.now(timezone.utc)
        try:
            await self.bot.db.set_meta(HEARTBEAT_KEY, str(now.timestamp()))
            local = now.astimezone(self.tz)
            if local.weekday() == 0 and local.hour < WEEKLY_POST_HOUR:
                return  # this week's post isn't due yet
            current = week_id(now, self.tz)
            for gid, channel_id in await self.bot.db.guilds_with("stats_channel_id"):
                if await self.bot.db.get_setting(gid, "stats_last_week") == current:
                    continue
                await self.bot.db.set_setting(gid, "stats_last_week", current)  # once, even if posting fails
                try:
                    await self.post_weekly(gid, channel_id, now)
                except discord.HTTPException:
                    log.exception("Weekly stats post in server %s failed", gid)
        except Exception:
            log.exception("Stats loop failed")

    @loop.before_loop
    async def _before_loop(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot) -> None:
    await bot.add_cog(Stats(bot))
