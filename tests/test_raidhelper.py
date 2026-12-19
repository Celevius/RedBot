"""Raid-Helper import: parsing the API answer, and the sync into the event calendar on a real RedBot."""

import json
import sqlite3
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from redbot import raidhelper
from redbot.bot import RedBot
from redbot.config import Config
from redbot.db import Database
from redbot.raidhelper import ImportedEvent, RaidHelperError, fetch_events, parse_event, parse_events

NOW = 1_800_000_000


def raw_event(event_id="1300000000000000001", start=NOW + 86400, end=None, **extra):
    data = {"id": event_id, "title": "Molten Core", "startTime": start, "channelId": "555", "leaderId": "10",
            "description": "\n  Bring fire resistance!\nSecond line", "signUps": []}
    if end is not None:
        data["endTime"] = end
    data.update(extra)
    return data


def test_parse_event_maps_signups_and_fills_gaps():
    e = parse_event(raw_event(signUps=[
        {"userId": "20", "className": "Healer", "name": "Luna"},
        {"userId": "21", "className": "Tentative"},
        {"userId": "22", "className": "Absence"},
        {"userId": "23", "className": "Bench"},
        {"userId": "23", "className": "Tank"},        # also signed up properly: going wins
        {"userId": "24", "className": "Late"},
        {"userId": "not a user", "className": "Tank"},
    ]))
    assert e.id == "1300000000000000001" and e.title == "Molten Core"
    assert e.ends_at == e.starts_at + 2 * 3600          # no end time: 2 hours
    assert e.note == "Bring fire resistance!"
    assert e.leader_id == 10 and e.channel_id == 555
    assert e.signups == {20: "going", 21: "maybe", 23: "going", 24: "going"}
    assert e.url(1) == "https://discord.com/channels/1/555/1300000000000000001"


def test_parse_event_keeps_a_real_end_time_and_skips_broken_entries():
    assert parse_event(raw_event(end=NOW + 86400 + 3 * 3600)).ends_at == NOW + 86400 + 3 * 3600
    assert parse_event(raw_event(end=NOW + 86400 + 72 * 3600)).ends_at == NOW + 86400 + 2 * 3600  # sign-up sheet
    assert parse_event({"id": "1", "title": "", "startTime": NOW}) is None
    assert parse_event({"id": "x", "title": "Raid", "startTime": NOW}) is None
    assert parse_event({"id": "1", "title": "Raid"}) is None
    long = parse_event(raw_event(description="x" * 400))
    assert len(long.note) == raidhelper.MAX_NOTE and long.note.endswith("…")


def test_channel_filter():
    data = {"postedEvents": [raw_event("1"), raw_event("2", channelId="777"), "junk"]}
    assert [e.id for e in parse_events(data)] == ["1", "2"]
    assert [e.id for e in parse_events(data, channel_id=777)] == ["2"]


class FakeResponse:
    def __init__(self, status, data=None, text=None):
        self.status, self._data, self._text = status, data, text

    async def text(self):
        return self._text if self._text is not None else json.dumps(self._data)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, headers=None, timeout=None):
        self.calls.append((url, headers))
        return self.responses.pop(0)


async def test_fetch_reads_every_page_with_the_key():
    session = FakeSession(FakeResponse(200, {"pages": 2, "postedEvents": [raw_event("1")]}),
                          FakeResponse(200, {"pages": 2, "postedEvents": [raw_event("2")]}))
    events = await fetch_events(session, 42, "secret", now=NOW)
    assert [e.id for e in events] == ["1", "2"]
    url, headers = session.calls[0]
    assert url == "https://raid-helper.dev/api/v4/servers/42/events"
    assert headers["Authorization"] == "secret" and headers["IncludeSignUps"] == "true"
    assert [h["Page"] for _, h in session.calls] == ["1", "2"]


async def test_fetch_uses_v4_and_falls_back_to_v3_on_404():
    session = FakeSession(FakeResponse(404, {"status": "failed", "reason": "Not found"}),
                          FakeResponse(200, {"postedEvents": [raw_event("1")]}))
    events = await fetch_events(session, 42, "secret", now=NOW)
    assert [e.id for e in events] == ["1"]
    assert [url for url, _ in session.calls] == ["https://raid-helper.dev/api/v4/servers/42/events",
                                                 "https://raid-helper.dev/api/v3/servers/42/events"]


async def test_error_shows_what_raidhelper_said():
    session = FakeSession(FakeResponse(404, {"reason": "Server not found"}), FakeResponse(404, text="<html>..."))
    with pytest.raises(RaidHelperError) as e:
        await fetch_events(session, 42, "secret", now=NOW)
    assert e.value.message == "Raid-Helper answered with error 404."   # the HTML page adds nothing
    session = FakeSession(FakeResponse(404, {"reason": "nope"}), FakeResponse(401, {"reason": "Invalid API key"}))
    with pytest.raises(RaidHelperError) as e:
        await fetch_events(session, 42, "secret", now=NOW)
    assert "“Invalid API key”" in e.value.message


async def test_signups_come_from_the_single_event_when_the_list_has_none(monkeypatch):
    monkeypatch.setattr(raidhelper, "DETAIL_GAP_SECONDS", 0)
    listed = raw_event("7", lastUpdated=5)
    del listed["signUps"]
    detail = FakeResponse(200, {**raw_event("7"), "signUps": [{"userId": "20", "className": "Tank"},
                                                             {"userId": "21", "className": "Tentative"}]})
    session = FakeSession(FakeResponse(200, {"postedEvents": [listed]}), detail,
                          FakeResponse(200, {"postedEvents": [listed]}))
    cache = {}
    first = await fetch_events(session, 42, "secret", now=NOW, details=cache)
    assert first[0].signups == {20: "going", 21: "maybe"}
    assert session.calls[1][0] == "https://raid-helper.dev/api/v4/events/7"
    second = await fetch_events(session, 42, "secret", now=NOW, details=cache)   # unchanged: no second detail call
    assert second[0].signups == first[0].signups and len(session.calls) == 3


@pytest.mark.parametrize("status,words", [(401, "refused the API key"), (429, "too often"), (500, "error 500")])
async def test_fetch_errors_say_what_is_wrong(status, words):
    with pytest.raises(RaidHelperError) as e:
        await fetch_events(FakeSession(FakeResponse(status, text="")), 42, "bad", now=NOW)
    assert words in e.value.message and e.value.status == status


# ---------------------------------------------------------------------------------------------- on a real bot
@pytest.fixture
async def bot(tmp_path, monkeypatch):
    b = RedBot(Config("x", str(tmp_path / "bot.sqlite3"), None, True, 3, 60))
    await b.db.connect()
    for ext in ("redbot.cogs.playing", "redbot.cogs.sessions", "redbot.cogs.raidhelper", "redbot.cogs.admin"):
        await b.load_extension(ext)
    for cog in b.cogs.values():
        for loop in ("loop", "rescan", "remind_expiring"):
            if hasattr(cog, loop):
                getattr(cog, loop).cancel()
    monkeypatch.setattr(b, "get_guild", lambda gid: None)
    b.get_cog("Sessions").sync_calendar = AsyncMock()
    yield b
    await b.db.close()


def event(event_id="900", start=None, signups=None, title="Molten Core", leader=10):
    start = start or time.time() + 86400
    return ImportedEvent(id=event_id, title=title, starts_at=start, ends_at=start + 7200, channel_id=555,
                         leader_id=leader, note="Bring fire resistance", signups=signups or {})


def serve(monkeypatch, *answers):
    """Each call of fetch_events returns the next answer (a list of events, or an exception to raise)."""
    queue = list(answers)

    async def fake(session, guild_id, key, channel_id=None, now=None, details=None):
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(sys.modules["redbot.cogs.raidhelper"], "fetch_events", fake)


async def set_key(bot, key="secret"):
    await bot.db.set_setting(1, "raidhelper_key", bot.get_cog("RaidHelper").vault.encrypt(key))


async def test_import_creates_updates_and_removes_events(bot, monkeypatch):
    rh = bot.get_cog("RaidHelper")
    await set_key(bot)
    start = time.time() + 86400
    serve(monkeypatch,
          [event(signups={20: "going", 21: "maybe"}, start=start), event("901", start=start + 3600)],
          [event(signups={20: "maybe", 22: "going"}, start=start + 1800)],
          RaidHelperError(0, "Couldn't reach Raid-Helper"))

    first = await rh.sync_guild(1)
    assert (first.events, first.new, first.signups) == (2, 2, 2)
    planned = await bot.db.upcoming_planned(1)
    s = next(p for p in planned if p.external_id == "900")
    assert s.imported and s.game_name == "Molten Core" and s.organizer_id == 10 and not s.remind
    assert s.external_url == "https://discord.com/channels/1/555/900"
    assert await bot.db.signups(s.id) == {"going": [20], "maybe": [21]}   # leader not added automatically
    bot.get_cog("Sessions").sync_calendar.assert_awaited_with(1)

    second = await rh.sync_guild(1, force=True)
    assert (second.changed, second.cancelled) == (1, 1)
    s = await bot.db.get_planned(s.id)
    assert s.starts_at == pytest.approx(start + 1800)
    signups = await bot.db.signups(s.id)
    assert signups["going"] == [22] and signups["maybe"] == [20]
    assert (await bot.db.get_imported(1, "raidhelper", "901")).status == "cancelled"
    assert "moved" in [line[1] for line in await bot.db.event_log(s.id)]

    # A failed check removes nothing.
    failed = await rh.sync_guild(1, force=True)
    assert failed.error and (await bot.db.get_planned(s.id)).status == "planned"


async def test_a_deleted_event_that_comes_back_is_planned_again(bot, monkeypatch):
    await set_key(bot)
    serve(monkeypatch, [event()], [], [event()])
    rh = bot.get_cog("RaidHelper")
    await rh.sync_guild(1)
    await rh.sync_guild(1, force=True)
    assert (await bot.db.get_imported(1, "raidhelper", "900")).status == "cancelled"
    await rh.sync_guild(1, force=True)
    assert (await bot.db.get_imported(1, "raidhelper", "900")).status == "planned"


def interaction(user_id=20):
    i = MagicMock()
    i.guild_id = 1
    i.user.id = user_id
    i.user.guild_permissions = discord.Permissions(manage_guild=True)
    i.response.send_message = AsyncMock()
    i.response.edit_message = AsyncMock()
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    return i


async def test_card_sends_members_to_raidhelper_and_redbot_buttons_change_nothing(bot, monkeypatch):
    await set_key(bot)
    serve(monkeypatch, [event(signups={20: "going"})])
    await bot.get_cog("RaidHelper").sync_guild(1)
    s = (await bot.db.upcoming_planned(1))[0]
    sessions = bot.get_cog("Sessions")

    i = interaction()
    await sessions.show_session(i, s.id)
    card = str(i.response.send_message.await_args.kwargs["view"].to_components())
    assert "Sign up in Raid-Helper" in card and "https://discord.com/channels/1/555/900" in card
    assert "ps:going" not in card and "ps:cancel" not in card and "<@20>" in card

    # Old RedBot buttons (or a crafted click) don't touch Raid-Helper's list.
    await sessions.handle_session_button(interaction(30), "going", s.id)
    await sessions.handle_session_button(interaction(20), "out", s.id)
    assert await bot.db.signups(s.id) == {"going": [20], "maybe": []}
    i = interaction(10)
    await sessions.open_move_form(i, s.id)
    assert "Raid-Helper" in i.response.send_message.await_args.args[0]


async def test_a_refused_key_is_not_saved(bot, monkeypatch):
    serve(monkeypatch, RaidHelperError(401, "Raid-Helper refused the API key."))
    i = interaction()
    await bot.get_cog("RaidHelper").configure(i, "wrong", None, False, None, False)
    assert "not** saved" in i.followup.send.await_args.args[0]
    assert await bot.db.get_setting(1, "raidhelper_key") is None


async def test_setting_the_key_imports_right_away_and_stop_removes_the_events(bot, monkeypatch):
    serve(monkeypatch, [event()], [event()])
    rh = bot.get_cog("RaidHelper")
    i = interaction()
    await rh.configure(i, " good-key ", SimpleNamespace(id=555), False, None, False)
    text = i.followup.send.await_args.args[0]
    assert "API key saved" in text and "**1** upcoming" in text and "<#555>" in text
    assert await rh.api_key(1) == "good-key"
    assert await bot.db.get_setting(1, "raidhelper_channel_id") == 555
    assert len(await bot.db.upcoming_planned(1)) == 1

    i = interaction()
    await rh.configure(i, None, None, False, None, True)
    assert "import is off" in i.followup.send.await_args.args[0]
    assert await bot.db.get_setting(1, "raidhelper_key") is None
    assert await bot.db.upcoming_planned(1) == []


async def test_raidhelper_posts_and_imported_post_edits_trigger_a_refresh(bot, monkeypatch):
    rh = bot.get_cog("RaidHelper")
    calls = []
    monkeypatch.setattr(rh, "sync_soon", lambda gid: calls.append(gid))
    other = SimpleNamespace(guild=SimpleNamespace(id=1), author=SimpleNamespace(id=12345))
    raid_post = SimpleNamespace(guild=SimpleNamespace(id=1), author=SimpleNamespace(id=raidhelper.RAIDHELPER_BOT_ID))
    await rh.on_message(raid_post)
    assert calls == []                       # no key: nothing to do
    await set_key(bot)
    await rh.on_message(other)
    await rh.on_message(raid_post)
    assert calls == [1]

    serve(monkeypatch, [event()])
    await rh.sync_guild(1)
    await rh.on_raw_message_edit(SimpleNamespace(guild_id=1, message_id=123))
    await rh.on_raw_message_edit(SimpleNamespace(guild_id=1, message_id=900))
    await rh.on_raw_message_delete(SimpleNamespace(guild_id=1, message_id=900))
    assert calls == [1, 1, 1]


async def test_old_database_gets_the_import_columns(tmp_path):
    path = str(tmp_path / "old.sqlite3")
    db = Database(path)
    await db.connect()
    await db.close()
    with sqlite3.connect(path) as conn:  # make it look like a database from before this release
        conn.execute("DROP INDEX planned_sessions_external")
        for column in ("source", "external_id", "external_url"):
            conn.execute(f"ALTER TABLE planned_sessions DROP COLUMN {column}")
    conn.close()
    db = Database(path)
    await db.connect()
    cursor = await db.conn.execute("PRAGMA table_info(planned_sessions)")
    cols = [row[1] for row in await cursor.fetchall()]
    s = await db.create_planned(1, 10, "wow", "World of Warcraft", None, time.time() + 60, time.time() + 600, None)
    await db.close()
    assert {"source", "external_id", "external_url"} <= set(cols) and not s.imported
