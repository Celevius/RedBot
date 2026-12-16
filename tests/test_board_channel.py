from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord

from redbot.board import get_text_channel
from redbot.cogs.playing import NOT_IN_SERVER, Playing


def make_interaction(guild_id=1):
    interaction = MagicMock()
    interaction.guild_id = guild_id
    interaction.response.defer = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


def sent_text(interaction):
    return interaction.followup.send.await_args.args[0]


async def test_get_text_channel_falls_back_to_api_and_handles_forbidden():
    client = MagicMock()
    client.get_channel.return_value = None
    text = MagicMock(spec=discord.TextChannel)
    client.fetch_channel = AsyncMock(return_value=text)
    assert await get_text_channel(client, 5) is text

    response = SimpleNamespace(status=403, reason="Forbidden")
    client.fetch_channel = AsyncMock(side_effect=discord.Forbidden(response, "Missing Access"))
    assert await get_text_channel(client, 5) is None


async def test_board_channel_when_bot_is_not_in_server():
    bot = MagicMock()
    bot.get_guild.return_value = None
    interaction = make_interaction()
    await Playing.board_channel.callback(Playing(bot), interaction, SimpleNamespace(id=5))
    assert sent_text(interaction) == NOT_IN_SERVER


async def test_board_channel_when_bot_cannot_see_channel(monkeypatch):
    bot = MagicMock()
    bot.get_guild.return_value = MagicMock()
    monkeypatch.setattr("redbot.cogs.playing.get_text_channel", AsyncMock(return_value=None))
    interaction = make_interaction()
    await Playing.board_channel.callback(Playing(bot), interaction, SimpleNamespace(id=5))
    assert "View Channel" in sent_text(interaction)


async def test_board_channel_reports_missing_permissions(monkeypatch):
    bot = MagicMock()
    bot.get_guild.return_value = MagicMock()
    channel = MagicMock(spec=discord.TextChannel)
    channel.mention = "#bot_test"
    channel.permissions_for.return_value = discord.Permissions(view_channel=True, send_messages=True)
    monkeypatch.setattr("redbot.cogs.playing.get_text_channel", AsyncMock(return_value=channel))
    interaction = make_interaction()
    await Playing.board_channel.callback(Playing(bot), interaction, SimpleNamespace(id=5))
    assert "Embed Links" in sent_text(interaction) and "Read Message History" in sent_text(interaction)


async def test_scan_adds_members_already_playing(tmp_path, monkeypatch):
    from redbot.board import GameResolver
    from redbot.db import Database
    from redbot.games import DiscordCatalog

    async def no_steam(session, name):
        return None

    monkeypatch.setattr("redbot.board.lookup_steam", no_steam)
    db = Database(str(tmp_path / "t.sqlite3"))
    await db.connect()
    await db.set_board_channel(1, 99)
    catalog = DiscordCatalog()
    catalog.load([])
    bot = MagicMock()
    bot.db = db
    bot.config.auto_detect = True
    bot.resolver = GameResolver(db, http=None, catalog=catalog)

    wow = discord.Activity(type=discord.ActivityType.playing, name="World of Warcraft")
    playing = SimpleNamespace(id=10, display_name="Wow Player", bot=False, activities=(wow,), guild=SimpleNamespace(id=1))
    idle = SimpleNamespace(id=11, display_name="Idle", bot=False, activities=(), guild=SimpleNamespace(id=1))
    guild = SimpleNamespace(id=1, chunked=True, members=[playing, idle])

    await Playing(bot).scan_guild(guild)
    sessions = await db.guild_sessions(1)
    assert [(s.user_id, s.game_name, s.source) for s in sessions] == [(10, "World of Warcraft", "auto")]
    await db.close()



async def test_scan_handles_competing_activity_and_keeps_going(tmp_path, monkeypatch):
    from redbot.cogs.playing import playing_activity

    competing = discord.Activity(type=discord.ActivityType.competing, name="WoW Forever")
    custom = discord.CustomActivity(name="Playing WoW")
    assert playing_activity(SimpleNamespace(activities=(competing,)))[0] == "WoW Forever"
    assert playing_activity(SimpleNamespace(activities=(custom,))) is None


async def test_version_command_shows_version():
    from redbot import __version__

    bot = MagicMock()
    bot.started_at = 1_700_000_000
    interaction = MagicMock()
    interaction.response.send_message = AsyncMock()
    await Playing.version.callback(Playing(bot), interaction)
    text = interaction.response.send_message.await_args.args[0]
    assert __version__ in text and "<t:1700000000:R>" in text


async def test_refresh_without_board_channel_says_so(tmp_path):
    from redbot.board import BoardManager
    from redbot.cogs.playing import BOARD_STATUS
    from redbot.db import Database

    db = Database(str(tmp_path / "t.sqlite3"))
    await db.connect()
    bot = MagicMock()
    bot.board = BoardManager(MagicMock(), db, refresh_seconds=1)
    bot.config.auto_detect = True
    interaction = make_interaction()
    await Playing.board_refresh.callback(Playing(bot), interaction)
    assert sent_text(interaction) == BOARD_STATUS["no_channel"]
    await db.close()
