"""Steam prices for the board's sale adverts (Dominik picked sale design 2, 2026-12-18).

Prices are kept in the database (steam_prices) and refreshed in the background a few games at a time, so drawing
the board never waits for Steam. The card shows € and £ (Dominik: the shared card shows a few currencies, since
Discord can't show money in each member's own currency).
"""

from __future__ import annotations

import logging
import time

from .db import Database, Game
from .games import lookup_steam_price, steam_appid

log = logging.getLogger(__name__)

COUNTRIES = ("DE", "GB")
REFRESH = 6 * 3600        # a game's price is checked again this often (sales start and end)
RETRY = 30 * 60           # after Steam didn't answer
PER_ROUND = 2             # Steam lookups per board refresh, to stay friendly with the store API


def sale_discount(prices: dict) -> int:
    """The biggest discount in any shown country, 0 when not on sale."""
    return max((p.get("discount", 0) for c in COUNTRIES if isinstance(p := prices.get(c), dict)), default=0)


def sale_line(prices: dict) -> str | None:
    """'🏷️ **-50% on Steam:** **14,99€ · £12.49** (was ~~29,99€ · £24.99~~)', only while on sale."""
    if not sale_discount(prices):
        return None
    found = [prices[c] for c in COUNTRIES if isinstance(prices.get(c), dict) and prices[c].get("final")]
    now = " · ".join(p["final"] for p in found)
    was = " · ".join(p["initial"] for p in found if p.get("initial"))
    return f"🏷️ **-{sale_discount(prices)}% on Steam:** **{now}**" + (f" (was ~~{was}~~)" if was else "")


class SteamPrices:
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
            appid = steam_appid(game.store_url if game else None)
            if appid is None or done >= limit:
                continue
            found = await self.db.get_prices(game.game_key)
            old, checked = found if found else ({}, 0.0)
            if now - checked < REFRESH:
                continue
            done += 1
            prices, answered = dict(old), True
            for country in COUNTRIES:
                try:
                    result = await lookup_steam_price(session, appid, country)
                except Exception:  # never let a price break the board
                    log.exception("Steam price lookup for %s failed", game.display_name)
                    result = None
                if result is None:
                    answered = False
                else:
                    prices[country] = result
            # Steam didn't answer: keep the old price and try again sooner.
            await self.db.save_prices(game.game_key, prices, now if answered else now - REFRESH + RETRY)
            if prices != old:
                changed.add(game.game_key)
        return changed
