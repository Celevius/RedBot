"""Print release info for the current version.

Usage:
  python scripts/release_info.py version   -> prints e.g. 0.1.0 (from pyproject.toml)
  python scripts/release_info.py notes     -> prints that version's section of CHANGELOG.md
  python scripts/release_info.py check     -> fails if versions disagree or the changelog entry is missing
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]


def notes(ver: str) -> str | None:
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    match = re.search(rf"^## \[{re.escape(ver)}\][^\n]*\n(.*?)(?=^## \[|\Z)", text, re.S | re.M)
    return match.group(1).strip() if match else None


def package_version() -> str | None:
    text = (ROOT / "redbot" / "__init__.py").read_text(encoding="utf-8")
    match = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return match.group(1) if match else None


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    ver = version()
    if cmd == "version":
        print(ver)
    elif cmd == "notes":
        body = notes(ver)
        if body is None:
            print(f"CHANGELOG.md has no section for {ver}", file=sys.stderr)
            return 1
        print(body)
    elif cmd == "check":
        problems = []
        if package_version() != ver:
            problems.append(f"redbot/__init__.py says {package_version()}, pyproject.toml says {ver}")
        if notes(ver) is None:
            problems.append(f"CHANGELOG.md has no '## [{ver}]' section")
        for p in problems:
            print(f"::error::{p}")
        if problems:
            return 1
        print(f"Version {ver} is consistent")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
