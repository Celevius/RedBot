"""Database backups: a daily copy of everything (board, stats, events, wishlist, servers), kept for a few days.

How it works:
  * Once a day, after BACKUP_HOUR (local TIMEZONE), the bot copies the database with SQLite's online backup (safe
    while the bot runs), checks the copy (PRAGMA integrity_check) and zips it into BACKUP_DIR (default: "backups"
    next to the database, i.e. inside the Docker volume). The newest BACKUP_KEEP_DAYS daily backups are kept.
  * The Windows auto-updater also makes one right before it installs a new version ("before-update"), so a
    rollback can also take the data back to how it was before that update (scripts/windows/rollback.ps1).
  * Off the server (Dominik 2026-12-18: a broken disk must not take the backups along): the daily backup is posted
    to a private Discord channel picked with /redbot backup channel (and/or BACKUP_WEBHOOK_URL). The watchdog also
    copies the zips out of the Docker volume to BACKUP_COPY_DIR on the host (best another disk).

The game-server password key (redbot-secret.key) is in the zips kept on the server, but never in the one posted to
Discord: whoever reads that channel must not be able to read the passwords.

Command line (also used by the host scripts):
    python -m redbot.backup create [--kind daily|before-update|manual] [--note TEXT]
    python -m redbot.backup list
    python -m redbot.backup restore FILE.zip     # only while the bot is stopped
"""

from __future__ import annotations

import argparse
import asyncio
import datetime as dt
import io
import logging
import os
import re
import sqlite3
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

if TYPE_CHECKING:  # pragma: no cover
    from .bot import RedBot

log = logging.getLogger(__name__)

DB_NAME_IN_ZIP = "redbot.sqlite3"
KEY_FILENAME = "redbot-secret.key"   # same as redbot/vault.py, kept here so this module needs no extra imports
KINDS = ("daily", "before-update", "manual")
KEEP_OTHER = 5                       # before-update and manual backups: the newest 5 of each are kept
CHECK_EVERY = 600                    # the bot looks every 10 minutes whether today's backup is due
DISCORD_FILE_LIMIT = 10 * 1024 * 1024  # bots and webhooks may upload 10 MB per message
CHANNEL_META = "backup_channel"        # "<guild id>:<channel id>" set with /redbot backup channel
_NAME = re.compile(r"^redbot-(daily|before-update|manual)-(\d{4}-\d{2}-\d{2}_\d{6})(?:-([\w.\-]+))?\.zip$")


@dataclass(frozen=True)
class BackupFile:
    path: Path
    kind: str
    created: dt.datetime   # UTC
    note: str

    @property
    def size(self) -> int:
        return self.path.stat().st_size


def default_backup_dir(database_path: str) -> str:
    return os.path.join(os.path.dirname(os.path.abspath(database_path)), "backups")


def _safe_note(note: str) -> str:
    return re.sub(r"[^\w.\-]+", "-", note).strip("-")[:40]


def backup_name(kind: str, when: dt.datetime, note: str = "") -> str:
    if kind not in KINDS:
        raise ValueError(f"unknown backup kind {kind!r}")
    stamp = when.astimezone(dt.timezone.utc).strftime("%Y-%m-%d_%H%M%S")
    note = _safe_note(note)
    return f"redbot-{kind}-{stamp}{'-' + note if note else ''}.zip"


def parse_name(path: Path) -> BackupFile | None:
    match = _NAME.match(path.name)
    if not match:
        return None
    created = dt.datetime.strptime(match.group(2), "%Y-%m-%d_%H%M%S").replace(tzinfo=dt.timezone.utc)
    return BackupFile(path, match.group(1), created, match.group(3) or "")


def list_backups(backup_dir: str | os.PathLike, kind: str | None = None) -> list[BackupFile]:
    """Backups in the folder, newest first."""
    folder = Path(backup_dir)
    if not folder.is_dir():
        return []
    found = [b for b in (parse_name(p) for p in folder.glob("redbot-*.zip")) if b and (kind is None or b.kind == kind)]
    return sorted(found, key=lambda b: b.created, reverse=True)


def _copy_database(database_path: str, target: str) -> None:
    """Consistent copy of a database that may be in use (SQLite's online backup), then checked."""
    if not os.path.isfile(database_path):
        raise FileNotFoundError(f"database {database_path} not found")
    src = sqlite3.connect(database_path, timeout=30)  # plain path: URIs with drive letters are fragile on Windows
    try:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
            result = dst.execute("PRAGMA integrity_check").fetchone()[0]
            if result != "ok":
                raise RuntimeError(f"the copy of the database is damaged: {result}")
        finally:
            dst.close()
    finally:
        src.close()


def human_size(size: int) -> str:
    """1536 -> '1.5 KB'. A small database is tens of KB, which '0.0 MB' hid (Dominik, 2026-12-18)."""
    for unit in ("bytes", "KB", "MB"):
        if size < 1024 or unit == "MB":
            return f"{size} bytes" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} MB"


def count_rows(database_path: str) -> tuple[int, int]:
    """(tables, rows) in a database: shows at a glance that a backup isn't empty."""
    con = sqlite3.connect(database_path)
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                           "AND name NOT LIKE 'sqlite_%'")]
        return len(names), sum(con.execute(f'SELECT COUNT(*) FROM "{n}"').fetchone()[0] for n in names)
    finally:
        con.close()


def create_backup(database_path: str, backup_dir: str, kind: str = "manual", note: str = "", *,
                  include_key: bool = True, now: dt.datetime | None = None) -> Path:
    """Write one backup zip and return its path. Raises if the database can't be copied or the copy is damaged."""
    now = now or dt.datetime.now(dt.timezone.utc)
    os.makedirs(backup_dir, exist_ok=True)
    final = Path(backup_dir) / backup_name(kind, now, note)
    with tempfile.TemporaryDirectory(prefix="redbot-backup-") as tmp:
        copy = os.path.join(tmp, DB_NAME_IN_ZIP)
        _copy_database(database_path, copy)
        tables, rows = count_rows(copy)
        partial = final.with_name(final.name + ".partial")
        with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(copy, DB_NAME_IN_ZIP)
            key = os.path.join(os.path.dirname(os.path.abspath(database_path)), KEY_FILENAME)
            if include_key and os.path.isfile(key):
                zf.write(key, KEY_FILENAME)
            zf.writestr("README.txt",
                        f"RedBot backup ({kind}) made {now.isoformat(timespec='seconds')}.\n"
                        "Restore while the bot is stopped: python -m redbot.backup restore <this file>\n"
                        "or on Windows with Docker: scripts\\windows\\restore-backup.ps1\n")
        os.replace(partial, final)
    log.info("Backup written: %s (%s, %s rows in %s tables)", final, human_size(final.stat().st_size),
             f"{rows:,}", tables)
    return final


def prune(backup_dir: str, keep_daily: int) -> list[Path]:
    """Delete old backups: keep the newest keep_daily daily ones and the newest KEEP_OTHER of the other kinds."""
    removed: list[Path] = []
    for kind in KINDS:
        keep = max(1, keep_daily) if kind == "daily" else KEEP_OTHER
        for old in list_backups(backup_dir, kind)[keep:]:
            try:
                old.path.unlink()
                removed.append(old.path)
            except OSError as exc:
                log.warning("Could not delete old backup %s: %s", old.path, exc)
    for leftover in Path(backup_dir).glob("*.partial") if os.path.isdir(backup_dir) else []:
        if time.time() - leftover.stat().st_mtime > 3600:  # from a backup that crashed halfway
            leftover.unlink(missing_ok=True)
    return removed


def restore_backup(zip_path: str, database_path: str, *, now: dt.datetime | None = None) -> Path | None:
    """Put the database from a backup in place. The bot must be stopped. Returns where the replaced database was
    moved to (kept, in case the restore was a mistake), or None if there was none."""
    now = now or dt.datetime.now(dt.timezone.utc)
    with zipfile.ZipFile(zip_path) as zf:
        if DB_NAME_IN_ZIP not in zf.namelist():
            raise ValueError(f"{zip_path} is not a RedBot backup (no {DB_NAME_IN_ZIP} inside)")
        folder = os.path.dirname(os.path.abspath(database_path))
        os.makedirs(folder, exist_ok=True)
        incoming = database_path + ".restoring"
        with zf.open(DB_NAME_IN_ZIP) as src, open(incoming, "wb") as dst:
            dst.write(src.read())
        check = sqlite3.connect(incoming)
        try:
            result = check.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            check.close()
        if result != "ok":
            os.remove(incoming)
            raise RuntimeError(f"the database in {zip_path} is damaged: {result}")
        kept = None
        if os.path.exists(database_path):
            kept = Path(f"{database_path}.before-restore-{now.strftime('%Y-%m-%d_%H%M%S')}")
            os.replace(database_path, kept)
        for suffix in ("-wal", "-shm", "-journal"):  # leftovers of the old database must not be applied to this one
            if os.path.exists(database_path + suffix):
                os.remove(database_path + suffix)
        os.replace(incoming, database_path)
        key = os.path.join(folder, KEY_FILENAME)
        if KEY_FILENAME in zf.namelist() and not os.path.exists(key):
            with zf.open(KEY_FILENAME) as src, open(key, "wb") as dst:
                dst.write(src.read())
    return kept


def last_slot(now: dt.datetime, hour: int, tz: dt.tzinfo) -> dt.datetime:
    """The most recent "BACKUP_HOUR o'clock" (local time) at or before now, in UTC."""
    local = now.astimezone(tz)
    slot = local.replace(hour=hour, minute=0, second=0, microsecond=0)
    if slot > local:
        slot -= dt.timedelta(days=1)
    return slot.astimezone(dt.timezone.utc)


def daily_due(backup_dir: str, now: dt.datetime, hour: int, tz: dt.tzinfo) -> bool:
    newest = list_backups(backup_dir, "daily")
    return not newest or newest[0].created < last_slot(now, hour, tz)


class BackupManager:
    """Makes the daily backup inside the running bot and reports failures to the alert channel."""

    def __init__(self, bot: "RedBot") -> None:
        cfg = bot.config
        self.bot = bot
        self.database_path = cfg.database_path
        self.backup_dir = cfg.backup_dir or default_backup_dir(cfg.database_path)
        self.keep_days = cfg.backup_keep_days
        self.hour = cfg.backup_hour
        self.webhook_url = cfg.backup_webhook_url
        try:
            self.tz: dt.tzinfo = ZoneInfo(cfg.timezone)
        except Exception:
            self.tz = dt.timezone.utc
        self._task: asyncio.Task | None = None
        self._failed_alerted = False
        self.last_error: str | None = None
        self.last_offsite: dt.datetime | None = None

    def start(self) -> None:
        if self.keep_days <= 0:
            log.warning("Daily backups are switched off (BACKUP_KEEP_DAYS=0).")
            return
        if not self._task:
            self._task = asyncio.create_task(self._loop())

    def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def _loop(self) -> None:
        await asyncio.sleep(60)  # let the bot start first
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Backup check failed")
            await asyncio.sleep(CHECK_EVERY)

    async def run_once(self, now: dt.datetime | None = None) -> Path | None:
        now = now or dt.datetime.now(dt.timezone.utc)
        if not daily_due(self.backup_dir, now, self.hour, self.tz):
            return None
        try:
            path = await asyncio.to_thread(create_backup, self.database_path, self.backup_dir, "daily", "", now=now)
            await asyncio.to_thread(prune, self.backup_dir, self.keep_days)
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            log.exception("Daily backup failed")
            if not self._failed_alerted:  # once until it works again, not every 10 minutes
                self._failed_alerted = True
                await self.bot.health.alert(f"⚠️ **The daily database backup failed**: {self.last_error}"[:1500],
                                            mention=True)
            return None
        if self._failed_alerted:
            await self.bot.health.alert("✅ The daily database backup works again.")
        self._failed_alerted = False
        self.last_error = None
        await self.send_offsite(now)
        return path

    # ---- copy off the server: a private Discord channel (/redbot backup channel) and/or BACKUP_WEBHOOK_URL ----
    async def offsite_channel(self) -> tuple[int, int] | None:
        """(guild id, channel id) set with /redbot backup channel, or None."""
        value = await self.bot.db.get_meta(CHANNEL_META)
        if not value or ":" not in value:
            return None
        guild_id, channel_id = value.split(":", 1)
        return int(guild_id), int(channel_id)

    async def set_offsite_channel(self, guild_id: int | None, channel_id: int | None) -> None:
        await self.bot.db.set_meta(CHANNEL_META, f"{guild_id}:{channel_id}" if guild_id and channel_id else "")

    async def send_offsite(self, now: dt.datetime, *, reason: str = "daily") -> list[str]:
        """Post a copy (without the password key) to the backup channel and BACKUP_WEBHOOK_URL. Returns where it
        went. Never raises: problems are reported to the alert channel."""
        target = await self.offsite_channel()
        if not target and not self.webhook_url:
            return []
        try:
            with tempfile.TemporaryDirectory(prefix="redbot-offsite-") as tmp:
                path = await asyncio.to_thread(create_backup, self.database_path, tmp, "daily", "",
                                               include_key=False, now=now)
                data = path.read_bytes()
                name = path.name
        except Exception as exc:
            log.warning("Could not prepare the backup for Discord: %s", exc)
            await self.bot.health.alert(f"⚠️ Could not prepare the backup copy for Discord: {exc}"[:500], mention=True)
            return []
        if len(data) > DISCORD_FILE_LIMIT:
            await self.bot.health.alert(
                f"⚠️ The backup is {len(data) / 1e6:.1f} MB, too big for Discord (10 MB), so it was only saved on "
                "the server. Use BACKUP_COPY_DIR on another disk instead.", mention=True)
            return []
        import discord  # only inside the running bot

        text = (f"🗄️ RedBot {'daily ' if reason == 'daily' else ''}backup, {now.astimezone(self.tz):%Y-%m-%d %H:%M} "
                f"({human_size(len(data))}). To restore it, download the file to the server and run "
                "`restore-backup.ps1 -File <path>`. Game server passwords are not readable from this copy.")
        sent: list[str] = []
        if target:
            channel = self.bot.get_channel(target[1])
            try:
                if channel is None:
                    channel = await self.bot.fetch_channel(target[1])
                await channel.send(text, file=discord.File(io.BytesIO(data), filename=name),
                                   allowed_mentions=discord.AllowedMentions.none(), silent=True)
                sent.append(f"<#{target[1]}>")
            except Exception as exc:
                log.warning("Could not post the backup to channel %s: %s", target[1], exc)
                await self.bot.health.alert(
                    f"⚠️ Could not post the backup to <#{target[1]}>: {exc}. The bot needs View Channel, Send "
                    "Messages and Attach Files there (or pick another channel with `/redbot backup channel`)."[:600],
                    mention=True)
        if self.webhook_url:
            session = getattr(self.bot, "http_session", None)
            try:
                webhook = discord.Webhook.from_url(self.webhook_url, session=session)
                await webhook.send(text, file=discord.File(io.BytesIO(data), filename=name),
                                   username="RedBot backups", allowed_mentions=discord.AllowedMentions.none())
                sent.append("BACKUP_WEBHOOK_URL")
            except Exception as exc:
                log.warning("Could not post the backup to BACKUP_WEBHOOK_URL: %s", exc)
                await self.bot.health.alert(f"⚠️ Could not post the backup to BACKUP_WEBHOOK_URL: {exc}"[:500],
                                            mention=True)
        if sent:
            self.last_offsite = now
        return sent

    async def backup_now(self) -> tuple[Path, list[str]]:
        """Backup on request (/redbot backup now): saved on the server and posted off it. Raises if saving fails."""
        now = dt.datetime.now(dt.timezone.utc)
        path = await asyncio.to_thread(create_backup, self.database_path, self.backup_dir, "manual", "", now=now)
        await asyncio.to_thread(prune, self.backup_dir, self.keep_days)
        return path, await self.send_offsite(now, reason="manual")


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m redbot.backup", description="RedBot database backups")
    parser.add_argument("--database", default=None, help="database file (default: DATABASE_PATH or redbot.sqlite3)")
    parser.add_argument("--dir", default=None, help="backup folder (default: BACKUP_DIR or 'backups' next to it)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    make = sub.add_parser("create", help="make a backup now")
    make.add_argument("--kind", choices=KINDS, default="manual")
    make.add_argument("--note", default="")
    sub.add_parser("list", help="list the backups")
    rest = sub.add_parser("restore", help="put a backup in place (stop the bot first)")
    rest.add_argument("file")
    rest.add_argument("--force", action="store_true", help="restore even if the bot seems to be running")
    args = parser.parse_args(argv)

    from .config import _load_dotenv

    _load_dotenv()
    database = args.database or os.environ.get("DATABASE_PATH") or "redbot.sqlite3"
    folder = args.dir or os.environ.get("BACKUP_DIR", "").strip() or default_backup_dir(database)
    if args.cmd == "create":
        path = create_backup(database, folder, args.kind, args.note)
        keep = int(os.environ.get("BACKUP_KEEP_DAYS", "") or "14")
        prune(folder, keep)
        print(path)
    elif args.cmd == "list":
        for b in list_backups(folder):
            print(f"{b.created:%Y-%m-%d %H:%M} UTC  {b.kind:<13} {human_size(b.size):>10}  {b.path}")
    else:
        from .health import default_health_file

        health = default_health_file(database) or ""
        if not args.force and os.path.exists(health) and time.time() - os.path.getmtime(health) < 180:
            print("The bot seems to be running (its health file was updated in the last 3 minutes). Stop it first, "
                  "or add --force.", file=sys.stderr)
            return 2
        kept = restore_backup(args.file, database)
        print(f"Restored {args.file} to {database}." + (f" The previous database was kept as {kept}." if kept else ""))
    return 0


if __name__ == "__main__":
    sys.exit(_cli())
