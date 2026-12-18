"""Slash commands and the automatic activity detection for the now-playing board."""

from __future__ import annotations

import logging
import time
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands, tasks

from ..board import get_text_channel
from ..cards import AddLinkView, LeaveConfirm, LfgNoteModal, all_players_text, still_playing_view
from ..db import Session
from ..games import clean_name, game_key

log = logging.getLogger(__name__)

NOT_IN_SERVER = (
    "I'm not a member of this server, only my commands are. That happens when the bot was added without the "
    "**bot** scope. Re-invite it with the invite link from the README (scopes `bot` and `applications.commands`), "
    "then try again."
)


BOARD_STATUS = {
    "ok": "Board refreshed.",
    "no_channel": "There is no board channel set up (any more), so there is nothing to refresh. "
                  "Pick one with `/redbot board channel`. Old board messages from before can simply be deleted.",
    "channel_missing": "I can't find or see the board channel any more. Pick it again with `/redbot board channel`.",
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
REMIND_CHECK_MINUTES = 5
MIN_ANSWER_TIME = 10 * 60  # don't ask any more if the entry ends sooner than this (e.g. the bot was offline)


def reminder_lead(duration: float) -> float:
    """How long before a manual entry ends we ask "Are you still playing it?".

    A day before (Dominik), but a day before a 1-day entry would be right when it was added, so short entries are
    asked after three quarters of their time: 1 day -> 6 hours before, 2 days -> 12 hours before."""
    return 86400 if duration >= 3 * 86400 else duration / 4


class Playing(commands.Cog):
    def __init__(self, bot: "RedBot"):  # noqa: F821 (imported lazily to avoid a cycle)
        self.bot = bot

    async def cog_load(self) -> None:
        if self.bot.config.auto_detect:
            self.rescan.start()
        self.remind_expiring.start()

    async def cog_unload(self) -> None:
        self.rescan.cancel()
        self.remind_expiring.cancel()

    @tasks.loop(minutes=REMIND_CHECK_MINUTES)
    async def remind_expiring(self) -> None:
        try:
            await self.send_still_playing()
        except Exception:
            log.exception("Still-playing reminders failed")

    @remind_expiring.before_loop
    async def _before_remind(self) -> None:
        await self.bot.wait_until_ready()

    async def send_still_playing(self, now: float | None = None) -> int:
        """DM members whose manual entry ends soon: "Are you still playing it?". Returns how many were sent.

        Each entry is asked once per end time (stored in the database, so a restart doesn't ask again). Members
        with DMs closed aren't asked: their entry simply ends."""
        now = now or time.time()
        sent = 0
        for s in await self.bot.db.sessions_to_remind(now, reminder_lead):
            await self.bot.db.set_reminded(s)
            guild = self.bot.get_guild(s.guild_id)
            if guild is None or s.expires_at - now < MIN_ANSWER_TIME:
                continue
            days = max(1, round((s.expires_at - s.started_at) / 86400))
            text = (f"Are you still playing **{s.game_name}**? Your entry on the **{guild.name}** game board ends "
                    f"<t:{int(s.expires_at)}:R>.\n**Yes** keeps you on it for another {days} day"
                    f"{'s' if days != 1 else ''}, **No** removes you now. No answer: it ends on its own.")
            try:
                user = self.bot.get_user(s.user_id) or await self.bot.fetch_user(s.user_id)
                await user.send(text, view=still_playing_view(s.guild_id, s.game_key))
                sent += 1
            except (discord.Forbidden, discord.NotFound):
                log.info("Can't DM %s about %s, the entry will just end", s.user_id, s.game_key)
            except discord.HTTPException:
                log.exception("Still-playing DM to %s failed", s.user_id)
        return sent

    async def answer_still_playing(self, interaction: discord.Interaction, guild_id: int, key: str,
                                   still_playing: bool) -> None:
        """Yes / No in the "Are you still playing it?" DM."""
        uid = interaction.user.id
        current = next((s for s in await self.bot.db.user_sessions(guild_id, uid) if s.game_key.startswith(key)),
                       None)
        if current is None:
            await interaction.response.edit_message(
                content="This entry has already ended. Add the game again with **Add a game** on the board.", view=None)
            return
        name = current.game_name
        if current.source == "auto":
            text = f"You're playing **{name}** right now, so you're on the board anyway."
        elif still_playing:
            end = await self.bot.db.renew_session(current)
            text = f"👍 Great, you stay on **{name}** until <t:{int(end)}:f>."
        else:
            await self.bot.db.delete_session(guild_id, uid, game_key=current.game_key)
            await self.bot.db.hide_recent(guild_id, uid, current.game_key)
            text = f"OK, removed you from **{name}**."
        await interaction.response.edit_message(content=text, view=None)
        await self.bot.board.sync(guild_id)

    @tasks.loop(minutes=RESCAN_MINUTES)
    async def rescan(self) -> None:
        """Safety net: catch players whose status change we missed (e.g. during a reconnect)."""
        # Refresh artwork of games on the board (looked up again once a day if something is missing).
        for name in await self.bot.db.active_game_names():
            try:
                await self.bot.resolver.resolve(name)
            except Exception:
                log.exception("Lookup for %s failed", name)
        for guild in self.bot.guilds:
            self.bot.board.mark_dirty(guild.id)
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
        return " (No board channel is set up yet, an admin can do that with `/redbot board channel`.)"

    # ------------------------------------------------------------------ /playing
    @app_commands.command(name="playing", description="Show the server what you're playing right now")
    @app_commands.describe(
        game="The game you're playing",
        looking_for_players="Do you want others to join you?",
        note="Optional: e.g. 'ranked, need 2 more' or 'chilling, anyone welcome'",
        days="How many days to keep this on the board (default from settings)",
    )
    async def playing(
        self,
        interaction: discord.Interaction,
        game: app_commands.Range[str, 1, 100],
        looking_for_players: bool = False,
        note: app_commands.Range[str, 1, 150] | None = None,
        days: app_commands.Range[int, 1, 14] | None = None,
    ) -> None:
        await self.add_manual(interaction, game, looking_for_players, note, days)

    async def add_manual(self, interaction: discord.Interaction, game: str, looking_for_players: bool,
                         note: str | None, days: int | None) -> None:
        """/playing and the board's "Add a game" form."""
        if not await self._guild_only(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        resolved = await self.bot.resolver.resolve(game)
        now = time.time()
        duration = (days or self.bot.config.default_days) * 86400
        current = await self.bot.db.get_session(interaction.guild.id, interaction.user.id, resolved.game_key)
        playing_now = current is not None and current.source == "auto"
        if playing_now:
            # Discord shows them playing it right now: the detected entry stays (afterwards "Played recently", like
            # every detected player). Only the note and "looking for players" are taken over.
            current.note, current.lfg = note, looking_for_players
            await self.bot.db.upsert_session(current)
        else:
            await self.bot.db.upsert_session(Session(
                guild_id=interaction.guild.id, user_id=interaction.user.id, game_key=resolved.game_key,
                game_name=resolved.display_name, note=note, lfg=looking_for_players, source="manual",
                started_at=now, expires_at=now + duration,
            ))
        await self.bot.db.set_dismissed(interaction.guild.id, interaction.user.id, None)
        lfg = " and that you're looking for players" if looking_for_players else ""
        if playing_now:
            text = (f"Discord already shows you playing **{resolved.display_name}**, so you're on the board as "
                    f"playing now{lfg}. When you stop, you're listed under \"Played recently\".")
        else:
            text = f"Got it: you're playing **{resolved.display_name}**{lfg} until <t:{int(now + duration)}:f>."
        text += await self._board_hint(interaction.guild.id)
        if resolved.store_url:
            await interaction.followup.send(text, ephemeral=True)
        else:
            # Dominik: games that aren't on Steam (e.g. WoW on Battle.net) get no link, so ask for one.
            text += (f"\n🔗 I couldn't find **{resolved.display_name}** on Steam, so its name on the board isn't a "
                     "link. Do you have a store link (Battle.net, Epic, ...)?")
            await interaction.followup.send(text, view=AddLinkView(self, resolved.game_key), ephemeral=True)
        await self.bot.board.sync(interaction.guild.id)  # show it right away, like the card buttons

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

    @app_commands.command(name="stop-playing", description="Tell the board you stopped playing")
    async def stop_playing(self, interaction: discord.Interaction) -> None:
        if not await self._guild_only(interaction):
            return
        gid = interaction.guild.id
        detected = await self.bot.db.user_sessions(gid, interaction.user.id, source="auto")
        removed = await self.bot.db.delete_session(gid, interaction.user.id)
        self.bot.board.mark_dirty(gid)
        if not removed:
            msg = "You aren't shown as playing anything right now."
        else:
            msg = "OK, you're no longer shown as playing right now."
            days = await self.bot.db.retention_days(gid)
            if days and detected:  # manual entries don't stay under "Played recently"
                msg += (f" The board still lists you under **Last played** for {days} days. "
                        "Press **Leave** on a card to remove yourself from that game completely.")
            if self.bot.config.auto_detect:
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
    # The /redbot board commands live in cogs/admin.py and call these methods.

    async def board_channel(self, interaction: discord.Interaction, channel: Any) -> None:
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

    async def board_refresh(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        result = await self.bot.board.sync(interaction.guild_id)
        if self.bot.config.auto_detect and result == "ok" and interaction.guild:
            await self.scan_guild(interaction.guild)
            result = await self.bot.board.sync(interaction.guild_id)
        await interaction.followup.send(BOARD_STATUS[result], ephemeral=True)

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
        # Everything else reads the saved picture when it next draws (server cards, event and wishlist cards, recap);
        # Discord events already planned keep their old picture unless they're updated here.
        sessions = self.bot.get_cog("Sessions")
        if sessions is not None:
            await sessions.refresh_event_pictures(interaction.guild.id, resolved.game_key)
        await interaction.followup.send(
            f"Picture for **{resolved.display_name}** updated. It's used everywhere this game is shown: board card, "
            "game server card, event and wishlist cards, Discord events and the recap. If a card shows the "
            "game's name instead, the link isn't a direct picture (it should end in .png, .jpg or .webp; right-click "
            "the image → Copy image address).", ephemeral=True)

    async def member_game_link(self, interaction: discord.Interaction, game_key: str, url: str) -> None:
        """"Add store link" after adding a game. Members may only fill in a missing link; changing one is for admins."""
        url = url.strip()
        if not url.startswith("https://") or " " in url:
            await interaction.response.send_message(
                "That isn't a full https:// link, so nothing changed. Press **Add store link** to try again.",
                ephemeral=True)
            return
        game = await self.bot.db.get_game(game_key)
        if game is None:
            await interaction.response.send_message("I don't know this game any more.", ephemeral=True)
            return
        if game.store_url:
            await interaction.response.send_message(
                f"**{game.display_name}** already links to <{game.store_url}>. Admins can change it with "
                "`/redbot board game-link`.", ephemeral=True)
            return
        game.store_url, game.link_locked = url, True
        await self.bot.db.save_game(game)
        log.info("%s set the store link of %s to %s", interaction.user, game.display_name, url)
        await interaction.response.send_message(
            f"Thanks! **{game.display_name}** on the board now links to <{url}>.", ephemeral=True)
        if interaction.guild_id:
            await self.bot.board.sync(interaction.guild_id)

    async def game_link(self, interaction: discord.Interaction, game: str, url: str | None) -> None:
        """/redbot board game-link: the link behind the game's name on every card (e.g. Battle.net for WoW)."""
        url = (url or "").strip() or None
        if url and (not url.startswith("https://") or " " in url or len(url) > 500):
            await interaction.response.send_message(
                "Please use a full https:// link, e.g. `https://us.shop.battle.net/...`.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        resolved = await self.bot.resolver.resolve(game)
        if url:
            resolved.store_url, resolved.link_locked = url, True
            await self.bot.db.save_game(resolved)
            text = f"The name **{resolved.display_name}** on the cards now links to <{url}>."
        else:
            resolved.store_url, resolved.link_locked = None, False
            await self.bot.db.save_game(resolved)
            resolved = await self.bot.resolver.resolve(game, refresh=True)  # back to the Steam link, if there is one
            text = (f"**{resolved.display_name}** uses the automatic link again: "
                    + (f"<{resolved.store_url}>." if resolved.store_url else "none found, so the name isn't a link."))
        await self.bot.board.sync(interaction.guild.id)
        await interaction.followup.send(text, ephemeral=True)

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
                     "**Board channel:** ❌ not set, so nothing is detected or shown. Use `/redbot board channel`.")
        live = await self.bot.db.user_sessions(interaction.guild_id, member.id)
        lines.append("**Playing now on the board:** " + (", ".join(f"{s.game_name} ({s.source})" for s in live)
                                                          if live else "nothing"))
        if await self.bot.db.is_auto_opted_out(interaction.guild_id, member.id):
            lines.append("⚠️ This member turned auto-detect off with `/auto-detect`.")
        await interaction.followup.send("\n".join(lines)[:1900], ephemeral=True)

    async def board_ignore(self, interaction: discord.Interaction, game: str) -> None:
        await interaction.response.defer(ephemeral=True)
        resolved = await self.bot.resolver.resolve(game)
        await self.bot.db.set_ignored(interaction.guild_id, resolved.game_key, resolved.display_name, True)
        await self.bot.board.sync(interaction.guild_id)
        await interaction.followup.send(
            f"**{resolved.display_name}** won't be picked up automatically any more. Members can still add it "
            f"with `/playing`. Undo with `/redbot board unignore`.\n{await self._ignore_list(interaction.guild_id)}",
            ephemeral=True)

    async def board_unignore(self, interaction: discord.Interaction, game: str) -> None:
        resolved_key = game_key(game)
        removed = await self.bot.db.set_ignored(interaction.guild_id, resolved_key, game, False)
        if not removed:
            resolved = await self.bot.resolver.resolve(game)
            removed = await self.bot.db.set_ignored(interaction.guild_id, resolved.game_key, game, False)
        text = f"**{game}** is detected automatically again." if removed else f"**{game}** wasn't on the ignore list."
        await interaction.response.send_message(f"{text}\n{await self._ignore_list(interaction.guild_id)}",
                                                ephemeral=True)
        if removed and interaction.guild:
            await self.scan_guild(interaction.guild)

    async def board_retention(self, interaction: discord.Interaction, days: int) -> None:
        await interaction.response.defer(ephemeral=True)
        await self.bot.db.set_setting(interaction.guild_id, "board_retention_days", days)
        await self.bot.board.sync(interaction.guild_id)
        text = (f"Games now stay on the board for **{days} day{'s' if days != 1 else ''}** after someone last played "
                "them, with a \"last played\" time." if days else
                "The board now only shows what people are playing **right now**.")
        await interaction.followup.send(text, ephemeral=True)

    async def _board_games(self, guild_id: int) -> dict[str, str]:
        """Games on the board right now: key -> name."""
        days = await self.bot.db.retention_days(guild_id)
        games = {r.game_key: r.game_name for r in await self.bot.db.recent_plays(guild_id, time.time() - days * 86400)}
        games.update({s.game_key: s.game_name for s in await self.bot.db.guild_sessions(guild_id)})
        return games

    async def board_card_autocomplete(self, interaction: discord.Interaction, current: str):
        games = await self._board_games(interaction.guild_id)
        return [app_commands.Choice(name=name[:100], value=key[:100]) for key, name in sorted(
            games.items(), key=lambda kv: kv[1].lower()) if current.lower() in name.lower()][:25]

    async def board_remove(self, interaction: discord.Interaction, game: str, ignore: bool) -> None:
        """/redbot board remove: take a card off the board even though people are on it."""
        await interaction.response.defer(ephemeral=True)
        gid = interaction.guild_id
        games = await self._board_games(gid)
        key = game if game in games else next((k for k, n in games.items() if n.lower() == game.lower()), None)
        if key is None:
            key = (await self.bot.resolver.resolve(game)).game_key
        name = games.get(key)
        if name is None:
            await interaction.followup.send(f"**{game}** isn't on the board.", ephemeral=True)
            return
        players = await self.bot.db.remove_from_board(gid, key)
        text = f"Removed **{name}** from the board ({len(players)} member{'s' if len(players) != 1 else ''})."
        if ignore:
            await self.bot.db.set_ignored(gid, key, name, True)
            text += (" It's on the ignore list now, so playing it won't bring it back. Members can still add it by "
                     "hand. Undo with `/redbot board unignore`.")
        else:
            text += (" It comes back when someone starts playing it again or adds it by hand. To keep it off for "
                     "good, use `ignore:True` (or `/redbot board ignore`).")
        await interaction.followup.send(text, ephemeral=True)
        await self.bot.board.sync(gid)

    async def ignored_autocomplete(self, interaction: discord.Interaction, current: str):
        names = [n for _, n in await self.bot.db.ignored_games(interaction.guild_id)]
        return [app_commands.Choice(name=n[:100], value=n[:100]) for n in names
                if current.lower() in n.lower()][:25]

    async def _ignore_list(self, guild_id: int) -> str:
        names = [n for _, n in await self.bot.db.ignored_games(guild_id)]
        return "Ignored: " + (", ".join(names) if names else "nothing")

    # ------------------------------------------------------------------ card buttons
    async def handle_board_button(self, interaction: discord.Interaction, action: str, key: str) -> None:
        if interaction.guild_id is None:
            return
        game = await self.bot.db.get_game_by_key_prefix(key)
        if game is None:
            await interaction.response.send_message("This game isn't on the board any more.", ephemeral=True)
            return
        gid, uid = interaction.guild_id, interaction.user.id
        if action == "all":
            await self.show_all_players(interaction, game)
            return
        current = await self.bot.db.get_session(gid, uid, game.game_key)
        on_this = current is not None

        if action == "join":
            if on_this:
                await interaction.response.send_message(f"You're already on **{game.display_name}**.", ephemeral=True)
                return
            now = time.time()
            days = self.bot.config.default_days
            await self.bot.db.upsert_session(Session(
                guild_id=gid, user_id=uid, game_key=game.game_key, game_name=game.display_name, note=None,
                lfg=False, source="manual", started_at=now, expires_at=now + days * 86400))
            await self.bot.db.set_dismissed(gid, uid, None)
            await self._refresh_soon(interaction, f"Added you to **{game.display_name}** for {days} day{'s' if days != 1 else ''}.")
        elif action == "lfg":
            if on_this and current.lfg:
                current.lfg = False
                current.note = None
                await self.bot.db.upsert_session(current)
                await self._refresh_soon(interaction, "You're no longer marked as looking for players.")
            else:
                await interaction.response.send_modal(LfgNoteModal(self, game.game_key))
        elif action == "leave":
            days = await self.bot.db.retention_days(gid)
            recent = days and any(
                r.user_id == uid and r.game_key == game.game_key
                for r in await self.bot.db.recent_plays(gid, time.time() - days * 86400))
            if not on_this and not recent:
                await interaction.response.send_message("You're not on this card.", ephemeral=True)
                return
            until = current and (current.expires_at or current.listed_until)
            what = f"Your entry (shown until <t:{int(until)}:f>) is removed. " if until else ""
            await interaction.response.send_message(
                f"Remove yourself from **{game.display_name}**? {what}Your other games stay.",
                view=LeaveConfirm(self, game.game_key), ephemeral=True)

    async def show_all_players(self, interaction: discord.Interaction, game: Any) -> None:
        """"👥 All players" on a card: everyone on it, with times, only for the member who pressed it."""
        gid = interaction.guild_id
        players = [s for s in await self.bot.db.guild_sessions(gid) if s.game_key == game.game_key]
        days = await self.bot.db.retention_days(gid)
        recent = [r for r in await self.bot.db.recent_plays(gid, time.time() - days * 86400)
                  if r.game_key == game.game_key] if days else []
        if not players and not recent:
            await interaction.response.send_message(f"Nobody is on **{game.display_name}** right now.",
                                                    ephemeral=True)
            return
        await interaction.response.send_message(all_players_text(game.display_name, players, recent),
                                                ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

    async def leave_game(self, interaction: discord.Interaction, game_key: str) -> None:
        """"Remove me" in the Leave confirmation."""
        gid, uid = interaction.guild_id, interaction.user.id
        game = await self.bot.db.get_game(game_key)
        current = await self.bot.db.get_session(gid, uid, game_key)
        name = game.display_name if game else game_key
        if current is not None:
            await self.bot.db.delete_session(gid, uid, game_key=game_key)
            if current.source == "auto":
                await self.bot.db.set_dismissed(gid, uid, game_key)
        await self.bot.db.hide_recent(gid, uid, game_key)
        await interaction.response.edit_message(content=f"Removed you from **{name}**. Your other games stay.",
                                                view=None)
        await self.bot.board.sync(gid)

    async def set_lfg(self, interaction: discord.Interaction, game_key: str, note: str | None) -> None:
        game = await self.bot.db.get_game(game_key)
        gid, uid = interaction.guild_id, interaction.user.id
        current = await self.bot.db.get_session(gid, uid, game_key)
        now = time.time()
        if current:
            current.lfg, current.note = True, note
            if current.source == "manual":
                current.expires_at = max(current.expires_at or 0, now + self.bot.config.default_days * 86400)
            await self.bot.db.upsert_session(current)
        else:
            await self.bot.db.upsert_session(Session(
                guild_id=gid, user_id=uid, game_key=game_key, game_name=game.display_name if game else game_key,
                note=note, lfg=True, source="manual", started_at=now,
                expires_at=now + self.bot.config.default_days * 86400))
        await self._refresh_soon(interaction, "You're marked as **looking for players**. Have fun!")

    async def _refresh_soon(self, interaction: discord.Interaction, text: str) -> None:
        await interaction.response.send_message(text, ephemeral=True)
        await self.bot.board.sync(interaction.guild_id)  # buttons should feel instant, so don't wait for the loop

    # ------------------------------------------------------------------ auto-detect
    async def update_from_presence(self, member: discord.Member) -> None:
        if member.bot or not self.bot.config.auto_detect:
            return
        gid, uid = member.guild.id, member.id
        if not await self.bot.db.get_board_channel(gid):
            return
        if await self.bot.db.is_auto_opted_out(gid, uid):
            return
        auto = await self.bot.db.user_sessions(gid, uid, source="auto")  # at most one
        current = auto[0] if auto else None
        activity = playing_activity(member)
        if activity is None:
            await self.bot.db.set_dismissed(gid, uid, None)
            if current:
                await self.bot.db.delete_session(gid, uid, source="auto")
                self.bot.board.mark_dirty(gid)
            return
        name, icon, application_id = activity
        game = await self.bot.resolver.resolve(name, fallback_icon=icon, application_id=application_id)
        ignored = await self.bot.db.is_ignored(gid, game.game_key)
        dismissed = await self.bot.db.get_dismissed(gid, uid)
        same_game = await self.bot.db.get_session(gid, uid, game.game_key)
        if same_game is not None and same_game.source == "manual":
            # They added this game by hand and are now really playing it. Dominik: the detected entry replaces the
            # manual one (no 📌, no end date, no "still playing?" DM); when they stop they're under "Played recently"
            # like any detected player. Note and "looking for players" stay.
            await self.bot.db.upsert_session(Session(
                guild_id=gid, user_id=uid, game_key=game.game_key, game_name=same_game.game_name,
                note=same_game.note, lfg=same_game.lfg, source="auto", started_at=time.time(), expires_at=None))
            self.bot.board.mark_dirty(gid)
            return
        if ignored or dismissed == game.game_key:
            # Ignored game, or the member pressed "Leave" on it. Whatever game was detected before has ended.
            if current and current.game_key != game.game_key:
                await self.bot.db.delete_session(gid, uid, source="auto")
                self.bot.board.mark_dirty(gid)
            return
        if dismissed:
            await self.bot.db.set_dismissed(gid, uid, None)  # playing something else now
        if current and current.game_key == game.game_key:
            return
        await self.bot.db.upsert_session(Session(  # also ends the previously detected game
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
        offline_since = getattr(self.bot, "offline_since", None)
        ended_at = offline_since if isinstance(offline_since, (int, float)) else None
        if await self.bot.db.delete_auto_sessions_except(guild.id, playing_now, ended_at=ended_at):
            self.bot.board.mark_dirty(guild.id)
        self.bot.board.mark_dirty(guild.id)


async def setup(bot) -> None:
    await bot.add_cog(Playing(bot))
