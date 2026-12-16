import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from redbot.db import Database, PlayEntry, Session
from redbot.stats import aggregate, fmt_duration, last_week_range, render_member_stats, render_stats, week_id

TZ = ZoneInfo("Europe/Berlin")


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "s.sqlite3"))
    await d.connect()
    yield d
    await d.close()


def sess(user, game, started, source="auto", expires=None):
    return Session(1, user, game.lower(), game, None, False, source, started, expires)


async def logged(db):
    async with db.conn.execute("SELECT user_id, game_key, started_at, ended_at FROM play_log ORDER BY rowid") as cur:
        return [tuple(r) for r in await cur.fetchall()]


async def test_switching_games_logs_the_previous_one(db):
    t = time.time()
    await db.upsert_session(sess(10, "WoW", t - 3600))
    await db.upsert_session(sess(10, "Valheim", t))
    rows = await logged(db)
    assert len(rows) == 1 and rows[0][1] == "wow" and 3590 < rows[0][3] - rows[0][2] < 3610


async def test_updating_the_same_entry_does_not_double_count(db):
    t = time.time() - 3600
    s = sess(10, "WoW", t)
    await db.upsert_session(s)
    s.lfg = True
    await db.upsert_session(s)
    assert await logged(db) == []


async def test_stopping_logs_and_short_entries_are_ignored(db):
    await db.upsert_session(sess(10, "WoW", time.time() - 30))
    await db.delete_session(1, 10)
    assert await logged(db) == []  # under a minute: noise
    await db.upsert_session(sess(10, "WoW", time.time() - 600))
    assert await db.delete_session(1, 10, source="manual") is False  # wrong source: kept
    assert await db.delete_session(1, 10, source="auto") is True
    assert len(await logged(db)) == 1


async def test_expired_manual_entries_end_at_their_expiry(db):
    t = time.time()
    await db.upsert_session(sess(10, "WoW", t - 7200, source="manual", expires=t - 3600))
    await db.expire_sessions()
    (_, _, start, end), = await logged(db)
    assert end - start == pytest.approx(3600)


async def test_after_a_restart_stale_entries_end_when_the_bot_went_offline(db):
    t = time.time()
    await db.upsert_session(sess(10, "WoW", t - 5 * 3600))
    await db.delete_auto_sessions_except(1, set(), ended_at=t - 4 * 3600)
    (_, _, start, end), = await logged(db)
    assert end - start == pytest.approx(3600)


async def test_very_long_entries_are_capped(db):
    t = time.time()
    await db.upsert_session(sess(10, "WoW", t - 30 * 3600))
    await db.delete_session(1, 10)
    (_, _, start, end), = await logged(db)
    assert end - start == 12 * 3600


async def test_play_entries_include_current_players(db):
    t = time.time()
    await db.upsert_session(sess(10, "WoW", t - 7200))
    await db.upsert_session(sess(10, "Valheim", t - 3600))
    entries = await db.play_entries(1, t - 86400, t + 1)
    assert sorted(e.game_key for e in entries) == ["valheim", "wow"]


def test_aggregate_clips_to_the_period_and_ranks():
    entries = [
        PlayEntry(1, "wow", "World of Warcraft", 0, 10_000),
        PlayEntry(2, "wow", "World of Warcraft", 5_000, 8_000),
        PlayEntry(2, "valheim", "Valheim", 8_000, 20_000),
    ]
    stats = aggregate(entries, since=5_000, until=15_000)
    assert [(g.game_key, g.seconds, len(g.players)) for g in stats.games] == [
        ("wow", 8_000, 2), ("valheim", 7_000, 1)]
    assert [(p.user_id, p.seconds) for p in stats.players] == [(2, 10_000), (1, 5_000)]


def test_fmt_duration():
    assert fmt_duration(59 * 60) == "59 min"
    assert fmt_duration(90 * 60) == "1 h 30 min"
    assert fmt_duration(2 * 3600) == "2 h"
    assert fmt_duration(34.4 * 3600) == "34 h"


def test_last_week_is_monday_to_monday_in_server_time():
    start, end = last_week_range(datetime(2026, 12, 16, 12, 0, tzinfo=TZ), TZ)
    assert (start.isoformat(), end.isoformat()) == ("2026-12-07T00:00:00+01:00", "2026-12-14T00:00:00+01:00")
    assert week_id(datetime(2026, 12, 16, tzinfo=TZ), TZ) == "2026-W51"


async def test_render_stats():
    entries = [PlayEntry(1, "wow", "World of Warcraft", 0, 7200), PlayEntry(2, "valheim", "Valheim", 0, 3600)]
    stats = aggregate(entries, 0, 10_000)
    text = str(render_stats(stats, "Last 7 days", {1: "UseLess"}).to_components())
    assert "World of Warcraft" in text and "UseLess" in text and "<@2>" in text and "LAST 7 DAYS" in text
    text = str(render_member_stats(stats, "Last 7 days", "Luna", 2).to_components())
    assert "Valheim" in text and "#2 of 2" in text
    empty = str(render_stats(aggregate([], 0, 1), "All time", {}).to_components())
    assert "Nothing recorded" in empty
