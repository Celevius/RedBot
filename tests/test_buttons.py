import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from redbot.board import BoardManager, GameResolver
from redbot.cards import BoardButton
from redbot.cogs.playing import Playing
from redbot.db import Database, Game, Session
from redbot.games import DiscordCatalog


@pytest.fixture
async def setup(tmp_path, monkeypatch):
    async def no_steam(session, name):
        return None

    monkeypatch.setattr("redbot.board.lookup_steam", no_steam)
    db = Database(str(tmp_path / "t.sqlite3"))
    await db.connect()
    await db.set_board_channel(1, 99)
    await db.save_game(Game("worldofwarcraftclassic", "World of Warcraft Classic", None, None, False, time.time()))
    catalog = DiscordCatalog()
    catalog.load([])
    bot = MagicMock()
    bot.db = db
    bot.config.auto_detect = True
    bot.config.default_days = 1
    bot.resolver = GameResolver(db, http=None, catalog=catalog)
    bot.board.sync = AsyncMock(return_value="ok")
    yield bot, db, Playing(bot)
    await db.close()


def interaction(user_id=10):
    i = MagicMock()
    i.guild_id = 1
    i.user.id = user_id
    i.response.send_message = AsyncMock()
    i.response.send_modal = AsyncMock()
    return i


async def one(db, user=10):
    sessions = await db.user_sessions(1, user)
    assert len(sessions) <= 1
    return sessions[0] if sessions else None


def said(i):
    return i.response.send_message.await_args.args[0]


async def test_join_and_leave(setup):
    bot, db, cog = setup
    i = interaction()
    await cog.handle_board_button(i, "join", "worldofwarcraftclassic")
    s = await one(db)
    assert s.game_key == "worldofwarcraftclassic" and s.source == "manual" and s.expires_at > time.time()
    i = interaction()
    await cog.handle_board_button(i, "join", "worldofwarcraftclassic")
    assert "already" in said(i)
    i = interaction()
    await cog.handle_board_button(i, "leave", "worldofwarcraftclassic")
    assert await one(db) is None
    i = interaction(11)
    await cog.handle_board_button(i, "leave", "worldofwarcraftclassic")
    assert "not on this card" in said(i)


async def test_lfg_opens_modal_then_toggles_off(setup):
    bot, db, cog = setup
    i = interaction()
    await cog.handle_board_button(i, "lfg", "worldofwarcraftclassic")
    i.response.send_modal.assert_awaited_once()
    await cog.set_lfg(interaction(), "worldofwarcraftclassic", "need a healer")
    s = await one(db)
    assert s.lfg and s.note == "need a healer"
    i = interaction()
    await cog.handle_board_button(i, "lfg", "worldofwarcraftclassic")
    s = await one(db)
    assert not s.lfg and s.note is None


async def test_leave_on_detected_game_stays_hidden_until_game_changes(setup):
    bot, db, cog = setup

    def member(*activities):
        return SimpleNamespace(id=10, display_name="Zhorr", bot=False, guild=SimpleNamespace(id=1),
                               activities=activities)

    wow = discord.Activity(type=discord.ActivityType.playing, name="World of Warcraft Classic")
    await cog.update_from_presence(member(wow))
    assert (await one(db)).source == "auto"

    await cog.handle_board_button(interaction(), "leave", "worldofwarcraftclassic")
    await cog.update_from_presence(member(wow))  # e.g. the 10-minute rescan
    assert await one(db) is None

    await cog.update_from_presence(member())  # stopped playing
    await cog.update_from_presence(member(wow))  # started again later
    assert (await one(db)).game_key == "worldofwarcraftclassic"


async def test_unknown_game_button(setup):
    bot, db, cog = setup
    i = interaction()
    await cog.handle_board_button(i, "join", "gone")
    assert "isn't on the board" in said(i)


def test_button_custom_id_roundtrip():
    item = BoardButton("lfg", "x" * 120)
    assert len(item.item.custom_id) <= 100
    assert BoardButton.__discord_ui_compiled_template__.fullmatch(item.item.custom_id)


async def test_old_embed_cards_are_replaced(tmp_path):
    db = Database(str(tmp_path / "t.sqlite3"))
    await db.connect()
    await db.set_board_channel(1, 99)
    await db.set_board_message(1, "__empty__", 555, "0123abcd")  # old embed-format hash
    channel = MagicMock(spec=discord.TextChannel)
    ids = iter(range(777, 900))
    channel.send = AsyncMock(side_effect=lambda **kw: SimpleNamespace(id=next(ids), edit=AsyncMock()))
    partial = MagicMock()
    partial.edit = AsyncMock()
    partial.delete = AsyncMock()
    channel.get_partial_message.return_value = partial
    client = MagicMock()
    client.get_channel.return_value = channel
    client.get_guild.return_value = None
    await BoardManager(client, db, 1).sync(1)
    partial.delete.assert_awaited_once()
    partial.edit.assert_not_awaited()
    assert "view" in channel.send.await_args.kwargs
    assert sorted(m for m, _ in (await db.board_messages(1)).values())[0] == 777
    await db.close()


async def test_ignored_games_are_not_detected(setup):
    bot, db, cog = setup
    curse = discord.Activity(type=discord.ActivityType.playing, name="CurseForge")
    m = SimpleNamespace(id=10, display_name="Fury", bot=False, guild=SimpleNamespace(id=1), activities=(curse,))
    await cog.update_from_presence(m)
    assert (await one(db)).game_name == "CurseForge"

    i = MagicMock()
    i.guild_id = 1
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    await cog.board_ignore(i, "curseforge")
    assert await one(db) is None  # removed right away
    assert "Ignored: CurseForge" in i.followup.send.await_args.args[0]

    await cog.update_from_presence(m)
    assert await one(db) is None  # not picked up again

    i.response.send_message = AsyncMock()
    i.guild = None
    await cog.board_unignore(i, "CurseForge")
    assert "detected automatically again" in i.response.send_message.await_args.args[0]
    await cog.update_from_presence(m)
    assert (await one(db)).game_name == "CurseForge"


def week_ago():
    return time.time() - 7 * 86400


async def test_leave_removes_only_that_game(setup):
    bot, db, cog = setup
    t = time.time()
    await db.save_game(Game("gta", "GTA", None, None, False, t))
    await db.upsert_session(Session(1, 10, "gta", "GTA", None, False, "auto", t - 600, None))
    await cog.handle_board_button(interaction(), "join", "worldofwarcraftclassic")
    assert len(await db.user_sessions(1, 10)) == 2

    await cog.handle_board_button(interaction(), "leave", "worldofwarcraftclassic")
    assert [s.game_key for s in await db.user_sessions(1, 10)] == ["gta"]

    # Leaving a game you only played earlier hides it from "Last played".
    await db.delete_session(1, 10)
    assert [r.game_key for r in await db.recent_plays(1, week_ago())] == ["gta"]
    await cog.handle_board_button(interaction(), "leave", "gta")
    assert await db.recent_plays(1, week_ago()) == []


async def test_manual_entry_and_detected_game_side_by_side(setup):
    bot, db, cog = setup
    gta = discord.Activity(type=discord.ActivityType.playing, name="GTA")
    member = SimpleNamespace(id=10, display_name="Dom", bot=False, guild=SimpleNamespace(id=1), activities=(gta,))
    await cog.handle_board_button(interaction(), "join", "worldofwarcraftclassic")
    await cog.update_from_presence(member)
    assert {(s.game_key, s.source) for s in await db.user_sessions(1, 10)} == {
        ("worldofwarcraftclassic", "manual"), ("gta", "auto")}


async def test_add_game_form_puts_member_on_board_for_days(setup):
    from redbot.cards import AddGameModal, render_footer

    bot, db, cog = setup
    bot.config.default_days = 3
    cog._guild_only = AsyncMock(return_value=True)
    footer = str(render_footer().to_components())
    assert "board:add" in footer and "Add a game" in footer

    modal = AddGameModal(cog, 3)
    assert [o.value for o in modal.days.options if o.default] == ["3"]
    modal.game._value = "  World of Warcraft Classic "
    modal.lfg._value = True
    modal.note._value = "raid tonight"
    modal.days._values = ["7"]
    i = interaction()
    i.guild.id = 1
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    await modal.on_submit(i)
    s = await one(db)
    assert s.game_key == "worldofwarcraftclassic" and s.lfg and s.note == "raid tonight" and s.source == "manual"
    assert s.expires_at - s.started_at == 7 * 86400
    assert "World of Warcraft Classic" in i.followup.send.await_args.args[0]


async def test_manual_entries_are_not_play_time(setup):
    bot, db, cog = setup
    t = time.time()
    await db.upsert_session(Session(1, 10, "gta", "GTA", None, False, "manual", t - 3 * 86400, t - 60))
    await db.expire_sessions()
    await db.upsert_session(Session(1, 11, "gta", "GTA", None, False, "manual", t - 3600, t + 86400))
    assert await db.play_entries(1, t - 7 * 86400, t + 1) == []
    recent = await db.recent_plays(1, t - 7 * 86400)
    assert [(r.user_id, round(r.last_played)) for r in recent] == [(10, round(t - 60))]  # real end, not capped
