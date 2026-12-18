"""Game name normalisation and icon lookup.

Icon sources, none of them need an API key:
1. Discord's own list of games it can detect (covers Riot, Battle.net, Epic, EA, Xbox PC, Steam ...).
2. The Steam store search (adds a store link and a fallback picture).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
import unicodedata
from dataclasses import dataclass

import aiohttp

log = logging.getLogger(__name__)

DISCORD_DETECTABLE_URL = "https://discord.com/api/v10/applications/detectable"
DISCORD_APP_RPC_URL = "https://discord.com/api/v10/applications/{app_id}/rpc"
DISCORD_APP_ICON_URL = "https://cdn.discordapp.com/app-icons/{app_id}/{icon}.png?size=256"
CATALOG_MAX_AGE = 24 * 3600

STEAM_SEARCH_URL = "https://store.steampowered.com/api/storesearch/"
STEAM_HEADER_URL = "https://cdn.akamai.steamstatic.com/steam/apps/{appid}/header.jpg"
STEAM_STORE_URL = "https://store.steampowered.com/app/{appid}/"
STEAM_DETAILS_URL = "https://store.steampowered.com/api/appdetails"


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
    banner_url: str | None = None  # wide artwork for the big card image


def pick_steam_match(query: str, items: list[dict]) -> dict | None:
    """Only accept an exact (normalised) name match."""
    apps = [i for i in items if i.get("type", "app") == "app" and "id" in i]
    if not apps:
        return None
    key = game_key(query)
    for item in apps:
        if game_key(item.get("name", "")) == key:
            return item
    # No loose matching: "Minecraft" (not on Steam) must not show "Minecraft Dungeons".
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
    header = await steam_header_image(session, appid) or STEAM_HEADER_URL.format(appid=appid)
    return GameInfo(
        name=clean_name(match.get("name", name)),
        icon_url=header,
        banner_url=header,
        store_url=STEAM_STORE_URL.format(appid=appid),
    )


async def steam_header_image(session: aiohttp.ClientSession, appid: int) -> str | None:
    """The store's real header picture link. Newer games keep their artwork under a changing path, so the classic
    .../steam/apps/<id>/header.jpg link shows nothing for them."""
    params = {"appids": str(appid), "filters": "basic", "l": "english", "cc": "US"}
    try:
        async with session.get(STEAM_DETAILS_URL, params=params, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        log.warning("Steam artwork lookup for %s failed: %s", appid, exc)
        return None
    entry = (data or {}).get(str(appid)) or {}
    url = (entry.get("data") or {}).get("header_image") if entry.get("success") else None
    return url if isinstance(url, str) and url.startswith("https://") else None


def steam_appid(store_url: str | None) -> int | None:
    """The app id in a Steam store link, e.g. https://store.steampowered.com/app/892970/ -> 892970."""
    m = re.search(r"store\.steampowered\.com/app/(\d+)", store_url or "")
    return int(m[1]) if m else None


@dataclass
class SteamRelease:
    coming_soon: bool
    date: str            # as Steam writes it: "Jan 9, 2027", "Q2 2027", "2027", "Coming soon", "To be announced"
    platforms: list[str]  # "PC", "Mac", "Linux"


async def lookup_steam_release(session: aiohttp.ClientSession, appid: int) -> SteamRelease | None:
    """The release date the Steam store shows for a game (no API key needed). None if Steam doesn't answer."""
    params = {"appids": str(appid), "filters": "release_date,platforms", "l": "english", "cc": "US"}
    try:
        async with session.get(STEAM_DETAILS_URL, params=params, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        log.warning("Steam release date lookup for %s failed: %s", appid, exc)
        return None
    entry = (data or {}).get(str(appid)) or {}
    if not entry.get("success"):
        return None
    info = entry.get("data") or {}
    release = info.get("release_date") or {}
    platforms = [name for key, name in (("windows", "PC"), ("mac", "Mac"), ("linux", "Linux"))
                 if (info.get("platforms") or {}).get(key)]
    return SteamRelease(bool(release.get("coming_soon")), str(release.get("date") or ""), platforms)


def discord_cover_url(app: dict) -> str | None:
    if app.get("id") and app.get("cover_image"):
        return f"https://cdn.discordapp.com/app-icons/{app['id']}/{app['cover_image']}.png?size=1024"
    return None


def discord_icon_url(app: dict) -> str | None:
    if app.get("id") and app.get("icon"):
        return DISCORD_APP_ICON_URL.format(app_id=app["id"], icon=app["icon"])
    return None


async def lookup_discord_app(session: aiohttp.ClientSession, app_id: int | str) -> GameInfo | None:
    """Exact lookup for an activity that carries Discord's application id."""
    try:
        async with session.get(DISCORD_APP_RPC_URL.format(app_id=app_id),
                               timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status != 200:
                return None
            app = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        log.warning("Discord app lookup for %s failed: %s", app_id, exc)
        return None
    if not app.get("name"):
        return None
    return GameInfo(name=clean_name(app["name"]), icon_url=discord_icon_url(app), banner_url=discord_cover_url(app))


# Words that are never a game's name on their own, even if Discord lists them as an alias.
GENERIC_ALIASES = {game_key(w) for w in (
    "test", "testing", "game", "games", "the game", "launcher", "client", "demo", "beta", "alpha", "playtest",
    "server", "app", "main", "unity", "unreal", "shipping", "win64", "win32", "x64", "setup", "update", "default",
    "release", "retail", "live", "steam", "play", "start", "editor", "tool", "tools", "sandbox", "dev", "debug",
    "prototype", "project", "new game", "untitled")}


class DiscordCatalog:
    """Discord's list of detectable games, indexed by normalised name and aliases. Refreshed daily."""

    def __init__(self) -> None:
        self._by_key: dict[str, dict] = {}
        self._loaded_at = 0.0
        self._lock = asyncio.Lock()

    def load(self, apps: list[dict]) -> None:
        index: dict[str, dict] = {}
        # Aliases are only trusted when they are distinctive: Discord's list has junk aliases like "Test" (which
        # turned a session for the game "Test" into "FragPunk"). An alias is ignored when it's a generic word, or
        # when several different games share it.
        alias_owners: dict[str, set[str]] = {}
        for app in apps:
            for alias in app.get("aliases") or []:
                alias_owners.setdefault(game_key(alias), set()).add(game_key(app.get("name") or ""))
        for app in apps:
            name = app.get("name")
            if not name:
                continue
            for i, alias in enumerate([name, *(app.get("aliases") or [])]):
                official = i == 0
                key = game_key(alias)
                if not key:
                    continue
                if not official and (key in GENERIC_ALIASES or len(alias_owners.get(key, ())) > 1):
                    continue
                # Keep the first entry, but prefer one that has an icon. Official names beat aliases.
                current = index.get(key)
                if current is None or (not current.get("icon") and app.get("icon")) or (
                        official and game_key(current["name"]) != key):
                    index[key] = app
        self._by_key = index
        self._loaded_at = time.time()

    async def ensure_loaded(self, session: aiohttp.ClientSession) -> None:
        if time.time() - self._loaded_at < CATALOG_MAX_AGE:
            return
        async with self._lock:
            if time.time() - self._loaded_at < CATALOG_MAX_AGE:
                return
            try:
                async with session.get(DISCORD_DETECTABLE_URL, timeout=aiohttp.ClientTimeout(total=20)) as resp:
                    resp.raise_for_status()
                    apps = await resp.json(content_type=None)
                self.load(apps)
                log.info("Loaded %d detectable games from Discord", len(self._by_key))
            except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
                log.warning("Could not load Discord's game list: %s", exc)
                self._loaded_at = time.time() - CATALOG_MAX_AGE + 600  # retry in 10 minutes

    def find(self, name: str) -> GameInfo | None:
        app = self._by_key.get(game_key(name))
        if not app:
            return None
        return GameInfo(name=clean_name(app["name"]), icon_url=discord_icon_url(app), banner_url=discord_cover_url(app))


async def lookup_steam_price(session: aiohttp.ClientSession, appid: int, country: str) -> dict | None:
    """The price the Steam store shows in one country (no API key needed), e.g.
    {"final": "14,99€", "initial": "29,99€", "discount": 50}, {"free": True}, or {} when Steam has no price yet
    (not released). None if Steam doesn't answer, so an old price is kept rather than wiped."""
    params = {"appids": str(appid), "filters": "price_overview,basic", "cc": country, "l": "english"}
    try:
        async with session.get(STEAM_DETAILS_URL, params=params, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
        log.warning("Steam price lookup for %s (%s) failed: %s", appid, country, exc)
        return None
    entry = (data or {}).get(str(appid)) or {}
    if not entry.get("success"):
        return {}
    info = entry.get("data") or {}
    price = info.get("price_overview")
    if isinstance(price, dict) and price.get("final_formatted"):
        return {"final": str(price["final_formatted"]), "initial": str(price.get("initial_formatted") or ""),
                "discount": int(price.get("discount_percent") or 0)}
    if info.get("is_free"):
        return {"free": True}
    return {}
