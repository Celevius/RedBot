"""Release helper. The version is set only at release time, never in pull requests.

Pull requests never edit CHANGELOG.md. Each one adds its notes as a small file of its own in changes/
(e.g. changes/steam-sale-adverts.md), so pull requests worked on at the same time never edit the same lines.
When they are merged, the Release workflow runs `prepare`, which merges every file in changes/ into one new
version section of CHANGELOG.md, deletes the files, and then tags and releases that version.

Usage:
  python scripts/release_info.py version              -> prints the current version, e.g. 0.2.0
  python scripts/release_info.py notes [VERSION]      -> prints that version's CHANGELOG section
  python scripts/release_info.py pending             -> prints the notes the next release would get (including
                                                         lines made from PR titles for code merged without notes)
  python scripts/release_info.py check                -> fails if version files, the CHANGELOG or a file in
                                                         changes/ is inconsistent
  python scripts/release_info.py check-pr BASE_REF    -> like check, and fails if the PR changed the version or
                                                         wrote notes into CHANGELOG.md compared to BASE_REF
                                                         (e.g. origin/main), or changed code without adding notes
  python scripts/release_info.py prepare [--bump auto|patch|minor|major] [--date YYYY-MM-DD]
                                                      -> if there are notes (changes/ files, or code merged
                                                         without notes since the last tag): picks the next
                                                         version, merges
                                                         the notes into CHANGELOG.md under it, deletes the
                                                         files and updates every version file. Prints the new
                                                         version (nothing if there are no notes).
"""

from __future__ import annotations

import datetime as dt
import re
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHANGES_DIR = "changes"
# A pull request that changes any of these must add release notes in changes/ (README/tests/docs alone need none).
CODE_PATHS = ("redbot/", "scripts/", "Dockerfile", "docker-compose", "requirements", "pyproject.toml")
# Legacy: notes used to be written under this heading in CHANGELOG.md. They are still released if present,
# but pull requests may no longer add any (that is what made parallel pull requests collide).
UNRELEASED = "## [Unreleased]"
# Order of the sections in a release. Unknown "### ..." headings are rejected by `check`.
SECTIONS = ("Added", "Changed", "Deprecated", "Removed", "Fixed", "Security")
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


def fragment_files(root: Path = ROOT) -> list[Path]:
    """The note files in changes/, oldest first (by the commit that added them, then by name).

    README.md and files starting with "." or "_" are not notes.
    """
    folder = root / CHANGES_DIR
    if not folder.is_dir():
        return []
    files = [f for f in folder.glob("*.md")
             if f.name.lower() != "readme.md" and not f.name.startswith((".", "_"))]

    def added_at(f: Path) -> int:
        try:
            out = subprocess.run(["git", "log", "--diff-filter=A", "--format=%ct", "--", str(f.relative_to(root))],
                                 cwd=root, capture_output=True, text=True, encoding="utf-8", check=True).stdout.split()
            return int(out[-1]) if out else 2**62  # not committed yet: last
        except (OSError, subprocess.CalledProcessError, ValueError):
            return 2**62

    return sorted(files, key=lambda f: (added_at(f), f.name))


def parse_notes(text: str) -> tuple[dict[str, list[str]], list[str]]:
    """Split notes into {section: lines}, keeping the order sections first appear. Also returns problems."""
    sections: dict[str, list[str]] = {}
    found: list[str] = []
    current = None
    for line in text.strip().splitlines():
        heading = re.match(r"^###\s+(.+?)\s*$", line)
        if heading:
            current = heading.group(1)
            if current not in SECTIONS:
                found.append(f"unknown section '### {current}' (use {', '.join('### ' + s for s in SECTIONS)})")
            sections.setdefault(current, [])
        elif re.match(r"^#{1,2}\s", line):
            found.append(f"heading '{line.strip()}' is not allowed, only '### Added', '### Fixed', ...")
        elif current is None:
            if line.strip():
                found.append("text before the first '### Added' / '### Changed' / ... heading")
        else:
            sections[current].append(line)
    for name, lines in sections.items():
        while lines and not lines[-1].strip():
            lines.pop()
        while lines and not lines[0].strip():
            lines.pop(0)
        if not lines:
            found.append(f"'### {name}' has no notes under it")
    if not sections and not found:
        found.append("no notes (add e.g. '### Fixed' and a '- ...' line under it)")
    return sections, found


def merge_notes(texts: list[str]) -> str:
    """Merge several note texts into one: one heading per section, in SECTIONS order, notes in the given order."""
    merged: dict[str, list[str]] = {}
    for text in texts:
        sections, _ = parse_notes(text)
        for name, lines in sections.items():
            if lines:
                merged.setdefault(name, []).extend(lines)
    order = [s for s in SECTIONS if s in merged] + [s for s in merged if s not in SECTIONS]
    return "\n\n".join(f"### {name}\n" + "\n".join(merged[name]) for name in order)


def is_code(path: str) -> bool:
    """Files that change what runs on the server (a change to them needs release notes)."""
    return path.startswith(CODE_PATHS)


def _adds_notes(rows: list[list[str]]) -> bool:
    return any(r[0][:1] in ("A", "M") and r[-1].startswith(f"{CHANGES_DIR}/")
               and not r[-1].lower().endswith("readme.md") for r in rows) \
        or any(r[-1] == "CHANGELOG.md" for r in rows)


def _name_status(root: Path, *revs: str) -> list[list[str]]:
    return [line.split("\t") for line in _git(root, "diff", "--name-status", *revs).splitlines() if line.strip()]


def auto_notes(root: Path = ROOT) -> str:
    """Notes for merged code changes that came without release notes, made from their pull request titles.

    Safety net, so a forgotten notes file never needs a second pull request: every pull request merged since
    the last release tag that changed code but added no file in changes/ gets a line from its title.
    Returns "" outside a git repository or when there is nothing to add.
    """
    try:
        tag = _git(root, "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*", "HEAD").strip()
        log = _git(root, "log", "--first-parent", "--format=%H%x1f%P%x1f%s%x1f%b%x1e", f"{tag}..HEAD")
    except (OSError, subprocess.CalledProcessError):
        return ""
    lines = []
    for entry in reversed([e.strip("\n") for e in log.split("\x1e") if e.strip()]):
        sha, parents, subject, body = (entry.split("\x1f") + ["", "", "", ""])[:4]
        if re.match(r"Release v\d", subject):
            continue
        parent = parents.split()[0] if parents.split() else None
        if not parent:
            continue
        rows = _name_status(root, parent, sha)
        has_code = any(is_code(r[-1]) for r in rows)
        if _adds_notes(rows) and not has_code:
            lines = []  # a notes-only follow-up already describes the earlier changes
            continue
        if not has_code or _adds_notes(rows):
            continue
        merge = re.match(r"Merge pull request #(\d+)", subject)
        if merge:
            title = (body.strip().splitlines() or [subject])[0].strip()
            lines.append(f"- {title} (#{merge.group(1)})")
        else:
            lines.append(f"- {subject.strip()}")
    return "### Changed\n" + "\n".join(lines) if lines else ""


def pending_notes(root: Path = ROOT, auto: bool = True) -> str:
    """Everything the next release would contain: legacy [Unreleased] notes, the files in changes/, and
    (with auto) lines for merged code changes that came without notes."""
    texts = []
    legacy = unreleased_notes(_read("CHANGELOG.md", root))
    if legacy:
        texts.append(legacy)
    texts += [f.read_text(encoding="utf-8") for f in fragment_files(root)]
    generated = auto_notes(root) if auto else ""
    if generated:
        texts.append(generated)
    return merge_notes(texts)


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
    """Release the notes in changes/ as a new version. Returns the new version, or None if nothing to release."""
    pending = pending_notes(root)
    if not pending:
        return None
    current = version(root)
    new = next_version(current, bump, pending)
    date = date or dt.date.today().isoformat()

    changelog = _read("CHANGELOG.md", root)
    # Drop the legacy Unreleased section (its notes are part of `pending`).
    changelog = re.sub(rf"^{re.escape(UNRELEASED)}[^\n]*\n.*?(?=^## \[|\Z)", "", changelog, count=1,
                       flags=re.S | re.M)
    section = f"## [{new}] - {date}\n\n{pending}\n\n"
    first = re.search(r"^## \[", changelog, re.M)
    if first:
        changelog = changelog[:first.start()] + section + changelog[first.start():]
    else:
        changelog = changelog.rstrip("\n") + "\n\n" + section
    _write("CHANGELOG.md", changelog.rstrip("\n") + "\n", root)
    for f in fragment_files(root):
        f.unlink()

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
    for f in fragment_files(root):
        _, bad = parse_notes(f.read_text(encoding="utf-8"))
        found += [f"{CHANGES_DIR}/{f.name}: {p}" for p in bad]
    return found


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8", check=True).stdout


def pr_problems(base_ref: str, root: Path = ROOT) -> list[str]:
    found = problems(root) + missing_notes(base_ref, root)
    base = _git(root, "show", f"{base_ref}:pyproject.toml")
    if version_from_pyproject(base) != version(root):
        found.append(f"This pull request changes the version ({version_from_pyproject(base)} -> {version(root)}). "
                     f"Leave the version alone and add your notes as a new file in {CHANGES_DIR}/; "
                     "the version is set automatically when the pull request is merged.")
    base_changelog = _git(root, "show", f"{base_ref}:CHANGELOG.md")
    if (unreleased_notes(_read("CHANGELOG.md", root)) or "") != (unreleased_notes(base_changelog) or ""):
        found.append(f"This pull request writes notes into CHANGELOG.md. Put them in a new file in {CHANGES_DIR}/ "
                     f"instead (e.g. {CHANGES_DIR}/my-change.md with a '### Fixed' heading and '- ...' lines), so "
                     "pull requests worked on at the same time don't collide. See changes/README.md.")
    return found


def missing_notes(base_ref: str, root: Path = ROOT) -> list[str]:
    """Code changed but no notes file added: fails the pull request (README/test-only changes need none)."""
    try:
        rows = _name_status(root, f"{base_ref}...HEAD")
    except (OSError, subprocess.CalledProcessError):
        return []
    code = [r[-1] for r in rows if is_code(r[-1]) and r[-1] not in ("pyproject.toml",)]
    if code and not _adds_notes(rows):
        return [f"This pull request changes code ({code[0]}{' ...' if len(code) > 1 else ''}) but adds no release "
                f"notes. Add a file in {CHANGES_DIR}/ to THIS pull request (see changes/README.md); "
                "never a separate pull request just for notes."]
    return []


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
    elif cmd == "pending":
        print(pending_notes())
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
