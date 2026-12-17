"""Game wishlist: upcoming games with their dates, platforms and links, and who will buy what.
Settings: /redbot wishlist channel. Design: wishlist.py (message, card, form), wishlist_image.py (timeline)."""

from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import time
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import discord
from discord.ext import commands, tasks

from ..board import NO_PING, RESOLVE_MENTIONS, get_text_channel, card_game
from ..db import Game, WishGame
from ..games import lookup_steam_release, steam_appid
from ..members import display_names
from ..planner import view_hash
from ..wishdates import (DateError, Milestone, finished_since, link_name, parse_date, parse_links,
                         parse_date_fields, parse_platforms, sort_key, sort_milestones)
from ..wishlist import (WISHLIST_FILE, BuyPartView, DatesModal, DateValues, FixItView, InfoModal, InfoValues,
                        RemoveView, next_text, render_wish_card, render_wishlist, step_two)
from ..wishlist_image import TimelineRow, render_wishlist_png
from .sessions import CALENDAR_PERMISSIONS, check_channel

log = logging.getLogger(__name__)

LOOP_SECONDS = 30 * 60
STEAM_REFRESH = 24 * 3600   # Steam-filled release dates are checked again once a day
STEAM_PER_LOOP = 5          # at most this many Steam lookups per loop, to stay friendly with the store API
KEEP_DAYS_AFTER_OUT = 30    # a game leaves the wishlist this long after its last date passed


def _png_file(png: bytes) -> discord.File:
    return discord.File(io.BytesIO(png), filename=WISHLIST_FILE)


class Wishlist(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        self._locks: dict[int, asyncio.Lock] = {}
        self._warned: dict[int, set[str]] = {}

    async def cog_load(self) -> None:
        self.loop.start()

    async def cog_unload(self) -> None:
        self.loop.cancel()

    def today(self) -> date:
        """Today in the server's time zone (TIMEZONE)."""
        return datetime.now(ZoneInfo(self.bot.config.timezone)).date()

    # ------------------------------------------------------------------ the wishlist message
    async def _ordered(self, guild_id: int) -> list[WishGame]:
        today = self.today()
        return sorted(await self.bot.db.guild_wishes(guild_id),
                      key=lambda w: (sort_key(w.milestones, today), w.game_name.lower()))

    async def wishlist(self, guild_id: int, with_image: bool = True) -> tuple[discord.ui.LayoutView, bytes | None]:
        today = self.today()
        wishes = await self._ordered(guild_id)
        people = {w.id: await self.bot.db.wish_interest(w.id) for w in wishes}
        png = None
        if with_image:
            rows = [TimelineRow(w.game_name, w.milestones, sum(p.status == "buy" for p in people[w.id]))
                    for w in wishes]
            png = await asyncio.to_thread(render_wishlist_png, rows, today)
        return render_wishlist(wishes, people, today, with_image=with_image), png

    async def sync(self, guild_id: int) -> bool:
        """Edit the wishlist message in place (silently); post it if it's missing. Never raises."""
        try:
            await self._sync(guild_id)
        except discord.HTTPException as e:
            self._warn_once(guild_id, f"http:{e.status}:{getattr(e, 'code', 0)}",
                            "Could not update the game wishlist in server %s: %s. Check my permissions in the "
                            "wishlist channel (View Channel, Send Messages, Embed Links, Attach Files, Read Message "
                            "History).", guild_id, e)
            return False
        self._warned[guild_id] = {k for k in self._warned.get(guild_id, set()) if not k.startswith("http:")}
        return True

    def _warn_once(self, guild_id: int, key: str, msg: str, *args) -> None:
        keys = self._warned.setdefault(guild_id, set())
        if key not in keys:
            keys.add(key)
            log.warning(msg, *args)

    async def _sync(self, guild_id: int) -> None:
        lock = self._locks.setdefault(guild_id, asyncio.Lock())
        async with lock:
            channel_id = await self.bot.db.get_setting(guild_id, "wishlist_channel_id")
            if not channel_id:
                return
            channel = await get_text_channel(self.bot, channel_id)
            if channel is None:
                self._warn_once(guild_id, "channel", "Wishlist channel %s in server %s is gone or hidden from me",
                                channel_id, guild_id)
                return
            me = getattr(channel.guild, "me", None)
            can_attach = me is None or channel.permissions_for(me).attach_files
            if not can_attach:
                self._warn_once(guild_id, "attach", "No Attach Files permission in #%s (server %s): the wishlist "
                                "has no timeline picture. Give my role Attach Files there.", channel, guild_id)
            view, png = await self.wishlist(guild_id, with_image=can_attach)
            digest = ("img:" + view_hash(view) + hashlib.sha1(png).hexdigest()[:16]) if png else "txt:" + view_hash(view)
            message_id = await self.bot.db.get_setting(guild_id, "wishlist_message_id")
            if message_id and digest == await self.bot.db.get_setting(guild_id, "wishlist_hash"):
                return
            if message_id:
                try:
                    await channel.get_partial_message(message_id).edit(
                        view=view, attachments=[_png_file(png)] if png else [], allowed_mentions=RESOLVE_MENTIONS)
                    await self.bot.db.set_setting(guild_id, "wishlist_hash", digest)
                    return
                except discord.NotFound:
                    pass  # deleted by someone: post a new one
            # Post without pings, then edit with user mentions allowed so the names become clickable.
            kwargs = {"file": _png_file(png)} if png else {}
            msg = await channel.send(view=view, allowed_mentions=NO_PING, silent=True, **kwargs)
            await self.bot.db.set_setting(guild_id, "wishlist_message_id", msg.id)
            await msg.edit(view=view, attachments=[_png_file(png)] if png else [], allowed_mentions=RESOLVE_MENTIONS)
            await self.bot.db.set_setting(guild_id, "wishlist_hash", digest)

    # ------------------------------------------------------------------ adding and editing
    def _can_remove(self, interaction: discord.Interaction, w: WishGame) -> bool:
        """Everyone can edit a game (Dominik: dates change and whoever added it may not be around). Removing it,
        with everyone's sign-ups, stays with whoever added it and admins."""
        if interaction.user.id == w.added_by:
            return True
        perms = getattr(interaction.user, "guild_permissions", None)
        return bool(perms and perms.manage_guild)

    async def save_info(self, interaction: discord.Interaction, values: InfoValues, wish_id: int | None) -> None:
        """Form 1 ("Game info") was sent: game, platforms, links, note. A new game then goes on to the dates form."""
        gid = interaction.guild_id
        if gid is None:
            await interaction.response.send_message("This only works inside a server.", ephemeral=True)
            return
        try:
            links = parse_links(values.links)
        except DateError as e:
            await interaction.response.send_message(
                f"Something in the form needs fixing:\n{e}\nPress **Fix it** to change it, nothing is lost.",
                view=FixItView(lambda: InfoModal(self, values, wish_id)), ephemeral=True)
            return
        platforms = parse_platforms(values.platforms)
        await interaction.response.defer(ephemeral=True, thinking=True)
        old = await self.bot.db.get_wish(wish_id) if wish_id else None
        if wish_id and (old is None or old.guild_id != gid):
            await interaction.followup.send("That game isn't on the wishlist any more.", ephemeral=True)
            return
        game = await self.bot.resolver.resolve(values.game)
        if not old or old.game_key != game.game_key:
            existing = await self.bot.db.find_wish(gid, game.game_key)
            if existing:
                await interaction.followup.send(
                    f"**{discord.utils.escape_markdown(existing.game_name)}** is already on the wishlist. Pick it "
                    "from the menu under the timeline to change it or sign up.", ephemeral=True)
                return
        milestones = old.milestones if old else []
        milestones, platforms, links, steam_note = await self._steam_fill(game, milestones, platforms, links)
        note = values.note or None
        if old:
            await self.bot.db.update_wish(old.id, game_key=game.game_key, game_name=game.display_name,
                                          milestones=milestones, platforms=platforms, links=links, note=note,
                                          steam_checked_at=time.time(), edited_by=interaction.user.id)
            wish = await self.bot.db.get_wish(old.id)
            log.info("%s edited wishlist game %s", interaction.user, game.display_name)
        else:
            wish = await self.bot.db.add_wish(gid, game.game_key, game.display_name, milestones, platforms, links,
                                              note, interaction.user.id)
            await self.bot.db.update_wish(wish.id, steam_checked_at=time.time())
            log.info("%s added %s to the wishlist", interaction.user, game.display_name)
        await self.sync(gid)
        name = discord.utils.escape_markdown(wish.game_name)
        if old:
            await interaction.followup.send(f"Updated **{name}**." + steam_note,
                                            view=await self._card(interaction, wish), ephemeral=True)
        else:
            await interaction.followup.send(view=step_two(wish, f"Added **{name}** to the wishlist." + steam_note),
                                            ephemeral=True)

    async def save_dates(self, interaction: discord.Interaction, wish_id: int, values: DateValues) -> None:
        """Form 2 ("Dates") was sent: beta / early access, release, DLC / seasons."""
        w = await self._get(interaction, wish_id)
        if w is None:
            return
        try:
            milestones = parse_date_fields(values.early, values.release, values.dlc, self.today())
        except DateError as e:
            await interaction.response.send_message(
                f"Some dates need fixing:\n{e}\nPress **Fix it** to change them, nothing is lost.",
                view=FixItView(lambda: DatesModal(self, w.id, w.game_name, values)), ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        steam_note = ""
        game = await self.bot.db.get_game(w.game_key)
        if game is not None:
            milestones, _, _, steam_note = await self._steam_fill(game, milestones, w.platforms, w.links)
        await self.bot.db.update_wish(w.id, milestones=milestones, steam_checked_at=time.time(),
                                      edited_by=interaction.user.id)
        log.info("%s set the dates of %s", interaction.user, w.game_name)
        await self.sync(w.guild_id)
        w = await self.bot.db.get_wish(w.id)
        await interaction.followup.send(
            f"Saved the dates for **{discord.utils.escape_markdown(w.game_name)}**." + steam_note
            + " Will you buy it? Use the buttons below.", view=await self._card(interaction, w), ephemeral=True)

    async def _steam_fill(self, game: Game, milestones: list[Milestone], platforms: list[str],
                          links: list[tuple[str, str]]) -> tuple[list[Milestone], list[str], list[tuple[str, str]], str]:
        """Fill what the member left out from the Steam store: store link, platforms, and the release date if
        none was typed (or it was typed as TBA). Returns the updated values and a note for the member."""
        appid = steam_appid(game.store_url)
        if appid is None:
            return milestones, platforms, links, ""
        if not any(link_name(url) == "Steam" for _, url in links):
            links = [("Steam", game.store_url)] + links
        typed_release = [m for m in milestones if m.kind == "release" and m.source == "typed"]
        if typed_release and all(m.start for m in typed_release) and platforms:
            return milestones, platforms, links, ""
        release = await lookup_steam_release(self.bot.http_session, appid)
        if release is None:
            return milestones, platforms, links, ""
        note = ""
        if not platforms and release.platforms:
            platforms = release.platforms
        if not (typed_release and all(m.start for m in typed_release)):
            steam_ms = self._steam_milestone(release.date, release.coming_soon)
            if steam_ms:
                milestones = [m for m in milestones if not (m.kind == "release" and m.start is None)] + [steam_ms]
                milestones = sort_milestones(milestones)
                note = f"\n-# Release date from Steam: **{steam_ms.text}** (checked again every day)."
        return milestones, platforms, links, note

    def _steam_milestone(self, text: str, coming_soon: bool) -> Milestone | None:
        try:
            start, end, precision = parse_date(text, self.today())
        except DateError:
            return None  # "Coming soon", or something Steam writes that isn't a date
        if not coming_soon and start is None:
            return None
        return Milestone("release", None, start.isoformat() if start else None, end.isoformat() if end else None,
                         precision, source="steam")

    async def _refresh_steam(self) -> None:
        """Steam release dates move: re-check the ones that came from Steam once a day."""
        now = time.time()
        due = [w for w in await self.bot.db.all_wishes()
               if any(m.source == "steam" for m in w.milestones) and now - (w.steam_checked_at or 0) > STEAM_REFRESH]
        changed = set()
        for w in due[:STEAM_PER_LOOP]:
            game = await self.bot.db.get_game(w.game_key)
            appid = steam_appid(game.store_url if game else None)
            await self.bot.db.update_wish(w.id, steam_checked_at=now)
            release = await lookup_steam_release(self.bot.http_session, appid) if appid else None
            if release is None:
                continue
            fresh = self._steam_milestone(release.date, release.coming_soon)
            if fresh is None:
                continue
            old = [m for m in w.milestones if m.source == "steam"]
            if old and (old[0].start, old[0].precision) == (fresh.start, fresh.precision):
                continue
            milestones = sort_milestones([m for m in w.milestones if m.source != "steam"] + [fresh])
            await self.bot.db.update_wish(w.id, milestones=milestones)
            log.info("Steam release date of %s changed to %s", w.game_name, fresh.text)
            changed.add(w.guild_id)
        for gid in changed:
            await self.sync(gid)

    async def _tidy(self) -> None:
        """Games leave the wishlist a while after everything about them is out (keeps the list about the future)."""
        cutoff = self.today() - timedelta(days=KEEP_DAYS_AFTER_OUT)
        changed = set()
        for w in await self.bot.db.all_wishes():
            done = finished_since(w.milestones)
            if done and done < cutoff:
                await self.bot.db.delete_wish(w.id)
                log.info("Removed %s from the wishlist: out since %s", w.game_name, done.isoformat())
                changed.add(w.guild_id)
        for gid in changed:
            await self.sync(gid)

    # ------------------------------------------------------------------ cards and buttons
    async def _card(self, interaction: discord.Interaction, w: WishGame) -> discord.ui.LayoutView:
        people = await self.bot.db.wish_interest(w.id)
        ids = {w.added_by, *(p.user_id for p in people)} | ({w.edited_by} if w.edited_by else set())
        names = await display_names(self.bot, w.guild_id, ids)
        game = await card_game(self.bot, w.game_key)
        return render_wish_card(w, game, people, names, self.today(), self._can_remove(interaction, w))

    async def _get(self, interaction: discord.Interaction, wish_id: int) -> WishGame | None:
        w = await self.bot.db.get_wish(wish_id)
        if w is None or w.guild_id != interaction.guild_id:
            await interaction.response.send_message("That game isn't on the wishlist any more.", ephemeral=True)
            return None
        return w

    async def show_wish(self, interaction: discord.Interaction, wish_id: int) -> None:
        w = await self._get(interaction, wish_id)
        if w:
            await interaction.response.send_message(view=await self._card(interaction, w), ephemeral=True)

    async def show_mine(self, interaction: discord.Interaction) -> None:
        mine = await self.bot.db.user_wishes(interaction.guild_id, interaction.user.id)
        if not mine:
            text = "Your wishlist is empty. Pick a game from the menu and press **🛒 I'll buy it** or **⭐ Interested**."
        else:
            today = self.today()
            mine.sort(key=lambda pair: sort_key(pair[0].milestones, today))
            lines = []
            for w, i in mine:
                what = ("🛒 will buy" + (f" ({discord.utils.escape_markdown(i.part)})" if i.part else "")
                        if i.status == "buy" else "⭐ interested")
                lines.append(f"• **{discord.utils.escape_markdown(w.game_name)}** · {what} · next: "
                             f"{next_text(w.milestones, today)}")
            text = "**Your wishlist**\n" + "\n".join(lines)
        await interaction.response.send_message(text[:2000], ephemeral=True)

    async def handle_button(self, interaction: discord.Interaction, action: str, wish_id: int) -> None:
        w = await self._get(interaction, wish_id)
        if w is None:
            return
        if action == "buy":
            current = next((p for p in await self.bot.db.wish_interest(w.id) if p.user_id == interaction.user.id),
                           None)
            parts = {m.name for m in w.milestones}
            if len(parts) <= 1:
                await self.set_interest(interaction, w.id, "buy", next(iter(parts), None))
                return
            await interaction.response.send_message(
                f"Which part of **{discord.utils.escape_markdown(w.game_name)}** will you buy?",
                view=BuyPartView(self, w, self.today(), current.part if current and current.status == "buy" else None),
                ephemeral=True)
        elif action == "interested":
            await self.set_interest(interaction, w.id, "interested", None)
        elif action == "out":
            await self.set_interest(interaction, w.id, None, None)
        elif action == "edit":
            await interaction.response.send_modal(InfoModal(self, InfoValues.of(w), w.id))
        elif action == "dates":
            await interaction.response.send_modal(DatesModal(self, w.id, w.game_name, DateValues.of(w),
                                                             first_time=not w.milestones))
        elif not self._can_remove(interaction, w):
            await interaction.response.send_message("Only whoever added this game and admins can remove it. "
                                                    "Everyone can **Edit** it.", ephemeral=True)
        elif action == "remove":
            await interaction.response.send_message(
                f"Remove **{discord.utils.escape_markdown(w.game_name)}** from the wishlist, with everyone's "
                "sign-ups?", view=RemoveView(self, w.id), ephemeral=True)

    async def set_interest(self, interaction: discord.Interaction, wish_id: int, status: str | None,
                           part: str | None, edit: bool = False) -> None:
        w = await self._get(interaction, wish_id)
        if w is None:
            return
        await self.bot.db.set_wish_interest(w.id, interaction.user.id, status, part)
        name = discord.utils.escape_markdown(w.game_name)
        if status == "buy":
            text = f"🛒 You'll buy **{name}**" + (f" ({discord.utils.escape_markdown(part)})" if part else "") + "."
        elif status == "interested":
            text = f"⭐ You're interested in **{name}**."
        else:
            text = f"Okay, **{name}** isn't for you. You're off its list."
        if edit:
            await interaction.response.edit_message(content=text, view=None)
        else:
            await interaction.response.send_message(text, ephemeral=True)
        await self.sync(w.guild_id)

    async def remove_wish(self, interaction: discord.Interaction, wish_id: int) -> None:
        w = await self._get(interaction, wish_id)
        if w is None:
            return
        if not self._can_remove(interaction, w):
            await interaction.response.send_message("Only whoever added this game and admins can remove it.",
                                                    ephemeral=True)
            return
        await self.bot.db.delete_wish(w.id)
        log.info("%s removed %s from the wishlist", interaction.user, w.game_name)
        await interaction.response.edit_message(
            content=f"Removed **{discord.utils.escape_markdown(w.game_name)}** from the wishlist.", view=None)
        await self.sync(w.guild_id)

    # ------------------------------------------------------------------ background + settings
    @tasks.loop(seconds=LOOP_SECONDS)
    async def loop(self) -> None:
        try:
            await self._refresh_steam()
            await self._tidy()
            for gid, _ in await self.bot.db.guilds_with("wishlist_channel_id"):
                await self.sync(gid)  # cheap: only edits when something changed (e.g. a new month)
        except Exception:
            log.exception("Wishlist loop failed")

    @loop.before_loop
    async def _before_loop(self) -> None:
        await self.bot.wait_until_ready()

    async def configure_channel(self, interaction: discord.Interaction, channel: Any) -> None:
        await interaction.response.defer(ephemeral=True)
        gid = interaction.guild_id
        target, error = await check_channel(self.bot, self.bot.get_guild(gid), channel.id, CALENDAR_PERMISSIONS)
        if error:
            await interaction.followup.send(error, ephemeral=True)
            return
        old_channel = await self.bot.db.get_setting(gid, "wishlist_channel_id")
        old_message = await self.bot.db.get_setting(gid, "wishlist_message_id")
        if old_channel and old_message:
            old = await get_text_channel(self.bot, old_channel)
            if old is not None:
                try:
                    await old.get_partial_message(old_message).delete()
                except discord.HTTPException:
                    pass
        await self.bot.db.set_setting(gid, "wishlist_channel_id", target.id)
        await self.bot.db.set_setting(gid, "wishlist_message_id", None)
        await self.bot.db.set_setting(gid, "wishlist_hash", None)
        await self.sync(gid)
        await interaction.followup.send(
            f"The game wishlist now lives in {target.mention}. Members add games with the **Add a game** button "
            "there. Tip: let only the bot post in that channel so the timeline stays on screen.", ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(Wishlist(bot))
