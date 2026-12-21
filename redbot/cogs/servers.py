"""Game servers that members host: online status, player count and login details (/redbot servers).

Every SERVER_CHECK_SECONDS the bot asks each server whether it is up (gameserver.py), keeps the answer in memory and
updates the cards in the servers channel. Other features show the status through server_cards.server_status_line()
(session cards, the session calendar, the board) and never touch this cog's internals.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

import discord
from discord.ext import commands, tasks

from .. import nice
from ..board import NO_PING, get_text_channel, card_game
from ..db import GameServer
from ..gameserver import DEFAULT_TIMEOUT, HOST_ALIAS, parse_address, PRIVATE_NOT_ALLOWED, ServerStatus, describe, explain, is_public, probe, resolve_address
from ..server_cards import (ManageView, PickServer, ServerModal, render_server_card, render_servers_header,
                            view_hash)
from ..vault import Vault, load_key
from .playing import NOT_IN_SERVER

log = logging.getLogger(__name__)

OFFLINE_AFTER_FAILURES = 2   # one lost UDP packet must not flip a server to offline
MAX_PARALLEL_CHECKS = 10
SERVER_PERMISSIONS = (("View Channel", "view_channel"), ("Send Messages", "send_messages"),
                      ("Embed Links", "embed_links"), ("Read Message History", "read_message_history"))


@dataclass
class ServerState:
    status: ServerStatus | None = None   # what is shown (offline only after OFFLINE_AFTER_FAILURES)
    since: float | None = None           # when it went online/offline (while the bot runs)
    failures: int = 0
    method: str | None = None            # what answered last time, tried first next time


class Servers(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot
        self.states: dict[int, ServerState] = {}
        self.vault = Vault(load_key(bot.config.server_secret_key, bot.config.database_path))
        self._locks: dict[int, asyncio.Lock] = {}
        self._warned: set[tuple[int, str]] = set()
        self._index: dict[int, tuple[int, str]] = {}  # server id -> (Discord server, game)
        self.loop.change_interval(seconds=bot.config.server_check_seconds)

    async def cog_load(self) -> None:
        self.loop.start()

    async def cog_unload(self) -> None:
        self.loop.cancel()

    # ------------------------------------------------------------------ status (public)
    def game_status(self, guild_id: int, game_key: str) -> ServerStatus | None:
        """Best known status of this game's servers in a Discord server: online wins over offline."""
        found = [state.status for server_id, state in self.states.items()
                 if state.status is not None and self._index.get(server_id) == (guild_id, game_key)]
        if not found:
            return None
        return max(found, key=lambda s: (s.online, s.players or 0))

    # ------------------------------------------------------------------ checking
    async def check_all(self) -> None:
        servers = await self.bot.db.all_servers()
        self._index = {s.id: (s.guild_id, s.game_key) for s in servers}
        for gone in set(self.states) - set(self._index):
            del self.states[gone]
        limit = asyncio.Semaphore(MAX_PARALLEL_CHECKS)

        async def one(server: GameServer) -> tuple[GameServer, bool]:
            async with limit:
                return server, await self.check(server)

        results = await asyncio.gather(*(one(s) for s in servers))
        flipped_guilds = {server.guild_id for server, flipped in results if flipped}
        for gid in {s.guild_id for s in servers} | flipped_guilds:
            await self.sync_channel(gid)
        for gid in flipped_guilds:
            await self._notify_other_features(gid)

    async def check(self, server: GameServer) -> bool:
        """Check one server and remember the result. True if it went online/offline (or got its first status)."""
        state = self.states.setdefault(server.id, ServerState())
        result = await probe(server.check_kind, server.check_address, server.check_port,
                             DEFAULT_TIMEOUT, last_method=state.method, allow_private=server.allow_private)
        changed = self._apply(server, state, result)
        if changed:
            await self._save_status(server, state)
        await self._note_players(server, result)
        return changed

    async def _note_players(self, server: GameServer, result: ServerStatus) -> None:
        """Remember the last check that found players on the server, for "Last players" on its card."""
        if result.online and (result.players or 0) > 0:
            await self.bot.db.update_server(server.id, players_seen_at=result.checked_at)
            server.players_seen_at = result.checked_at

    async def _save_status(self, server: GameServer, state: ServerState) -> None:
        """Kept in the database, so "online since" survives restarts (the bot restarts with every update)."""
        await self.bot.db.update_server(server.id, last_online=int(state.status.online), status_since=state.since)
        server.last_online, server.status_since = state.status.online, state.since

    def _apply(self, server: GameServer, state: ServerState, result: ServerStatus) -> bool:
        was_online = state.status.online if state.status else None
        if result.online:
            state.failures = 0
            state.method = result.method
            state.status = result
        else:
            state.failures += 1
            if was_online and state.failures < OFFLINE_AFTER_FAILURES:
                return False  # keep showing "online" until it fails again
            state.status = result
        if was_online != state.status.online:
            if was_online is None and server.last_online == state.status.online and server.status_since:
                state.since = server.status_since  # first check after a restart: same as before, keep the time
            else:
                state.since = result.checked_at
            target = f"{server.check_address}:{server.check_port} = {result.address or '?'}"
            if was_online is not None:
                log.info("Game server %s (%s, %s) is now %s%s", server.id, server.game_name, target,
                         "online" if result.online else "offline",
                         "" if result.online else f": {result.error}")
            elif not result.online:
                log.info("Game server %s (%s, %s) is offline: %s", server.id, server.game_name, target,
                         result.error)
            hint = explain(result, server.check_address, server.check_port)
            if hint:
                log.info("Game server %s: %s", server.id, hint)
            return True
        return False

    async def _notify_other_features(self, guild_id: int) -> None:
        """Through their public functions only: the board and the calendar redraw with the new status."""
        board = getattr(self.bot, "board", None)
        if board is not None:
            board.mark_dirty(guild_id)
        sessions = self.bot.get_cog("Sessions")
        if sessions is not None:
            await sessions.sync_calendar(guild_id)

    @tasks.loop(seconds=60)
    async def loop(self) -> None:
        try:
            await self.check_all()
        except Exception:
            log.exception("Game server check failed")

    @loop.before_loop
    async def _before_loop(self) -> None:
        await self.bot.wait_until_ready()

    # ------------------------------------------------------------------ the servers channel
    async def sync_channel(self, guild_id: int) -> None:
        """Header + one card per server, edited in place (edits never notify). Never raises."""
        lock = self._locks.setdefault(guild_id, asyncio.Lock())
        async with lock:
            try:
                await self._sync_channel(guild_id)
            except discord.HTTPException as e:
                self._warn_once(guild_id, f"http:{e.status}", "Could not update the servers channel in %s: %s",
                                guild_id, e)

    def _warn_once(self, guild_id: int, key: str, msg: str, *args) -> None:
        if (guild_id, key) not in self._warned:
            self._warned.add((guild_id, key))
            log.warning(msg, *args)

    async def _post_or_edit(self, channel, message_id: int | None, view) -> int:
        if message_id:
            try:
                await channel.get_partial_message(message_id).edit(view=view, allowed_mentions=NO_PING)
                return message_id
            except discord.NotFound:
                pass
        # Not silent (Dominik 2026-12-21): members get a notification when the cards are first posted (or a deleted
        # one is posted again). Later changes are edits, which never notify.
        msg = await channel.send(view=view, allowed_mentions=NO_PING, silent=False)
        return msg.id

    async def _sync_channel(self, guild_id: int) -> None:
        db = self.bot.db
        channel_id = await db.get_setting(guild_id, "servers_channel_id")
        if not channel_id:
            return
        channel = await get_text_channel(self.bot, channel_id)
        if channel is None:
            self._warn_once(guild_id, "channel", "Servers channel %s in %s is gone or hidden from me",
                            channel_id, guild_id)
            return
        servers = await db.guild_servers(guild_id)
        header = render_servers_header(len(servers), await db.get_setting(guild_id, "server_host_role_id"))
        header_id = await db.get_setting(guild_id, "servers_message_id")
        new_id = await self._post_or_edit(channel, header_id, header)
        if new_id != header_id:
            await db.set_setting(guild_id, "servers_message_id", new_id)
        views = {}
        eggs = await nice.enabled(db, guild_id)
        for server in servers:
            state = self.states.get(server.id)
            views[server.id] = render_server_card(server, await card_game(self.bot, server.game_key),
                                                  state.status if state else None, state.since if state else None,
                                                  nice=eggs)
        # A new server gets a message at the end first, so there is one message (slot) per server.
        for server in servers:
            if not server.message_id:
                server.message_id = await self._post_or_edit(channel, None, views[server.id])
                server.content_hash = view_hash(views[server.id])
                await db.update_server(server.id, message_id=server.message_id, content_hash=server.content_hash)
        # Then the cards are moved into order by editing the messages in place: no new posts, no pings.
        slots = sorted(s.message_id for s in servers)
        for slot, server in zip(slots, self.display_order(servers)):
            digest = view_hash(views[server.id])
            if server.message_id == slot and digest == server.content_hash:
                continue
            message_id = await self._post_or_edit(channel, slot, views[server.id])
            await db.update_server(server.id, message_id=message_id, content_hash=digest)

    def display_order(self, servers: list[GameServer]) -> list[GameServer]:
        """Top to bottom (Dominik): never played first, then by when players were last on it, and the servers with
        players right now at the bottom (in a fixed order among themselves, so the cards don't swap every check)."""
        def key(server: GameServer):
            state = self.states.get(server.id)
            status = state.status if state else None
            playing_now = bool(status and status.online and (status.players or 0) > 0)
            if playing_now:
                return (2, 0.0, server.id)
            if server.players_seen_at:
                return (1, server.players_seen_at, server.id)
            return (0, 0.0, server.id)
        return sorted(servers, key=key)

    async def _delete_message(self, guild_id: int, message_id: int | None) -> None:
        channel_id = await self.bot.db.get_setting(guild_id, "servers_channel_id")
        channel = await get_text_channel(self.bot, channel_id) if channel_id and message_id else None
        if channel is not None:
            try:
                await channel.get_partial_message(message_id).delete()
            except discord.HTTPException:
                pass

    # ------------------------------------------------------------------ who may do what
    @staticmethod
    def _is_admin(member: Any) -> bool:
        perms = getattr(member, "guild_permissions", None)
        return bool(perms and perms.manage_guild)

    @staticmethod
    def _has_role(member: Any, role_id: int | None) -> bool:
        return bool(role_id) and any(r.id == role_id for r in getattr(member, "roles", []))

    async def can_add(self, member: Any, guild_id: int) -> bool:
        return self._is_admin(member) or self._has_role(
            member, await self.bot.db.get_setting(guild_id, "server_host_role_id"))

    def can_manage(self, member: Any, server: GameServer) -> bool:
        return member.id == server.owner_id or self._is_admin(member)

    def can_see_login(self, member: Any, server: GameServer) -> bool:
        return self.can_manage(member, server) or self._has_role(member, server.access_role_id)

    async def _server_for(self, interaction: discord.Interaction, server_id: int | None) -> GameServer | None:
        server = await self.bot.db.get_server(server_id) if server_id else None
        if server is None or server.guild_id != interaction.guild_id:
            await interaction.response.send_message("That server doesn't exist any more.", ephemeral=True)
            return None
        return server

    # ------------------------------------------------------------------ buttons and the form
    async def show_login(self, interaction: discord.Interaction, server_id: int) -> None:
        server = await self._server_for(interaction, server_id)
        if server is None:
            return
        if not self.can_see_login(interaction.user, server):
            who = f"the <@&{server.access_role_id}> role" if server.access_role_id else "the host and admins"
            await interaction.response.send_message(
                f"The login for this server is only for {who}. Ask <@{server.owner_id}> if you'd like to join.",
                ephemeral=True, allowed_mentions=NO_PING)
            return
        lines = [f"### 🔑 {discord.utils.escape_markdown(server.game_name)} login"]
        if server.join_address:
            lines.append(f"**Address:** `{server.join_address}`")
        password = self.vault.decrypt(server.password)
        if password:
            lines.append(f"**Password:** ||`{password}`||")
        elif server.password:
            lines.append("**Password:** can't be read any more (the bot's secret key changed). "
                         "The host has to enter it again with **Manage**.")
        lines.append("-# Only you can see this. Please don't share it outside the group.")
        log.info("%s opened the login of game server %s", interaction.user, server.id)  # never the password itself
        await interaction.response.send_message("\n".join(lines), ephemeral=True)

    async def manage(self, interaction: discord.Interaction, server_id: int) -> None:
        server = await self._server_for(interaction, server_id)
        if server is None:
            return
        if not self.can_manage(interaction.user, server):
            await interaction.response.send_message(
                f"Only <@{server.owner_id}> (who hosts it) and admins can change this server.",
                ephemeral=True, allowed_mentions=NO_PING)
            return
        state = self.states.get(server.id)
        status = state.status if state else None
        detail = "not checked yet" if status is None else (
            f"online ({describe(status.method, status.address)} answered)" if status.online
            else f"offline: {status.error}")
        await interaction.response.send_message(
            f"**{discord.utils.escape_markdown(server.game_name)}**: status check `{server.check_address}:"
            f"{server.check_port}` → {detail}", view=ManageView(self, server.id), ephemeral=True)

    async def open_form(self, interaction: discord.Interaction, server_id: int | None) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message(NOT_IN_SERVER, ephemeral=True)
            return
        if server_id is None:
            if not await self.can_add(interaction.user, interaction.guild_id):
                role = await self.bot.db.get_setting(interaction.guild_id, "server_host_role_id")
                await interaction.response.send_message(
                    "Only admins" + (f" and members with <@&{role}>" if role else "") + " can add servers.",
                    ephemeral=True, allowed_mentions=NO_PING)
                return
            await interaction.response.send_modal(ServerModal(self))
            return
        server = await self._server_for(interaction, server_id)
        if server is None:
            return
        if not self.can_manage(interaction.user, server):
            await interaction.response.send_message("Only the host and admins can change this server.",
                                                    ephemeral=True)
            return
        await interaction.response.send_modal(ServerModal(self, server, self.vault.decrypt(server.password)))

    async def save_from_form(self, interaction: discord.Interaction, server_id: int | None, *, game: str,
                             join: str, password: str, check: str, role_id: int | None) -> None:
        gid = interaction.guild_id
        if not game:
            await interaction.response.send_message("Please type the name of the game.", ephemeral=True)
            return
        # The status is checked at the join address, unless another address is given (e.g. "host" for a server
        # on the bot's own machine, which often can't reach itself through the public address).
        join_address, join_port = parse_address(join)
        if check:
            check_address, check_port = parse_address(check)
            if check_port is None:
                check_port = join_port
        else:
            check_address, check_port = join_address, join_port
        if not check_port or not 0 < check_port < 65536:
            await interaction.response.send_message(
                "I need a port to check whether the server is up. Put it into the join address "
                "(e.g. `myserver.net:2456`) or into the status check field.", ephemeral=True)
            return
        admin = self._is_admin(interaction.user)
        await interaction.response.defer(ephemeral=True)
        if not admin:
            # Members may only point the bot at the internet, never at the host's own network.
            try:
                ip = None if check_address.lower() == HOST_ALIAS else await resolve_address(check_address)
            except OSError:
                ip = "unresolved"  # checked again every minute; a name that can't be resolved just shows offline
            if ip is None or (ip != "unresolved" and not is_public(ip)):
                await interaction.followup.send(
                    f"`{check_address}` {PRIVATE_NOT_ALLOWED}. Use the server's public address (the one friends "
                    "connect with), or ask an admin to add it.", ephemeral=True)
                return
        resolved = await self.bot.resolver.resolve(game)
        fields = dict(game_key=resolved.game_key, game_name=resolved.display_name, check_address=check_address,
                      check_port=check_port, join_address=join or None,
                      password=self.vault.encrypt(password.strip()), access_role_id=role_id,
                      allow_private=admin)
        if server_id is None:
            server = await self.bot.db.add_server(gid, interaction.user.id, **fields)
            log.info("%s added game server %s (%s)", interaction.user, server.id, server.game_name)
        else:
            existing = await self.bot.db.get_server(server_id)
            if existing is None or existing.guild_id != gid or not self.can_manage(interaction.user, existing):
                await interaction.followup.send("You can't change this server.", ephemeral=True)
                return
            await self.bot.db.update_server(server_id, **fields)
            self.states.pop(server_id, None)  # the address may have changed: start fresh
            server = await self.bot.db.get_server(server_id)
            log.info("%s changed game server %s (%s)", interaction.user, server.id, server.game_name)
        self._index = {**self._index, server.id: (gid, server.game_key)}
        await self.check(server)
        await self.sync_channel(gid)
        await self._notify_other_features(gid)
        state = self.states[server.id]
        channel_id = await self.bot.db.get_setting(gid, "servers_channel_id")
        where = f"It's listed in <#{channel_id}>." if channel_id else (
            "An admin still has to pick a servers channel with `/redbot servers channel`.")
        status = state.status
        if status.online:
            result = f"🟢 It's online right now ({describe(status.method, status.address)} answered)."
        else:
            hint = explain(status, check_address, check_port)
            result = (f"🔴 It doesn't answer right now ({status.error})." + (f"\n💡 {hint}\n" if hint else " ")
                      + "If it is running: the query port must be "
                      "open and forwarded to the internet. Valheim answers on its query port (game port + 1, e.g. "
                      "2457): put that port into the status check field"
                      + (". If it runs on the bot's own machine, type `host` in the status check field "
                         "(**Manage → Change details**)" if admin and check_address != HOST_ALIAS else "")
                      + ". More tips in the README.")
        await interaction.followup.send(f"Saved **{discord.utils.escape_markdown(server.game_name)}**. {result} "
                                        f"{where}", ephemeral=True)

    async def check_now(self, interaction: discord.Interaction, server_id: int) -> None:
        server = await self._server_for(interaction, server_id)
        if server is None or not self.can_manage(interaction.user, server):
            if server is not None:
                await interaction.response.send_message("Only the host and admins can do that.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        state = self.states.setdefault(server.id, ServerState())
        result = await probe(server.check_kind, server.check_address, server.check_port, DEFAULT_TIMEOUT,
                             allow_private=server.allow_private)
        await self._note_players(server, result)
        if self._apply(server, state, result):
            await self._save_status(server, state)
            await self._notify_other_features(server.guild_id)
        await self.sync_channel(server.guild_id)
        if result.online:
            text = f"🟢 Online: {describe(result.method, result.address)} answered"
        else:
            text = (f"🔴 No answer from `{server.check_address}:{server.check_port}`"
                    f" ({result.address or 'not resolved'}): {result.error}")
            hint = explain(result, server.check_address, server.check_port)
            if hint:
                text += f"\n💡 {hint}"
        await interaction.followup.send(text, ephemeral=True)

    async def remove(self, interaction: discord.Interaction, server_id: int) -> None:
        server = await self._server_for(interaction, server_id)
        if server is None or not self.can_manage(interaction.user, server):
            if server is not None:
                await interaction.response.send_message("Only the host and admins can do that.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await self.bot.db.delete_server(server.id)
        self.states.pop(server.id, None)
        self._index = {k: v for k, v in self._index.items() if k != server.id}
        await self._delete_message(server.guild_id, server.message_id)
        await self.sync_channel(server.guild_id)
        await self._notify_other_features(server.guild_id)
        log.info("%s removed game server %s (%s)", interaction.user, server.id, server.game_name)
        await interaction.followup.send(f"Removed **{discord.utils.escape_markdown(server.game_name)}**.",
                                        ephemeral=True)

    # ------------------------------------------------------------------ admin overview (/redbot servers list|remove)
    def _status_word(self, server: GameServer) -> str:
        state = self.states.get(server.id)
        status = state.status if state else None
        if status is None:
            return "⚪ not checked yet"
        since = f" since <t:{int(state.since)}:R>" if state.since else ""
        players = f" · last players <t:{int(server.players_seen_at)}:R>" if server.players_seen_at else ""
        return ("🟢 online" if status.online else "🔴 offline") + since + players

    async def list_servers(self, interaction: discord.Interaction) -> None:
        """Every server saved for this Discord server, also dead ones, with a menu to manage/remove them."""
        servers = await self.bot.db.guild_servers(interaction.guild_id)
        if not servers:
            await interaction.response.send_message("No game servers are saved.", ephemeral=True)
            return
        guild = self.bot.get_guild(interaction.guild_id)
        lines = []
        for s in servers:
            owner = f"<@{s.owner_id}>"
            if guild is not None and guild.get_member(s.owner_id) is None:
                owner += " (left the server?)"
            lines.append(f"**#{s.id} {discord.utils.escape_markdown(s.game_name)}** · {self._status_word(s)} · "
                         f"check `{s.check_address}:{s.check_port}` · host {owner}")
        text = f"### 🖥️ {len(servers)} game server{'s' if len(servers) != 1 else ''}\n" + "\n".join(lines)
        if len(text) > 1800:
            text = text[:1800].rsplit("\n", 1)[0] + "\n… use `/redbot servers remove` for the rest"
        text += "\n-# Pick one below to change, check or remove it."
        await interaction.response.send_message(text, view=PickServer(self, servers), ephemeral=True,
                                                allowed_mentions=NO_PING)

    async def server_autocomplete(self, interaction: discord.Interaction, current: str):
        current = current.lower()
        choices = []
        for s in await self.bot.db.guild_servers(interaction.guild_id):
            label = f"#{s.id} {s.game_name} · {s.check_address}:{s.check_port}"
            if current in label.lower():
                choices.append(discord.app_commands.Choice(name=label[:100], value=s.id))
        return choices[:25]

    # ------------------------------------------------------------------ settings (/redbot servers …)
    async def configure_channel(self, interaction: discord.Interaction, channel: Any) -> None:
        from .sessions import check_channel  # shared, public helper

        await interaction.response.defer(ephemeral=True)
        gid = interaction.guild_id
        target, error = await check_channel(self.bot, self.bot.get_guild(gid), channel.id, SERVER_PERMISSIONS)
        if error:
            await interaction.followup.send(error, ephemeral=True)
            return
        old_header = await self.bot.db.get_setting(gid, "servers_message_id")
        await self._delete_message(gid, old_header)
        for server in await self.bot.db.guild_servers(gid):
            await self._delete_message(gid, server.message_id)
            await self.bot.db.update_server(server.id, message_id=None, content_hash=None)
        await self.bot.db.set_setting(gid, "servers_channel_id", target.id)
        await self.bot.db.set_setting(gid, "servers_message_id", None)
        await self.sync_channel(gid)
        await interaction.followup.send(
            f"The game server list now lives in {target.mention}. Hosts add their servers with **Add a server** "
            "there. Tip: let only the bot post in that channel.", ephemeral=True)

    async def configure_host_role(self, interaction: discord.Interaction, role: discord.Role | None) -> None:
        gid = interaction.guild_id
        await self.bot.db.set_setting(gid, "server_host_role_id", role.id if role else None)
        await interaction.response.send_message(
            (f"Members with {role.mention} can now add their own game servers." if role
             else "Only admins can add game servers now."), ephemeral=True, allowed_mentions=NO_PING)
        await self.sync_channel(gid)


async def setup(bot) -> None:
    await bot.add_cog(Servers(bot))
