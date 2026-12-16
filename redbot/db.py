"""SQLite storage for play sessions, game icons, board messages, planned sessions and play-time stats."""

from __future__ import annotations

import time
from dataclasses import dataclass

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id          INTEGER PRIMARY KEY,
    board_channel_id  INTEGER
);

-- One row per member: what they are playing right now.
-- source = 'manual' (via /playing) or 'auto' (read from their Discord activity).
-- A manual entry always wins over an automatic one.
CREATE TABLE IF NOT EXISTS sessions (
    guild_id    INTEGER NOT NULL,
    user_id     INTEGER NOT NULL,
    game_key    TEXT    NOT NULL,
    game_name   TEXT    NOT NULL,
    note        TEXT,
    lfg         INTEGER NOT NULL DEFAULT 0,
    source      TEXT    NOT NULL,
    started_at  REAL    NOT NULL,
    expires_at  REAL,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS games (
    game_key     TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    icon_url     TEXT,
    store_url    TEXT,
    icon_locked  INTEGER NOT NULL DEFAULT 0,  -- set by an admin, never overwritten by lookups
    looked_up_at REAL
);

-- Members who don't want their Discord activity shown automatically.
CREATE TABLE IF NOT EXISTS auto_opt_out (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

-- "Leave" on a card of an automatically detected game hides it until the member plays something else.
CREATE TABLE IF NOT EXISTS auto_dismissed (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    game_key TEXT    NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

-- Games admins don't want detected automatically (launchers like CurseForge, etc.).
CREATE TABLE IF NOT EXISTS ignored_games (
    guild_id     INTEGER NOT NULL,
    game_key     TEXT    NOT NULL,
    display_name TEXT    NOT NULL,
    PRIMARY KEY (guild_id, game_key)
);

-- Sessions members plan ahead with /session ("WoW Friday 20:00").
CREATE TABLE IF NOT EXISTS planned_sessions (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id          INTEGER NOT NULL,
    organizer_id      INTEGER NOT NULL,
    game_key          TEXT    NOT NULL,
    game_name         TEXT    NOT NULL,
    note              TEXT,
    starts_at         REAL    NOT NULL,
    ends_at           REAL    NOT NULL,
    slots             INTEGER,              -- max. players, NULL = no limit
    status            TEXT    NOT NULL DEFAULT 'planned',  -- planned | cancelled
    reminded          INTEGER NOT NULL DEFAULT 0,
    reminder_channel_id INTEGER,
    reminder_message_id INTEGER,
    event_id          INTEGER,              -- mirrored Discord scheduled event, if any
    created_at        REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS planned_sessions_guild ON planned_sessions (guild_id, starts_at);

CREATE TABLE IF NOT EXISTS planned_signups (
    session_id INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    status     TEXT    NOT NULL,             -- going | maybe
    signed_at  REAL    NOT NULL,
    PRIMARY KEY (session_id, user_id)
);

-- Finished play time, for /stats. Current entries in `sessions` are added on the fly.
CREATE TABLE IF NOT EXISTS play_log (
    guild_id   INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    game_key   TEXT    NOT NULL,
    game_name  TEXT    NOT NULL,
    source     TEXT    NOT NULL,
    started_at REAL    NOT NULL,
    ended_at   REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS play_log_guild_time ON play_log (guild_id, ended_at);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS board_messages (
    guild_id     INTEGER NOT NULL,
    game_key     TEXT    NOT NULL,
    message_id   INTEGER NOT NULL,
    content_hash TEXT,
    PRIMARY KEY (guild_id, game_key)
);
"""


# Settings added after 0.2.0 (columns of guild_settings).
GUILD_SETTING_COLUMNS = {
    "sessions_channel_id": "INTEGER",
    "calendar_message_id": "INTEGER",
    "calendar_hash": "TEXT",
    "stats_channel_id": "INTEGER",
    "stats_last_week": "TEXT",
}

# Play time: entries shorter than this are noise (game restarts), longer ones are capped (game left open overnight).
MIN_PLAY_SECONDS = 60
MAX_PLAY_SECONDS = 12 * 3600


@dataclass
class PlannedSession:
    id: int
    guild_id: int
    organizer_id: int
    game_key: str
    game_name: str
    note: str | None
    starts_at: float
    ends_at: float
    slots: int | None
    status: str
    reminded: bool
    reminder_channel_id: int | None
    reminder_message_id: int | None
    event_id: int | None
    created_at: float


@dataclass
class PlayEntry:
    user_id: int
    game_key: str
    game_name: str
    started_at: float
    ended_at: float


@dataclass
class Session:
    guild_id: int
    user_id: int
    game_key: str
    game_name: str
    note: str | None
    lfg: bool
    source: str
    started_at: float
    expires_at: float | None


@dataclass
class Game:
    game_key: str
    display_name: str
    icon_url: str | None
    store_url: str | None
    icon_locked: bool
    looked_up_at: float | None
    banner_url: str | None = None


class Database:
    def __init__(self, path: str):
        self.path = path
        self.conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self.conn = await aiosqlite.connect(self.path)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.executescript(SCHEMA)
        await self._migrate()
        await self.conn.commit()

    async def _migrate(self) -> None:
        async with self.conn.execute("PRAGMA table_info(games)") as cur:
            columns = {r[1] for r in await cur.fetchall()}
        if "banner_url" not in columns:
            # 0.2.0: wide banner artwork. Mark every game for a fresh lookup so they get one.
            await self.conn.execute("ALTER TABLE games ADD COLUMN banner_url TEXT")
            await self.conn.execute("UPDATE games SET looked_up_at = 0")
        async with self.conn.execute("PRAGMA table_info(guild_settings)") as cur:
            settings_columns = {r[1] for r in await cur.fetchall()}
        for column, kind in GUILD_SETTING_COLUMNS.items():
            if column not in settings_columns:
                await self.conn.execute(f"ALTER TABLE guild_settings ADD COLUMN {column} {kind}")

    async def close(self) -> None:
        if self.conn:
            await self.conn.close()

    # ---- guild settings -------------------------------------------------
    async def set_board_channel(self, guild_id: int, channel_id: int | None) -> None:
        await self.conn.execute(
            "INSERT INTO guild_settings (guild_id, board_channel_id) VALUES (?, ?) "
            "ON CONFLICT(guild_id) DO UPDATE SET board_channel_id = excluded.board_channel_id",
            (guild_id, channel_id),
        )
        await self.conn.commit()

    async def get_board_channel(self, guild_id: int) -> int | None:
        async with self.conn.execute(
            "SELECT board_channel_id FROM guild_settings WHERE guild_id = ?", (guild_id,)
        ) as cur:
            row = await cur.fetchone()
        return row["board_channel_id"] if row else None

    async def board_guilds(self) -> list[tuple[int, int]]:
        async with self.conn.execute(
            "SELECT guild_id, board_channel_id FROM guild_settings WHERE board_channel_id IS NOT NULL"
        ) as cur:
            return [(r[0], r[1]) for r in await cur.fetchall()]

    # ---- sessions -------------------------------------------------------
    async def get_session(self, guild_id: int, user_id: int) -> Session | None:
        async with self.conn.execute(
            "SELECT * FROM sessions WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        ) as cur:
            row = await cur.fetchone()
        return _session(row) if row else None

    async def upsert_session(self, s: Session) -> None:
        old = await self.get_session(s.guild_id, s.user_id)
        if old and (old.game_key != s.game_key or old.started_at != s.started_at):
            await self._log_play(old, time.time())
        await self.conn.execute(
            "INSERT INTO sessions (guild_id, user_id, game_key, game_name, note, lfg, source, started_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, user_id) DO UPDATE SET game_key = excluded.game_key, "
            "game_name = excluded.game_name, note = excluded.note, lfg = excluded.lfg, "
            "source = excluded.source, started_at = excluded.started_at, expires_at = excluded.expires_at",
            (s.guild_id, s.user_id, s.game_key, s.game_name, s.note, int(s.lfg), s.source, s.started_at, s.expires_at),
        )
        await self.conn.commit()

    async def delete_session(self, guild_id: int, user_id: int, source: str | None = None) -> bool:
        old = await self.get_session(guild_id, user_id)
        if old is None or (source and old.source != source):
            return False
        await self._log_play(old, time.time())
        cur = await self.conn.execute(
            "DELETE FROM sessions WHERE guild_id = ? AND user_id = ? AND source = ?", (guild_id, user_id, old.source))
        await self.conn.commit()
        return cur.rowcount > 0

    async def delete_auto_sessions_except(self, guild_id: int, keep_user_ids: set[int],
                                          ended_at: float | None = None) -> int:
        """Remove automatic entries of members who are no longer playing (used after a restart).

        ended_at: when they stopped, for the play-time stats. After a restart that's when the bot went offline,
        not now, otherwise the downtime would count as play time."""
        async with self.conn.execute(
            "SELECT * FROM sessions WHERE guild_id = ? AND source = 'auto'", (guild_id,)
        ) as cur:
            stale_rows = [_session(r) for r in await cur.fetchall() if r["user_id"] not in keep_user_ids]
        stale = [s.user_id for s in stale_rows]
        end = ended_at or time.time()
        for s in stale_rows:
            await self._log_play(s, max(end, s.started_at))
        for uid in stale:
            await self.conn.execute(
                "DELETE FROM sessions WHERE guild_id = ? AND user_id = ? AND source = 'auto'", (guild_id, uid)
            )
        await self.conn.commit()
        return len(stale)

    async def expire_sessions(self, now: float | None = None) -> set[int]:
        """Delete expired entries; returns the guild ids that changed."""
        now = now or time.time()
        async with self.conn.execute(
            "SELECT DISTINCT guild_id FROM sessions WHERE expires_at IS NOT NULL AND expires_at <= ?", (now,)
        ) as cur:
            guilds = {r[0] for r in await cur.fetchall()}
        if guilds:
            async with self.conn.execute(
                "SELECT * FROM sessions WHERE expires_at IS NOT NULL AND expires_at <= ?", (now,)
            ) as cur:
                for row in await cur.fetchall():
                    s = _session(row)
                    await self._log_play(s, s.expires_at)
            await self.conn.execute("DELETE FROM sessions WHERE expires_at IS NOT NULL AND expires_at <= ?", (now,))
            await self.conn.commit()
        return guilds

    async def guild_sessions(self, guild_id: int) -> list[Session]:
        async with self.conn.execute(
            "SELECT * FROM sessions WHERE guild_id = ? ORDER BY started_at", (guild_id,)
        ) as cur:
            return [_session(r) for r in await cur.fetchall()]

    async def active_game_names(self) -> list[str]:
        async with self.conn.execute("SELECT DISTINCT game_name FROM sessions") as cur:
            return [r[0] for r in await cur.fetchall()]

    async def known_game_names(self, guild_id: int, prefix: str, limit: int = 25) -> list[str]:
        """Names for autocomplete: games played in this guild plus every game we know an icon for."""
        like = f"%{prefix}%"
        async with self.conn.execute(
            "SELECT display_name FROM games WHERE display_name LIKE ? "
            "UNION SELECT game_name FROM sessions WHERE guild_id = ? AND game_name LIKE ? "
            "ORDER BY 1 LIMIT ?",
            (like, guild_id, like, limit),
        ) as cur:
            return [r[0] for r in await cur.fetchall()]

    # ---- auto-detect opt-out -------------------------------------------
    async def set_auto_opt_out(self, guild_id: int, user_id: int, opted_out: bool) -> None:
        if opted_out:
            await self.conn.execute(
                "INSERT OR IGNORE INTO auto_opt_out (guild_id, user_id) VALUES (?, ?)", (guild_id, user_id)
            )
        else:
            await self.conn.execute(
                "DELETE FROM auto_opt_out WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
            )
        await self.conn.commit()

    async def is_auto_opted_out(self, guild_id: int, user_id: int) -> bool:
        async with self.conn.execute(
            "SELECT 1 FROM auto_opt_out WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        ) as cur:
            return await cur.fetchone() is not None

    # ---- "leave" for detected games ------------------------------------
    async def set_dismissed(self, guild_id: int, user_id: int, game_key: str | None) -> None:
        if game_key:
            await self.conn.execute(
                "INSERT INTO auto_dismissed (guild_id, user_id, game_key) VALUES (?, ?, ?) "
                "ON CONFLICT(guild_id, user_id) DO UPDATE SET game_key = excluded.game_key",
                (guild_id, user_id, game_key))
        else:
            await self.conn.execute("DELETE FROM auto_dismissed WHERE guild_id = ? AND user_id = ?",
                                    (guild_id, user_id))
        await self.conn.commit()

    async def get_dismissed(self, guild_id: int, user_id: int) -> str | None:
        async with self.conn.execute(
            "SELECT game_key FROM auto_dismissed WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        ) as cur:
            row = await cur.fetchone()
        return row[0] if row else None

    # ---- ignore list ----------------------------------------------------
    async def set_ignored(self, guild_id: int, game_key: str, display_name: str, ignored: bool) -> bool:
        if ignored:
            cur = await self.conn.execute(
                "INSERT OR IGNORE INTO ignored_games (guild_id, game_key, display_name) VALUES (?, ?, ?)",
                (guild_id, game_key, display_name))
            # Drop current automatic entries for it right away (and don't count them as play time).
            await self.conn.execute(
                "DELETE FROM sessions WHERE guild_id = ? AND game_key = ? AND source = 'auto'", (guild_id, game_key))
        else:
            cur = await self.conn.execute(
                "DELETE FROM ignored_games WHERE guild_id = ? AND game_key = ?", (guild_id, game_key))
        await self.conn.commit()
        return cur.rowcount > 0

    async def is_ignored(self, guild_id: int, game_key: str) -> bool:
        async with self.conn.execute(
            "SELECT 1 FROM ignored_games WHERE guild_id = ? AND game_key = ?", (guild_id, game_key)
        ) as cur:
            return await cur.fetchone() is not None

    async def ignored_games(self, guild_id: int) -> list[tuple[str, str]]:
        async with self.conn.execute(
            "SELECT game_key, display_name FROM ignored_games WHERE guild_id = ? ORDER BY display_name", (guild_id,)
        ) as cur:
            return [(r[0], r[1]) for r in await cur.fetchall()]

    # ---- games ----------------------------------------------------------
    async def get_game(self, key: str) -> Game | None:
        async with self.conn.execute("SELECT * FROM games WHERE game_key = ?", (key,)) as cur:
            row = await cur.fetchone()
        if not row:
            return None
        return Game(
            game_key=row["game_key"], display_name=row["display_name"], icon_url=row["icon_url"],
            store_url=row["store_url"], icon_locked=bool(row["icon_locked"]), looked_up_at=row["looked_up_at"],
            banner_url=row["banner_url"],
        )

    async def get_game_by_key_prefix(self, key: str) -> Game | None:
        """Button IDs carry at most 80 characters of the game key."""
        game = await self.get_game(key)
        if game or len(key) < 80:
            return game
        async with self.conn.execute(
            "SELECT game_key FROM games WHERE substr(game_key, 1, ?) = ? LIMIT 1", (len(key), key)
        ) as cur:
            row = await cur.fetchone()
        return await self.get_game(row[0]) if row else None

    async def save_game(self, g: Game) -> None:
        await self.conn.execute(
            "INSERT INTO games (game_key, display_name, icon_url, store_url, icon_locked, looked_up_at, banner_url) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(game_key) DO UPDATE SET display_name = excluded.display_name, "
            "icon_url = excluded.icon_url, store_url = excluded.store_url, icon_locked = excluded.icon_locked, "
            "looked_up_at = excluded.looked_up_at, banner_url = excluded.banner_url",
            (g.game_key, g.display_name, g.icon_url, g.store_url, int(g.icon_locked), g.looked_up_at, g.banner_url),
        )
        await self.conn.commit()

    # ---- board messages -------------------------------------------------
    async def board_messages(self, guild_id: int) -> dict[str, tuple[int, str | None]]:
        async with self.conn.execute(
            "SELECT game_key, message_id, content_hash FROM board_messages WHERE guild_id = ?", (guild_id,)
        ) as cur:
            return {r[0]: (r[1], r[2]) for r in await cur.fetchall()}

    async def set_board_message(self, guild_id: int, key: str, message_id: int, content_hash: str) -> None:
        await self.conn.execute(
            "INSERT INTO board_messages (guild_id, game_key, message_id, content_hash) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(guild_id, game_key) DO UPDATE SET message_id = excluded.message_id, "
            "content_hash = excluded.content_hash",
            (guild_id, key, message_id, content_hash),
        )
        await self.conn.commit()

    async def delete_board_message(self, guild_id: int, key: str) -> None:
        await self.conn.execute("DELETE FROM board_messages WHERE guild_id = ? AND game_key = ?", (guild_id, key))
        await self.conn.commit()

    async def clear_board_messages(self, guild_id: int) -> None:
        await self.conn.execute("DELETE FROM board_messages WHERE guild_id = ?", (guild_id,))
        await self.conn.commit()

    # ---- play-time log (for /stats) ------------------------------------
    async def _log_play(self, s: Session, ended_at: float) -> None:
        """Record a finished stretch of play. Doesn't commit: the caller's write does."""
        duration = min(ended_at - s.started_at, MAX_PLAY_SECONDS)
        if duration < MIN_PLAY_SECONDS:
            return
        await self.conn.execute(
            "INSERT INTO play_log (guild_id, user_id, game_key, game_name, source, started_at, ended_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (s.guild_id, s.user_id, s.game_key, s.game_name, s.source, s.started_at, s.started_at + duration))

    async def play_entries(self, guild_id: int, since: float, until: float) -> list[PlayEntry]:
        """Everything played in [since, until), including what people are playing right now."""
        now = time.time()
        async with self.conn.execute(
            "SELECT user_id, game_key, game_name, started_at, ended_at FROM play_log "
            "WHERE guild_id = ? AND ended_at > ? AND started_at < ?", (guild_id, since, until)
        ) as cur:
            entries = [PlayEntry(r[0], r[1], r[2], r[3], r[4]) for r in await cur.fetchall()]
        async with self.conn.execute(
            "SELECT user_id, game_key, game_name, started_at FROM sessions WHERE guild_id = ? AND started_at < ?",
            (guild_id, until)
        ) as cur:
            for r in await cur.fetchall():
                end = min(now, r[3] + MAX_PLAY_SECONDS)
                if end > since and end - r[3] >= MIN_PLAY_SECONDS:
                    entries.append(PlayEntry(r[0], r[1], r[2], r[3], end))
        return entries

    # ---- small key/value store ------------------------------------------
    async def get_meta(self, key: str) -> str | None:
        async with self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)) as cur:
            row = await cur.fetchone()
        return row[0] if row else None

    async def set_meta(self, key: str, value: str) -> None:
        await self.conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value))
        await self.conn.commit()

    # ---- more guild settings ---------------------------------------------
    async def get_setting(self, guild_id: int, column: str):
        if column not in GUILD_SETTING_COLUMNS:
            raise ValueError(column)
        async with self.conn.execute(
            f"SELECT {column} FROM guild_settings WHERE guild_id = ?", (guild_id,)
        ) as cur:
            row = await cur.fetchone()
        return row[0] if row else None

    async def set_setting(self, guild_id: int, column: str, value) -> None:
        if column not in GUILD_SETTING_COLUMNS:
            raise ValueError(column)
        await self.conn.execute(
            f"INSERT INTO guild_settings (guild_id, {column}) VALUES (?, ?) "
            f"ON CONFLICT(guild_id) DO UPDATE SET {column} = excluded.{column}", (guild_id, value))
        await self.conn.commit()

    async def guilds_with(self, column: str) -> list[tuple[int, int]]:
        if column not in GUILD_SETTING_COLUMNS:
            raise ValueError(column)
        async with self.conn.execute(
            f"SELECT guild_id, {column} FROM guild_settings WHERE {column} IS NOT NULL"
        ) as cur:
            return [(r[0], r[1]) for r in await cur.fetchall()]

    # ---- planned sessions --------------------------------------------------
    async def create_planned(self, guild_id: int, organizer_id: int, game_key: str, game_name: str,
                             note: str | None, starts_at: float, ends_at: float, slots: int | None) -> PlannedSession:
        now = time.time()
        cur = await self.conn.execute(
            "INSERT INTO planned_sessions (guild_id, organizer_id, game_key, game_name, note, starts_at, ends_at, "
            "slots, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (guild_id, organizer_id, game_key, game_name, note, starts_at, ends_at, slots, now))
        session_id = cur.lastrowid
        await self.conn.execute(
            "INSERT INTO planned_signups (session_id, user_id, status, signed_at) VALUES (?, ?, 'going', ?)",
            (session_id, organizer_id, now))
        await self.conn.commit()
        return await self.get_planned(session_id)

    async def get_planned(self, session_id: int) -> PlannedSession | None:
        async with self.conn.execute("SELECT * FROM planned_sessions WHERE id = ?", (session_id,)) as cur:
            row = await cur.fetchone()
        return _planned(row) if row else None

    async def upcoming_planned(self, guild_id: int, now: float | None = None,
                               until: float | None = None) -> list[PlannedSession]:
        """Planned sessions that haven't ended yet (running ones included), soonest first."""
        now = now or time.time()
        sql = "SELECT * FROM planned_sessions WHERE guild_id = ? AND status = 'planned' AND ends_at > ?"
        params: tuple = (guild_id, now)
        if until is not None:
            sql += " AND starts_at < ?"
            params += (until,)
        async with self.conn.execute(sql + " ORDER BY starts_at, id", params) as cur:
            return [_planned(r) for r in await cur.fetchall()]

    async def planned_due_for_reminder(self, before: float) -> list[PlannedSession]:
        async with self.conn.execute(
            "SELECT * FROM planned_sessions WHERE status = 'planned' AND reminded = 0 AND starts_at <= ? "
            "AND ends_at > ?", (before, time.time())
        ) as cur:
            return [_planned(r) for r in await cur.fetchall()]

    async def planned_finished_with_reminder(self, now: float | None = None) -> list[PlannedSession]:
        """Sessions that are over (or cancelled) and still have a reminder message to tidy up."""
        now = now or time.time()
        async with self.conn.execute(
            "SELECT * FROM planned_sessions WHERE reminder_message_id IS NOT NULL "
            "AND (ends_at <= ? OR status = 'cancelled')", (now,)
        ) as cur:
            return [_planned(r) for r in await cur.fetchall()]

    async def update_planned(self, session_id: int, **fields) -> None:
        allowed = {"status", "reminded", "reminder_channel_id", "reminder_message_id", "event_id"}
        if not fields or set(fields) - allowed:
            raise ValueError(fields)
        sets = ", ".join(f"{k} = ?" for k in fields)
        await self.conn.execute(f"UPDATE planned_sessions SET {sets} WHERE id = ?", (*fields.values(), session_id))
        await self.conn.commit()

    async def set_signup(self, session_id: int, user_id: int, status: str | None) -> None:
        """status: 'going', 'maybe' or None (not coming)."""
        if status is None:
            await self.conn.execute("DELETE FROM planned_signups WHERE session_id = ? AND user_id = ?",
                                    (session_id, user_id))
        else:
            await self.conn.execute(
                "INSERT INTO planned_signups (session_id, user_id, status, signed_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(session_id, user_id) DO UPDATE SET status = excluded.status, "
                "signed_at = CASE WHEN planned_signups.status = excluded.status THEN planned_signups.signed_at "
                "ELSE excluded.signed_at END",
                (session_id, user_id, status, time.time()))
        await self.conn.commit()

    async def signups(self, session_id: int) -> dict[str, list[int]]:
        result: dict[str, list[int]] = {"going": [], "maybe": []}
        async with self.conn.execute(
            "SELECT user_id, status FROM planned_signups WHERE session_id = ? ORDER BY signed_at", (session_id,)
        ) as cur:
            for user_id, status in await cur.fetchall():
                result.setdefault(status, []).append(user_id)
        return result

    async def planned_for_user(self, guild_id: int, user_id: int) -> list[PlannedSession]:
        async with self.conn.execute(
            "SELECT p.* FROM planned_sessions p JOIN planned_signups s ON s.session_id = p.id "
            "WHERE p.guild_id = ? AND s.user_id = ? AND p.status = 'planned' AND p.ends_at > ? ORDER BY p.starts_at",
            (guild_id, user_id, time.time())
        ) as cur:
            return [_planned(r) for r in await cur.fetchall()]



def _planned(row) -> PlannedSession:
    return PlannedSession(
        id=row["id"], guild_id=row["guild_id"], organizer_id=row["organizer_id"], game_key=row["game_key"],
        game_name=row["game_name"], note=row["note"], starts_at=row["starts_at"], ends_at=row["ends_at"],
        slots=row["slots"], status=row["status"], reminded=bool(row["reminded"]),
        reminder_channel_id=row["reminder_channel_id"], reminder_message_id=row["reminder_message_id"],
        event_id=row["event_id"], created_at=row["created_at"],
    )


def _session(row) -> Session:
    return Session(
        guild_id=row["guild_id"], user_id=row["user_id"], game_key=row["game_key"], game_name=row["game_name"],
        note=row["note"], lfg=bool(row["lfg"]), source=row["source"], started_at=row["started_at"],
        expires_at=row["expires_at"],
    )
