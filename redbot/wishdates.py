"""Dates, platforms and links for the game wishlist, as members type them.

Announced dates are often vague, so a date has a precision:

    9 Jan 2027 · 09.01.2027 · 2027-01-09     -> day
    Jan 2027 · Januar 2027 · 01.2027         -> month
    Q3 2027                                  -> quarter
    H2 2027                                  -> half year
    Summer 2027 · Sommer 2027                -> season
    early / mid / late 2027                  -> third of a year
    2027                                     -> year
    TBA · TBD · ? · coming soon              -> no date yet

A game has several dates ("milestones"), typed one per line in the form:

    Beta: 9 Jan 2027
    Early access: Feb 2027
    Release: Q3 2027
    DLC Season 1: 2028
"""

from __future__ import annotations

import re
from calendar import monthrange
from dataclasses import asdict, dataclass
from datetime import date
from urllib.parse import urlparse

KINDS = ("beta", "early_access", "release", "dlc")
KIND_LABELS = {"beta": "Beta", "early_access": "Early access", "release": "Release", "dlc": "DLC"}
KIND_EMOJI = {"beta": "🧪", "early_access": "🚪", "release": "🚀", "dlc": "➕"}
MAX_MILESTONES = 8
MAX_PLATFORMS = 8
MAX_LINKS = 5

MONTHS = {
    "jan": 1, "january": 1, "januar": 1, "jänner": 1, "feb": 2, "february": 2, "februar": 2, "mar": 3, "march": 3,
    "mär": 3, "märz": 3, "maerz": 3, "apr": 4, "april": 4, "may": 5, "mai": 5, "jun": 6, "june": 6, "juni": 6,
    "jul": 7, "july": 7, "juli": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9, "oct": 10,
    "october": 10, "okt": 10, "oktober": 10, "nov": 11, "november": 11, "dec": 12, "december": 12, "dez": 12,
    "dezember": 12,
}
MONTH_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
# Season -> (first month, last month). Winter is the end of the year (games "coming winter 2027" mean Dec).
SEASONS = {"spring": (3, 5), "frühling": (3, 5), "fruehling": (3, 5), "summer": (6, 8), "sommer": (6, 8),
           "autumn": (9, 11), "fall": (9, 11), "herbst": (9, 11), "winter": (12, 12)}
SEASON_NAMES = {(3, 5): "Spring", (6, 8): "Summer", (9, 11): "Autumn", (12, 12): "Winter"}
PARTS = {"early": (1, 4), "anfang": (1, 4), "mid": (5, 8), "mitte": (5, 8), "late": (9, 12), "ende": (9, 12)}
PART_NAMES = {(1, 4): "Early", (5, 8): "Mid", (9, 12): "Late"}
TBA_WORDS = {"tba", "tbd", "?", "-", "unknown", "unbekannt", "coming soon", "to be announced", "to be determined",
             "demnächst", "soon"}


class DateError(ValueError):
    """Something the member typed that isn't a date (the message says how to write it)."""


@dataclass
class Milestone:
    kind: str                 # beta | early_access | release | dlc
    label: str | None         # e.g. "Open beta", "Season 1" (None: just the kind)
    start: str | None         # ISO date, None = TBA
    end: str | None
    precision: str            # day | month | quarter | half | season | part | year | tba
    source: str = "typed"     # typed | steam (filled in from the Steam store, refreshed daily)

    @property
    def name(self) -> str:
        """"Open beta", "DLC: Season 1", "Release"."""
        if not self.label:
            return KIND_LABELS[self.kind]
        if self.kind == "dlc":
            return f"DLC: {self.label}"
        return self.label

    @property
    def text(self) -> str:
        return date_text(self)

    def start_date(self) -> date | None:
        return date.fromisoformat(self.start) if self.start else None

    def end_date(self) -> date | None:
        return date.fromisoformat(self.end) if self.end else None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Milestone":
        return cls(d["kind"], d.get("label"), d.get("start"), d.get("end"), d.get("precision", "tba"),
                   d.get("source", "typed"))


def _month_end(year: int, month: int) -> date:
    return date(year, month, monthrange(year, month)[1])


def _year(text: str, today: date) -> int:
    y = int(text)
    if y < 100:
        y += 2000
    if not 2000 <= y <= today.year + 30:
        raise DateError(f"**{text}** isn't a year I can use.")
    return y


def parse_date(text: str, today: date) -> tuple[date | None, date | None, str]:
    """(first day, last day, precision) of what was typed. (None, None, "tba") for "TBA"."""
    raw = text.strip()
    t = raw.lower().strip(" .")
    t = re.sub(r"\s+", " ", t)
    if not t or t in TBA_WORDS:
        return None, None, "tba"
    try:
        # 2027-01-09 / 2027-01
        if m := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", t):
            d = date(int(m[1]), int(m[2]), int(m[3]))
            return d, d, "day"
        if m := re.fullmatch(r"(\d{4})-(\d{1,2})", t):
            y, mo = int(m[1]), int(m[2])
            return date(y, mo, 1), _month_end(y, mo), "month"
        # 9.1.2027 / 09.01.27
        if m := re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{2}|\d{4})", t):
            d = date(_year(m[3], today), int(m[2]), int(m[1]))
            return d, d, "day"
        # 01.2027 / 1/2027
        if m := re.fullmatch(r"(\d{1,2})[./](\d{4})", t):
            y, mo = _year(m[2], today), int(m[1])
            return date(y, mo, 1), _month_end(y, mo), "month"
        # 9 Jan 2027 / 9. Januar 2027 / 9 Jan, 2027
        if m := re.fullmatch(r"(\d{1,2})\.? ?([a-zäöü]+)\.?,? (\d{4})", t):
            if m[2] in MONTHS:
                d = date(_year(m[3], today), MONTHS[m[2]], int(m[1]))
                return d, d, "day"
        # Jan 9, 2027 (how Steam writes it)
        if m := re.fullmatch(r"([a-zäöü]+)\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})", t):
            if m[1] in MONTHS:
                d = date(_year(m[3], today), MONTHS[m[1]], int(m[2]))
                return d, d, "day"
        # Jan 2027 / Summer 2027 / early 2027
        if m := re.fullmatch(r"([a-zäöü]+)\.?,? (\d{4})", t):
            word, y = m[1], _year(m[2], today)
            if word in MONTHS:
                mo = MONTHS[word]
                return date(y, mo, 1), _month_end(y, mo), "month"
            if word in SEASONS:
                a, b = SEASONS[word]
                return date(y, a, 1), _month_end(y, b), "season"
            if word in PARTS:
                a, b = PARTS[word]
                return date(y, a, 1), _month_end(y, b), "part"
        # Q3 2027 / Q3/2027 / 2027 Q3
        if m := re.fullmatch(r"q([1-4])[ /]?(\d{4})", t) or re.fullmatch(r"(\d{4}) ?q([1-4])", t):
            q, y = (int(m[1]), _year(m[2], today)) if t.startswith("q") else (int(m[2]), _year(m[1], today))
            return date(y, 3 * q - 2, 1), _month_end(y, 3 * q), "quarter"
        # H2 2027
        if m := re.fullmatch(r"h([12])[ /]?(\d{4})", t):
            h, y = int(m[1]), _year(m[2], today)
            return date(y, 6 * h - 5, 1), _month_end(y, 6 * h), "half"
        if m := re.fullmatch(r"(\d{4})", t):
            y = _year(m[1], today)
            return date(y, 1, 1), date(y, 12, 31), "year"
    except ValueError as e:
        if isinstance(e, DateError):
            raise
        raise DateError(f"**{raw}** isn't a real date.") from e
    raise DateError(f"I can't read the date **{raw}**. Write it like `9 Jan 2027`, `Feb 2027`, `Q3 2027`, "
                    "`Summer 2027`, `2027` or `TBA`.")


def date_text(m: Milestone, short: bool = False) -> str:
    """How a date is shown: "9 Jan 2027", "Feb 2027", "Q3 2027", "Summer 2027", "2027", "TBA".
    short: without the year where the timeline's month axis already shows it ("9 Jan", "Feb", "Q3")."""
    s, e = m.start_date(), m.end_date()
    if s is None or e is None:
        return "TBA"
    year = "" if short else f" {s.year}"
    if m.precision == "day":
        return f"{s.day} {MONTH_SHORT[s.month - 1]}{year}"
    if m.precision == "month":
        return f"{MONTH_SHORT[s.month - 1]}{year}"
    if m.precision == "quarter":
        return f"Q{(s.month + 2) // 3}{year}"
    if m.precision == "half":
        return f"H{1 if s.month <= 6 else 2}{year}"
    if m.precision == "season":
        return f"{SEASON_NAMES.get((s.month, e.month), 'Season')}{year}"
    if m.precision == "part":
        return f"{PART_NAMES.get((s.month, e.month), 'Part of')}{year}"
    return f"{s.year}"


# ---------------------------------------------------------------- milestone lines
_KIND_WORDS = [
    # (regex on the part before the colon, kind). Checked in this order.
    (r"\b(dlc|season|seasons|saison|expansion|erweiterung|add-?on|update|patch|chapter|kapitel)\b", "dlc"),
    (r"\b(early access|ea|vorabzugang)\b", "early_access"),
    (r"\b(beta|alpha|playtest|test|demo)\b", "beta"),
    (r"\b(release|released|launch|full release|1\.0|full|vollversion|erscheint|veröffentlichung|date)\b", "release"),
]


def _kind_of(head: str) -> tuple[str, str | None] | None:
    h = head.strip().lower()
    for pattern, kind in _KIND_WORDS:
        if re.search(pattern, h):
            label = head.strip()
            if kind == "dlc":
                # "DLC Season 1" -> "Season 1", "DLC" -> None
                label = re.sub(r"(?i)^\s*dlc\b[\s:-]*", "", label).strip() or None
            elif label.lower() in (KIND_LABELS[kind].lower(), "ea", "release date", "launch", "full release"):
                label = None
            return kind, (label[:40] if label else None)
    return None


def parse_milestones(text: str, today: date) -> list[Milestone]:
    """The form's "Dates" field, one milestone per line ("Beta: 9 Jan 2027"). A single line without a name
    ("Q3 2027") is the release date. Raises DateError listing every line that's wrong."""
    lines = [line.strip(" •-*\t") for line in (text or "").splitlines()]
    lines = [line for line in lines if line]
    if not lines:
        return []
    out: list[Milestone] = []
    problems: list[str] = []
    for line in lines:
        head, sep, value = line.partition(":")
        if not sep:
            head, sep, value = line.partition("=")
        if not sep:
            m = re.fullmatch(r"(.*?\D)\s+[-–]\s+(.+)", line)
            if m:
                head, value, sep = m[1], m[2], "-"
        if not sep:
            if len(lines) == 1:
                head, value = "Release", line
            else:
                problems.append(f"`{line}`: write it as `Release: Q3 2027`")
                continue
        found = _kind_of(head)
        if not found:
            problems.append(f"`{line}`: start the line with **Beta**, **Early access**, **Release** or **DLC**")
            continue
        try:
            start, end, precision = parse_date(value, today)
        except DateError as e:
            problems.append(str(e))
            continue
        kind, label = found
        out.append(Milestone(kind, label, start.isoformat() if start else None, end.isoformat() if end else None,
                             precision))
    if problems:
        raise DateError("\n".join(f"• {p}" for p in problems))
    if len(out) > MAX_MILESTONES:
        raise DateError(f"That's {len(out)} dates. Up to {MAX_MILESTONES} fit, keep the most important ones.")
    return sort_milestones(out)


def sort_milestones(ms: list[Milestone]) -> list[Milestone]:
    """By date, dates not announced yet last (in beta, early access, release, DLC order)."""
    return sorted(ms, key=lambda m: (m.start is None, m.start or "", KINDS.index(m.kind)))


def milestones_text(ms: list[Milestone]) -> str:
    """Back into the form's format, for editing."""
    return "\n".join(f"{m.name if m.kind != 'dlc' else ('DLC ' + m.label if m.label else 'DLC')}: {m.text}"
                     for m in ms if m.source == "typed")


def next_milestone(ms: list[Milestone], today: date) -> Milestone | None:
    """The first milestone that hasn't passed yet (a "Q3" date counts until the end of Q3)."""
    for m in sort_milestones(ms):
        if m.end is None or m.end_date() >= today:
            return m
    return None


def finished_since(ms: list[Milestone]) -> date | None:
    """When the last date passed, if every date is known and has passed. None while something is still ahead."""
    if not ms or any(m.end is None for m in ms):
        return None
    return max(m.end_date() for m in ms)


def sort_key(ms: list[Milestone], today: date) -> tuple:
    """Wishlist order: next date first, then games without a date, then games that are out."""
    nxt = next_milestone(ms, today)
    if nxt is None:
        return (2, "")
    if nxt.start is None:
        return (1, "")
    return (0, nxt.start)


# ---------------------------------------------------------------- platforms and links
_PLATFORMS = {
    "pc": "PC", "windows": "PC", "win": "PC", "steam": "PC", "mac": "Mac", "macos": "Mac", "linux": "Linux",
    "ps5": "PS5", "playstation 5": "PS5", "ps4": "PS4", "playstation 4": "PS4", "playstation": "PlayStation",
    "xbox": "Xbox", "xbox series": "Xbox", "xbox series x": "Xbox", "xbox series x|s": "Xbox", "xsx": "Xbox",
    "xbox one": "Xbox One", "switch": "Switch", "nintendo switch": "Switch", "switch 2": "Switch 2",
    "nintendo switch 2": "Switch 2", "steam deck": "Steam Deck", "deck": "Steam Deck", "mobile": "Mobile",
    "ios": "iOS", "iphone": "iOS", "android": "Android", "vr": "VR",
}


def parse_platforms(text: str) -> list[str]:
    out: list[str] = []
    for part in re.split(r"[,;/\n]|\s+\+\s+|\s+and\s+|\s+und\s+", text or ""):
        p = re.sub(r"\s+", " ", part).strip(" .")
        if not p:
            continue
        name = _PLATFORMS.get(p.lower(), p[:20])
        if name not in out:
            out.append(name)
    return out[:MAX_PLATFORMS]


_LINK_NAMES = [
    ("store.steampowered.com", "Steam"), ("steamcommunity.com", "Steam"), ("youtube.com", "Trailer"),
    ("youtu.be", "Trailer"), ("store.epicgames.com", "Epic"), ("epicgames.com", "Epic"), ("gog.com", "GOG"),
    ("playstation.com", "PlayStation"), ("xbox.com", "Xbox"), ("nintendo.com", "Nintendo"),
    ("reddit.com", "Reddit"), ("discord.gg", "Discord"), ("discord.com", "Discord"), ("twitter.com", "X"),
    ("x.com", "X"), ("twitch.tv", "Twitch"), ("wikipedia.org", "Wiki"),
]


def link_name(url: str) -> str:
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    for domain, name in _LINK_NAMES:
        if host == domain or host.endswith("." + domain):
            return name
    return host.split(":")[0][:30] or "Link"


def parse_links(text: str) -> list[tuple[str, str]]:
    """One link per line, optionally with a name: "Trailer: https://…" or just "https://…".
    Raises DateError (same "please fix" path as dates) for anything that isn't an http(s) link."""
    out: list[tuple[str, str]] = []
    problems = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.search(r"https?://\S+", line)
        if not m:
            problems.append(f"`{line[:60]}` isn't a link (it has to start with https://)")
            continue
        url = m[0].rstrip(").,>")
        name = line[:m.start()].strip(" :-–|<")[:30] or link_name(url)
        if not urlparse(url).hostname:
            problems.append(f"`{url[:60]}` isn't a link")
            continue
        out.append((name, url))
    if problems:
        raise DateError("\n".join(f"• {p}" for p in problems))
    return out[:MAX_LINKS]


def links_text(links: list[tuple[str, str]]) -> str:
    return "\n".join(f"{name}: {url}" if name != link_name(url) else url for name, url in links)
