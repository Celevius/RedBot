### Fixed
- **Raid-Helper import**: `/redbot events raid-helper` failed with "Raid-Helper answered with error 404" because
  RedBot used Raid-Helper's old v3 API. It now uses the current v4 API (v3 only as a fallback), fetches the
  sign-ups of each event separately when the event list doesn't include them, and shows Raid-Helper's own reason
  with an error. A failed key check is now also written to the bot log.
