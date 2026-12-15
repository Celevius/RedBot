"""Game name normalisation and icon lookup (Steam store search, no API key needed)."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass

import aiohttp

log = logging.getLogger(__name__)

STEAM_SEARCH_URL = "https://store.steampowered.com/api/storesearch/"
STEAM_HEADER_URL = "https://cdn.akamai.steamstatic.com/steam/apps/{appid}/header.jpg"
STEAM_STORE_URL = "https://store.steampowered.com/app/{appid}/"


def game_key(name: str) -> str:
    """Normalise a game name so "Counter-Strike 2" and "counter strike 2" group together."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    text = text.lower().replace("&", "and")
    text = re.sub(r"[™®©]", "", text)
    return re.sub(r"[^a-z0-9]+", "", text)


def clean_name(name: str) -> str:
    return re.sub(r"\s+", " ", name.replace("™", "").replace("®", "")).strip()


@dataclass
class GameInfo:
    name: str
    icon_url: str | None = None
    store_url: str | None = None


def pick_steam_match(query: str, items: list[dict]) -> dict | None:
    """Prefer an exact (normalised) name match, otherwise the first app result."""
    apps = [i for i in items if i.get("type", "app") == "app" and "id" in i]
    if not apps:
        return None
    key = game_key(query)
    for item in apps:
        if game_key(item.get("name", "")) == key:
            return item
    # Loose fallback: the query must at least be contained in the result name,
    # otherwise "Minecraft" could end up showing some random DLC.
    for item in apps:
        if key and key in game_key(item.get("name", "")):
            return item
    return None


async def lookup_steam(session: aiohttp.ClientSession, name: str) -> GameInfo | None:
    params = {"term": name, "l": "english", "cc": "US"}
    try:
        async with session.get(STEAM_SEARCH_URL, params=params, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        log.warning("Steam lookup for %r failed: %s", name, exc)
        return None
    match = pick_steam_match(name, data.get("items") or [])
    if not match:
        return None
    appid = match["id"]
    return GameInfo(
        name=clean_name(match.get("name", name)),
        icon_url=STEAM_HEADER_URL.format(appid=appid),
        store_url=STEAM_STORE_URL.format(appid=appid),
    )
