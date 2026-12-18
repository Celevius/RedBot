import importlib.util
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("release_info", ROOT / "scripts" / "release_info.py")
release_info = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release_info)


@pytest.fixture
def repo(tmp_path):
    for rel in ("pyproject.toml", "CHANGELOG.md", "README.md", "redbot/__init__.py"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    return tmp_path


def set_unreleased(root, body):
    path = root / "CHANGELOG.md"
    text = path.read_text(encoding="utf-8")
    start = text.index("## [Unreleased]")
    end = text.index("\n## [", start + 1)
    path.write_text(text[:start] + "## [Unreleased]\n\n" + body + "\n" + text[end:], encoding="utf-8")


def test_repository_is_consistent():
    assert release_info.problems() == []


@pytest.mark.parametrize("current,bump,notes,expected", [
    ("0.2.0", "auto", "### Fixed\n- x", "0.2.1"),
    ("0.2.0", "auto", "### Changed\n- x", "0.2.1"),
    ("0.2.3", "auto", "### Added\n- x", "0.3.0"),
    ("0.2.3", "auto", "### Removed\n- x", "0.3.0"),
    ("0.2.3", "patch", "### Added\n- x", "0.2.4"),
    ("0.2.3", "major", "", "1.0.0"),
])
def test_next_version(current, bump, notes, expected):
    assert release_info.next_version(current, bump, notes) == expected


def test_prepare_moves_notes_and_bumps_everything(repo):
    before = release_info.version(repo)
    set_unreleased(repo, "### Added\n- Something new.")
    new = release_info.prepare("auto", "2027-01-02", root=repo)
    major, minor, _ = before.split(".")
    assert new == f"{major}.{int(minor) + 1}.0"
    assert release_info.version(repo) == new
    assert release_info.package_version(repo) == new
    assert f"Current version: **{new}**" in (repo / "README.md").read_text(encoding="utf-8")
    assert release_info.notes(new, repo) == "### Added\n- Something new."
    changelog = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    # An empty Unreleased section stays on top for the next pull request.
    assert changelog.index("## [Unreleased]") < changelog.index(f"## [{new}] - 2027-01-02")
    assert release_info.unreleased_notes(changelog) == ""
    assert release_info.problems(repo) == []


def test_prepare_without_notes_does_nothing(repo):
    set_unreleased(repo, "")
    before = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert release_info.prepare(root=repo) is None
    assert (repo / "CHANGELOG.md").read_text(encoding="utf-8") == before


def test_missing_unreleased_section_is_reported(repo):
    path = repo / "CHANGELOG.md"
    path.write_text(path.read_text(encoding="utf-8").replace("## [Unreleased]", "## Unreleased"), encoding="utf-8")
    assert any("Unreleased" in p for p in release_info.problems(repo))
