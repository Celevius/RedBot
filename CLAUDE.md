# Notes for AI coding agents

Follow [CONTRIBUTING.md](CONTRIBUTING.md). The rules that matter most:

- **Never edit `CHANGELOG.md` and never change the version** (`pyproject.toml`, `redbot/__init__.py`, the README's
  "Current version" line). The Release workflow does that on merge, and CI fails pull requests that do it.
- **Add release notes as one new file in `changes/` in the SAME pull request as the code** (see
  `changes/README.md`), e.g. `changes/<topic>.md` with `### Added` / `### Changed` / `### Fixed` / `### Removed`
  and `- ...` lines. Pick a file name no other open pull request uses. Never open a second pull request just for
  notes or README updates; CI fails code pull requests without a notes file.
- **Update the README** for every behaviour change, only in the sections the change is about.
- Never push tags yourself; the Release workflow creates `vX.Y.Z` tags and GitHub releases.
- Run `pytest -q` before pushing. Features must not use other modules' private attributes
  (`tests/test_integration.py` checks this).
