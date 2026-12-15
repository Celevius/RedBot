# Changelog

All notable changes to RedBot are listed here. Versions follow [Semantic Versioning](https://semver.org/)
and each release is tagged in git as `vX.Y.Z`.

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
- Game icons and store links are looked up on Steam. Games not on Steam use the artwork Discord shows for the
  activity, and admins can set any icon with `/board game-icon`.
- Admin commands: `/board channel`, `/board refresh`, `/board game-icon`.
- SQLite storage, Dockerfile and tests.
