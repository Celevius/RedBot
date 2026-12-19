"""Game prices on the board cards and Blackboard notes.

- Steam prices come from the Steam store (since 0.27).
- GOG and Microsoft Store prices are asked directly (stores.py), and Battle.net shows as a link without a price
  (Dominik 2026-12-19; IsThereAnyDeal, which covers more stores, paused new API keys until 2027).
- Dominik picked design A: one "Best price" line on the card, always shown (not only during sales), and an
  "All prices (N)" button that opens a private list of every store with links.

Prices are kept in the database (steam_prices, and each note's own copy) and refreshed in the background a few games
at a time, so drawing the board never waits for a store. The cards show € and £ (Dominik: the shared card shows a
few currencies, since Discord can't show money in each member's own currency).

Stored shape: {"DE": Steam, "GB": Steam (as games.lookup_steam_price returns them),
               "stores": {"DE": {"deals": [cheapest first, Steam included]}, "GB": ...},
               "ids": {shop: the store's id of the game}, "links": [{"shop": "Battle.net", "url": ...}]}
"""

from __future__ import annotations

import logging
import re
import time
from typing import Any

import discord
from discord import ui

from . import stores
from .db import Database, Game
from .games import lookup_steam_price, steam_appid
from .nice import nice_price

log = logging.getLogger(__name__)

COUNTRIES = ("DE", "GB")
STEAM = "Steam"
MAIN = "DE"               # the store ranking and the "Best price" follow the € prices
REFRESH = 6 * 3600        # a game's price is checked again this often (sales start and end)
RETRY = 30 * 60           # after a store didn't answer
PER_ROUND = 2             # games looked up per board refresh, to stay friendly with the store APIs
CUSTOM_ID_KEY_LEN = 80
MAX_LIST_CHARS = 3800


def _esc(text: str) -> str:
    return discord.utils.escape_markdown(text)


# ---------------------------------------------------------------- reading stored prices
def deals(prices: dict, country: str = MAIN) -> list[dict]:
    """Every store's price in one country, cheapest first (Steam included once known)."""
    per_country = prices.get("stores") if isinstance(prices, dict) else None
    found = per_country.get(country) if isinstance(per_country, dict) else None
    return [d for d in (found or {}).get("deals") or [] if isinstance(d, dict)] if isinstance(found, dict) else []


def best_deal(prices: dict) -> dict | None:
    found = deals(prices)
    return found[0] if found else None


def links(prices: dict) -> list[dict]:
    """Stores shown as a link without a price (Battle.net)."""
    found = prices.get("links") if isinstance(prices, dict) else None
    return [x for x in found or [] if isinstance(x, dict) and x.get("url")]


def store_count(prices: dict) -> int:
    return len({d["shop"] for c in COUNTRIES for d in deals(prices, c)} | {x["shop"] for x in links(prices)})


def compare(prices: dict) -> bool:
    """More than Steam is known, so the card gets the "Best price" line and the "All prices" button."""
    return any(d["shop"] != STEAM for c in COUNTRIES for d in deals(prices, c)) or bool(links(prices))


def _same_shop(prices: dict, shop: str, country: str) -> dict | None:
    return next((d for d in deals(prices, country) if d["shop"] == shop), None)


def sale_discount(prices: dict) -> int:
    """The biggest Steam discount in any shown country, 0 when not on sale."""
    return max((p.get("discount", 0) for c in COUNTRIES if isinstance(p := prices.get(c), dict)), default=0)


def sale_line(prices: dict) -> str | None:
    """'🏷️ **-50% on Steam:** **14,99€ · £12.49** (was ~~29,99€ · £24.99~~)', only while on sale on Steam."""
    if not sale_discount(prices):
        return None
    found = [prices[c] for c in COUNTRIES if isinstance(prices.get(c), dict) and prices[c].get("final")]
    now = " · ".join(p["final"] for p in found)
    was = " · ".join(p["initial"] for p in found if p.get("initial"))
    return f"🏷️ **-{sale_discount(prices)}% on Steam:** **{now}**" + (f" (was ~~{was}~~)" if was else "")


def sale_badge(prices: dict) -> str | None:
    """Red label for the card picture while the cheapest store has a sale: '-35% at GOG', '-50% on Steam'.
    Prices saved before other stores were asked: '-50%' during a Steam sale. None when not on sale."""
    best = best_deal(prices)
    if best is not None:
        return f"-{best['cut']}% {'on' if best['shop'] == STEAM else 'at'} {best['shop']}" if best["cut"] else None
    best_steam = sale_discount(prices)
    return f"-{best_steam}%" if best_steam else None


def _steam_price(prices: dict) -> str | None:
    steam = prices.get(MAIN)
    if isinstance(steam, dict) and steam.get("final"):
        return steam["final"]
    found = _same_shop(prices, "Steam", MAIN)
    return found["price"] if found else None


def _steam_line(prices: dict, nice: bool) -> str | None:
    """Steam only: '🏷️ **Steam sale: -50%** **14,99€ · £12.49** (was ...)', '💶 Steam: 19,99€ · £15.99'."""
    found = [prices[c] for c in COUNTRIES if isinstance(prices.get(c), dict)]
    if not found:
        return None
    if any(p.get("free") for p in found):
        return "🆓 Free to play on Steam"
    priced = [p for p in found if p.get("final")]
    if not priced:
        return "-# 💶 Steam: no price yet"
    now = " · ".join(p["final"] for p in priced)
    discount = max(p.get("discount", 0) for p in priced)
    if discount:
        was = " · ".join(p["initial"] for p in priced if p.get("initial"))
        tag = " · *nice price*" if nice and nice_price(discount, [p["final"] for p in priced]) else ""
        return f"🏷️ **Steam sale: -{discount}%** **{now}**" + (f" (was ~~{was}~~)" if was else "") + tag
    return f"💶 Steam: {now}" + (" · *nice price*" if nice and nice_price(0, [p["final"] for p in priced]) else "")


def _shop(d: dict) -> str:
    return f"[{_esc(d['shop'])}]({d['url']})" if d.get("url") else _esc(d["shop"])


def price_line(prices: dict, nice: bool = False) -> str | None:
    """The price line on a card, always shown (Dominik 2026-12-19, design A):
    '💶 **Best price:** **-35% 19,49€ · £16.24** at [GOG](…) · Steam 29,99€'.
    When only Steam has the game, the Steam line as before. None when no price is known.
    nice: the 69 easter eggs are on; -69% or a price ending in 69 cents gets a "nice price" tag."""
    if not isinstance(prices, dict):
        return None
    if any(isinstance(prices.get(c), dict) and prices[c].get("free") for c in COUNTRIES):
        return "🆓 Free to play on Steam"
    best = best_deal(prices)
    if best is None or best["shop"] == STEAM and not compare(prices):
        return _steam_line(prices, nice)
    other = _same_shop(prices, best["shop"], "GB")
    shown = [best["price"]] + ([other["price"]] if other else [])
    cut = f"-{best['cut']}% " if best["cut"] else ""
    line = f"💶 **Best price:** **{cut}{' · '.join(shown)}** {'on' if best['shop'] == STEAM else 'at'} {_shop(best)}"
    steam = _steam_price(prices)
    if best["shop"] != STEAM and steam:
        line += f" · Steam {steam}"
    if nice and nice_price(best["cut"], shown):
        line += " · *nice price*"
    return line


def all_prices_text(title: str, prices: dict, checked_at: float | None = None) -> str:
    """The private list behind "All prices (N)": every store with its link, € and £, cheapest first;
    Battle.net as a link without a price."""
    rows: dict[str, dict[str, dict]] = {}
    for country in COUNTRIES:
        for d in deals(prices, country):
            rows.setdefault(d["shop"], {})[country] = d
    lines = [f"### 💶 {_esc(title)} · prices"]
    for shop, by_country in sorted(rows.items(), key=lambda r: (r[1].get(MAIN, {}).get("amount", 1e9), r[0])):
        first = by_country.get(MAIN) or next(iter(by_country.values()))
        now = " · ".join(by_country[c]["price"] for c in COUNTRIES if c in by_country)
        cut = first.get("cut") or 0
        was = " · ".join(by_country[c]["regular"] for c in COUNTRIES if c in by_country and by_country[c].get("regular"))
        lines.append(f"{_shop(first)}: " + (f"**-{cut}%** **{now}**" if cut else f"**{now}**")
                     + (f" (was ~~{was}~~)" if cut and was else ""))
    for x in links(prices):
        lines.append(f"{_shop(x)}: see the price on the store page")
    if len(lines) == 1:
        lines.append(_steam_line(prices, False) or "No prices known yet. RedBot checks them every few hours.")
    foot = ([f"checked <t:{int(checked_at)}:R>"] if checked_at else []) + \
        ["official stores only: Steam, GOG, Microsoft Store, Battle.net"]
    return ("\n".join(lines) + "\n-# " + " · ".join(foot))[:MAX_LIST_CHARS]


# ---------------------------------------------------------------- looking prices up
def amount_of(text: str | None) -> float | None:
    """'14,99€' -> 14.99, '£1,234.50' -> 1234.5, '1.234,50€' -> 1234.5 (Steam's formatted prices)."""
    found = re.search(r"\d[\d.,]*", text or "")
    if not found:
        return None
    number = found.group(0).rstrip(".,")
    parts = re.match(r"^(.*?)[.,](\d{1,2})$", number)
    try:
        if parts:
            return float(re.sub(r"[.,]", "", parts.group(1)) + "." + parts.group(2))
        return float(re.sub(r"[.,]", "", number))
    except ValueError:
        return None


def steam_deal(steam: dict | None, url: str | None) -> dict | None:
    """The Steam price in the same shape as the other stores, for comparing and the All prices list."""
    if not isinstance(steam, dict) or not steam.get("final"):
        return None
    value = amount_of(steam["final"])
    if value is None:
        return None
    cut = int(steam.get("discount") or 0)
    return {"shop": STEAM, "price": steam["final"], "regular": steam.get("initial") or None if cut else None,
            "cut": cut, "url": url, "amount": value}


async def _ms_product(session, game: Game, ids: dict, link: str | None) -> str | None:
    """The game's Microsoft Store id: from an admin's link, remembered, or searched by name."""
    product = stores.ms_id(link) or ids.get(stores.MICROSOFT) or await stores.ms_find(session, game.display_name)
    if product:
        ids[stores.MICROSOFT] = product
    return product


async def _store_price(session, shop: str, country: str, game: Game, ids: dict, link: str | None,
                       ms_product: str | None) -> dict | None:
    """One store's price in one country; remembers the store's id of the game in `ids`."""
    if shop == stores.GOG:
        slug = stores.gog_slug(link) or ids.get(shop)
        found = await stores.gog_price(session, country, title=None if slug else game.display_name, slug=slug)
        if found:
            ids[shop] = found.pop("id", None) or slug
        return found
    return await stores.ms_price(session, ms_product, country) if ms_product else None


async def fetch(session: Any, db: Database, game: Game, old: dict) -> tuple[dict, bool]:
    """Fresh prices for one game from Steam (if it's on Steam), GOG and the Microsoft Store, plus the Battle.net
    link. Returns (prices, answered); when a store doesn't answer its old price is kept and answered is False."""
    prices, answered = dict(old), True
    appid = steam_appid(game.store_url)
    if appid is not None:
        for country in COUNTRIES:
            try:
                result = await lookup_steam_price(session, appid, country)
            except Exception:  # never let a price break a card
                log.exception("Steam price lookup for %s failed", game.display_name)
                result = None
            if result is None:
                answered = False
            else:
                prices[country] = result
    admin_links = await db.store_links(game.game_key)
    ids = dict(prices.get("ids") or {})
    ms_product, ms_failed = None, False
    if admin_links.get(stores.MICROSOFT) != "":
        try:
            ms_product = await _ms_product(session, game, ids, admin_links.get(stores.MICROSOFT))
        except stores.NoAnswer:
            ms_failed = True
        except Exception:
            log.exception("Microsoft Store search for %s failed", game.display_name)
            ms_failed = True
    new_stores = {}
    for country in COUNTRIES:
        found = [d for d in [steam_deal(prices.get(country), game.store_url if appid else None)] if d]
        for shop in (stores.GOG, stores.MICROSOFT):
            if admin_links.get(shop) == "":
                continue  # an admin hid this store for the game
            keep = next((x for x in deals(old, country) if x["shop"] == shop), None)
            try:
                if shop == stores.MICROSOFT and ms_failed:
                    raise stores.NoAnswer(shop)
                d = await _store_price(session, shop, country, game, ids, admin_links.get(shop), ms_product)
            except stores.NoAnswer:
                answered, d = False, keep
            except Exception:  # a store changed its API: keep the last known price, the log says which store
                log.exception("%s price lookup for %s failed", shop, game.display_name)
                answered, d = False, keep
            if d:
                if admin_links.get(shop):
                    d["url"] = admin_links[shop]
                found.append(d)
        found.sort(key=lambda d: (d["amount"], d["shop"] != STEAM, d["shop"]))
        new_stores[country] = {"deals": found}
    prices["stores"], prices["ids"] = new_stores, ids
    battlenet = admin_links.get(stores.BATTLENET)
    url = battlenet if battlenet is not None else stores.battlenet_url(game.store_url)
    prices["links"] = [{"shop": stores.BATTLENET, "url": url}] if url else []
    return prices, answered


class SteamPrices:
    """Prices of the board's games (steam_prices table). The name stays from 0.27, when only Steam was asked."""

    def __init__(self, db: Database, client) -> None:
        self.db = db
        self.client = client   # for its web session, which exists only once the bot has started

    async def cached(self, game_key: str) -> dict:
        found = await self.db.get_prices(game_key)
        return found[0] if found else {}

    async def refresh_due(self, games: list[Game | None], limit: int = PER_ROUND) -> set[str]:
        """Look up the prices of games that weren't checked lately (at most `limit`). Returns the keys whose
        price changed. Never raises."""
        session = getattr(self.client, "http_session", None)
        if session is None:
            return set()
        now, changed, done = time.time(), set(), 0
        for game in games:
            if game is None or done >= limit:
                continue
            found = await self.db.get_prices(game.game_key)
            old, checked = found if found else ({}, 0.0)
            if now - checked < REFRESH:
                continue
            done += 1
            prices, answered = await fetch(session, self.db, game, old)
            # A store didn't answer: keep the old price and try again sooner.
            await self.db.save_prices(game.game_key, prices, now if answered else now - REFRESH + RETRY)
            if prices != old:
                changed.add(game.game_key)
        return changed


# ---------------------------------------------------------------- the "All prices" button
class PricesButton(ui.DynamicItem[ui.Button], template=r"prices:(?P<key>[a-z0-9_]{1,80})"):
    """"💶 All prices (N)" on board cards and Blackboard notes. Persistent: keeps working after a restart."""

    def __init__(self, key: str, count: int = 0) -> None:
        super().__init__(ui.Button(label=f"All prices ({count})" if count else "All prices", emoji="💶",
                                   style=discord.ButtonStyle.secondary,
                                   custom_id=f"prices:{key[:CUSTOM_ID_KEY_LEN]}"))
        self.key = key

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match: re.Match[str], /):
        return cls(match["key"])

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("Prices")
        if cog is None:
            await interaction.response.send_message("Prices aren't available right now.", ephemeral=True)
            return
        await cog.show_all(interaction, self.key)
