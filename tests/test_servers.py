"""Game server status checks, the servers channel and who may see the login."""

import asyncio
import struct
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from redbot import gameserver
from redbot.bot import RedBot
from redbot.cards import render_card
from redbot.cogs.servers import OFFLINE_AFTER_FAILURES, ServerState, parse_address
from redbot.config import Config
from redbot.db import GameServer, Session
from redbot.gameserver import ServerStatus, parse_info, probe
from redbot.planner import render_session_card
from redbot.server_cards import ServerModal, render_server_card, server_status_line, status_line, view_hash
from redbot.vault import Vault, load_key
from cryptography.fernet import Fernet


def info_packet(name="Redemption Valheim", players=3, max_players=10) -> bytes:
    return (b"\xff\xff\xff\xffI\x11" + name.encode() + b"\x00" + b"map\x00" + b"valheim\x00" + b"Valheim\x00"
            + struct.pack("<h", 0) + bytes([players, max_players, 0]) + b"dl\x00\x00")


class FakeA2S(asyncio.DatagramProtocol):
    """Answers like a real Steam server since 2020: first a challenge, then the info."""

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        if data == gameserver.A2S_INFO:
            self.transport.sendto(b"\xff\xff\xff\xffA\x01\x02\x03\x04", addr)
        elif data == gameserver.A2S_INFO + b"\x01\x02\x03\x04":
            self.transport.sendto(info_packet(), addr)


async def start_fake_a2s(port=0):
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(FakeA2S, local_addr=("127.0.0.1", port))
    return transport, transport.get_extra_info("sockname")[1]


class ReplyFromOtherPort(asyncio.DatagramProtocol):
    """Asked on one port, answers from another socket (like Valheim seen from Luna's Docker container)."""

    def __init__(self, other):
        self.other = other

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        self.other.sendto(info_packet(), addr)


async def test_steam_answer_from_another_port_is_accepted(caplog):
    loop = asyncio.get_running_loop()
    other, _ = await loop.create_datagram_endpoint(asyncio.DatagramProtocol, local_addr=("127.0.0.1", 0))
    asked, _ = await loop.create_datagram_endpoint(lambda: ReplyFromOtherPort(other), local_addr=("127.0.0.1", 0))
    port = asked.get_extra_info("sockname")[1]
    try:
        with caplog.at_level("INFO"):
            status = await probe("steam", "127.0.0.1", port, timeout=1)
    finally:
        asked.close()
        other.close()
    assert status.online and status.players == 3
    assert "was answered from 127.0.0.1:" in caplog.text


def test_parse_info():
    info = parse_info(info_packet()[4:])
    assert info["name"] == "Redemption Valheim" and info["players"] == 3 and info["max_players"] == 10


async def test_steam_query_with_challenge():
    transport, port = await start_fake_a2s()
    try:
        status = await probe("steam", "127.0.0.1", port)
    finally:
        transport.close()
    assert status.online and status.players == 3 and status.max_players == 10
    assert status.name == "Redemption Valheim" and status.method == f"steam:{port}"


async def test_auto_uses_exactly_the_entered_port():
    transport, query_port = await start_fake_a2s()
    try:
        assert (await probe("auto", "127.0.0.1", query_port, timeout=0.5)).method == f"steam:{query_port}"
        status = await probe("auto", "127.0.0.1", query_port - 1, timeout=0.5)
    finally:
        transport.close()
    assert not status.online and f":{query_port}" not in status.error  # no guessing of port + 1


async def test_tcp_check_and_offline():
    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        assert (await probe("tcp", "127.0.0.1", port)).online
    finally:
        server.close()
        await server.wait_closed()
    status = await probe("auto", "127.0.0.1", port, timeout=0.3)
    assert not status.online
    if sys.platform == "win32":
        # Windows retries a refused connection for about 2 s before giving up, so a 0.3 s check sees no answer.
        assert f"TCP connection to 127.0.0.1:{port}:" in status.error
    else:
        assert f"TCP connection to 127.0.0.1:{port}: connection refused" in status.error


def test_host_alias(monkeypatch):
    monkeypatch.setenv("GAME_SERVER_HOST", "10.0.0.5")
    assert gameserver.host_address() == "10.0.0.5"
    monkeypatch.delenv("GAME_SERVER_HOST")
    monkeypatch.delenv("REDBOT_DOCKER", raising=False)
    monkeypatch.setattr(gameserver.os.path, "exists", lambda p: False)
    assert gameserver.host_address() == "127.0.0.1"


@pytest.mark.parametrize("text,expected", [
    ("host:2457", ("host", 2457)), ("2456", ("host", 2456)), ("play.example.org:25565", ("play.example.org", 25565)),
    ("steam://connect/1.2.3.4:27015", ("1.2.3.4", 27015)), ("example.org", ("example.org", None)),
])
def test_parse_address(text, expected):
    assert parse_address(text) == expected


def test_vault_round_trip_and_wrong_key(tmp_path):
    db = str(tmp_path / "bot.sqlite3")
    key = load_key(None, db)
    assert load_key(None, db) == key  # kept in the key file
    vault = Vault(key)
    token = vault.encrypt("hunter2")
    assert b"hunter2" not in token and vault.decrypt(token) == "hunter2"
    assert Vault(Fernet.generate_key()).decrypt(token) is None
    assert Vault(load_key("any text works", db)).decrypt(Vault(load_key("any text works", db)).encrypt("x")) == "x"


def test_status_lines():
    on = ServerStatus(True, 0, players=3, max_players=10)
    assert status_line(on) == "🟢 Server online · 3/10 players"
    assert status_line(on, players=False) == "🟢 Server online"
    assert status_line(ServerStatus(False, 0)) == "🔴 Server offline"
    assert status_line(None) is None


# ---------------------------------------------------------------------------------------------- on the real bot
@pytest.fixture
async def bot(tmp_path, monkeypatch):
    b = RedBot(Config("x", str(tmp_path / "bot.sqlite3"), None, True, 3, 60))
    await b.db.connect()
    for ext in ("redbot.cogs.playing", "redbot.cogs.sessions", "redbot.cogs.stats", "redbot.cogs.recap", "redbot.cogs.servers",
                "redbot.cogs.admin"):
        await b.load_extension(ext)
    for cog in b.cogs.values():
        for loop in ("loop", "rescan", "remind_expiring"):
            if hasattr(cog, loop):
                getattr(cog, loop).cancel()
    b.resolver = MagicMock()
    b.resolver.resolve = AsyncMock(return_value=SimpleNamespace(game_key="valheim", display_name="Valheim"))
    yield b
    await b.db.close()


def member(uid, *, admin=False, roles=()):
    return SimpleNamespace(id=uid, guild_permissions=discord.Permissions(manage_guild=admin),
                           roles=[SimpleNamespace(id=r) for r in roles])


async def add_valheim(bot, cog, role_id=500):
    return await bot.db.add_server(1, 10, "valheim", "Valheim", "host", 2456, join_address="val.example.org:2456",
                                   password=cog.vault.encrypt("secret"), access_role_id=role_id, allow_private=True)


async def test_offline_only_after_repeated_failures(bot):
    cog = bot.get_cog("Servers")
    server = await add_valheim(bot, cog)
    state = ServerState()
    assert cog._apply(server, state, ServerStatus(True, 1, players=2, method="steam:2457")) is True
    for _ in range(OFFLINE_AFTER_FAILURES - 1):
        assert cog._apply(server, state, ServerStatus(False, 2, error="timeout")) is False
        assert state.status.online
    assert cog._apply(server, state, ServerStatus(False, 3, error="timeout")) is True
    assert not state.status.online and state.since == 3


async def test_who_sees_the_login(bot):
    cog = bot.get_cog("Servers")
    server = await add_valheim(bot, cog)
    assert cog.can_see_login(member(10), server)              # the host
    assert cog.can_see_login(member(99, admin=True), server)  # admins
    assert cog.can_see_login(member(20, roles=[500]), server)  # the role the host picked
    assert not cog.can_see_login(member(30, roles=[501]), server)
    assert not cog.can_manage(member(20, roles=[500]), server)
    await bot.db.set_setting(1, "server_host_role_id", 700)
    assert await cog.can_add(member(40, roles=[700]), 1) and not await cog.can_add(member(41), 1)


async def test_show_login_is_private_and_checked(bot):
    cog = bot.get_cog("Servers")
    server = await add_valheim(bot, cog)
    for user, allowed in ((member(20, roles=[500]), True), (member(30), False)):
        interaction = MagicMock()
        interaction.guild_id = 1
        interaction.user = user
        interaction.response.send_message = AsyncMock()
        await cog.show_login(interaction, server.id)
        args, kwargs = interaction.response.send_message.await_args
        assert kwargs["ephemeral"] is True
        assert ("secret" in args[0] and "val.example.org" in args[0]) is allowed


async def test_card_never_contains_the_login(bot):
    cog = bot.get_cog("Servers")
    server = await add_valheim(bot, cog)
    text = str(render_server_card(server, None, ServerStatus(True, 0, players=3, max_players=10,
                                                             name="Redemption")).to_components())
    assert "🟢 ONLINE" in text and "🟩🟩🟩⬛⬛⬛⬛⬛⬛⬛  **3 / 10 players**" in text
    assert "<@&500>" not in text and "srv:login" in text  # role name stays off the card
    assert "secret" not in text and "val.example.org" not in text


async def test_status_reaches_board_calendar_and_session_card(bot):
    cog = bot.get_cog("Servers")
    server = await add_valheim(bot, cog)
    assert server_status_line(bot, 1, "valheim") is None  # not checked yet
    cog._index[server.id] = (1, "valheim")
    cog.states[server.id] = ServerState(status=ServerStatus(True, 0, players=3, max_players=10))
    assert server_status_line(bot, 1, "valheim") == "🟢 Server online · 3/10 players"
    assert server_status_line(bot, 2, "valheim") is None

    now = time.time()
    card = render_card(None, [Session(1, 10, "valheim", "Valheim", None, False, "manual", now, None)],
                       server_line=server_status_line(bot, 1, "valheim"))
    assert "Server online · 3/10" in str(card.to_components())

    sessions = bot.get_cog("Sessions")
    await bot.db.create_planned(1, 10, "valheim", "Valheim", None, now + 3600, now + 7200, None)
    view, _ = await sessions.calendar(1, with_image=False)
    text = str(view.to_components())
    assert "🟢 Server online" in text and "3/10" not in text  # no player count: no edit every minute


async def test_saving_the_form_checks_and_posts(bot, monkeypatch):
    cog = bot.get_cog("Servers")
    await bot.db.set_setting(1, "servers_channel_id", 55)
    channel = MagicMock()
    channel.send = AsyncMock(side_effect=[MagicMock(id=1000), MagicMock(id=1001)])
    channel.get_partial_message.return_value.edit = AsyncMock()
    monkeypatch.setattr(sys.modules[type(cog).__module__], "get_text_channel", AsyncMock(return_value=channel))
    monkeypatch.setattr(sys.modules[type(cog).__module__], "probe",
                        AsyncMock(return_value=ServerStatus(True, 0, players=1, max_players=10, method="steam:2457")))
    monkeypatch.setattr(sys.modules[type(cog).__module__], "resolve_address", AsyncMock(return_value="93.184.215.14"))
    interaction = MagicMock()
    interaction.guild_id = 1
    interaction.user = member(10)
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    await cog.save_from_form(interaction, None, game="Valheim", join="val.example.org:2456", password="pw",
                             check="", role_id=500)
    server = (await bot.db.guild_servers(1))[0]
    # a member's own server somewhere on the internet: checked at its join address
    assert (server.check_address, server.check_port) == ("val.example.org", 2456) and not server.allow_private
    assert server.password != b"pw" and cog.vault.decrypt(server.password) == "pw"
    assert server.message_id == 1001 and channel.send.await_count == 2  # header + card
    assert channel.send.await_args.kwargs["silent"] is False  # Dominik: new server cards notify
    assert "online" in interaction.followup.send.await_args.args[0]
    assert server_status_line(bot, 1, "valheim", players=False) == "🟢 Server online"
    await cog.check_all()
    assert channel.send.await_count == 2  # nothing changed: no new posts


async def test_form_and_session_card(bot):
    cog = bot.get_cog("Servers")
    server = await add_valheim(bot, cog)
    assert len(ServerModal(cog).children) == 5  # Discord allows 5 fields per form
    edit = ServerModal(cog, server, "secret")
    assert edit.join.default == "val.example.org:2456" and edit.check.default == "host:2456"
    planned = await bot.db.create_planned(1, 10, "valheim", "Valheim", None, time.time() + 60, time.time() + 3600, None)
    card = render_session_card(planned, None, {}, {}, time.time(), False, server_line="🔴 Server offline")
    assert "🔴 Server offline right now" in str(card.to_components())


def test_players_bar():
    from redbot.server_cards import players_bar
    assert players_bar(ServerStatus(True, 0, players=0, max_players=10)).startswith("⬛" * 10)
    assert players_bar(ServerStatus(True, 0, players=1, max_players=64)).startswith("🟩" + "⬛" * 9)
    assert players_bar(ServerStatus(True, 0, players=12, max_players=10)).startswith("🟩" * 10)
    assert players_bar(ServerStatus(True, 0, players=2)) == "👥 **2 players**"
    assert players_bar(ServerStatus(True, 0)) is None



def form_interaction(user):
    interaction = MagicMock()
    interaction.guild_id = 1
    interaction.user = user
    interaction.response.defer = AsyncMock()
    interaction.response.send_message = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


@pytest.mark.parametrize("check,ip", [("host", None), ("", "192.168.1.20"), ("", "127.0.0.1"), ("", "10.0.0.5")])
async def test_members_cant_point_the_bot_at_the_local_network(bot, monkeypatch, check, ip):
    cog = bot.get_cog("Servers")
    monkeypatch.setattr(sys.modules[type(cog).__module__], "resolve_address", AsyncMock(return_value=ip))
    interaction = form_interaction(member(10, roles=[700]))
    await cog.save_from_form(interaction, None, game="Valheim", join="lan.example:2456", password="",
                             check=check, role_id=None)
    assert await bot.db.guild_servers(1) == []
    assert "private/LAN" in interaction.followup.send.await_args.args[0]


async def test_admins_may_use_host(bot, monkeypatch):
    cog = bot.get_cog("Servers")
    monkeypatch.setattr(sys.modules[type(cog).__module__], "probe",
                        AsyncMock(return_value=ServerStatus(False, 0, error="no answer")))
    interaction = form_interaction(member(1, admin=True))
    await cog.save_from_form(interaction, None, game="Valheim", join="val.example.org:2456", password="",
                             check="host", role_id=None)
    server = (await bot.db.guild_servers(1))[0]
    assert (server.check_address, server.check_port, server.allow_private) == ("host", 2456, True)


async def test_probe_refuses_private_addresses_when_not_allowed():
    status = await probe("tcp", "127.0.0.1", 1, timeout=0.2, allow_private=False)
    assert not status.online and "private/LAN" in status.error
    assert "private/LAN" not in (await probe("tcp", "127.0.0.1", 1, timeout=0.2)).error


async def test_servers_from_before_the_rule_keep_working(tmp_path):
    import aiosqlite
    from redbot.db import Database
    path = str(tmp_path / "old.sqlite3")
    async with aiosqlite.connect(path) as conn:
        await conn.execute("CREATE TABLE game_servers (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, "
                           "owner_id INTEGER NOT NULL, game_key TEXT NOT NULL, game_name TEXT NOT NULL, "
                           "check_address TEXT NOT NULL, check_port INTEGER NOT NULL, check_kind TEXT NOT NULL "
                           "DEFAULT 'auto', join_address TEXT, password BLOB, access_role_id INTEGER, "
                           "message_id INTEGER, content_hash TEXT, created_at REAL NOT NULL)")
        await conn.execute("INSERT INTO game_servers (guild_id, owner_id, game_key, game_name, check_address, "
                           "check_port, created_at) VALUES (1, 10, 'valheim', 'Valheim', 'host', 2456, 0)")
        await conn.commit()
    db = Database(path)
    await db.connect()
    try:
        assert (await db.guild_servers(1))[0].allow_private is True
    finally:
        await db.close()



def test_explain_offline():
    from redbot.gameserver import explain
    firewall = ServerStatus(False, 0, address="172.20.0.1", error=(
        "Steam query to 172.20.0.1:2456: no answer within 3 s; Steam query to 172.20.0.1:2457: no answer within 3 s; "
        "TCP connection to 172.20.0.1:2456: connection refused or unreachable (The remote computer refused the "
        "network connection)"))
    hint = explain(firewall, "host", 2456)
    assert "firewall" in hint and "UDP 2456" in hint and "2457" in hint and "172.20.0.1" in hint
    assert "Nothing answers" in explain(ServerStatus(False, 0, address="1.2.3.4", error=(
        "Steam query to 1.2.3.4:2456: no answer within 3 s; Steam query to 1.2.3.4:2457: no answer within 3 s; "
        "TCP connection to 1.2.3.4:2456: no answer within 3 s")),
        "x.org", 2456)
    assert "doesn't exist" in explain(ServerStatus(False, 0, error="can't resolve x: nope"), "x", 1)
    assert explain(ServerStatus(True, 0), "x", 1) is None


async def test_admin_list_and_remove_dead_servers(bot):
    cog = bot.get_cog("Servers")
    alive = await add_valheim(bot, cog)
    dead = await bot.db.add_server(1, 99, "valheim", "Valheim", "81.100.220.150", 2457)
    cog._index.update({alive.id: (1, "valheim"), dead.id: (1, "valheim")})
    cog.states[alive.id] = ServerState(status=ServerStatus(True, 0, players=1, max_players=10))
    cog.states[dead.id] = ServerState(status=ServerStatus(False, 0, error="no answer"), since=1000)

    interaction = form_interaction(member(1, admin=True))
    await cog.list_servers(interaction)
    text = interaction.response.send_message.await_args.args[0]
    assert f"#{alive.id} Valheim** · 🟢 online" in text and f"#{dead.id} Valheim** · 🔴 offline since <t:1000:R>" in text
    assert "81.100.220.150:2457" in text and "secret" not in text
    view = interaction.response.send_message.await_args.kwargs["view"]
    assert [o.value for o in view.select.options] == [str(alive.id), str(dead.id)]

    choices = await cog.server_autocomplete(interaction, "81.100")
    assert [c.value for c in choices] == [dead.id]

    interaction = form_interaction(member(1, admin=True))
    await cog.remove(interaction, dead.id)
    assert [s.id for s in await bot.db.guild_servers(1)] == [alive.id] and dead.id not in cog.states

    interaction = form_interaction(member(5))  # not an admin, not the host
    await cog.remove(interaction, alive.id)
    assert len(await bot.db.guild_servers(1)) == 1


async def test_since_survives_a_restart_and_changes_only_on_a_real_change(bot, tmp_path):
    from redbot.cogs.servers import Servers
    cog = bot.get_cog("Servers")
    server = await add_valheim(bot, cog)
    state = ServerState()
    assert cog._apply(server, state, ServerStatus(True, 1000, players=1)) is True
    await cog._save_status(server, state)
    assert state.since == 1000

    # the bot restarts (every update does): a new cog has no memory, the database does
    fresh = Servers(bot)
    stored = await bot.db.get_server(server.id)
    assert stored.last_online is True and stored.status_since == 1000
    state = ServerState()
    fresh._apply(stored, state, ServerStatus(True, 5000, players=2))
    assert state.since == 1000  # still online: keeps the old time

    for t in (6000, 6060):  # goes offline (needs two failed checks)
        changed = fresh._apply(stored, state, ServerStatus(False, t, error="no answer"))
    assert changed and state.since == 6060
    await fresh._save_status(stored, state)
    assert (await bot.db.get_server(server.id)).last_online is False

    text = str(render_server_card(stored, None, state.status, state.since).to_components())
    assert "Offline since <t:6060:R>" in text
    interaction = form_interaction(member(1, admin=True))
    fresh.states = {server.id: state}
    await fresh.list_servers(interaction)
    assert "🔴 offline since <t:6060:R>" in interaction.response.send_message.await_args.args[0]


async def test_last_players_is_remembered_and_shown(bot):
    cog = bot.get_cog("Servers")
    server = await add_valheim(bot, cog)
    online = ServerStatus(True, 1000, players=0, max_players=10)
    text = str(render_server_card(server, None, online, 1000).to_components())
    assert "No players seen yet" in text

    await cog._note_players(server, ServerStatus(True, 2000, players=3, max_players=10))
    await cog._note_players(server, ServerStatus(True, 2060, players=1, max_players=10))
    await cog._note_players(server, ServerStatus(True, 2120, players=0, max_players=10))  # everyone left
    await cog._note_players(server, ServerStatus(False, 2180, error="no answer"))
    stored = await bot.db.get_server(server.id)
    assert stored.players_seen_at == 2060  # kept across restarts

    playing = str(render_server_card(stored, None, ServerStatus(True, 3000, players=2, max_players=10),
                                     1000).to_components())
    assert "Last players: right now" in playing  # no timestamp while playing: the card isn't edited every check
    empty = str(render_server_card(stored, None, ServerStatus(False, 3000, error="x"), 2180).to_components())
    assert "Last players: <t:2060:f> (<t:2060:R>)" in empty
    tcp_only = await bot.db.get_server(server.id)
    tcp_only.players_seen_at = None
    assert "players" not in str(render_server_card(tcp_only, None, ServerStatus(True, 3000), 1).to_components()
                                ).lower().replace("hosted", "")


def test_form_query_field_is_never_filled_in_for_you():
    from dataclasses import replace

    from redbot.server_cards import own_check_address
    base = GameServer(1, 1, 1, "valheim", "Valheim", "93.184.215.14", 2456, "auto", "93.184.215.14:2456", None,
                      None, False, None, None, 0.0)
    assert own_check_address(None) is None                      # new server: empty
    assert own_check_address(base) is None                      # checked at the join address: stays empty
    typed = replace(base, check_address="host", check_port=2457)
    assert own_check_address(typed) == "host:2457"              # what the host typed is shown again


def test_card_does_not_name_the_login_role():
    server = GameServer(1, 1, 7, "valheim", "Valheim", "93.184.215.14", 2457, "auto", "93.184.215.14:2456",
                        b"x", 555, False, None, None, 0.0)
    text = str(render_server_card(server, None, None).to_components())
    assert "<@&555>" not in text and "ask the host" in text


async def test_cards_are_sorted_by_last_played_by_editing_in_place(bot, monkeypatch):
    cog = bot.get_cog("Servers")
    await bot.db.set_setting(1, "servers_channel_id", 55)
    await bot.db.set_setting(1, "servers_message_id", 900)
    channel = MagicMock()
    edits = {}

    def partial(message_id):
        msg = MagicMock()

        async def edit(view, **kwargs):
            edits[message_id] = view_hash(view)
        msg.edit = edit
        return msg
    channel.get_partial_message.side_effect = partial
    channel.send = AsyncMock()
    monkeypatch.setattr(sys.modules[type(cog).__module__], "get_text_channel", AsyncMock(return_value=channel))
    # three cards already posted in the order they were added: 1001, 1002, 1003
    servers = [await add_valheim(bot, cog) for _ in range(3)]
    for server, mid in zip(servers, (1001, 1002, 1003)):
        await bot.db.update_server(server.id, message_id=mid, content_hash="old")
    playing, recent, never = servers
    await bot.db.update_server(recent.id, players_seen_at=5000)
    cog.states = {playing.id: ServerState(ServerStatus(True, 0, players=2, max_players=10), 1),
                  recent.id: ServerState(ServerStatus(True, 0, players=0, max_players=10), 1),
                  never.id: ServerState(ServerStatus(False, 0, error="x"), 1)}
    await cog.sync_channel(1)
    channel.send.assert_not_awaited()  # reordered by editing, never by posting
    stored = {s.id: s.message_id for s in await bot.db.guild_servers(1)}
    assert (stored[never.id], stored[recent.id], stored[playing.id]) == (1001, 1002, 1003)
    assert set(edits) >= {1001, 1002, 1003}
