"""Daily database backups (Dominik 2026-12-18: a broken disk must not wipe stats, events and the wishlist)."""

import datetime as dt
import os
import sqlite3
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest

from redbot import backup
from redbot.backup import (BackupManager, create_backup, daily_due, last_slot, list_backups, prune,
                           restore_backup)
from redbot.db import Database

UTC = dt.timezone.utc
BERLIN = ZoneInfo("Europe/Berlin")


@pytest.fixture
async def database(tmp_path):
    path = str(tmp_path / "data" / "redbot.sqlite3")
    os.makedirs(os.path.dirname(path))
    db = Database(path)
    await db.connect()
    await db.set_board_channel(1, 555)
    await db.set_setting(1, "board_retention_days", 9)
    await db.conn.commit()
    yield db
    await db.close()


def board_channel(path):
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT board_channel_id FROM guild_settings WHERE guild_id = 1").fetchone()[0]
    finally:
        con.close()


async def test_backup_while_the_bot_runs_and_restore(database, tmp_path):
    (tmp_path / "data" / "redbot-secret.key").write_bytes(b"secret")
    folder = str(tmp_path / "data" / "backups")
    path = create_backup(database.path, folder, "daily")  # the bot's connection stays open
    with zipfile.ZipFile(path) as zf:
        assert {"redbot.sqlite3", "redbot-secret.key", "README.txt"} <= set(zf.namelist())
    assert [b.kind for b in list_backups(folder)] == ["daily"]

    # Something goes wrong after the backup ...
    await database.set_board_channel(1, 999)
    await database.conn.commit()
    await database.close()
    kept = restore_backup(str(path), database.path)
    assert board_channel(database.path) == 555
    assert kept is not None and board_channel(str(kept)) == 999  # the replaced database is kept, just in case


async def test_offsite_copy_leaves_out_the_password_key(database, tmp_path):
    (tmp_path / "data" / "redbot-secret.key").write_bytes(b"secret")
    path = create_backup(database.path, str(tmp_path / "out"), "daily", include_key=False)
    with zipfile.ZipFile(path) as zf:
        assert "redbot-secret.key" not in zf.namelist()


def test_restore_refuses_a_damaged_or_foreign_file(tmp_path):
    bad = tmp_path / "x.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("redbot.sqlite3", b"this is not a database" * 100)
    target = tmp_path / "redbot.sqlite3"
    target.write_bytes(b"keep me")
    with pytest.raises(Exception):
        restore_backup(str(bad), str(target))
    assert target.read_bytes() == b"keep me"
    other = tmp_path / "y.zip"
    with zipfile.ZipFile(other, "w") as zf:
        zf.writestr("photo.jpg", b"")
    with pytest.raises(ValueError):
        restore_backup(str(other), str(target))


async def test_old_backups_are_pruned(database, tmp_path):
    folder = str(tmp_path / "b")
    start = dt.datetime(2026, 12, 1, 3, tzinfo=UTC)
    for day in range(20):
        create_backup(database.path, folder, "daily", now=start + dt.timedelta(days=day))
    for n in range(7):
        create_backup(database.path, folder, "before-update", f"to-0.2{n}.0", now=start + dt.timedelta(hours=n))
    prune(folder, keep_daily=14)
    daily = list_backups(folder, "daily")
    assert len(daily) == 14 and daily[0].created == start + dt.timedelta(days=19)
    updates = list_backups(folder, "before-update")
    assert len(updates) == backup.KEEP_OTHER and updates[0].note == "to-0.26.0"


def test_daily_backup_is_due_once_a_day_after_the_backup_hour(tmp_path):
    folder = tmp_path / "b"
    folder.mkdir()
    # 03:30 Berlin: the last 04:00 was yesterday.
    now = dt.datetime(2026, 12, 18, 3, 30, tzinfo=BERLIN)
    assert last_slot(now, 4, BERLIN) == dt.datetime(2026, 12, 17, 4, tzinfo=BERLIN)
    assert daily_due(str(folder), now, 4, BERLIN)  # no backup at all yet
    (folder / "redbot-daily-2026-12-17_031000.zip").write_bytes(b"")  # 04:10 Berlin yesterday
    assert not daily_due(str(folder), now, 4, BERLIN)
    assert daily_due(str(folder), dt.datetime(2026, 12, 18, 4, 5, tzinfo=BERLIN), 4, BERLIN)


def bot_with(database, folder, webhook=None):
    config = SimpleNamespace(database_path=database.path, backup_dir=folder, backup_keep_days=14, backup_hour=4,
                             backup_webhook_url=webhook, timezone="Europe/Berlin")
    channel = SimpleNamespace(send=AsyncMock())
    return SimpleNamespace(config=config, health=SimpleNamespace(alert=AsyncMock()), http_session=None, db=database,
                           get_channel=lambda cid: channel if cid == 555 else None, channel=channel)


async def test_manager_makes_one_backup_per_day_and_alerts_once_on_failure(database, tmp_path):
    folder = str(tmp_path / "b")
    bot = bot_with(database, folder)
    manager = BackupManager(bot)
    now = dt.datetime(2026, 12, 18, 5, tzinfo=BERLIN)
    assert await manager.run_once(now) is not None
    assert await manager.run_once(now + dt.timedelta(minutes=10)) is None  # already done today
    assert len(list_backups(folder)) == 1

    manager.database_path = str(tmp_path / "missing.sqlite3")
    tomorrow = now + dt.timedelta(days=1)
    assert await manager.run_once(tomorrow) is None
    assert await manager.run_once(tomorrow + dt.timedelta(minutes=10)) is None
    assert bot.health.alert.await_count == 1  # not every 10 minutes
    assert "backup failed" in bot.health.alert.await_args.args[0]

    manager.database_path = database.path
    assert await manager.run_once(tomorrow + dt.timedelta(minutes=20)) is not None
    assert "works again" in bot.health.alert.await_args.args[0]


def test_cli_create_list_and_restore_refuses_while_the_bot_runs(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    db = tmp_path / "redbot.sqlite3"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE t (x)")
    con.commit()
    con.close()
    assert backup._cli(["--database", str(db), "create", "--kind", "before-update", "--note", "to 0.21.0"]) == 0
    made = capsys.readouterr().out.strip()
    assert made.endswith("-to-0.21.0.zip") and os.path.exists(made)
    assert backup._cli(["--database", str(db), "list"]) == 0
    assert "before-update" in capsys.readouterr().out
    (tmp_path / "redbot-health.json").write_text("{}")  # just written: the bot is running
    assert backup._cli(["--database", str(db), "restore", made]) == 2
    assert backup._cli(["--database", str(db), "restore", made, "--force"]) == 0


async def test_daily_backup_goes_to_the_private_channel_without_the_key(database, tmp_path):
    """Dominik 2026-12-18: a broken disk must not take the backups along, so a copy goes to a Discord channel."""
    (tmp_path / "data" / "redbot-secret.key").write_bytes(b"secret")
    bot = bot_with(database, str(tmp_path / "b"))
    manager = BackupManager(bot)
    await manager.run_once(dt.datetime(2026, 12, 18, 5, tzinfo=BERLIN))
    bot.channel.send.assert_not_awaited()  # no channel picked yet

    await manager.set_offsite_channel(1, 555)
    await manager.run_once(dt.datetime(2026, 12, 19, 5, tzinfo=BERLIN))
    kwargs = bot.channel.send.await_args.kwargs
    assert kwargs["silent"] and kwargs["file"].filename.startswith("redbot-daily-")
    with zipfile.ZipFile(kwargs["file"].fp) as zf:
        assert "redbot.sqlite3" in zf.namelist() and "redbot-secret.key" not in zf.namelist()
    assert "restore-backup.ps1" in bot.channel.send.await_args.args[0]
    assert manager.last_offsite is not None

    bot.channel.send.side_effect = RuntimeError("Missing Permissions")
    await manager.run_once(dt.datetime(2026, 12, 20, 5, tzinfo=BERLIN))
    assert "Could not post the backup" in bot.health.alert.await_args.args[0]
    assert len(list_backups(str(tmp_path / "b"), "daily")) == 3  # still saved on the server


def _interaction(guild):
    i = MagicMock(guild=guild, guild_id=guild.id if guild else None)
    i.response.send_message = AsyncMock()
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    return i


async def test_backup_channel_command_only_takes_a_private_channel_on_a_single_server(database, tmp_path, monkeypatch):
    from redbot.cogs import backup as cog_module

    bot = bot_with(database, str(tmp_path / "b"))
    bot.backups = BackupManager(bot)
    everyone = object()
    guild = SimpleNamespace(id=1, default_role=everyone, me=object())
    bot.guilds = [guild]
    public = {"value": True}
    target = SimpleNamespace(id=555, mention="<#555>",
                             permissions_for=lambda who: SimpleNamespace(view_channel=public["value"]))
    monkeypatch.setattr(cog_module, "check_channel", AsyncMock(return_value=(target, None)))
    cog = cog_module.Backup(bot)

    i = _interaction(guild)
    await cog.set_channel(i, SimpleNamespace(id=555))
    assert "Everyone can see" in i.response.send_message.await_args.args[0]
    assert await bot.backups.offsite_channel() is None

    public["value"] = False
    bot.guilds = [guild, SimpleNamespace(id=2)]
    i = _interaction(guild)
    await cog.set_channel(i, SimpleNamespace(id=555))
    assert "2 servers" in i.response.send_message.await_args.args[0]

    bot.guilds = [guild]
    i = _interaction(guild)
    await cog.set_channel(i, SimpleNamespace(id=555))
    assert await bot.backups.offsite_channel() == (1, 555)
    assert "already there" in i.followup.send.await_args.args[0]
    bot.channel.send.assert_awaited_once()  # the first backup right away

    i = _interaction(guild)
    await cog.status(i)
    text = i.response.send_message.await_args.args[0]
    assert "Off the server: <#555>" in text and "Not copied" not in text

    i = _interaction(guild)
    await cog.set_channel(i, None)
    assert await bot.backups.offsite_channel() is None
    i = _interaction(guild)
    await cog.status(i)
    assert "Not copied off the server" in i.response.send_message.await_args.args[0]


async def test_admin_has_backup_commands(tmp_path):
    from redbot.bot import RedBot
    from redbot.config import Config

    b = RedBot(Config("x", str(tmp_path / "bot.sqlite3"), None, True, 3, 60))
    await b.db.connect()
    for ext in ("redbot.cogs.playing", "redbot.cogs.sessions", "redbot.cogs.backup", "redbot.cogs.admin"):
        await b.load_extension(ext)
    group = next(c for c in b.get_cog("Admin").redbot.commands if c.name == "backup")
    assert {c.name for c in group.commands} == {"channel", "now", "status"}
    await b.db.close()


def test_sizes_are_readable_for_small_databases():
    from redbot.backup import human_size

    assert human_size(800) == "800 bytes"
    assert human_size(45_000) == "43.9 KB"  # not "0.0 MB" (Dominik, 2026-12-18)
    assert human_size(3 * 1024 * 1024) == "3.0 MB"


async def test_backup_log_shows_size_and_rows(database, tmp_path, caplog):
    import logging

    with caplog.at_level(logging.INFO, logger="redbot.backup"):
        create_backup(database.path, str(tmp_path / "b"), "daily")
    line = next(r.getMessage() for r in caplog.records if "Backup written" in r.getMessage())
    assert " KB, " in line and "rows in" in line and "0 rows" not in line.split("(")[1][:12]
