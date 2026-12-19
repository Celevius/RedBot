"""Prices from other official stores, asked directly (Dominik picked this 2026-12-19, after IsThereAnyDeal paused
new API keys until 2027).

Only stores with a usable public price source are asked, no scraping of store pages:
- GOG: its public catalogue API (catalog.gog.com, the one gog.com's own store pages use), € and £, no key.
- Microsoft Store: its public catalogue API (displaycatalog.mp.microsoft.com, used by the Xbox/Microsoft store
  pages), found by name through the store's search suggestions, € and £, no key.
- Battle.net, Epic, Humble, Fanatical, ...: no public price API (Epic's store is behind bot protection, the others
  have only internal search). Battle.net shows as a link without a price (Dominik 2026-12-19).

Neither API is documented, so they can change without warning. Every lookup is wrapped so a broken store only
drops that store's price and never a card; the logs say which store failed.

Games are matched by name. Only an exact match (ignoring case, ™/®, punctuation and spacing) counts, so a wrong
edition is rare; admins fix or hide a store's link per game with /redbot prices store-link.

This module has no Discord code: it asks the stores and returns plain dicts (stored as JSON in prices.py).
"""

from __future__ import annotations

import logging
import re
from urllib.parse import urlparse

import aiohttp

log = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=10)
HEADERS = {"Accept": "application/json", "User-Agent": "RedBot (Discord bot; price lookup)"}
CURRENCY = {"DE": "EUR", "GB": "GBP"}
LOCALE = {"DE": "de-de", "GB": "en-gb"}

GOG = "GOG"
MICROSOFT = "Microsoft Store"
BATTLENET = "Battle.net"
SHOPS = (GOG, MICROSOFT, BATTLENET)

GOG_CATALOG = "https://catalog.gog.com/v1/catalog"
MS_SEARCH = "https://www.microsoft.com/msstoreapiprod/api/autosuggest"
MS_CLIENT_ID = "7F27B536-CF6B-4C65-8638-A0F8CBDFCA65"   # the public id microsoft.com's own search box sends
MS_PRODUCTS = "https://displaycatalog.mp.microsoft.com/v7.0/products"
MS_ID = re.compile(r"/([A-Z0-9]{12})(?:[/?#]|$)", re.I)   # e.g. 9NHFVWX1V7QJ, BX3M8L83BBRW
GOG_SLUG = re.compile(r"gog\.com/(?:[a-z]{2}(?:-[a-z]{2})?/)?game/([a-z0-9_\-]+)", re.I)


def normalize(title: str) -> str:
    """'Deep Rock Galactic™' and 'deep rock galactic' match; editions ('... Deluxe Edition') don't."""
    title = title.lower().replace("™", "").replace("®", "").replace("&", " and ")
    return " ".join(re.sub(r"[^\w]+", " ", title).split())


def money(amount, currency: str | None) -> str | None:
    """'19,49€', '£16.24', else '19.49 USD'. The same look as the Steam prices."""
    try:
        value = float(amount)
    except (TypeError, ValueError):
        return None
    currency = (currency or "").upper()
    if currency == "EUR":
        return f"{value:.2f}".replace(".", ",") + "€"
    if currency == "GBP":
        return f"£{value:.2f}"
    return f"{value:.2f} {currency}".strip()


def deal(shop: str, amount, regular, currency: str | None, url: str | None) -> dict | None:
    """{"shop", "price", "regular", "cut", "url", "amount"}: one store's price in one currency."""
    now = money(amount, currency)
    if now is None:
        return None
    value = float(amount)
    try:
        before = float(regular)
    except (TypeError, ValueError):
        before = value
    cut = round((1 - value / before) * 100) if before > value >= 0 else 0
    return {"shop": shop, "price": now, "regular": money(before, currency) if cut else None, "cut": cut,
            "url": url, "amount": value}


def battlenet_url(url: str | None) -> str | None:
    host = (urlparse(url).hostname or "") if url else ""
    return url if host == "blizzard.com" or host.endswith((".blizzard.com", ".battle.net")) or \
        host == "battle.net" else None


async def _get(session: aiohttp.ClientSession, url: str, params: dict) -> object | None:
    """JSON answer, or None when the store didn't answer properly (logged)."""
    try:
        async with session.get(url, params=params, headers=HEADERS, timeout=TIMEOUT) as resp:
            if resp.status != 200:
                log.warning("%s answered %s", urlparse(url).hostname, resp.status)
                return None
            return await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        log.warning("%s didn't answer: %s", urlparse(url).hostname, exc)
        return None


class NoAnswer(Exception):
    """The store didn't answer: keep the old price."""


# ---------------------------------------------------------------- GOG
def gog_slug(url: str | None) -> str | None:
    found = GOG_SLUG.search(url or "")
    return found.group(1).lower() if found else None


def _gog_pick(products: list, title: str | None, slug: str | None) -> dict | None:
    for p in products:
        if not isinstance(p, dict) or p.get("productType") not in (None, "game", "pack"):
            continue
        if slug and str(p.get("slug") or "").lower() == slug:
            return p
        if title and not slug and normalize(str(p.get("title") or "")) == normalize(title):
            return p
    return None


async def gog_price(session: aiohttp.ClientSession, country: str, title: str | None = None,
                    slug: str | None = None) -> dict | None:
    """The game's GOG price in one country (by exact name, or by the slug of a link an admin set).
    None when GOG doesn't sell it there; raises NoAnswer when GOG didn't answer."""
    query = slug.replace("_", " ").replace("-", " ") if slug else title
    data = await _get(session, GOG_CATALOG, {
        "limit": "10", "query": f"like:{query}", "order": "desc:score", "productType": "in:game,pack",
        "countryCode": country, "currencyCode": CURRENCY[country], "locale": "en-US"})
    if not isinstance(data, dict):
        raise NoAnswer(GOG)
    product = _gog_pick(data.get("products") or [], title, slug)
    price = (product or {}).get("price") or {}
    final, base = price.get("finalMoney") or {}, price.get("baseMoney") or {}
    if not product or str(final.get("currency") or "").upper() != CURRENCY[country]:
        return None
    url = product.get("storeLink") or f"https://www.gog.com/en/game/{product.get('slug')}"
    found = deal(GOG, final.get("amount"), base.get("amount"), final.get("currency"), url)
    if found:
        found["id"] = str(product.get("slug") or "")
    return found


# ---------------------------------------------------------------- Microsoft Store
def ms_id(url: str | None) -> str | None:
    found = MS_ID.search(url or "") if url and ("microsoft.com" in url or "xbox.com" in url) else None
    return found.group(1).upper() if found else None


async def ms_find(session: aiohttp.ClientSession, title: str) -> str | None:
    """The Microsoft Store product id of a game, by exact name. Raises NoAnswer when the store didn't answer."""
    data = await _get(session, MS_SEARCH, {
        "market": "de-de", "clientId": MS_CLIENT_ID, "sources": "Iris-Products,xSearch-Products",
        "filter": "+ClientType:StoreWeb", "counts": "5,5", "query": title})
    if not isinstance(data, dict):
        raise NoAnswer(MICROSOFT)
    for result_set in data.get("ResultSets") or []:
        for s in (result_set or {}).get("Suggests") or []:
            if not isinstance(s, dict) or normalize(str(s.get("Title") or "")) != normalize(title):
                continue
            for meta in s.get("Metas") or []:
                if isinstance(meta, dict) and meta.get("Key") == "BigCatalogId" and meta.get("Value"):
                    return str(meta["Value"]).upper()
    return None


async def ms_price(session: aiohttp.ClientSession, product_id: str, country: str) -> dict | None:
    """The game's Microsoft Store price in one country. None if it's not a game for sale there;
    raises NoAnswer when the store didn't answer."""
    data = await _get(session, MS_PRODUCTS, {"bigIds": product_id, "market": country,
                                             "languages": "en-us,neutral"})
    if not isinstance(data, dict):
        raise NoAnswer(MICROSOFT)
    products = data.get("Products") or []
    product = products[0] if products and isinstance(products[0], dict) else {}
    if product.get("ProductKind") not in (None, "Game"):
        return None
    best = None
    for sku in product.get("DisplaySkuAvailabilities") or []:
        if ((sku or {}).get("Sku") or {}).get("SkuType") not in (None, "full"):
            continue
        for a in sku.get("Availabilities") or []:
            if "Purchase" not in ((a or {}).get("Actions") or ["Purchase"]):
                continue
            price = ((a or {}).get("OrderManagementData") or {}).get("Price") or {}
            if not price.get("ListPrice"):
                continue
            if best is None or float(price["ListPrice"]) < float(best["ListPrice"]):
                best = price
        if best:
            break
    if best is None or str(best.get("CurrencyCode") or "").upper() != CURRENCY[country]:
        return None
    url = f"https://www.xbox.com/{LOCALE[country]}/games/store/_/{product_id}"
    found = deal(MICROSOFT, best.get("ListPrice"), best.get("MSRP"), best.get("CurrencyCode"), url)
    if found:
        found["id"] = product_id
    return found
