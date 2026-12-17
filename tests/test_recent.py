"""The board keeps games for a few days ("last played") and members can be on several games at once."""

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aiosqlite
import discord
import pytest

from redbot.board import BOARD_SLOTS, MAX_CARDS, BoardManager, board_games
from redbot.cards import render_card
from redbot.db import Database, Game, RecentPlay, Session


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "r.sqlite3"))
    await d.connect()
    yield d
    await d.close()


def sess(user, game, started, source="auto", expires=None, lfg=False):
    return Session(1, user, game.lower(), game, None, lfg, source, started, expires)


def week_ago():
    return time.time() - 7 * 86400


async def test_member_can_play_several_games(db):
    t = time.time()
    await db.upsert_session(sess(10, "GTA", t - 600))
    await db.upsert_session(sess(10, "WoW", t - 300, source="manual", expires=t + 3600))
    assert sorted(s.game_key for s in await db.user_sessions(1, 10)) == ["gta", "wow"]
    # A newly detected game ends the old detected one, but not the manual entry.
    await db.upsert_session(sess(10, "Valheim", t))
    assert sorted(s.game_key for s in await db.user_sessions(1, 10)) == ["valheim", "wow"]
    assert [r.game_key for r in await db.recent_plays(1, week_ago())] == ["gta"]


async def test_recent_plays_window_leave_ignore_and_opt_out(db):
    t = time.time()
    await db.upsert_session(sess(10, "GTA", t - 3600))
    await db.delete_session(1, 10)
    await db.upsert_session(sess(11, "GTA", t - 9 * 86400))
    await db.delete_auto_sessions_except(1, set(), ended_at=t - 8 * 86400)  # too long ago
    recent = await db.recent_plays(1, week_ago())
    assert [(r.user_id, r.game_key) for r in recent] == [(10, "gta")]
    assert recent[0].last_played == pytest.approx(t, abs=5)

    await db.hide_recent(1, 10, "gta")
    assert await db.recent_plays(1, week_ago()) == []
    await db.upsert_session(sess(10, "GTA", time.time() - 120))  # plays it again later: back on the board
    await db.delete_session(1, 10)
    await db.conn.execute("UPDATE board_hidden SET hidden_at = hidden_at - 10")
    assert len(await db.recent_plays(1, week_ago())) == 1

    await db.set_ignored(1, "gta", "GTA", True)
    assert await db.recent_plays(1, week_ago()) == []
    await db.set_ignored(1, "gta", "GTA", False)
    await db.set_auto_opt_out(1, 10, True)
    assert await db.recent_plays(1, week_ago()) == []


async def test_retention_setting_defaults_to_seven_days(db):
    assert await db.retention_days(1) == 7
    await db.set_setting(1, "board_retention_days", 0)
    assert await db.retention_days(1) == 0


async def test_old_sessions_table_is_migrated(tmp_path):
    path = str(tmp_path / "old.sqlite3")
    async with aiosqlite.connect(path) as conn:
        await conn.execute(
            "CREATE TABLE sessions (guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, game_key TEXT NOT NULL, "
            "game_name TEXT NOT NULL, note TEXT, lfg INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL, "
            "started_at REAL NOT NULL, expires_at REAL, PRIMARY KEY (guild_id, user_id))")
        await conn.execute("INSERT INTO sessions VALUES (1, 10, 'gta', 'GTA', NULL, 0, 'auto', 5, NULL)")
        await conn.commit()
    d = Database(path)
    await d.connect()
    assert [s.game_key for s in await d.user_sessions(1, 10)] == ["gta"]
    await d.upsert_session(sess(10, "WoW", time.time(), source="manual"))
    assert len(await d.user_sessions(1, 10)) == 2
    await d.close()


def test_card_shows_playing_now_and_last_played():
    game = Game("gta", "GTA", None, None, False, None)
    t = int(time.time())
    view = render_card(game, [sess(1, "GTA", t - 60)], [RecentPlay(2, "gta", "GTA", t - 7200)])
    text = str(view.to_components())
    assert "1 PLAYING NOW · 1 PLAYED RECENTLY" in text
    assert "🟢 **Playing now:** <@1>" in text
    assert "🕒 **Played recently:** <@2>" in text and "All players (2)" in text  # times are in "All players"

    only_recent = render_card(game, [], [RecentPlay(2, "gta", "GTA", t)])
    assert "PLAYING NOW" not in str(only_recent.to_components())


def test_board_order_most_played_first():
    t = time.time()
    games = board_games(
        [sess(1, "A", t), sess(5, "D", t)],
        [RecentPlay(2, "b", "B", t - 100), RecentPlay(3, "c", "C", t - 10), RecentPlay(4, "a", "A", t - 50),
         RecentPlay(6, "b", "B", t - 200), RecentPlay(7, "b", "B", t - 300)])
    # B: 3 players (all earlier), A: 2 (1 now), D: 1 now, C: 1 earlier
    assert [g.key for g in games] == ["b", "a", "d", "c"]
    assert [r.user_id for r in games[1].recent] == [4]


async def test_board_folds_extra_games_into_one_card(db):
    t = time.time()
    for i in range(MAX_CARDS + 3):
        await db.upsert_session(sess(100 + i, f"Game{i}", t - 3600))
    await db.delete_auto_sessions_except(1, set(), ended_at=t - 60)
    await db.set_board_channel(1, 99)
    channel = MagicMock(spec=discord.TextChannel)
    channel.send = AsyncMock(side_effect=[SimpleNamespace(id=n, edit=AsyncMock()) for n in range(1, 100)])
    client = MagicMock()
    client.get_channel.return_value = channel
    client.get_guild.return_value = None
    await BoardManager(client, db, 1).sync(1)
    messages = await db.board_messages(1)
    assert len(messages) == BOARD_SLOTS == MAX_CARDS + 2
    sent = [c.kwargs["view"].to_components() for c in channel.send.await_args_list]
    more = str(sent[0])  # "Also played" is the top message, "Add a game" the bottom one
    assert "Also played" in more and more.count("1 player") == 3
    assert more.count("board:join:") == 3 and "board:add" in str(sent[-1])


def test_also_played_has_join_buttons_and_a_menu_for_the_rest():
    from redbot.cards import MAX_ALSO_BUTTONS, render_also_played

    games = [(f"g{i}", f"Game {i}", 1, time.time()) for i in range(MAX_ALSO_BUTTONS + 5)]
    view = render_also_played(games)
    text = str(view.to_components())
    assert text.count("board:join:") == MAX_ALSO_BUTTONS and "board:joinpick" in text
    assert text.count("'value': 'g1") >= 5  # g10..g14 in the menu
    assert sum(1 for _ in view.walk_children()) <= 40  # Discord's component limit


async def test_old_one_message_per_game_board_shrinks_to_fixed_slots(db):
    await db.set_board_channel(1, 99)
    for i in range(15):  # board from before: one message per game
        await db.set_board_message(1, f"game{i}", 1000 + i, "v2:old")
    channel = MagicMock(spec=discord.TextChannel)
    channel.send = AsyncMock()
    partial = MagicMock(edit=AsyncMock(), delete=AsyncMock())
    channel.get_partial_message.return_value = partial
    client = MagicMock()
    client.get_channel.return_value = channel
    client.get_guild.return_value = None
    await BoardManager(client, db, 1).sync(1)
    channel.send.assert_not_awaited()  # the oldest messages are reused
    assert partial.delete.await_count == 15 - BOARD_SLOTS
    assert sorted(m for m, _ in (await db.board_messages(1)).values()) == list(range(1000, 1000 + BOARD_SLOTS))
