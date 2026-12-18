### Added
- **Raid-Helper events in the event calendar**: with `/redbot events raid-helper api_key:<key>` (the server's
  Raid-Helper API key, checked before saving and stored encrypted), events posted with the Raid-Helper bot show
  up in RedBot's event calendar automatically. Their cards show who signed up in Raid-Helper and a
  **Sign up in Raid-Helper** button that opens the Raid-Helper post; sign-ups, changes and cancelling stay in
  Raid-Helper. RedBot checks every 5 minutes and right after Raid-Helper posts or an imported post changes.
  Events deleted in Raid-Helper leave the calendar. Options: only one channel, a game picture, or `stop:True`.
