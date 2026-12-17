"""Broken picture links must never reach a card (Discord shows them as a big empty box)."""

import pytest

from redbot.board import GameResolver, card_game
from redbot.db import Database, Game
from redbot.games import DiscordCatalog, GameInfo, lookup_steam
from redbot.images import ImageCheck


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "t.sqlite3"))
    await d.connect()
    yield d
    await d.close()


class FakeResponse:
    def __init__(self, status, kind="image/jpeg", payload=None):
        self.status, self.headers, self.payload = status, {"Content-Type": kind}, payload

    async def json(self, content_type=None):
        return self.payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeSession:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def get(self, url, **kwargs):
        self.calls.append(url)
        answer = self.answers.get(url, FakeResponse(404))
        if isinstance(answer, Exception):
            raise answer
        return answer


async def test_image_check_spots_missing_and_non_image_links_and_caches():
    import aiohttp
    session = FakeSession({"https://ok.jpg": FakeResponse(206),
                           "https://html.jpg": FakeResponse(200, "text/html"),
                           "https://slow.jpg": aiohttp.ClientError("timeout")})
    check = ImageCheck(session)
    assert await check.ok("https://ok.jpg")
    assert not await check.ok("https://gone.jpg")      # 404
    assert not await check.ok("https://html.jpg")      # an error page, not a picture
    assert await check.ok("https://slow.jpg")          # our network hiccup: keep the picture
    assert not await check.ok(None)
    assert await check.first_ok(None, "https://gone.jpg", "https://ok.jpg") == "https://ok.jpg"
    assert session.calls.count("https://gone.jpg") == 1  # remembered


def loaded_catalog():
    catalog = DiscordCatalog()
    catalog.load([])
    return catalog


async def test_card_game_replaces_a_broken_banner_with_one_that_loads(db, monkeypatch):
    async def steam(session, name):
        return GameInfo("Windrose", "https://new/header.jpg", "https://store/1", "https://new/header.jpg")

    monkeypatch.setattr("redbot.board.lookup_steam", steam)
    await db.save_game(Game("windrose", "Windrose", "https://old/header.jpg", "https://store/1", False, 1.0,
                            "https://old/header.jpg"))
    resolver = GameResolver(db, http=None, catalog=loaded_catalog())
    resolver.images = ImageCheck(FakeSession({"https://new/header.jpg": FakeResponse(200)}))
    bot = type("Bot", (), {"resolver": resolver, "db": db})()
    game = await card_game(bot, "windrose")
    assert game.banner_url == "https://new/header.jpg" and game.icon_url == "https://new/header.jpg"
    assert (await db.get_game("windrose")).banner_url == "https://new/header.jpg"  # repair is saved


async def test_card_game_drops_artwork_when_nothing_loads(db, monkeypatch):
    async def steam(session, name):
        return GameInfo("Windrose", "https://old/header.jpg", "https://store/1", "https://old/header.jpg")

    monkeypatch.setattr("redbot.board.lookup_steam", steam)
    await db.save_game(Game("windrose", "Windrose", None, "https://store/1", False, 1.0, "https://old/header.jpg"))
    resolver = GameResolver(db, http=None, catalog=loaded_catalog())
    resolver.images = ImageCheck(FakeSession({}))
    game = await resolver.card_game("windrose")
    assert game.banner_url is None  # no big empty box: the card shows no picture instead


async def test_steam_lookup_uses_the_stores_real_header_link():
    search = FakeResponse(200, payload={"items": [{"id": 3041230, "name": "Windrose", "type": "app"}]})
    details = FakeResponse(200, payload={"3041230": {"success": True, "data": {
        "header_image": "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps/3041230/abc/header.jpg"}}})

    class Session(FakeSession):
        def get(self, url, **kwargs):
            return search if "storesearch" in url else details

    info = await lookup_steam(Session({}), "Windrose")
    assert info.banner_url.endswith("/3041230/abc/header.jpg")
