"""Dominik: a manual entry asks its member "Are you still playing it?" before it ends."""

import time
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from redbot.cards import StillPlayingButton, still_playing_view
from redbot.cogs.playing import Playing, reminder_lead
from redbot.db import Database, Session

DAY = 86400


@pytest.fixture
async def setup(tmp_path):
    db = Database(str(tmp_path / "t.sqlite3"))
    await db.connect()
    bot = MagicMock()
    bot.db = db
    bot.config.auto_detect = True
    bot.config.default_days = 1
    bot.board.sync = AsyncMock(return_value="ok")
    guild = MagicMock()
    guild.name = "Redemption"
    bot.get_guild.return_value = guild
    user = MagicMock()
    user.send = AsyncMock()
    bot.get_user.return_value = user
    yield bot, db, Playing(bot), user
    await db.close()


def manual(user_id, key, started, days):
    return Session(1, user_id, key, key.upper(), None, False, "manual", started, started + days * DAY)


def dm_click(user_id=10):
    i = MagicMock()
    i.guild = None
    i.guild_id = None
    i.user.id = user_id
    i.response.edit_message = AsyncMock()
    return i


def test_lead_time_is_a_day_but_shorter_for_short_entries():
    assert reminder_lead(7 * DAY) == DAY
    assert reminder_lead(3 * DAY) == DAY
    assert reminder_lead(1 * DAY) == DAY / 4
    assert reminder_lead(2 * DAY) == DAY / 2


async def test_asks_once_when_the_end_is_near(setup):
    bot, db, cog, user = setup
    t = time.time()
    await db.upsert_session(manual(10, "gta", t - 6.5 * DAY, 7))      # ends in 12 h: ask
    await db.upsert_session(manual(11, "wow", t - 1 * DAY, 7))        # ends in 6 days: not yet
    await db.upsert_session(manual(12, "lol", t - 0.5 * DAY, 1))      # 1-day entry, ends in 12 h: not yet (6 h)
    assert await cog.send_still_playing(t) == 1
    text = user.send.await_args.args[0]
    assert "still playing **GTA**" in text and "Redemption" in text and "7 days" in text
    assert await cog.send_still_playing(t) == 0  # not twice (stored, so restarts don't ask again either)
    assert await cog.send_still_playing(t + 7 * 3600) == 1  # now the 1-day entry is 5 h from its end


async def test_closed_dms_just_let_the_entry_end(setup):
    bot, db, cog, user = setup
    user.send.side_effect = discord.Forbidden(MagicMock(status=403), "Cannot send messages to this user")
    t = time.time()
    await db.upsert_session(manual(10, "gta", t - 6.5 * DAY, 7))
    assert await cog.send_still_playing(t) == 0
    assert (await db.sessions_to_remind(t, reminder_lead)) == []  # not retried every 5 minutes
    await db.expire_sessions(t + DAY)
    assert await db.guild_sessions(1) == []
    assert await db.recent_plays(1, t - 8 * DAY) == []  # removed from the card, not left under "Played recently"


async def test_yes_restarts_the_time(setup):
    bot, db, cog, user = setup
    t = time.time()
    await db.upsert_session(manual(10, "gta", t - 6.5 * DAY, 7))
    await cog.send_still_playing(t)
    i = dm_click()
    await cog.answer_still_playing(i, 1, "gta", True)
    s = await db.get_session(1, 10, "gta")
    assert s.expires_at == pytest.approx(time.time() + 7 * DAY, abs=5)
    assert "stay on **GTA**" in i.response.edit_message.await_args.kwargs["content"]
    assert i.response.edit_message.await_args.kwargs["view"] is None
    bot.board.sync.assert_awaited_with(1)
    assert await db.sessions_to_remind(time.time(), reminder_lead) == []  # asks again only near the new end
    assert len(await db.sessions_to_remind(time.time() + 6.5 * DAY, reminder_lead)) == 1


async def test_no_removes_only_that_member(setup):
    bot, db, cog, user = setup
    t = time.time()
    await db.upsert_session(manual(10, "gta", t - 6.5 * DAY, 7))
    await db.upsert_session(manual(11, "gta", t - DAY, 7))
    i = dm_click()
    await cog.answer_still_playing(i, 1, "gta", False)
    assert [s.user_id for s in await db.guild_sessions(1)] == [11]
    assert "removed you" in i.response.edit_message.await_args.kwargs["content"]
    i = dm_click(11)
    await cog.answer_still_playing(i, 1, "gta", False)
    assert await db.guild_sessions(1) == []  # nobody left: the card goes away


async def test_answer_after_the_entry_ended(setup):
    bot, db, cog, user = setup
    i = dm_click()
    await cog.answer_still_playing(i, 1, "gta", True)
    assert "already ended" in i.response.edit_message.await_args.kwargs["content"]


async def test_buttons_survive_restarts_and_fit_discord_limits():
    view = still_playing_view(123456789012345678, "a" * 100)
    ids = [c.custom_id for c in view.children]
    assert all(len(c) <= 100 for c in ids)
    for cid in ids:
        match = StillPlayingButton.__discord_ui_compiled_template__.fullmatch(cid)
        item = await StillPlayingButton.from_custom_id(MagicMock(), MagicMock(), match)
        assert item.guild_id == 123456789012345678 and item.key == "a" * 55
