"""Dominik 2026-12-18: every place that shows a game's picture uses the one an admin set (/redbot board game-icon)."""
import time
from datetime import date
from unittest.mock import AsyncMock, MagicMock

from redbot.db import Game, GameServer, PlannedSession, WishGame

STEAM = "https://steam/header.jpg"
ADMIN = "https://example.com/admin.png"
AUTO = Game("wow", "WoW", "https://discord/icon.png", None, False, None, banner_url=STEAM)
SET = Game("wow", "WoW", ADMIN, None, True, None, banner_url=STEAM)


def test_wide_picture_rule():
    assert AUTO.wide_picture == STEAM
    assert SET.wide_picture == ADMIN
    # An admin picture without any automatic artwork is still shown big.
    assert Game("x", "X", ADMIN, None, True, None).wide_picture == ADMIN
    # No artwork, no admin picture: nothing big (the icon is shown small instead).
    assert Game("x", "X", "https://icon", None, False, None).wide_picture is None


def _server_card(game):
    from redbot.server_cards import render_server_card
    server = GameServer(1, 1, 1, "wow", "WoW", "93.184.215.14", 2456, "auto", None, None, None, False, None, None, 0.0)
    return str(render_server_card(server, game, None).to_components())


def _session_card(game):
    from redbot.planner import render_session_card
    now = time.time()
    s = PlannedSession(7, 1, 10, "wow", "WoW", None, now + 3600, now + 7200, None, "planned", False, None, None,
                       None, now)
    return str(render_session_card(s, game, {"going": [], "maybe": []}, {}, now, False).to_components())


def _wish_card(game):
    from redbot.wishlist import render_wish_card
    w = WishGame(1, 1, "wow", "WoW", [], [], [], None, 10, 0.0, None)
    return str(render_wish_card(w, game, [], {}, date(2026, 12, 18), False).to_components())


def test_every_card_uses_the_admin_picture():
    for render in (_server_card, _session_card, _wish_card):
        assert STEAM in render(AUTO), render.__name__
        text = render(SET)
        assert ADMIN in text and STEAM not in text, render.__name__


async def test_discord_events_get_the_admin_picture():
    from redbot.cogs.sessions import Sessions

    event = MagicMock()
    event.edit = AsyncMock()
    guild = MagicMock()
    guild.get_scheduled_event.return_value = event
    bot = MagicMock()
    bot.get_guild.return_value = guild
    now = time.time()
    planned = [PlannedSession(i, 1, 10, key, "G", None, now + 3600, now + 7200, None, "planned", False, None, None, eid,
                              now) for i, key, eid in ((1, "wow", 55), (2, "wow", None), (3, "cs2", 66))]
    bot.db.upcoming_planned = AsyncMock(return_value=planned)
    bot.resolver = None  # card_game falls back to the saved game
    bot.db.get_game = AsyncMock(return_value=SET)
    cog = Sessions.__new__(Sessions)
    cog.bot = bot
    fetched = []

    async def fetch(url):
        fetched.append(url)
        return b"png"
    cog._fetch_image = fetch

    assert await cog.refresh_event_pictures(1, "wow") == 1  # only the wow event that has a Discord event
    assert fetched == [ADMIN]
    event.edit.assert_awaited_once_with(image=b"png")
