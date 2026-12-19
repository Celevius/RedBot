"""Reads events from the Raid-Helper bot (raid-helper.dev) so they show up in the RedBot event calendar.

Raid-Helper has an official web API. Each server has its own API key, which a server admin gets from Raid-Helper
and gives to RedBot with /redbot events raid-helper. RedBot only reads; signing up stays in Raid-Helper
(Dominik picked that on 2026-12-18: one sign-up list, no double sign-ups). The RedBot event shows Raid-Helper's
sign-ups and a button that opens the Raid-Helper post.

Why the API and not Raid-Helper's posts: reading another bot's posts needs the privileged Message Content intent and
breaks whenever Raid-Helper changes its layout. The posts are still useful as a signal: when Raid-Helper posts or
deletes a message, RedBot fetches the events right away instead of waiting for the next regular check.

This module has no Discord code: it turns API answers into ImportedEvent objects. The Sessions cog saves them.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field

import aiohttp

log = logging.getLogger(__name__)

SOURCE = "raidhelper"
# v4 is the current API (v3 answered 404 on the first real run, 2026-12-19). v3 stays as a fallback.
# Raid-Helper's docs (Dominik's PDF, 2026-12-19) list only v4. Their development site shows raid-helper.xyz; the
# official one is raid-helper.dev.
API_URLS = ("https://raid-helper.dev/api/v4/servers/{guild_id}/events",
            "https://raid-helper.dev/api/v3/servers/{guild_id}/events")
# One event with all its data (sign-ups included). Documented as not needing the key.
EVENT_URL = "https://raid-helper.dev/api/v4/events/{event_id}"
DETAIL_GAP_SECONDS = 0.6     # Raid-Helper allows about 10 requests per 5 seconds
MAX_REASON = 200
# Raid-Helper's own Discord bot account. Its posts and deletions trigger an early refresh.
RAIDHELPER_BOT_ID = 579155972115660803
DEFAULT_HOURS = 2            # Raid-Helper events without an end time
MAX_HOURS = 24               # longer "events" are usually sign-up sheets left open, not one evening
MAX_NOTE = 150               # same limit as the note in /event
MAX_PAGES = 10
# Events that started this long ago are still fetched, so a running raid stays in the calendar.
LOOK_BACK_SECONDS = 12 * 3600

# Raid-Helper sign-up "classes" that aren't a role in the raid. Everything else (Tank, Healer, a WoW class, ...)
# is a real sign-up, i.e. going.
MAYBE_CLASSES = {"tentative", "bench", "queued"}
OUT_CLASSES = {"absence", "absent", "declined"}


class RaidHelperError(Exception):
    """The API refused or failed. `status` is the HTTP status (0 = no connection), `message` is for admins."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class ImportedEvent:
    id: str                       # Raid-Helper event id (= the id of its Discord message)
    title: str
    starts_at: float
    ends_at: float
    channel_id: int | None
    leader_id: int | None
    note: str | None
    signups: dict[int, str] = field(default_factory=dict)   # user id -> "going" | "maybe"

    def url(self, guild_id: int) -> str | None:
        """Link to the Raid-Helper post, where members sign up."""
        if not self.channel_id:
            return None
        return f"https://discord.com/channels/{guild_id}/{self.channel_id}/{self.id}"


def _int(value) -> int | None:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _float(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def signup_status(sign_up: dict) -> str | None:
    """"going", "maybe" or None (not coming) for one entry of Raid-Helper's signUps list."""
    kind = str(sign_up.get("className") or "").strip().lower()
    status = str(sign_up.get("status") or "").strip().lower()
    if kind in OUT_CLASSES or status in OUT_CLASSES:
        return None
    if kind in MAYBE_CLASSES or status in MAYBE_CLASSES:
        return "maybe"
    return "going"


def short_note(description) -> str | None:
    """The first non-empty line of the Raid-Helper description, cut to MAX_NOTE characters."""
    for line in str(description or "").splitlines():
        line = line.strip()
        if line:
            return line if len(line) <= MAX_NOTE else line[:MAX_NOTE - 1].rstrip() + "…"
    return None


def parse_event(raw: dict) -> ImportedEvent | None:
    """One entry of the API's postedEvents list, or None if it lacks an id, title or start time."""
    event_id = _int(raw.get("id"))
    starts_at = _float(raw.get("startTime"))
    title = str(raw.get("title") or raw.get("displayTitle") or "").strip()
    if not event_id or not starts_at or not title:
        return None
    ends_at = _float(raw.get("endTime"))
    if not ends_at or ends_at <= starts_at or ends_at - starts_at > MAX_HOURS * 3600:
        ends_at = starts_at + DEFAULT_HOURS * 3600
    signups: dict[int, str] = {}
    for entry in raw.get("signUps") or []:
        if not isinstance(entry, dict):
            continue
        user_id = _int(entry.get("userId"))
        status = signup_status(entry)
        if user_id and status:
            # Someone signed up twice (e.g. main + bench): the better one counts.
            if signups.get(user_id) != "going":
                signups[user_id] = status
    return ImportedEvent(id=str(event_id), title=title[:100], starts_at=starts_at, ends_at=ends_at,
                         channel_id=_int(raw.get("channelId")), leader_id=_int(raw.get("leaderId")),
                         note=short_note(raw.get("description")), signups=signups)


def parse_events(data: dict, channel_id: int | None = None) -> list[ImportedEvent]:
    """All usable events of one API answer. channel_id: only events posted in that channel."""
    events = []
    for raw in data.get("postedEvents") or []:
        if not isinstance(raw, dict):
            continue
        event = parse_event(raw)
        if event and (channel_id is None or event.channel_id == channel_id):
            events.append(event)
    return events


async def fetch_events(session: aiohttp.ClientSession, guild_id: int, api_key: str,
                       channel_id: int | None = None, now: float | None = None,
                       details: dict | None = None) -> list[ImportedEvent]:
    """Every Raid-Helper event of the server that hasn't long started, with its sign-ups.
    Raises RaidHelperError when the answer can't be trusted (then nothing may be treated as deleted).
    details: a dict kept by the caller between calls; caches the sign-ups fetched one event at a time when the list
    has none (v4's list holds "general data"), keyed by event id and Raid-Helper's lastUpdated."""
    now = now or time.time()
    headers = {"Authorization": api_key, "IncludeSignUps": "true",
               "StartTimeFilter": str(int(now - LOOK_BACK_SECONDS))}
    if channel_id:
        headers["ChannelFilter"] = str(channel_id)
    raw_events: list[dict] = []
    urls = list(API_URLS)
    page = 1
    while True:
        try:
            async with session.get(urls[0].format(guild_id=guild_id), headers={**headers, "Page": str(page)},
                                   timeout=aiohttp.ClientTimeout(total=20)) as resp:
                status = resp.status
                body = await resp.text()
        except (aiohttp.ClientError, TimeoutError) as e:
            raise RaidHelperError(0, f"Couldn't reach Raid-Helper ({type(e).__name__}).") from e
        if status == 404 and page == 1 and len(urls) > 1:
            log.info("Raid-Helper %s answered 404 (%s), trying %s", urls[0], reason(body), urls[1])
            urls.pop(0)
            continue
        if status in (401, 403):
            raise RaidHelperError(status, "Raid-Helper refused the API key. Get a new one from Raid-Helper and set "
                                          "it again." + _said(body))
        if status == 429:
            raise RaidHelperError(429, "Raid-Helper says we asked too often. I'll try again later.")
        if status != 200:
            raise RaidHelperError(status, f"Raid-Helper answered with error {status}." + _said(body))
        try:
            data = json.loads(body)
        except ValueError as e:
            raise RaidHelperError(200, "Raid-Helper sent an answer I don't understand." + _said(body)) from e
        if not isinstance(data, dict):
            raise RaidHelperError(200, "Raid-Helper sent an answer I don't understand.")
        raw_events += [r for r in data.get("postedEvents") or [] if isinstance(r, dict)]
        pages = _int(data.get("pages")) or 1
        if page >= pages or page >= MAX_PAGES:
            if page < pages:
                # Can't see everything: don't let missing events look deleted.
                raise RaidHelperError(200, f"Raid-Helper has more than {MAX_PAGES} pages of events.")
            break
        page += 1
    events = parse_events({"postedEvents": raw_events}, channel_id)
    raw_by_id = {str(_int(r.get("id"))): r for r in raw_events}
    cache = details if details is not None else {}
    for event in events:
        raw = raw_by_id.get(event.id, {})
        if "signUps" in raw:
            continue
        key = (event.id, raw.get("lastUpdated"))
        if key not in cache:
            cache[key] = await _fetch_signups(session, event.id, api_key)
        event.signups = dict(cache[key])
    wanted = {(e.id, raw_by_id.get(e.id, {}).get("lastUpdated")) for e in events}
    for key in [k for k in cache if k not in wanted]:
        del cache[key]   # old versions and events that are gone
    return events


async def _fetch_signups(session: aiohttp.ClientSession, event_id: str, api_key: str) -> dict[int, str]:
    """Sign-ups of one event, from its full data."""
    await asyncio.sleep(DETAIL_GAP_SECONDS)
    try:
        async with session.get(EVENT_URL.format(event_id=event_id), headers={"Authorization": api_key},
                               timeout=aiohttp.ClientTimeout(total=20)) as resp:
            status = resp.status
            body = await resp.text()
    except (aiohttp.ClientError, TimeoutError) as e:
        raise RaidHelperError(0, f"Couldn't reach Raid-Helper ({type(e).__name__}).") from e
    if status != 200:
        raise RaidHelperError(status, f"Raid-Helper answered with error {status} for event {event_id}." + _said(body))
    try:
        data = json.loads(body)
    except ValueError as e:
        raise RaidHelperError(200, "Raid-Helper sent an answer I don't understand." + _said(body)) from e
    data = data.get("event", data) if isinstance(data, dict) else {}
    event = parse_event({"title": "x", "startTime": 1, **data, "id": event_id}) if isinstance(data, dict) else None
    return event.signups if event else {}


def reason(body: str) -> str:
    """What Raid-Helper wrote with an error, short and on one line (its JSON "reason"/"message" if it has one)."""
    text = (body or "").strip()
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            text = str(data.get("reason") or data.get("message") or data.get("error") or text)
    except ValueError:
        pass
    text = " ".join(text.split())
    if text.lstrip().startswith("<"):
        return ""  # an HTML error page says nothing useful
    return text if len(text) <= MAX_REASON else text[:MAX_REASON - 1] + "…"


def _said(body: str) -> str:
    text = reason(body)
    return f" Raid-Helper said: “{text}”" if text else ""
