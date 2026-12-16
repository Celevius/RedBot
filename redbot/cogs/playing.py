"""Slash commands and the automatic activity detection for the now-playing board."""

from __future__ import annotations

import logging
import time
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands, tasks

from ..board import get_text_channel
from ..db import Session
from ..games import clean_name

log = logging.getLogger(__name__)

NOT_IN_SERVER = (
    "I'm not a member of this server, only my commands are. That happens when the bot was added without the "
    "**bot** scope. Re-invite it with the invite link from the README (scopes `bot` and `applications.commands`), "
    "then try again."
)


BOARD_STATUS = {
    "ok": "Board refreshed.",
    "no_channel": "There is no board channel set up (any more), so there is nothing to refresh. "
                  "Pick one with `/board channel`. Old board messages from before can simply be deleted.",
    "channel_missing": "I can't find or see the board channel any more. Pick it again with `/board channel`.",
}


class TextChannelOption(app_commands.Transformer):
    """Lets Discord show only text/announcement channels, but doesn't need the channel in the bot's cache.

    discord.py's built-in TextChannel option fails with "Failed to convert ... to TextChannel" when the bot hasn't
    got the channel cached (e.g. it can't see it). We look the channel up ourselves and give a helpful message.
    """

    @property
    def type(self) -> discord.AppCommandOptionType:
        return discord.AppCommandOptionType.channel

    @property
    def channel_types(self) -> list[discord.ChannelType]:
        return [discord.ChannelType.text, discord.ChannelType.news]

    async def transform(self, interaction: discord.Interaction, value: Any) -> Any:
        return value  # an AppCommandChannel (or a cached channel); both have .id


GAME_ACTIVITY_TYPES = (discord.ActivityType.playing, discord.ActivityType.competing)


def playing_activity(member: discord.Member) -> tuple[str, str | None, int | None] | None:
    """Return (game name, artwork url, Discord application id) of the game in the member's status, if any."""
    for activity in member.activities:
        # "Competing in" is what some games (and custom launchers) report instead of "Playing".
        if activity.type in GAME_ACTIVITY_TYPES and activity.name:
            icon = getattr(activity, "large_image_url", None)
            return activity.name, icon, getattr(activity, "application_id", None)
    return None


RESCAN_MINUTES = 10


class Playing(commands.Cog):
    def __init__(self, bot: "RedBot"):  # noqa: F821 (imported lazily to avoid a cycle)
        self.bot = bot

    async def cog_load(self) -> None:
        if self.bot.config.auto_detect:
            self.rescan.start()

    async def cog_unload(self) -> None:
        self.rescan.cancel()

    @tasks.loop(minutes=RESCAN_MINUTES)
    async def rescan(self) -> None:
        """Safety net: catch players whose status change we missed (e.g. during a reconnect)."""
        for guild in self.bot.guilds:
            try:
                await self.scan_guild(guild)
            except Exception:
                log.exception("Rescan of %s failed", guild.id)

    @rescan.before_loop
    async def _before_rescan(self) -> None:
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------------ helpers
    async def _guild_only(self, interaction: discord.Interaction) -> bool:
        if interaction.guild is None:
            await interaction.response.send_message("This only works inside a server.", ephemeral=True)
            return False
        return True

    async def _board_hint(self, guild_id: int) -> str:
        channel_id = await self.bot.db.get_board_channel(guild_id)
        if channel_id:
            return f" It will show up in <#{channel_id}> shortly."
        return " (No board channel is set up yet, an admin can do that with `/board channel`.)"

    # ------------------------------------------------------------------ /playing
    @app_commands.command(name="playing", description="Show the server what you're playing right now")
    @app_commands.describe(
        game="The game you're playing",
        looking_for_players="Do you want others to join you?",
        note="Optional: e.g. 'ranked, need 2 more' or 'chilling, anyone welcome'",
        hours="How long to keep this on the board (default from settings)",
    )
    async def playing(
        self,
        interaction: discord.Interaction,
        game: app_commands.Range[str, 1, 100],
        looking_for_players: bool = False,
        note: app_commands.Range[str, 1, 150] | None = None,
        hours: app_commands.Range[int, 1, 12] | None = None,
    ) -> None:
        if not await self._guild_only(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        resolved = await self.bot.resolver.resolve(game)
        now = time.time()
        duration = (hours or self.bot.config.default_hours) * 3600
        await self.bot.db.upsert_session(Session(
            guild_id=interaction.guild.id, user_id=interaction.user.id, game_key=resolved.game_key,
            game_name=resolved.display_name, note=note, lfg=looking_for_players, source="manual",
            started_at=now, expires_at=now + duration,
        ))
        self.bot.board.mark_dirty(interaction.guild.id)
        lfg = " and that you're looking for players" if looking_for_players else ""
        await interaction.followup.send(
            f"Got it: you're playing **{resolved.display_name}**{lfg} until <t:{int(now + duration)}:t>."
            + await self._board_hint(interaction.guild.id),
            ephemeral=True,
        )

    @playing.autocomplete("game")
    async def game_autocomplete(self, interaction: discord.Interaction, current: str):
        if interaction.guild is None:
            return []
        names = await self.bot.db.known_game_names(interaction.guild.id, current)
        typed = clean_name(current)
        choices = [app_commands.Choice(name=n[:100], value=n[:100]) for n in names]
        if typed and typed.lower() not in (n.lower() for n in names):
            choices.insert(0, app_commands.Choice(name=typed[:100], value=typed[:100]))
        return choices[:25]

    @app_commands.command(name="stop-playing", description="Remove yourself from the now-playing board")
    async def stop_playing(self, interaction: discord.Interaction) -> None:
        if not await self._guild_only(interaction):
            return
        removed = await self.bot.db.delete_session(interaction.guild.id, interaction.user.id)
        self.bot.board.mark_dirty(interaction.guild.id)
        msg = "Removed you from the board." if removed else "You weren't on the board."
        if removed and self.bot.config.auto_detect:
            msg += " If Discord still shows you playing a game, it will be picked up again automatically " \
                   "(turn that off with `/auto-detect enabled:False`)."
        await interaction.response.send_message(msg, ephemeral=True)

    @app_commands.command(name="auto-detect", description="Choose whether your Discord game activity is shown automatically")
    async def auto_detect(self, interaction: discord.Interaction, enabled: bool) -> None:
        if not await self._guild_only(interaction):
            return
        gid, uid = interaction.guild.id, interaction.user.id
        await self.bot.db.set_auto_opt_out(gid, uid, not enabled)
        if not enabled:
            await self.bot.db.delete_session(gid, uid, source="auto")
            self.bot.board.mark_dirty(gid)
        elif isinstance(interaction.user, discord.Member):
            await self.update_from_presence(interaction.user)
        await interaction.response.send_message(
            "Your games will be detected automatically again." if enabled
            else "OK, your Discord activity won't be shown any more. `/playing` still works.",
            ephemeral=True,
        )

    @app_commands.command(name="version", description="Show which version of the bot is running")
    async def version(self, interaction: discord.Interaction) -> None:
        from .. import __version__

        started = getattr(self.bot, "started_at", None)
        text = (f"**RedBot {__version__}**, release notes: "
                f"<https://github.com/Celevius/RedBot/releases/tag/v{__version__}>")
        if started:
            text += f"\nRunning since <t:{int(started)}:R>."
        await interaction.response.send_message(text, ephemeral=True)

    # ------------------------------------------------------------------ admin
    board = app_commands.Group(
        name="board", description="Set up the now-playing board",
        default_permissions=discord.Permissions(manage_guild=True), guild_only=True,
    )

    @board.command(name="channel", description="Pick the channel that shows what everyone is playing")
    @app_commands.describe(channel="A text channel, ideally one where only the bot can post")
    async def board_channel(
        self, interaction: discord.Interaction, channel: app_commands.Transform[Any, TextChannelOption]
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        guild = self.bot.get_guild(interaction.guild_id)
        if guild is None:
            await interaction.followup.send(NOT_IN_SERVER, ephemeral=True)
            return
        target = await get_text_channel(self.bot, channel.id)
        if target is None:
            await interaction.followup.send(
                f"I can't see <#{channel.id}>. Give my role (or me) **View Channel** there "
                "(channel settings → Permissions), then try again.", ephemeral=True)
            return
        perms = target.permissions_for(guild.me)
        missing = [n for n, ok in (("View Channel", perms.view_channel), ("Send Messages", perms.send_messages),
                                   ("Embed Links", perms.embed_links),
                                   ("Read Message History", perms.read_message_history)) if not ok]
        if missing:
            await interaction.followup.send(
                f"I'm missing these permissions in {target.mention}: **{', '.join(missing)}**. "
                "Add them for my role in the channel settings → Permissions, then run this again.", ephemeral=True)
            return
        old = await self.bot.db.get_board_channel(guild.id)
        await self.bot.board.reset(guild.id, old)
        await self.bot.db.set_board_channel(guild.id, target.id)
        await self.bot.board.sync(guild.id)
        if self.bot.config.auto_detect:
            await self.scan_guild(guild)
        await interaction.followup.send(
            f"The board now lives in {target.mention}. Tip: let only the bot post there so it stays tidy.",
            ephemeral=True,
        )

    @board.command(name="refresh", description="Rebuild the board right now")
    async def board_refresh(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        result = await self.bot.board.sync(interaction.guild_id)
        if self.bot.config.auto_detect and result == "ok" and interaction.guild:
            await self.scan_guild(interaction.guild)
            result = await self.bot.board.sync(interaction.guild_id)
        await interaction.followup.send(BOARD_STATUS[result], ephemeral=True)

    @board.command(name="game-icon", description="Set the picture for a game (if the automatic one is wrong or missing)")
    @app_commands.describe(game="Game name as it appears on the board", image_url="Direct link to a PNG/JPG")
    async def game_icon(self, interaction: discord.Interaction, game: str, image_url: str) -> None:
        if not image_url.startswith("https://"):
            await interaction.response.send_message("Please use an https:// image link.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        resolved = await self.bot.resolver.resolve(game)
        resolved.icon_url = image_url
        resolved.icon_locked = True
        await self.bot.db.save_game(resolved)
        await self.bot.board.sync(interaction.guild.id)
        await interaction.followup.send(f"Icon for **{resolved.display_name}** updated.", ephemeral=True)

    game_icon.autocomplete("game")(game_autocomplete)

    @board.command(name="debug", description="Show what the bot sees of a member's activity")
    async def board_debug(self, interaction: discord.Interaction, member: discord.Member) -> None:
        await interaction.response.defer(ephemeral=True)
        guild = self.bot.get_guild(interaction.guild_id)
        cached = guild.get_member(member.id) if guild else None
        intents = self.bot.intents
        lines = [
            f"**Bot setup:** presence intent {'✅' if intents.presences else '❌'}, "
            f"members intent {'✅' if intents.members else '❌'}, auto-detect "
            f"{'on' if self.bot.config.auto_detect else 'off'}, "
            f"members loaded {len(guild.members) if guild else 0}/{guild.member_count if guild else '?'}",
            f"**{member.display_name}:** status `{cached.status if cached else 'unknown (not loaded)'}`",
        ]
        activities = cached.activities if cached else ()
        if not activities:
            lines.append("No activities visible to the bot. If Discord shows one, check the member's "
                         "Settings → Activity Privacy → \"Share your detected activities with others\".")
        for a in activities:
            counts = "✅ counts as a game" if a.type in GAME_ACTIVITY_TYPES and a.name else "➖ ignored"
            app = getattr(a, "application_id", None)
            lines.append(f"• type `{a.type.name}`, name `{a.name}`, kind `{type(a).__name__}`"
                         + (f", app id `{app}`" if app else "") + f" → {counts}")
        board_channel = await self.bot.db.get_board_channel(interaction.guild_id)
        lines.insert(1, f"**Board channel:** <#{board_channel}>" if board_channel else
                     "**Board channel:** ❌ not set, so nothing is detected or shown. Use `/board channel`.")
        session = await self.bot.db.get_session(interaction.guild_id, member.id)
        lines.append(f"**On the board:** {session.game_name} ({session.source})" if session else
                     "**On the board:** no")
        if await self.bot.db.is_auto_opted_out(interaction.guild_id, member.id):
            lines.append("⚠️ This member turned auto-detect off with `/auto-detect`.")
        await interaction.followup.send("\n".join(lines)[:1900], ephemeral=True)

    # ------------------------------------------------------------------ auto-detect
    async def update_from_presence(self, member: discord.Member) -> None:
        if member.bot or not self.bot.config.auto_detect:
            return
        gid, uid = member.guild.id, member.id
        if not await self.bot.db.get_board_channel(gid):
            return
        current = await self.bot.db.get_session(gid, uid)
        if current and current.source == "manual":
            return  # what people type themselves always wins
        if await self.bot.db.is_auto_opted_out(gid, uid):
            return
        activity = playing_activity(member)
        if activity is None:
            if current:
                await self.bot.db.delete_session(gid, uid, source="auto")
                self.bot.board.mark_dirty(gid)
            return
        name, icon, application_id = activity
        game = await self.bot.resolver.resolve(name, fallback_icon=icon, application_id=application_id)
        if current and current.game_key == game.game_key:
            return
        await self.bot.db.upsert_session(Session(
            guild_id=gid, user_id=uid, game_key=game.game_key, game_name=game.display_name, note=None,
            lfg=False, source="auto", started_at=time.time(), expires_at=None,
        ))
        log.info("Detected %s (%s) playing %s", member.display_name, uid, game.display_name)
        self.bot.board.mark_dirty(gid)

    @commands.Cog.listener()
    async def on_presence_update(self, before: discord.Member, after: discord.Member) -> None:
        old, new = playing_activity(before), playing_activity(after)
        if (old and old[0]) == (new and new[0]):
            return  # same game (rich presence details changing), nothing to do
        try:
            await self.update_from_presence(after)
        except Exception:
            log.exception("Could not update presence for %s", after.id)

    async def scan_guild(self, guild: discord.Guild) -> None:
        """After a (re)start: add everyone currently playing and drop stale automatic entries."""
        if not self.bot.config.auto_detect or not await self.bot.db.get_board_channel(guild.id):
            return
        if not guild.chunked:
            await guild.chunk()
        playing_now = set()
        for member in guild.members:
            if not member.bot and playing_activity(member):
                playing_now.add(member.id)
                try:
                    await self.update_from_presence(member)
                except Exception:  # one odd activity must not stop the scan for everyone else
                    log.exception("Could not add %s (%s)", member.display_name, member.id)
        if await self.bot.db.delete_auto_sessions_except(guild.id, playing_now):
            self.bot.board.mark_dirty(guild.id)
        self.bot.board.mark_dirty(guild.id)


async def setup(bot) -> None:
    await bot.add_cog(Playing(bot))
