"""Runs the session and stats features on a real RedBot (real database, real board, real cogs) instead of mocks.

Unit tests mock the bot, so they can't notice when one feature calls something another feature renamed or
removed. v0.6.2 crashed that way: the sessions calendar called a private board helper that the board no longer had.
"""

import os
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from redbot.bot import RedBot
from redbot.config import Config
from redbot.db import Session
from redbot.members import display_names


class FakeGuild:
    def __init__(self, members: dict[int, str], api_members: dict[int, str] | None = None):
        self.id = 1
        self._members = members
        self._api = api_members or {}

    def get_member(self, uid):
        name = self._members.get(uid)
        return SimpleNamespace(id=uid, display_name=name) if name else None

    async def fetch_member(self, uid):
        if uid in self._api:
            return SimpleNamespace(id=uid, display_name=self._api[uid])
        raise discord.NotFound(MagicMock(status=404), "Unknown Member")


@pytest.fixture
async def bot(tmp_path, monkeypatch):
    b = RedBot(Config("x", str(tmp_path / "bot.sqlite3"), None, True, 3, 60))
    await b.db.connect()
    for ext in ("redbot.cogs.playing", "redbot.cogs.sessions", "redbot.cogs.raidhelper", "redbot.cogs.stats", "redbot.cogs.recap", "redbot.cogs.servers",
                "redbot.cogs.wishlist", "redbot.cogs.blackboard", "redbot.cogs.admin"):
        await b.load_extension(ext)
    stop_loops(b)  # the background loops would wait for a Discord login; the tests call their steps directly
    guild = FakeGuild({10: "UseLess"}, api_members={20: "Luna"})
    monkeypatch.setattr(b, "get_guild", lambda gid: guild if gid == 1 else None)
    yield b
    await b.db.close()


def stop_loops(b):
    for cog in b.cogs.values():
        for loop in ("loop", "rescan", "remind_expiring"):
            if hasattr(cog, loop):
                getattr(cog, loop).cancel()


async def test_display_names_uses_cache_then_api_and_skips_members_who_left(bot):
    assert await display_names(bot, 1, {10, 20, 30}) == {10: "UseLess", 20: "Luna"}
    assert await display_names(bot, 999, {10}) == {}


async def test_calendar_and_session_card_render_on_the_real_bot(bot):
    sessions = bot.get_cog("Sessions")
    s = await bot.db.create_planned(1, 10, "wow", "World of Warcraft", "raid", time.time() + 3600,
                                    time.time() + 7200, 5)
    await bot.db.set_signup(s.id, 20, "maybe")
    view, png = await sessions.calendar(1)
    text = str(view.to_components())
    assert "World of Warcraft" in text and "<@10>" in text and "🤔 <@20>" in text
    assert "attachment://calendar.png" in text and png.startswith(b"\x89PNG")

    interaction = MagicMock()
    interaction.guild_id = 1
    interaction.user.id = 10
    interaction.response.send_message = AsyncMock()
    await sessions.show_session(interaction, s.id)
    card = str(interaction.response.send_message.await_args.kwargs["view"].to_components())
    assert "UseLess" in card and "Luna" in card


async def test_sync_calendar_posts_and_then_edits_in_place(bot, monkeypatch):
    sessions = bot.get_cog("Sessions")
    await bot.db.set_setting(1, "sessions_channel_id", 55)
    channel = MagicMock()
    posted = MagicMock(id=777)
    posted.edit = AsyncMock()
    channel.send = AsyncMock(return_value=posted)
    edit = AsyncMock()
    channel.get_partial_message.return_value.edit = edit
    monkeypatch.setattr(sys.modules[type(sessions).__module__], "get_text_channel", AsyncMock(return_value=channel))
    await sessions.sync_calendar(1)
    assert channel.send.await_count == 1
    # posted without pings and with the picture, then edited so the names become clickable
    sent = channel.send.await_args.kwargs
    assert sent["allowed_mentions"].users is False and sent["file"].filename == "calendar.png"
    assert posted.edit.await_args.kwargs["allowed_mentions"].users is True
    await sessions.sync_calendar(1)
    assert edit.await_count == 0  # nothing changed: no edit
    await bot.db.create_planned(1, 10, "wow", "World of Warcraft", None, time.time() + 3600, time.time() + 7200, None)
    await sessions.sync_calendar(1)
    assert channel.send.await_count == 1 and edit.await_count == 1
    assert edit.await_args.kwargs["attachments"][0].filename == "calendar.png"


async def test_session_loop_runs_without_errors(bot, monkeypatch, caplog):
    sessions = bot.get_cog("Sessions")
    await bot.db.set_setting(1, "sessions_channel_id", 55)
    monkeypatch.setattr(sys.modules[type(sessions).__module__], "get_text_channel", AsyncMock(return_value=None))
    await sessions.loop.coro(sessions)
    assert "Session loop failed" not in caplog.text


async def test_stats_render_on_the_real_bot(bot):
    stats = bot.get_cog("Stats")
    now = time.time()
    await bot.db.conn.execute(
        "INSERT INTO play_log (guild_id, user_id, game_key, game_name, source, started_at, ended_at) "
        "VALUES (1, 10, 'wow', 'World of Warcraft', 'auto', ?, ?)", (now - 7200, now - 3600))
    await bot.db.conn.commit()
    text = str((await stats.build(1, now - 86400, now, "Last 7 days")).to_components())
    assert "World of Warcraft" in text and "UseLess" in text


def test_cogs_only_use_public_helpers_of_other_modules():
    """Feature cogs must not reach into another component's private methods (self.bot.<x>._name)."""
    import re
    root = os.path.join(os.path.dirname(__file__), "..", "redbot", "cogs")
    offenders = []
    for name in os.listdir(root):
        if name.endswith(".py"):
            with open(os.path.join(root, name), encoding="utf-8") as f:
                for i, line in enumerate(f, 1):
                    if re.search(r"self\.bot\.\w+\._[a-z]", line):
                        offenders.append(f"{name}:{i}: {line.strip()}")
    assert not offenders, "\n".join(offenders)


async def test_calendar_without_attach_files_falls_back_to_text_and_warns_once(bot, monkeypatch, caplog):
    sessions = bot.get_cog("Sessions")
    await bot.db.set_setting(1, "sessions_channel_id", 55)
    await bot.db.create_planned(1, 10, "wow", "World of Warcraft", None, time.time() + 3600, time.time() + 7200, None)
    channel = MagicMock()
    channel.permissions_for.return_value = discord.Permissions(view_channel=True, send_messages=True,
                                                               embed_links=True, read_message_history=True)
    posted = MagicMock(id=777)
    posted.edit = AsyncMock()
    channel.send = AsyncMock(return_value=posted)
    monkeypatch.setattr(sys.modules[type(sessions).__module__], "get_text_channel", AsyncMock(return_value=channel))
    assert await sessions.sync_calendar(1) is True
    sent = channel.send.await_args.kwargs
    assert "file" not in sent and "Attach Files" in str(sent["view"].to_components())
    assert "attachment://" not in str(sent["view"].to_components())
    assert posted.edit.await_args.kwargs["attachments"] == []
    await sessions.sync_calendar(1)
    assert caplog.text.count("No Attach Files permission") == 1


async def test_calendar_errors_never_break_session_commands(bot, monkeypatch, caplog):
    sessions = bot.get_cog("Sessions")
    await bot.db.set_setting(1, "sessions_channel_id", 55)
    await bot.db.set_setting(1, "calendar_message_id", 777)
    channel = MagicMock()
    forbidden = discord.Forbidden(MagicMock(status=403, reason="Forbidden"), {"code": 50013, "message": "Missing Permissions"})
    channel.get_partial_message.return_value.edit = AsyncMock(side_effect=forbidden)
    monkeypatch.setattr(sys.modules[type(sessions).__module__], "get_text_channel", AsyncMock(return_value=channel))
    assert await sessions.sync_calendar(1) is False
    await bot.db.create_planned(1, 10, "wow", "World of Warcraft", None, time.time() + 3600, time.time() + 7200, None)
    assert await sessions.sync_calendar(1) is False
    assert caplog.text.count("Could not update the event calendar") == 1


async def test_still_playing_loop_runs_on_the_real_bot(bot, monkeypatch, caplog):
    """The "Are you still playing it?" DM is built and sent on the real bot."""
    playing = bot.get_cog("Playing")
    bot.get_guild(1).name = "Redemption"
    user = SimpleNamespace(send=AsyncMock())
    monkeypatch.setattr(bot, "get_user", lambda uid: user)
    t = time.time()
    await bot.db.upsert_session(Session(1, 10, "gta", "GTA", None, False, "manual", t - 6.5 * 86400, t + 43200))
    await playing.remind_expiring.coro(playing)
    assert "Still-playing reminders failed" not in caplog.text
    assert "still playing **GTA**" in user.send.await_args.args[0]
    assert len(user.send.await_args.kwargs["view"].children) == 2
    assert await bot.db.sessions_to_remind(t, lambda d: 86400) == []
