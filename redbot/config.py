"""Settings loaded from environment variables (or a .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def read_env_text(path: Path) -> str:
    """Read a .env file whatever editor wrote it: UTF-8 with or without BOM, UTF-16 (PowerShell), ANSI."""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def parse_env(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip().lstrip("\ufeff")
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def find_env_file(directory: Path = Path(".")) -> Path | None:
    """The .env file, also when Windows Notepad saved it as ".env.txt"."""
    for name in (".env", ".env.txt"):
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None


def _load_dotenv(path: Path | None = None) -> Path | None:
    """Minimal .env loader so we don't need an extra dependency. Real environment variables win."""
    path = path if path is not None and path.is_file() else find_env_file()
    if path is None:
        return None
    for key, value in parse_env(read_env_text(path)).items():
        if not os.environ.get(key):
            os.environ[key] = value
    return path


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class MissingTokenError(SystemExit):
    def __init__(self, env_file: Path | None):
        where = f"Read settings from {env_file.resolve()}." if env_file else (
            f"No .env file found in {Path.cwd()} and DISCORD_TOKEN is not set in the environment.")
        super().__init__(
            "DISCORD_TOKEN is not set, so the bot can't log in.\n"
            f"  {where}\n"
            "  Fix: put a line DISCORD_TOKEN=<your bot token> into .env (copy .env.example if there is none).\n"
            "  Docker: the token is read when the container is CREATED. After editing .env, recreate the\n"
            "  container (Windows: run scripts\\windows\\docker-deploy.ps1 again; Linux: docker compose up -d)."
        )


@dataclass(frozen=True)
class Config:
    token: str
    database_path: str
    # Optional: register slash commands instantly in one guild (handy while testing).
    dev_guild_id: int | None
    # Read "Playing ..." from Discord status automatically (needs the Presence intent).
    auto_detect: bool
    # How long a manual /playing entry stays on the board if not refreshed.
    default_days: int
    # Seconds between board refreshes (edits are batched to stay within rate limits).
    refresh_seconds: int
    # Time zone for planned sessions and the activity recap (what members type is read in this zone).
    timezone: str = "Europe/Berlin"
    # How many minutes before a planned session the reminder goes out.
    session_reminder_minutes: int = 15
    # Health alerts (see redbot/health.py). Webhook of an admin channel; who to ping there, e.g. <@123> or <@&456>.
    alert_webhook_url: str | None = None
    alert_mention: str = ""
    # Optional dead man's switch (e.g. healthchecks.io): called every minute while the bot is healthy.
    heartbeat_url: str | None = None
    # Heartbeat file for Docker's health check. Default: redbot-health.json next to the database.
    health_file: str | None = None
    # Game server status checks (/redbot servers): seconds between checks.
    server_check_seconds: int = 60
    # Key that encrypts game server passwords in the database. Empty: a key file next to the database is used.
    server_secret_key: str | None = None
    # Private bot replies ("Only you can see this") are deleted after this many minutes (0 = never, max 14).
    # Admins can change it per server with /redbot private-replies.
    private_reply_minutes: int = 5
    # Daily database backups (redbot/backup.py). Folder (default: "backups" next to the database), how many daily
    # backups to keep (0 = no backups), the local hour after which the day's backup is made, and an optional
    # Discord webhook that gets a copy (off the server, without the password key).
    backup_dir: str | None = None
    backup_keep_days: int = 14
    backup_hour: int = 4
    backup_webhook_url: str | None = None

    @classmethod
    def from_env(cls) -> "Config":
        env_file = _load_dotenv()
        token = os.environ.get("DISCORD_TOKEN", "").strip()
        if not token or token == "your-new-token":
            raise MissingTokenError(env_file)
        guild = os.environ.get("DEV_GUILD_ID", "").strip()
        return cls(
            token=token,
            database_path=os.environ.get("DATABASE_PATH", "redbot.sqlite3"),
            dev_guild_id=int(guild) if guild else None,
            auto_detect=_bool(os.environ.get("AUTO_DETECT_GAMES"), True),
            default_days=int(os.environ.get("DEFAULT_PLAYING_DAYS", "1")),
            refresh_seconds=int(os.environ.get("BOARD_REFRESH_SECONDS", "60")),
            timezone=os.environ.get("TIMEZONE", "").strip() or "Europe/Berlin",
            session_reminder_minutes=int(os.environ.get("SESSION_REMINDER_MINUTES", "") or "15"),
            alert_webhook_url=os.environ.get("ALERT_WEBHOOK_URL", "").strip() or None,
            alert_mention=os.environ.get("ALERT_MENTION", "").strip(),
            heartbeat_url=os.environ.get("HEARTBEAT_URL", "").strip() or None,
            health_file=os.environ.get("HEALTH_FILE", "").strip() or None,
            server_check_seconds=max(30, int(os.environ.get("SERVER_CHECK_SECONDS", "") or "60")),
            server_secret_key=os.environ.get("SERVER_SECRET_KEY", "").strip() or None,
            private_reply_minutes=max(0, min(14, int(os.environ.get("PRIVATE_REPLY_DELETE_MINUTES", "") or "5"))),
            backup_dir=os.environ.get("BACKUP_DIR", "").strip() or None,
            backup_keep_days=max(0, int(os.environ.get("BACKUP_KEEP_DAYS", "") or "14")),
            backup_hour=max(0, min(23, int(os.environ.get("BACKUP_HOUR", "") or "4"))),
            backup_webhook_url=os.environ.get("BACKUP_WEBHOOK_URL", "").strip() or None,
        )
