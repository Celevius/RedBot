"""Server management commands. They all live under /redbot so members only see their own commands.

Discord allows one level of subgroups: /redbot <group> <command>. Each feature adds its own subgroup here
(parent=redbot) and hands the work to its feature cog, so the command layout stays in one place.
"""

from __future__ import annotations

from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from .. import nice
from ..db import DEFAULT_RETENTION_DAYS, MAX_RETENTION_DAYS
from ..stores import SHOPS
from ..private_replies import DEFAULT_MINUTES, MAX_MINUTES, meta_key
from ..recap import MAX_LOOKBACK_DAYS, MAX_MONTH_DAY, WEEKDAYS
from .playing import Playing, TextChannelOption


class Admin(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    def _playing(self) -> Playing:
        cog = self.bot.get_cog("Playing")
        assert isinstance(cog, Playing)
        return cog

    redbot = app_commands.Group(
        name="redbot", description="Manage RedBot on this server",
        default_permissions=discord.Permissions(manage_guild=True), guild_only=True,
    )

    # ------------------------------------------------------------------ /redbot board ...
    board = app_commands.Group(name="board", description="Set up the now-playing board", parent=redbot)

    @board.command(name="channel", description="Pick the channel that shows what everyone is playing")
    @app_commands.describe(channel="A text channel, ideally one where only the bot can post")
    async def board_channel(
        self, interaction: discord.Interaction, channel: app_commands.Transform[Any, TextChannelOption]
    ) -> None:
        await self._playing().board_channel(interaction, channel)

    @board.command(name="refresh", description="Rebuild the board right now")
    async def board_refresh(self, interaction: discord.Interaction) -> None:
        await self._playing().board_refresh(interaction)

    @board.command(name="game-icon", description="Set the picture for a game (if the automatic one is wrong or missing)")
    @app_commands.describe(game="Game name as it appears on the board", image_url="Direct link to a PNG/JPG")
    async def board_game_icon(self, interaction: discord.Interaction, game: str, image_url: str) -> None:
        await self._playing().game_icon(interaction, game, image_url)

    @board.command(name="game-link", description="Set the store link behind a game's name (e.g. Battle.net for WoW)")
    @app_commands.describe(game="Game name as it appears on the board",
                           url="https:// link to the game's store page. Leave empty to go back to the automatic one")
    async def board_game_link(self, interaction: discord.Interaction, game: str, url: str | None = None) -> None:
        await self._playing().game_link(interaction, game, url)

    @board.command(name="debug", description="Show what the bot sees of a member's activity")
    async def board_debug(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await self._playing().board_debug(interaction, member)

    @board.command(name="ignore", description="Never pick up this game automatically (e.g. launchers like CurseForge)")
    @app_commands.describe(game="The game as it appears on the board")
    async def board_ignore(self, interaction: discord.Interaction, game: app_commands.Range[str, 1, 100]) -> None:
        await self._playing().board_ignore(interaction, game)

    @board.command(name="unignore", description="Pick up an ignored game automatically again")
    async def board_unignore(self, interaction: discord.Interaction, game: str) -> None:
        await self._playing().board_unignore(interaction, game)

    @board.command(name="remove", description="Take a game's card off the board, even if people are on it")
    @app_commands.describe(game="A game on the board",
                           ignore="Also stop picking it up automatically (adds it to the ignore list)")
    async def board_remove(self, interaction: discord.Interaction, game: app_commands.Range[str, 1, 100],
                           ignore: bool = False) -> None:
        await self._playing().board_remove(interaction, game, ignore)

    @board_remove.autocomplete("game")
    async def _board_card_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._playing().board_card_autocomplete(interaction, current)

    @board.command(name="retention", description="How many days a game stays on the board after someone played it")
    @app_commands.describe(days=f"0 = only show what people play right now (default {DEFAULT_RETENTION_DAYS})")
    async def board_retention(self, interaction: discord.Interaction,
                              days: app_commands.Range[int, 0, MAX_RETENTION_DAYS]) -> None:
        await self._playing().board_retention(interaction, days)

    @board_game_icon.autocomplete("game")
    @board_game_link.autocomplete("game")
    @board_ignore.autocomplete("game")
    async def _game_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._playing().game_autocomplete(interaction, current)

    @board_unignore.autocomplete("game")
    async def _ignored_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._playing().ignored_autocomplete(interaction, current)

    # ------------------------------------------------------------------ /redbot events ...
    sessions = app_commands.Group(name="events", description="Planned events and the event calendar",
                                  parent=redbot)

    @sessions.command(name="channel", description="Pick the channel for the event calendar")
    @app_commands.describe(channel="A text channel, ideally one where only the bot can post")
    async def sessions_channel(self, interaction: discord.Interaction,
                               channel: app_commands.Transform[Any, TextChannelOption]) -> None:
        await self.bot.get_cog("Sessions").configure_channel(interaction, channel)

    @sessions.command(name="journal", description="All events in a date range: who signed up, switched, dropped out, when")
    @app_commands.describe(start="First day, e.g. 01.12. (default: 30 days ago)", end="Last day, e.g. 17.12. (default: today)")
    async def sessions_journal(self, interaction: discord.Interaction, start: str | None = None,
                               end: str | None = None) -> None:
        await self.bot.get_cog("Sessions").journal(interaction, start, end)

    @sessions.command(name="raid-helper", description="Show Raid-Helper events in the event calendar (needs Raid-Helper's API key)")
    @app_commands.describe(
        api_key="The server's Raid-Helper API key (from Raid-Helper's /apikey command). Only needed once",
        channel="Optional: only import Raid-Helper events posted in this channel",
        all_channels="Import Raid-Helper events from every channel again",
        game="Optional: the game whose picture imported events get, e.g. World of Warcraft ('none' to remove)",
        stop="Turn the import off and take upcoming Raid-Helper events off the calendar")
    async def sessions_raidhelper(self, interaction: discord.Interaction,
                                  api_key: app_commands.Range[str, 1, 200] | None = None,
                                  channel: app_commands.Transform[Any, TextChannelOption] | None = None,
                                  all_channels: bool = False, game: app_commands.Range[str, 1, 100] | None = None,
                                  stop: bool = False) -> None:
        await self.bot.get_cog("RaidHelper").configure(interaction, api_key, channel, all_channels, game, stop)

    @sessions_raidhelper.autocomplete("game")
    async def _raidhelper_game_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._playing().game_autocomplete(interaction, current)

    # ------------------------------------------------------------------ /redbot prices ...
    prices = app_commands.Group(name="prices", description="Game prices on the board and the blackboard",
                                parent=redbot)

    @prices.command(name="store-link",
                    description="Fix or hide a store's price for a game (GOG, Microsoft Store, Battle.net link)")
    @app_commands.describe(
        game="Game name as it appears on the board or blackboard",
        store="Which store",
        url="Link to the game's page in that store. Leave empty (and hide off) to go back to automatic",
        hide="Don't show this store for this game")
    @app_commands.choices(store=[app_commands.Choice(name=s, value=s) for s in SHOPS])
    async def prices_store_link(self, interaction: discord.Interaction, game: app_commands.Range[str, 1, 100],
                                store: app_commands.Choice[str], url: str | None = None, hide: bool = False) -> None:
        await self.bot.get_cog("Prices").store_link(interaction, game, store.value, url, hide)

    @prices_store_link.autocomplete("game")
    async def _prices_game_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._playing().game_autocomplete(interaction, current)

    # ------------------------------------------------------------------ /redbot recap ...
    recap = app_commands.Group(name="recap", description="The activity recap post (top games, most active, new games)",
                               parent=redbot)

    @recap.command(name="setup", description="Where and when the recap is posted, how far back it looks, how long it stays")
    @app_commands.describe(
        channel="Where to post it (needed the first time)",
        every="How often (default: every week)",
        weekday="Weekly / every 2 weeks: which day (default: Monday)",
        month_day=f"Monthly: which day of the month, 1-{MAX_MONTH_DAY} (default: 1)",
        time="Time of day in server time, e.g. 10:00 (default: 10:00)",
        look_back_days="How many days it covers. 0 = everything since the previous recap (default)",
        keep_for="How long the post stays up, e.g. 2h, 90m, 3d, 1w, or keep (default: keep)")
    @app_commands.choices(
        every=[app_commands.Choice(name="Every week", value="week"),
               app_commands.Choice(name="Every 2 weeks", value="2weeks"),
               app_commands.Choice(name="Every month", value="month")],
        weekday=[app_commands.Choice(name=day, value=i) for i, day in enumerate(WEEKDAYS)])
    async def recap_setup(self, interaction: discord.Interaction,
                          channel: app_commands.Transform[Any, TextChannelOption] | None = None,
                          every: str | None = None, weekday: int | None = None,
                          month_day: app_commands.Range[int, 1, MAX_MONTH_DAY] | None = None,
                          time: str | None = None,
                          look_back_days: app_commands.Range[int, 0, MAX_LOOKBACK_DAYS] | None = None,
                          keep_for: str | None = None) -> None:
        await self.bot.get_cog("Recap").setup_recap(interaction, channel, every, weekday, month_day, time,
                                                    look_back_days, keep_for)

    @recap.command(name="now", description="Preview the recap (only you see it), or post it right away")
    @app_commands.describe(post="Post it in the recap channel now instead of a private preview")
    async def recap_now(self, interaction: discord.Interaction, post: bool = False) -> None:
        await self.bot.get_cog("Recap").preview(interaction, post)

    @recap.command(name="off", description="Stop posting the recap")
    async def recap_off(self, interaction: discord.Interaction) -> None:
        await self.bot.get_cog("Recap").turn_off(interaction)

    # ------------------------------------------------------------------ /redbot servers ...
    servers = app_commands.Group(name="servers", description="Game servers that members host", parent=redbot)

    @servers.command(name="channel", description="Pick the channel that lists the game servers")
    @app_commands.describe(channel="A text channel, ideally one where only the bot can post")
    async def servers_channel(self, interaction: discord.Interaction,
                              channel: app_commands.Transform[Any, TextChannelOption]) -> None:
        await self.bot.get_cog("Servers").configure_channel(interaction, channel)

    @servers.command(name="host-role", description="Who may add their own game servers (leave empty: only admins)")
    @app_commands.describe(role="Members with this role can add servers and manage their own")
    async def servers_host_role(self, interaction: discord.Interaction, role: discord.Role | None = None) -> None:
        await self.bot.get_cog("Servers").configure_host_role(interaction, role)

    @servers.command(name="list", description="Show every saved game server (also dead ones) to change or remove them")
    async def servers_list(self, interaction: discord.Interaction) -> None:
        await self.bot.get_cog("Servers").list_servers(interaction)

    @servers.command(name="remove", description="Remove a saved game server, e.g. one that doesn't exist any more")
    @app_commands.describe(server="The server, as #id game · status check address")
    async def servers_remove(self, interaction: discord.Interaction, server: int) -> None:
        await self.bot.get_cog("Servers").remove(interaction, server)

    @servers_remove.autocomplete("server")
    async def _server_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self.bot.get_cog("Servers").server_autocomplete(interaction, current)

    # ------------------------------------------------------------------ /redbot release-calendar ...
    # Called "wishlist" until 0.24 (Dominik: it's a release calendar); code and database keep the old name.
    wishlist = app_commands.Group(name="release-calendar", description="The release calendar (upcoming games)",
                                  parent=redbot)

    @wishlist.command(name="channel", description="Pick the channel for the release calendar")
    @app_commands.describe(channel="A text channel, ideally one where only the bot can post")
    async def wishlist_channel(self, interaction: discord.Interaction,
                               channel: app_commands.Transform[Any, TextChannelOption]) -> None:
        await self.bot.get_cog("Wishlist").configure_channel(interaction, channel)

    # ------------------------------------------------------------------ /redbot blackboard ...
    blackboard = app_commands.Group(name="blackboard", description="The blackboard (who wants to play what)",
                                    parent=redbot)

    @blackboard.command(name="channel", description="Pick the channel for the blackboard notes")
    @app_commands.describe(channel="A text channel, ideally one where only the bot can post")
    async def blackboard_channel(self, interaction: discord.Interaction,
                                 channel: app_commands.Transform[Any, TextChannelOption]) -> None:
        await self.bot.get_cog("Blackboard").configure_channel(interaction, channel)

    # ------------------------------------------------------------------ /redbot backup ...
    backup = app_commands.Group(name="backup", description="Database backups", parent=redbot)

    @backup.command(name="channel", description="Private channel that gets the daily database backup (off the server)")
    @app_commands.describe(channel="A channel only admins can see. Leave empty to stop posting backups")
    async def backup_channel(self, interaction: discord.Interaction,
                             channel: app_commands.Transform[Any, TextChannelOption] | None = None) -> None:
        await self.bot.get_cog("Backup").set_channel(interaction, channel)

    @backup.command(name="now", description="Back up the database right now")
    async def backup_now(self, interaction: discord.Interaction) -> None:
        await self.bot.get_cog("Backup").now(interaction)

    @backup.command(name="status", description="When the last backups were made and where they go")
    async def backup_status(self, interaction: discord.Interaction) -> None:
        await self.bot.get_cog("Backup").status(interaction)

    # ------------------------------------------------------------------ /redbot private-replies
    @redbot.command(name="private-replies",
                    description="Delete the bot's \"Only you can see this\" replies after some minutes")
    @app_commands.describe(minutes=f"0 = never delete them, max {MAX_MINUTES} (Discord's limit). "
                                   f"Default {DEFAULT_MINUTES}.")
    async def private_replies(self, interaction: discord.Interaction,
                              minutes: app_commands.Range[int, 0, MAX_MINUTES]) -> None:
        cleanup = getattr(self.bot, "private_replies", None)
        db = getattr(self.bot, "db", None)
        if cleanup is None or db is None or interaction.guild_id is None:
            await interaction.response.send_message("This only works inside a server.", ephemeral=True)
            return
        await db.set_meta(meta_key(interaction.guild_id), str(minutes))
        cleanup.set_minutes(interaction.guild_id, minutes)
        if minutes:
            text = (f"🧹 Private bot replies now disappear **{minutes} minute{'s' if minutes != 1 else ''}** after "
                    "the last click on them, so the channels show the cards again. This one too.")
        else:
            text = "Private bot replies now stay until the member clicks **Dismiss message**."
        await interaction.response.send_message(text, ephemeral=True)

    # ------------------------------------------------------------------ /redbot easter-eggs
    @redbot.command(name="easter-eggs", description="Turn the bot's little 69 easter eggs (\"nice.\") on or off")
    @app_commands.describe(on="True = on (default), False = off. Leave empty to see the current setting")
    async def easter_eggs(self, interaction: discord.Interaction, on: bool | None = None) -> None:
        db = getattr(self.bot, "db", None)
        if db is None or interaction.guild_id is None:
            await interaction.response.send_message("This only works inside a server.", ephemeral=True)
            return
        if on is not None:
            await db.set_setting(interaction.guild_id, nice.SETTING, 1 if on else 0)
        state = await nice.enabled(db, interaction.guild_id)
        text = ("🏅 The 69 easter eggs are **on**: Nice awards in the recap, \"(nice)\" in /stats, Nice Day on 6.9. "
                "in the calendar and \"nice price\" on the blackboard. Nobody gets pinged for them."
                if state else "The 69 easter eggs are **off**.")
        if on is not None:
            text += "\n-# Change it again with `/redbot easter-eggs on:True` or `on:False`."
        await interaction.response.send_message(text, ephemeral=True)
        sessions = self.bot.get_cog("Sessions")
        if on is not None and sessions is not None:
            await sessions.sync_calendar(interaction.guild_id)  # Nice Day tile


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(Admin(bot))
