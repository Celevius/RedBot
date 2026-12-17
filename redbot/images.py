"""Checks that a picture link really loads before a card uses it.

Discord shows a big empty box with a "broken image" icon when a card's picture can't be loaded (for example Steam's
old-style header link for newer games). So every card picture goes through ImageCheck first: a broken link is left
out, and the card falls back to another picture or none.
"""

from __future__ import annotations

import logging
import time

import aiohttp

log = logging.getLogger(__name__)

OK_FOR = 24 * 3600        # a working link is checked again after a day
BROKEN_FOR = 6 * 3600     # a broken one after six hours (artwork does get fixed or added)
UNSURE_FOR = 10 * 60      # network trouble on our side: no verdict, try again soon
TIMEOUT = 6
# Answers that mean "this link has no picture". Anything else odd (timeouts, 5xx) is our or their hiccup, and the
# link is kept: hiding good artwork because the bot's own network blinked would be worse.
BROKEN_STATUSES = {400, 401, 403, 404, 410}


class ImageCheck:
    def __init__(self, session: aiohttp.ClientSession | None):
        self.session = session
        self._cache: dict[str, tuple[bool, float]] = {}  # url -> (usable, valid until)

    async def ok(self, url: str | None) -> bool:
        """True if the link can be shown. No link = False. Without a web session (tests) every link counts as fine."""
        if not url:
            return False
        if self.session is None:
            return True
        cached = self._cache.get(url)
        if cached and cached[1] > time.time():
            return cached[0]
        usable, keep_for = await self._fetch(url)
        self._cache[url] = (usable, time.time() + keep_for)
        if not usable:
            log.info("Picture %s does not load, cards leave it out", url)
        return usable

    async def _fetch(self, url: str) -> tuple[bool, float]:
        try:
            async with self.session.get(url, headers={"Range": "bytes=0-0"}, allow_redirects=True,
                                        timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as resp:
                if resp.status in BROKEN_STATUSES:
                    return False, BROKEN_FOR
                if resp.status >= 400:
                    return True, UNSURE_FOR
                kind = resp.headers.get("Content-Type", "")
                if kind and not kind.startswith("image/") and "octet-stream" not in kind:
                    return False, BROKEN_FOR  # e.g. an HTML error page with status 200
                return True, OK_FOR
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            log.debug("Could not check picture %s: %s", url, exc)
            return True, UNSURE_FOR

    async def first_ok(self, *urls: str | None) -> str | None:
        """The first link in the list that loads (duplicates and empty entries skipped)."""
        seen = set()
        for url in urls:
            if url and url not in seen:
                seen.add(url)
                if await self.ok(url):
                    return url
        return None
