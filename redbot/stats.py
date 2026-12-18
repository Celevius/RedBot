"""Play-time statistics: who played what, and how long. Used by /stats and the activity recap."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import discord
from discord import ui

from .db import PlayEntry

COLOR_STATS = 0xFF4B55
TOP_GAMES = 10
TOP_PLAYERS = 5


@dataclass
class GameTotal:
    game_key: str
    game_name: str
    seconds: float = 0
    players: set[int] = field(default_factory=set)


@dataclass
class PlayerTotal:
    user_id: int
    seconds: float = 0
    per_game: dict[str, float] = field(default_factory=dict)


@dataclass
class Stats:
    games: list[GameTotal]
    players: list[PlayerTotal]
    names: dict[str, str]  # game_key -> display name

    @property
    def total_seconds(self) -> float:
        return sum(g.seconds for g in self.games)


def aggregate(entries: list[PlayEntry], since: float, until: float) -> Stats:
    """Sum play time per game and per member, counting only the part of each entry inside [since, until)."""
    games: dict[str, GameTotal] = {}
    players: dict[int, PlayerTotal] = {}
    names: dict[str, str] = {}
    for e in sorted(entries, key=lambda e: e.started_at):
        seconds = min(e.ended_at, until) - max(e.started_at, since)
        if seconds <= 0:
            continue
        names[e.game_key] = e.game_name  # latest name wins
        g = games.setdefault(e.game_key, GameTotal(e.game_key, e.game_name))
        g.seconds += seconds
        g.players.add(e.user_id)
        p = players.setdefault(e.user_id, PlayerTotal(e.user_id))
        p.seconds += seconds
        p.per_game[e.game_key] = p.per_game.get(e.game_key, 0) + seconds
    for g in games.values():
        g.game_name = names[g.game_key]
    return Stats(
        games=sorted(games.values(), key=lambda g: (-g.seconds, g.game_name.lower())),
        players=sorted(players.values(), key=lambda p: (-p.seconds, p.user_id)),
        names=names,
    )


def fmt_duration(seconds: float) -> str:
    minutes = int(round(seconds / 60))
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    if hours >= 10 or rest == 0:
        return f"{round(minutes / 60)} h"
    return f"{hours} h {rest} min"


def last_week_range(now: datetime, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """Monday 00:00 to Monday 00:00 of the week before `now` (server time)."""
    local = now.astimezone(tz)
    this_monday = datetime.combine((local - timedelta(days=local.weekday())).date(), datetime.min.time(), tz)
    last_monday = datetime.combine((this_monday - timedelta(days=7)).date(), datetime.min.time(), tz)
    return last_monday, this_monday


def week_id(now: datetime, tz: ZoneInfo) -> str:
    year, week, _ = now.astimezone(tz).isocalendar()
    return f"{year}-W{week:02d}"


def _bar(fraction: float, width: int = 10) -> str:
    filled = max(1, round(fraction * width)) if fraction > 0 else 0
    return "█" * filled + "░" * (width - filled)


def _escape(text: str) -> str:
    return discord.utils.escape_markdown(text)


def reads_69(seconds: float) -> bool:
    """Whether the time *as shown* is a 69 (the easter eggs in nice.py): '69 h' or '6 h 9 min'."""
    return fmt_duration(seconds) in ("69 h", "6 h 9 min")


def _dur(seconds: float, nice: bool) -> str:
    """fmt_duration, plus ' (nice)' when the 69 easter eggs are on and it reads 69."""
    return fmt_duration(seconds) + (" (nice)" if nice and reads_69(seconds) else "")


def render_stats(stats: Stats, title: str, names: dict[int, str], footer: str | None = None,
                 nice: bool = False) -> ui.LayoutView:
    """Server-wide stats card: most-played games and most active members."""
    container = ui.Container(accent_colour=COLOR_STATS)
    container.add_item(ui.TextDisplay(f"-# REDEMPTION STATS · {title.upper()}\n## 📊 What we played"))
    if not stats.games:
        container.add_item(ui.TextDisplay(
            "Nothing recorded for this period yet. Play time is counted from now-playing entries "
            "(automatic detection and `/playing`)."))
    else:
        top = stats.games[0].seconds
        lines = []
        for i, g in enumerate(stats.games[:TOP_GAMES], 1):
            players = len(g.players)
            lines.append(f"`{i:>2}.` **{_escape(g.game_name)}**\n"
                         f"     `{_bar(g.seconds / top)}` {_dur(g.seconds, nice)} · "
                         f"{players} player{'s' if players != 1 else ''}")
        if len(stats.games) > TOP_GAMES:
            lines.append(f"-# … and {len(stats.games) - TOP_GAMES} more games")
        container.add_item(ui.TextDisplay("### 🎮 Most played\n" + "\n".join(lines)))
        container.add_item(ui.Separator())
        medals = ["🥇", "🥈", "🥉"]
        lines = []
        for i, p in enumerate(stats.players[:TOP_PLAYERS]):
            fav = max(p.per_game, key=p.per_game.get)
            who = f"**{_escape(names[p.user_id])}**" if p.user_id in names else f"<@{p.user_id}>"
            mark = medals[i] if i < len(medals) else f"`{i + 1}.`"
            lines.append(f"{mark} {who} · {_dur(p.seconds, nice)} · mostly {_escape(stats.names[fav])}")
        container.add_item(ui.TextDisplay("### 🏆 Most active\n" + "\n".join(lines)))
        summary = (f"-# {_dur(stats.total_seconds, nice)} played in total by {len(stats.players)} "
                   f"member{'s' if len(stats.players) != 1 else ''} in {len(stats.games)} "
                   f"game{'s' if len(stats.games) != 1 else ''}.")
        container.add_item(ui.TextDisplay(summary + (f"\n-# {footer}" if footer else "")))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


def render_member_stats(stats: Stats, title: str, member_name: str, user_id: int, nice: bool = False,
                        awards: int = 0) -> ui.LayoutView:
    """One member's play time per game. awards: how many Nice awards (nice.py) the member has collected."""
    container = ui.Container(accent_colour=COLOR_STATS)
    me = next((p for p in stats.players if p.user_id == user_id), None)
    head = f"-# REDEMPTION STATS · {title.upper()}\n## 📊 {_escape(member_name)}"
    if me is None:
        container.add_item(ui.TextDisplay(head + "\nNo play time recorded for this period."))
    else:
        rank = stats.players.index(me) + 1
        games = sorted(me.per_game.items(), key=lambda kv: -kv[1])
        top = games[0][1]
        lines = [f"`{_bar(sec / top)}` **{_escape(stats.names[key])}** · {_dur(sec, nice)}"
                 for key, sec in games[:TOP_GAMES]]
        if len(games) > TOP_GAMES:
            lines.append(f"-# … and {len(games) - TOP_GAMES} more games")
        container.add_item(ui.TextDisplay(
            head + f"\n**{_dur(me.seconds, nice)}** played · #{rank} of {len(stats.players)} on the server\n\n"
            + "\n".join(lines)))
    if nice and awards:
        container.add_item(ui.TextDisplay(f"🏅 {awards} nice award{'s' if awards != 1 else ''} collected"))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view
