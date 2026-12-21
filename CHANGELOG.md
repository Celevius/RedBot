# Changelog

All notable changes to RedBot are listed here. Versions follow [Semantic Versioning](https://semver.org/)
and each release is tagged in git as `vX.Y.Z`.

Pull requests don't edit this file: each one adds its notes as a small file in [changes/](changes/README.md),
and the release merges them in here when it sets the version number (see "Releases" in the README).

## [0.29.1] - 2026-12-21

### Changed
- **The activity recap is no longer a silent post**: members get a notification for a new recap like for any other
  message in the channel. It still pings nobody (names stay clickable without @mentions).
- **New game server cards are no longer silent posts**: when a server card (or the servers channel header) is
  posted for the first time, members get a notification. Status changes and reordering are still edits and notify
  nobody.

## [0.29.0] - 2026-12-19

### Added
- **Prices from more stores**: board cards and Blackboard notes compare Steam, GOG and the Microsoft Store and show
  the best price in € and £ with a link to the store (`💶 Best price: -35% 19,49€ · £16.24 at GOG · Steam 29,99€`).
  No API key needed. Games that aren't on Steam get GOG / Microsoft Store prices too.
- **💶 All prices (N)** button: a private list of every store with its price, the old price during a sale and a
  link. Stores without a price are never shown.
- `/redbot prices store-link game store [url] [hide]`: set the right store page for a game (e.g. another edition)
  or hide a store for it.

### Changed
- The board shows a game's price all the time, not only during a Steam sale. The sale badge on the picture names the
  cheapest store (e.g. **-35% at GOG**); the separate "-50% on Steam" button is replaced by the store link in the
  price line and **All prices**.

## [0.28.2] - 2026-12-19

### Changed
- **Release notes always come with the code** (Dominik): the Tests check now fails a pull request that changes code
  without adding a notes file in `changes/`, so notes are never added in a separate pull request. If code is merged
  without notes anyway, the release still goes out, with a line made from the pull request's title.

## [0.28.1] - 2026-12-19

### Fixed
- **Raid-Helper import**: `/redbot events raid-helper` failed with "Raid-Helper answered with error 404" because
  RedBot used Raid-Helper's old v3 API. It now uses the current v4 API (v3 only as a fallback), fetches the
  sign-ups of each event separately when the event list doesn't include them, and shows Raid-Helper's own reason
  with an error. A failed key check is now also written to the bot log.

## [0.28.0] - 2026-12-18

### Added
- **Raid-Helper events in the event calendar**: with `/redbot events raid-helper api_key:<key>` (the server's
  Raid-Helper API key, checked before saving and stored encrypted), events posted with the Raid-Helper bot show
  up in RedBot's event calendar automatically. Their cards show who signed up in Raid-Helper and a
  **Sign up in Raid-Helper** button that opens the Raid-Helper post; sign-ups, changes and cancelling stay in
  Raid-Helper. RedBot checks every 5 minutes and right after Raid-Helper posts or an imported post changes.
  Events deleted in Raid-Helper leave the calendar. Options: only one channel, a game picture, or `stop:True`.

## [0.27.4] - 2026-12-18

### Changed
- **Event calendar picture is now a day list**: one full-width row per day (this week and next) instead of seven
  narrow day tiles per row. Each event fits on one line with its time, the whole game name and how many are going,
  and all text is about 50% bigger, so nothing is cut off on PC any more (Discord shows the picture only about
  565 pixels wide). Today, NOW, FULL, "+N more" and the gold Nice Day stay as before.
- The calendar picture's title is now the month ("December 2026"); the day rows show only weekday and day number
  ("SAT 19" instead of "19.12."). When the two weeks reach into the next month, that month gets its own heading.

## [0.27.3] - 2026-12-18

### Changed
- **Games without any artwork show a confused 69**: instead of a dark banner with the game's name, board cards and
  Blackboard notes for games with no picture now show an animated "69" with eyes, arms and legs that looks left and
  right and then shrugs with question marks. It ships with the bot, is drawn at the cards' usual size (about
  360 KB) so every card stays equally wide, and keeps moving with a sale badge or on a Blackboard note. The game's
  name is still in the card's heading.

## [0.27.2] - 2026-12-18

### Changed
- **README: updates are installed by hand** (Dominik): the Windows setup now installs only the health alerts
  (`install-host-tasks.ps1 -NoAutoUpdate`) and shows the manual update steps (`git pull` + `docker-deploy.ps1`).
  The auto-updater is still documented as optional.
- **Shorter sale badge on the board** (Dominik): the red badge in a game card's picture now says just "-50%", like
  the Blackboard notes. The price line and the "🏷️ -50% on Steam" store button stay as they were.

## [0.27.1] - 2026-12-18

### Changed
- **Release notes no longer cause merge conflicts** (Dominik): each pull request now adds its notes as its own small
  file in `changes/` instead of editing `CHANGELOG.md`. On release, the files are merged into one version section of
  `CHANGELOG.md` and deleted; there is still one changelog and one GitHub release per version. The tests now fail a
  pull request that writes notes into `CHANGELOG.md`, and warn when code changes come without notes.

## [0.27.0] - 2026-12-18

### Added
- **Steam sale adverts on the board** (Dominik picked design 2 from the mockups): while a game on the board is on
  sale on Steam, its card gets a red "-50% on Steam" badge in the picture, a price line in € and £ with the old
  price, and a "🏷️ -50% on Steam" button to the store page. Prices are refreshed in the background (two games per
  board refresh, each game every 6 hours), so the board never waits for Steam.
- **Blackboard notes are all the same width** (Dominik picked design B): every note gets a flat 1200x300 picture
  strip of the game, with a red "-50%" badge during a Steam sale. The blackboard channel now also needs the
  **Attach Files** permission (already in the invite link); without it notes show the small picture as before.

## [0.26.0] - 2026-12-18

### Added
- **`/nice`: the Nice hall of fame** (Dominik picked design A from the mockups): a private gold leaderboard of
  every member's nice awards, most first, with each member's latest award and your own count. Says "Nothing to
  see here." when an admin switched the easter eggs off.

## [0.25.1] - 2026-12-18

### Changed
- **No more „German“ quotation marks** (Dominik). Notes on Blackboard notes, events (calendar, event card, journal,
  reminders), release calendar cards and game server names are shown as plain text after the 📝, without quotes.

## [0.25.0] - 2026-12-18

### Added
- **69 easter eggs ("nice.")** for the Redemption vibe (Dominik picked design C from the mockups):
  - **Nice award in the recap:** a gold card with a 69 medal under the poster lists members who played exactly
    69 h in the period, crossed 69 h (or 690 h) in one game all time, or started their 69th (690th) game session.
    Each award is given once per member and reason. Names are clickable but nobody is pinged. When the whole server
    played 69 h, the poster's PLAYED number turns gold.
  - **/stats:** "(nice)" after any time that reads 69; `/stats member:` shows the member's collected nice awards.
  - **Event calendar:** 6 September (6.9.) is a gold Nice Day tile.
  - **Blackboard:** "nice price" tag for a Steam sale of -69 % or a price ending in 69 cents, and a gold frame
    on the 69th note ever pinned on the server.
  - **Events:** gold frame on the server's 69th planned event.
  - **Game servers:** gold frame and "nice." when a server has exactly 6 / 9 players.
  - **`/redbot easter-eggs on:False`** switches all of it off (on by default).

## [0.24.1] - 2026-12-18

### Changed
- **Blackboard: the player count is typed and optional** (Dominik): no dropdown any more. Type a number (2-50, you
  included) or leave it empty for "any number welcome"; such a note shows "3 in" and can be planned any time. A typo
  gets a **Fix it** button that reopens the form filled in.

## [0.24.0] - 2026-12-18

### Added
- **Blackboard** (Dominik picked design A from the mockups): "I'd like to play X, who's in?" notes in their own
  channel (`/redbot blackboard channel`). **📌 Pin a note** asks for the game, roughly when, how many players and a
  note. Each note is its own message, posted normally so members are notified (Dominik), and the **📌 Pin a note**
  button is moved below every new note so it's always at the bottom. Notes show who's in (2 of 4), turn green when
  there are enough players, and show the **Steam price in € and £**, with discount and old price during a sale.
  Buttons: **✋ I'm in**, **📅 Plan event** (opens the event date picker; everyone who's in is signed up as Going
  and gets a DM, the note comes off), **Leave**, **🗑️ Remove** (whoever pinned it and admins), **📋 My notes**.
  Whoever pinned a note gets a DM when someone joins it (Dominik), so they can talk and start playing.
  Notes come off by themselves after 21 days.

### Changed
- **"Looking for players" moved from the board to the Blackboard** (Dominik). Board cards have no **🔎 LFG** button
  and no "looking for players" lines any more; **Add a game** and `/playing` no longer ask for it or for a note
  (the note was only shown next to "looking for players"). A press on an old LFG button points to the Blackboard.
- **The game wishlist is now called "Release calendar"** (Dominik: it's a release calendar). Only the name changed,
  the view stays the same: header "RELEASE CALENDAR", **📋 My games**, and the admin command is now
  `/redbot release-calendar channel` (was `/redbot wishlist channel`). The channel and everything in it keep
  working.

## [0.23.3] - 2026-12-18

### Changed
- **A game picture set by an admin is used everywhere** (Dominik). Before, only the board card used the picture set
  with `/redbot board game-icon`; the game server cards, event cards, wishlist cards, Discord events and the recap
  still showed the automatic Steam/Discord artwork. All of them now prefer the hand-set picture (one shared rule,
  `Game.wide_picture`). Setting a picture also updates the Discord events already planned for that game; the other
  places pick it up the next time they're drawn (server cards at the next status check).

## [0.23.2] - 2026-12-18

### Changed
- **Date picker: minutes in 5-minute steps** (Dominik): 0, 5 ... 55 instead of quarter hours. The hour menu shows
  just the hour ("20 hr") and the minutes menu just the minutes ("5 min"); the picked time is spelled out above.

## [0.23.1] - 2026-12-18

### Changed
- **Date picker: one day menu, 24-hour clock** (Dominik). The two day menus (1-16 and 17-31) are now one. A
  Discord menu holds 25 entries and a month has up to 31 days, so when more days are left the last entry
  "More days: 25-31 →" switches the menu to the rest ("← Back to 1-24" switches back); Dominik picked this from two
  mockups. Hours show only as 00:00-23:00, no am/pm, and the minutes menu shows the full time (20:00, 20:15, 20:30,
  20:45).

## [0.23.0] - 2026-12-18

### Added
- **📋 All upcoming** button on the event calendar (Luna): every planned event, also the ones months ahead that the
  two-week picture doesn't show, grouped by month with weekday, date and time in your own time zone, just for you.
  A menu opens any event's card; with more than 25 events a month menu comes first.
- **🗓️ Change date or time** (organizer and admins): under the "Planned ..." answer and on the event's card. Moving
  an event updates the calendar and the Discord event, sends the reminder again before the new start, DMs everyone
  signed up and is recorded in the event journal.

### Changed
- **Plan an event starts with a date picker** (Luna: the time list started at 10:00, the day list reached only 25
  days ahead and had no year, so an event 6 months away meant endless scrolling; Dominik picked design C). A private
  message shows the month as a picture (dots on days that already have events) with menus for the month (next 12),
  the day, the hour (00-23) and the minutes (:00/:15/:30/:45). Nothing is typed, so nothing can be wrong, and a time
  that has already passed is caught before the form opens. Then a short form asks for game, duration, reminder and,
  back again, the **note**.
- Events can be planned up to **400 days** ahead (was 120), in the form and in `/event`.

## [0.22.1] - 2026-12-18

### Fixed
- **An update was reported healthy before the new version had even started** (Dominik's deploy of 0.22.0 said
  "healthy (ok, version 0.20.4)" after 10 seconds). The health check read the status file the previous version had
  left in the data volume. Now the bot deletes the old file when it starts, and the check only accepts a status
  from its own version, so `docker-deploy.ps1` really waits until the new version is logged in and running.
- **Backup sizes read "0.0 MB"** for a database of a few dozen KB. The log and `/redbot backup` now show KB, and
  the log also says how many rows the backup holds, so an empty backup would stand out.

## [0.22.0] - 2026-12-18

### Added
- **Daily database backups** (Dominik). Every day after 4:00 the bot saves a checked copy of everything (board,
  stats, events, recaps, wishlist, game servers) into `backups` in the data volume and keeps 14 days. The Windows
  auto-updater also makes one right before every update. The watchdog copies them out of Docker to
  `BACKUP_COPY_DIR`. A failed backup is reported to the alert channel. See "Backups" in the README.
- **Backups off the server** (Dominik: the backups must survive a broken disk). `/redbot backup channel #channel`
  posts the daily backup to a private Discord channel (only channels @everyone can't see; without the game server
  password key). `/redbot backup now` makes one on request, `/redbot backup status` shows the last backups and
  warns when nothing is copied off the server. Hosts can use `BACKUP_WEBHOOK_URL` instead.
- **`rollback.ps1`**: Luna can go back to the previous version in under a minute when an update breaks something,
  optionally with the data from before that update (`-RestoreDatabase`). The version left behind isn't installed
  again; the next release is. `-PauseUpdates` stops updates until `auto-update.ps1 -Resume`.
- **`restore-backup.ps1`** puts a backup back in place (lists them, keeps the replaced database).
- **Stability checks** that run before every release: the whole board, the recap post and `/stats` are built for a
  busy server and checked against Discord's limits and the board rules from the 0.19-0.20 fixes (pictures, card
  width, 📌 manual entries); the two newest releases must be able to read the current database (safe rollback); the
  host scripts must parse on Windows PowerShell 5.1. Tests now also run on Windows.

### Fixed
- **The watchdog never ran on Windows Server 2019.** Windows PowerShell 5.1 read the scripts as Windows-1252, so the
  🔴 in `watchdog.ps1` turned into a closing quote and the script didn't even start: no "bot is down" alerts and no
  restart of a stuck bot. All host scripts are now saved as UTF-8 with BOM (emoji in alerts also show correctly).
- Releases are only made when all tests pass on `main` (before, a merge released even with failing tests).

## [0.21.0] - 2026-12-18

### Added
- **Activity recap** (Dominik picked design B, the poster picture): a regular post with the hours played, members,
  games and events, a podium of the three most played games with their artwork, the most active members and the
  games that were new on the server. Admins set it up with `/redbot recap setup`: how often (every week, every
  2 weeks, every month), which day and time, how many days it looks back, and how long the post stays up before
  the bot deletes it (for example a monthly post that's only up for 2 hours: `keep_for:2h`). `/redbot recap now`
  shows a preview or posts it right away, `/redbot recap off` stops it.

### Changed
- **`/stats` shows the recap's poster picture** (Dominik) for the last 7 days, 30 days or all time.
  `/stats member:@someone` stays a text card, and without Attach Files the server stats stay text too.
- The recap **replaces the weekly stats post**. `/redbot stats weekly` is gone; servers that used it switch to a
  recap in the same channel, every Monday at 10:00, so nothing changes for members until an admin changes it.

## [0.20.4] - 2026-12-17

### Fixed
- **`/redbot board game-icon` changes the card picture** (Dominik: changing the image link did nothing). The card's
  picture was always drawn from the automatic wide artwork; a picture an admin set now wins. The reply explains
  that the link must point directly to an image.

### Changed
- New wording for the **Add a game** message (Dominik): "Playing something else? Games detected on Discord will add
  automatically so you just need to start the game for them to appear. Alternatively you can manually add one to the board
  by clicking below."

## [0.20.3] - 2026-12-17

### Changed
- **Game cards show every player's name again** (Dominik), not only 5 per line. Times stay in **👥 All players**.
  Only a very full line (about 60 names) ends with "+N more", because a Discord message holds 4000 characters.

## [0.20.2] - 2026-12-17

### Fixed
- **Cards stuck on the name-only picture are redrawn** (Dominik: still only the name after 0.20.1). The picture's
  file name came from the artwork's link, so the board thought a card stuck on the name banner was unchanged and
  never edited it. The file name now comes from the picture itself: a card is edited exactly when its picture
  changes. Files that aren't readable pictures count as "not loaded" and are tried again after 30 minutes, and
  download problems are logged as warnings ("Artwork ..."/"Could not download artwork ...").

## [0.20.1] - 2026-12-17

### Fixed
- **Game pictures on the board are back** (Dominik: cards showed only the game's name). The new same-size pictures
  read only the first few kilobytes of each artwork, so every card fell back to the name banner. The whole picture
  is downloaded now. If artwork really can't be loaded, the name banner is shown for the moment and the download
  is tried again after 30 minutes (before, the name banner stayed until a restart).

## [0.20.0] - 2026-12-17

### Added
- **Tidier, uniform game cards** (Dominik picked design B). Every card's picture is now drawn by the bot at one
  fixed size and attached to the card, so all cards are equally wide (wide Steam art is cropped, square or tall
  art sits on a blurred background, games without art get a name banner). Needs Attach Files in the board channel
  (already part of the invite link); without it cards show the plain artwork as before.
- Player lines are short: at most 5 names for "Playing now" and "Played recently", then "+N more", no time after
  every name, at most 2 "looking for players" lines. The new **👥 All players (N)** button shows everyone privately,
  with times. Buttons are shorter: **🎮 Join**, **🔎 LFG**, **👥 All players**, **Leave**.

## [0.19.1] - 2026-12-17

### Changed
- **A detected game replaces the manual entry** (Dominik). If you added a game by hand and Discord then detects you
  playing it, you become a normal detected player: after quitting you're under "Played recently" without the 📌
  marker and without an end date or "Are you still playing it?" DM. Before, the manual entry came back after
  quitting. Adding a game by hand while Discord already shows you in it keeps the detected entry (note and "looking
  for players" are taken over).

## [0.19.0] - 2026-12-17

### Added
- **Store links for games that aren't on Steam** (Dominik, e.g. WoW on Battle.net). When a member adds a game the bot
  couldn't find on Steam, the reply offers an **🔗 Add store link** button. Members can only fill in a missing
  link. Admins can set or change it with `/redbot board game-link game url` (empty `url` = back to automatic).
  Links set by hand are kept when the game is looked up again.

## [0.18.0] - 2026-12-17

### Added
- **`/redbot board remove`** (Dominik): admins can take a game's card off the board even when people are on it.
  Pick the game from the list of cards. Members still in the game aren't put straight back (like **Leave**); the
  card returns when someone plays it again or adds it by hand. `ignore:True` also adds it to the ignore list, so
  detection never brings it back.

## [0.17.0] - 2026-12-17

### Added
- **"Are you still playing it?"** (Dominik): shortly before a manual board entry ends, the member gets a DM with
  **Yes, keep me on it** (starts the days again) and **No, remove me** (off the card now). Without an answer the
  entry ends as before. Asked 1 day before the end for entries of 3+ days, after three quarters of the time for
  shorter ones (a 1-day entry: 6 hours before). Asked once per entry, remembered across restarts; the buttons keep
  working after a restart. Members with closed DMs aren't asked, their entry just ends.

### Changed
- A manual entry that ends no longer stays under "Played recently" for the retention days: it's off the card, and a
  card with nobody left goes away. Detected play still shows under "Played recently" as before.

## [0.16.0] - 2026-12-17

### Added
- **"Also played" is its own card at the top of the board** (Dominik), and every game on it has a **🎮 Join** button
  (from the 11th game on, a "Join another game…" menu), so joining a game outside the top 10 is as easy as on the
  big cards. The board now has 12 messages; the extra one is posted once, silently.

## [0.15.4] - 2026-12-17

### Changed
- Games added by hand are listed under 🕒 **Played recently** on the game cards, marked 📌 "added manually",
  instead of a separate "Playing these days" line (Dominik). "Last played" is now called "Played recently" too.

## [0.15.3] - 2026-12-17

### Changed
- **Server list sorted by last played** (Dominik): servers nobody has played on yet at the top, then by when players
  were last on them, and servers with players right now at the bottom. Reordered by editing the existing messages,
  so there are no new posts or notifications.

## [0.15.2] - 2026-12-17

### Fixed
- A game added by hand no longer shows you as **Playing now**. It has its own line, 📌 **Playing these days**,
  for the days you chose. If Discord detects you in that game, you're "Playing now" while you play and back under
  "Playing these days" when you quit; quitting no longer ends the manual entry.
- **Leave** asks before removing you, so a misclick doesn't throw away an entry set for 14 days.

### Changed
- The board is turned around: the most played game is at the bottom, right above **Add a game**, because Discord
  opens a channel at the bottom. Unused "·" messages moved to the top.

## [0.15.1] - 2026-12-17

### Changed
- Server cards no longer name the role that may see the login (Dominik). They say "🔒 Login details: ask the host
  if you can't see them"; **🔑 Show login** still tells each member whether they may see it.

## [0.15.0] - 2026-12-17

### Added
- **Private bot replies disappear after 5 minutes** (Dominik): the "Only you can see this" answers to commands,
  buttons and forms are deleted automatically, so members don't have to click **Dismiss message** to see the
  board, calendar or wishlist cards again. While someone is still using a reply (buttons, menus, forms on it), the
  timer starts over. Admins can change the delay per server with `/redbot private-replies minutes` (`0` = off,
  max 14, Discord's limit); the default for new servers is `PRIVATE_REPLY_DELETE_MINUTES` in `.env`.

## [0.14.4] - 2026-12-17

### Changed
- The server form's status check field is now called **Query address:port** and says it is **never filled in for
  you** (Dominik). Left empty, the bot checks the join address exactly as typed. **Change details** no longer shows
  the join address copied into that field; it stays empty unless the host typed a query address.

## [0.14.3] - 2026-12-17

### Changed
- **Adding a wishlist game is one form again, with what matters** (Dominik): **Add a game** asks for the game, its
  dates (🧪 Beta / Early access, 🚀 Release, ➕ DLC / Seasons) and platforms, and the game is saved on Submit. Links
  and a note are optional, via the new **📝 Links & note** button on the game's card. The card's buttons are now
  **✏️ Edit game & dates** and **📝 Links & note**. (Discord can't open a second form straight from a form's Submit.)

## [0.14.2] - 2026-12-17

### Changed
- **Adding a wishlist game is now two short forms** (Dominik): first **game info** (game, platforms, links, note),
  then **dates** (opened with **Add the dates**), with one field each for **🧪 Beta / Early access**, **🚀 Release**
  and **➕ DLC / Seasons** instead of one free-text box. The game card has **✏️ Edit info** and **📅 Edit dates**.
- **Beta and early access are one kind of date** now ("Beta / Early access", one colour on the timeline). Existing
  beta dates show as "Beta" under it; nothing needs to be entered again.

## [0.14.1] - 2026-12-17

### Fixed
- **No more big empty "image not found" boxes on cards** (Dominik, seen on the Windrose server card). Newer Steam
  games no longer have the classic header picture link the bot built, so Discord showed an empty box. The bot now
  takes the link from the Steam store's own data, and checks every picture before a card uses it (board, servers,
  events, wishlist). A broken one is replaced by the next source that works, or the card simply has no picture.
  Games already saved with a broken link are repaired the next time their card is drawn.

## [0.14.0] - 2026-12-17

### Added
- Server cards show **👥 Last players**: the date and time a check last found players on the server (in each
  viewer's own time zone, plus "3 hours ago"). While people are on it says "right now"; a server nobody has
  joined yet says "No players seen yet". `/redbot servers list` shows it too. Saved in the database, so it
  survives restarts. Needs the Steam query (servers checked only by port can't count players).

### Changed
- Server cards and `/redbot servers list` show **🕒 online since / offline since** for every server. The time is
  saved in the database, so restarts and updates no longer reset it; it only changes when the status really
  changes.

## [0.13.1] - 2026-12-17

### Changed
- **Everyone can edit wishlist games** (Dominik), not only whoever added them and admins, so dates can be kept up to
  date by anyone. The card now says who changed a game last. **Remove** stays with whoever added it and admins.

## [0.13.0] - 2026-12-17

### Added
- **Game wishlist** (Luna's idea, Dominik picked design B): games members are waiting for, in a wishlist channel
  (`/redbot wishlist channel`). One message, edited in place without pings: a **release timeline** picture (next 12
  months, a dot per beta / early access / release / DLC date, soft bars for rough dates like "Q3 2027", a Later
  column for later and TBA dates) and **who will buy what** with clickable names. Pick a game from the menu for its
  card: dates, platforms, links, note, and **🛒 I'll buy it** (asks which part: beta, early access, release, DLC),
  **⭐ Interested**, **Not for me**; whoever added it and admins can **Edit** and **Remove**. **➕ Add a game** opens
  a form where dates are typed one per line and may be rough (`Feb 2027`, `Q3 2027`, `Summer 2027`, `2028`, `TBA`).
  **Steam fills the gaps**: store link, artwork, platforms and the release date if none was typed (re-checked daily).
  Games leave the wishlist 30 days after their last date. **📋 My wishlist** lists your games.

## [0.12.1] - 2026-12-17

### Changed
- **🗓️ My events** now has a menu to reopen each event's card and change your sign-up (Going, Maybe, Can't make
  it). Before, a dismissed card left no way back from that list (Luna).

## [0.12.0] - 2026-12-17

### Added
- `/redbot servers list` (admins): every saved game server, also dead ones, with status, status check address and
  host (and a note if the host left), plus a menu to change, check or remove one. `/redbot servers remove` removes
  a server directly (Luna's request, to clean up old entries like a dead Valheim server).

## [0.11.1] - 2026-12-17

### Changed
- **Duration in the "Plan an event" form** (Dominik): a **Duration** dropdown (1 to 12 hours, default 2) instead of
  the fixed 2 hours. To make room (a form holds 5 fields), the optional note moved to a **📝 Add a note** button
  under the "Planned ..." confirmation; it updates the calendar and the Discord event. `/event` keeps its `hours`
  and `note` options.

## [0.11.0] - 2026-12-17

### Added
- **Event journal for admins** (Dominik's pick, design B + CSV): `/redbot events journal start:01.12. end:17.12.`
  lists every event in the range with how many were going, maybe and dropped out; pick one to see its full
  timeline (who planned it, every sign-up change with its time, cancellation, reminder DMs, final list), and
  **📄 Download CSV** exports it all for Excel. Every sign-up change is now recorded (new `event_log` table);
  older events only show each member's final status and when they set it.

### Changed
- **"Sessions" are now called "events"** (Dominik), everywhere members see it: the commands are now **`/event`**
  (plan one), **`/events`** (the calendar just for you) and **`/redbot events channel`**; the calendar ("📅 Event
  calendar"), the **➕ Plan an event** button and form, **🗓️ My events**, the event cards (**Cancel event**), DMs
  and the Discord Events description. The old `/session`, `/sessions` and `/redbot sessions channel` commands are
  gone; the channel, planned events and sign-ups stay as they are (nothing to set up again). The setting
  `SESSION_REMINDER_MINUTES` in `.env` keeps its name.

## [0.10.3] - 2026-12-17

### Changed
- The **session menu** ("Pick a session") under the shared calendar no longer shows Berlin clock times (Dominik):
  a menu can't show each member their own time, so it shows day and game only, and the "Who's coming" list right
  above it has everyone's local time. In the private `/sessions` view the menu shows the time in your own zone.

## [0.10.2] - 2026-12-17

### Fixed
- A session (or board entry) for a game typed as **"Test"** showed up as **"FragPunk"**: Discord's game list has
  junk aliases, and any alias renamed the game. Aliases are now ignored when they're a generic word (test, launcher,
  client, demo, beta, ...) or shared by several games, and a game's official name always beats another game's
  alias. Short names like "LoL" or "CS2" still work. Sessions already saved with the wrong name keep it; cancel
  and plan them again.

## [0.10.1] - 2026-12-17

### Changed
- **Profile banner** (Dominik): the bot now has a matching banner for its Discord profile in `assets/banner/`
  ("Bold red" design, 1500x600 plus smaller copies), with upload steps in the README.

## [0.10.0] - 2026-12-17

### Added
- **Plan in your own time zone** (Dominik, for Luna in Scotland): the first time a member presses
  **Plan a session**, the bot asks once for their time zone, prefilled from their Discord language (English UK →
  London), and remembers it. No setup for everyone else, and the form keeps all its fields. **`/timezone`**
  changes it later (`Europe/London`, `London`, `Scotland`, ...; `reset` = server time). Times they pick in **Plan a session** or type in `/session`
  are then read in their zone (19:00 London = 20:00 Berlin), and their private `/sessions` calendar, picture
  included, is drawn in it. The form shows which zone it uses.

### Changed
- **Session times in each member's own time zone** (Dominik): the "Who's coming" list now uses Discord timestamps
  like the session cards and reminder DMs already did, so a 20:00 Berlin session shows as 19:00 in Scotland.
  The calendar picture (one picture for everyone) and the session menu (plain text) now clearly name the server's
  time zone, e.g. "Berlin time (CET)", and the form says that the time is entered in server time.

## [0.9.7] - 2026-12-17

### Changed
- Offline hints and README: Valheim started with `-public 0` (hidden from the server list) doesn't answer status
  queries, start it with `-public 1`. Found on Redemption's server.

## [0.9.6] - 2026-12-16

### Fixed
- Steam status queries accept answers that come back from another address or port than the one asked. Some servers
  (Valheim on a Windows host, asked from the bot's Docker container) answer that way, and the bot dropped those
  answers, so the server showed offline while a script on the host saw it fine. The log notes when this happens.

## [0.9.5] - 2026-12-16

### Changed
- Game server status checks use **exactly the address and port entered** (Dominik): no automatic try of port + 1
  any more. For Valheim, enter the query port (game port + 1, e.g. `host:2457` or `myserver.net:2457`) in the
  status check field. The form and the offline hints say so.

## [0.9.4] - 2026-12-16

### Changed
- An offline game server now comes with a plain explanation (in **Check now**, after saving and in the log), e.g.
  "reachable, but nothing replies on the UDP query port: most likely a firewall". Every check names the exact address
  it asked, e.g. `Steam query to 172.20.0.1:2457: no answer within 3 s` (instead of `steam:2457`). README: the
  firewall command for Windows hosts.

## [0.9.3] - 2026-12-16

### Changed
- Game servers can run anywhere, not only on the bot's machine: the status is now checked at the **join address**
  (e.g. `myserver.net:2456`) unless another status check address is given. Admins type `host` there for servers on
  the bot's own machine.

### Security
- Members who aren't admins can only add servers with **public** addresses. `host`, `localhost` and LAN addresses
  are refused (also when a domain later points there), so the bot can't be used to look into its host's network.
  Servers added before this version keep working.

## [0.9.2] - 2026-12-16

### Changed
- **Session reminders are now DMs and opt-in** (Dominik): the reminder 15 minutes before a session is no longer a
  ping in the sessions channel (that notified everyone). It's a DM to each member who is going or maybe, and only
  if the organizer ticked the new **🔔 Reminder** checkbox in the "Plan a session" form (or `/session ...
  reminder:True`). Sessions with a reminder show 🔔 in the calendar list, the menu and the session card. Closed
  DMs are skipped. The checkbox took the form's "Max. players" spot (forms hold at most 5 fields); the limit is
  still available with `/session ... slots`. Existing sessions keep no reminder.

## [0.9.1] - 2026-12-16

### Changed
- Server cards (Dominik's pick, design A + C): a big **🟢 ONLINE / 🔴 OFFLINE** badge above the game's artwork and a
  **players bar** (🟩🟩🟩⬛⬛⬛⬛⬛⬛⬛ 3 / 10 players). Offline servers show when they were last seen online.

## [0.9.0] - 2026-12-16

### Added
- **Game servers** (Luna's idea): a servers channel (`/redbot servers channel`) lists the servers members host,
  one card each with **🟢 online / 🔴 offline**, the player count and the server name, edited in place.
- The status is checked every 60 s with the **Steam server query** (Valheim's query port = game port + 1 is found
  automatically) and a TCP port check as fallback, not with a ping (a ping would only show that the machine is
  up). `host` as address means the bot's own machine, also from inside the Windows container. Offline only after
  two failed checks in a row.
- **🔑 Show login** on each card shows the join address and password privately, only to members with the role the
  host picked (plus the host and admins). Passwords are stored encrypted (`SERVER_SECRET_KEY` or
  `redbot-secret.key` next to the database) and never logged.
- **➕ Add a server** form for admins and the role set with `/redbot servers host-role`; hosts manage their own
  servers (**✏️ Manage**: change, check now, remove).
- The server status also shows on **session cards**, in the **session calendar** (sessions in the next 24 hours)
  and on the game's **board card**.
- New settings `SERVER_CHECK_SECONDS`, `SERVER_SECRET_KEY`, `GAME_SERVER_HOST`. New dependency `cryptography`.

## [0.8.2] - 2026-12-16

### Changed
- The board is sorted by **most played**: the game with the most players in the last days (playing now and
  last played together) is on the top message, then most players right now, then the most recent activity.
  Unused "·" messages moved down, just above the "Add a game" message.

## [0.8.1] - 2026-12-16

### Fixed
- The session calendar picture (0.7.0) failed with "403 Missing Permissions" when the bot isn't allowed to attach
  files in the sessions channel, so the calendar stayed old and `/session` showed an error even though the session
  was saved. Without **Attach Files** the calendar is now shown as text (with a hint) and the log says so once.
  A calendar that can't be updated never breaks `/session`, the form or the sign-up buttons any more.
- `/redbot sessions channel` checks for **Attach Files** too, and the invite link in the README and the startup
  log includes it (`permissions=117760`).

### Changed
- **Plan a session** form: the day, time and max. players are now picked from dropdowns instead of typed, so a
  wrong date can't happen. Times from 00:00 to 01:00 belong to the night after the chosen day.
- A time that has already passed, or a `/session` time the bot can't read, no longer ends in a dead-end error: the
  answer has a **Fix it** button that opens the form again with everything filled in.

## [0.8.0] - 2026-12-16

### Added
- **➕ Add a game** button on the board's last message: a form with the game, "Looking for players?", an optional
  note and how long to show it. No slash command needed any more (`/playing` still works). The last message also
  lists the games that don't fit ("Also played"); unused messages now sit at the top of the board.

### Changed
- Manual entries last **days** instead of hours: `/playing ... days` (1-14), the form and "I'm playing this too"
  default to 1 day. The setting is now `DEFAULT_PLAYING_DAYS` (`DEFAULT_PLAYING_HOURS` is no longer used).
- `/stats` counts only automatically detected play time. Manual entries can be listed for days, which would have
  inflated the numbers. They still show under "Last played" on the board, with their real end time.

## [0.7.0] - 2026-12-16

### Added
- **Session calendar as a real calendar**: the calendar message now shows a picture of this week and next, one tile
  per day with each session as a coloured chip (time, game, how many are going, FULL when full, NOW while it's
  running). It is redrawn and swapped silently when something changes.
- **Who's coming**: under the picture, everyone going or maybe for each session of the next 7 days, as clickable
  names. Nobody gets pinged by it. `/sessions` shows the same.

### Changed
- New dependency `Pillow` (draws the calendar picture) and the bundled Inter font. The Docker images install it
  automatically; without Docker run `pip install -r requirements.txt` once after updating.

## [0.6.4] - 2026-12-16

### Fixed
- `/redbot sessions channel`, the session calendar, `/sessions`, `/stats` and the weekly stats post crashed since
  0.6.1 with "'BoardManager' object has no attribute '_display_names'": they used a helper of the board that the
  board's redesign removed. They now look up member names themselves.
- New tests run the session and stats features on the real bot (instead of mocks) and fail when a feature uses
  another part's internal helpers, so this kind of break is caught before a release.

## [0.6.3] - 2026-12-16

### Fixed
- **The bot lost its settings (e.g. the board channel) on every update with Docker.** `.env.example` contained
  `DATABASE_PATH=redbot.sqlite3`, and `.env` overrides the image's setting, so the database was stored inside the
  container instead of the `redbot-data` volume and was thrown away with each new container. The Windows deploy
  scripts and `docker-compose.yml` now always store it in the volume, whatever `.env` says, and `.env.example` no
  longer sets it. After this update, set the board channel (and sessions channel) once more; from then on they
  are kept.

### Changed
- The startup log shows where the database is (`Database: C:\data\redbot.sqlite3`).

## [0.6.2] - 2026-12-16

### Changed
- The board no longer posts a new message for every new game. It is a fixed set of 11 messages, the top 10 games as
  big cards plus one "Also played" card for the rest, posted once (silently) and from then on only edited. No more
  notifications or unread badges when someone starts a game. Cards are re-sorted in place on every refresh.
  An existing board is converted on the first refresh: the 11 oldest board messages are reused, the rest deleted.

## [0.6.1] - 2026-12-16

### Changed
- Player names on the board are clickable again: click a name to open the profile and send a message. Nobody gets
  pinged. Cards are posted without mentions and then edited so Discord sends the names along; edits don't notify,
  and this way names don't show up as raw IDs. People who left the server are dropped from "Last played".

## [0.6.0] - 2026-12-16

### Added
- The board now shows what members played **in the last 7 days**, not only right now. Each card lists
  🟢 **Playing now** and 🕒 **Last played** with a relative time ("3 days ago"). Cards nobody is playing at the
  moment turn grey. Games being played come first; more than 20 games are folded into one "Also played recently"
  card.
- `/redbot board retention days` sets how long games stay (default 7, max 30, `0` = only right now).
- Members can be on several cards at once: a `/playing` entry no longer replaces the detected game (or another
  `/playing` entry), it adds to it.

### Changed
- **Leave** on a card only removes you from that game and also hides you from its "Last played" list.
- `/stop-playing` ends what you're playing right now; you stay under "Last played".
- The database's current-games table is converted automatically on the first start (one entry per member and game).

## [0.5.0] - 2026-12-16

### Added
- **Planned sessions**: `/session game when [note] [slots] [hours]` plans a session, e.g. "World of Warcraft,
  Friday 20:00". Times are read in server time (Europe/Berlin), in English or German ("fr 20 uhr", "morgen 19.30",
  "24.12. 18:00", "in 2h").
- **Session calendar**: one message in a sessions channel of its own, edited in place, so new sessions never push
  older ones away. It shows the next 14 days grouped by day, what's happening now, how many are going, and has a
  menu to open a session's card (with **Going**, **Maybe**, **Can't make it** and, for the organizer and admins,
  **Cancel session**), plus **Plan a session** and **My sessions** buttons. `/sessions` shows it anywhere.
- Reminder ping 15 minutes before a session for everyone going or maybe (deleted after the session; by DM if the
  channel can't be used). DM to everyone signed up when a session is cancelled. Optional max. players per session.
- Planned sessions show up in the server's **Events** list too when the bot has the Create Events permission.
- **Stats**: `/stats` shows the most-played games and most active members for the last 7 days, 30 days or all
  time; `/stats member:` shows one member's games. Play time is recorded from now on, from the board's entries.
- Optional **weekly stats post** every Monday at 10:00.
- Admin commands for these live under `/redbot`: `/redbot sessions channel` and `/redbot stats weekly`.
- Settings `TIMEZONE` (default `Europe/Berlin`) and `SESSION_REMINDER_MINUTES` (default 15).

### Changed
- New dependency `tzdata` (Windows has no time zone database of its own). The Docker images install it
  automatically; without Docker run `pip install -r requirements.txt` once after updating.

## [0.4.0] - 2026-12-16

### Added
- **Health alerts.** With `ALERT_WEBHOOK_URL` (a Discord webhook of an admin channel) and optionally
  `ALERT_MENTION` in `.env`, the bot reports when the board can't be refreshed 3 times in a row, the board
  channel is gone or no board channel is set, and again when it works.
- Health check: the bot writes `redbot-health.json` next to its database after every refresh round, and
  `python -m redbot.health` says whether it is connected to Discord and its board loop is running. Both
  Dockerfiles use it as `HEALTHCHECK`, so `docker ps` shows `(healthy)` or `(unhealthy)`.
- `HEARTBEAT_URL` (e.g. healthchecks.io): called every minute while the bot is healthy, so an outside service
  can alert when the whole server is down.
- **Automatic updates on Windows** (`scripts\windows\auto-update.ps1`, every 15 minutes): installs the newest
  GitHub release, waits until it is healthy and rolls back to the previous version if it isn't. Local edits to
  tracked files no longer block updates. Results are posted to the alert channel.
- **Watchdog on Windows** (`scripts\windows\watchdog.ps1`, every 5 minutes): alerts when the bot is stopped,
  keeps crashing or is unhealthy, reminds every 6 hours, restarts an unhealthy bot once after 15 minutes, and
  says when it's back.
- `scripts\windows\install-host-tasks.ps1` registers both as scheduled tasks, warns about other tasks that
  start the bot, and posts a test alert.

### Changed
- `docker-deploy.ps1` waits until the new version is healthy and starts the previous one again if it isn't.
  Each build is tagged with its version (`redbot:0.3.0`); old images are cleaned up.
- A server whose board fails to refresh is retried on the next round instead of waiting for the next change.

## [0.3.1] - 2026-12-16

### Changed
- All server management commands now start with `/redbot`: `/redbot board channel`, `/redbot board refresh`,
  `/redbot board game-icon`, `/redbot board ignore`, `/redbot board unignore` and `/redbot board debug`
  (before: `/board ...`). Member commands (`/playing`, `/stop-playing`, `/auto-detect`, `/version`) stay as they
  are. The old `/board` commands disappear automatically when the bot restarts. The board channel setting is kept.

## [0.3.0] - 2026-12-16

### Added
- App icon for the Discord application and bot avatar: a red bot head with a controller visor
  (`assets/icon/redbot-icon-bot.svg`, plus 1024 px and 512 px PNGs). Shown in the README.

### Changed
- Release process: pull requests no longer set the version. They add their notes under `## [Unreleased]`, and
  the Release workflow picks the next version when they're merged (minor if something was added or removed,
  otherwise patch), commits it, tags it and publishes the release. Parallel pull requests can no longer claim
  the same version number. The Tests workflow rejects pull requests that change the version.

### Fixed
- `pip install -e .` no longer fails when the repo has non-code folders next to `redbot/` (package discovery is now limited to `redbot`).

## [0.2.0] - 2026-12-16

New card design: big cards (option B) with buttons (option C).

### Added
- Big board cards in Discord's newer layout: "NOW PLAYING · n" header, game name (linked to the store page if there
  is one), a wide picture of the game (Steam artwork or Discord's cover art; the icon if there is none), everyone
  playing, who is looking for players with their note, and a green accent when someone is looking for players.
- Wide game artwork is looked up for every game, including ones already known to the bot.
- Buttons on every card: **I'm playing this too**, **Looking for players** (with an optional note, press again to
  stop) and **Leave**. They keep working after restarts. Changes from buttons show up immediately.
- "Leave" on an automatically detected game hides it until the member plays something else.
- `/board ignore` and `/board unignore` (Manage Server): an ignore list for things that aren't games, like
  CurseForge. Ignored games are never picked up automatically and disappear from the board right away;
  `/playing` still works for them.

### Changed
- Existing cards are replaced with the new design automatically on the first refresh after the update.

## [0.1.5] - 2026-12-16

### Fixed
- `/board refresh` said "Board refreshed." even when no board channel was set, e.g. after the bot's database was
  reset. It now says what's wrong and how to fix it, and also re-checks everyone's activity.
- `/board debug` shows whether a board channel is set (without one, nothing is detected or shown), and the startup
  log warns about servers without a board channel.

### Changed
- The Windows deploy script shows which version and branch it builds, and warns if the folder is not on `main`
  or is behind GitHub. In those cases updates silently didn't arrive.
- README: how to switch an old checkout to `main`.

## [0.1.4] - 2026-12-16

### Added
- `/version` shows which version of the bot is running (with a link to its release notes) and since when.

### Changed
- The startup log shows the running version ("RedBot 0.1.4 logged in as …") and lists every registered command,
  so it's easy to check that an update really is running.

## [0.1.3] - 2026-12-16

### Fixed
- After an update, commands could fail with "This command is outdated, please try again in a few minutes",
  because they were registered globally and Discord takes a while to roll those out. Commands are now registered
  directly in each server the bot is in (at startup and when it joins a server), which takes effect immediately.
  The old global registration is removed so commands don't show up twice.
- Player names on the board showed up as raw IDs for some people, because Discord only resolves @mentions inside
  embeds when the viewer's app has that member loaded. The board now shows display names as plain text.
- One member with an unusual activity could stop the activity scan for everyone after them.
- Games reported as "Competing in …" instead of "Playing …" are detected too.

### Added
- `/board debug member` (Manage Server): shows exactly which activities the bot sees for a member, whether they
  count as a game, whether the member is on the board or opted out, and whether the bot's intents are active.
- Every automatically detected game is logged ("Detected <name> playing <game>").

### Changed
- No more "PyNaCl/davey is not installed, voice will NOT be supported" warnings at startup. The bot doesn't use
  voice, so they were only confusing.
- README: how to read the Docker log in PowerShell without red `NativeCommandError` noise.

## [0.1.2] - 2026-12-16

### Fixed
- `/board channel` failed with "Failed to convert … to TextChannel" when the bot didn't have the channel cached.
  The bot now looks the channel up itself and explains what's wrong: the bot isn't really a member of the server
  (added without the `bot` scope), it can't see the channel, or which permissions it is missing there.
- The board also works when its channel isn't in the bot's cache.
- Members who were already playing when the board channel was set (or while the bot was reconnecting) didn't
  show up until their game changed. Setting the board channel now adds everyone who is currently playing, and
  the bot re-checks everyone's activity every 10 minutes as a safety net.

### Changed
- Every command error now gets a short answer in Discord instead of "The application did not respond", and is
  logged.
- The startup log lists the servers the bot is in and prints an invite link if it's in none.

## [0.1.1] - 2026-12-16

Fixes for the first setup on Windows Server.

### Fixed
- Login failed on Windows Server with `CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate`,
  because Windows Server (Core) often lacks root certificates that Python needs. The bot now also trusts the
  CA bundle from `certifi` (new dependency). An `SSL_CERT_FILE` set by an admin still wins.
- `.env` files are read correctly whatever editor saved them: UTF-8 with BOM, UTF-16 (PowerShell's default),
  ANSI, quoted values. A file that Notepad saved as `.env.txt` is found too.
- The Windows deploy script checks `.env` before building, stops with a clear message if `DISCORD_TOKEN` is
  empty, hands Docker a cleaned-up copy (Docker's `--env-file` can't read BOMs, UTF-16 or quotes), and always
  replaces an old `redbot` container, also one left over from an earlier attempt.

### Changed
- A missing token now gives one clear error (which file was read, how to fix it, and that Docker containers
  must be recreated after editing `.env`). The bot then waits 5 minutes before exiting, so an automatic restart
  doesn't flood the log.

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
