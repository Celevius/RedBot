### Changed
- **Release notes always come with the code** (Dominik): the Tests check now fails a pull request that changes code
  without adding a notes file in `changes/`, so notes are never added in a separate pull request. If code is merged
  without notes anyway, the release still goes out, with a line made from the pull request's title.
