"""Release helper. The version is set only at release time, never in pull requests.

Pull requests add their notes under "## [Unreleased]" in CHANGELOG.md. When they are merged, the Release
workflow runs `prepare`, which turns those notes into a numbered version, and then tags and releases it.

Usage:
  python scripts/release_info.py version              -> prints the current version, e.g. 0.2.0
  python scripts/release_info.py notes [VERSION]      -> prints that version's CHANGELOG section
  python scripts/release_info.py check                -> fails if version files or the CHANGELOG are inconsistent
  python scripts/release_info.py check-pr BASE_REF    -> like check, and fails if the PR changed the version
                                                         compared to BASE_REF (e.g. origin/main)
  python scripts/release_info.py prepare [--bump auto|patch|minor|major] [--date YYYY-MM-DD]
                                                      -> if "## [Unreleased]" has notes: picks the next version,
                                                         moves the notes under it and updates every version
                                                         file. Prints the new version (nothing if no notes).
"""

from __future__ import annotations

import datetime as dt
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UNRELEASED = "## [Unreleased]"
# Minor bump when something new is added or removed; fixes and changes alone are a patch.
MINOR_SECTIONS = ("### Added", "### Removed")


def _read(rel: str, root: Path = ROOT) -> str:
    return (root / rel).read_text(encoding="utf-8")


def _write(rel: str, text: str, root: Path = ROOT) -> None:
    (root / rel).write_text(text, encoding="utf-8", newline="\n")


def version_from_pyproject(text: str) -> str:
    return tomllib.loads(text)["project"]["version"]


def version(root: Path = ROOT) -> str:
    return version_from_pyproject(_read("pyproject.toml", root))


def _section(text: str, heading_re: str) -> str | None:
    match = re.search(rf"^{heading_re}[^\n]*\n(.*?)(?=^## \[|\Z)", text, re.S | re.M)
    return match.group(1).strip() if match else None


def notes(ver: str, root: Path = ROOT) -> str | None:
    return _section(_read("CHANGELOG.md", root), rf"## \[{re.escape(ver)}\]")


def unreleased_notes(changelog: str) -> str | None:
    """The notes under "## [Unreleased]", or None if there is no such section. Empty string if no notes."""
    return _section(changelog, re.escape(UNRELEASED))


def package_version(root: Path = ROOT) -> str | None:
    match = re.search(r'__version__\s*=\s*"([^"]+)"', _read("redbot/__init__.py", root))
    return match.group(1) if match else None


def next_version(current: str, bump: str, notes_text: str) -> str:
    major, minor, patch = (int(p) for p in current.split("."))
    if bump == "auto":
        bump = "minor" if any(s in notes_text for s in MINOR_SECTIONS) else "patch"
    if bump == "major":
        return f"{major + 1}.0.0"
    if bump == "minor":
        return f"{major}.{minor + 1}.0"
    if bump == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ValueError(f"unknown bump {bump!r}")


def prepare(bump: str = "auto", date: str | None = None, root: Path = ROOT) -> str | None:
    """Release the Unreleased notes as a new version. Returns the new version, or None if nothing to release."""
    changelog = _read("CHANGELOG.md", root)
    pending = unreleased_notes(changelog)
    if not pending:
        return None
    current = version(root)
    new = next_version(current, bump, pending)
    date = date or dt.date.today().isoformat()

    # Keep an empty Unreleased section on top for the next pull requests.
    changelog = changelog.replace(UNRELEASED, f"{UNRELEASED}\n\n## [{new}] - {date}", 1)
    _write("CHANGELOG.md", changelog, root)

    pyproject = _read("pyproject.toml", root)
    _write("pyproject.toml", re.sub(r'(?m)^version = "[^"]+"', f'version = "{new}"', pyproject, count=1), root)

    init = _read("redbot/__init__.py", root)
    _write("redbot/__init__.py", re.sub(r'__version__\s*=\s*"[^"]+"', f'__version__ = "{new}"', init), root)

    readme = _read("README.md", root)
    _write("README.md", re.sub(r"Current version: \*\*[^*]+\*\*", f"Current version: **{new}**", readme), root)
    return new


def problems(root: Path = ROOT) -> list[str]:
    found = []
    ver = version(root)
    if package_version(root) != ver:
        found.append(f"redbot/__init__.py says {package_version(root)}, pyproject.toml says {ver}")
    if notes(ver, root) is None:
        found.append(f"CHANGELOG.md has no '## [{ver}]' section")
    if unreleased_notes(_read("CHANGELOG.md", root)) is None:
        found.append(f"CHANGELOG.md has no '{UNRELEASED}' section (new notes go there)")
    return found


def pr_problems(base_ref: str, root: Path = ROOT) -> list[str]:
    found = problems(root)
    base = subprocess.run(["git", "show", f"{base_ref}:pyproject.toml"], cwd=root, capture_output=True,
                          text=True, check=True).stdout
    if version_from_pyproject(base) != version(root):
        found.append(f"This pull request changes the version ({version_from_pyproject(base)} -> {version(root)}). "
                     f"Leave the version alone and add notes under '{UNRELEASED}' in CHANGELOG.md; "
                     "the version is set automatically when the pull request is merged.")
    return found


def _report(found: list[str]) -> int:
    for p in found:
        print(f"::error::{p}")
    if found:
        return 1
    print(f"Version {version()} is consistent")
    return 0


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "check"
    args = argv[1:]
    if cmd == "version":
        print(version())
    elif cmd == "notes":
        ver = args[0] if args else version()
        body = notes(ver)
        if body is None:
            print(f"CHANGELOG.md has no section for {ver}", file=sys.stderr)
            return 1
        print(body)
    elif cmd == "check":
        return _report(problems())
    elif cmd == "check-pr":
        if not args:
            print("check-pr needs a base ref, e.g. origin/main", file=sys.stderr)
            return 2
        return _report(pr_problems(args[0]))
    elif cmd == "prepare":
        opts = dict(zip(args[::2], args[1::2]))
        new = prepare(opts.get("--bump", "auto"), opts.get("--date"))
        if new:
            print(new)
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
