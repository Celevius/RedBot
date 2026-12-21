"""The activity recap: schedule, settings, numbers, picture, and posting/deleting on a real RedBot."""

import io
import sys
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from redbot.bot import RedBot
from redbot.config import Config
from redbot.db import PlayEntry
from redbot.recap import (RecapConfig, build_recap, describe, latest_due, next_slot, parse_clock, parse_keep,
                          previous_slot, render_recap, window)
from redbot.recap_image import render_recap_png

TZ = ZoneInfo("Europe/Berlin")


def at(*args) -> datetime:
    return datetime(*args, tzinfo=TZ)


# ---------------------------------------------------------------------------------------------- schedule
def test_weekly_next_slot_and_window():
    cfg = RecapConfig(channel_id=1)  # Monday 10:00
    assert next_slot(at(2026, 12, 18, 9), cfg, TZ) == at(2026, 12, 21, 10)
    assert next_slot(at(2026, 12, 21, 10), cfg, TZ) == at(2026, 12, 28, 10)  # strictly after
    assert window(at(2026, 12, 21, 10), cfg, TZ) == (at(2026, 12, 14), at(2026, 12, 21))


def test_monthly_covers_the_whole_previous_month():
    cfg = RecapConfig(channel_id=1, every="month", month_day=1, hour=18)
    slot = next_slot(at(2026, 12, 18), cfg, TZ)
    assert slot == at(2027, 1, 1, 18)
    assert previous_slot(slot, cfg, TZ) == at(2026, 12, 1, 18)
    assert window(slot, cfg, TZ) == (at(2026, 12, 1), at(2027, 1, 1))


def test_every_two_weeks_follows_the_anchor():
    cfg = RecapConfig(channel_id=1, every="2weeks", weekday=4, anchor="2026-12-18")  # Fridays from 18 Dec
    assert next_slot(at(2026, 12, 18, 9), cfg, TZ) == at(2026, 12, 18, 10)
    assert next_slot(at(2026, 12, 18, 11), cfg, TZ) == at(2027, 1, 1, 10)
    assert window(at(2027, 1, 1, 10), cfg, TZ) == (at(2026, 12, 18), at(2027, 1, 1))


def test_custom_look_back():
    cfg = RecapConfig(channel_id=1, every="month", lookback_days=3)
    assert window(at(2027, 1, 1, 10), cfg, TZ) == (at(2026, 12, 29), at(2027, 1, 1))


def test_after_downtime_only_the_newest_missed_recap_is_due():
    cfg = RecapConfig(channel_id=1)
    assert latest_due(at(2026, 12, 1), at(2026, 12, 20), cfg, TZ) == at(2026, 12, 14, 10)
    assert latest_due(at(2026, 12, 14, 10), at(2026, 12, 20), cfg, TZ) is None


def test_daylight_saving_keeps_the_local_time():
    cfg = RecapConfig(channel_id=1, weekday=6)  # Sunday 10:00; clocks change on 29 Mar 2026
    slot = next_slot(at(2026, 3, 28), cfg, TZ)
    assert slot == at(2026, 3, 29, 10) and slot.astimezone(timezone.utc).hour == 8


def test_config_survives_json_and_ignores_unknown_fields():
    cfg = RecapConfig(channel_id=5, every="month", keep_minutes=120)
    assert RecapConfig.from_json(cfg.to_json()) == cfg
    assert RecapConfig.from_json('{"channel_id": 5, "later_field": 1}') == RecapConfig(channel_id=5)
    assert RecapConfig.from_json("broken") is None


# ---------------------------------------------------------------------------------------------- typed settings
@pytest.mark.parametrize("text,minutes", [("2h", 120), ("90m", 90), ("90 min", 90), ("3 days", 4320), ("1w", 10080),
                                          ("1,5h", 90), ("2 Stunden", 120), ("keep", 0), ("0", 0), ("", 0)])
def test_parse_keep(text, minutes):
    assert parse_keep(text) == minutes


@pytest.mark.parametrize("text", ["soon", "1m", "100d"])
def test_parse_keep_rejects(text):
    with pytest.raises(ValueError):
        parse_keep(text)


def test_parse_clock():
    assert parse_clock("10:00") == (10, 0)
    assert parse_clock("20.30") == (20, 30)
    assert parse_clock("8 Uhr") == (8, 0)
    with pytest.raises(ValueError):
        parse_clock("25:00")


def test_describe():
    cfg = RecapConfig(channel_id=1, every="month", month_day=1, hour=20, keep_minutes=120)
    assert describe(cfg, "Berlin time") == ("Every month on the 1st at 20:00 (Berlin time), covers everything since "
                                            "the previous recap, stays up 2 hours")


# ---------------------------------------------------------------------------------------------- numbers
def entries():
    d = at(2026, 12, 3, 20).timestamp()
    return [PlayEntry(1, "valheim", "Valheim", d, d + 7200), PlayEntry(2, "valheim", "Valheim", d, d + 3600),
            PlayEntry(2, "windrose", "Windrose", d + 86400, d + 86400 + 5400),
            PlayEntry(3, "windrose", "Windrose", d + 90000, d + 90000 + 600)]


def test_new_games_are_only_those_never_played_before():
    r = build_recap(entries(), {"valheim"}, at(2026, 12, 1), at(2027, 1, 1), events=2, history_before=True)
    assert [g.game_key for g in r.stats.games] == ["valheim", "windrose"]
    assert [(n.game_key, n.first_user, n.players) for n in r.new_games] == [("windrose", 2, 2)]
    assert r.title == "December recap" and r.period_word == "month" and r.range_label == "1 Dec – 31 Dec 2026"


def test_no_new_games_without_older_history():
    """The first recap after the bot started counting would call every game new."""
    r = build_recap(entries(), set(), at(2026, 12, 1), at(2027, 1, 1), events=0, history_before=False)
    assert r.new_games == []


def test_week_title():
    r = build_recap([], set(), at(2026, 12, 14), at(2026, 12, 21), 0, True)
    assert r.title == "Week 51 recap" and r.period_word == "week"


def test_message_has_picture_names_and_delete_time():
    r = build_recap(entries(), {"valheim"}, at(2026, 12, 1), at(2027, 1, 1), events=2, history_before=True)
    text = str(render_recap(r, True, 1_900_000_000).to_components())
    assert "attachment://recap.png" in text and "<@1>" in text and "<t:1900000000:R>" in text
    assert "Windrose (first played by <@2>)" in text
    fallback = str(render_recap(r, False, None).to_components())
    assert "Valheim" in fallback and "attachment://" not in fallback and "disappears" not in fallback


def _png(color) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (1200, 480), color).save(out, format="PNG")
    return out.getvalue()


@pytest.mark.parametrize("count", [0, 1, 2, 5])
def test_poster_draws_for_any_number_of_games(count):
    es = [PlayEntry(i % 3 + 1, f"g{i}", f"Game number {i} with a long name", 1000.0, 1000.0 + 3600 * (6 - i))
          for i in range(count)]
    r = build_recap(es, set(), at(1970, 1, 1), at(1970, 1, 2), 1, True)
    png = render_recap_png(r, {1: "Luna", 2: "Dominik"}, {"g0": _png((200, 50, 50)), "g1": b"not a picture"})
    img = Image.open(io.BytesIO(png))
    assert img.width == 1200 and img.height in (420, 1080)


# ---------------------------------------------------------------------------------------------- on the real bot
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
    guild = SimpleNamespace(id=1, get_member=lambda uid: SimpleNamespace(id=uid, display_name=f"M{uid}"))
    monkeypatch.setattr(b, "get_guild", lambda gid: guild if gid == 1 else None)
    yield b
    await b.db.close()


def fake_channel():
    msg = MagicMock(id=777)
    msg.edit = AsyncMock()
    channel = MagicMock(id=55)
    channel.send = AsyncMock(return_value=msg)
    channel.permissions_for.return_value = SimpleNamespace(attach_files=True)
    partial = MagicMock()
    partial.delete = AsyncMock()
    channel.get_partial_message.return_value = partial
    return channel, msg, partial


async def test_due_recap_is_posted_once_and_deleted_later(bot, monkeypatch):
    cog = bot.get_cog("Recap")
    channel, msg, partial = fake_channel()
    monkeypatch.setattr(sys.modules[type(cog).__module__], "get_text_channel", AsyncMock(return_value=channel))
    now = time.time()
    cfg = RecapConfig(channel_id=55, every="week", keep_minutes=120)
    due = latest_due(datetime.fromtimestamp(now - 8 * 86400, timezone.utc), datetime.now(timezone.utc), cfg, cog.tz)
    start = window(due, cfg, cog.tz)[0].timestamp() + 3600  # inside the week the recap covers
    await bot.db.conn.execute(
        "INSERT INTO play_log (guild_id, user_id, game_key, game_name, source, started_at, ended_at) "
        "VALUES (1, 10, 'wow', 'World of Warcraft', 'auto', ?, ?)", (start, start + 3600))
    await bot.db.conn.commit()
    await bot.db.set_setting(1, "recap_config", cfg.to_json())
    await bot.db.set_setting(1, "recap_last_slot", now - 8 * 86400)  # a weekly slot has passed since

    await cog.run_due(datetime.now(timezone.utc))
    assert channel.send.await_count == 1
    kwargs = channel.send.await_args.kwargs
    assert kwargs["file"].filename == "recap.png" and not kwargs["allowed_mentions"].users
    assert kwargs["silent"] is False  # Dominik: members get a notification for a new recap
    assert "<@10>" in str(kwargs["view"].to_components())
    msg.edit.assert_awaited()  # names made clickable

    await cog.run_due(datetime.now(timezone.utc))
    assert channel.send.await_count == 1  # not twice

    await cog.delete_expired(time.time())
    partial.delete.assert_not_awaited()  # 2 hours not up yet
    await cog.delete_expired(time.time() + 2 * 3600 + 1)
    partial.delete.assert_awaited_once()
    assert await bot.db.due_recap_posts(time.time() + 10 * 86400) == []


async def test_kept_recap_is_never_deleted(bot, monkeypatch):
    cog = bot.get_cog("Recap")
    channel, _, partial = fake_channel()
    monkeypatch.setattr(sys.modules[type(cog).__module__], "get_text_channel", AsyncMock(return_value=channel))
    await cog.post(1, RecapConfig(channel_id=55), at(2026, 12, 1), at(2026, 12, 8))
    assert await bot.db.due_recap_posts(time.time() + 400 * 86400) == []


async def test_old_weekly_stats_setting_becomes_a_recap(bot):
    cog = bot.get_cog("Recap")
    await bot.db.set_setting(1, "stats_channel_id", 99)
    await cog._migrate_weekly_stats()
    cfg = await cog.get_config(1)
    assert cfg == RecapConfig(channel_id=99)
    assert await bot.db.get_setting(1, "stats_channel_id") is None
    assert await bot.db.get_setting(1, "recap_last_slot") is not None  # starts with the next Monday


async def test_setup_command_merges_with_saved_settings(bot, monkeypatch):
    cog = bot.get_cog("Recap")
    monkeypatch.setattr(sys.modules["redbot.cogs.sessions"], "check_channel", AsyncMock(return_value=(SimpleNamespace(id=55), None)))

    def interaction():
        i = MagicMock(guild_id=1)
        i.response.defer = AsyncMock()
        i.followup.send = AsyncMock()
        return i

    i = interaction()
    await cog.setup_recap(i, SimpleNamespace(id=55), "month", None, 1, "20:00", None, "2h")
    assert "Every month on the 1st at 20:00" in i.followup.send.await_args.args[0]
    i = interaction()
    await cog.setup_recap(i, None, None, None, None, None, 30, None)  # only change the look-back
    cfg = await cog.get_config(1)
    assert (cfg.every, cfg.hour, cfg.keep_minutes, cfg.lookback_days) == ("month", 20, 120, 30)
    i = interaction()
    await cog.setup_recap(i, None, None, None, None, None, None, "whenever")
    assert "didn't understand" in i.followup.send.await_args.args[0]
    assert (await cog.get_config(1)).keep_minutes == 120  # unchanged


async def test_admin_has_recap_commands(bot):
    admin = bot.get_cog("Admin")
    group = next(c for c in admin.redbot.commands if c.name == "recap")
    assert {c.name for c in group.commands} == {"setup", "now", "off"}
    assert not any(c.name == "stats" for c in admin.redbot.commands)


async def test_stats_command_shows_the_poster(bot):
    stats = bot.get_cog("Stats")
    now = time.time()
    await bot.db.conn.execute(
        "INSERT INTO play_log (guild_id, user_id, game_key, game_name, source, started_at, ended_at) "
        "VALUES (1, 10, 'wow', 'World of Warcraft', 'auto', ?, ?)", (now - 7200, now - 3600))
    await bot.db.conn.commit()
    i = MagicMock(guild_id=1, app_permissions=SimpleNamespace(attach_files=True))
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    await stats.stats.callback(stats, i, "week", None)
    kwargs = i.followup.send.await_args.kwargs
    assert kwargs["file"].filename == "recap.png"
    text = str(kwargs["view"].to_components())
    assert "attachment://recap.png" in text and "<@10>" in text and "Last 7 days" in text

    i.app_permissions = SimpleNamespace(attach_files=False)  # no picture allowed: the old text card
    await stats.stats.callback(stats, i, "all", None)
    assert "file" not in i.followup.send.await_args.kwargs
