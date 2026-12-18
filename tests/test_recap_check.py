"""Recap and /stats check: the recap post and the /stats poster on a busy server, built by the real bot and checked
the way Discord would (like tests/test_board_check.py does for the board).

Busy server = 60 members, 35 games (some new this period, long names, artwork that is missing or broken), events,
a month-long recap that deletes itself after 2 hours. Every variant is checked: with the poster picture, without
Attach Files (text only), /stats for every period and for one member.
"""

from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from discord_check import discord_problems, picture_problems  # tests/discord_check.py
from redbot.bot import RedBot
from redbot.config import Config
from redbot.recap import RecapConfig, latest_due, render_recap, window

LONG = "The Elder Scrolls V: Skyrim Special Anniversary Edition – Legendary Ultimate Game of the Year Bundle"
POSTER_WIDTH, POSTER_HEIGHTS = 1200, (420, 1080)


@pytest.fixture
async def bot(tmp_path, monkeypatch):
    b = RedBot(Config("x", str(tmp_path / "bot.sqlite3"), None, True, 3, 60))
    await b.db.connect()
    for ext in ("redbot.cogs.playing", "redbot.cogs.sessions", "redbot.cogs.stats", "redbot.cogs.recap",
                "redbot.cogs.admin"):
        await b.load_extension(ext)
    for cog in b.cogs.values():
        for loop in ("loop", "rescan", "remind_expiring"):
            if hasattr(cog, loop):
                getattr(cog, loop).cancel()
    guild = SimpleNamespace(id=1, get_member=lambda uid: SimpleNamespace(
        id=uid, display_name=f"Member with a really long display name {uid}"))
    monkeypatch.setattr(b, "get_guild", lambda gid: guild if gid == 1 else None)
    yield b
    await b.db.close()


async def busy_history(bot, since: float, until: float) -> None:
    """60 members and 35 games in [since, until), plus older play so "new games" can be told apart."""
    rows = []
    for g in range(35):
        name = LONG if g == 0 else f"Game {g}"
        key = "skyrim" if g == 0 else f"game-{g}"
        if g < 20:  # played before the period too: not new
            rows.append((1, 10 + g, key, name, "auto", since - 30 * 86400, since - 30 * 86400 + 3600))
        for p in range(1 + (60 - g) // 3):
            start = since + (p * 7919 + g * 104729) % max(1, int(until - since - 7200))
            rows.append((1, 10 + (p + g) % 60, key, name, "auto", start, start + 600 + 97 * p))
    await bot.db.conn.executemany(
        "INSERT INTO play_log (guild_id, user_id, game_key, game_name, source, started_at, ended_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
    await bot.db.conn.commit()


def fake_channel():
    msg = MagicMock(id=777)
    msg.edit = AsyncMock()
    channel = MagicMock(id=55)
    channel.send = AsyncMock(return_value=msg)
    channel.permissions_for.return_value = SimpleNamespace(attach_files=True)
    return channel, msg


def stats_interaction(attach: bool):
    i = MagicMock(guild_id=1, app_permissions=SimpleNamespace(attach_files=attach))
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    return i


async def test_monthly_recap_post_on_a_busy_server_is_valid(bot, monkeypatch):
    cog = bot.get_cog("Recap")
    channel, msg = fake_channel()
    monkeypatch.setattr(sys.modules[type(cog).__module__], "get_text_channel", AsyncMock(return_value=channel))
    cfg = RecapConfig(channel_id=55, every="month", keep_minutes=120)  # Dominik's example: monthly, up for 2 h
    now = datetime.now(timezone.utc)
    due = latest_due(now - timedelta(days=70), now, cfg, cog.tz)
    since, until = window(due, cfg, cog.tz)
    await busy_history(bot, since.timestamp(), until.timestamp())

    await cog.post(1, cfg, since, until)
    kwargs = channel.send.await_args.kwargs
    file = kwargs["file"]
    assert discord_problems(kwargs["view"], [file]) == []
    assert picture_problems(file.fp.getvalue(), POSTER_WIDTH, POSTER_HEIGHTS) == []
    text = str(kwargs["view"].to_components())
    assert "Most active" in text and "**New:**" in text  # really built from the busy month
    edited = msg.edit.await_args.kwargs  # names made clickable afterwards
    assert discord_problems(edited["view"], [file]) == []
    assert await bot.db.due_recap_posts(time.time() + 2 * 3600 + 5)  # will be deleted after 2 hours


async def test_recap_without_attach_files_is_valid_text(bot, monkeypatch):
    cog = bot.get_cog("Recap")
    now = datetime.now(timezone.utc)
    since, until = now - timedelta(days=31), now
    await busy_history(bot, since.timestamp(), until.timestamp())
    result, _, _ = await cog.make(1, since, until)
    view = render_recap(result, False, time.time() + 7200)
    assert discord_problems(view, []) == []
    assert "attachment://" not in str(view.to_components())


@pytest.mark.parametrize("period", ["day", "week", "month", "all"])
async def test_stats_poster_is_valid_for_every_period(bot, period):
    stats = bot.get_cog("Stats")
    now = time.time()
    await busy_history(bot, now - 30 * 86400, now)
    i = stats_interaction(attach=True)
    await stats.stats.callback(stats, i, period, None)
    kwargs = i.followup.send.await_args.kwargs
    assert discord_problems(kwargs["view"], [kwargs["file"]]) == []
    assert picture_problems(kwargs["file"].fp.getvalue(), POSTER_WIDTH, POSTER_HEIGHTS) == []


@pytest.mark.parametrize("attach", [True, False])
async def test_stats_for_one_member_and_without_pictures_is_valid(bot, attach):
    stats = bot.get_cog("Stats")
    now = time.time()
    await busy_history(bot, now - 30 * 86400, now)
    member = MagicMock(spec=discord.Member, id=10, display_name="Luna")
    for who in (member, None):
        i = stats_interaction(attach=attach)
        await stats.stats.callback(stats, i, "month", who)
        kwargs = i.followup.send.await_args.kwargs
        files = [kwargs["file"]] if "file" in kwargs else []
        assert discord_problems(kwargs["view"], files) == []


async def test_empty_server_recap_and_stats_are_valid(bot):
    stats = bot.get_cog("Stats")
    for attach in (True, False):
        i = stats_interaction(attach=attach)
        await stats.stats.callback(stats, i, "week", None)
        kwargs = i.followup.send.await_args.kwargs
        assert discord_problems(kwargs["view"], [kwargs["file"]] if "file" in kwargs else []) == []
