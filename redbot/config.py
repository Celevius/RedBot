"""Settings loaded from environment variables (or a .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader so we don't need an extra dependency."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Config:
    token: str
    database_path: str
    # Optional: register slash commands instantly in one guild (handy while testing).
    dev_guild_id: int | None
    # Read "Playing ..." from Discord status automatically (needs the Presence intent).
    auto_detect: bool
    # How long a manual /playing entry stays on the board if not refreshed.
    default_hours: int
    # Seconds between board refreshes (edits are batched to stay within rate limits).
    refresh_seconds: int

    @classmethod
    def from_env(cls) -> "Config":
        _load_dotenv(Path(".env"))
        token = os.environ.get("DISCORD_TOKEN", "")
        if not token:
            raise SystemExit("DISCORD_TOKEN is not set. Copy .env.example to .env and fill it in.")
        guild = os.environ.get("DEV_GUILD_ID", "").strip()
        return cls(
            token=token,
            database_path=os.environ.get("DATABASE_PATH", "redbot.sqlite3"),
            dev_guild_id=int(guild) if guild else None,
            auto_detect=_bool(os.environ.get("AUTO_DETECT_GAMES"), True),
            default_hours=int(os.environ.get("DEFAULT_PLAYING_HOURS", "3")),
            refresh_seconds=int(os.environ.get("BOARD_REFRESH_SECONDS", "60")),
        )
