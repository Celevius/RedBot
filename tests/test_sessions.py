import time
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import discord
import pytest

from redbot.cogs.sessions import Sessions
from redbot.db import Database
from redbot.planner import render_calendar, render_session_card

TZ = ZoneInfo("Europe/Berlin")


@pytest.fixture
async def setup(tmp_path):
    db = Database(str(tmp_path / "p.sqlite3"))
    await db.connect()
    bot = MagicMock()
    bot.db = db
    bot.config.timezone = "Europe/Berlin"
    bot.config.session_reminder_minutes = 15
    bot.get_guild.return_value = None
    cog = Sessions(bot)
    cog.sync_calendar = AsyncMock()
    yield bot, db, cog
    await db.close()


async def planned(db, organizer=10, starts_in=3600, slots=None, created_ago=86400):
    s = await db.create_planned(1, organizer, "wow", "World of Warcraft", "raid", time.time() + starts_in,
                                time.time() + starts_in + 7200, slots)
    await db.conn.execute("UPDATE planned_sessions SET created_at = ? WHERE id = ?", (time.time() - created_ago, s.id))
    await db.conn.commit()
    return await db.get_planned(s.id)


def interaction(user_id=20, admin=False):
    i = MagicMock()
    i.guild_id = 1
    i.user.id = user_id
    i.user.guild_permissions = discord.Permissions(manage_guild=admin)
    i.user.display_name = f"user{user_id}"
    i.response.send_message = AsyncMock()
    i.response.edit_message = AsyncMock()
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    return i


async def test_organizer_is_signed_up(setup):
    _, db, _ = setup
    s = await planned(db)
    assert await db.signups(s.id) == {"going": [10], "maybe": []}


async def test_sign_up_maybe_and_out(setup):
    _, db, cog = setup
    s = await planned(db)
    await cog.handle_session_button(interaction(), "going", s.id)
    assert (await db.signups(s.id))["going"] == [10, 20]
    await cog.handle_session_button(interaction(), "maybe", s.id)
    assert await db.signups(s.id) == {"going": [10], "maybe": [20]}
    i = interaction()
    await cog.handle_session_button(i, "out", s.id)
    assert await db.signups(s.id) == {"going": [10], "maybe": []}
    i.response.edit_message.assert_awaited()  # the card updates in place
    cog.sync_calendar.assert_awaited_with(1)


async def test_full_session_refuses_more_players(setup):
    _, db, cog = setup
    s = await planned(db, slots=1)
    i = interaction()
    await cog.handle_session_button(i, "going", s.id)
    assert "full" in i.response.send_message.await_args.args[0]
    assert (await db.signups(s.id))["going"] == [10]


async def test_only_organizer_or_admin_can_cancel(setup):
    bot, db, cog = setup
    bot.get_user.return_value = None
    bot.fetch_user = AsyncMock(side_effect=discord.NotFound(MagicMock(status=404), "x"))
    s = await planned(db)
    i = interaction(user_id=20)
    await cog.handle_session_button(i, "cancel", s.id)
    assert "Only the organizer" in i.response.send_message.await_args.args[0]
    assert (await db.get_planned(s.id)).status == "planned"
    await cog.handle_session_button(interaction(user_id=30, admin=True), "cancel", s.id)
    assert (await db.get_planned(s.id)).status == "cancelled"
    assert await db.upcoming_planned(1) == []


async def test_plan_needs_a_sessions_channel_and_a_valid_time(setup):
    bot, db, cog = setup
    i = interaction()
    await cog.plan(i, "WoW", "Friday 20:00", None, None, None)
    assert "/redbot sessions channel" in i.response.send_message.await_args.args[0]
    await db.set_setting(1, "sessions_channel_id", 55)
    i = interaction()
    await cog.plan(i, "WoW", "someday", None, None, None)
    assert "someday" in i.response.send_message.await_args.args[0]


async def test_plan_creates_session(setup):
    bot, db, cog = setup
    await db.set_setting(1, "sessions_channel_id", 55)
    game = MagicMock(game_key="wow", display_name="World of Warcraft")
    bot.resolver.resolve = AsyncMock(return_value=game)
    i = interaction()
    await cog.plan(i, "wow", "in 3h", "raid", 5, 3)
    (s,) = await db.upcoming_planned(1)
    assert (s.game_name, s.organizer_id, s.slots, s.note) == ("World of Warcraft", 20, 5, "raid")
    assert s.ends_at - s.starts_at == 3 * 3600
    assert "<#55>" in i.followup.send.await_args.args[0]


async def test_reminder_pings_signed_up_members_once(setup, monkeypatch):
    bot, db, cog = setup
    s = await planned(db, starts_in=600)  # starts in 10 min, reminder window is 15
    await db.set_signup(s.id, 20, "maybe")
    await db.set_setting(1, "sessions_channel_id", 55)
    channel = MagicMock()
    channel.id = 55
    channel.send = AsyncMock(return_value=MagicMock(id=999))
    monkeypatch.setattr("redbot.cogs.sessions.get_text_channel", AsyncMock(return_value=channel))
    await cog._send_reminders()
    await cog._send_reminders()
    assert channel.send.await_count == 1
    text = channel.send.await_args.args[0]
    assert "<@10>" in text and "Maybe: <@20>" in text
    assert (await db.get_planned(s.id)).reminder_message_id == 999


async def test_no_reminder_for_sessions_planned_at_short_notice(setup, monkeypatch):
    bot, db, cog = setup
    s = await planned(db, starts_in=600, created_ago=60)
    get_channel = AsyncMock()
    monkeypatch.setattr("redbot.cogs.sessions.get_text_channel", get_channel)
    await cog._send_reminders()
    get_channel.assert_not_awaited()
    assert (await db.get_planned(s.id)).reminded


async def test_calendar_lists_who_is_coming():
    from redbot.db import PlannedSession
    now = 1_797_000_000.0  # a fixed moment
    def mk(i, offset, note=None):
        return PlannedSession(i, 1, 10, "wow", f"Game {i}", note, now + offset, now + offset + 7200, 5, "planned",
                              False, None, None, None, now)
    sessions = [mk(1, -600), mk(2, 3600, "raid"), mk(3, 86400), mk(4, 20 * 86400)]
    signups = {1: {"going": [10], "maybe": []}, 2: {"going": [10, 11, 12, 13, 14], "maybe": [15]},
               3: {"going": [], "maybe": []}}
    text = str(render_calendar(sessions, signups, now, TZ).to_components())
    assert "🔴 now" in text and "Game 2" in text and "5/5 going · **full**" in text and "raid" in text
    assert "✅ <@10> <@11> <@12> <@13> <@14>  ·  🤔 <@15>" in text  # everyone, clickable
    assert "nobody yet" in text and "1 more session later" in text and "Game 4" not in text.split("Who")[1].split("cal:pick")[0]
    assert "attachment://calendar.png" in text
    many = {2: {"going": list(range(100, 130)), "maybe": []}}
    assert "+15" in str(render_calendar(sessions, many, now, TZ).to_components())
    empty = str(render_calendar([], {}, now, TZ).to_components())
    assert "Nothing planned yet" in empty


def test_calendar_picture():
    from redbot.calendar_image import CalendarEntry, game_colour, render_calendar_png
    now = 1_797_000_000.0
    entries = [CalendarEntry(now + h * 3600, now + h * 3600 + 7200, "wow", "World of Warcraft", 4, 5)
               for h in (-1, 24, 25, 26, 27, 28)]  # one running, 5 on the same day (3 shown + "more")
    png = render_calendar_png(entries, now, TZ)
    assert png.startswith(b"\x89PNG") and len(png) < 500_000
    from PIL import Image
    import io
    assert Image.open(io.BytesIO(png)).width == 1120
    assert game_colour("wow") == game_colour("wow")


async def test_session_card_buttons():
    from redbot.db import PlannedSession
    now = time.time()
    s = PlannedSession(7, 1, 10, "wow", "WoW", None, now + 3600, now + 7200, None, "planned", False, None, None,
                       None, now)
    ids = str(render_session_card(s, None, {"going": [10], "maybe": []}, {}, now, True).to_components())
    assert "ps:going:7" in ids and "ps:cancel:7" in ids
    ids = str(render_session_card(s, None, {"going": [10], "maybe": []}, {}, now, False).to_components())
    assert "ps:cancel:7" not in ids
    s.status = "cancelled"
    text = str(render_session_card(s, None, {}, {}, now, True).to_components())
    assert "CANCELLED" in text and "ps:going" not in text
