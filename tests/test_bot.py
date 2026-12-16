from unittest.mock import AsyncMock, MagicMock

import discord

from redbot.bot import RedBot
from redbot.config import Config


async def test_commands_synced_per_server_and_global_cleared(monkeypatch):
    bot = RedBot(Config("x", ":memory:", None, True, 3, 60))
    await bot.load_extension("redbot.cogs.playing")
    bot.get_cog("Playing").rescan.cancel()
    monkeypatch.setattr(RedBot, "guilds", property(lambda self: [discord.Object(id=1), discord.Object(id=2)]))
    monkeypatch.setattr(RedBot, "application_id", 42, raising=False)
    bot.tree.sync = AsyncMock()
    bot.http.bulk_upsert_global_commands = AsyncMock()

    await bot.sync_all_commands()

    synced = sorted(call.kwargs["guild"].id for call in bot.tree.sync.await_args_list)
    assert synced == [1, 2]
    assert {c.name for c in bot.tree.get_commands(guild=discord.Object(id=1))} >= {"playing", "board"}
    bot.http.bulk_upsert_global_commands.assert_awaited_once_with(42, [])
    # Local global commands stay, so a server joined later still gets them.
    assert bot.tree.get_commands()
    await bot.close()
