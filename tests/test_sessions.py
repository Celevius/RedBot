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


async def planned(db, organizer=10, starts_in=3600, slots=None, created_ago=86400, remind=False):
    s = await db.create_planned(1, organizer, "wow", "World of Warcraft", "raid", time.time() + starts_in,
                                time.time() + starts_in + 7200, slots, remind=remind)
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
    i.response.send_modal = AsyncMock()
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
    assert "/redbot events channel" in i.response.send_message.await_args.args[0]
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


async def test_reminder_is_a_dm_to_signed_up_members_once(setup, monkeypatch):
    bot, db, cog = setup
    s = await planned(db, starts_in=600, remind=True)  # starts in 10 min, reminder window is 15
    await db.set_signup(s.id, 20, "maybe")
    await db.set_signup(s.id, 30, "cant")
    await db.set_setting(1, "sessions_channel_id", 55)
    get_channel = AsyncMock()
    monkeypatch.setattr("redbot.cogs.sessions.get_text_channel", get_channel)
    sent = {}

    async def dm(uid, text):
        sent[uid] = text
        return True
    cog._dm = dm
    await cog._send_reminders()
    await cog._send_reminders()
    assert set(sent) == {10, 20}  # going + maybe, not "can't make it"
    assert "World of Warcraft" in sent[10] and "<#55>" in sent[10] and "maybe" not in sent[10]
    assert "You said maybe" in sent[20]
    get_channel.assert_not_awaited()  # nothing posted in the channel, so nobody else gets pinged
    assert (await db.get_planned(s.id)).reminded


async def test_no_reminder_unless_the_organizer_asked_for_one(setup):
    bot, db, cog = setup
    s = await planned(db, starts_in=600)
    cog._dm = AsyncMock(return_value=True)
    await cog._send_reminders()
    cog._dm.assert_not_awaited()
    assert not (await db.get_planned(s.id)).remind


async def test_closed_dms_do_not_stop_the_other_reminders(setup):
    bot, db, cog = setup
    s = await planned(db, starts_in=600, remind=True)
    await db.set_signup(s.id, 20, "going")
    user = MagicMock()
    user.send = AsyncMock(side_effect=[discord.Forbidden(MagicMock(status=403), "Cannot send messages"), None])
    bot.get_user.return_value = user
    await cog._send_reminders()
    assert user.send.await_count == 2


async def test_no_reminder_for_sessions_planned_at_short_notice(setup):
    bot, db, cog = setup
    s = await planned(db, starts_in=600, created_ago=60, remind=True)
    cog._dm = AsyncMock(return_value=True)
    await cog._send_reminders()
    cog._dm.assert_not_awaited()
    assert (await db.get_planned(s.id)).reminded


async def test_reminder_choice_is_saved_and_shown(setup):
    bot, db, cog = setup
    await db.set_setting(1, "sessions_channel_id", 55)
    bot.resolver.resolve = AsyncMock(return_value=MagicMock(game_key="wow", display_name="World of Warcraft"))
    i = interaction()
    await cog.plan(i, "wow", "in 3h", None, None, None, remind=True)
    (s,) = await db.upcoming_planned(1)
    assert s.remind
    assert "DM" in i.followup.send.await_args.args[0]
    i = interaction()
    await cog.plan(i, "wow", "in 4h", None, None, None)
    assert "DM" not in i.followup.send.await_args.args[0]


async def test_old_database_gets_the_reminder_column(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.sqlite3")
    db = Database(path)
    await db.connect()
    await db.close()
    with sqlite3.connect(path) as conn:  # make it look like a database from before this release
        conn.execute("ALTER TABLE planned_sessions DROP COLUMN remind")
    conn.close()
    db = Database(path)
    await db.connect()
    cursor = await db.conn.execute("PRAGMA table_info(planned_sessions)")
    cols = [row[1] for row in await cursor.fetchall()]
    await db.close()
    assert "remind" in cols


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
    assert "nobody yet" in text and "1 more event later" in text and "Game 4" not in text.split("Who")[1].split("cal:pick")[0]
    assert "attachment://calendar.png" in text
    # times are Discord timestamps, so every member sees their own time zone
    assert f"<t:{int(now + 3600)}:t>" in text and "your own time zone" in text
    # the shared menu is plain text (no per-member times), so it shows no clock time at all
    import re as _re
    labels = _re.findall(r"'label': '([^']*Game \d[^']*)'", text)
    assert labels and not any(_re.search(r"\d\d:\d\d", label) for label in labels)
    private = str(render_calendar(sessions, signups, now, ZoneInfo("Europe/London"), private=True).to_components())
    assert "London time ·" in private
    assert _re.search(r"'label': '\w{3} \d\d\.\d\d\. \d\d:\d\d · Game 2", private)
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
    # Day list: one full-width row per day, so a day with events (up to 3 + "+N more") makes the picture taller.
    empty = Image.open(io.BytesIO(render_calendar_png([], now, TZ)))
    one = Image.open(io.BytesIO(render_calendar_png(entries[:2], now, TZ)))
    busy = Image.open(io.BytesIO(png))
    assert empty.width == one.width == busy.width == 1120
    assert empty.height < one.height < busy.height
    more = entries + [CalendarEntry(now + 29 * 3600, now + 30 * 3600, "wow", "World of Warcraft", 1, None)]
    assert Image.open(io.BytesIO(render_calendar_png(more, now, TZ))).height == busy.height  # still 3 + "+N more"
    # Rows show only the day number; the month is the title, and a new month inside the two weeks gets its own heading.
    from datetime import datetime
    same_month = render_calendar_png([], datetime(2026, 12, 16, 12, tzinfo=TZ).timestamp(), TZ)
    two_months = render_calendar_png([], datetime(2026, 12, 30, 12, tzinfo=TZ).timestamp(), TZ)
    assert Image.open(io.BytesIO(two_months)).height > Image.open(io.BytesIO(same_month)).height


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


def picker(values=None, today=None, busy=(), tz=TZ, error=None):
    from datetime import date
    from types import SimpleNamespace
    from redbot.plan_form import DatePicker, FormValues
    return DatePicker(SimpleNamespace(tz=TZ), values or FormValues(), tz, today or date(2026, 12, 18), set(busy),
                      error)


def selects(view):
    return [c for c in view.walk_children() if isinstance(c, discord.ui.Select)]


def test_date_picker_offers_twelve_months_days_hours_and_minutes():
    """Dominik picked design C: a calendar picker first, nothing typed, any day in the next 12 months."""
    from datetime import date
    view = picker()
    month, day, hour, minute = selects(view)  # Dominik: ONE day menu
    assert [o.label for o in month.options][:2] == ["December 2026", "January 2027"] and len(month.options) == 12
    assert month.options[-1].label == "November 2027"
    assert day.options[0].label == "18 · Friday · today"  # 1-17 December have passed, the rest fits
    assert [o.value for o in day.options][-1] == "2026-12-31"
    # Dominik: 24-hour clock only, no am/pm
    assert [o.label for o in hour.options] == [f"{h} hr" for h in range(24)]  # Dominik: just the hour
    assert [o.value for o in hour.options if o.default] == ["20"]
    assert [o.label for o in minute.options] == [f"{m} min" for m in range(0, 60, 5)]  # Dominik: 5-min steps
    assert not any(o.label.endswith(("am", "pm", "noon", "midnight")) for sel in selects(view) for o in sel.options)
    (go,) = [c for c in view.walk_children() if isinstance(c, discord.ui.Button) and "Next" in (c.label or "")]
    assert go.disabled  # no day picked yet
    assert view.png()[:4] == b"\x89PNG" and "attachment://month.png" in str(view.to_components())



async def test_day_menu_switches_to_the_rest_of_a_long_month():
    """A Discord menu holds 25 entries; Dominik picked one day menu with a "More days" entry."""
    from datetime import date
    from redbot.plan_form import FormValues
    july = picker(today=date(2027, 6, 30))
    july.month = date(2027, 7, 1)
    july.build()
    day = selects(july)[1]
    assert len(selects(july)) == 4 and len(day.options) == 25
    assert day.options[23].value == "2027-07-24" and day.options[24].label == "More days: 25-31 →"
    i = interaction()
    i.data = {"values": ["more"]}
    await july._on_day(i)
    day = selects(july)[1]
    assert day.options[0].label == "← Back to 1-24" and [o.value for o in day.options][1:] == [
        f"2027-07-{n}" for n in range(25, 32)]
    i.data = {"values": ["2027-07-28"]}
    await july._on_day(i)
    assert july.picked == date(2027, 7, 28) and july.more  # stays on the second view, picked one marked
    assert [o.value for o in selects(july)[1].options if o.default] == ["2027-07-28"]
    i.data = {"values": ["back"]}
    await july._on_day(i)
    assert selects(july)[1].options[-1].value == "more" and july.picked == date(2027, 7, 28)
    # reopened for a late day (Change date or time): starts on the second view
    late = picker(FormValues(day="2027-07-30"), today=date(2027, 6, 30))
    assert late.more and any(o.default for o in selects(late)[1].options)
    assert all(len(sel.options) <= 25 for sel in selects(late))


async def test_date_picker_redraws_on_each_pick_and_catches_a_past_time():
    from datetime import date, datetime, timedelta
    from unittest.mock import patch
    view = picker(today=datetime.now(TZ).date())
    i = interaction()
    i.data = {"values": [view.months[6].isoformat()]}
    await view._on_month(i)
    assert i.response.edit_message.await_args.kwargs["attachments"][0].filename == "month.png"
    day = view.month.replace(day=14)
    i.data = {"values": [day.isoformat()]}
    await view._on_day(i)
    assert view.picked == day and "Picked: **" in str(view.to_components()) and str(day.year) in str(
        view.to_components())
    # today, an hour that has passed: refused in the picker, no form opens
    now = datetime.now(TZ)
    if now.hour >= 1:
        past = picker(today=now.date())
        past.picked, past.hour, past.minute = now.date(), now.hour - 1, 0
        j = interaction()
        await past._on_next(j)
        j.response.send_modal.assert_not_awaited()
        assert "already passed" in str(past.to_components())


async def test_next_opens_the_short_form_with_the_note_back():
    from datetime import datetime, timedelta
    from redbot.plan_form import FormValues, PlanModal
    day = (datetime.now(TZ) + timedelta(days=200)).date()
    view = picker(FormValues(game="WoW", day=day.isoformat(), time="21:15", hours="9"), today=datetime.now(TZ).date())
    i = interaction()
    await view._on_next(i)
    modal = i.response.send_modal.await_args.args[0]
    assert isinstance(modal, PlanModal)
    data = modal.to_components()
    assert len(data) == 5 and data[0]["type"] == 10 and "21:15" in data[0]["content"]
    assert str(day.year) in data[0]["content"]  # spelled out: weekday, day, month, year
    text = str(data)
    assert "Note" in text and "9 hours" in text and "Reminder" in text and "'value': 'WoW'" in text
    assert modal.values().day == day.isoformat() and modal.values().time == "21:15"


async def test_form_with_a_past_time_offers_fix_it(setup):
    from redbot.plan_form import DatePicker, FixItView, FormValues
    from datetime import datetime, timedelta
    bot, db, cog = setup
    await db.set_setting(1, "sessions_channel_id", 55)
    yesterday = (datetime.now(TZ) - timedelta(days=1)).date().isoformat()
    i = interaction()
    await cog.plan_from_form(i, FormValues(game="WoW", day=yesterday, time="10:00", note="raid", slots="5"))
    kwargs = i.response.send_message.await_args.kwargs
    assert "Nothing was saved" in i.response.send_message.await_args.args[0]
    view = kwargs["view"]
    assert isinstance(view, FixItView) and view.form_values.game == "WoW" and view.form_values.slots == "5"
    fix = interaction()
    await view.fix.callback(fix)
    picked = fix.response.edit_message.await_args.kwargs["view"]
    assert isinstance(picked, DatePicker) and picked.values.game == "WoW" and picked.picked is None
    assert await db.upcoming_planned(1) == []


async def test_form_creates_session(setup):
    from redbot.plan_form import FormValues
    from datetime import datetime, timedelta
    bot, db, cog = setup
    await db.set_setting(1, "sessions_channel_id", 55)
    bot.resolver.resolve = AsyncMock(return_value=MagicMock(game_key="wow", display_name="World of Warcraft"))
    cog._create_event = AsyncMock(return_value="")
    day = (datetime.now(TZ) + timedelta(days=2)).date().isoformat()
    await cog.plan_from_form(interaction(), FormValues(game="WoW", day=day, time="20:30", slots="none",
                                                       note="raid"))
    (s,) = await db.upcoming_planned(1)
    assert datetime.fromtimestamp(s.starts_at, TZ).strftime("%Y-%m-%d %H:%M") == f"{day} 20:30" and s.slots is None
    assert s.note == "raid"


async def test_form_plans_half_a_year_ahead(setup):
    """Luna: planning 6 months ahead must work (the old limit was 120 days, the old day list 25 days)."""
    from redbot.plan_form import FormValues
    from datetime import datetime, timedelta
    bot, db, cog = setup
    await db.set_setting(1, "sessions_channel_id", 55)
    bot.resolver.resolve = AsyncMock(return_value=MagicMock(game_key="wow", display_name="World of Warcraft"))
    cog._create_event = AsyncMock(return_value="")
    day = (datetime.now(TZ) + timedelta(days=330)).date().isoformat()
    await cog.plan_from_form(interaction(), FormValues(game="WoW", day=day, time="21:45"))
    (s,) = await db.upcoming_planned(1)
    assert datetime.fromtimestamp(s.starts_at, TZ).strftime("%Y-%m-%d %H:%M") == f"{day} 21:45"


async def test_typed_time_error_offers_the_form(setup):
    from redbot.plan_form import FixItView
    bot, db, cog = setup
    await db.set_setting(1, "sessions_channel_id", 55)
    i = interaction()
    await cog.plan(i, "WoW", "someday", "raid", 4, None)
    assert isinstance(i.response.send_message.await_args.kwargs["view"], FixItView)


def test_zone_label():
    from datetime import datetime
    from redbot.timeparse import zone_label
    assert zone_label(TZ, datetime(2026, 12, 17, tzinfo=TZ)) == "Berlin time (CET)"
    assert zone_label(TZ, datetime(2026, 7, 1, tzinfo=TZ)) == "Berlin time (CEST)"


def test_find_zone():
    from redbot.timeparse import find_zone
    assert find_zone("Scotland") == "Europe/London"
    assert find_zone("london") == "Europe/London"
    assert find_zone("Europe/Berlin") == "Europe/Berlin"
    assert find_zone("new york") == "America/New_York"
    assert find_zone("Narnia") is None


async def test_member_time_zone_is_used_for_planning(setup):
    from datetime import datetime
    from redbot.plan_form import FormValues
    bot, db, cog = setup
    await db.set_setting(1, "sessions_channel_id", 55)
    bot.resolver.resolve = AsyncMock(return_value=MagicMock(game_key="wow", display_name="World of Warcraft"))
    i = interaction()  # user 20, Luna in Scotland
    await cog.timezone_command.callback(cog, i, "Scotland")
    assert "London" in i.response.send_message.await_args.args[0]
    assert await db.get_user_timezone(20) == "Europe/London"
    london = ZoneInfo("Europe/London")
    day = datetime.fromordinal(datetime.now(london).date().toordinal() + 2).date()
    await cog.plan_from_form(interaction(), FormValues(game="WoW", day=day.isoformat(), time="19:00"))
    (s,) = await db.upcoming_planned(1)
    assert datetime.fromtimestamp(s.starts_at, TZ).strftime("%H:%M") == "20:00"  # 19:00 London = 20:00 Berlin
    await cog.timezone_command.callback(cog, interaction(), "reset")
    assert await db.get_user_timezone(20) == "Europe/Berlin"
    assert (await cog.user_tz(20)).key == "Europe/Berlin"


async def test_unknown_time_zone_is_refused(setup):
    bot, db, cog = setup
    i = interaction()
    await cog.timezone_command.callback(cog, i, "Narnia")
    assert "don't know" in i.response.send_message.await_args.args[0]
    assert await db.get_user_timezone(20) is None


def test_picker_and_form_use_the_members_time_zone():
    from datetime import date
    from types import SimpleNamespace
    from redbot.plan_form import FormValues, PlanModal
    assert "London time" in str(picker(tz=ZoneInfo("Europe/London")).to_components())
    modal = PlanModal(SimpleNamespace(tz=TZ), FormValues(day="2026-12-25", time="20:00"), tz=ZoneInfo("Europe/London"))
    assert "London time" in str(modal.to_components()) and "Friday, 25 December 2026 at 20:00" in str(
        modal.to_components())


async def test_first_plan_asks_for_the_time_zone_once(setup):
    from redbot.plan_form import DatePicker, ZonePickView
    bot, db, cog = setup
    i = interaction()
    i.locale = discord.Locale.british_english
    await cog.open_plan_form(i)
    args, kwargs = i.response.send_message.await_args
    assert "London" in args[0] and kwargs["ephemeral"]
    view = kwargs["view"]
    assert isinstance(view, ZonePickView) and view.guess == "Europe/London"
    assert len(view.other.options) <= 25
    pick = interaction()
    await view._pick(pick, "Europe/London")
    assert await db.get_user_timezone(20) == "Europe/London"
    shown = pick.response.edit_message.await_args.kwargs["view"]
    assert isinstance(shown, DatePicker) and "London time" in str(shown.to_components())
    again = interaction()
    await cog.open_plan_form(again)  # remembered: straight to the date picker
    assert isinstance(again.response.send_message.await_args.kwargs["view"], DatePicker)
    assert again.response.send_message.await_args.kwargs["ephemeral"]


def test_zone_guess_from_discord_language():
    from redbot.plan_form import guess_zone
    assert guess_zone(discord.Locale.german, "Europe/Berlin") == "Europe/Berlin"
    assert guess_zone(discord.Locale.british_english, "Europe/Berlin") == "Europe/London"
    assert guess_zone(discord.Locale.american_english, "Europe/Berlin") == "Europe/Berlin"  # says nothing


def test_commands_are_called_events():
    """Dominik renamed sessions to events."""
    from redbot.cogs.admin import Admin
    names = {c.name for c in Sessions.__cog_app_commands__}
    assert {"event", "events", "timezone"} <= names and not names & {"session", "sessions"}
    groups = {g.name for g in Admin.redbot.commands}
    assert "events" in groups and "sessions" not in groups


async def test_event_journal_logs_every_change(setup):
    bot, db, cog = setup
    s = await planned(db, remind=True)
    await db.set_signup(s.id, 20, "going")
    await db.set_signup(s.id, 20, "going")   # no change, no line
    await db.set_signup(s.id, 20, "maybe")
    await db.set_signup(s.id, 20, None)
    await cog.cancel(s, MagicMock(id=10, display_name="Dominik"))
    log = [(u, a, d) for u, a, d, _ in await db.event_log(s.id)]
    assert log == [(10, "planned", "reminder"), (20, "going", None), (20, "maybe", None), (20, "out", None),
                   (10, "cancelled", None)]


def test_journal_date_range():
    from datetime import date, datetime
    from redbot.journal import RangeError, date_range, parse_day
    today = date(2026, 12, 17)
    assert parse_day("01.12.", today) == date(2026, 12, 1)
    assert parse_day("1.12.2025", today) == date(2025, 12, 1)
    assert parse_day("2026-11-03", today) == date(2026, 11, 3)
    assert parse_day("20.12.", date(2027, 1, 5)) == date(2026, 12, 20)  # last December
    assert parse_day("heute", today) == today
    now = datetime(2026, 12, 17, 9, 0, tzinfo=TZ)
    lo, hi, first, last = date_range("01.12.", None, now)
    assert (first, last) == (date(2026, 12, 1), today)
    assert datetime.fromtimestamp(lo, TZ).hour == 0 and hi - lo == 17 * 86400
    with pytest.raises(RangeError):
        date_range("31.02.", None, now)
    with pytest.raises(RangeError):
        date_range("01.01.2020", None, now)


async def test_journal_overview_timeline_and_csv(setup):
    from redbot.journal import JournalView
    bot, db, cog = setup
    old = await planned(db, starts_in=-86400 * 3)            # before the journal: only final sign-ups
    await db.conn.execute("DELETE FROM event_log WHERE session_id = ?", (old.id,))
    await db.conn.execute("INSERT INTO planned_signups VALUES (?, 30, 'maybe', ?)", (old.id, time.time() - 86400 * 4))
    await db.conn.commit()
    new = await planned(db, starts_in=-86400, remind=True)
    await db.set_signup(new.id, 20, "going")
    await db.set_signup(new.id, 21, "going")
    await db.set_signup(new.id, 21, None)
    gone = await planned(db, starts_in=-3600)
    await cog.cancel(gone, MagicMock(id=10, display_name="Dominik"))
    i = interaction(admin=True)
    await cog.journal(i, None, None)
    view = i.response.send_message.await_args.kwargs["view"]
    assert isinstance(view, JournalView) and len(view.events) == 3
    text = str(view.to_components())
    assert "3 events" in text and "2 happened · 1 cancelled" in text
    assert "✖ 1" in text and "Download CSV" in text and "Pick an event" in text
    # open the newest-but-one event (the one with the journal)
    pick = interaction(admin=True)
    await view._open(pick, new.id)
    timeline = str(pick.response.edit_message.await_args.kwargs["view"].to_components())
    assert "<@10> planned it (🔔 reminder on)" in timeline
    assert "<@21> → ✖ Can't make it" in timeline and "Dropped out 1 <@21>" in timeline
    old_pick = interaction(admin=True)
    await view._open(old_pick, old.id)
    assert "before the journal started" in str(old_pick.response.edit_message.await_args.kwargs["view"].to_components())
    # CSV
    cog.journal_csv = AsyncMock(wraps=cog.journal_csv)
    import redbot.cogs.sessions as mod
    orig = mod.display_names
    mod.display_names = AsyncMock(return_value={10: "Dominik", 20: "Luna"})
    try:
        c = interaction(admin=True)
        await view._csv(c)
    finally:
        mod.display_names = orig
    f = c.response.send_message.await_args.kwargs["file"]
    rows = f.fp.read().decode("utf-8-sig").splitlines()
    assert rows[0].startswith("event_id,start (Europe/Berlin)")
    assert any(",Luna,20,going," in r for r in rows) and any(",cancelled,," in r for r in rows)
    assert any(r.endswith(",yes") for r in rows)  # old data marked


async def test_journal_rejects_bad_dates(setup):
    bot, db, cog = setup
    i = interaction(admin=True)
    await cog.journal(i, "32.13.", None)
    assert "isn't a real date" in i.response.send_message.await_args.args[0]


async def test_form_duration_and_add_note_button(setup):
    from datetime import datetime, timedelta
    from redbot.plan_form import AddNoteView, FormValues, NoteModal
    bot, db, cog = setup
    await db.set_setting(1, "sessions_channel_id", 55)
    bot.resolver.resolve = AsyncMock(return_value=MagicMock(game_key="wow", display_name="World of Warcraft"))
    day = (datetime.now(TZ) + timedelta(days=2)).date().isoformat()
    i = interaction()
    await cog.plan_from_form(i, FormValues(game="WoW", day=day, time="20:00", hours="4"))
    (s,) = await db.upcoming_planned(1)
    assert s.ends_at - s.starts_at == 4 * 3600 and s.note is None
    view = i.followup.send.await_args.kwargs["view"]
    assert isinstance(view, AddNoteView) and view.note.label == "Add a note"
    b = interaction()
    await view.note.callback(b)
    modal = b.response.send_modal.await_args.args[0]
    assert isinstance(modal, NoteModal)
    await cog.set_note(interaction(), s.id, "raid, need a healer")
    assert (await db.get_planned(s.id)).note == "raid, need a healer"
    other = interaction(user_id=99)
    await cog.set_note(other, s.id, "hijack")
    assert "Only the organizer" in other.response.send_message.await_args.args[0]
    assert (await db.get_planned(s.id)).note == "raid, need a healer"


async def test_my_events_can_reopen_the_sign_up_card(setup):
    """Luna: after dismissing an event card there was no way back to its buttons from "Your events"."""
    from redbot.planner import PickSession
    bot, db, cog = setup
    s = await planned(db, organizer=20, starts_in=7200)
    i = interaction()
    await cog.show_my_sessions(i)
    args, kwargs = i.response.send_message.await_args
    assert "Your events" in args[0] and "change your sign-up" in args[0]
    picker = [c for c in kwargs["view"].children if isinstance(c, PickSession)]
    assert picker and picker[0].item.options[0].value == str(s.id)
    assert "Change your sign-up" in picker[0].item.placeholder
    cog._card = AsyncMock(return_value=MagicMock())
    pick = interaction()
    await cog.show_session(pick, s.id)  # what the menu calls
    assert pick.response.send_message.await_args.kwargs["ephemeral"]


# ---------------------------------------------------------------- moving an event, all upcoming (v0.23)
async def test_organizer_moves_an_event_and_signed_up_members_hear_about_it(setup):
    from datetime import datetime, timedelta
    from redbot.plan_form import DatePicker
    bot, db, cog = setup
    s = await planned(db, remind=True)
    await db.set_signup(s.id, 30, "maybe")
    await db.update_planned(s.id, reminded=1)
    cog._dm = AsyncMock(return_value=True)
    i = interaction(user_id=10)
    await cog.handle_session_button(i, "move", s.id)  # the card's "Change date or time"
    view = i.response.send_message.await_args.kwargs["view"]
    assert isinstance(view, DatePicker) and view.moving and "CHANGE DATE OR TIME" in str(view.to_components())
    assert view.picked == datetime.fromtimestamp(s.starts_at, TZ).date()
    assert "Move it" in str(view.to_components())
    new_day = (datetime.now(TZ) + timedelta(days=200)).date()
    view.picked, view.hour, view.minute = new_day, 21, 15
    done = interaction(user_id=10)
    await view._on_next(done)
    moved = await db.get_planned(s.id)
    start = datetime.fromtimestamp(moved.starts_at, TZ)
    assert start.strftime("%Y-%m-%d %H:%M") == f"{new_day} 21:15"
    assert moved.ends_at - moved.starts_at == pytest.approx(s.ends_at - s.starts_at)  # duration kept
    assert moved.reminded is False and moved.remind is True  # the reminder goes out again before the new start
    (uid, text), _ = cog._dm.await_args
    assert uid == 30 and "moved" in text
    assert "I sent a DM to 1 member" in done.followup.send.await_args.args[0]
    log = await db.conn.execute_fetchall("SELECT action FROM event_log WHERE session_id = ?", (s.id,))
    assert ("moved",) in [tuple(r) for r in log]


async def test_only_the_organizer_or_an_admin_can_move_an_event(setup):
    from datetime import datetime, timedelta
    bot, db, cog = setup
    cog._dm = AsyncMock(return_value=True)
    s = await planned(db)
    i = interaction(user_id=99)
    await cog.handle_session_button(i, "move", s.id)
    assert "Only the organizer" in i.response.send_message.await_args.args[0]
    later = datetime.now(TZ) + timedelta(days=3)
    await cog.reschedule(interaction(user_id=99), s.id, later, 2)
    assert (await db.get_planned(s.id)).starts_at == s.starts_at
    admin = interaction(user_id=99, admin=True)
    await cog.reschedule(admin, s.id, later, 2)
    assert (await db.get_planned(s.id)).starts_at == later.timestamp()


def test_session_card_has_change_date_button_for_the_organizer_only():
    from redbot.db import PlannedSession
    now = time.time()
    s = PlannedSession(id=7, guild_id=1, organizer_id=10, game_key="wow", game_name="WoW", note=None,
                       starts_at=now + 3600, ends_at=now + 7200, slots=None, status="planned", reminded=False,
                       reminder_channel_id=None, reminder_message_id=None, event_id=None, created_at=now,
                       remind=False)
    assert "ps:move:7" in str(render_session_card(s, None, {}, {}, now, True).to_components())
    assert "ps:move:7" not in str(render_session_card(s, None, {}, {}, now, False).to_components())


async def test_all_upcoming_lists_every_event_by_month(setup):
    """Luna: a button that shows all future events, with their day."""
    from redbot.planner import render_all_upcoming
    bot, db, cog = setup
    near = await planned(db, starts_in=3600)
    far = await planned(db, starts_in=200 * 86400)
    calendar = str(render_calendar([near, far], {}, time.time(), TZ).to_components())
    assert "cal:all" in calendar
    i = interaction()
    await cog.show_all_upcoming(i)
    view = i.response.send_message.await_args.kwargs["view"]
    text = str(view.to_components())
    assert "ALL UPCOMING EVENTS · 2" in text and "cal:allmonth" not in text
    from datetime import datetime
    far_day = datetime.fromtimestamp(far.starts_at, TZ)
    assert f"{far_day:%d.%m.}" in text and str(far_day.year) in text  # the date of every event is shown


async def test_all_upcoming_offers_months_when_there_are_many(setup):
    from datetime import datetime
    from redbot.planner import render_all_upcoming
    bot, db, cog = setup
    events = [await planned(db, starts_in=3600 + d * 86400 * 3) for d in range(30)]
    view = render_all_upcoming(events, {}, time.time(), TZ)
    text = str(view.to_components())
    assert "cal:allmonth" in text and "ALL UPCOMING EVENTS · 30" in text
    last_month = f"{datetime.fromtimestamp(events[-1].starts_at, TZ):%Y-%m}"
    view = render_all_upcoming(events, {}, time.time(), TZ, month=last_month)
    picks = [c for c in view.walk_children() if getattr(c, "custom_id", None) == "cal:pick"]
    assert picks and all(f"{datetime.fromtimestamp(e.starts_at, TZ):%Y-%m}" == last_month
                         for e in events if str(e.id) in [o.value for o in picks[0].item.options])
    assert 0 < len(picks[0].item.options) <= 25
