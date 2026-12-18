### Changed
- **Release notes no longer cause merge conflicts** (Dominik): each pull request now adds its notes as its own small
  file in `changes/` instead of editing `CHANGELOG.md`. On release, the files are merged into one version section of
  `CHANGELOG.md` and deleted; there is still one changelog and one GitHub release per version. The tests now fail a
  pull request that writes notes into `CHANGELOG.md`, and warn when code changes come without notes.
