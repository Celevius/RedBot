"""Other stores' prices (stores.py) and how they show (prices.py, cogs/prices.py). The payloads are trimmed copies of
real answers from GOG's and Microsoft's catalogue APIs (checked live 2026-12-19)."""

import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from redbot import prices as prices_module
from redbot import stores
from redbot.db import Database, Game
from redbot.prices import all_prices_text, compare, fetch, price_line, sale_badge, store_count

# The real functions; tests/conftest.py replaces them with "not sold there" for every other test.
gog_price, ms_find, ms_price = stores.gog_price, stores.ms_find, stores.ms_price

GOG_CYBERPUNK = {"products": [
    {"id": "1", "slug": "the_witcher_3_wild_hunt_game_of_the_year_edition", "title": "The Witcher 3: Wild Hunt — Remastered",
     "productType": "pack", "price": {"finalMoney": {"amount": "9.99", "currency": "EUR"},
                                      "baseMoney": {"amount": "49.99", "currency": "EUR"}}},
    {"id": "2093619782", "slug": "cyberpunk_2077", "title": "Cyberpunk 2077", "productType": "pack",
     "price": {"final": "17,99 €", "base": "59,99 €", "discount": "-70%",
               "finalMoney": {"amount": "17.99", "currency": "EUR", "discount": "42.00"},
               "baseMoney": {"amount": "59.99", "currency": "EUR"}},
     "storeLink": "https://www.gog.com/en/game/cyberpunk_2077"}]}
MS_SUGGEST = {"ResultSets": [{"Suggests": [
    {"Title": "Valheim Deluxe", "Metas": [{"Key": "BigCatalogId", "Value": "9XXXXXXXXXXX"}]},
    {"Title": "Valheim", "Metas": [{"Key": "Other", "Value": "x"}, {"Key": "BigCatalogId", "Value": "9NCBL78CG9N7"}]}]}]}
MS_VALHEIM = {"Products": [{"ProductKind": "Game", "DisplaySkuAvailabilities": [
    {"Sku": {"SkuType": "full"}, "Availabilities": [
        {"Actions": ["Details", "Fulfill", "Purchase", "Browse"],
         "OrderManagementData": {"Price": {"CurrencyCode": "EUR", "ListPrice": 23.99, "MSRP": 29.99}}},
        {"Actions": ["License", "Details"],
         "OrderManagementData": {"Price": {"CurrencyCode": "USD", "ListPrice": 0.0, "MSRP": 0.0}}}]},
    {"Sku": {"SkuType": "trial"}, "Availabilities": [
        {"Actions": ["Purchase"], "OrderManagementData": {"Price": {"CurrencyCode": "EUR", "ListPrice": 0.0}}}]}]}]}


class Resp:
    def __init__(self, status, data):
        self.status, self.data = status, data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self, content_type=None):
        return self.data


class Session:
    """Answers by URL; remembers the requests."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def get(self, url, params=None, **kw):
        self.calls.append((url, params))
        status, data = self.answers.get(url, (404, None))
        return Resp(status, data)


def test_normalize_money_and_ids():
    assert stores.normalize("Deep Rock Galactic™") == stores.normalize("deep  rock galactic")
    assert stores.normalize("Valheim Deluxe") != stores.normalize("Valheim")
    assert stores.money("19.5", "EUR") == "19,50€" and stores.money(16.24, "GBP") == "£16.24"
    assert stores.money(None, "EUR") is None
    assert stores.gog_slug("https://www.gog.com/en/game/cyberpunk_2077") == "cyberpunk_2077"
    assert stores.gog_slug("https://www.gog.com/game/witcher") == "witcher" and stores.gog_slug("https://x.com") is None
    assert stores.ms_id("https://www.xbox.com/de-DE/games/store/deep-rock-galactic/9NHFVWX1V7QJ") == "9NHFVWX1V7QJ"
    assert stores.ms_id("https://www.xbox.com/en-gb/games/store/_/bx3m8l83bbrw?x=1") == "BX3M8L83BBRW"
    assert stores.ms_id("https://store.steampowered.com/app/123456789012/") is None
    assert stores.battlenet_url("https://eu.shop.battle.net/de-de/product/x") and \
        stores.battlenet_url("https://store.steampowered.com/app/1/") is None


async def test_gog_finds_the_exact_title_and_its_sale():
    session = Session({stores.GOG_CATALOG: (200, GOG_CYBERPUNK)})
    found = await gog_price(session, "DE", title="Cyberpunk 2077")
    assert found == {"shop": "GOG", "price": "17,99€", "regular": "59,99€", "cut": 70, "amount": 17.99,
                     "url": "https://www.gog.com/en/game/cyberpunk_2077", "id": "cyberpunk_2077"}
    assert session.calls[0][1]["countryCode"] == "DE" and session.calls[0][1]["currencyCode"] == "EUR"
    assert await gog_price(session, "DE", title="The Witcher 3: Wild Hunt") is None  # only an edition: no match
    found = await gog_price(session, "DE", slug="the_witcher_3_wild_hunt_game_of_the_year_edition")  # admin link
    assert found["price"] == "9,99€" and found["cut"] == 80
    assert await gog_price(session, "GB", title="Cyberpunk 2077") is None  # answer in € for a £ request: ignored
    with pytest.raises(stores.NoAnswer):
        await gog_price(Session({}), "DE", title="Cyberpunk 2077")


async def test_microsoft_store_search_and_price():
    session = Session({stores.MS_SEARCH: (200, MS_SUGGEST), stores.MS_PRODUCTS: (200, MS_VALHEIM)})
    assert await ms_find(session, "Valheim") == "9NCBL78CG9N7"
    assert await ms_find(session, "Valheim: Ashlands") is None
    found = await ms_price(session, "9NCBL78CG9N7", "DE")
    assert found == {"shop": "Microsoft Store", "price": "23,99€", "regular": "29,99€", "cut": 20, "amount": 23.99,
                     "url": "https://www.xbox.com/de-de/games/store/_/9NCBL78CG9N7", "id": "9NCBL78CG9N7"}
    assert await ms_price(session, "9NCBL78CG9N7", "GB") is None  # € answer for the UK: ignored
    with pytest.raises(stores.NoAnswer):
        await ms_find(Session({}), "Valheim")


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "s.sqlite3"))
    await d.connect()
    yield d
    await d.close()


def gog(price, amount, cut=0, regular=None, shop="GOG"):
    return {"shop": shop, "price": price, "regular": regular, "cut": cut, "url": f"https://{shop.lower()}/x",
            "amount": amount, "id": "the_slug"}


async def test_fetch_compares_steam_gog_microsoft_and_adds_battlenet(db, monkeypatch):
    steam = {"DE": {"final": "29,99€", "initial": "", "discount": 0}, "GB": {"final": "£24.99", "discount": 0}}
    monkeypatch.setattr(prices_module, "lookup_steam_price", AsyncMock(side_effect=lambda s, a, c: steam[c]))
    monkeypatch.setattr(stores, "gog_price", AsyncMock(side_effect=lambda s, c, title=None, slug=None: dict(
        gog("19,49€", 19.49, 35, "29,99€") if c == "DE" else gog("£16.24", 16.24, 35, "£24.99"))))
    monkeypatch.setattr(stores, "ms_find", AsyncMock(return_value="9NCBL78CG9N7"))
    monkeypatch.setattr(stores, "ms_price", AsyncMock(return_value=None))
    game = Game("drg", "Deep Rock Galactic", None, "https://store.steampowered.com/app/548430/", False, 0)
    await db.set_store_link("drg", "Battle.net", "https://eu.shop.battle.net/drg")
    prices, answered = await fetch(object(), db, game, {})
    assert answered and prices["ids"] == {"GOG": "the_slug", "Microsoft Store": "9NCBL78CG9N7"}
    assert [d["shop"] for d in prices["stores"]["DE"]["deals"]] == ["GOG", "Steam"]
    assert prices["links"] == [{"shop": "Battle.net", "url": "https://eu.shop.battle.net/drg"}]
    assert compare(prices) and store_count(prices) == 3
    assert price_line(prices) == "💶 **Best price:** **-35% 19,49€ · £16.24** at [GOG](https://gog/x) · Steam 29,99€"
    assert sale_badge(prices) == "-35% at GOG"
    text = all_prices_text("Deep Rock Galactic", prices, time.time())
    assert "[GOG](https://gog/x): **-35%** **19,49€ · £16.24** (was ~~29,99€ · £24.99~~)" in text
    assert "[Steam](https://store.steampowered.com/app/548430/): **29,99€ · £24.99**" in text
    assert "[Battle.net](https://eu.shop.battle.net/drg): see the price on the store page" in text
    # The Microsoft id is remembered: no second search.
    await fetch(object(), db, game, prices)
    assert stores.ms_find.await_count == 1


async def test_admin_can_hide_a_store_and_a_silent_store_keeps_its_old_price(db, monkeypatch):
    game = Game("cp", "Cyberpunk 2077", None, None, False, 0)
    old = {"stores": {"DE": {"deals": [gog("17,99€", 17.99)]}, "GB": {"deals": []}}, "ids": {"GOG": "cyberpunk_2077"}}
    monkeypatch.setattr(stores, "gog_price", AsyncMock(side_effect=stores.NoAnswer("GOG")))
    prices, answered = await fetch(object(), db, game, old)
    assert not answered and prices["stores"]["DE"]["deals"][0]["price"] == "17,99€"
    assert price_line(prices) == "💶 **Best price:** **17,99€** at [GOG](https://gog/x)"  # not on Steam: no Steam part
    await db.set_store_link("cp", "GOG", "")
    prices, answered = await fetch(object(), db, game, old)
    assert answered and prices["stores"]["DE"]["deals"] == [] and price_line(prices) is None
    assert stores.gog_price.await_count == 2  # hidden: not asked any more


async def test_only_steam_keeps_the_old_steam_line():
    prices = {"DE": {"final": "29,99€", "discount": 0}, "GB": {"final": "£24.99", "discount": 0},
              "stores": {"DE": {"deals": [{"shop": "Steam", "price": "29,99€", "regular": None, "cut": 0,
                                           "url": None, "amount": 29.99}]}}, "links": []}
    assert price_line(prices) == "💶 Steam: 29,99€ · £24.99" and not compare(prices) and sale_badge(prices) is None
    assert prices_module.amount_of("1.234,50€") == 1234.5 and prices_module.amount_of("£12.49") == 12.49
    assert prices_module.amount_of("29€") == 29.0 and prices_module.amount_of("free") is None


async def test_all_prices_button_and_store_link_command(db, monkeypatch):
    from redbot.cogs.prices import Prices
    game = Game("cp", "Cyberpunk 2077", None, None, False, 0)
    await db.save_game(game)
    board = SimpleNamespace(sync=AsyncMock())
    bot = SimpleNamespace(db=db, http_session=object(), board=board, get_cog=lambda name: None,
                          resolver=SimpleNamespace(resolve=AsyncMock(return_value=game)))
    cog = Prices(bot)

    def interaction():
        i = MagicMock(guild_id=1)
        i.response.send_message = AsyncMock()
        i.response.defer = AsyncMock()
        i.followup.send = AsyncMock()
        return i

    i = interaction()
    await cog.show_all(i, "cp")
    assert "No prices known" in i.response.send_message.await_args.args[0]
    i = interaction()
    await cog.store_link(i, "Cyberpunk", "GOG", "https://example.com/cp", False)
    assert "isn't a GOG game page" in i.response.send_message.await_args.args[0]
    monkeypatch.setattr(stores, "gog_price", AsyncMock(return_value=gog("17,99€", 17.99, 70, "59,99€")))
    i = interaction()
    await cog.store_link(i, "Cyberpunk", "GOG", "https://www.gog.com/en/game/cyberpunk_2077", False)
    assert stores.gog_price.await_args.kwargs["slug"] == "cyberpunk_2077"
    text = i.followup.send.await_args.args[0]
    assert "now uses this GOG link" in text and "[GOG](https://www.gog.com/en/game/cyberpunk_2077)" in text
    board.sync.assert_awaited()
    i = interaction()
    await cog.show_all(i, "cp")
    assert "-70%" in i.response.send_message.await_args.args[0]
    i = interaction()
    await cog.store_link(i, "Cyberpunk", "GOG", None, True)
    assert "no longer shown" in i.followup.send.await_args.args[0]
    assert await db.store_links("cp") == {"GOG": ""}
