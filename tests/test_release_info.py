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


def add_fragment(root, name, body):
    folder = root / "changes"
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(body, encoding="utf-8")


def test_prepare_merges_fragments_and_bumps_everything(repo):
    before = release_info.version(repo)
    previous = f"## [{before}]"
    (repo / "changes").mkdir()
    (repo / "changes" / "README.md").write_text("# how to\n", encoding="utf-8")
    add_fragment(repo, "a-fix.md", "### Fixed\n- A bug.\n")
    add_fragment(repo, "b-feature.md", "### Added\n- Something new,\n  over two lines.\n\n### Fixed\n- Another bug.\n")
    new = release_info.prepare("auto", "2027-01-02", root=repo)
    major, minor, _ = before.split(".")
    assert new == f"{major}.{int(minor) + 1}.0"
    assert release_info.version(repo) == new
    assert release_info.package_version(repo) == new
    assert f"Current version: **{new}**" in (repo / "README.md").read_text(encoding="utf-8")
    # One heading per section, Added first, notes in fragment order.
    assert release_info.notes(new, repo) == (
        "### Added\n- Something new,\n  over two lines.\n\n### Fixed\n- A bug.\n- Another bug.")
    changelog = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert changelog.index(f"## [{new}] - 2027-01-02") < changelog.index(previous)
    assert changelog.startswith("# Changelog")
    # The fragments are gone, the folder's README stays.
    assert [f.name for f in (repo / "changes").iterdir()] == ["README.md"]
    assert release_info.problems(repo) == []
    assert release_info.prepare(root=repo) is None


def test_prepare_also_releases_legacy_unreleased_notes(repo):
    path = repo / "CHANGELOG.md"
    text = path.read_text(encoding="utf-8").replace("## [Unreleased]\n", "")
    first = text.index("\n## [")
    path.write_text(text[:first] + "\n## [Unreleased]\n\n### Fixed\n- Old style note.\n" + text[first:],
                    encoding="utf-8")
    add_fragment(repo, "new.md", "### Changed\n- New style note.\n")
    new = release_info.prepare("auto", "2027-01-02", root=repo)
    assert release_info.notes(new, repo) == "### Changed\n- New style note.\n\n### Fixed\n- Old style note."
    changelog = path.read_text(encoding="utf-8")
    assert "\n## [Unreleased]" not in changelog
    assert changelog.count(f"## [{new}]") == 1


def test_prepare_without_notes_does_nothing(repo):
    before = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    assert release_info.prepare(root=repo) is None
    assert (repo / "CHANGELOG.md").read_text(encoding="utf-8") == before


@pytest.mark.parametrize("body,problem", [
    ("- no heading\n", "before the first"),
    ("### Improved\n- x\n", "unknown section"),
    ("## [1.0.0]\n### Fixed\n- x\n", "not allowed"),
    ("### Fixed\n\n", "no notes under it"),
    ("", "no notes"),
])
def test_bad_fragments_are_reported(repo, body, problem):
    add_fragment(repo, "bad.md", body)
    assert any(p.startswith("changes/bad.md") and problem in p for p in release_info.problems(repo))


def test_fragments_in_this_repository_are_valid():
    for f in release_info.fragment_files():
        assert release_info.parse_notes(f.read_text(encoding="utf-8"))[1] == [], f.name


def git(root, *args):
    import subprocess
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout


@pytest.fixture
def git_repo(repo):
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "Release v0.1.0")
    git(repo, "tag", "v0.1.0")
    return repo


def merge_pr(root, number, title, files):
    git(root, "checkout", "-q", "-b", f"pr{number}")
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "work")
    git(root, "checkout", "-q", "main")
    git(root, "merge", "-q", "--no-ff", f"pr{number}", "-m",
        f"Merge pull request #{number} from someone/pr{number}\n\n{title}")


def test_code_merged_without_notes_is_still_released(git_repo):
    merge_pr(git_repo, 81, "Fix the Raid-Helper import", {"redbot/raid.py": "x = 1\n"})
    merge_pr(git_repo, 83, "README typo", {"README.md": "typo fixed\n"})
    merge_pr(git_repo, 84, "Add a feature", {"redbot/f.py": "y = 1\n", "changes/f.md": "### Added\n- Feature.\n"})
    assert release_info.auto_notes(git_repo) == "### Changed\n- Fix the Raid-Helper import (#81)"
    new = release_info.prepare("auto", "2027-01-02", root=git_repo)
    assert release_info.notes(new, git_repo) == (
        "### Added\n- Feature.\n\n### Changed\n- Fix the Raid-Helper import (#81)")


def test_notes_only_follow_up_replaces_the_generated_line(git_repo):
    merge_pr(git_repo, 81, "Fix the Raid-Helper import", {"redbot/raid.py": "x = 1\n"})
    merge_pr(git_repo, 82, "Notes for 81", {"changes/raid.md": "### Fixed\n- Raid-Helper.\n"})
    assert release_info.auto_notes(git_repo) == ""


def test_readme_only_merge_releases_nothing(git_repo):
    merge_pr(git_repo, 83, "README typo", {"README.md": "typo fixed\n"})
    assert release_info.prepare(root=git_repo) is None


def test_pr_changing_code_without_notes_fails(git_repo):
    git(git_repo, "checkout", "-q", "-b", "feature")
    (git_repo / "redbot" / "x.py").write_text("x = 1\n", encoding="utf-8")
    git(git_repo, "add", "-A")
    git(git_repo, "commit", "-qm", "code")
    assert any("adds no release notes" in p for p in release_info.pr_problems("main", git_repo))
    release_info_notes = git_repo / "changes" / "x.md"
    release_info_notes.parent.mkdir(exist_ok=True)
    release_info_notes.write_text("### Fixed\n- X.\n", encoding="utf-8")
    git(git_repo, "add", "-A")
    git(git_repo, "commit", "-qm", "notes")
    assert release_info.pr_problems("main", git_repo) == []
