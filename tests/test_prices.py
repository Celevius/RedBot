"""Steam prices for the board's sale adverts and the Blackboard's picture strip."""

import io
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from PIL import Image

from redbot import prices as prices_module
from redbot.banner_image import HEIGHT, STRIP_HEIGHT, WIDTH, compose, strip, with_badge
from redbot.blackboard import sale_badge
from redbot.db import Database, Game
from redbot.prices import SteamPrices, sale_discount, sale_line

SALE = {"DE": {"final": "14,99€", "initial": "29,99€", "discount": 50},
        "GB": {"final": "£12.49", "initial": "£24.99", "discount": 50}}


def size(png: bytes) -> tuple[int, int]:
    return Image.open(io.BytesIO(png)).size


def test_sale_line_and_discount():
    assert sale_discount({}) == 0 and sale_line({}) is None
    assert sale_line({"DE": {"final": "19,99€", "discount": 0}}) is None
    assert sale_discount(SALE) == 50
    assert sale_line(SALE) == "🏷️ **-50% on Steam:** **14,99€ · £12.49** (was ~~29,99€ · £24.99~~)"
    assert sale_badge(SALE) == "-50%" and sale_badge({"DE": {"final": "1€"}}) is None


def test_strip_and_badge_pictures():
    banner = compose(None, "Deep Rock Galactic")
    assert size(banner) == (WIDTH, HEIGHT)
    assert size(strip(banner)) == (WIDTH, STRIP_HEIGHT) == size(strip(banner, "-50%"))
    assert strip(banner, "-50%") != strip(banner)
    assert size(with_badge(banner, "-50% on Steam")) == (WIDTH, HEIGHT) and with_badge(banner, "-50%") != banner


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "p.sqlite3"))
    await d.connect()
    yield d
    await d.close()


def game(n: int, steam: bool = True) -> Game:
    return Game(f"g{n}", f"Game {n}", None, f"https://store.steampowered.com/app/{n}/" if steam else None, False, 0)


async def test_refresh_looks_up_a_few_games_and_remembers(db, monkeypatch):
    lookup = AsyncMock(side_effect=lambda session, appid, country: SALE[country])
    monkeypatch.setattr(prices_module, "lookup_steam_price", lookup)
    p = SteamPrices(db, SimpleNamespace(http_session=object()))
    games = [game(1, steam=False), game(2), game(3), game(4), None]
    assert await p.refresh_due(games) == {"g2", "g3"}  # two per round, games without Steam skipped
    assert lookup.await_count == 4  # € and £ for each
    assert await p.cached("g2") == SALE and await p.cached("g4") == {}
    assert await p.refresh_due(games) == {"g4"}
    lookup.reset_mock()
    assert await p.refresh_due(games) == set() and lookup.await_count == 0  # all fresh for 6 hours


async def test_steam_not_answering_keeps_the_old_price_and_retries_sooner(db, monkeypatch):
    await db.save_prices("g2", SALE, time.time() - 7 * 3600)
    monkeypatch.setattr(prices_module, "lookup_steam_price", AsyncMock(return_value=None))
    p = SteamPrices(db, SimpleNamespace(http_session=object()))
    assert await p.refresh_due([game(2)]) == set()
    kept, checked = await db.get_prices("g2")
    assert kept == SALE
    assert time.time() - checked == pytest.approx(prices_module.REFRESH - prices_module.RETRY, abs=5)


async def test_no_web_session_no_lookup(db):
    assert await SteamPrices(db, SimpleNamespace()).refresh_due([game(2)]) == set()
