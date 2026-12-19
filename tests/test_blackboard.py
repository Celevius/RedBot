"""Blackboard: notes, I'm in / Leave / Remove, Steam prices, the button staying at the bottom, and Plan event
turning a note into an event with everyone signed up. Runs on a real RedBot (real database and cogs)."""

import sys
import time
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from redbot import prices as prices_module
from redbot.blackboard import NoteValues, PinModal, parse_players, price_line, render_footer, render_note
from redbot.db import BlackboardNote, Game
from redbot.plan_form import FormValues

from test_integration import bot  # noqa: F401  (the real-bot fixture)

DRG = "https://store.steampowered.com/app/548430/"


def note(**kw) -> BlackboardNote:
    values = dict(id=7, guild_id=1, game_key="drg", game_name="Deep Rock Galactic", author_id=10,
                  time_frame="This weekend", players=4, note="Fresh save", created_at=0.0,
                  expires_at=time.time() + 86400, message_id=None, prices={}, prices_checked_at=None)
    values.update(kw)
    return BlackboardNote(**values)


def texts(view) -> str:
    return str(view.to_components())


def test_note_shows_game_when_players_who_and_buttons():
    game = Game("drg", "Deep Rock Galactic", "https://icon.png", DRG, False, None)
    view = render_note(note(), game, [10, 20])
    text = texts(view)
    assert "LOOKING FOR PLAYERS" in text and "pinned by <@10>" in text
    assert f"[Deep Rock Galactic]({DRG})" in text and "This weekend" in text
    assert "2 of 4 · 2 more wanted" in text and "<@10> <@20>" in text and "Fresh save" in text
    assert "📝 Fresh save" in text and "„" not in text  # Dominik: no quotation marks around the note
    assert "https://icon.png" in text
    for action in ("join", "plan", "leave", "remove"):
        assert f"bb:{action}:7" in text
    full = texts(render_note(note(players=2), game, [10, 20]))
    assert "READY TO PLAN" in full and "enough to play" in full


def test_note_without_time_frame_or_picture():
    text = texts(render_note(note(time_frame=None, note=None), None, [10]))
    assert "open, let's find a time" in text and "📝" not in text


def test_price_line_shows_euro_and_pound_and_sales():
    assert price_line({}) is None
    assert price_line({"DE": {"final": "19,99€"}, "GB": {"final": "£15.99"}}) == "💶 Steam: 19,99€ · £15.99"
    sale = price_line({"DE": {"final": "14,99€", "initial": "29,99€", "discount": 50},
                       "GB": {"final": "£12.49", "initial": "£24.99", "discount": 50}})
    assert "-50%" in sale and "14,99€ · £12.49" in sale and "29,99€ · £24.99" in sale
    assert "Free" in price_line({"DE": {"free": True}, "GB": {"free": True}})
    assert "no price yet" in price_line({"DE": {}, "GB": {}})


def test_footer_has_pin_and_mine():
    text = texts(render_footer())
    assert "bb:pin" in text and "bb:mine" in text and "Pin a note" in text


async def test_pin_form_fits_discord_limits():
    modal = PinModal(MagicMock(), NoteValues(players="4"))
    assert len(modal.children) == 4
    # Dominik: the player count is typed, not a dropdown, and may stay empty
    assert isinstance(modal.players, discord.ui.TextInput) and not modal.players.required
    assert modal.players.default == "4" and PinModal(MagicMock()).players.default is None


@pytest.mark.parametrize("text,players", [("", 0), (" 4 ", 4), ("2", 2), ("50", 50)])
def test_parse_players(text, players):
    assert parse_players(text) == players


@pytest.mark.parametrize("text", ["1", "0", "51", "four", "-3", "3.5"])
def test_parse_players_rejects_nonsense(text):
    with pytest.raises(ValueError):
        parse_players(text)


def test_note_without_a_player_count():
    text = texts(render_note(note(players=0), None, [10, 20, 30]))
    assert "3 in · any number welcome" in text and "READY TO PLAN" not in text and "⚪" not in text


# ---------------------------------------------------------------- on the real bot
def interaction(user_id=10, admin=False):
    i = MagicMock()
    i.guild_id = 1
    i.user.id = user_id
    i.user.guild_permissions = discord.Permissions(manage_guild=admin)
    i.locale = discord.Locale.british_english
    for name in ("send_message", "edit_message", "send_modal", "defer"):
        setattr(i.response, name, AsyncMock())
    i.followup.send = AsyncMock()
    return i


def said(i) -> str:
    call = i.response.send_message.await_args or i.followup.send.await_args
    return call.args[0] if call.args else call.kwargs.get("content", "")


class FakeChannel:
    def __init__(self):
        self.id = 55
        self.mention = "<#55>"
        self.sent = []      # (message id, kwargs)
        self.deleted = []
        self.edits = []
        self.next_id = 1000

    async def send(self, **kwargs):
        self.next_id += 1
        msg = MagicMock(id=self.next_id)
        msg.edit = AsyncMock()
        self.sent.append((msg.id, kwargs))
        return msg

    def get_partial_message(self, message_id):
        msg = MagicMock(id=message_id)

        async def delete():
            self.deleted.append(message_id)

        async def edit(**kwargs):
            self.edits.append((message_id, kwargs))
        msg.delete, msg.edit = delete, edit
        return msg

    async def fetch_message(self, message_id):
        if message_id in self.deleted:
            raise discord.NotFound(MagicMock(status=404), "gone")
        return MagicMock(id=message_id)


@pytest.fixture
def bb(bot, monkeypatch):  # noqa: F811
    cog = bot.get_cog("Blackboard")
    channel = FakeChannel()
    monkeypatch.setattr(sys.modules[type(cog).__module__], "get_text_channel", AsyncMock(return_value=channel))

    async def resolve(name, *a, **k):
        store = DRG if name == "Deep Rock Galactic" else None
        game = Game(name.lower().replace(" ", ""), name, None, store, False, 0)
        await bot.db.save_game(game)
        return game
    bot.resolver = MagicMock(resolve=AsyncMock(side_effect=resolve))
    bot.http_session = MagicMock()
    prices = {"DE": {"final": "14,99€", "initial": "29,99€", "discount": 50},
              "GB": {"final": "£12.49", "initial": "£24.99", "discount": 50}}
    monkeypatch.setattr(prices_module, "lookup_steam_price",
                        AsyncMock(side_effect=lambda session, appid, country: prices[country]))
    cog.channel = channel
    return cog


async def pin(bb, game="Deep Rock Galactic", players="3", user=10):
    i = interaction(user)
    await bb.pin(i, NoteValues(game, "This weekend", players, "any level"))
    return i


async def test_pin_needs_a_channel(bot, bb):  # noqa: F811
    i = await pin(bb)
    assert "no blackboard channel" in said(i)
    assert await bot.db.guild_notes(1) == []


async def test_pin_posts_a_loud_note_then_moves_the_button_to_the_bottom(bot, bb):  # noqa: F811
    await bot.db.set_setting(1, "blackboard_channel_id", 55)
    await bot.db.set_setting(1, "blackboard_footer_id", 900)
    i = await pin(bb)
    (note_id, note_kw), (footer_id, footer_kw) = bb.channel.sent
    assert note_kw["silent"] is False  # Dominik: members get notified of a new note
    assert note_kw["allowed_mentions"].users is False  # ...but nobody is pinged
    assert "bb:join:" in texts(note_kw["view"]) and "-50%" in texts(note_kw["view"])
    # Dominik picked the flat picture strip: every note has the same 1200x300 picture, with the sale badge
    from PIL import Image
    import io
    picture = note_kw["file"]
    assert Image.open(io.BytesIO(picture.fp.getvalue())).size == (1200, 300)
    assert f"attachment://{picture.filename}" in texts(note_kw["view"])
    assert footer_kw["silent"] is True and "bb:pin" in texts(footer_kw["view"])
    assert bb.channel.deleted == [900]  # the old button message is gone, the new one is the newest
    assert await bot.db.get_setting(1, "blackboard_footer_id") == footer_id
    [n] = await bot.db.guild_notes(1)
    assert n.message_id == note_id and await bot.db.note_joins(n.id) == [10]
    assert n.expires_at - n.created_at == pytest.approx(21 * 86400, abs=5)
    assert "Pinned your note" in said(i)


async def test_open_note_and_a_typo_in_the_player_count(bot, bb):  # noqa: F811
    await bot.db.set_setting(1, "blackboard_channel_id", 55)
    i = await pin(bb, players="lots")
    assert "isn't a player count" in said(i) and await bot.db.guild_notes(1) == []
    view = i.response.send_message.await_args.kwargs["view"]
    i2 = interaction()
    await view.fix.callback(i2)
    assert i2.response.send_modal.await_args.args[0].players.default == "lots"  # nothing to retype
    await pin(bb, players="")
    [n] = await bot.db.guild_notes(1)
    assert n.players == 0
    bb._dm = AsyncMock(return_value=True)
    i = interaction(20)
    await bb.handle_button(i, "join", n.id)
    assert "enough players" not in said(i) and "(2 in)" in bb._dm.await_args.args[1]


async def test_join_leave_and_remove(bot, bb):  # noqa: F811
    await bot.db.set_setting(1, "blackboard_channel_id", 55)
    await pin(bb, players="2")
    [n] = await bot.db.guild_notes(1)
    bb._dm = AsyncMock(return_value=True)
    i = interaction(20)
    await bb.handle_button(i, "join", n.id)
    assert "You're in" in said(i) and "enough players" in said(i)
    # Dominik: whoever pinned it hears about it, to get talking
    assert bb._dm.await_args.args[0] == 10 and "<@20> is in" in bb._dm.await_args.args[1]
    assert "2 of 2" in bb._dm.await_args.args[1] and f"/55/{n.message_id}" in bb._dm.await_args.args[1]
    assert await bot.db.note_joins(n.id) == [10, 20]
    assert "READY TO PLAN" in texts(bb.channel.edits[-1][1]["view"])
    i = interaction(20)
    await bb.handle_button(i, "join", n.id)
    assert "already in" in said(i) and bb._dm.await_count == 1
    i = interaction(10)
    await bb.handle_button(i, "leave", n.id)
    assert "You pinned this note" in said(i)
    i = interaction(20)
    await bb.handle_button(i, "leave", n.id)
    assert await bot.db.note_joins(n.id) == [10]
    i = interaction(20)
    await bb.handle_button(i, "remove", n.id)
    assert "Only whoever pinned" in said(i)
    i = interaction(30, admin=True)
    await bb.handle_button(i, "remove", n.id)
    await bb.remove(i, n.id)
    assert await bot.db.get_note(n.id) is None and n.message_id in bb.channel.deleted


async def test_plan_event_signs_everyone_up_and_takes_the_note_down(bot, bb, monkeypatch):  # noqa: F811
    await bot.db.set_setting(1, "blackboard_channel_id", 55)
    await pin(bb)
    [n] = await bot.db.guild_notes(1)
    await bot.db.set_note_join(n.id, 20, True)
    sessions = bot.get_cog("Sessions")

    i = interaction(30)
    await bb.handle_button(i, "plan", n.id)
    assert "I'm in" in said(i)  # only people on the note plan it
    i = interaction(20)
    await bb.handle_button(i, "plan", n.id)
    assert "no events channel" in said(i)

    await bot.db.set_setting(1, "sessions_channel_id", 66)
    await bot.db.set_user_timezone(20, "Europe/London")
    monkeypatch.setattr(sessions, "open_picker", AsyncMock())
    i = interaction(20)
    await bb.handle_button(i, "plan", n.id)
    values = sessions.open_picker.await_args.args[1]
    assert values.game == "Deep Rock Galactic" and values.note == "any level" and values.note_id == n.id

    # The member picks a date and saves: the event exists, everyone from the note is Going, note is gone.
    monkeypatch.setattr(sessions, "sync_calendar", AsyncMock())
    monkeypatch.setattr(sessions, "_create_event", AsyncMock(return_value=""))
    monkeypatch.setattr(bb, "_dm", AsyncMock(return_value=True))
    when = (datetime.now() + timedelta(days=2)).replace(hour=20, minute=0, second=0, microsecond=0)
    values.day, values.time = when.date().isoformat(), "20:00"
    i = interaction(20)
    await sessions.plan_from_form(i, values)
    [s] = await bot.db.upcoming_planned(1)
    signups = await bot.db.signups(s.id)
    assert sorted(signups["going"]) == [10, 20] and s.organizer_id == 20
    assert bb._dm.await_count == 1 and bb._dm.await_args.args[0] == 10
    assert await bot.db.get_note(n.id) is None and n.message_id in bb.channel.deleted
    assert "signed up as Going" in i.followup.send.await_args.args[0]


async def test_first_planner_is_asked_their_time_zone_and_keeps_the_note(bot, bb):  # noqa: F811
    await bot.db.set_setting(1, "blackboard_channel_id", 55)
    await bot.db.set_setting(1, "sessions_channel_id", 66)
    await pin(bb)
    [n] = await bot.db.guild_notes(1)
    i = interaction(10)
    await bb.handle_button(i, "plan", n.id)
    view = i.response.send_message.await_args.kwargs["view"]
    assert view.form_values.note_id == n.id and view.form_values.game == "Deep Rock Galactic"


async def test_loop_expires_notes_refreshes_prices_and_restores_the_button(bot, bb, caplog):  # noqa: F811
    await bot.db.set_setting(1, "blackboard_channel_id", 55)
    await pin(bb)
    await pin(bb, game="Valheim")
    old, fresh = await bot.db.guild_notes(1)
    await bot.db.conn.execute("UPDATE blackboard_notes SET expires_at = ? WHERE id = ?", (time.time() - 1, old.id))
    await bot.db.conn.commit()
    footer = await bot.db.get_setting(1, "blackboard_footer_id")
    bb.channel.deleted.append(footer)  # someone deleted the button message
    await bb.loop.coro(bb)
    assert "Blackboard loop failed" not in caplog.text
    assert [n.id for n in await bot.db.guild_notes(1)] == [fresh.id]
    assert old.message_id in bb.channel.deleted
    assert await bot.db.get_setting(1, "blackboard_footer_id") != footer


async def test_moving_the_blackboard_reposts_the_notes(bot, bb):  # noqa: F811
    await bot.db.set_setting(1, "blackboard_channel_id", 54)
    await pin(bb)
    i = interaction(admin=True)
    target = MagicMock(id=55)
    old = MagicMock(id=54)
    module = sys.modules[type(bb).__module__]
    module.get_text_channel.return_value = old
    old.get_partial_message.return_value.delete = AsyncMock()
    module.check_channel = AsyncMock(return_value=(bb.channel, None))
    try:
        await bb.configure_channel(i, target)
    finally:
        from redbot.cogs import sessions
        module.check_channel = sessions.check_channel
    assert old.get_partial_message.return_value.delete.await_count == 2  # the note and the button message
    assert await bot.db.get_setting(1, "blackboard_channel_id") == 55
    kinds = ["bb:pin" in texts(kw["view"]) for _, kw in bb.channel.sent]
    assert kinds[-2:] == [False, True]  # note again, then the button at the bottom
    assert "now lives in" in i.followup.send.await_args.args[0]


async def test_old_blackboard_less_database_gets_the_new_tables(tmp_path):
    from redbot.db import Database
    db = Database(str(tmp_path / "x.sqlite3"))
    await db.connect()
    n = await db.add_note(1, "drg", "Deep Rock Galactic", 10, None, 4, None, time.time() + 60)
    await db.update_note(n.id, prices={"DE": {"final": "1€"}})
    assert (await db.get_note(n.id)).prices == {"DE": {"final": "1€"}}
    assert await db.set_note_join(n.id, 10, True) is False  # the author is already in
    await db.close()


def test_form_values_carry_the_note_through_the_picker():
    from zoneinfo import ZoneInfo
    from redbot.plan_form import DatePicker
    today = datetime.now().date()
    picker = DatePicker(MagicMock(), FormValues(game="X", note_id=5, day=(today + timedelta(days=1)).isoformat()),
                        ZoneInfo("Europe/Berlin"), today, set())
    assert picker.picked_values().note_id == 5
