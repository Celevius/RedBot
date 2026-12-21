"""The activity recap post (/redbot recap): posts on the admins' schedule and deletes it again when its time is up.

Replaces the old weekly stats post (/redbot stats weekly). Servers that had it switch over by themselves: same
channel, every Monday at 10:00, covering the week before, kept.
"""

from __future__ import annotations

import asyncio
import io
import logging
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import discord
from discord.ext import commands, tasks

from ..banner_image import Banners
from ..board import NO_PING, RESOLVE_MENTIONS, card_game, card_picture, get_text_channel
from ..members import display_names
from .. import nice
from ..recap import (MEDAL_FILE, MEDAL_PATH, RECAP_FILE, Recap, RecapConfig, build_recap, default_days, describe, latest_due, next_slot,
                     parse_clock, parse_keep, render_awards, render_recap, window)
from ..recap_image import render_recap_png
from ..timeparse import zone_label

log = logging.getLogger(__name__)

NOT_IN_SERVER = "This only works inside a server."


def recap_files(png: bytes, recap: Recap) -> dict[str, Any]:
    """send() keyword arguments for the poster, plus the gold medal when the recap has a Nice award card."""
    poster = discord.File(io.BytesIO(png), filename=RECAP_FILE)
    if render_awards(recap, True) is None:
        return {"file": poster}
    return {"files": [poster, discord.File(MEDAL_PATH, filename=MEDAL_FILE)]}


class RecapCog(commands.Cog, name="Recap"):
    def __init__(self, bot) -> None:
        self.bot = bot
        self._banners: Banners | None = None
        self._migrated = False

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.bot.config.timezone)

    async def cog_load(self) -> None:
        self.loop.start()

    async def cog_unload(self) -> None:
        self.loop.cancel()

    def _banner_maker(self) -> Banners:
        if self._banners is None:  # the web session exists only once the bot has started
            self._banners = Banners(getattr(self.bot, "http_session", None))
        return self._banners

    # ------------------------------------------------------------------ numbers + picture
    async def make(self, guild_id: int, since: datetime, until: datetime,
                   label: str | None = None) -> tuple[Recap, dict[int, str], bytes]:
        """The recap's numbers, member names and poster. Also used by /stats (label = its period name)."""
        db = self.bot.db
        s, u = since.timestamp(), until.timestamp()
        eggs = await nice.enabled(db, guild_id)
        # The Nice awards' milestones ("crossed 69 h in Valheim") need all play time, not only this period's.
        entries = await db.play_entries(guild_id, 0 if eggs else s, u)
        first = await db.first_play_at(guild_id)
        recap = build_recap(entries, await db.games_played_before(guild_id, s), since, until,
                            await db.count_events(guild_id, s, u), history_before=first is not None and first < s)
        recap.label = label
        recap.easter_eggs = eggs
        if eggs:
            given = await db.given_awards(guild_id)
            found = nice.find_awards(entries, recap.stats, s, u, recap.period_phrase, until.date().isoformat(),
                                     milestones=label is None)  # /stats shows only what its own numbers show
            recap.awards = [a for a in found if (a.user_id, a.key) not in given]
        wanted = {p.user_id for p in recap.stats.players[:5]} | {n.first_user for n in recap.new_games}
        names = await display_names(self.bot, guild_id, wanted)
        art: dict[str, bytes | None] = {}
        for g in recap.stats.games[:3]:
            game = await card_game(self.bot, g.game_key)
            source = card_picture(game)  # an admin's picture (/redbot board game-icon) wins
            art[g.game_key] = (await self._banner_maker().get(source, g.game_name))[1] if source else None
        png = await asyncio.to_thread(render_recap_png, recap, names, art)
        return recap, names, png

    async def post(self, guild_id: int, cfg: RecapConfig, since: datetime, until: datetime) -> discord.Message | None:
        """Post the recap in the configured channel and remember when to delete it."""
        channel = await get_text_channel(self.bot, cfg.channel_id)
        if channel is None:
            log.warning("Recap channel %s in server %s is gone or hidden from me", cfg.channel_id, guild_id)
            return None
        recap, _, png = await self.make(guild_id, since, until)
        delete_at = time.time() + cfg.keep_minutes * 60 if cfg.keep_minutes else None
        can_attach = channel.permissions_for(channel.guild.me).attach_files
        view = render_recap(recap, can_attach, delete_at, with_medal=can_attach)
        files = recap_files(png, recap) if can_attach else {}
        if not can_attach:
            log.warning("Recap in server %s: no Attach Files permission in #%s, posting text only", guild_id,
                        channel.name)
        # Post without pings, then edit with user mentions allowed so the names become clickable. Not silent:
        # Dominik wants members notified of a new recap (still no @pings, so it follows each member's channel
        # notification setting).
        msg = await channel.send(view=view, allowed_mentions=NO_PING, silent=False, **files)
        if delete_at:
            await self.bot.db.add_recap_post(guild_id, channel.id, msg.id, delete_at)
        if recap.awards:  # given now, so the next recap doesn't repeat them
            await self.bot.db.add_awards(guild_id, [(a.user_id, a.key, a.text) for a in recap.awards])
        try:
            await msg.edit(view=view, allowed_mentions=RESOLVE_MENTIONS)
        except discord.HTTPException:
            log.info("Could not make the recap's names clickable in server %s", guild_id)
        return msg

    # ------------------------------------------------------------------ admin commands
    async def get_config(self, guild_id: int) -> RecapConfig | None:
        return RecapConfig.from_json(await self.bot.db.get_setting(guild_id, "recap_config"))

    async def setup_recap(self, interaction: discord.Interaction, channel: Any | None, every: str | None,
                          weekday: int | None, month_day: int | None, at: str | None, look_back_days: int | None,
                          keep_for: str | None) -> None:
        from .sessions import check_channel  # avoid an import cycle

        gid = interaction.guild_id
        if gid is None:
            await interaction.response.send_message(NOT_IN_SERVER, ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        old = await self.get_config(gid)
        nothing_given = all(v is None for v in (channel, every, weekday, month_day, at, look_back_days, keep_for))
        if nothing_given:
            await interaction.followup.send(await self._status(gid, old), ephemeral=True)
            return
        if channel is None and old is None:
            await interaction.followup.send("Pick a **channel** for the recap the first time.", ephemeral=True)
            return
        cfg = replace(old) if old else RecapConfig(channel_id=channel.id)
        if channel is not None:
            target, error = await check_channel(self.bot, self.bot.get_guild(gid), channel.id)
            if error:
                await interaction.followup.send(error, ephemeral=True)
                return
            cfg.channel_id = target.id
        try:
            if every is not None:
                cfg.every = every
            if weekday is not None:
                cfg.weekday = weekday
            if month_day is not None:
                cfg.month_day = month_day
            if at is not None:
                cfg.hour, cfg.minute = parse_clock(at)
            if look_back_days is not None:
                cfg.lookback_days = look_back_days or None  # 0 = since the previous recap
            if keep_for is not None:
                cfg.keep_minutes = parse_keep(keep_for)
        except ValueError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        now = datetime.now(timezone.utc)
        if cfg.every == "2weeks" and (cfg.anchor is None or old is None or old.every != "2weeks"
                                      or old.weekday != cfg.weekday):
            cfg.anchor = None
            cfg.anchor = next_slot(now, cfg, self.tz).date().isoformat()  # the first one is the next such weekday
        await self.bot.db.set_setting(gid, "recap_config", cfg.to_json())
        # Start with the next posting time instead of posting a missed one right away.
        await self.bot.db.set_setting(gid, "recap_last_slot", now.timestamp())
        await interaction.followup.send("✅ Recap saved.\n" + await self._status(gid, cfg), ephemeral=True)

    async def _status(self, gid: int, cfg: RecapConfig | None) -> str:
        if cfg is None:
            return ("The recap is off. Turn it on with `/redbot recap setup channel:#channel` "
                    "(defaults: every Monday at 10:00, covering the week before, kept).")
        now = datetime.now(timezone.utc)
        nxt = next_slot(now, cfg, self.tz)
        since, until = window(nxt, cfg, self.tz)
        last_day = until - timedelta(days=1)
        return (f"**Recap in <#{cfg.channel_id}>:** {describe(cfg, zone_label(self.tz, nxt))}.\n"
                f"Next post <t:{int(nxt.timestamp())}:F> (<t:{int(nxt.timestamp())}:R>), covering "
                f"{since:%d.%m.} – {last_day:%d.%m.}\n"
                "-# Change any part with `/redbot recap setup`, preview with `/redbot recap now`, "
                "stop with `/redbot recap off`.")

    async def preview(self, interaction: discord.Interaction, post: bool) -> None:
        gid = interaction.guild_id
        if gid is None:
            await interaction.response.send_message(NOT_IN_SERVER, ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        cfg = await self.get_config(gid) or RecapConfig(channel_id=interaction.channel_id or 0)
        until = datetime.now(self.tz)
        since = until - timedelta(days=default_days(cfg))
        if post:
            if await self.get_config(gid) is None:
                await interaction.followup.send("Set up the recap first: `/redbot recap setup channel:#channel`.",
                                                ephemeral=True)
                return
            msg = await self.post(gid, cfg, since, until)
            await interaction.followup.send(f"Posted: {msg.jump_url}" if msg else
                                            f"I can't post in <#{cfg.channel_id}>. Check that the channel exists and "
                                            "I can see it.", ephemeral=True)
            return
        recap, _, png = await self.make(gid, since, until)
        view = render_recap(recap, True, None, footer="Preview, only you can see this. "
                                                      "Post it with /redbot recap now post:True", with_medal=True)
        await interaction.followup.send(view=view, **recap_files(png, recap), ephemeral=True,
                                        allowed_mentions=NO_PING)

    async def turn_off(self, interaction: discord.Interaction) -> None:
        gid = interaction.guild_id
        if gid is None:
            await interaction.response.send_message(NOT_IN_SERVER, ephemeral=True)
            return
        await self.bot.db.set_setting(gid, "recap_config", None)
        await interaction.response.send_message(
            "The recap is off. Posts that are due to disappear still will.", ephemeral=True)

    # ------------------------------------------------------------------ schedule
    async def _migrate_weekly_stats(self) -> None:
        """Servers that used /redbot stats weekly get the same post as a recap (once)."""
        now = datetime.now(timezone.utc).timestamp()
        for gid, channel_id in await self.bot.db.guilds_with("stats_channel_id"):
            if await self.get_config(gid) is None:
                cfg = RecapConfig(channel_id=channel_id)  # every Monday 10:00, the week before, kept
                await self.bot.db.set_setting(gid, "recap_config", cfg.to_json())
                await self.bot.db.set_setting(gid, "recap_last_slot", now)
                log.info("Server %s: weekly stats post switched to the recap", gid)
            await self.bot.db.set_setting(gid, "stats_channel_id", None)

    async def run_due(self, now: datetime) -> None:
        for gid, raw in await self.bot.db.guilds_with("recap_config"):
            cfg = RecapConfig.from_json(raw)
            if cfg is None:
                continue
            last = await self.bot.db.get_setting(gid, "recap_last_slot")
            if last is None:
                await self.bot.db.set_setting(gid, "recap_last_slot", now.timestamp())
                continue
            due = latest_due(datetime.fromtimestamp(last, timezone.utc), now, cfg, self.tz)
            if due is None:
                continue
            await self.bot.db.set_setting(gid, "recap_last_slot", due.timestamp())  # once, even if posting fails
            since, until = window(due, cfg, self.tz)
            try:
                await self.post(gid, cfg, since, until)
            except discord.HTTPException:
                log.exception("Recap post in server %s failed", gid)

    async def delete_expired(self, now: float) -> None:
        for gid, channel_id, message_id in await self.bot.db.due_recap_posts(now):
            channel = await get_text_channel(self.bot, channel_id)
            try:
                if channel is not None:
                    await channel.get_partial_message(message_id).delete()
            except discord.NotFound:
                pass  # already gone
            except discord.HTTPException as exc:
                if getattr(exc, "status", 0) >= 500:
                    continue  # Discord hiccup: try again next minute
                log.warning("Could not delete recap %s in server %s: %s", message_id, gid, exc)
            await self.bot.db.remove_recap_post(message_id)

    @tasks.loop(minutes=1)
    async def loop(self) -> None:
        now = datetime.now(timezone.utc)
        try:
            if not self._migrated:
                await self._migrate_weekly_stats()
                self._migrated = True
            await self.delete_expired(now.timestamp())
            await self.run_due(now)
        except Exception:
            log.exception("Recap loop failed")

    @loop.before_loop
    async def _before_loop(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot) -> None:
    await bot.add_cog(RecapCog(bot))

