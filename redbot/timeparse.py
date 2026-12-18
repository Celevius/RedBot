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
    field = "date"  # which form field is wrong: "date" or "time"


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


def _make_date(year: int, month: int, day: int, examples: str = EXAMPLES) -> date:
    try:
        return date(year, month, day)
    except ValueError:
        raise TimeParseError(f"{day:02d}.{month:02d}.{year} isn't a valid date. {examples}") from None


def _make_time(hour: int, minute: int, examples: str = EXAMPLES) -> time:
    if hour == 24 and minute == 0:
        hour = 0
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise TimeParseError(f"{hour}:{minute:02d} isn't a valid time. {examples}")
    return time(hour, minute)


def check_future(when: datetime, now: datetime, hint: str = EXAMPLES) -> datetime:
    """Raises TimeParseError if `when` is in the past or too far ahead."""
    if when <= now:
        raise TimeParseError(f"{when:%a %d.%m.%Y %H:%M} has already passed. {hint}")
    if when - now > timedelta(days=MAX_DAYS_AHEAD):
        raise TimeParseError(f"That's more than {MAX_DAYS_AHEAD} days ahead. Please plan something sooner.")
    return when


# ---------------------------------------------------------------- the form's separate Date and Time fields
MONTHS = {
    1: ("january", "jan", "januar", "jänner"), 2: ("february", "feb", "februar"), 3: ("march", "mar", "märz", "maerz", "mär"),
    4: ("april", "apr"), 5: ("may", "mai"), 6: ("june", "jun", "juni"), 7: ("july", "jul", "juli"),
    8: ("august", "aug"), 9: ("september", "sep", "sept"), 10: ("october", "oct", "oktober", "okt"),
    11: ("november", "nov"), 12: ("december", "dec", "dezember", "dez"),
}
MONTH_WORDS = {word: month for month, words in MONTHS.items() for word in words}
DATE_EXAMPLES = "Try e.g. `25.12.`, `25.12.2027`, `25 Dec`, `Friday`, `tomorrow` or `in 3 weeks`."
TIME_EXAMPLES = "Try e.g. `20:00`, `20.15`, `8pm` or `8:30pm`."

_IN_UNITS = re.compile(r"^in\s+(\d{1,3})\s*(d|days?|tagen?|w|weeks?|wochen?|months?|monaten?|monat)$")
_NUM_DATE = re.compile(r"^(\d{1,2})[./](\d{1,2})(?:[./](\d{2}|\d{4})?)?\.?$")
_WORD_DATE = re.compile(r"^(\d{1,2})\.?\s*([a-zäöü]+)\.?(?:\s+(\d{4}))?$")          # 25 dec, 25. Dezember 2027
_WORD_DATE_US = re.compile(r"^([a-zäöü]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?(?:\s+(\d{4}))?$")  # dec 25, December 25th 2027


def _add_months(day: date, months: int) -> date:
    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    for last in (31, 30, 29, 28):
        try:
            return date(year, month, min(day.day, last))
        except ValueError:
            continue
    raise AssertionError("unreachable")


def _check_day(month: int, day: int) -> None:
    """Raises if no year has this day (31.02., 00.13.)."""
    try:
        date(2028, month, day)  # 2028 is a leap year, so 29.02. passes
    except ValueError:
        raise TimeParseError(f"{day:02d}.{month:02d}. isn't a valid date. {DATE_EXAMPLES}") from None


def _day_without_year(today: date, month: int, day: int) -> date:
    """25.12. means the next 25 December: this year, or next year if it already passed (29.02.: next leap year)."""
    _check_day(month, day)
    year = today.year
    while True:
        try:
            when = date(year, month, day)
            if when >= today:
                return when
        except ValueError:
            pass
        year += 1


def parse_date(text: str, today: date) -> date | int:
    """What a member typed in the form's Date field. Returns a date, or a weekday number (0 = Monday) when only a
    weekday was given (the time decides whether today still counts). Day first, like everywhere in Europe:
    03.04. is 3 April. Raises TimeParseError with a message members can read."""
    raw = " ".join(text.strip().lower().replace(",", " ").split())
    if not raw:
        raise TimeParseError(f"Please type a date. {DATE_EXAMPLES}")
    words = [w for w in raw.split() if w not in FILLER]
    one = " ".join(words)
    if one in RELATIVE_DAYS:
        return today + timedelta(days=RELATIVE_DAYS[one])
    if one in WEEKDAY_WORDS:
        return WEEKDAY_WORDS[one]
    if m := _IN_UNITS.match(raw):
        n, unit = int(m[1]), m[2]
        if unit.startswith("mon"):
            return _add_months(today, n)
        return today + timedelta(days=n * (7 if unit.startswith("w") else 1))
    if m := _ISO_DATE.fullmatch(one):
        return _make_date(int(m[1]), int(m[2]), int(m[3]), DATE_EXAMPLES)
    if m := _NUM_DATE.match(one):
        day, month, year = int(m[1]), int(m[2]), m[3]
        if year:
            return _make_date(int(year) + (2000 if len(year) == 2 else 0), month, day, DATE_EXAMPLES)
        return _day_without_year(today, month, day)
    for pattern, day_group, month_group in ((_WORD_DATE, 1, 2), (_WORD_DATE_US, 2, 1)):
        if (m := pattern.match(one)) and m[month_group] in MONTH_WORDS:
            day, month = int(m[day_group]), MONTH_WORDS[m[month_group]]
            if m[3]:
                return _make_date(int(m[3]), month, day, DATE_EXAMPLES)
            return _day_without_year(today, month, day)
    raise TimeParseError(f"I can't read the date `{text.strip()}`. {DATE_EXAMPLES}")


def parse_clock(text: str) -> time:
    """What a member typed in the form's Time field: 20:00, 20.15, 20 Uhr, 20h, 8pm, 8:30 pm, 2015.
    A bare 1-11 could be morning or evening, so it's refused instead of guessed."""
    raw = " ".join(text.strip().lower().split())
    if not raw:
        raise TimeParseError(f"Please type a time. {TIME_EXAMPLES}")
    if m := re.fullmatch(r"(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)", raw):
        hour, minute = int(m[1]), int(m[2] or 0)
        if not 1 <= hour <= 12:
            raise TimeParseError(f"`{text.strip()}` isn't a valid time. {TIME_EXAMPLES}")
        return _make_time(hour % 12 + (12 if m[3] == "pm" else 0), minute, TIME_EXAMPLES)
    if m := re.fullmatch(r"(\d{1,2})[:.](\d{2})(?:\s*(?:uhr|h))?", raw):
        return _make_time(int(m[1]), int(m[2]), TIME_EXAMPLES)
    if m := re.fullmatch(r"(\d{2})(\d{2})", raw):
        return _make_time(int(m[1]), int(m[2]), TIME_EXAMPLES)
    if m := re.fullmatch(r"(\d{1,2})(\s*(?:uhr|h))?", raw):
        hour = int(m[1])
        if 1 <= hour <= 11 and not m[2] and not m[1].startswith("0"):
            raise TimeParseError(f"Is `{text.strip()}` in the morning or the evening? Type e.g. `{hour}am` or "
                                 f"`{hour + 12}:00`.")
        return _make_time(hour, 0, TIME_EXAMPLES)
    raise TimeParseError(f"I can't read the time `{text.strip()}`. {TIME_EXAMPLES}")


def parse_date_time(date_text: str, time_text: str, now: datetime, tz: ZoneInfo) -> datetime:
    """The form's Date and Time fields as one moment in `tz` (the member's zone). Raises TimeParseError."""
    now = now.astimezone(tz)
    try:
        clock = parse_clock(time_text)
    except TimeParseError as e:
        e.field = "time"
        raise
    day = parse_date(date_text, now.date())
    if isinstance(day, int):  # a weekday: the next one, today only if that time is still ahead
        ahead = (day - now.weekday()) % 7
        day = now.date() + timedelta(days=ahead)
        if ahead == 0 and datetime.combine(day, clock, tz) <= now:
            day += timedelta(days=7)
    return check_future(datetime.combine(day, clock, tz), now, "Pick a later time or another day.")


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
