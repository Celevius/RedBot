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
