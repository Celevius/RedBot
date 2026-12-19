"""Builds and maintains the "now playing" board: one message per game in the board channel."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import time
from collections import OrderedDict
from dataclasses import replace

import aiohttp
import discord

from .server_cards import server_status_line
from .cards import card_hash, render_also_played, render_card, render_empty, render_footer, render_spare
from .db import Database, Game, RecentPlay, Session
from .health import Health
from .banner_image import Banners, file_name as banner_file_name, with_badge
from . import nice
from .prices import SteamPrices, compare, price_line, sale_badge, store_count
from .images import ImageCheck
from .games import DiscordCatalog, GameInfo, clean_name, game_key, lookup_discord_app, lookup_steam

log = logging.getLogger(__name__)

EMPTY_KEY = "__empty__"
MAX_CARDS = 10                            # top 10 big cards; the rest go onto one "Also played" card
BOARD_SLOTS = MAX_CARDS + 2   # "Also played" on top + top 10 + "Add a game" at the bottom
FULL_REFRESH_EVERY = 3600
# Player names are clickable mentions. A new card is posted without any mentions allowed, so nobody gets pinged,
# and then edited with user mentions allowed: Discord doesn't notify on edits, but it does then send the mentioned
# users along with the message, so everyone's app can show the name (instead of a raw ID) and open the profile.
NO_PING = discord.AllowedMentions.none()
RESOLVE_MENTIONS = discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=False)                 # re-check all boards hourly, so games older than the window drop off
RETRY_LOOKUP_AFTER = 24 * 3600            # retry games without an icon once a day


def group_sessions(sessions: list[Session]) -> "OrderedDict[str, list[Session]]":
    """Group by game, games with the most players first, then the longest-running."""
    groups: dict[str, list[Session]] = {}
    for s in sessions:
        groups.setdefault(s.game_key, []).append(s)
    ordered = sorted(groups.items(), key=lambda kv: (-len(kv[1]), min(s.started_at for s in kv[1])))
    return OrderedDict(ordered)


class BoardGame:
    """Everything one card shows: who plays the game now and who played it in the last days."""

    def __init__(self, key: str) -> None:
        self.key = key
        self.live: list[Session] = []
        self.recent: list[RecentPlay] = []

    @property
    def name(self) -> str:
        return (self.live or self.recent)[0].game_name

    @property
    def last_activity(self) -> float:
        return max([time.time()] if self.live else [r.last_played for r in self.recent])


def board_games(sessions: list[Session], recent: list[RecentPlay]) -> list[BoardGame]:
    """Most played first: most players in the board's time window (playing now + last played), then most players
    right now, then the most recent activity."""
    games: dict[str, BoardGame] = {}
    for s in sessions:
        games.setdefault(s.game_key, BoardGame(s.game_key)).live.append(s)
    for r in recent:
        games.setdefault(r.game_key, BoardGame(r.game_key)).recent.append(r)
    return sorted(games.values(), key=lambda g: (
        -(len(g.live) + len(g.recent)), -sum(1 for s in g.live if s.source == "auto"), -len(g.live),
        -g.last_activity,
        min((s.started_at for s in g.live), default=0)))


def card_picture(game: Game | None) -> str | None:
    """The art a card's picture is drawn from: a picture an admin set (/redbot board game-icon) wins, then the wide
    artwork, then the icon."""
    if game is None:
        return None
    return game.wide_picture or game.icon_url


async def get_text_channel(client: discord.Client, channel_id: int) -> discord.TextChannel | None:
    """Channel from the cache, or from the API if it isn't cached. None if it's gone or the bot can't see it."""
    channel = client.get_channel(channel_id)
    if channel is None:
        try:
            channel = await client.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden):
            return None
    return channel if isinstance(channel, discord.TextChannel) else None


class GameResolver:
    """Turns a typed or detected game name into a Game with a canonical name and icon.

    Icon priority: admin override > Discord's game list > Steam > artwork from the member's activity.
    """

    def __init__(self, db: Database, http: aiohttp.ClientSession, catalog: DiscordCatalog | None = None):
        self.db = db
        self.http = http
        self.catalog = catalog or DiscordCatalog()
        self.images = ImageCheck(http)
        self._locks: dict[str, asyncio.Lock] = {}

    async def _lookup(self, name: str, application_id: int | None) -> tuple[GameInfo | None, GameInfo | None]:
        discord_info = None
        if application_id:
            discord_info = await lookup_discord_app(self.http, application_id)
        if discord_info is None:
            discord_info = self.catalog.find(name)
        steam_info = await lookup_steam(self.http, name)
        return discord_info, steam_info

    async def resolve(self, raw_name: str, fallback_icon: str | None = None,
                      application_id: int | None = None, refresh: bool = False) -> Game:
        name = clean_name(raw_name)
        # Aliases ("LoL", "CS2") map to Discord's official name, so typed and detected entries group together.
        await self.catalog.ensure_loaded(self.http)
        known = self.catalog.find(name)
        if known:
            name = known.name
        key = game_key(name)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            game = await self.db.get_game(key)
            now = time.time()
            stale = game is not None and now - (game.looked_up_at or 0) > RETRY_LOOKUP_AFTER
            needs_lookup = refresh or game is None or (stale and (not game.banner_url or (not game.icon_url and not game.icon_locked)))
            if needs_lookup:
                discord_info, steam_info = await self._lookup(name, application_id)
                # Only adopt a canonical spelling that still means the same game.
                canonical = next((i.name for i in (discord_info, steam_info) if i and game_key(i.name) == key), None)
                locked = bool(game and game.icon_locked)
                link_locked = bool(game and game.link_locked)
                first_ok = self.images.first_ok
                game = Game(
                    game_key=key,
                    display_name=canonical or (game.display_name if game else name),
                    icon_url=(game.icon_url if locked else None)
                             or await first_ok(discord_info and discord_info.icon_url,
                                               steam_info and steam_info.icon_url, game.icon_url if game else None),
                    store_url=game.store_url if link_locked else
                    (steam_info and steam_info.store_url) or (game.store_url if game else None),
                    icon_locked=locked,
                    link_locked=link_locked,
                    looked_up_at=now,
                    # Steam's header art is the best wide picture; Discord's cover art is the fallback.
                    # Only links that really load: a broken one shows as a big empty box on the card.
                    banner_url=await first_ok(steam_info and steam_info.banner_url,
                                              discord_info and discord_info.banner_url,
                                              game.banner_url if game else None),
                )
            if not game.icon_url and fallback_icon:
                game.icon_url = fallback_icon
            await self.db.save_game(game)
            return game

    async def card_game(self, game_key: str) -> Game | None:
        """The saved game for a card, with pictures that really load. Use this, not db.get_game, for anything shown.

        A picture that stopped loading (or never did, like Steam's old header link for newer games) is replaced by
        the next source that works, or left out, so a card never shows a big empty image box. The repair is saved.
        """
        game = await self.db.get_game(game_key)
        if game is None:
            return None
        banner_ok = not game.banner_url or await self.images.ok(game.banner_url)
        icon_ok = not game.icon_url or await self.images.ok(game.icon_url)
        if banner_ok and icon_ok:
            return game
        async with self._locks.setdefault(game_key, asyncio.Lock()):
            discord_info, steam_info = await self._lookup(game.display_name, None)
            fixed = replace(game, looked_up_at=time.time())
            if not banner_ok:
                fixed.banner_url = await self.images.first_ok(steam_info and steam_info.banner_url,
                                                              discord_info and discord_info.banner_url)
            if not icon_ok:
                fixed.icon_url = await self.images.first_ok(discord_info and discord_info.icon_url,
                                                            steam_info and steam_info.icon_url)
            if fixed.icon_locked and not icon_ok:
                # An admin's own icon is kept in the database (they may fix the link); only this card skips it.
                await self.db.save_game(replace(fixed, icon_url=game.icon_url))
            else:
                await self.db.save_game(fixed)
            log.info("Game %s: replaced pictures that don't load (banner %s, icon %s)", game_key,
                     fixed.banner_url if not banner_ok else "ok", fixed.icon_url if not icon_ok else "ok")
            return fixed


async def card_game(bot, game_key: str) -> Game | None:
    """Public helper for every card (board, servers, events, wishlist): the game with pictures that really load."""
    resolver = getattr(bot, "resolver", None)
    if isinstance(resolver, GameResolver):
        return await resolver.card_game(game_key)
    return await bot.db.get_game(game_key)


class BoardManager:
    """Keeps each guild's board channel in sync. Changes are batched and applied every few seconds."""

    def __init__(self, client: discord.Client, db: Database, refresh_seconds: int, health: Health | None = None):
        self.client = client
        self.health = health
        self.db = db
        self.refresh_seconds = refresh_seconds
        self._dirty: set[int] = set()
        self._task: asyncio.Task | None = None
        self._sync_lock = asyncio.Lock()
        self._last_full_refresh = 0.0
        self._banners: Banners | None = None
        self.prices = SteamPrices(db, client)

    def _banner_maker(self) -> Banners:
        if self._banners is None:  # the web session exists only once the bot has started
            self._banners = Banners(getattr(self.client, "http_session", None))
        return self._banners

    def mark_dirty(self, guild_id: int) -> None:
        self._dirty.add(guild_id)

    async def _card_game(self, key: str) -> Game | None:
        resolver = getattr(self.client, "resolver", None)
        if isinstance(resolver, GameResolver):
            return await resolver.card_game(key)
        return await self.db.get_game(key)

    def start(self) -> None:
        if not self._task:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def _loop(self) -> None:
        await self.client.wait_until_ready()
        while True:
            await self.run_once()
            await asyncio.sleep(self.refresh_seconds)

    async def run_once(self) -> None:
        """One round of the refresh loop. Failed servers stay dirty, so they are tried again next round."""
        try:
            for gid in await self.db.expire_sessions():
                self.mark_dirty(gid)
            if time.time() - self._last_full_refresh > FULL_REFRESH_EVERY:
                self._last_full_refresh = time.time()
                for gid, _ in await self.db.board_guilds():
                    self.mark_dirty(gid)  # unchanged cards aren't touched (content hash)
            dirty, self._dirty = self._dirty, set()
            for gid in dirty:
                try:
                    status = await self.sync(gid)
                except asyncio.CancelledError:
                    raise
                except Exception:  # never let one bad server kill the loop
                    log.exception("Board refresh failed for guild %s", gid)
                    status = "error"
                if status in ("error", "channel_missing"):
                    self.mark_dirty(gid)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Board refresh failed")
        if self.health:
            try:
                await self.health.tick(getattr(self.client, "http_session", None))
            except Exception:
                log.exception("Health report failed")

    async def sync(self, guild_id: int) -> str:
        """Bring the board up to date. Returns "ok", "no_channel" or "channel_missing"."""
        async with self._sync_lock:
            try:
                status = await self._sync(guild_id)
            except Exception as exc:
                self._report(guild_id, "error", exc)
                raise
        await self._report_async(guild_id, status)
        return status

    def _report(self, guild_id: int, status: str, exc: BaseException | None = None) -> None:
        if not self.health:
            return
        if status == "error":
            text = f"{type(exc).__name__}: {exc}"[:300]
            if isinstance(exc, discord.Forbidden):
                text = ("the bot lacks permissions in the board channel (it needs View Channel, Send Messages, "
                        f"Embed Links and Read Message History). {text}")
            self.health.board_problem(guild_id, f"refreshing the board fails: {text}")
        elif status == "no_channel":
            self.health.board_problem(guild_id, "no board channel is set (any more), so nothing is shown. "
                                                "Run `/redbot board channel`.", immediate=True)
        elif status == "channel_missing":
            self.health.board_problem(guild_id, "the board channel was deleted or the bot can't see it any more. "
                                                "Run `/redbot board channel` again.")

    async def _report_async(self, guild_id: int, status: str) -> None:
        if not self.health:
            return
        if status == "ok":
            await self.health.resolved(guild_id, self.health.board_ok(guild_id))
        else:
            self._report(guild_id, status)

    async def _sync(self, guild_id: int) -> str:
        channel_id = await self.db.get_board_channel(guild_id)
        if not channel_id:
            return "no_channel"
        channel = await get_text_channel(self.client, channel_id)
        if channel is None:
            log.warning("Board channel %s for guild %s not found or not visible to the bot", channel_id, guild_id)
            return "channel_missing"

        sessions = await self.db.guild_sessions(guild_id)
        days = await self.db.retention_days(guild_id)
        recent = await self.db.recent_plays(guild_id, time.time() - days * 86400) if days else []
        recent = self._still_members(guild_id, recent)
        games = board_games(sessions, recent)
        shown, more = games[:MAX_CARDS], games[MAX_CARDS:]
        me = getattr(channel.guild, "me", None)
        attach = me is None or not isinstance(me, discord.Member) or channel.permissions_for(me).attach_files
        wanted: "OrderedDict[str, tuple[discord.ui.LayoutView, discord.File | None]]" = OrderedDict()
        cards = [(g, await self._card_game(g.key)) for g in shown]
        # Prices (Dominik 2026-12-19, design A): the price line is always shown, the badge only during a sale.
        # A few games' prices are refreshed per round, so the board never waits long for the stores.
        await self.prices.refresh_due([game for _, game in cards])
        nice_on = await nice.enabled(self.db, guild_id)
        for g, game in cards:
            name = file = None
            prices = await self.prices.cached(g.key) if game else {}
            badge = sale_badge(prices)
            if attach:
                # Same-size picture for every card, so all cards are equally wide (Dominik, design B).
                title = game.display_name if game else g.name
                name, png = await self._banner_maker().get(card_picture(game), title)
                if badge:
                    png = await asyncio.to_thread(with_badge, png, badge)
                    name = banner_file_name(png)
                file = (name, png)
            wanted[g.key] = (render_card(game, g.live, g.recent, banner=name,
                                         server_line=server_status_line(self.client, guild_id, g.key),
                                         price=price_line(prices, nice_on),
                                         prices_count=store_count(prices) if compare(prices) else 0), file)
        if not wanted:
            wanted[EMPTY_KEY] = (render_empty(days), None)
        top = render_also_played([(g.key, g.name, len(g.live) + len(g.recent),
                                   None if g.live else g.last_activity) for g in more]) if more else render_spare()

        # The board is a fixed set of BOARD_SLOTS messages, oldest at the top: "Also played" (games past the top 10,
        # each with a Join button), spare messages ("·"), the top 10 cards, and "Add a game". Each refresh edits them
        # in place; new messages are only posted (silently) when the board is set up or someone deleted one, so a
        # game starting never notifies anyone. Discord opens a channel at the bottom, so the most played game sits
        # at the bottom, right above "Add a game"; less played games go up.
        cards = list(wanted.values())[::-1]
        cards = [(top, None)] + [(render_spare(), None)] * (BOARD_SLOTS - len(cards) - 2) + cards + \
            [(render_footer(), None)]
        existing = await self.db.board_messages(guild_id)
        slots = sorted((message_id, digest, key) for key, (message_id, digest) in existing.items())
        for message_id, _, key in slots[BOARD_SLOTS:]:  # e.g. one card per game from before 0.7
            await self._delete(channel, message_id)  # deleting doesn't notify anyone
            await self.db.delete_board_message(guild_id, key)
        slots = slots[:BOARD_SLOTS]

        posted_any = False
        def files(picture: tuple[str, bytes] | None) -> list[discord.File]:
            return [discord.File(io.BytesIO(picture[1]), filename=picture[0])] if picture else []

        for i, (view, picture) in enumerate(cards):
            digest = card_hash(view)
            if i < len(slots):
                message_id, old_digest, key = slots[i]
                if old_digest == digest:
                    continue
                if old_digest and old_digest.startswith("v2:"):
                    try:
                        await channel.get_partial_message(message_id).edit(
                            view=view, attachments=files(picture), allowed_mentions=RESOLVE_MENTIONS)
                        await self.db.set_board_message(guild_id, key, message_id, digest)
                        continue
                    except discord.NotFound:
                        pass  # someone deleted it; post a new one below
                else:
                    # Old embed-style card: Discord can't turn it into the new layout, so replace it.
                    await self._delete(channel, message_id)
                await self.db.delete_board_message(guild_id, key)
                posted_any = True  # a slot went missing: positions shift, the next round re-sorts everything
            msg = await channel.send(view=view, files=files(picture), allowed_mentions=NO_PING, silent=True)
            await self.db.set_board_message(guild_id, f"slot:{msg.id}", msg.id, digest)
            if "<@" in json.dumps(view.to_components()):
                try:
                    await msg.edit(view=view, attachments=files(picture), allowed_mentions=RESOLVE_MENTIONS)
                except discord.HTTPException:
                    log.warning("Could not add clickable names to board card %s", msg.id)
        if posted_any:
            self.mark_dirty(guild_id)
        return "ok"

    def _still_members(self, guild_id: int, recent: list[RecentPlay]) -> list[RecentPlay]:
        """Drop "last played" entries of people who left the server (only when the member list is complete)."""
        guild = self.client.get_guild(guild_id)
        if not isinstance(guild, discord.Guild) or not guild.chunked:
            return recent
        return [r for r in recent if guild.get_member(r.user_id) is not None]

    async def reset(self, guild_id: int, old_channel_id: int | None) -> None:
        """Forget (and try to delete) old board messages, e.g. when the board channel changes."""
        async with self._sync_lock:
            existing = await self.db.board_messages(guild_id)
            channel = await get_text_channel(self.client, old_channel_id) if old_channel_id else None
            if channel is not None:
                for message_id, _ in existing.values():
                    await self._delete(channel, message_id)
            await self.db.clear_board_messages(guild_id)

    @staticmethod
    async def _delete(channel: discord.TextChannel, message_id: int) -> None:
        try:
            await channel.get_partial_message(message_id).delete()
        except (discord.NotFound, discord.Forbidden):
            pass
