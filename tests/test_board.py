import time

import pytest

from redbot.board import GameResolver, group_sessions
from redbot.cards import card_hash, render_card
from redbot.db import Database, Game, Session
from redbot.games import DiscordCatalog, GameInfo


def make(user, key="cs2", name="Counter-Strike 2", lfg=False, note=None, source="manual", started=1000.0):
    return Session(1, user, key, name, note, lfg, source, started, None)


def test_group_sessions_orders_by_player_count():
    groups = group_sessions([make(1, "a", "A"), make(2, "b", "B"), make(3, "b", "B")])
    assert list(groups) == ["b", "a"]


def _texts(view):
    import json
    return json.dumps(view.to_components(), ensure_ascii=False)


def test_render_card_shows_icon_players_and_buttons():
    game = Game("cs2", "Counter-Strike 2", "https://img/x.jpg", "https://store/730", False, None)
    # An old entry still flagged "looking for players" (before 0.24) shows like any other player.
    players = [make(1, source="auto", started=900.0), make(2, lfg=True, note="need 2 more", source="auto")]
    view = render_card(game, players)
    text = _texts(view)
    assert "2 PLAYING NOW" in text and "LOOKING FOR PLAYERS" not in text
    assert "[Counter-Strike 2](https://store/730)" in text
    assert "https://img/x.jpg" in text
    assert "need 2 more" not in text and "🔎" not in text
    assert text.index("<@1>") < text.index("<@2>")  # who started first, names are clickable mentions
    ids = [c["custom_id"] for c in view.to_components()[0]["components"][-1]["components"]]
    assert ids == ["board:join:cs2", "board:all:cs2", "board:leave:cs2"]
    assert card_hash(view) == card_hash(render_card(game, players))
    assert card_hash(view).startswith("v2:")


def test_card_without_icon_has_no_thumbnail():
    text = _texts(render_card(None, [make(1)]))
    assert '"type": 11' not in text and "Counter-Strike 2" in text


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
    edits: list = []

    def __init__(self, mid):
        self.id = mid

    async def edit(self, **kwargs):
        FakeMessage.edits.append((self.id, kwargs))


async def test_board_sync_posts_edits_and_deletes(db):
    from unittest.mock import AsyncMock, MagicMock

    import discord

    from redbot.board import BOARD_SLOTS, BoardManager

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

    await board.sync(1)  # first sync: the fixed set of board messages is posted once, silently
    assert channel.send.await_count == BOARD_SLOTS
    assert all(c.kwargs["silent"] and c.kwargs["allowed_mentions"].users is False
               for c in channel.send.await_args_list)
    assert len(await db.board_messages(1)) == BOARD_SLOTS

    await db.upsert_session(make(10))
    await board.sync(1)  # a game starts: the card above "Add a game" is edited, nothing new is posted
    assert channel.send.await_count == BOARD_SLOTS and partial.delete.await_count == 0
    assert partial.edit.await_count == 1
    assert channel.get_partial_message.call_args.args[0] == 100 + BOARD_SLOTS - 2  # right above "Add a game"
    assert partial.edit.await_args.kwargs["allowed_mentions"].users is True  # clickable names, no ping on edits
    picture = partial.edit.await_args.kwargs["attachments"]  # same-size picture attached to the card (design B)
    assert len(picture) == 1 and picture[0].filename.startswith("banner-")

    await board.sync(1)  # nothing changed -> no API calls
    assert partial.edit.await_count == 1

    await db.upsert_session(make(11, "valheim", "Valheim"))
    await db.upsert_session(make(12, "valheim", "Valheim"))
    await board.sync(1)  # Valheim has more players: it goes right above "Add a game", CS2 one message up
    assert channel.send.await_count == BOARD_SLOTS and partial.edit.await_count == 3
    edited = [c.args[0] for c in channel.get_partial_message.call_args_list[-2:]]
    assert edited == [100 + BOARD_SLOTS - 3, 100 + BOARD_SLOTS - 2]

    await db.delete_session(1, 11)
    await db.delete_session(1, 12)
    await db.delete_session(1, 10)
    await db.set_setting(1, "board_retention_days", 0)
    await board.sync(1)  # everyone stopped: back to "nobody is playing", still no new message
    assert channel.send.await_count == BOARD_SLOTS and partial.delete.await_count == 0


async def test_alias_groups_with_official_name(db, monkeypatch):
    async def no_match(session, name):
        return None

    monkeypatch.setattr("redbot.board.lookup_steam", no_match)
    catalog = loaded_catalog([{"id": "1", "name": "League of Legends", "icon": "lol", "aliases": ["LoL"]}])
    resolver = GameResolver(db, http=None, catalog=catalog)
    typed = await resolver.resolve("lol")
    detected = await resolver.resolve("League of Legends")
    assert typed.game_key == detected.game_key and typed.display_name == "League of Legends"


def test_big_card_uses_banner_and_lists_players():
    game = Game("wowf", "World of Warcraft: Forever", "https://icon.png", None, False, None,
                banner_url="https://banner.jpg")
    players = [make(1, "wowf"), make(2, "wowf", lfg=True, note="Raid tonight")]
    comps = render_card(game, players).to_components()[0]["components"]
    assert [c["type"] for c in comps] == [10, 12, 10, 14, 1]  # header, gallery, players, separator, buttons
    assert comps[1]["items"][0]["media"]["url"] == "https://banner.jpg"
    text = comps[2]["content"]
    assert "🕒 **Played recently:** <@1> 📌 · <@2> 📌" in text and "-# 📌 added manually" in text
    assert "looking for players" not in text and "Raid tonight" not in text


async def test_old_database_gets_banner_column(tmp_path):
    import aiosqlite

    path = str(tmp_path / "old.sqlite3")
    async with aiosqlite.connect(path) as conn:
        await conn.execute("CREATE TABLE games (game_key TEXT PRIMARY KEY, display_name TEXT NOT NULL, icon_url TEXT,"
                           " store_url TEXT, icon_locked INTEGER NOT NULL DEFAULT 0, looked_up_at REAL)")
        await conn.execute("INSERT INTO games VALUES ('x', 'X', NULL, NULL, 0, 12345)")
        await conn.commit()
    db = Database(path)
    await db.connect()
    game = await db.get_game("x")
    assert game.banner_url is None and game.looked_up_at == 0  # will be looked up again
    await db.close()


def test_catalog_ignores_junk_aliases():
    """Dominik planned a session for "Test" and the calendar showed "FragPunk": Discord's game list had "Test" as
    an alias. Generic or shared aliases must not rename a game; distinctive ones still work."""
    catalog = loaded_catalog([
        {"id": "1", "name": "FragPunk", "aliases": ["Test", "FragPunk Playtest"]},
        {"id": "2", "name": "League of Legends", "aliases": ["LoL"]},
        {"id": "3", "name": "Game A", "aliases": ["Shared Name"]},
        {"id": "4", "name": "Game B", "aliases": ["Shared Name"]},
        {"id": "5", "name": "Overwatch 2", "aliases": ["Valorant"]},
        {"id": "6", "name": "Valorant"},
    ])
    assert catalog.find("Test") is None
    assert catalog.find("FragPunk Playtest").name == "FragPunk"
    assert catalog.find("lol").name == "League of Legends"
    assert catalog.find("Shared Name") is None
    assert catalog.find("Valorant").name == "Valorant"  # an official name beats another game's alias


async def test_typed_test_game_keeps_its_name(db, monkeypatch):
    async def no_match(session, name):
        return None

    monkeypatch.setattr("redbot.board.lookup_steam", no_match)
    game = await GameResolver(db, http=None, catalog=loaded_catalog(
        [{"id": "1", "name": "FragPunk", "aliases": ["Test"]}])).resolve("Test")
    assert game.display_name == "Test"


async def test_admin_store_link_survives_lookups_and_can_be_reset(db, monkeypatch):
    """Dominik: WoW isn't on Steam, so admins set the Battle.net link by hand."""
    from unittest.mock import AsyncMock, MagicMock

    from redbot.cogs.playing import Playing

    steam_hits = []

    async def steam(session, name):
        steam_hits.append(name)
        return GameInfo("World of Warcraft", None, "https://store.steampowered.com/app/1/WrongMatch")

    monkeypatch.setattr("redbot.board.lookup_steam", steam)
    bot = MagicMock()
    bot.db = db
    bot.resolver = GameResolver(db, http=None, catalog=loaded_catalog([]))
    bot.board.sync = AsyncMock(return_value="ok")
    cog = Playing(bot)

    def interaction():
        i = MagicMock()
        i.guild.id = i.guild_id = 1
        i.response.send_message = AsyncMock()
        i.response.defer = AsyncMock()
        i.followup.send = AsyncMock()
        return i

    i = interaction()
    await cog.game_link(i, "wow", "http://battle.net")
    assert "https://" in i.response.send_message.await_args.args[0]
    i = interaction()
    link = "https://shop.battle.net/en-us/product/world-of-warcraft"
    await cog.game_link(i, "World of Warcraft", link)
    assert link in i.followup.send.await_args.args[0]
    game = await db.get_game("worldofwarcraft")
    assert game.store_url == link and game.link_locked
    # A fresh lookup (e.g. the daily artwork retry) keeps the admin's link.
    game = await bot.resolver.resolve("World of Warcraft", refresh=True)
    assert game.store_url == link
    card = render_card(game, [Session(1, 10, "worldofwarcraft", "World of Warcraft", None, False, "auto",
                                      time.time(), None)])
    assert f"]({link})" in _texts(card)
    # Empty link: back to the automatic one.
    i = interaction()
    await cog.game_link(i, "World of Warcraft", None)
    game = await db.get_game("worldofwarcraft")
    assert not game.link_locked and game.store_url == "https://store.steampowered.com/app/1/WrongMatch"
    bot.board.sync.assert_awaited_with(1)
