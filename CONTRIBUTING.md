# Contributing to RedBot

## Checklist for every pull request

1. **Start from the newest `main`** (`git pull`). The release commit changes `main` after every merge.
2. **Release notes go in a new file in [changes/](changes/README.md), in the same pull request as the code**,
   never in `CHANGELOG.md` and never in a separate pull request. Name it after your change
   (e.g. `changes/steam-sale-adverts.md`) and use `### Added`, `### Changed`, `### Fixed` or `### Removed` headings
   with `- ...` lines. One file per pull request; README-, test- or docs-only changes need none.
3. **Don't change the version** (`pyproject.toml`, `redbot/__init__.py`, "Current version" in the README).
   The Release workflow sets it, writes `CHANGELOG.md`, tags `vX.Y.Z` and publishes the GitHub release on merge.
4. **Keep the README up to date** for what your change does (commands, setup, behaviour). Only touch the sections
   your change is about, so parallel pull requests don't collide.
5. **Run the tests**: `pip install -e ".[dev]"` and `pytest -q`. Host scripts (`.ps1`) must parse on Windows
   PowerShell 5.1: save them as UTF-8 **with BOM** when they contain non-ASCII text.

`python scripts/release_info.py check-pr origin/main` runs the same release checks as CI:
it fails if the version changed, if notes were written into `CHANGELOG.md`, if a file in `changes/` is malformed,
or if code changed without a notes file. If code is merged without notes anyway, the release still goes out with a
line made from the pull request title, so a follow-up pull request is never needed.

## Why notes are files

Pull requests that are worked on at the same time used to add their notes at the same spot in `CHANGELOG.md`
and kept getting merge conflicts. A file per pull request can't conflict with another pull request's file.
The release merges all of them into one version section, so there is still one changelog and one release per version.
