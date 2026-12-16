"""Builds and maintains the "now playing" board: one message per game in the board channel."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections import OrderedDict

import aiohttp
import discord

from .db import Database, Game, Session
from .games import DiscordCatalog, GameInfo, clean_name, game_key, lookup_discord_app, lookup_steam

log = logging.getLogger(__name__)

EMPTY_KEY = "__empty__"
COLOR_PLAYING = discord.Colour(0xB71C1C)  # Redemption red
COLOR_LFG = discord.Colour(0xF39C12)      # orange when someone is looking for players
RETRY_LOOKUP_AFTER = 24 * 3600            # retry games without an icon once a day
MAX_DESCRIPTION = 4000


def group_sessions(sessions: list[Session]) -> "OrderedDict[str, list[Session]]":
    """Group by game, games with the most players first, then the longest-running."""
    groups: dict[str, list[Session]] = {}
    for s in sessions:
        groups.setdefault(s.game_key, []).append(s)
    ordered = sorted(groups.items(), key=lambda kv: (-len(kv[1]), min(s.started_at for s in kv[1])))
    return OrderedDict(ordered)


def player_line(s: Session, display_name: str | None = None) -> str:
    # Plain names instead of <@id> mentions: Discord only resolves a mention inside an embed if the viewer's app
    # happens to have that member loaded, otherwise people see raw IDs.
    who = f"**{discord.utils.escape_markdown(display_name)}**" if display_name else f"<@{s.user_id}>"
    parts = [who]
    if s.lfg:
        parts.append("🔎 **looking for players**")
    if s.note:
        parts.append(f"„{s.note}“" if not s.note.startswith(("\"", "„")) else s.note)
    parts.append(f"since <t:{int(s.started_at)}:R>")
    if s.source == "auto":
        parts.append("*(auto)*")
    return " · ".join(parts)


def render_game(game: Game | None, players: list[Session],
                names: dict[int, str] | None = None) -> discord.Embed:
    name = game.display_name if game else players[0].game_name
    lfg_count = sum(1 for p in players if p.lfg)
    # Members who are looking for players go on top so they're easy to spot.
    players = sorted(players, key=lambda p: (not p.lfg, p.started_at))
    lines: list[str] = []
    length = 0
    for i, p in enumerate(players):
        line = player_line(p, (names or {}).get(p.user_id))
        if length + len(line) + 1 > MAX_DESCRIPTION:
            lines.append(f"… and {len(players) - i} more")
            break
        lines.append(line)
        length += len(line) + 1
    embed = discord.Embed(
        title=f"🎮 {name}",
        url=game.store_url if game and game.store_url else None,
        description="\n".join(lines),
        colour=COLOR_LFG if lfg_count else COLOR_PLAYING,
    )
    if game and game.icon_url:
        embed.set_thumbnail(url=game.icon_url)
    footer = f"{len(players)} playing"
    if lfg_count:
        footer += f" · {lfg_count} looking for players"
    embed.set_footer(text=footer + " · join in with /playing")
    return embed


def render_empty() -> discord.Embed:
    return discord.Embed(
        title="Nobody is playing right now",
        description="Use `/playing` to tell everyone what you're playing, "
                    "and set `looking_for_players` if you want company.",
        colour=COLOR_PLAYING,
    )


def embed_hash(embed: discord.Embed) -> str:
    return hashlib.sha1(json.dumps(embed.to_dict(), sort_keys=True).encode()).hexdigest()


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
                      application_id: int | None = None) -> Game:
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
            needs_lookup = game is None or (
                not game.icon_locked and not game.icon_url and now - (game.looked_up_at or 0) > RETRY_LOOKUP_AFTER
            )
            if needs_lookup:
                discord_info, steam_info = await self._lookup(name, application_id)
                # Only adopt a canonical spelling that still means the same game.
                canonical = next((i.name for i in (discord_info, steam_info) if i and game_key(i.name) == key), None)
                game = Game(
                    game_key=key,
                    display_name=canonical or (game.display_name if game else name),
                    icon_url=(discord_info and discord_info.icon_url) or (steam_info and steam_info.icon_url)
                             or (game.icon_url if game else None),
                    store_url=(steam_info and steam_info.store_url) or (game.store_url if game else None),
                    icon_locked=False,
                    looked_up_at=now,
                )
            if not game.icon_url and fallback_icon:
                game.icon_url = fallback_icon
            await self.db.save_game(game)
            return game


class BoardManager:
    """Keeps each guild's board channel in sync. Changes are batched and applied every few seconds."""

    def __init__(self, client: discord.Client, db: Database, refresh_seconds: int):
        self.client = client
        self.db = db
        self.refresh_seconds = refresh_seconds
        self._dirty: set[int] = set()
        self._task: asyncio.Task | None = None
        self._sync_lock = asyncio.Lock()

    def mark_dirty(self, guild_id: int) -> None:
        self._dirty.add(guild_id)

    def start(self) -> None:
        if not self._task:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def _loop(self) -> None:
        await self.client.wait_until_ready()
        while True:
            try:
                for gid in await self.db.expire_sessions():
                    self.mark_dirty(gid)
                dirty, self._dirty = self._dirty, set()
                for gid in dirty:
                    await self.sync(gid)
            except asyncio.CancelledError:
                raise
            except Exception:  # never let one bad sync kill the loop
                log.exception("Board refresh failed")
            await asyncio.sleep(self.refresh_seconds)

    async def sync(self, guild_id: int) -> str:
        """Bring the board up to date. Returns "ok", "no_channel" or "channel_missing"."""
        async with self._sync_lock:
            return await self._sync(guild_id)

    async def _sync(self, guild_id: int) -> str:
        channel_id = await self.db.get_board_channel(guild_id)
        if not channel_id:
            return "no_channel"
        channel = await get_text_channel(self.client, channel_id)
        if channel is None:
            log.warning("Board channel %s for guild %s not found or not visible to the bot", channel_id, guild_id)
            return "channel_missing"

        sessions = await self.db.guild_sessions(guild_id)
        groups = group_sessions(sessions)
        names = await self._display_names(guild_id, {s.user_id for s in sessions})
        wanted: "OrderedDict[str, discord.Embed]" = OrderedDict()
        for key, players in groups.items():
            wanted[key] = render_game(await self.db.get_game(key), players, names)
        if not wanted:
            wanted[EMPTY_KEY] = render_empty()

        existing = await self.db.board_messages(guild_id)

        # Remove games nobody plays any more.
        for key, (message_id, _) in existing.items():
            if key not in wanted:
                await self._delete(channel, message_id)
                await self.db.delete_board_message(guild_id, key)

        for key, embed in wanted.items():
            digest = embed_hash(embed)
            if key in existing:
                message_id, old_digest = existing[key]
                if old_digest == digest:
                    continue
                try:
                    await channel.get_partial_message(message_id).edit(content=None, embed=embed)
                    await self.db.set_board_message(guild_id, key, message_id, digest)
                    continue
                except discord.NotFound:
                    pass  # someone deleted it; post a new one below
            msg = await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            await self.db.set_board_message(guild_id, key, msg.id, digest)
        return "ok"

    async def _display_names(self, guild_id: int, user_ids: set[int]) -> dict[int, str]:
        guild = self.client.get_guild(guild_id)
        names: dict[int, str] = {}
        for uid in user_ids:
            member = guild.get_member(uid) if guild else None
            if member is None and guild is not None:
                try:
                    member = await guild.fetch_member(uid)
                except discord.HTTPException:
                    member = None
            if member is not None:
                names[uid] = member.display_name
        return names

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
