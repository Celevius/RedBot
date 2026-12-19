"""SQLite storage for play sessions, game icons, board messages, planned sessions and play-time stats."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass

import aiosqlite

SESSIONS_TABLE = """
-- What members are playing right now: one row per member and game, so a member can be on several cards.
-- source = 'manual' (via /playing) or 'auto' (read from their Discord activity, at most one per member).
-- A manual entry for a game replaces an automatic one for the same game.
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
    listed_until REAL,   -- unused since 0.20 (a detected game replaces the manual entry); kept for old databases
    reminded_for REAL,   -- the expires_at we already sent "Are you still playing it?" for
    PRIMARY KEY (guild_id, user_id, game_key)
);
"""

SCHEMA = SESSIONS_TABLE + """
CREATE TABLE IF NOT EXISTS guild_settings (
    guild_id          INTEGER PRIMARY KEY,
    board_channel_id  INTEGER
);

CREATE TABLE IF NOT EXISTS games (
    game_key     TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    icon_url     TEXT,
    store_url    TEXT,
    icon_locked  INTEGER NOT NULL DEFAULT 0,  -- set by an admin, never overwritten by lookups
    looked_up_at REAL,
    link_locked  INTEGER NOT NULL DEFAULT 0   -- store_url set by an admin, never overwritten by lookups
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
    remind            INTEGER NOT NULL DEFAULT 0,  -- organizer wants a DM reminder for everyone signed up
    reminded          INTEGER NOT NULL DEFAULT 0,
    reminder_channel_id INTEGER,
    reminder_message_id INTEGER,
    event_id          INTEGER,              -- mirrored Discord scheduled event, if any
    created_at        REAL    NOT NULL,
    source            TEXT,                 -- NULL = planned in RedBot, 'raidhelper' = imported (raidhelper.py)
    external_id       TEXT,                 -- the event's id in that source (Raid-Helper: its message id)
    external_url      TEXT                  -- where members sign up for an imported event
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

-- "Leave" on a card: hide the member's earlier plays of that game from the board (until they play it again).
CREATE TABLE IF NOT EXISTS board_hidden (
    guild_id  INTEGER NOT NULL,
    user_id   INTEGER NOT NULL,
    game_key  TEXT    NOT NULL,
    hidden_at REAL    NOT NULL,
    PRIMARY KEY (guild_id, user_id, game_key)
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

-- Game servers that members host (/redbot servers): status checks and login details.
-- password is encrypted (vault.py); access_role_id = who may see the login (NULL: only the owner and admins).
CREATE TABLE IF NOT EXISTS game_servers (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id       INTEGER NOT NULL,
    owner_id       INTEGER NOT NULL,
    game_key       TEXT    NOT NULL,
    game_name      TEXT    NOT NULL,
    check_address  TEXT    NOT NULL,
    check_port     INTEGER NOT NULL,
    check_kind     TEXT    NOT NULL DEFAULT 'auto',
    join_address   TEXT,
    password       BLOB,
    access_role_id INTEGER,
    allow_private  INTEGER NOT NULL DEFAULT 0,  -- set by an admin: may check "host" and LAN addresses
    last_online    INTEGER,                     -- last known status (1/0), kept across restarts
    status_since   REAL,                        -- since when it has that status
    players_seen_at REAL,                       -- last check that found players on it (count > 0)
    message_id     INTEGER,
    content_hash   TEXT,
    created_at     REAL    NOT NULL
);

-- Journal of planned events (admin /redbot events journal): who planned, signed up, switched, dropped out,
-- cancelled, and when. action: planned | going | maybe | out | cancelled | reminded. user_id NULL = the bot.
-- detail: e.g. "4" (reminder DMs sent). Started with v0.11; older events only have planned_signups.signed_at.
CREATE TABLE IF NOT EXISTS event_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL,
    user_id    INTEGER,
    action     TEXT    NOT NULL,
    detail     TEXT,
    at         REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS event_log_session ON event_log (session_id, at);

-- Per-member settings that follow the member across servers (/timezone).
CREATE TABLE IF NOT EXISTS user_settings (
    user_id  INTEGER PRIMARY KEY,
    timezone TEXT
);

-- Game wishlist: upcoming games members are waiting for (/redbot release-calendar channel).
-- milestones: JSON list of wishdates.Milestone (beta / early access / release / DLC dates, possibly vague).
-- platforms: JSON list of names; links: JSON list of [name, url].
CREATE TABLE IF NOT EXISTS wishlist (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id         INTEGER NOT NULL,
    game_key         TEXT    NOT NULL,
    game_name        TEXT    NOT NULL,
    milestones       TEXT    NOT NULL DEFAULT '[]',
    platforms        TEXT    NOT NULL DEFAULT '[]',
    links            TEXT    NOT NULL DEFAULT '[]',
    note             TEXT,
    added_by         INTEGER NOT NULL,
    created_at       REAL    NOT NULL,
    steam_checked_at REAL,
    edited_by        INTEGER,               -- who changed it last (everyone may edit)
    UNIQUE (guild_id, game_key)
);

-- Who will buy a wishlist game (status 'buy', part = which milestone, e.g. "Early access") or is 'interested'.
CREATE TABLE IF NOT EXISTS wishlist_interest (
    wish_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    status  TEXT    NOT NULL,
    part    TEXT,
    at      REAL    NOT NULL,
    PRIMARY KEY (wish_id, user_id)
);

-- Recap posts that delete themselves (/redbot recap ... keep_for). Kept here so a restart doesn't forget them.
CREATE TABLE IF NOT EXISTS recap_posts (
    guild_id   INTEGER NOT NULL,
    channel_id INTEGER NOT NULL,
    message_id INTEGER PRIMARY KEY,
    delete_at  REAL    NOT NULL
);

-- Blackboard (/redbot blackboard channel): "I'd like to play X, who's in?" notes. One channel message per note.
-- prices: JSON {country: {"final": "€14.99", "initial": "€29.99", "discount": 50} or {"free": true}}, from Steam.
CREATE TABLE IF NOT EXISTS blackboard_notes (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id          INTEGER NOT NULL,
    game_key          TEXT    NOT NULL,
    game_name         TEXT    NOT NULL,
    author_id         INTEGER NOT NULL,
    time_frame        TEXT,
    players           INTEGER NOT NULL,
    note              TEXT,
    created_at        REAL    NOT NULL,
    expires_at        REAL    NOT NULL,
    message_id        INTEGER,
    prices            TEXT,
    prices_checked_at REAL
);

-- Who pressed "I'm in" on a note (the author is in from the start).
CREATE TABLE IF NOT EXISTS blackboard_joins (
    note_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    at      REAL    NOT NULL,
    PRIMARY KEY (note_id, user_id)
);

-- 69 easter eggs (nice.py): which "Nice award" a member already got, so nobody gets the same one twice.
CREATE TABLE IF NOT EXISTS nice_awards (
    guild_id   INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    award_key  TEXT    NOT NULL,
    text       TEXT    NOT NULL,
    awarded_at REAL    NOT NULL,
    PRIMARY KEY (guild_id, user_id, award_key)
);

-- Prices of board games (prices.py): JSON {country: Steam price, "stores": other stores, "ids", "links"}.
CREATE TABLE IF NOT EXISTS steam_prices (
    game_key   TEXT PRIMARY KEY,
    prices     TEXT NOT NULL,
    checked_at REAL NOT NULL
);

-- Store links an admin set or hid per game (/redbot prices store-link). url '' = don't show that store.
CREATE TABLE IF NOT EXISTS store_links (
    game_key TEXT NOT NULL,
    shop     TEXT NOT NULL,
    url      TEXT NOT NULL,
    PRIMARY KEY (game_key, shop)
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
    "board_retention_days": "INTEGER",
    "servers_channel_id": "INTEGER",
    "server_host_role_id": "INTEGER",
    "servers_message_id": "INTEGER",
    "wishlist_channel_id": "INTEGER",
    "wishlist_message_id": "INTEGER",
    "wishlist_hash": "TEXT",
    "recap_config": "TEXT",       # JSON, see recap.RecapConfig
    "recap_last_slot": "REAL",    # posting time of the last recap (done or skipped)
    "blackboard_channel_id": "INTEGER",
    "blackboard_footer_id": "INTEGER",   # the "Pin a note" message, always the newest in the channel
    "easter_eggs": "INTEGER",            # 0 = the 69 easter eggs are off (nice.py); NULL = on
    "raidhelper_key": "BLOB",            # Raid-Helper server API key, encrypted (vault.py); NULL = no import
    "raidhelper_channel_id": "INTEGER",  # only import Raid-Helper events posted in this channel; NULL = all
    "raidhelper_game": "TEXT",           # game key for imported events' pictures; NULL = none
}

# How long a game stays on the board after a member last played it (per server: /redbot board retention).
DEFAULT_RETENTION_DAYS = 7
MAX_RETENTION_DAYS = 30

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
    remind: bool = False
    source: str | None = None        # None = planned in RedBot, "raidhelper" = imported
    external_id: str | None = None
    external_url: str | None = None

    @property
    def imported(self) -> bool:
        return self.source is not None


@dataclass
class PlayEntry:
    user_id: int
    game_key: str
    game_name: str
    started_at: float
    ended_at: float


@dataclass
class RecentPlay:
    user_id: int
    game_key: str
    game_name: str
    last_played: float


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
    # On a detected ('auto') entry: the member also added the game by hand until then. When Discord stops showing
    # the game, the entry turns back into that manual one instead of disappearing.
    listed_until: float | None = None
    # The end time we already asked "Are you still playing it?" about. Any new end time asks again.
    reminded_for: float | None = None


@dataclass
class GameServer:
    id: int
    guild_id: int
    owner_id: int
    game_key: str
    game_name: str
    check_address: str
    check_port: int
    check_kind: str
    join_address: str | None
    password: bytes | None  # encrypted, see vault.py
    access_role_id: int | None
    allow_private: bool
    message_id: int | None
    content_hash: str | None
    created_at: float
    last_online: bool | None = None   # last known status, kept across restarts
    status_since: float | None = None
    players_seen_at: float | None = None  # last check that found players on it


GAME_SERVER_FIELDS = {"owner_id", "game_key", "game_name", "check_address", "check_port", "check_kind",
                      "join_address", "password", "access_role_id", "allow_private", "message_id", "content_hash",
                      "last_online", "status_since", "players_seen_at"}


@dataclass
class Game:
    game_key: str
    display_name: str
    icon_url: str | None
    store_url: str | None
    icon_locked: bool
    looked_up_at: float | None
    banner_url: str | None = None
    link_locked: bool = False  # store_url was set by an admin (/redbot board game-link)

    @property
    def wide_picture(self) -> str | None:
        """The picture shown big (cards, events, recap): a picture an admin set (/redbot board game-icon) always wins,
        then the automatic wide artwork. None means: show `icon_url` small, if there is one."""
        if self.icon_locked and self.icon_url:
            return self.icon_url
        return self.banner_url


@dataclass
class WishGame:
    id: int
    guild_id: int
    game_key: str
    game_name: str
    milestones: list  # of wishdates.Milestone
    platforms: list[str]
    links: list[tuple[str, str]]
    note: str | None
    added_by: int
    created_at: float
    steam_checked_at: float | None
    edited_by: int | None = None


@dataclass
class BlackboardNote:
    id: int
    guild_id: int
    game_key: str
    game_name: str
    author_id: int
    time_frame: str | None
    players: int
    note: str | None
    created_at: float
    expires_at: float
    message_id: int | None
    prices: dict
    prices_checked_at: float | None


@dataclass
class WishInterest:
    user_id: int
    status: str        # buy | interested
    part: str | None   # what they'll buy, e.g. "Early access"
    at: float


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
        async with self.conn.execute("PRAGMA table_info(sessions)") as cur:
            key_columns = {r[1] for r in await cur.fetchall() if r[5]}
        if "game_key" not in key_columns:
            # Before the 7-day board: one row per member. Now one per member *and game*. SQLite can't change a primary key, so copy the table.
            await self.conn.executescript(
                "ALTER TABLE sessions RENAME TO sessions_old;" + SESSIONS_TABLE +
                "INSERT INTO sessions SELECT guild_id, user_id, game_key, game_name, note, lfg, source, started_at, "
                "expires_at, NULL, NULL FROM sessions_old; DROP TABLE sessions_old;")
        async with self.conn.execute("PRAGMA table_info(sessions)") as cur:
            session_columns = {r[1] for r in await cur.fetchall()}
        for column in ("listed_until", "reminded_for"):  # 0.16, 0.17
            if column not in session_columns:
                await self.conn.execute(f"ALTER TABLE sessions ADD COLUMN {column} REAL")
        async with self.conn.execute("PRAGMA table_info(games)") as cur:
            columns = {r[1] for r in await cur.fetchall()}
        if "banner_url" not in columns:
            # 0.2.0: wide banner artwork. Mark every game for a fresh lookup so they get one.
            await self.conn.execute("ALTER TABLE games ADD COLUMN banner_url TEXT")
            await self.conn.execute("UPDATE games SET looked_up_at = 0")
        if "link_locked" not in columns:  # 0.19: admins can set the store link
            await self.conn.execute("ALTER TABLE games ADD COLUMN link_locked INTEGER NOT NULL DEFAULT 0")
        async with self.conn.execute("PRAGMA table_info(guild_settings)") as cur:
            settings_columns = {r[1] for r in await cur.fetchall()}
        async with self.conn.execute("PRAGMA table_info(game_servers)") as cur:
            server_columns = {r[1] for r in await cur.fetchall()}
        if "allow_private" not in server_columns:
            # 0.9.3: members may only check public addresses. Servers from 0.9.0-0.9.2 were set up by the admins
            # (most on the bot's own machine), so they keep working.
            await self.conn.execute("ALTER TABLE game_servers ADD COLUMN allow_private INTEGER NOT NULL DEFAULT 0")
            await self.conn.execute("UPDATE game_servers SET allow_private = 1")
        for column, kind in (("last_online", "INTEGER"), ("status_since", "REAL"),
                             ("players_seen_at", "REAL")):  # 0.14.0
            if column not in server_columns:
                await self.conn.execute(f"ALTER TABLE game_servers ADD COLUMN {column} {kind}")
        for column, kind in GUILD_SETTING_COLUMNS.items():
            if column not in settings_columns:
                await self.conn.execute(f"ALTER TABLE guild_settings ADD COLUMN {column} {kind}")
        async with self.conn.execute("PRAGMA table_info(planned_sessions)") as cur:
            planned_columns = {r[1] for r in await cur.fetchall()}
        async with self.conn.execute("PRAGMA table_info(wishlist)") as cur:
            wishlist_columns = {r[1] for r in await cur.fetchall()}
        if "edited_by" not in wishlist_columns:
            # 0.13.1: everyone may edit a wishlist game; the card shows who changed it last.
            await self.conn.execute("ALTER TABLE wishlist ADD COLUMN edited_by INTEGER")
        if "remind" not in planned_columns:
            # 0.9: reminders are opt-in per session (by DM). Older sessions get none.
            await self.conn.execute("ALTER TABLE planned_sessions ADD COLUMN remind INTEGER NOT NULL DEFAULT 0")
        for column in ("source", "external_id", "external_url"):  # Raid-Helper import
            if column not in planned_columns:
                await self.conn.execute(f"ALTER TABLE planned_sessions ADD COLUMN {column} TEXT")
        await self.conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS planned_sessions_external "
                                "ON planned_sessions (guild_id, source, external_id) WHERE source IS NOT NULL")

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
    async def get_session(self, guild_id: int, user_id: int, game_key: str) -> Session | None:
        async with self.conn.execute(
            "SELECT * FROM sessions WHERE guild_id = ? AND user_id = ? AND game_key = ?", (guild_id, user_id, game_key)
        ) as cur:
            row = await cur.fetchone()
        return _session(row) if row else None

    async def user_sessions(self, guild_id: int, user_id: int, source: str | None = None) -> list[Session]:
        sql, params = "SELECT * FROM sessions WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        if source:
            sql, params = sql + " AND source = ?", params + (source,)
        async with self.conn.execute(sql + " ORDER BY started_at", params) as cur:
            return [_session(r) for r in await cur.fetchall()]

    async def upsert_session(self, s: Session) -> None:
        """Add or update the member's entry for this game. Their other games stay, except that a member has at
        most one automatic entry (Discord shows one game at a time), so a new detected game ends the old one."""
        now = time.time()
        old = await self.get_session(s.guild_id, s.user_id, s.game_key)
        if old and old.started_at != s.started_at:
            await self._log_play(old, now)
        if s.source == "auto":
            for other in await self.user_sessions(s.guild_id, s.user_id, source="auto"):
                if other.game_key != s.game_key:
                    await self._end_auto(other, now)
        await self.conn.execute(
            "INSERT INTO sessions (guild_id, user_id, game_key, game_name, note, lfg, source, started_at, expires_at, "
            "listed_until, reminded_for) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(guild_id, user_id, game_key) DO UPDATE SET "
            "game_name = excluded.game_name, note = excluded.note, lfg = excluded.lfg, "
            "source = excluded.source, started_at = excluded.started_at, expires_at = excluded.expires_at, "
            "listed_until = excluded.listed_until, reminded_for = excluded.reminded_for",
            (s.guild_id, s.user_id, s.game_key, s.game_name, s.note, int(s.lfg), s.source, s.started_at, s.expires_at,
             s.listed_until, s.reminded_for),
        )
        await self.conn.commit()

    async def delete_session(self, guild_id: int, user_id: int, source: str | None = None,
                             game_key: str | None = None) -> bool:
        """End the member's entries (all of them, or only one source or game). True if something was removed.

        source="auto" means Discord no longer shows the game: a game the member also added by hand then stays on the
        board as that manual entry. Without a source the entries are removed completely."""
        removed = [s for s in await self.user_sessions(guild_id, user_id, source)
                   if game_key is None or s.game_key == game_key]
        now = time.time()
        for old in removed:
            if source == "auto":
                await self._end_auto(old, now)
                continue
            await self._log_play(old, now)
            await self.conn.execute("DELETE FROM sessions WHERE guild_id = ? AND user_id = ? AND game_key = ?",
                                    (guild_id, user_id, old.game_key))
        await self.conn.commit()
        return bool(removed)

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
            await self._end_auto(s, max(end, s.started_at))
        await self.conn.commit()
        return len(stale)

    async def expire_sessions(self, now: float | None = None) -> set[int]:
        """Delete expired entries (manual ones; nobody answered "Are you still playing it?" with yes). Returns the
        guild ids that changed. Manual entries don't show under "Played recently" afterwards (see recent_plays)."""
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

    async def sessions_to_remind(self, now: float, lead) -> list[Session]:
        """Manual entries that end soon and weren't asked about yet. `lead(duration)` says how long before the end."""
        async with self.conn.execute(
            "SELECT * FROM sessions WHERE source = 'manual' AND expires_at IS NOT NULL AND expires_at > ? "
            "AND (reminded_for IS NULL OR reminded_for != expires_at)", (now,)
        ) as cur:
            rows = [_session(r) for r in await cur.fetchall()]
        return [s for s in rows if s.expires_at - lead(s.expires_at - s.started_at) <= now]

    async def set_reminded(self, s: Session) -> None:
        await self.conn.execute(
            "UPDATE sessions SET reminded_for = ? WHERE guild_id = ? AND user_id = ? AND game_key = ?",
            (s.expires_at, s.guild_id, s.user_id, s.game_key))
        await self.conn.commit()

    async def renew_session(self, s: Session, now: float | None = None) -> float:
        """"Yes, still playing": start the manual entry's time again (same length as before). Returns the new end."""
        now = now or time.time()
        end = now + max((s.expires_at or now) - s.started_at, 86400)
        await self.conn.execute(
            "UPDATE sessions SET started_at = ?, expires_at = ?, reminded_for = NULL "
            "WHERE guild_id = ? AND user_id = ? AND game_key = ?", (now, end, s.guild_id, s.user_id, s.game_key))
        await self.conn.commit()
        return end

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

    # ---- recently played (the board keeps games for a few days) --------
    async def retention_days(self, guild_id: int) -> int:
        days = await self.get_setting(guild_id, "board_retention_days")
        return DEFAULT_RETENTION_DAYS if days is None else int(days)

    async def recent_plays(self, guild_id: int, since: float) -> list[RecentPlay]:
        """Who played what since `since` (and isn't playing it right now), newest first.

        Comes from the play-time log, so it includes everything from before this feature too. Only detected play
        counts: a manual entry is on the board while it lasts and is gone when it ends (or the member answers "No"
        to "Are you still playing it?"). Leaves out games the member removed with "Leave", ignored games and members
        who turned auto-detect off."""
        async with self.conn.execute(
            "SELECT p.user_id, p.game_key, p.game_name, MAX(p.ended_at) AS last FROM play_log p "
            "WHERE p.guild_id = ? AND p.ended_at > ? AND p.source = 'auto' "
            "AND NOT EXISTS (SELECT 1 FROM ignored_games i WHERE i.guild_id = p.guild_id AND i.game_key = p.game_key) "
            "AND NOT EXISTS (SELECT 1 FROM auto_opt_out o WHERE o.guild_id = p.guild_id AND o.user_id = p.user_id) "
            "AND NOT EXISTS (SELECT 1 FROM board_hidden h WHERE h.guild_id = p.guild_id AND h.user_id = p.user_id "
            "AND h.game_key = p.game_key AND h.hidden_at >= p.ended_at) "
            "AND NOT EXISTS (SELECT 1 FROM sessions s WHERE s.guild_id = p.guild_id AND s.user_id = p.user_id "
            "AND s.game_key = p.game_key) "
            "GROUP BY p.user_id, p.game_key ORDER BY last DESC", (guild_id, since)
        ) as cur:
            return [RecentPlay(r[0], r[1], r[2], r[3]) for r in await cur.fetchall()]

    async def hide_recent(self, guild_id: int, user_id: int, game_key: str, at: float | None = None) -> None:
        await self.conn.execute(
            "INSERT INTO board_hidden (guild_id, user_id, game_key, hidden_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(guild_id, user_id, game_key) DO UPDATE SET hidden_at = excluded.hidden_at",
            (guild_id, user_id, game_key, at or time.time()))
        await self.conn.commit()

    async def remove_from_board(self, guild_id: int, game_key: str, now: float | None = None) -> set[int]:
        """Admin "remove this card": end every entry for the game and hide everyone's past play of it. Detected
        players are dismissed (like Leave), so the card doesn't come straight back while they're still in the game.
        Returns the members who were on the card."""
        now = now or time.time()
        async with self.conn.execute("SELECT * FROM sessions WHERE guild_id = ? AND game_key = ?",
                                     (guild_id, game_key)) as cur:
            live = [_session(r) for r in await cur.fetchall()]
        async with self.conn.execute("SELECT DISTINCT user_id FROM play_log WHERE guild_id = ? AND game_key = ?",
                                     (guild_id, game_key)) as cur:
            players = {r[0] for r in await cur.fetchall()} | {s.user_id for s in live}
        for s in live:
            await self._log_play(s, now)  # detected play still counts for /stats
            if s.source == "auto":
                await self.conn.execute(
                    "INSERT INTO auto_dismissed (guild_id, user_id, game_key) VALUES (?, ?, ?) "
                    "ON CONFLICT(guild_id, user_id) DO UPDATE SET game_key = excluded.game_key",
                    (guild_id, s.user_id, game_key))
        await self.conn.execute("DELETE FROM sessions WHERE guild_id = ? AND game_key = ?", (guild_id, game_key))
        await self.conn.executemany(
            "INSERT INTO board_hidden (guild_id, user_id, game_key, hidden_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(guild_id, user_id, game_key) DO UPDATE SET hidden_at = excluded.hidden_at",
            [(guild_id, uid, game_key, now) for uid in players])
        await self.conn.commit()
        return players

    async def recent_guilds(self, since: float) -> set[int]:
        async with self.conn.execute("SELECT DISTINCT guild_id FROM play_log WHERE ended_at > ?", (since,)) as cur:
            return {r[0] for r in await cur.fetchall()}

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
            banner_url=row["banner_url"], link_locked=bool(row["link_locked"]),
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
            "INSERT INTO games (game_key, display_name, icon_url, store_url, icon_locked, looked_up_at, banner_url, "
            "link_locked) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(game_key) DO UPDATE SET "
            "display_name = excluded.display_name, icon_url = excluded.icon_url, store_url = excluded.store_url, "
            "icon_locked = excluded.icon_locked, looked_up_at = excluded.looked_up_at, banner_url = excluded.banner_url, "
            "link_locked = excluded.link_locked",
            (g.game_key, g.display_name, g.icon_url, g.store_url, int(g.icon_locked), g.looked_up_at, g.banner_url,
             int(g.link_locked)),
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
    async def _end_auto(self, s: Session, ended_at: float) -> None:
        """Discord stopped showing a detected game: log the play time and end the entry. The member then shows under
        "Played recently" like any detected player, also if they had added the game by hand before (Dominik: a
        detected game replaces the manual entry). Doesn't commit."""
        await self._log_play(s, ended_at)
        await self.conn.execute("DELETE FROM sessions WHERE guild_id = ? AND user_id = ? AND game_key = ?",
                                (s.guild_id, s.user_id, s.game_key))

    async def _log_play(self, s: Session, ended_at: float) -> None:
        """Record a finished stretch of play. Doesn't commit: the caller's write does.

        Detected play is capped (a game left running overnight). Manual entries keep their real end: they can be
        listed for days, aren't play time (see play_entries) and only feed "Last played" on the board."""
        duration = ended_at - s.started_at
        if s.source == "auto":
            duration = min(duration, MAX_PLAY_SECONDS)
        if duration < MIN_PLAY_SECONDS:
            return
        await self.conn.execute(
            "INSERT INTO play_log (guild_id, user_id, game_key, game_name, source, started_at, ended_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (s.guild_id, s.user_id, s.game_key, s.game_name, s.source, s.started_at, s.started_at + duration))

    async def play_entries(self, guild_id: int, since: float, until: float) -> list[PlayEntry]:
        """Everything played in [since, until), including what people are playing right now.

        Only detected play counts: a manual entry says "I'm playing this these days" and stays listed for up to two
        weeks, so its duration says nothing about actual play time."""
        now = time.time()
        async with self.conn.execute(
            "SELECT user_id, game_key, game_name, started_at, ended_at FROM play_log "
            "WHERE guild_id = ? AND source = 'auto' AND ended_at > ? AND started_at < ?", (guild_id, since, until)
        ) as cur:
            entries = [PlayEntry(r[0], r[1], r[2], r[3], r[4]) for r in await cur.fetchall()]
        async with self.conn.execute(
            "SELECT user_id, game_key, game_name, started_at FROM sessions WHERE guild_id = ? AND source = 'auto' "
            "AND started_at < ?",
            (guild_id, until)
        ) as cur:
            for r in await cur.fetchall():
                end = min(now, r[3] + MAX_PLAY_SECONDS)
                if end > since and end - r[3] >= MIN_PLAY_SECONDS:
                    entries.append(PlayEntry(r[0], r[1], r[2], r[3], end))
        return entries

    # ---- activity recap --------------------------------------------------
    async def games_played_before(self, guild_id: int, before: float) -> set[str]:
        """Games with detected play on this server that started before `before` (for "new games" in the recap)."""
        async with self.conn.execute(
            "SELECT DISTINCT game_key FROM play_log WHERE guild_id = ? AND source = 'auto' AND started_at < ?",
            (guild_id, before)
        ) as cur:
            return {r[0] for r in await cur.fetchall()}

    async def first_play_at(self, guild_id: int) -> float | None:
        """When the earliest recorded detected play on this server started."""
        async with self.conn.execute(
            "SELECT MIN(started_at) FROM play_log WHERE guild_id = ? AND source = 'auto'", (guild_id,)
        ) as cur:
            row = await cur.fetchone()
        return row[0] if row else None

    async def count_events(self, guild_id: int, since: float, until: float) -> int:
        """Planned events (not cancelled) that started in [since, until)."""
        async with self.conn.execute(
            "SELECT COUNT(*) FROM planned_sessions WHERE guild_id = ? AND status != 'cancelled' "
            "AND starts_at >= ? AND starts_at < ?", (guild_id, since, until)
        ) as cur:
            row = await cur.fetchone()
        return row[0] if row else 0

    async def given_awards(self, guild_id: int) -> set[tuple[int, str]]:
        """(user id, award key) of every Nice award already given on this server."""
        async with self.conn.execute(
            "SELECT user_id, award_key FROM nice_awards WHERE guild_id = ?", (guild_id,)
        ) as cur:
            return {(r[0], r[1]) for r in await cur.fetchall()}

    async def add_awards(self, guild_id: int, awards: list[tuple[int, str, str]]) -> None:
        """awards: (user id, award key, text). Already given ones are left as they are."""
        now = time.time()
        await self.conn.executemany(
            "INSERT OR IGNORE INTO nice_awards (guild_id, user_id, award_key, text, awarded_at) VALUES (?, ?, ?, ?, ?)",
            [(guild_id, uid, key, text, now) for uid, key, text in awards])
        await self.conn.commit()

    async def hall_of_fame(self, guild_id: int) -> list[tuple[int, int, str, float]]:
        """(user id, awards, latest award's text, when) per member, most awards first; a tie goes to whoever
        got there first."""
        async with self.conn.execute(
            "SELECT user_id, COUNT(*), MAX(awarded_at) FROM nice_awards WHERE guild_id = ? GROUP BY user_id",
            (guild_id,)
        ) as cur:
            rows = await cur.fetchall()
        result = []
        for uid, count, latest in rows:
            async with self.conn.execute(
                "SELECT text FROM nice_awards WHERE guild_id = ? AND user_id = ? ORDER BY awarded_at DESC LIMIT 1",
                (guild_id, uid)
            ) as cur:
                result.append((uid, count, (await cur.fetchone())[0], latest))
        return sorted(result, key=lambda r: (-r[1], r[3]))

    async def count_awards(self, guild_id: int, user_id: int) -> int:
        async with self.conn.execute(
            "SELECT COUNT(*) FROM nice_awards WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        ) as cur:
            row = await cur.fetchone()
        return row[0] if row else 0

    async def add_recap_post(self, guild_id: int, channel_id: int, message_id: int, delete_at: float) -> None:
        await self.conn.execute(
            "INSERT OR REPLACE INTO recap_posts (guild_id, channel_id, message_id, delete_at) VALUES (?, ?, ?, ?)",
            (guild_id, channel_id, message_id, delete_at))
        await self.conn.commit()

    async def due_recap_posts(self, now: float) -> list[tuple[int, int, int]]:
        """(guild id, channel id, message id) of recap posts whose time is up."""
        async with self.conn.execute(
            "SELECT guild_id, channel_id, message_id FROM recap_posts WHERE delete_at <= ?", (now,)
        ) as cur:
            return [(r[0], r[1], r[2]) for r in await cur.fetchall()]

    async def remove_recap_post(self, message_id: int) -> None:
        await self.conn.execute("DELETE FROM recap_posts WHERE message_id = ?", (message_id,))
        await self.conn.commit()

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

    # ---- member settings -------------------------------------------------
    async def get_user_timezone(self, user_id: int) -> str | None:
        async with self.conn.execute("SELECT timezone FROM user_settings WHERE user_id = ?", (user_id,)) as cur:
            row = await cur.fetchone()
        return row[0] if row else None

    async def set_user_timezone(self, user_id: int, zone: str | None) -> None:
        await self.conn.execute(
            "INSERT INTO user_settings (user_id, timezone) VALUES (?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET timezone = excluded.timezone", (user_id, zone))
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
                             note: str | None, starts_at: float, ends_at: float, slots: int | None,
                             remind: bool = False) -> PlannedSession:
        now = time.time()
        cur = await self.conn.execute(
            "INSERT INTO planned_sessions (guild_id, organizer_id, game_key, game_name, note, starts_at, ends_at, "
            "slots, remind, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (guild_id, organizer_id, game_key, game_name, note, starts_at, ends_at, slots, int(remind), now))
        session_id = cur.lastrowid
        await self.conn.execute(
            "INSERT INTO planned_signups (session_id, user_id, status, signed_at) VALUES (?, ?, 'going', ?)",
            (session_id, organizer_id, now))
        await self._log_event(session_id, organizer_id, "planned", "reminder" if remind else None, now)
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
            "SELECT * FROM planned_sessions WHERE status = 'planned' AND remind = 1 AND reminded = 0 AND starts_at <= ? "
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
        allowed = {"status", "reminded", "reminder_channel_id", "reminder_message_id", "event_id", "note",
                   "starts_at", "ends_at"}
        if not fields or set(fields) - allowed:
            raise ValueError(fields)
        sets = ", ".join(f"{k} = ?" for k in fields)
        await self.conn.execute(f"UPDATE planned_sessions SET {sets} WHERE id = ?", (*fields.values(), session_id))
        await self.conn.commit()

    async def set_signup(self, session_id: int, user_id: int, status: str | None) -> None:
        """status: 'going', 'maybe' or None (not coming). Every real change goes into the event journal."""
        async with self.conn.execute("SELECT status FROM planned_signups WHERE session_id = ? AND user_id = ?",
                                     (session_id, user_id)) as cur:
            row = await cur.fetchone()
        before = row[0] if row else None
        if before != status:
            await self._log_event(session_id, user_id, status or "out")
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

    async def _log_event(self, session_id: int, user_id: int | None, action: str, detail: str | None = None,
                         at: float | None = None) -> None:
        """Adds a journal line; the caller commits."""
        await self.conn.execute("INSERT INTO event_log (session_id, user_id, action, detail, at) VALUES (?, ?, ?, ?, ?)",
                                (session_id, user_id, action, detail, at or time.time()))

    async def log_event(self, session_id: int, user_id: int | None, action: str, detail: str | None = None) -> None:
        await self._log_event(session_id, user_id, action, detail)
        await self.conn.commit()

    async def event_log(self, session_id: int) -> list[tuple[int | None, str, str | None, float]]:
        """(user_id, action, detail, at), oldest first."""
        async with self.conn.execute("SELECT user_id, action, detail, at FROM event_log WHERE session_id = ? "
                                     "ORDER BY at, id", (session_id,)) as cur:
            return [tuple(r) for r in await cur.fetchall()]

    async def planned_in_range(self, guild_id: int, start: float, end: float) -> list[PlannedSession]:
        """All events (cancelled ones too) that start in [start, end), newest first."""
        async with self.conn.execute(
            "SELECT * FROM planned_sessions WHERE guild_id = ? AND starts_at >= ? AND starts_at < ? "
            "ORDER BY starts_at DESC, id DESC", (guild_id, start, end)
        ) as cur:
            return [_planned(r) for r in await cur.fetchall()]

    async def signup_rows(self, session_id: int) -> list[tuple[int, str, float]]:
        """Current sign-ups: (user_id, status, signed_at)."""
        async with self.conn.execute(
            "SELECT user_id, status, signed_at FROM planned_signups WHERE session_id = ? ORDER BY signed_at",
            (session_id,)
        ) as cur:
            return [tuple(r) for r in await cur.fetchall()]

    async def signups(self, session_id: int) -> dict[str, list[int]]:
        result: dict[str, list[int]] = {"going": [], "maybe": []}
        async with self.conn.execute(
            "SELECT user_id, status FROM planned_signups WHERE session_id = ? ORDER BY signed_at", (session_id,)
        ) as cur:
            for user_id, status in await cur.fetchall():
                result.setdefault(status, []).append(user_id)
        return result

    # ---- imported events (raidhelper.py) ------------------------------------------------------------
    async def get_imported(self, guild_id: int, source: str, external_id: str) -> PlannedSession | None:
        async with self.conn.execute(
            "SELECT * FROM planned_sessions WHERE guild_id = ? AND source = ? AND external_id = ?",
            (guild_id, source, external_id)
        ) as cur:
            row = await cur.fetchone()
        return _planned(row) if row else None

    async def upcoming_imported(self, guild_id: int, source: str, since: float) -> list[PlannedSession]:
        """Imported events that are still planned and start at or after `since`."""
        async with self.conn.execute(
            "SELECT * FROM planned_sessions WHERE guild_id = ? AND source = ? AND status = 'planned' "
            "AND starts_at >= ?", (guild_id, source, since)
        ) as cur:
            return [_planned(r) for r in await cur.fetchall()]

    async def save_imported(self, guild_id: int, source: str, external_id: str, external_url: str | None,
                            organizer_id: int, game_key: str, game_name: str, note: str | None,
                            starts_at: float, ends_at: float) -> tuple[PlannedSession, str]:
        """Creates or updates an imported event. Returns it and what happened: "new", "moved", "changed" or
        "same". Unlike create_planned, nobody is signed up automatically: the sign-ups come from the source."""
        old = await self.get_imported(guild_id, source, external_id)
        now = time.time()
        if old is None:
            cur = await self.conn.execute(
                "INSERT INTO planned_sessions (guild_id, organizer_id, game_key, game_name, note, starts_at, ends_at, "
                "created_at, source, external_id, external_url) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (guild_id, organizer_id, game_key, game_name, note, starts_at, ends_at, now, source, external_id,
                 external_url))
            await self._log_event(cur.lastrowid, organizer_id, "planned", f"imported from {source}", now)
            await self.conn.commit()
            return await self.get_planned(cur.lastrowid), "new"
        new = (organizer_id, game_key, game_name, note, starts_at, ends_at, external_url, "planned")
        before = (old.organizer_id, old.game_key, old.game_name, old.note, old.starts_at, old.ends_at,
                  old.external_url, old.status)
        if new == before:
            return old, "same"
        await self.conn.execute(
            "UPDATE planned_sessions SET organizer_id = ?, game_key = ?, game_name = ?, note = ?, starts_at = ?, "
            "ends_at = ?, external_url = ?, status = 'planned' WHERE id = ?", (*new[:-1], old.id))
        moved = abs(starts_at - old.starts_at) >= 60
        if moved:
            await self._log_event(old.id, None, "moved", str(int(starts_at)))
        await self.conn.commit()
        return await self.get_planned(old.id), "moved" if moved else "changed"

    async def planned_for_user(self, guild_id: int, user_id: int) -> list[PlannedSession]:
        async with self.conn.execute(
            "SELECT p.* FROM planned_sessions p JOIN planned_signups s ON s.session_id = p.id "
            "WHERE p.guild_id = ? AND s.user_id = ? AND p.status = 'planned' AND p.ends_at > ? ORDER BY p.starts_at",
            (guild_id, user_id, time.time())
        ) as cur:
            return [_planned(r) for r in await cur.fetchall()]



    # --- game servers (/redbot servers) ---------------------------------------------------------------
    async def add_server(self, guild_id: int, owner_id: int, game_key: str, game_name: str, check_address: str,
                         check_port: int, **fields) -> GameServer:
        unknown = set(fields) - GAME_SERVER_FIELDS
        if unknown:
            raise ValueError(f"unknown fields {unknown}")
        values = {"guild_id": guild_id, "owner_id": owner_id, "game_key": game_key, "game_name": game_name,
                  "check_address": check_address, "check_port": check_port, "created_at": time.time(), **fields}
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        cur = await self.conn.execute(f"INSERT INTO game_servers ({cols}) VALUES ({marks})", tuple(values.values()))
        await self.conn.commit()
        return await self.get_server(cur.lastrowid)

    async def get_server(self, server_id: int) -> GameServer | None:
        async with self.conn.execute("SELECT * FROM game_servers WHERE id = ?", (server_id,)) as cur:
            row = await cur.fetchone()
        return _server(row) if row else None

    async def guild_servers(self, guild_id: int) -> list[GameServer]:
        async with self.conn.execute("SELECT * FROM game_servers WHERE guild_id = ? ORDER BY id", (guild_id,)) as cur:
            return [_server(r) for r in await cur.fetchall()]

    async def all_servers(self) -> list[GameServer]:
        async with self.conn.execute("SELECT * FROM game_servers ORDER BY id") as cur:
            return [_server(r) for r in await cur.fetchall()]

    async def update_server(self, server_id: int, **fields) -> None:
        unknown = set(fields) - GAME_SERVER_FIELDS
        if unknown or not fields:
            raise ValueError(f"unknown fields {unknown}")
        assignments = ", ".join(f"{k} = ?" for k in fields)
        await self.conn.execute(f"UPDATE game_servers SET {assignments} WHERE id = ?", (*fields.values(), server_id))
        await self.conn.commit()

    async def delete_server(self, server_id: int) -> None:
        await self.conn.execute("DELETE FROM game_servers WHERE id = ?", (server_id,))
        await self.conn.commit()

    # ---- game wishlist -----------------------------------------------------
    async def add_wish(self, guild_id: int, game_key: str, game_name: str, milestones: list, platforms: list[str],
                       links: list[tuple[str, str]], note: str | None, added_by: int) -> WishGame | None:
        """None if the game is already on this server's wishlist."""
        try:
            cur = await self.conn.execute(
                "INSERT INTO wishlist (guild_id, game_key, game_name, milestones, platforms, links, note, added_by, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (guild_id, game_key, game_name, json.dumps([m.to_dict() for m in milestones]), json.dumps(platforms),
                 json.dumps([list(link) for link in links]), note, added_by, time.time()))
        except aiosqlite.IntegrityError:
            return None
        await self.conn.commit()
        return await self.get_wish(cur.lastrowid)

    async def get_wish(self, wish_id: int) -> WishGame | None:
        async with self.conn.execute("SELECT * FROM wishlist WHERE id = ?", (wish_id,)) as cur:
            row = await cur.fetchone()
        return _wish(row) if row else None

    async def find_wish(self, guild_id: int, game_key: str) -> WishGame | None:
        async with self.conn.execute("SELECT * FROM wishlist WHERE guild_id = ? AND game_key = ?",
                                     (guild_id, game_key)) as cur:
            row = await cur.fetchone()
        return _wish(row) if row else None

    async def guild_wishes(self, guild_id: int) -> list[WishGame]:
        async with self.conn.execute("SELECT * FROM wishlist WHERE guild_id = ? ORDER BY id", (guild_id,)) as cur:
            return [_wish(r) for r in await cur.fetchall()]

    async def all_wishes(self) -> list[WishGame]:
        async with self.conn.execute("SELECT * FROM wishlist ORDER BY id") as cur:
            return [_wish(r) for r in await cur.fetchall()]

    async def update_wish(self, wish_id: int, **fields) -> None:
        allowed = {"game_key", "game_name", "milestones", "platforms", "links", "note", "steam_checked_at",
                   "edited_by"}
        if not fields or set(fields) - allowed:
            raise ValueError(fields)
        if "milestones" in fields:
            fields["milestones"] = json.dumps([m.to_dict() for m in fields["milestones"]])
        if "platforms" in fields:
            fields["platforms"] = json.dumps(fields["platforms"])
        if "links" in fields:
            fields["links"] = json.dumps([list(link) for link in fields["links"]])
        sets = ", ".join(f"{k} = ?" for k in fields)
        await self.conn.execute(f"UPDATE wishlist SET {sets} WHERE id = ?", (*fields.values(), wish_id))
        await self.conn.commit()

    async def delete_wish(self, wish_id: int) -> None:
        await self.conn.execute("DELETE FROM wishlist_interest WHERE wish_id = ?", (wish_id,))
        await self.conn.execute("DELETE FROM wishlist WHERE id = ?", (wish_id,))
        await self.conn.commit()

    async def set_wish_interest(self, wish_id: int, user_id: int, status: str | None, part: str | None = None) -> None:
        """status: buy | interested | None (not for me: removes them)."""
        if status is None:
            await self.conn.execute("DELETE FROM wishlist_interest WHERE wish_id = ? AND user_id = ?",
                                    (wish_id, user_id))
        else:
            await self.conn.execute(
                "INSERT INTO wishlist_interest (wish_id, user_id, status, part, at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(wish_id, user_id) DO UPDATE SET status = excluded.status, part = excluded.part, "
                "at = excluded.at", (wish_id, user_id, status, part, time.time()))
        await self.conn.commit()

    async def wish_interest(self, wish_id: int) -> list[WishInterest]:
        async with self.conn.execute(
            "SELECT user_id, status, part, at FROM wishlist_interest WHERE wish_id = ? ORDER BY at", (wish_id,)
        ) as cur:
            return [WishInterest(r[0], r[1], r[2], r[3]) for r in await cur.fetchall()]

    async def user_wishes(self, guild_id: int, user_id: int) -> list[tuple[WishGame, WishInterest]]:
        async with self.conn.execute(
            "SELECT w.*, i.status AS i_status, i.part AS i_part, i.at AS i_at FROM wishlist w "
            "JOIN wishlist_interest i ON i.wish_id = w.id WHERE w.guild_id = ? AND i.user_id = ?",
            (guild_id, user_id)
        ) as cur:
            return [(_wish(r), WishInterest(user_id, r["i_status"], r["i_part"], r["i_at"]))
                    for r in await cur.fetchall()]


    # ---- blackboard --------------------------------------------------------
    async def add_note(self, guild_id: int, game_key: str, game_name: str, author_id: int, time_frame: str | None,
                       players: int, note: str | None, expires_at: float) -> BlackboardNote:
        now = time.time()
        cur = await self.conn.execute(
            "INSERT INTO blackboard_notes (guild_id, game_key, game_name, author_id, time_frame, players, note, "
            "created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (guild_id, game_key, game_name, author_id, time_frame, players, note, now, expires_at))
        await self.conn.execute("INSERT INTO blackboard_joins (note_id, user_id, at) VALUES (?, ?, ?)",
                                (cur.lastrowid, author_id, now))
        await self.conn.commit()
        await self._count_pinned_note(guild_id, cur.lastrowid)
        return await self.get_note(cur.lastrowid)

    async def _count_pinned_note(self, guild_id: int, note_id: int) -> None:
        """Count every note ever pinned on the server (removed notes are deleted, so their rows can't be counted
        later) and remember which one was the 69th, for the easter egg (nice.py)."""
        key = f"blackboard_pinned:{guild_id}"
        count = await self.get_meta(key)
        if count is None:  # started counting in 0.25: the notes still on the blackboard are all we know of
            async with self.conn.execute("SELECT COUNT(*) FROM blackboard_notes WHERE guild_id = ?",
                                         (guild_id,)) as c:
                n = (await c.fetchone())[0]
        else:
            n = int(count) + 1
        await self.set_meta(key, str(n))
        if n == 69:
            await self.set_meta(f"blackboard_note_69:{guild_id}", str(note_id))

    async def is_note_69(self, guild_id: int, note_id: int) -> bool:
        return await self.get_meta(f"blackboard_note_69:{guild_id}") == str(note_id)

    async def event_number(self, guild_id: int, session_id: int) -> int:
        """The how-many-th event planned on this server this is (cancelled ones count, they were planned)."""
        async with self.conn.execute(
            "SELECT COUNT(*) FROM planned_sessions WHERE guild_id = ? AND id <= ?", (guild_id, session_id)
        ) as cur:
            return (await cur.fetchone())[0]

    async def get_note(self, note_id: int) -> BlackboardNote | None:
        async with self.conn.execute("SELECT * FROM blackboard_notes WHERE id = ?", (note_id,)) as cur:
            row = await cur.fetchone()
        return _note(row) if row else None

    async def guild_notes(self, guild_id: int) -> list[BlackboardNote]:
        async with self.conn.execute("SELECT * FROM blackboard_notes WHERE guild_id = ? ORDER BY id",
                                     (guild_id,)) as cur:
            return [_note(r) for r in await cur.fetchall()]

    async def all_notes(self) -> list[BlackboardNote]:
        async with self.conn.execute("SELECT * FROM blackboard_notes ORDER BY id") as cur:
            return [_note(r) for r in await cur.fetchall()]

    async def update_note(self, note_id: int, **fields) -> None:
        allowed = {"message_id", "prices", "prices_checked_at"}
        if not fields or set(fields) - allowed:
            raise ValueError(fields)
        if "prices" in fields:
            fields["prices"] = json.dumps(fields["prices"])
        sets = ", ".join(f"{k} = ?" for k in fields)
        await self.conn.execute(f"UPDATE blackboard_notes SET {sets} WHERE id = ?", (*fields.values(), note_id))
        await self.conn.commit()

    async def delete_note(self, note_id: int) -> None:
        await self.conn.execute("DELETE FROM blackboard_joins WHERE note_id = ?", (note_id,))
        await self.conn.execute("DELETE FROM blackboard_notes WHERE id = ?", (note_id,))
        await self.conn.commit()

    async def set_note_join(self, note_id: int, user_id: int, joined: bool) -> bool:
        """True if something changed."""
        if joined:
            cur = await self.conn.execute(
                "INSERT OR IGNORE INTO blackboard_joins (note_id, user_id, at) VALUES (?, ?, ?)",
                (note_id, user_id, time.time()))
        else:
            cur = await self.conn.execute("DELETE FROM blackboard_joins WHERE note_id = ? AND user_id = ?",
                                          (note_id, user_id))
        await self.conn.commit()
        return cur.rowcount > 0

    async def note_joins(self, note_id: int) -> list[int]:
        """Who is in, in the order they joined."""
        async with self.conn.execute("SELECT user_id FROM blackboard_joins WHERE note_id = ? ORDER BY at, user_id",
                                     (note_id,)) as cur:
            return [r[0] for r in await cur.fetchall()]

    # ---- Steam prices (board sale adverts) ---------------------------------
    async def get_prices(self, game_key: str) -> tuple[dict, float] | None:
        async with self.conn.execute("SELECT prices, checked_at FROM steam_prices WHERE game_key = ?",
                                     (game_key,)) as cur:
            row = await cur.fetchone()
        return (json.loads(row[0] or "{}"), row[1]) if row else None

    async def save_prices(self, game_key: str, prices: dict, checked_at: float) -> None:
        await self.conn.execute(
            "INSERT INTO steam_prices (game_key, prices, checked_at) VALUES (?, ?, ?) ON CONFLICT(game_key) DO "
            "UPDATE SET prices = excluded.prices, checked_at = excluded.checked_at",
            (game_key, json.dumps(prices), checked_at))
        await self.conn.commit()

    async def expire_prices(self, game_key: str) -> None:
        """Check the game's prices again soon (e.g. after an admin changed a store link)."""
        await self.conn.execute("UPDATE steam_prices SET checked_at = 0 WHERE game_key = ?", (game_key,))
        await self.conn.execute("UPDATE blackboard_notes SET prices_checked_at = 0 WHERE game_key = ?", (game_key,))
        await self.conn.commit()

    async def store_links(self, game_key: str) -> dict[str, str]:
        """{shop: url} set by admins; url '' means the store is hidden for this game."""
        async with self.conn.execute("SELECT shop, url FROM store_links WHERE game_key = ?", (game_key,)) as cur:
            return {r[0]: r[1] for r in await cur.fetchall()}

    async def set_store_link(self, game_key: str, shop: str, url: str | None) -> None:
        """url None: back to automatic; '' hides the store; else the link to use."""
        if url is None:
            await self.conn.execute("DELETE FROM store_links WHERE game_key = ? AND shop = ?", (game_key, shop))
        else:
            await self.conn.execute(
                "INSERT INTO store_links (game_key, shop, url) VALUES (?, ?, ?) ON CONFLICT(game_key, shop) DO "
                "UPDATE SET url = excluded.url", (game_key, shop, url))
        await self.conn.commit()


def _note(row) -> BlackboardNote:
    return BlackboardNote(row["id"], row["guild_id"], row["game_key"], row["game_name"], row["author_id"],
                          row["time_frame"], row["players"], row["note"], row["created_at"], row["expires_at"],
                          row["message_id"], json.loads(row["prices"] or "{}"), row["prices_checked_at"])


def _wish(row) -> WishGame:
    from .wishdates import Milestone  # wishdates has no database code; imported here to keep db.py's imports light

    return WishGame(row["id"], row["guild_id"], row["game_key"], row["game_name"],
                    [Milestone.from_dict(d) for d in json.loads(row["milestones"] or "[]")],
                    list(json.loads(row["platforms"] or "[]")),
                    [tuple(link) for link in json.loads(row["links"] or "[]")],
                    row["note"], row["added_by"], row["created_at"], row["steam_checked_at"],
                    row["edited_by"])


def _server(row) -> GameServer:
    values = {k: row[k] for k in row.keys()}
    values["allow_private"] = bool(values["allow_private"])
    if values.get("last_online") is not None:
        values["last_online"] = bool(values["last_online"])
    return GameServer(**values)


def _planned(row) -> PlannedSession:
    return PlannedSession(
        id=row["id"], guild_id=row["guild_id"], organizer_id=row["organizer_id"], game_key=row["game_key"],
        game_name=row["game_name"], note=row["note"], starts_at=row["starts_at"], ends_at=row["ends_at"],
        slots=row["slots"], status=row["status"], reminded=bool(row["reminded"]),
        reminder_channel_id=row["reminder_channel_id"], reminder_message_id=row["reminder_message_id"],
        event_id=row["event_id"], created_at=row["created_at"], remind=bool(row["remind"]),
        source=row["source"], external_id=row["external_id"], external_url=row["external_url"],
    )


def _session(row) -> Session:
    return Session(
        guild_id=row["guild_id"], user_id=row["user_id"], game_key=row["game_key"], game_name=row["game_name"],
        note=row["note"], lfg=bool(row["lfg"]), source=row["source"], started_at=row["started_at"],
        expires_at=row["expires_at"], listed_until=row["listed_until"], reminded_for=row["reminded_for"],
    )
