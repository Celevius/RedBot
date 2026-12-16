# Changelog

All notable changes to RedBot are listed here. Versions follow [Semantic Versioning](https://semver.org/)
and each release is tagged in git as `vX.Y.Z`.

## [0.1.1] - 2026-12-16

### Added
- App icon for the Discord application and bot avatar, in three designs (bot, controller, signal) as SVG source
  plus 1024 px and 512 px PNGs in `assets/icon/`, with a preview of how they look as round Discord avatars.
  The bot design is the default and is shown in the README.

### Fixed
- `pip install -e .` no longer fails when the repo has non-code folders next to `redbot/` (package discovery is now limited to `redbot`).

## [0.1.0] - 2026-12-15

First release: the "now playing" board.

### Added
- `/playing` lets members post the game they're playing, optionally with a note and a
  "looking for players" flag. Game names autocomplete from games already known to the bot.
- Entries expire automatically after a few hours (default 3, members can pick 1-12) so the board doesn't go stale.
- `/stop-playing` removes your entry.
- Automatic detection: games shown in a member's Discord status ("Playing ...") are added and removed
  automatically. Typed entries always win over detected ones. Members can opt out with `/auto-detect`.
- Board channel with one message per game: game icon, everyone playing it, who is looking for players
  (listed first and highlighted in orange) and since when. Updated in batches, every 60 seconds by default.
- Game icons work for games outside Steam too: they come from Discord's own list of detectable games
  (Riot, Battle.net, Epic, EA, ...), then the Steam store (which also adds a store link), then the artwork in the
  member's activity. Admins can set any icon with `/board game-icon`.
- Short names and aliases ("LoL", "CS2") are mapped to the official name, so typed and detected entries share a card.
- Admin commands: `/board channel`, `/board refresh`, `/board game-icon`.
- SQLite storage, Dockerfile, docker-compose.yml and tests.
- Windows Server support: a native Windows container image (`Dockerfile.windows`, Server 2019/2022/2025) with
  a deploy script that picks the matching base image, plus a Docker-free option that runs the bot as a
  scheduled task (`scripts/windows/`).
- Optional `LOG_FILE` setting: writes the log to a file that is rotated at 10 MB.
- GitHub Actions: tests on every PR, and automatic tag + GitHub release from this changelog when a new version lands on `main`.
