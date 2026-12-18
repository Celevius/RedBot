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

import logging
import time
from dataclasses import dataclass, field

import aiohttp

log = logging.getLogger(__name__)

SOURCE = "raidhelper"
API_URL = "https://raid-helper.dev/api/v3/servers/{guild_id}/events"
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
                       channel_id: int | None = None, now: float | None = None) -> list[ImportedEvent]:
    """Every Raid-Helper event of the server that hasn't long started, with its sign-ups.
    Raises RaidHelperError when the answer can't be trusted (then nothing may be treated as deleted)."""
    now = now or time.time()
    headers = {"Authorization": api_key, "IncludeSignUps": "true",
               "StartTimeFilter": str(int(now - LOOK_BACK_SECONDS))}
    if channel_id:
        headers["ChannelFilter"] = str(channel_id)
    events: list[ImportedEvent] = []
    page = 1
    while True:
        try:
            async with session.get(API_URL.format(guild_id=guild_id), headers={**headers, "Page": str(page)},
                                   timeout=aiohttp.ClientTimeout(total=20)) as resp:
                if resp.status in (401, 403):
                    raise RaidHelperError(resp.status, "Raid-Helper refused the API key. Get a new one from "
                                                       "Raid-Helper and set it again.")
                if resp.status == 429:
                    raise RaidHelperError(429, "Raid-Helper says we asked too often. I'll try again later.")
                if resp.status != 200:
                    raise RaidHelperError(resp.status, f"Raid-Helper answered with error {resp.status}.")
                data = await resp.json(content_type=None)
        except RaidHelperError:
            raise
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            raise RaidHelperError(0, f"Couldn't reach Raid-Helper ({type(e).__name__}).") from e
        if not isinstance(data, dict):
            raise RaidHelperError(200, "Raid-Helper sent an answer I don't understand.")
        events += parse_events(data, channel_id)
        pages = _int(data.get("pages")) or 1
        if page >= pages or page >= MAX_PAGES:
            if page < pages:
                # Can't see everything: don't let missing events look deleted.
                raise RaidHelperError(200, f"Raid-Helper has more than {MAX_PAGES} pages of events.")
            return events
        page += 1
