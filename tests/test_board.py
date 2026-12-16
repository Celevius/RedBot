import time

import pytest

from redbot.board import GameResolver, embed_hash, group_sessions, render_game
from redbot.db import Database, Game, Session
from redbot.games import DiscordCatalog, GameInfo


def make(user, key="cs2", name="Counter-Strike 2", lfg=False, note=None, source="manual", started=1000.0):
    return Session(1, user, key, name, note, lfg, source, started, None)


def test_group_sessions_orders_by_player_count():
    groups = group_sessions([make(1, "a", "A"), make(2, "b", "B"), make(3, "b", "B")])
    assert list(groups) == ["b", "a"]


def test_render_game_shows_icon_lfg_and_players():
    game = Game("cs2", "Counter-Strike 2", "https://img/x.jpg", "https://store/730", False, None)
    embed = render_game(game, [make(1), make(2, lfg=True, note="need 2 more", source="auto")])
    assert embed.title == "🎮 Counter-Strike 2"
    assert embed.thumbnail.url == "https://img/x.jpg"
    lines = embed.description.splitlines()
    assert lines[0].startswith("<@2>") and "looking for players" in lines[0] and "need 2 more" in lines[0]
    assert "(auto)" in lines[0]
    assert "2 playing · 1 looking for players" in embed.footer.text
    assert embed_hash(embed) == embed_hash(render_game(game, [make(1), make(2, lfg=True, note="need 2 more", source="auto")]))


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "t.sqlite3"))
    await d.connect()
    yield d
    await d.close()


async def test_sessions_and_expiry(db):
    now = time.time()
    await db.upsert_session(Session(1, 10, "cs2", "CS2", None, True, "manual", now, now - 1))
    await db.upsert_session(Session(1, 11, "cs2", "CS2", None, False, "auto", now, None))
    assert await db.expire_sessions() == {1}
    remaining = await db.guild_sessions(1)
    assert [s.user_id for s in remaining] == [11]
    assert await db.delete_auto_sessions_except(1, set()) == 1
    assert await db.guild_sessions(1) == []


async def test_opt_out(db):
    await db.set_auto_opt_out(1, 10, True)
    assert await db.is_auto_opted_out(1, 10)
    await db.set_auto_opt_out(1, 10, False)
    assert not await db.is_auto_opted_out(1, 10)


async def test_resolver_uses_steam_then_cache(db, monkeypatch):
    calls = []

    async def fake_lookup(session, name):
        calls.append(name)
        return GameInfo("ELDEN RING", "https://img/elden.jpg", "https://store/elden")

    monkeypatch.setattr("redbot.board.lookup_steam", fake_lookup)
    resolver = GameResolver(db, http=None, catalog=loaded_catalog([]))
    g1 = await resolver.resolve("elden ring")
    g2 = await resolver.resolve("Elden Ring")
    assert g1.display_name == "ELDEN RING" and g1.icon_url == "https://img/elden.jpg"
    assert g2.game_key == g1.game_key
    assert calls == ["elden ring"]


async def test_resolver_falls_back_to_discord_art(db, monkeypatch):
    async def no_match(session, name):
        return None

    monkeypatch.setattr("redbot.board.lookup_steam", no_match)
    game = await GameResolver(db, http=None, catalog=loaded_catalog([])).resolve(
        "Some Indie Game", fallback_icon="https://discord/art.png")
    assert game.display_name == "Some Indie Game" and game.icon_url == "https://discord/art.png"


async def test_resolver_finds_non_steam_games_in_discord_catalog(db, monkeypatch):
    async def no_match(session, name):
        return None

    monkeypatch.setattr("redbot.board.lookup_steam", no_match)
    catalog = loaded_catalog([{"id": "700136079562375258", "name": "VALORANT", "icon": "abc", "aliases": []}])
    game = await GameResolver(db, http=None, catalog=catalog).resolve("valorant")
    assert game.display_name == "VALORANT"
    assert game.icon_url == "https://cdn.discordapp.com/app-icons/700136079562375258/abc.png?size=256"


async def test_resolver_prefers_discord_icon_but_keeps_steam_link(db, monkeypatch):
    async def steam(session, name):
        return GameInfo("Counter-Strike 2", "https://steam/header.jpg", "https://store/730")

    monkeypatch.setattr("redbot.board.lookup_steam", steam)
    catalog = loaded_catalog([{"id": "1", "name": "Counter-Strike 2", "icon": "ic"}])
    game = await GameResolver(db, http=None, catalog=catalog).resolve("counter strike 2")
    assert game.icon_url.startswith("https://cdn.discordapp.com/app-icons/1/ic")
    assert game.store_url == "https://store/730"


def loaded_catalog(apps):
    catalog = DiscordCatalog()
    catalog.load(apps)
    return catalog


class FakeMessage:
    def __init__(self, mid):
        self.id = mid


async def test_board_sync_posts_edits_and_deletes(db):
    from unittest.mock import AsyncMock, MagicMock

    import discord

    from redbot.board import BoardManager

    channel = MagicMock(spec=discord.TextChannel)
    ids = iter(range(100, 200))
    channel.send = AsyncMock(side_effect=lambda **kw: FakeMessage(next(ids)))
    partial = MagicMock()
    partial.edit = AsyncMock()
    partial.delete = AsyncMock()
    channel.get_partial_message.return_value = partial
    client = MagicMock()
    client.get_channel.return_value = channel
    client.get_guild.return_value = None

    board = BoardManager(client, db, refresh_seconds=1)
    await db.set_board_channel(1, 555)

    await board.sync(1)  # empty board -> placeholder message
    assert channel.send.await_count == 1

    await db.upsert_session(make(10))
    await board.sync(1)  # placeholder removed, game posted
    assert partial.delete.await_count == 1
    assert channel.send.await_count == 2

    await board.sync(1)  # nothing changed -> no API calls
    assert channel.send.await_count == 2 and partial.edit.await_count == 0

    await db.upsert_session(make(11, lfg=True))
    await board.sync(1)  # second player -> edit in place
    assert partial.edit.await_count == 1


async def test_alias_groups_with_official_name(db, monkeypatch):
    async def no_match(session, name):
        return None

    monkeypatch.setattr("redbot.board.lookup_steam", no_match)
    catalog = loaded_catalog([{"id": "1", "name": "League of Legends", "icon": "lol", "aliases": ["LoL"]}])
    resolver = GameResolver(db, http=None, catalog=catalog)
    typed = await resolver.resolve("lol")
    detected = await resolver.resolve("League of Legends")
    assert typed.game_key == detected.game_key and typed.display_name == "League of Legends"


def test_render_uses_display_names_not_mentions():
    embed = render_game(None, [make(1), make(2)], names={1: "Luna_*"})
    lines = embed.description.splitlines()
    assert lines[0].startswith("**Luna\\_\\***")  # markdown escaped
    assert lines[1].startswith("<@2>")  # unknown member falls back to a mention
