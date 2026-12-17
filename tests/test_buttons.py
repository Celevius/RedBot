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
    i.response.edit_message = AsyncMock()
    return i


async def leave(cog, key, user_id=10):
    """Press Leave on a card, then "Remove me" in the confirmation."""
    i = interaction(user_id)
    await cog.handle_board_button(i, "leave", key)
    if "view" not in i.response.send_message.await_args.kwargs:
        return i  # e.g. "You're not on this card."
    assert "Remove yourself" in said(i)
    confirm = interaction(user_id)
    await cog.leave_game(confirm, key)
    return confirm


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
    i = await leave(cog, "worldofwarcraftclassic")
    assert await one(db) is None
    i = await leave(cog, "worldofwarcraftclassic", 11)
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

    await leave(cog, "worldofwarcraftclassic")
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

    await leave(cog, "worldofwarcraftclassic")
    assert [s.game_key for s in await db.user_sessions(1, 10)] == ["gta"]

    # Leaving a game you only played earlier hides it from "Last played".
    await db.delete_session(1, 10)
    assert [r.game_key for r in await db.recent_plays(1, week_ago())] == ["gta"]
    await leave(cog, "gta")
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
    # Dominik: a manual entry nobody confirmed is removed from the card when it ends (no "Played recently" trail).
    assert await db.recent_plays(1, t - 7 * 86400) == []


async def test_detected_play_replaces_the_manual_entry(setup):
    """Dominik: a game added by hand is listed as manual; once Discord detects it, the member becomes a normal
    detected player (and "Played recently" without 📌 after quitting)."""
    from redbot.cards import player_text

    bot, db, cog = setup
    cog._guild_only = AsyncMock(return_value=True)
    i = interaction()
    i.guild.id = 1
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    await cog.add_manual(i, "World of Warcraft Classic", False, None, 14)
    s = await one(db)
    assert "🕒 **Played recently:** <@10> 📌" in player_text([s]) and "Playing now" not in player_text([s])

    wow = discord.Activity(type=discord.ActivityType.playing, name="World of Warcraft Classic")
    m = SimpleNamespace(id=10, display_name="Dom", bot=False, guild=SimpleNamespace(id=1), activities=(wow,))
    await cog.update_from_presence(m)  # starts the game: playing now
    s = await one(db)
    assert s.source == "auto" and s.expires_at is None and not s.listed_until  # detected replaces manual
    assert "🟢 **Playing now:** <@10>" in player_text([s]) and "📌" not in player_text([s])

    await db.conn.execute("UPDATE sessions SET started_at = started_at - 600")  # played 10 minutes
    m.activities = ()
    await cog.update_from_presence(m)  # quits: "Played recently" like any detected player, no 📌
    assert await one(db) is None
    recent = await db.recent_plays(1, time.time() - 86400)
    assert [(r.user_id, r.game_key) for r in recent] == [(10, "worldofwarcraftclassic")]
    assert "📌" not in player_text([], recent)


async def test_adding_a_game_you_are_playing_keeps_you_live(setup):
    bot, db, cog = setup
    cog._guild_only = AsyncMock(return_value=True)
    wow = discord.Activity(type=discord.ActivityType.playing, name="World of Warcraft Classic")
    m = SimpleNamespace(id=10, display_name="Dom", bot=False, guild=SimpleNamespace(id=1), activities=(wow,))
    await cog.update_from_presence(m)
    i = interaction()
    i.guild.id = 1
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    await cog.add_manual(i, "World of Warcraft Classic", True, "raid", 7)
    s = await one(db)
    assert s.source == "auto" and s.lfg and s.note == "raid" and not s.listed_until
    assert "already shows you playing" in i.followup.send.await_args.args[0]
    await db.delete_auto_sessions_except(1, set())  # e.g. after a restart, they stopped meanwhile
    assert await one(db) is None


async def test_leave_asks_first(setup):
    bot, db, cog = setup
    await cog.handle_board_button(interaction(), "join", "worldofwarcraftclassic")
    i = interaction()
    await cog.handle_board_button(i, "leave", "worldofwarcraftclassic")
    assert "Remove yourself" in said(i) and await one(db) is not None  # nothing removed yet
    from redbot.cards import LeaveConfirm

    view = i.response.send_message.await_args.kwargs["view"]
    assert isinstance(view, LeaveConfirm)
    keep = interaction()
    await view.keep.callback(keep)
    assert await one(db) is not None


async def test_join_menu_on_also_played_joins_the_game(setup):
    from redbot.cards import JoinPick

    bot, db, cog = setup
    i = interaction()
    i.data = {"values": ["worldofwarcraftclassic"]}
    i.client.get_cog.return_value = cog
    await JoinPick().callback(i)
    assert (await one(db)).game_key == "worldofwarcraftclassic"


async def test_admin_removes_a_card_with_people_on_it(setup):
    """Dominik: admins can take a card off the board without it being empty."""
    bot, db, cog = setup
    t = time.time()
    await db.upsert_session(Session(1, 10, "gta", "GTA", None, False, "manual", t - 60, t + 86400))
    await db.upsert_session(Session(1, 11, "gta", "GTA", None, False, "auto", t - 600, None))
    await db.upsert_session(Session(1, 12, "worldofwarcraftclassic", "WoW", None, False, "auto", t - 7200, None))
    await db.upsert_session(Session(1, 12, "gta", "GTA", None, False, "auto", t - 3600, None))  # ends WoW -> recent
    await db.upsert_session(Session(1, 12, "worldofwarcraftclassic", "WoW", None, False, "auto", t - 60, None))
    i = interaction()
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    choices = await cog.board_card_autocomplete(i, "gt")
    assert [(c.name, c.value) for c in choices] == [("GTA", "gta")]
    await cog.board_remove(i, "gta", ignore=False)
    assert "Removed **GTA**" in i.followup.send.await_args.args[0] and "3 members" in i.followup.send.await_args.args[0]
    assert {s.game_key for s in await db.guild_sessions(1)} == {"worldofwarcraftclassic"}
    assert all(r.game_key != "gta" for r in await db.recent_plays(1, t - 86400))
    assert await db.get_dismissed(1, 11) == "gta"  # still in the game: doesn't come straight back
    assert not await db.is_ignored(1, "gta")
    bot.board.sync.assert_awaited_with(1)


async def test_admin_remove_can_also_ignore(setup):
    bot, db, cog = setup
    t = time.time()
    await db.upsert_session(Session(1, 10, "gta", "GTA", None, False, "manual", t - 60, t + 86400))
    i = interaction()
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    await cog.board_remove(i, "GTA", ignore=True)
    assert await db.is_ignored(1, "gta") and await db.guild_sessions(1) == []
    i.followup.send.reset_mock()
    await cog.board_remove(i, "GTA", ignore=False)
    assert "isn't on the board" in i.followup.send.await_args.args[0]


async def test_adding_a_game_without_store_link_offers_to_add_one(setup):
    """Dominik: when the game isn't on Steam, ask the member for the missing link."""
    from redbot.cards import AddLinkView

    bot, db, cog = setup
    i = interaction()
    i.guild.id = 1
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    await cog.add_manual(i, "World of Warcraft Classic", False, None, 1)
    assert "couldn't find **World of Warcraft Classic** on Steam" in i.followup.send.await_args.args[0]
    assert isinstance(i.followup.send.await_args.kwargs["view"], AddLinkView)

    i = interaction()
    await cog.member_game_link(i, "worldofwarcraftclassic", "battle.net")
    assert "https://" in said(i) and (await db.get_game("worldofwarcraftclassic")).store_url is None
    link = "https://shop.battle.net/wow-classic"
    i = interaction()
    await cog.member_game_link(i, "worldofwarcraftclassic", f" {link} ")
    game = await db.get_game("worldofwarcraftclassic")
    assert game.store_url == link and game.link_locked and "Thanks" in said(i)
    i = interaction()
    await cog.member_game_link(i, "worldofwarcraftclassic", "https://evil.example")
    assert "already links" in said(i) and (await db.get_game("worldofwarcraftclassic")).store_url == link

    i = interaction()
    i.guild.id = 1
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    await cog.add_manual(i, "World of Warcraft Classic", False, None, 1)
    assert "view" not in i.followup.send.await_args.kwargs  # has a link now: no question
