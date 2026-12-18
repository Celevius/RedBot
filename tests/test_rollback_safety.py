"""A rollback must work with the data the newer version wrote.

scripts/windows/rollback.ps1 starts the previous release again on the SAME database (members' entries, stats and
events made since the update are kept). That only works if database changes stay backward compatible: new columns
with a default, new tables, never renaming or dropping what an older release reads. This test opens a database
written by this code with the newest released version's redbot/db.py (= what Luna would roll back to) and uses it.

If this fails on purpose (a change an older release can't read), say so in the release notes: rolling back then
also needs the database from before the update (rollback.ps1 -RestoreDatabase).
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from redbot.db import Database, Session

REPO = Path(__file__).resolve().parents[1]


def releases(count: int = 2) -> list[str]:
    """The newest releases: rolling back goes to one of these."""
    if not shutil.which("git"):
        return []
    try:
        tags = subprocess.run(["git", "-C", str(REPO), "tag", "--list", "v*", "--sort=-v:refname"],
                              capture_output=True, text=True, check=True).stdout.split()
    except (subprocess.CalledProcessError, OSError):
        return []
    return tags[:count]


def load_released_db(tag: str, tmp_path: Path):
    source = subprocess.run(["git", "-C", str(REPO), "show", f"{tag}:redbot/db.py"],
                            capture_output=True, text=True, check=True).stdout
    path = tmp_path / f"released_db_{tag.replace('.', '_')}.py"
    path.write_text(source, encoding="utf-8")
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[path.stem] = module  # dataclasses need the module to be importable by name
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("index", [0, 1])
async def test_previous_release_can_use_a_database_written_by_this_version(tmp_path, index):
    tags = releases()
    if len(tags) <= index:
        pytest.skip("no release tags in this checkout (CI fetches them with fetch-depth: 0)")
    tag = tags[index]
    path = str(tmp_path / "redbot.sqlite3")
    now = time.time()

    current = Database(path)
    await current.connect()
    await current.set_board_channel(1, 555)
    await current.upsert_session(Session(1, 10, "valheim", "Valheim", None, False, "auto", now - 3600, None))
    await current.upsert_session(Session(1, 11, "wow", "WoW", "raid", True, "manual", now - 60, now + 86400))
    # Data of newer features (activity recap, 0.21) must not trip up a release that doesn't know them.
    await current.set_setting(1, "recap_config", '{"channel_id": 55, "every": "month", "keep_minutes": 120}')
    await current.add_recap_post(1, 55, 777, now + 7200)
    await current.conn.commit()
    await current.close()

    released = load_released_db(tag, tmp_path)
    old = released.Database(path)
    await old.connect()  # its own migrations must not choke on newer tables or columns
    try:
        assert await old.get_board_channel(1) == 555
        assert {s.game_key for s in await old.guild_sessions(1)} == {"valheim", "wow"}
        # ... and it can keep writing: a member starts a game after the rollback.
        await old.upsert_session(released.Session(1, 12, "valheim", "Valheim", None, False, "auto", now, None))
        await old.conn.commit()
        assert len(await old.guild_sessions(1)) == 3
    finally:
        await old.close()

    again = Database(path)  # and the next update opens it again
    await again.connect()
    assert len(await again.guild_sessions(1)) == 3
    await again.close()
