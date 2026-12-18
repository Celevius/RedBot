"""Board check: the whole board of a busy server, built by the real BoardManager, checked against Discord's limits
and against what Dominik asked for.

Most fixes on 2026-12-17 were for things that broke on the board: pictures missing (only the name banner), cards of
different widths, manual entries showing as "Playing now" or keeping 📌 after Discord detected the game, the admin's
picture being ignored. This test builds a realistic board (12 messages, 14 games, 80 players on one game, manual
entries, LFG notes, games without art, broken art, an admin picture) and checks every message the way Discord
would, so a broken release is caught here instead of on Luna's server.

If you change the board on purpose and a check here fails, update the check in the same pull request.
"""

from __future__ import annotations

import io
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from PIL import Image

from redbot import banner_image
from redbot.banner_image import HEIGHT, WIDTH
from redbot.board import BOARD_SLOTS, MAX_CARDS, BoardManager
from redbot.db import Database, Game, Session

GUILD = 1

# Discord's limits for one message with Components V2 (https://discord.com/developers/docs/components/reference).
MAX_COMPONENTS = 40
MAX_TEXT = 4000
MAX_BUTTON_LABEL = 80
MAX_CUSTOM_ID = 100
MAX_ROW_ITEMS = 5
MAX_SELECT_OPTIONS = 25
MAX_OPTION_TEXT = 100
MAX_GALLERY_ITEMS = 10
ACTION_ROW, BUTTON, STRING_SELECT, TEXT_DISPLAY, THUMBNAIL, MEDIA_GALLERY = 1, 2, 3, 10, 11, 12


def walk(components: list[dict]):
    for c in components:
        yield c
        yield from walk(c.get("components", []))
        if "accessory" in c:
            yield from walk([c["accessory"]])


def discord_problems(view: discord.ui.LayoutView, files: list[discord.File]) -> list[str]:
    """Everything Discord would reject in this message (or show broken). Empty list = fine."""
    problems = []
    components = view.to_components()
    every = list(walk(components))
    if len(every) > MAX_COMPONENTS:
        problems.append(f"{len(every)} components (Discord allows {MAX_COMPONENTS})")
    text = sum(len(c.get("content", "")) for c in every if c["type"] == TEXT_DISPLAY)
    if text > MAX_TEXT:
        problems.append(f"{text} characters of text (Discord allows {MAX_TEXT})")
    ids = [c["custom_id"] for c in every if "custom_id" in c]
    if len(ids) != len(set(ids)):
        problems.append(f"duplicate custom_id in {ids}")
    attached = {f.filename for f in files}
    for c in every:
        if "custom_id" in c and len(c["custom_id"]) > MAX_CUSTOM_ID:
            problems.append(f"custom_id longer than {MAX_CUSTOM_ID}: {c['custom_id']}")
        if c["type"] == BUTTON and len(c.get("label") or "") > MAX_BUTTON_LABEL:
            problems.append(f"button label too long: {c['label']}")
        if c["type"] == ACTION_ROW and len(c["components"]) > MAX_ROW_ITEMS:
            problems.append(f"action row with {len(c['components'])} items")
        if c["type"] == STRING_SELECT:
            options = c.get("options", [])
            if not 1 <= len(options) <= MAX_SELECT_OPTIONS:
                problems.append(f"select menu with {len(options)} options")
            for o in options:
                if len(o["label"]) > MAX_OPTION_TEXT or len(o["value"]) > MAX_OPTION_TEXT:
                    problems.append(f"select option too long: {o}")
        if c["type"] == MEDIA_GALLERY and not 1 <= len(c["items"]) <= MAX_GALLERY_ITEMS:
            problems.append(f"media gallery with {len(c['items'])} items")
        urls = [i["media"]["url"] for i in c.get("items", [])] + ([c["media"]["url"]] if c["type"] == THUMBNAIL else [])
        for url in urls:
            if url.startswith("attachment://") and url[len("attachment://"):] not in attached:
                problems.append(f"{url} is shown but not attached (Discord shows an empty box)")
            if not url.startswith(("attachment://", "https://")):
                problems.append(f"picture link Discord can't load: {url}")
    return problems


class FakeChannel:
    """A board channel that remembers what each message currently shows."""

    def __init__(self) -> None:
        self.messages: dict[int, dict] = {}
        self.sends = 0
        self.edits = 0
        self._next = 1000
        self.mock = MagicMock(spec=discord.TextChannel)
        self.mock.send = AsyncMock(side_effect=self._send)
        self.mock.get_partial_message = self._partial
        self.mock.guild = SimpleNamespace(me=None)

    def _store(self, mid: int, view, files) -> None:
        self.messages[mid] = {"view": view, "files": [(f.filename, f.fp.getvalue()) for f in files],
                              "file_objects": files}

    async def _send(self, *, view, files=(), **kwargs):
        self.sends += 1
        mid = self._next
        self._next += 1
        self._store(mid, view, list(files))

        async def edit(*, view, attachments=(), **kw):
            self._store(mid, view, list(attachments))
        return SimpleNamespace(id=mid, edit=edit)

    def _partial(self, mid: int):
        async def edit(*, view, attachments=(), **kwargs):
            self.edits += 1
            self._store(mid, view, list(attachments))
        return SimpleNamespace(edit=edit, delete=AsyncMock())

    def board(self) -> list[dict]:
        """The board from top to bottom, as members see it."""
        return [self.messages[mid] for mid in sorted(self.messages)]


def text_of(message: dict) -> str:
    return json.dumps(message["view"].to_components(), ensure_ascii=False)


def art(width: int, height: int) -> bytes:
    out = io.BytesIO()
    Image.effect_noise((width, height), 60).convert("RGB").save(out, format="PNG")
    return out.getvalue()


ART = {  # what the "internet" serves
    "https://steam/wide.jpg": art(460, 215),
    "https://discord/tall.png": art(600, 800),
    "https://discord/square.png": art(256, 256),
    "https://example.com/admin.png": art(800, 450),
    "https://steam/not-a-picture.jpg": b"<html>Access denied</html>",
}


@pytest.fixture
async def db(tmp_path):
    d = Database(str(tmp_path / "r.sqlite3"))
    await d.connect()
    yield d
    await d.close()


@pytest.fixture
def board(db, monkeypatch):
    async def download(self, url):
        return ART.get(url) if url else None

    monkeypatch.setattr(banner_image.Banners, "_download", download)
    channel = FakeChannel()
    client = MagicMock()
    client.get_channel.return_value = channel.mock
    client.get_guild.return_value = None
    client.http_session = None
    manager = BoardManager(client, db, refresh_seconds=1)
    return SimpleNamespace(manager=manager, channel=channel, db=db)


def session(user: int, name: str, *, started: float, source: str = "auto", lfg: bool = False,
            note: str | None = None, days: float | None = None) -> Session:
    expires = started + days * 86400 if days else None
    return Session(GUILD, user, name.lower().replace(" ", "-"), name, note, lfg, source, started, expires)


LONG_NAME = "The Elder Scrolls V: Skyrim Special Anniversary Edition – Legendary Ultimate Game of the Year Bundle"


async def busy_server(db: Database) -> None:
    now = time.time()
    await db.set_board_channel(GUILD, 555)
    games = [  # (name, banner, icon, admin picture?)
        ("Deep Rock Galactic", "https://steam/wide.jpg", None, False),
        ("World of Warcraft", None, "https://discord/tall.png", False),
        ("Valheim", None, "https://discord/square.png", False),
        ("Windrose", "https://steam/not-a-picture.jpg", None, False),     # art that isn't a picture
        ("Board Game Night", None, None, False),                         # no art at all
        ("Minecraft", "https://steam/wide.jpg", None, True),              # admin set a picture
        (LONG_NAME, "https://steam/wide.jpg", None, False),
    ]
    for name, banner, icon, admin in games:
        key = name.lower().replace(" ", "-")
        await db.save_game(Game(key, name, "https://example.com/admin.png" if admin else icon,
                                "https://store.steampowered.com/app/1/" if banner else None, admin, now,
                                banner_url=banner))
    user = 10_000_000_000_000_000
    # 80 people in Deep Rock Galactic: 40 playing now, 40 played earlier this week.
    for i in range(80):
        await db.upsert_session(session(user + i, "Deep Rock Galactic", started=now - 3600 - i))
    await db.delete_auto_sessions_except(GUILD, {user + i for i in range(40)}, ended_at=now - 1800)
    for i in range(40):
        await db.upsert_session(session(user + i, "Deep Rock Galactic", started=now - 600 - i,
                                        lfg=i < 5, note="x" * 100 if i < 5 else None))
    # Manual entries (Add a game): never "Playing now", listed under "Played recently" with 📌.
    await db.upsert_session(session(user + 200, "Board Game Night", started=now - 60, source="manual", days=3))
    await db.upsert_session(session(user + 201, "World of Warcraft", started=now - 60, source="manual", days=1,
                                    lfg=True, note="M+ keys tonight"))
    await db.upsert_session(session(user + 202, "World of Warcraft", started=now - 120))
    for n, name in enumerate(["Valheim", "Windrose", "Minecraft", LONG_NAME]):
        await db.upsert_session(session(user + 300 + n, name, started=now - 300))
    for n in range(7):  # more games than there are cards: they go onto "Also played"
        await db.upsert_session(session(user + 400 + n, f"Indie Game {n}", started=now - 7200))
    await db.delete_auto_sessions_except(GUILD, {user + i for i in range(40)} | {user + 202, user + 300,
                                                                                  user + 301, user + 302, user + 303},
                                         ended_at=now - 3600)


async def test_busy_board_is_valid_for_discord(board):
    await busy_server(board.db)
    assert await board.manager.sync(GUILD) == "ok"
    messages = board.channel.board()
    assert len(messages) == BOARD_SLOTS
    for i, message in enumerate(messages):
        assert discord_problems(message["view"], message["file_objects"]) == [], f"board message {i + 1}"


async def test_every_card_has_a_same_size_picture(board):
    """Design B: every card shows a 1200x480 picture, so all cards are equally wide (fixes of 0.20.0-0.20.2)."""
    await busy_server(board.db)
    await board.manager.sync(GUILD)
    cards = [m for m in board.channel.board() if "board:leave:" in text_of(m)]
    assert len(cards) == MAX_CARDS
    for card in cards:
        assert len(card["files"]) == 1, text_of(card)[:200]
        name, png = card["files"][0]
        assert Image.open(io.BytesIO(png)).size == (WIDTH, HEIGHT)
        assert f"attachment://{name}" in text_of(card)
    # Real artwork is used where it loads, the name banner only where there is none (or it's broken).
    pictures = {json.loads(text_of(c))[0]["components"][0]["content"].split("## ")[-1]: c["files"][0][1]
                for c in cards}
    drg = next(v for k, v in pictures.items() if "Deep Rock Galactic" in k)
    assert drg != banner_image.compose(None, "Deep Rock Galactic")
    assert next(v for k, v in pictures.items() if "Windrose" in k) == banner_image.compose(None, "Windrose")
    minecraft = next(v for k, v in pictures.items() if "Minecraft" in k)  # the admin's picture wins (0.20.4)
    assert minecraft == banner_image.compose(ART["https://example.com/admin.png"], "Minecraft")


async def test_every_player_is_named_and_the_board_is_in_order(board):
    await busy_server(board.db)
    await board.manager.sync(GUILD)
    messages = board.channel.board()
    assert "Also played" in text_of(messages[0]) and "board:add" in text_of(messages[-1])
    drg = text_of(messages[-2])  # most played game sits right above "Add a game"
    assert "Deep Rock Galactic" in drg and "40 PLAYING NOW" in drg and "40 PLAYED RECENTLY" in drg
    named = sum(1 for i in range(80) if f"<@{10_000_000_000_000_000 + i}>" in drg)
    assert named == 80  # Dominik (0.20.3): every name, not "+N more"
    also = text_of(messages[0])
    assert sum(f"Indie Game {n}" in also for n in range(7)) == 14 - MAX_CARDS  # the least played games


async def test_manual_entries_are_marked_and_never_playing_now(board):
    await busy_server(board.db)
    await board.manager.sync(GUILD)
    board_night = next(m for m in board.channel.board() if "Board Game Night" in text_of(m))
    text = text_of(board_night)
    assert "PLAYING NOW" not in text and "Played recently" in text and "📌" in text
    wow = text_of(next(m for m in board.channel.board() if "World of Warcraft" in text_of(m)))
    assert "1 PLAYING NOW" in wow and "📌" in wow and "LOOKING FOR PLAYERS" in wow


async def test_detected_game_replaces_the_manual_entry_and_quitting_keeps_it_recent(board):
    """0.19.1 (Dominik): when Discord detects a manually added game it becomes a normal detected one; after quitting
    it is "Played recently" without 📌."""
    await busy_server(board.db)
    await board.manager.sync(GUILD)
    member = 10_000_000_000_000_000 + 200
    await board.db.upsert_session(session(member, "Board Game Night", started=time.time() - 1800))
    await board.manager.sync(GUILD)
    text = text_of(next(m for m in board.channel.board() if "## Board Game Night" in text_of(m)))
    assert "1 PLAYING NOW" in text and "📌" not in text
    await board.db.delete_session(GUILD, member)  # quits the game
    await board.manager.sync(GUILD)
    text = text_of(next(m for m in board.channel.board() if "## Board Game Night" in text_of(m)))
    assert "PLAYING NOW" not in text and f"<@{member}>" in text and "📌" not in text


async def test_unchanged_board_is_not_edited_and_new_art_is(board):
    await busy_server(board.db)
    await board.manager.sync(GUILD)
    sends, edits = board.channel.sends, board.channel.edits
    await board.manager.sync(GUILD)
    assert (board.channel.sends, board.channel.edits) == (sends, edits)  # no needless API calls
    # The broken artwork is fixed upstream: the card gets the real picture (0.20.2: it stayed on the name banner).
    ART["https://steam/not-a-picture.jpg"] = art(460, 215)
    try:
        board.manager._banner_maker()._failed.clear()  # the 30-minute retry wait is over
        await board.manager.sync(GUILD)
    finally:
        ART["https://steam/not-a-picture.jpg"] = b"<html>Access denied</html>"
    windrose = next(m for m in board.channel.board() if "Windrose" in text_of(m))
    assert windrose["files"][0][1] != banner_image.compose(None, "Windrose")
    assert board.channel.edits == edits + 1 and board.channel.sends == sends


async def test_board_without_attach_files_still_shows_pictures(board):
    """Without Attach Files, cards fall back to the artwork link instead of an empty box."""
    await busy_server(board.db)
    me = MagicMock(spec=discord.Member)
    board.channel.mock.guild = SimpleNamespace(me=me)
    board.channel.mock.permissions_for.return_value = SimpleNamespace(attach_files=False)
    await board.manager.sync(GUILD)
    for message in board.channel.board():
        assert message["files"] == []
        assert discord_problems(message["view"], []) == []


async def test_empty_board_is_valid(board):
    await board.db.set_board_channel(GUILD, 555)
    await board.manager.sync(GUILD)
    messages = board.channel.board()
    assert len(messages) == BOARD_SLOTS
    for message in messages:
        assert discord_problems(message["view"], message["file_objects"]) == []


def test_the_check_itself_catches_what_discord_rejects():
    components = [{"type": 17, "components": [
        {"type": TEXT_DISPLAY, "content": "x" * (MAX_TEXT + 1)},
        {"type": MEDIA_GALLERY, "items": [{"media": {"url": "attachment://missing.png"}}]},
        {"type": ACTION_ROW, "components": [{"type": BUTTON, "custom_id": "same", "label": "a"}] * 6},
    ] + [{"type": 14}] * 40}]
    found = " | ".join(discord_problems(SimpleNamespace(to_components=lambda: components), []))
    for problem in ("components", "characters", "not attached", "duplicate custom_id", "action row with 6"):
        assert problem in found
