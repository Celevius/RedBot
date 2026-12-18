"""Turns what members type for a session time ("Friday 20:00", "morgen 19 Uhr", "24.12. 18:30") into a datetime.

Everything is read in the server's time zone (Europe/Berlin by default). English and German words both work.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

MAX_DAYS_AHEAD = 400  # Luna 2026-12-18: events months ahead must work (was 120); 400 = same day next year

WEEKDAYS = {
    0: ("monday", "mon", "mo", "montag"),
    1: ("tuesday", "tue", "tues", "di", "dienstag"),
    2: ("wednesday", "wed", "mi", "mittwoch"),
    3: ("thursday", "thu", "thur", "thurs", "do", "donnerstag"),
    4: ("friday", "fri", "fr", "freitag"),
    5: ("saturday", "sat", "sa", "samstag", "sonnabend"),
    6: ("sunday", "sun", "so", "sonntag"),
}
WEEKDAY_WORDS = {word: day for day, words in WEEKDAYS.items() for word in words}
RELATIVE_DAYS = {"today": 0, "heute": 0, "tonight": 0, "tomorrow": 1, "morgen": 1, "übermorgen": 2,
                 "uebermorgen": 2}
FILLER = {"at", "um", "on", "am", "next", "this", "nächsten", "nächster", "nächste", "naechsten", "kommenden",
          "kommender", "coming", "den", "der", "the", "abend", "evening", ",", "-"}

EXAMPLES = "Try e.g. `Friday 20:00`, `tomorrow 19:30`, `24.12. 18:00`, `20:00` or `in 2h`."

_RELATIVE = re.compile(r"^in\s+(\d{1,3})\s*(m|min|mins|minutes?|minuten?|h|hr|hrs|hours?|std|stunden?)$")
_ISO_DATE = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
# "24.12." / "24.12.2026", or "24.12" when a time follows ("24.12 20:00").
_DE_DATE = re.compile(r"\b(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4})?|(?=\s+\d{1,2}[:.]\d{2}))")
_TIME_COLON = re.compile(r"\b(\d{1,2})[:.](\d{2})\b(?:\s*(?:uhr|h)\b)?")
_TIME_UHR = re.compile(r"\b(\d{1,2})\s*(?:uhr|h)\b")
_TIME_AMPM = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b")


class TimeParseError(ValueError):
    pass


def parse_when(text: str, now: datetime, tz: ZoneInfo) -> datetime:
    """Return an aware datetime in `tz`. Raises TimeParseError with a message members can read."""
    raw = " ".join(text.strip().lower().split())
    now = now.astimezone(tz)
    if not raw:
        raise TimeParseError(f"Please say when. {EXAMPLES}")

    if m := _RELATIVE.match(raw):
        amount, unit = int(m[1]), m[2]
        delta = timedelta(minutes=amount) if unit.startswith("m") else timedelta(hours=amount)
        return check_future((now + delta).replace(second=0, microsecond=0), now)

    rest = raw
    day: date | None = None
    if m := _ISO_DATE.search(rest):
        day = _make_date(int(m[1]), int(m[2]), int(m[3]))
        rest = rest[:m.start()] + " " + rest[m.end():]
    elif m := _DE_DATE.search(rest):
        year = int(m[3]) if m[3] else None
        if year is not None and year < 100:
            year += 2000
        day = _make_date(year or now.year, int(m[2]), int(m[1]))
        if year is None and day < now.date():
            day = _make_date(now.year + 1, int(m[2]), int(m[1]))
        rest = rest[:m.start()] + " " + rest[m.end():]

    clock: time | None = None
    if m := _TIME_COLON.search(rest):
        clock = _make_time(int(m[1]), int(m[2]))
    elif m := _TIME_AMPM.search(rest):
        hour = int(m[1]) % 12 + (12 if m[3] == "pm" else 0)
        if int(m[1]) > 12:
            raise TimeParseError(f"`{m[0]}` isn't a valid time. {EXAMPLES}")
        clock = _make_time(hour, int(m[2] or 0))
    elif m := _TIME_UHR.search(rest):
        clock = _make_time(int(m[1]), 0)
    if clock is None:
        raise TimeParseError(f"I need a time of day in `{text}`. {EXAMPLES}")
    rest = rest[:m.start()] + " " + rest[m.end():]

    weekday: int | None = None
    offset: int | None = None
    for word in re.split(r"[\s,]+", rest):
        word = word.strip(".")
        if not word or word in FILLER:
            continue
        if word in WEEKDAY_WORDS and weekday is None and day is None:
            weekday = WEEKDAY_WORDS[word]
        elif word in RELATIVE_DAYS and offset is None and day is None:
            offset = RELATIVE_DAYS[word]
        else:
            raise TimeParseError(f"I don't understand `{word}` in `{text}`. {EXAMPLES}")
    if weekday is not None and offset is not None:
        raise TimeParseError(f"`{text}` names two different days. {EXAMPLES}")

    if day is None:
        if offset is not None:
            day = now.date() + timedelta(days=offset)
        elif weekday is not None:
            ahead = (weekday - now.weekday()) % 7
            day = now.date() + timedelta(days=ahead)
            if ahead == 0 and datetime.combine(day, clock, tz) <= now:
                day += timedelta(days=7)
        else:  # just a time: today, or tomorrow if that time has passed
            day = now.date()
            if datetime.combine(day, clock, tz) <= now:
                day += timedelta(days=1)
    return check_future(datetime.combine(day, clock, tz), now)


def _make_date(year: int, month: int, day: int) -> date:
    try:
        return date(year, month, day)
    except ValueError:
        raise TimeParseError(f"{day:02d}.{month:02d}.{year} isn't a valid date. {EXAMPLES}") from None


def _make_time(hour: int, minute: int) -> time:
    if hour == 24 and minute == 0:
        hour = 0
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise TimeParseError(f"{hour}:{minute:02d} isn't a valid time. {EXAMPLES}")
    return time(hour, minute)


def check_future(when: datetime, now: datetime) -> datetime:
    """Raises TimeParseError if `when` is in the past or too far ahead."""
    if when <= now:
        raise TimeParseError(f"{when:%a %d.%m. %H:%M} is in the past. {EXAMPLES}")
    if when - now > timedelta(days=MAX_DAYS_AHEAD):
        raise TimeParseError(f"That's more than {MAX_DAYS_AHEAD} days ahead. Please plan something sooner.")
    return when


def zone_label(tz: ZoneInfo, when: datetime | None = None) -> str:
    """Short name of the server's time zone for plain text that can't show each member's own time,
    e.g. "Berlin time (CET)". Discord timestamps (<t:...>) are used everywhere else."""
    city = tz.key.split("/")[-1].replace("_", " ")
    abbr = (when or datetime.now(tz)).astimezone(tz).tzname()
    return f"{city} time ({abbr})" if abbr and not abbr.startswith(("+", "-")) else f"{city} time"


# Countries and short names people type instead of a time zone name.
ZONE_ALIASES = {
    "uk": "Europe/London", "gb": "Europe/London", "england": "Europe/London", "scotland": "Europe/London",
    "wales": "Europe/London", "ireland": "Europe/Dublin", "germany": "Europe/Berlin", "deutschland": "Europe/Berlin",
    "austria": "Europe/Vienna", "österreich": "Europe/Vienna", "switzerland": "Europe/Zurich",
    "schweiz": "Europe/Zurich", "netherlands": "Europe/Amsterdam", "france": "Europe/Paris",
    "spain": "Europe/Madrid", "italy": "Europe/Rome", "poland": "Europe/Warsaw", "portugal": "Europe/Lisbon",
    "finland": "Europe/Helsinki", "greece": "Europe/Athens", "turkey": "Europe/Istanbul",
    "utc": "UTC", "gmt": "Europe/London", "cet": "Europe/Berlin",
}


def all_zones() -> list[str]:
    from zoneinfo import available_timezones
    return sorted(z for z in available_timezones() if "/" in z and not z.startswith(("Etc/", "SystemV/", "posix/",
                                                                                   "right/")) or z == "UTC")


def find_zone(text: str) -> str | None:
    """'Europe/London', 'london', 'Scotland' or 'UK' -> 'Europe/London'. None if unknown or ambiguous."""
    wanted = text.strip().lower().replace(" ", "_")
    if not wanted:
        return None
    if wanted in ZONE_ALIASES:
        return ZONE_ALIASES[wanted]
    zones = all_zones()
    for z in zones:
        if z.lower() == wanted:
            return z
    by_city = [z for z in zones if z.split("/")[-1].lower() == wanted]
    return by_city[0] if len(by_city) == 1 else None
