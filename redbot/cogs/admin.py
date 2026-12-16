"""/redbot: every server-management command lives under this one group (Manage Server only).

Discord allows a command name only once, so the group is defined here and the subcommands just hand over to the
cog that does the work.
"""

from __future__ import annotations

from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from .playing import TextChannelOption


class Admin(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    redbot = app_commands.Group(
        name="redbot", description="Set up RedBot for this server",
        default_permissions=discord.Permissions(manage_guild=True), guild_only=True,
    )
    sessions = app_commands.Group(name="sessions", description="Planned sessions and the session calendar",
                                  parent=redbot)
    stats = app_commands.Group(name="stats", description="Play-time statistics", parent=redbot)

    @sessions.command(name="channel", description="Pick the channel for the session calendar")
    @app_commands.describe(channel="A text channel, ideally one where only the bot can post")
    async def sessions_channel(self, interaction: discord.Interaction,
                               channel: app_commands.Transform[Any, TextChannelOption]) -> None:
        await self.bot.get_cog("Sessions").configure_channel(interaction, channel)

    @stats.command(name="weekly", description="Post a stats summary every Monday (leave empty to turn it off)")
    @app_commands.describe(channel="Where to post it. Leave empty to turn the weekly post off.")
    async def stats_weekly(self, interaction: discord.Interaction,
                           channel: app_commands.Transform[Any, TextChannelOption] | None = None) -> None:
        await self.bot.get_cog("Stats").configure_weekly(interaction, channel)


async def setup(bot) -> None:
    await bot.add_cog(Admin(bot))
