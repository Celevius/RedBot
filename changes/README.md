# Release notes waiting for the next release

Every pull request that changes the bot adds **one new file** here with its release notes, instead of editing
`CHANGELOG.md`. Because each pull request writes its own file, pull requests worked on at the same time never edit
the same lines, so they don't get merge conflicts over the changelog.

When a pull request is merged, the **Release** workflow merges every file in this folder into one new
`## [x.y.z] - date` section of `CHANGELOG.md`, deletes the files, and creates the tag and the GitHub release.
There is still one changelog and one GitHub release per version.

## How to add notes

1. Create `changes/<short-topic>.md`, named after your change, e.g. `changes/steam-sale-adverts.md`.
   Use a name no other open pull request uses (your branch's topic is a good choice).
2. Write the notes under one or more of these headings, exactly as they should appear in the changelog:
   `### Added`, `### Changed`, `### Deprecated`, `### Removed`, `### Fixed`, `### Security`.

```markdown
### Added
- **Steam sale adverts on the board**: ...

### Fixed
- The Blackboard notes all have the same width.
```

- *Added* or *Removed* makes the next release a minor version (0.27.0), anything else a patch (0.26.1).
- Don't put anything before the first `###` heading, and no `#` / `##` headings.
- Need to fix a note before the release? Edit your file in a follow-up pull request. After the release, the notes
  live in `CHANGELOG.md`.
- README-only changes need no file. Then nothing is released.

`python scripts/release_info.py pending` shows the notes the next release would get, and
`python scripts/release_info.py check` checks the files in this folder.
