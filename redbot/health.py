"""Health reporting: a heartbeat file, alerts to a Discord webhook and an optional external heartbeat URL.

The bot can't report its own death, so health is checked from three sides:

1. Inside the bot (this module): problems with the board (channel gone, refresh keeps failing) are posted to the
   alert webhook while the bot still runs, and an "all good again" message once they are fixed.
2. On the host: the bot writes a small JSON heartbeat file next to its database after every board refresh.
   `python -m redbot.health` reads it and exits 1 when the bot is stuck or offline. Docker uses that as its
   HEALTHCHECK, and the Windows watchdog/auto-updater use Docker's verdict.
3. From outside: if HEARTBEAT_URL is set (e.g. a free healthchecks.io check), the bot calls it every minute
   while healthy. If the whole server goes down, that service notices the missing calls and alerts.

This file must stay importable without discord.py being loaded, because Docker runs the health check often.
"""

from __future__ import annotations

import json
import logging
import math
import os
import sys
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    import aiohttp
    import discord

log = logging.getLogger(__name__)

HEALTH_FILENAME = "redbot-health.json"
FAILURES_BEFORE_ALERT = 3      # consecutive failed board refreshes before someone is alerted
HEARTBEAT_EVERY = 60           # seconds between calls to HEARTBEAT_URL


def default_health_file(database_path: str) -> str | None:
    if database_path == ":memory:":
        return None
    return os.path.join(os.path.dirname(os.path.abspath(database_path)), HEALTH_FILENAME)


def max_age(refresh_seconds: int) -> int:
    """How old the heartbeat may get before the bot counts as stuck."""
    return max(300, 5 * refresh_seconds)


@dataclass
class Problem:
    message: str
    since: float = field(default_factory=time.time)
    failures: int = 1
    # Config problems (no board channel) are reported right away; errors only once they repeat.
    immediate: bool = False
    alerted: bool = False

    @property
    def due(self) -> bool:
        return self.immediate or self.failures >= FAILURES_BEFORE_ALERT

    @property
    def is_error(self) -> bool:
        return not self.immediate


class Health:
    def __init__(self, client: "discord.Client", *, version: str, refresh_seconds: int, health_file: str | None,
                 alert_webhook_url: str | None = None, alert_mention: str = "", heartbeat_url: str | None = None):
        self.client = client
        self.version = version
        self.refresh_seconds = refresh_seconds
        self.health_file = health_file
        if health_file:
            # A heartbeat left by the previous run (or version) must not make this start look healthy.
            try:
                os.remove(health_file)
            except OSError:
                pass
        self.alert_webhook_url = alert_webhook_url or None
        self.alert_mention = alert_mention.strip()
        self.heartbeat_url = heartbeat_url or None
        self.started_at = time.time()
        self.last_connected_at: float | None = None
        self.last_board_loop_at: float | None = None
        self.problems: dict[int, Problem] = {}
        self._last_heartbeat = 0.0

    # --- what the board reports -----------------------------------------------------------------------
    def board_ok(self, guild_id: int) -> "Problem | None":
        """The board of a server refreshed fine. Returns the problem that is now solved, if there was one."""
        return self.problems.pop(guild_id, None)

    def board_problem(self, guild_id: int, message: str, *, immediate: bool = False) -> Problem:
        problem = self.problems.get(guild_id)
        if problem and problem.message == message:
            problem.failures += 1
        else:
            problem = self.problems[guild_id] = Problem(message, immediate=immediate)
        return problem

    # --- state ------------------------------------------------------------------------------------------
    def connected(self) -> bool:
        latency = getattr(self.client, "latency", float("nan"))
        return bool(self.client.is_ready() and not self.client.is_closed() and math.isfinite(latency))

    def snapshot(self, now: float | None = None) -> dict[str, Any]:
        now = now or time.time()
        return {
            "version": self.version,
            "pid": os.getpid(),
            "started_at": self.started_at,
            "updated_at": now,
            "max_age": max_age(self.refresh_seconds),
            "connected": self.connected(),
            "last_connected_at": self.last_connected_at,
            "last_board_loop_at": self.last_board_loop_at,
            "problems": [
                {"guild_id": gid, "guild": self._guild_name(gid), "message": p.message, "since": p.since,
                 "failures": p.failures, "error": p.is_error}
                for gid, p in self.problems.items()
            ],
        }

    def _guild_name(self, guild_id: int) -> str:
        guild = self.client.get_guild(guild_id) if hasattr(self.client, "get_guild") else None
        return guild.name if guild else str(guild_id)

    # --- called after every run of the board loop -------------------------------------------------------
    async def tick(self, http: "aiohttp.ClientSession | None") -> None:
        now = time.time()
        self.last_board_loop_at = now
        if self.connected():
            self.last_connected_at = now
        snap = self.snapshot(now)
        self._write(snap)
        await self._send_due_alerts()
        if self.heartbeat_url and http and now - self._last_heartbeat >= HEARTBEAT_EVERY:
            healthy, _ = evaluate(snap, now)
            if healthy:
                self._last_heartbeat = now
                try:
                    async with http.get(self.heartbeat_url, timeout=10) as resp:
                        resp.raise_for_status()
                except Exception as exc:  # a broken monitoring service must not break the bot
                    log.warning("Heartbeat to HEARTBEAT_URL failed: %s", exc)

    def _write(self, snap: dict[str, Any]) -> None:
        if not self.health_file:
            return
        tmp = f"{self.health_file}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(snap, fh)
            os.replace(tmp, self.health_file)
        except OSError as exc:  # e.g. the health check has the file open on Windows; next round works
            log.debug("Could not write %s: %s", self.health_file, exc)

    async def _send_due_alerts(self) -> None:
        for gid, problem in list(self.problems.items()):
            if problem.due and not problem.alerted:
                problem.alerted = True
                await self.alert(f"⚠️ **Board problem in {self._guild_name(gid)}**: {problem.message}", mention=True)

    async def resolved(self, guild_id: int, problem: Problem | None) -> None:
        if problem and problem.alerted:
            await self.alert(f"✅ The board in {self._guild_name(guild_id)} is refreshing again.")

    async def alert(self, text: str, *, mention: bool = False) -> None:
        log.warning("Alert: %s", text)
        if not self.alert_webhook_url:
            return
        session = getattr(self.client, "http_session", None)
        if session is None:
            return
        import discord  # only inside the running bot, see the module docstring

        if mention and self.alert_mention:
            text = f"{self.alert_mention} {text}"
        try:
            webhook = discord.Webhook.from_url(self.alert_webhook_url, session=session)
            await webhook.send(f"[RedBot {self.version}] {text}"[:2000], username="RedBot alerts",
                               allowed_mentions=discord.AllowedMentions(users=True, roles=True, everyone=False))
        except Exception as exc:
            log.warning("Could not send the alert to ALERT_WEBHOOK_URL: %s", exc)


def evaluate(snap: dict[str, Any], now: float | None = None) -> tuple[bool, str]:
    """Decide from a heartbeat snapshot whether the bot is healthy. Returns (healthy, reason)."""
    now = now or time.time()
    limit = snap.get("max_age") or 300
    age = now - (snap.get("updated_at") or 0)
    if age > limit:
        return False, f"board loop stuck: last heartbeat {age:.0f} s ago (limit {limit} s)"
    last_connected = snap.get("last_connected_at")
    if not last_connected or now - last_connected > limit:
        return False, "not connected to Discord" + (f" for {now - last_connected:.0f} s" if last_connected else "")
    for p in snap.get("problems", []):
        if p.get("error") and p.get("failures", 0) >= FAILURES_BEFORE_ALERT:
            return False, f"board refresh keeps failing in {p.get('guild')}: {p.get('message')}"
    return True, f"ok, version {snap.get('version')}"


def check(path: str, now: float | None = None, expected_version: str | None = None) -> tuple[bool, str]:
    """expected_version: the version of the code running this check. A heartbeat of another version is left over
    from the previous container (the file lives in the data volume) and says nothing about this one: before 0.22.1
    an update was reported healthy within seconds because of that, before the new version had even logged in."""
    try:
        with open(path, encoding="utf-8") as fh:
            snap = json.load(fh)
    except FileNotFoundError:
        return False, f"no heartbeat yet ({path} missing): still starting or not logged in"
    except (OSError, ValueError) as exc:
        return False, f"heartbeat unreadable: {exc}"
    if expected_version and snap.get("version") != expected_version:
        return False, (f"heartbeat is still from version {snap.get('version')}, not {expected_version}: "
                       "this version is still starting or not logged in")
    return evaluate(snap, now)


def main() -> int:
    path = (os.environ.get("HEALTH_FILE")
            or default_health_file(os.environ.get("DATABASE_PATH", "redbot.sqlite3")) or HEALTH_FILENAME)
    if len(sys.argv) > 1 and sys.argv[1] == "--json":
        try:
            with open(path, encoding="utf-8") as fh:
                print(fh.read())
            return 0
        except OSError as exc:
            print(json.dumps({"error": str(exc)}))
            return 1
    from . import __version__  # only the version string, no discord.py

    healthy, reason = check(path, expected_version=__version__)
    print(("healthy: " if healthy else "UNHEALTHY: ") + reason)
    return 0 if healthy else 1


if __name__ == "__main__":
    sys.exit(main())
