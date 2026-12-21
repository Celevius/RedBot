# RedBot

<img src="assets/icon/redbot-icon-bot-512.png" alt="RedBot icon" width="128" align="right">

A Discord bot for the **Redemption** community server. It helps members see at a glance who is playing what
right now and who wants to play something together (the **Blackboard**), so it's easy to get together.

Current version: **0.29.0** (see [CHANGELOG.md](CHANGELOG.md)).

## TL;DR

**For members:** RedBot fills a few channels that only the bot posts in. Press the buttons there; almost no
commands needed.

| Channel | What you see | What you do |
| --- | --- | --- |
| **Board** | One card per game played in the last 7 days, with who plays it now and who played it recently. Detected from Discord's "Playing ..." status. | **➕ Add a game** (also console/mobile games), **🎮 Join**, **Leave**. |
| **Events** | A calendar of the next two weeks and who's coming. | `/event game:WoW when:Friday 20:00`, then sign up as Going / Maybe. |
| **Blackboard** | "I'd like to play X, who's in?" notes with the game's price. | **📌 Pin a note**, **✋ I'm in**, **📅 Plan event** once enough are in. |
| **Release calendar** | Games members are waiting for, with their dates and who will buy them. | **➕ Add a game**, **🛒 I'll buy it**, **⭐ Interested**. |
| **Servers** | The community's game servers, online or not, with player counts. | **🔑 Show login** (only for the role the host picked); hosts press **➕ Add a server**. |

Plus `/stats` for the most played games and most active members, and a regular **activity recap** post.
Nobody gets pinged by the board, calendar or lists.

**For admins:** every admin command starts with `/redbot` (only visible with **Manage Server**).

1. Create the bot in the Discord Developer Portal and invite it ([Setup step 1](#1-create-the-bot-in-discord)).
2. Run it: on Windows Server with Docker, `git clone`, put `DISCORD_TOKEN` into `.env`, run
   `scripts\windows\docker-deploy.ps1` ([Setup step 2](#2-run-it)).
3. Point each feature at its channel, e.g. `/redbot board channel #now-playing`,
   `/redbot events channel #events` ([Setup steps 3 to 6](#3-set-up-the-board)).
4. **Update by hand:** `git pull`, then run `docker-deploy.ps1` again. The data and `.env` are kept, the database
   is backed up every day ([Backups](#backups)), and a bad update can be rolled back
   ([Rolling back](#rolling-back-an-update-windows-with-docker)).

The rest of this README has the details for each feature, every command, and troubleshooting.

## What it does

A **board channel** shows one big card per game that members of the server have played **in the last 7 days**
(admins can change that with `/redbot board retention`):

- the game's name (linked to its store page if it has one), how many people play it right now and how many played
  it recently,
- a picture of the game, **the same size on every card** so all cards are equally wide. The bot draws it from the
  game's artwork (Steam's header art is cropped to fit; Discord's square or tall cover art sits in the middle on a
  blurred copy of itself; a game without any artwork gets an animated "confused 69" that looks around and shrugs, the
  name is in the card's heading anyway) and attaches it to the card. The GIF also shows on Blackboard notes for such games. This
  needs the **Attach Files** permission in the board channel; without it the cards fall back to the plain artwork,
- 🟢 **Playing now**: everyone Discord shows in the game at the moment,
- 🕒 **Played recently**: who played it in the last days, newest first, and who added the game by hand (**Add a
  game**, `/playing`, **Join**), marked 📌 "added manually". Every name is shown (no times; those are under **All players**). Cards nobody is
  playing right now turn grey,
- player names are clickable: click one to open the profile and send a message. Nobody gets pinged by the
  board,
- three buttons:
  - **🎮 Join**: puts you on the card (for 1 day by default),
  - **👥 All players (N)**: shows you privately everyone on the card, with since when they play or when they last
    played and until when manual entries last,
  - **Leave**: asks first, then takes you off this one card (also your manual entry and "Played recently"), your
    other games stay. For a game that is
    detected automatically while you're still in it, it stays hidden until you play something else. If you play
    the game again later, you're back on the card.

The cards use Discord's newer message layout ("Components V2"), which current Discord apps show. Every player's
name is on the card; only a very full line (about 60 names) ends with "+N more" because of Discord's text limit.

Games get on the board in two ways:

1. **Manually** with the **➕ Add a game** button under the board (or `/playing`). A form asks for the game and
   how many days to show it (1 day by default, up to 14). Works for every game, also console and mobile games. You're listed under "Played recently" (marked 📌) for that
   long. When Discord detects you in the game, the detected entry replaces the manual one: you show under "Playing
   now", and when you quit you're under "Played recently" like any detected player (no 📌, no end date, no "Are you
   still playing it?" DM).

   **"Are you still playing it?"** Shortly before a manual entry ends, the bot sends you a DM with two buttons:
   - **Yes, keep me on it** starts your time again (same number of days as before),
   - **No, remove me** takes you off the card right away,
   - no answer: the entry ends on its own and you're off the card (manual entries don't linger under "Played
     recently"). A card with nobody left disappears.

   The DM comes 1 day before the end for entries of 3 days or more, and after three quarters of the time for
   shorter ones (1 day → 6 hours before, 2 days → 12 hours before), so a 1-day entry isn't asked about the moment
   it's added. Each entry is asked once (remembered across restarts, and the buttons keep working after a restart).
   Members who don't accept DMs from server members aren't asked; their entry simply ends.
2. **Automatically** from the "Playing ..." status Discord already shows for members. When they stop, they move
   from "Playing now" to "Played recently".

A member can be on several cards at once, e.g. playing WoW now and GTA yesterday, or a `/playing` entry for one
game while Discord detects another. The **most played game is at the bottom**, right above **Add a game**, because Discord
opens a channel at the bottom; less played games go further up. "Most played" = most players in the last days
(all three lists together), then most players right now, then the most recent activity.

The board is a **fixed set of 12 messages**: at the top a compact **"Also played"** card for the games that
don't fit in the top 10, each with a **🎮 Join** button (more than 10 of them: a "Join another game…" menu), then
the top 10 games as big cards, and at the bottom the **➕ Add a game** button. The bot posts them once (silently) when the board channel is set and from then on only edits
them, so a game starting never creates a new post, notification or unread badge. Unused messages show a small "·"
at the top of the board.

Button presses show up right away. Everything else is refreshed every 60 seconds (configurable). It is deliberately not live, to stay well within
Discord's rate limits.

### Planned events

Members plan events ahead, e.g. `/event game:World of Warcraft when:Friday 20:00`. An **events channel**
holds one **calendar message** that the bot keeps up to date (it is edited in place, so new events never push
older ones out of sight):

- a **calendar picture** of this week and next as a **day list**: one full-width row per day, each event on one
  line as a coloured chip with its time, the whole game name and how many are going (`4/5 going`, `FULL 5/5`).
  Discord shows pictures only about 565 pixels wide on PC, so a row per day (instead of seven narrow day tiles)
  keeps names readable. The month is the picture's title (e.g. "December 2026"), the rows show only weekday and
  day number, and a new month inside the two weeks gets its own heading ("JANUARY"). Today is outlined in red
  and marked TODAY, past days are dimmed, a running event shows
  **NOW**, and more than 3 events on a day show as "+N more". Every game keeps its own colour,
- **Who's coming** for the next 7 days: per event the time, game, count, organizer and note, and everyone going (✅)
  or maybe (🤔) as clickable names. Nobody gets pinged by this list,
- a menu to **pick an event**: it opens that event's card just for you, with the game's artwork, everyone who
  is going or maybe coming, and the buttons **✅ Going**, **🤔 Maybe**, **Can't make it** (and **Cancel event** for
  the organizer and admins),
- **🗓️ My events** lists the events you're going to or maybe joining (in your own time) with a menu to reopen
  any of them and change your sign-up, also after you dismissed its card.
- **📋 All upcoming** lists every planned event, also those months ahead that the two-week picture doesn't show,
  grouped by month with weekday, date and time (in your own time zone), just for you. A menu under it opens any
  event's card. With more than 25 events a month menu comes first (a Discord menu holds 25 entries).
- **➕ Plan an event** opens a private **date picker** first (Dominik picked this design): a picture of the month
  (past days dimmed, today outlined, a dot on days that already have an event, the picked day in red) and four menus:
  **month** (this one and the next 11), **day**, **hour** (0-23 hr, 24-hour clock) and **minutes** (5-minute
  steps: 0, 5 ... 55 min). A Discord menu holds at most 25 entries and a month has up to 31 days, so when more days are left the
  day menu shows the first 24 plus **More days: 25-31 →**, which switches it to the rest (with **← Back to 1-24**). Every pick redraws the picture and
  spells the date out ("Picked: Monday, 14 June 2027 at 20:30"). Nothing is typed, so nothing can be mistyped, and
  a time that has already passed is refused right in the picker. **Next: game and details** opens a short form with
  the picked date on top and the **game**, **duration** (1 to 12 hours, 2 by default), **🔔 Reminder** and an
  optional **note**. A player limit is set with `/event ... slots:5`.
- The "Planned ..." answer shows the date in full (weekday, day, month, year, in each reader's own time) and has
  **🗓️ Change date or time** and **📝 Add a note**. The organizer and admins also find **🗓️ Change date or time** on
  the event's card. It opens the same picker, set to the event's date; **Move it** updates the calendar and the
  Discord event, keeps the duration, sends the reminder again before the new start and DMs everyone signed up. The
  event journal records the move.

**Every member sees event times in their own time zone.** The "Who's coming" list, event cards, reminder DMs
and confirmations use Discord timestamps, so an event planned for 20:00 Berlin time shows as 19:00 for a member in
Scotland. The calendar picture can't (one picture for everyone), so it is labelled e.g. "Berlin time (CET)". The
event menu under the shared calendar is plain text, so it shows only day and game ("Thu 17.12. · Valheim") and
no clock time; in your private `/events` view the menu shows the time in your own time zone.

**Planning in your own time:** Discord doesn't tell bots anyone's time zone, so the first time a member presses
**➕ Plan an event**, the bot asks once: "Is it London (UK, Ireland, Portugal) · now 23:48?" with a **Yes** button
and a list of common zones. The guess comes from their Discord language (English UK → London, German → Berlin;
US English says nothing, so it suggests server time). The pick is remembered; `/timezone` changes it (e.g.
`/timezone zone:Scotland`, `Europe/London`, `reset` = server time). Then the times they pick in the date picker
or type in `/event` are their own (Luna picks 19:00 → the event is at 20:00 Berlin), and their private
`/events` calendar, picture included, is drawn in their time zone. The form says which zone it uses.

Without `/timezone`, times are typed in server time (Europe/Berlin by default), in English or German: `Friday 20:00`, `fr 20 uhr`,
`tomorrow 19:30`, `morgen 19.30`, `24.12. 18:00`, `20:00` (today, or tomorrow if that's passed), `in 2h`. If the bot
can't read the time, nothing is saved and its answer has a **Fix it** button that opens the date picker.

**Reminders are opt-in:** only when the organizer ticks **🔔 Reminder** (or uses `/event ... reminder:True`),
everyone who is going or maybe gets a **DM 15 minutes before** the start. There is no ping in the channel, so
nobody else gets a notification. Such events show a 🔔 in the calendar list, the event menu and on the
event card. Members who don't accept DMs from server members simply get none (the bot logs it once). When an event is cancelled, everyone signed up gets a DM. If the bot has the
**Create Events** permission, every event also shows up in the server's **Events** list (with the game's
artwork); cancelling it there is done by cancelling the event in the calendar.

### Raid-Helper events in the calendar

If the server also uses the **Raid-Helper** bot for raid sign-ups, RedBot can show those events in its event
calendar too, so members see everything in one place. An admin turns it on once with
`/redbot events raid-helper api_key:<key>`. The key is the server's Raid-Helper API key: get it with Raid-Helper's
`/apikey` command or on the Raid-Helper website (server settings). RedBot checks the key before saving it and
stores it encrypted, like the game server passwords.

- **Sign-ups stay in Raid-Helper.** An imported event's card shows who signed up in Raid-Helper (Tentative,
  Bench and Queued count as 🤔 maybe, Absence as not coming, every class or role as ✅ going) and a
  **📝 Sign up in Raid-Helper** button that opens the Raid-Helper post. It has no Going/Maybe, move or cancel
  buttons: changes are made in Raid-Helper, and the calendar follows.
- **Stays up to date by itself:** RedBot asks Raid-Helper every 5 minutes, and a few seconds after Raid-Helper
  posts something or the post of an imported event changes (someone signs up, the raid is moved). It only looks
  at who posted, so it needs no extra Discord permission or intent.
- Title, start, end (2 hours if the Raid-Helper event has none), the leader as organizer and the first line of the
  description as the note are taken over. An event deleted in Raid-Helper leaves the calendar; one that already
  started stays until it ends.
- Imported events get no RedBot reminder DM and no extra entry in Discord's Events list (Raid-Helper has its
  own reminders and can create Discord events itself), so nothing arrives twice.
- Options: `channel:#raids` imports only events posted in that channel (`all_channels:True` undoes it),
  `game:World of Warcraft` gives imported events that game's picture and colour (`game:none` removes it),
  `stop:True` turns the import off and takes upcoming Raid-Helper events off the calendar. Without options the
  command fetches right away and says how many events it sees, or what went wrong, with Raid-Helper's own
  reason when it gives one (e.g. a key that Raid-Helper no longer accepts; the bot log says it too, once).
- RedBot uses Raid-Helper's current API (v4). The bot's host must be able to reach `raid-helper.dev` over HTTPS.

### Event journal (admins)

`/redbot events journal start:01.12. end:17.12.` (dates like `01.12.`, `1.12.2026`, `2026-12-01` or `today`;
default the last 30 days, at most a year) shows, just to the admin:

- an **overview**: every event in that range, newest first, with ✅ happened / 🗑️ cancelled / 🗓️ upcoming, the
  organizer and how many were going, maybe and dropped out,
- a menu to **open one event's timeline**: who planned it (and whether with 🔔 reminder), every sign-up change
  (→ Going, → Maybe, → Can't make it) with its time, cancellation, how many reminder DMs went out, and the final
  list. Times show in the admin's own time zone,
- **📄 Download CSV**: one row per timeline line for all events in the range (opens in Excel; times in server time).

The full history is recorded since v0.11. For older events only each member's final status and when they set it
are known; those lines say "from before the journal started".

### Stats

`/stats` shows the most-played games (hours and number of players) and the most active members of the last
7 days, 30 days or all time, as the same poster picture as the activity recap below (if the bot may attach files
in that channel, otherwise as text). `/stats member:@someone` shows one member's games as a text card. For a
regular post in a channel, see the activity recap below.

Play time comes from automatic detection only. Manual entries (`/playing`, **Add a game**) say "I'm playing this
these days" and can stay on the board for days, so they don't count as play time. A single stretch counts
at most 12 hours (a game left running overnight), and anything under a minute is ignored. Stats start counting
with this version, older play time wasn't recorded.

### Activity recap

A regular post that sums up what the server played: one picture with the hours played, members, games and events,
a podium with the artwork of the three most played games, the most active members and the games that were new
on the server. Below the picture the top members are clickable names (no pings). Admins choose with
`/redbot recap setup`:

| Option | What it does | Default |
| --- | --- | --- |
| `channel` | Where the recap is posted (needed the first time) | |
| `every` | Every week, every 2 weeks or every month | every week |
| `weekday` / `month_day` | Which weekday, or which day of the month (1-28) | Monday / 1 |
| `time` | Time of day in server time (`TIMEZONE`), e.g. `20:00` | 10:00 |
| `look_back_days` | How many days it covers. `0` = everything since the previous recap | 0 |
| `keep_for` | How long the post stays up: `2h`, `90m`, `3d`, `1w`, or `keep` | keep |

Example: a monthly post that's only up for 2 hours:
`/redbot recap setup channel:#general every:Every month month_day:1 time:20:00 keep_for:2h`.
Every option you leave out keeps its saved value, so `/redbot recap setup keep_for:1d` only changes that.
`/redbot recap setup` without options shows the settings and when the next recap comes. `/redbot recap now` shows
a private preview of the last days; `post:True` posts it in the recap channel right away.

- A recap covers whole days up to midnight before the post (a monthly recap on the 1st covers the whole previous month).
- Posts that should disappear are remembered in the database, so they are deleted even after a restart.
- If the bot was offline when a recap was due, it posts the newest missed one when it's back (only one).
- "New" games are games nobody on the server played before. The first recap after the bot started counting play
  time shows no new games, because every game would look new.
- The recap is posted **normally (not silently)**, so members get a notification for it like for any new message
  in that channel. It still @mentions nobody: names are clickable but don't ping, so whether a member gets a push
  notification depends on their notification setting for that channel (*All Messages* vs *Only @mentions*).
- The bot needs **Attach Files** in the channel for the picture; without it the recap is posted as text.
- The recap replaces the old weekly stats post: servers that had `/redbot stats weekly` switch over automatically
  (same channel, every Monday at 10:00, kept).

### Easter eggs ("nice.")

A few small 69 jokes for the Redemption guild (Dominik). They stay tasteful because the bot posts in shared
channels: the only joke word is "nice." plus a gold 69 medal, and nobody is pinged for them.

- **Nice award in the recap:** a gold card under the recap poster lists members who
  - played exactly **69 h** (or 6 h 9 min) in the recap period, as the poster shows it (68.5 to 69.4 h reads "69 h"),
  - crossed **69 h** (or 690 h) in one game, counted over all time,
  - started their **69th** (or 690th) game session, counted over all time.

  Each award is given once per member and reason, so a recap with a long look-back doesn't repeat it. Exact hits
  are rare; the all-time milestones make sure every regular gets one eventually. When the whole server played
  69 h, the poster's PLAYED number turns gold.
- **/stats:** any time that reads 69 gets "(nice)", the server-wide `/stats` poster shows the gold card for exact
  hits, and `/stats member:` shows how many nice awards the member has collected.
- **Event calendar:** 6 September (6.9.) is Nice Day, a gold row marked "nice.".
- **Board and Blackboard:** a sale of exactly -69 % or a price ending in 69 cents gets a "nice price" tag. The 69th
  note ever pinned on the server gets a gold frame ("Note #69 on this blackboard. nice."). Removed notes count too.
- **Events:** the server's 69th planned event gets a gold frame on its event card ("#69, NICE.").
- **Game servers:** a server card with exactly 6 / 9 players gets a gold frame and "nice." after the players bar.

- **`/nice`:** the Nice hall of fame, only for whoever asks: every member with awards, most first, with their latest
  award and your own count. It's in the command list like every command (Discord can't hide one), but nothing
  explains it.

Admins switch all of it off (or on again) with `/redbot easter-eggs on:False`. It's on by default.

**Prices** (Dominik picked design A): every board card shows the game's price, all the time, not only
during a sale. RedBot compares **Steam**, **GOG** and the **Microsoft Store** and shows the cheapest in € and £:

`💶 Best price: -35% 19,49€ · £16.24 at GOG · Steam 29,99€` (the store name links to the store page)

- During a sale the cheapest store's discount is drawn into the picture as a red badge (**-35% at GOG**,
  **-50% on Steam**).
- **💶 All prices (N)** opens a private list of every store with its price in € and £, the old price during a sale,
  and a link to each store. A store without a price is never shown.
- Games that are only on Steam keep the plain Steam line (`💶 Steam: 29,99€ · £24.99`, or
  `🏷️ Steam sale: -50% ...` with the old price). Games that aren't on Steam get GOG / Microsoft Store prices too.
- Only official stores, no key resellers. No API key is needed. GOG and the Microsoft Store are found by the game's
  exact name; an edition with another name ("... Remastered", "... 2026 Edition") is not matched automatically.
  Admins set the right store page with `/redbot prices store-link`, or hide a store for a game.
- Prices are checked in the background, two games per board refresh and each game every 6 hours, so the board never
  waits for a store. If a store doesn't answer, the last known price stays and it's tried again in 30 minutes.
- Why not more stores: Battle.net, Epic, Humble and Fanatical have no public price API (only their own store pages, which may
  not be scraped). IsThereAnyDeal, which covers them all, has paused new API keys until 2027.

**Looking for players?** That moved to the [Blackboard](#blackboard) in 0.24 (Dominik): the board shows who
plays what, the Blackboard who *wants* to play what. Cards no longer have an LFG button or "looking for players"
lines.

### Blackboard

"I'd like to play X, who's in?" A **blackboard channel** collects these notes, also for games nobody plays yet:

- **📌 Pin a note** (always the newest message, at the bottom of the channel) opens a form: the **game**, **when,
  roughly** (optional, e.g. "this weekend", "sometime in January"), **how many players in total** (optional,
  typed: a number from 2 to 50, you included; empty = any number welcome) and an optional **note**.
- Each note is **its own message**, posted normally so members get a notification that someone wants to play
  something (names are clickable but nobody is pinged). After a new note the bot moves the **📌 Pin a note** message
  below it (deletes and posts it again silently), so the button stays at the bottom.
- A note shows the game with a **flat picture strip** (the board's game picture cut to 1200x300, so every note is
  exactly as wide as the others and stays short; Dominik picked this design; needs **Attach Files**, else the
  picture shows small on the right) and its store link, when, who pinned it, **🟢🟢⚪⚪ 2 of 4** with everyone
  who's in, the note, and the **price** like on the board: the best price of Steam, GOG and the Microsoft Store in
  € and £ (or the Steam price when only Steam has it), with the discount and old price during a sale (checked every
  6 hours, no API key needed). It turns green with **READY TO PLAN** once enough people are in. Without a number it shows "3 in · any
  number welcome" and can be planned any time.
- Buttons: **✋ I'm in**, **📅 Plan event**, **Leave**, **🗑️ Remove** (whoever pinned it and admins), and
  **💶 All prices (N)** when more stores than Steam are known.
  When someone presses **✋ I'm in**, whoever pinned the note gets a DM with their (clickable) name and a link to
  the note, so they can get talking.
- **📅 Plan event** (anyone who's in) opens the usual event date picker with the game and note filled in. When the
  event is saved, everyone who was in is signed up as **Going** and gets a DM, and the note comes off the board.
  Needs an events channel (`/redbot events channel`).
- A note comes off the blackboard by itself **21 days** after it was pinned unless it's planned before.
- **📋 My notes**: the notes you pinned or are in, with links.

### Release calendar

(Called "Game wishlist" until 0.24; only the name changed.) Games members are **waiting for** (not out yet, early
access, or a DLC coming) live in a **release calendar channel**, in one message that the bot edits in place (no new
posts, no pings):

- a **release timeline** picture: one row per game, the next 12 months as columns, a coloured dot for each date
  (🟠 beta / early access, 🟢 release, 🔵 DLC/season), a red "today" line, and how many will buy it. Rough dates
  ("Q3 2027", "Summer") get a soft bar over the months they could fall in; dates further away and "TBA" go into
  the **Later** column,
- **Who will buy what** under it, with clickable names and what each person will buy
  (`🛒 @Luna (Early access) @Dominik · ⭐ @Seraneri`),
- a menu to **open a game** (just for you): all its dates (with "in 3 weeks" for exact days), platforms, links, a note,
  who will buy and who is interested, and the buttons **🛒 I'll buy it** (asks which part: beta / early access,
  release, a DLC), **⭐ Interested** and **Not for me**. **Everyone** can **✏️ Edit game & dates** and **📝 Links & note** (dates move,
  and whoever added it may not be around); the card shows who changed it last. **🗑️ Remove** (the game and
  everyone's sign-ups) is only for whoever added it and admins,
- **➕ Add a game** and **📋 My games**.

**➕ Add a game** opens one form with everything needed: the **game**, its dates in one field each
(**🧪 Beta / Early access**, **🚀 Release**, **➕ DLC / Seasons**) and the **platforms**. All dates are optional. A date
can carry a name (`Open beta: 9 Jan 2027`, `Season 1: Q3 2027`); DLC / Seasons takes one per line. Submit, and the
game is on the release calendar.

**Links and a note** are optional extras: the **📝 Links & note** button on the game's card opens a second small form
(Discord can't open it straight from the first form's Submit).

Beta and early access are one kind of date: both mean "play it before the release".

Dates can be exact (`9 Jan 2027`, `09.01.2027`) or rough: a month (`Feb 2027`), quarter (`Q3 2027`), half
(`H2 2027`), season (`Summer 2027`), `early/mid/late 2027`, a year, or `TBA`. German month names work too.

**Steam fills the gaps** (no API key needed): if the game is on Steam, the bot adds the store link, the artwork and,
if no release date was typed (or it was typed as TBA), Steam's release date, marked "from Steam" and checked again
once a day. Platforms come from Steam too if none were typed (Steam only knows PC/Mac/Linux, so type consoles
yourself). Steam doesn't know betas or DLC seasons: those are typed.

A game leaves the release calendar by itself **30 days after its last date has passed**. Games with a TBA date stay.

### Game servers

For games that members host themselves (Valheim, Minecraft, ARK, ...), a **servers channel** lists one card per
server, edited in place like the board. The cards are sorted by **last played**: servers nobody has played on yet at
the top, the one played most recently further down, and servers with players right now at the very bottom (next to
the newest chat messages). A card is **posted normally (not silently)** when it first appears, e.g. a new server
or a new servers channel, so members get a notification for it. Status changes and reordering only edit the
existing messages, so they notify nobody. Each card shows:

- a big **🟢 ONLINE / 🔴 OFFLINE** badge, the game with its wide artwork, a **players bar**
  (`🟩🟩🟩⬛⬛⬛⬛⬛⬛⬛ 3 / 10 players`), the server's name, who hosts it, and **🕒 online since / offline since** (e.g. "2 hours ago").
  That time only changes when the status really changes; it is saved, so bot restarts and updates don't reset it.
  Below it, **👥 Last players**: when a check last found someone on the server ("right now" while people play;
  needs the Steam query, a port-only check can't count players),
- **🔒 Login details: ask the host if you can't see them**: the card doesn't name the role that may see them,
- **🔑 Show login**: the join address and password, shown **only to the person who pressed it**, and only if they
  have the role the host picked (the host and admins always can). Everyone else is told whom to ask. The login is
  never in the card itself,
- **✏️ Manage** (host and admins): change the details, **check now** (shows exactly what answered or why not) or
  remove the server,
- **➕ Add a server** on the top message: a form with the game, the join address, an optional password, **who may
  see the login** (a role) and an optional **query address:port** (the status check address). That field starts
  empty and is never filled in for you, not even with port + 1: type the query port yourself (Valheim: 2457), or
  leave it empty to check the join address exactly as typed. **Change details** shows it empty again unless you
  typed one.

The status also shows up elsewhere: on the **event card** ("🟢 Server online · 3/10 players right now"), in the
**event calendar** for events in the next 24 hours (just online/offline, so the calendar isn't edited every
time someone joins), and on the game's **board card**.

How the status is checked: not with a ping. A ping only shows that the *machine* is up, and the bot runs on the
same machine as the game servers, so it would always say "online". Instead the bot asks the game itself, every
60 seconds:

1. the **Steam server query** (A2S) on the status check port. Every Steam dedicated server answers it, with the
   server name and player count. The bot uses exactly the address and port that were entered, it doesn't guess
   other ports. Valheim answers on its **query port = game port + 1** (game `2456` → query `2457`), so put
   `…:2457` into the status check field,
2. otherwise a **TCP connection** to the port (Minecraft, Terraria, FiveM ...): online/offline only, no players.

A server counts as offline after two failed checks in a row, so one lost packet doesn't make it flicker. Valheim
started with **`-public 0`** (hidden from the in-game server list) or `-crossplay` does not answer the Steam query;
for such a server the status stays "offline" (see Troubleshooting).

Servers can run **anywhere**: on the bot's machine or at a member's home or rented server. The status is checked at
the **join address** (e.g. `myserver.net:2456`) unless the form's status check field says otherwise. For a server on
the bot's own machine, admins type `host` there: it means "the machine the bot runs on", also from inside the
Docker container (a machine often can't reach itself through its own public address).

Who can add servers: admins, plus members with the role set by `/redbot servers host-role`. Hosts can only change
their own servers. **Members who aren't admins can only enter public internet addresses**: `host`, `localhost` and
LAN addresses (`192.168.x.x`, `10.x.x.x`, ...) are refused, also if a domain points there later. Otherwise anyone
could use the bot to look into the network of the machine it runs on. Admins may use them.

Passwords are stored **encrypted** in the database and never written to the log. The key is `SERVER_SECRET_KEY`
from `.env`, or, if that's empty, the file `redbot-secret.key` that the bot creates next to the database (in the
data volume with Docker). Be aware what this protects: a copy or backup of the database alone is useless without
the key, but anyone with access to the host machine can read both. Keep the key file when moving the database; if
it's lost, hosts have to enter their passwords again (the bot tells them so).

## Commands

| Command | Who | What it does |
| --- | --- | --- |
| `/playing game [days]` | everyone | Same as the **Add a game** button: show yourself as playing a game, for `days` (default 1, max 14). Use it once per game; running it again for the same game updates that entry. |
| `/stop-playing` | everyone | Removes all your entries. Games Discord detected stay under "Played recently" (use **Leave** on a card to remove yourself from a game); games you added by hand are gone. |
| `/version` | everyone | Show which version of the bot is running and since when. |
| `/auto-detect enabled` | everyone | Turn automatic detection of your Discord activity off or on for yourself. |
| `/event game when [note] [slots] [hours] [reminder]` | everyone | Plan an event. `slots` = max. players, `hours` = about how long (default 2), `reminder:True` = DM everyone signed up 15 min before. You're signed up automatically. |
| `/timezone [zone]` | everyone | Your time zone for planning (`Europe/London`, `London`, `Scotland`, ...). Empty = show it, `reset` = server time. Usually not needed: **Plan an event** asks once. |
| `/events` | everyone | Show the event calendar just for you (handy outside the events channel). |
| `/stats [period] [member]` | everyone | Most played games and most active members (last 7 days, 30 days or all time), or one member's games. |
| `/redbot events channel channel` | Manage Server | Choose the channel for the event calendar. The old calendar message is removed. |
| `/redbot events raid-helper [api_key] [channel] [all_channels] [game] [stop]` | Manage Server | Show the server's Raid-Helper events in the event calendar (see "Raid-Helper events in the calendar"). `api_key` is needed once; without options it fetches right away and shows the status. |
| `/redbot events journal [start] [end]` | Manage Server | Event journal for a date range (e.g. `start:01.12. end:17.12.`, default the last 30 days): every event, who signed up, switched or dropped out, and when. Pick an event for its timeline; **📄 Download CSV** for everything. |
| `/redbot recap setup [channel] [every] [weekday] [month_day] [time] [look_back_days] [keep_for]` | Manage Server | Activity recap: where and when it's posted, how many days it covers, how long it stays up (e.g. `keep_for:2h`). Without options: show the settings and the next post. |
| `/redbot recap now [post]` | Manage Server | Private preview of the recap; `post:True` posts it in the recap channel now. |
| `/redbot recap off` | Manage Server | Stop posting the recap. |
| `/redbot board channel channel` | Manage Server | Choose the board channel. Old board messages are removed. |
| `/redbot board refresh` | Manage Server | Rebuild the board right now. |
| `/redbot board game-icon game image_url` | Manage Server | Set the picture for a game if the automatic one is wrong or missing. It replaces the automatic artwork everywhere the game is shown: board card, game server card, event and release calendar cards, Discord events (also ones already planned) and the recap picture. Use a direct image link (`.png`/`.jpg`/`.webp`). |
| `/redbot board game-link game [url]` | Manage Server | Set the store link behind a game's name on the cards, e.g. Battle.net for WoW (`https://` only). Kept when the game is looked up again. Leave `url` empty to go back to the automatic (Steam) link. |
| `/redbot prices store-link game store [url] [hide]` | Manage Server | Fix a store's price for a game: `store` is GOG or Microsoft Store, `url` the game's page in that store (e.g. the right edition), `hide:True` stops showing that store for the game. Without `url` and `hide`: back to automatic. The new price shows right away. |
| `/redbot board remove game [ignore]` | Manage Server | Take a game's card off the board right away, even with people on it (pick it from the list). Everyone is removed from it; members still in the game aren't put back until they play something else. The card returns when someone plays it again or adds it by hand. `ignore:True` also puts it on the ignore list, so playing it never brings it back (adding it by hand still works). |
| `/redbot board ignore game` | Manage Server | Never pick up this game automatically (e.g. launchers like CurseForge). `/playing` still works for it. |
| `/redbot board unignore game` | Manage Server | Detect an ignored game automatically again. |
| `/redbot board retention days` | Manage Server | How many days a game stays on the board after someone last played it (default 7, max 30). `0` shows only what people play right now. |
| `/redbot servers channel channel` | Manage Server | Choose the channel for the game server list. The old list messages are removed. |
| `/redbot release-calendar channel channel` | Manage Server | Choose the channel for the release calendar (was `/redbot wishlist channel` before 0.24). The old message is removed. |
| `/redbot blackboard channel channel` | Manage Server | Choose the channel for the Blackboard. Notes already pinned move over; the **📌 Pin a note** button goes to the bottom. |
| `/redbot servers host-role [role]` | Manage Server | Members with this role can add their own game servers. Without a role: only admins. |
| `/redbot servers list` | Manage Server | Show every saved game server (also dead ones) with status and since when, when players were last on it, status check address and host, and pick one to change, check or remove. |
| `/redbot servers remove server` | Manage Server | Remove a saved game server, e.g. one that doesn't exist any more. Pick it from the list Discord suggests. |
| `/redbot backup channel [channel]` | Manage Server | Private channel (only admins can see it) that gets the daily database backup, so it survives a broken disk on the server. Posts one right away. Empty: stop posting. |
| `/redbot backup now` | Manage Server | Back up the database now (saved on the server and posted to the backup channel). |
| `/redbot backup status` | Manage Server | When the last backups were made, how many are kept, and whether a copy goes off the server. |
| `/redbot private-replies minutes` | Manage Server | How many minutes the bot's private replies ("Only you can see this") stay before they disappear (default 5, `0` = never, max 14). |
| `/redbot easter-eggs [on]` | Manage Server | Turn the 69 easter eggs ("nice.": recap Nice awards, "(nice)" in /stats, Nice Day, nice price, gold note/event #69, gold 6/9 server) on or off. Without `on`: show the setting. On by default. |
| `/redbot board debug member` | Manage Server | Show which activities the bot sees for a member and why they are or aren't on the board. |

All server management commands start with `/redbot`. Discord shows them only to people with the **Manage Server**
permission; you can change who sees them under Server Settings → Integrations → RedBot.

Rules: what a member types with `/playing` for a game wins over what is detected for the same game. A member can
have entries for several games; Discord itself only shows one detected game at a time.

## Setup

### 1. Create the bot in Discord

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications) and create an application.
2. **Bot** tab: reset/copy the token. Enable **Presence Intent** and **Server Members Intent**
   (only needed for automatic detection; set `AUTO_DETECT_GAMES=false` otherwise).
3. **OAuth2 → URL Generator**: scopes `bot` and `applications.commands`; bot permissions
   *View Channels*, *Send Messages*, *Embed Links*, *Attach Files* (for the event calendar picture),
   *Read Message History*, and optionally *Create Events* (so planned events also show up in the server's Events
   list). That is `permissions=117760` in the invite link, plus 17592186044416 for Create Events. Open the URL and
   add the bot to the server. Already added? Just give the bot's role **Attach Files** (and **Create Events**) in
   Server Settings → Roles, no new invite needed.
4. Optional, the icon: **General Information → App Icon** and **Bot → Icon** both take
   `assets/icon/redbot-icon-bot-1024.png` (see [App icon](#app-icon)).
5. Optional, the profile banner: **Bot → Banner** takes `assets/banner/redbot-banner-1500x600.png`
   (see [Profile banner](#profile-banner)).

### 2. Run it

Pick the section that matches the server.

#### Windows Server with Docker (Windows containers)

For Docker on Windows Server, where `docker info` shows `OSType: windows`. Linux images don't run there,
so the bot has its own Windows image ([Dockerfile.windows](Dockerfile.windows)).

In PowerShell:

```powershell
git clone https://github.com/Celevius/RedBot.git
cd RedBot
powershell -ExecutionPolicy Bypass -File .\scripts\windows\docker-deploy.ps1   # first run creates .env
notepad .env                                                                  # put DISCORD_TOKEN=... in
powershell -ExecutionPolicy Bypass -File .\scripts\windows\docker-deploy.ps1   # builds and starts the bot
cmd /c "docker logs -f redbot 2>&1"                                            # should say "Logged in as ..."
```

The deploy script waits until the bot is logged in and healthy. If the new build doesn't get there, it starts
the version that ran before again. The data lives in the `redbot-data` volume and is kept on every update.

Then set up health alerts once (see [Automatic updates and health alerts](#automatic-updates-and-health-alerts)).
`-NoAutoUpdate` installs only the watchdog, so nothing is updated without a person:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\windows\install-host-tasks.ps1 -NoAutoUpdate   # elevated PowerShell
```

**Updates are installed by hand.** To install a new release, run in the RedBot folder:

```powershell
git pull
powershell -ExecutionPolicy Bypass -File .\scripts\windows\docker-deploy.ps1
```

Also run the deploy script after changing `.env`.
Don't start the bot with any other script or task: Docker starts it again after a reboot by itself.

Good to know:
- The Windows version inside the image has to match the host. The script detects it (Server 2019 → `ltsc2019`,
  2022 → `ltsc2022`, 2025 → `ltsc2025`). After an in-place upgrade of the host, just run the script again.
- The first build downloads the Windows Server Core base image (several GB) and Python from python.org, so it takes a while.
- `docker compose` isn't needed and often isn't installed with Docker on Windows Server. The script does the same job.

#### Windows Server without Docker

This is the lighter option, with no multi-GB image. Install [Python 3.12 or 3.13](https://www.python.org/downloads/windows/)
for all users, then in an **elevated** PowerShell:

```powershell
git clone https://github.com/Celevius/RedBot.git
cd RedBot
powershell -ExecutionPolicy Bypass -File .\scripts\windows\install-task.ps1   # creates .venv and .env
notepad .env                                                                 # put DISCORD_TOKEN=... in
Restart-ScheduledTask -TaskName RedBot   # or: Stop-ScheduledTask RedBot; Start-ScheduledTask RedBot
```

This registers a scheduled task that starts at boot as SYSTEM and restarts the bot if it crashes.
Logs are in `logs\redbot.log`. To update: `git pull`, run `install-task.ps1` again (it updates the packages),
then restart the task. To remove it, run `install-task.ps1 -Uninstall`.

#### Linux (Docker)

Works on any Linux machine, including a Raspberry Pi:

```bash
git clone https://github.com/Celevius/RedBot.git && cd RedBot
cp .env.example .env        # put the bot token into .env
docker compose up -d --build
docker compose logs -f      # should say "Logged in as ..."
```

To update: `git pull && docker compose up -d --build`.

#### Anywhere with Python 3.11+

```bash
cp .env.example .env        # then put your token into .env
pip install -r requirements.txt
python -m redbot
```

The bot has to run 24/7. It needs very little: about 100 MB RAM, no open ports (it only connects out to Discord,
Steam, GOG, the Microsoft Store and the Discord CDN), and no database server.

### 3. Set up the board

In Discord, create a channel such as `#now-playing`, ideally where only the bot can post, then run
`/redbot board channel #now-playing`.

### 4. Optional: events and the activity recap

- Create a channel such as `#events` (again best if only the bot can post there) and run
  `/redbot events channel #events`. The calendar appears there right away. The bot needs **Attach Files**
  there for the calendar picture; without it the calendar is shown as text and the log says so once.
- Using the Raid-Helper bot too? `/redbot events raid-helper api_key:<key>` puts its events in the same calendar.
- For a regular recap run `/redbot recap setup channel:#general` (every Monday at 10:00 by default; see
  "Activity recap" for monthly posts and posts that disappear after a while).

### 5. Optional: release calendar and Blackboard

- Create a channel such as `#release-calendar` (only the bot posts there) and run
  `/redbot release-calendar channel #release-calendar`. The bot needs **Attach Files** there for the timeline
  picture (it's already in the invite link). Members press **➕ Add a game** in the channel. A channel that was set
  up as the wishlist before 0.24 keeps working; you may want to rename it in Discord.
- Create a channel such as `#blackboard` (only the bot posts there) and run `/redbot blackboard channel #blackboard`.
  Members press **📌 Pin a note** there.

### 6. Optional: game servers

- Create a channel such as `#servers` (only the bot posts there) and run `/redbot servers channel #servers`.
- Optional: `/redbot servers host-role @Server hosts` lets members with that role add their own servers.
- Press **➕ Add a server** in the channel. For a member's own server the join address (e.g. `myserver.net:2456`)
  is enough for most games. For Valheim, also put the query port into the status check field
  (e.g. `myserver.net:2457`). For a server on the bot's own machine, an admin types `host` with the port
  (e.g. `host:2457`).
  The answer tells you right away whether the bot can reach it.

## Automatic updates and health alerts

### Alerts

Alerts are posted by a Discord **webhook**, so they arrive even when the bot itself is offline.

1. Create a private channel for admins, e.g. `#bot-alerts`. Channel settings → **Integrations** → **Webhooks** →
   **New Webhook** → **Copy Webhook URL**.
2. Put it into `.env` on the server, plus who should be pinged (right-click a user → *Copy User ID*, with
   Developer Mode on):
   ```
   ALERT_WEBHOOK_URL=https://discord.com/api/webhooks/...
   ALERT_MENTION=<@123456789012345678>
   ```
3. Run the deploy script again (Docker reads `.env` only when the container is created).

What sends alerts:

| Who | When |
| --- | --- |
| The bot | The board can't be refreshed 3 times in a row (e.g. missing permissions, Discord errors), the board channel was deleted or no board channel is set. And a message once it works again. |
| Watchdog (Windows task, every 5 min) | The bot is stopped, keeps crashing, isn't logged in to Discord, or its board loop is stuck. And when it's back. While it's still down, a reminder every 6 hours. If it stays unhealthy for 15 minutes, the watchdog restarts it once. |
| Auto-updater (Windows task, every 15 min) | A new release was installed, or an update failed and was rolled back. |
| The bot (backups) | The daily database backup failed (once, and again when it works). |
| `rollback.ps1` / `restore-backup.ps1` | Someone rolled back a version or restored a backup by hand. |
| Outside service (optional) | The whole server is down, so neither the bot nor the watchdog can report anything. See below. |

**Whole server down:** create a free check on [healthchecks.io](https://healthchecks.io) (period 5 minutes,
grace 10 minutes, add its Discord or e-mail integration) and put its ping URL into `.env` as
`HEARTBEAT_URL=https://hc-ping.com/...`. The bot calls it every minute while it's healthy. When the calls stop,
healthchecks.io alerts you.

**How "healthy" is decided:** after every board refresh round, the bot writes `redbot-health.json` next to its
database. `python -m redbot.health` reads it and says *unhealthy* if the bot hasn't been connected to Discord for
5 minutes, the board loop stopped, or refreshing keeps failing. Docker runs that check every minute
(`HEALTHCHECK` in the Dockerfiles), so `docker ps` shows `(healthy)` or `(unhealthy)` next to the bot.

### Automatic updates (Windows with Docker)

*Optional, and not used on the Redemption server, where updates are installed by hand (see above).*

`scripts\windows\install-host-tasks.ps1` (elevated PowerShell) registers two scheduled tasks that run as SYSTEM,
also when nobody is logged in: **RedBot Auto-Update** (every 15 minutes) and **RedBot Watchdog** (every
5 minutes). It also warns about other tasks that start the bot, and posts a test alert.

Each auto-update run:
1. Looks up the newest release (`vX.Y.Z` tag) on GitHub and the version of the running container.
2. If there is a newer one, puts the folder on that release. Local edits to tracked files (e.g. `.env.example`)
   are discarded so they can't block the update. `.env` and the data volume are kept.
3. Builds it, **backs up the database** (`redbot-before-update-...zip`, see [Backups](#backups)) and replaces the
   container. If the new version isn't logged in and healthy within about
   7 minutes, the previous version is started again and the folder is put back. That release isn't tried again;
   the next newer one is.
4. Posts the result to the alert channel.

A bot that was stopped on purpose (`docker stop redbot`) is not updated or started. Useful commands:

```powershell
Start-ScheduledTask -TaskName "RedBot Auto-Update"                      # check for an update now
powershell -ExecutionPolicy Bypass -File .\scripts\windows\rollback.ps1    # go back one version (see below)
powershell -ExecutionPolicy Bypass -File .\scripts\windows\auto-update.ps1 -Resume  # end a pause after a rollback
powershell -ExecutionPolicy Bypass -File .\scripts\windows\auto-update.ps1 -Force   # retry a failed release
Get-Content .\logs\auto-update.log -Tail 30                             # what happened
powershell -ExecutionPolicy Bypass -File .\scripts\windows\install-host-tasks.ps1 -NoAutoUpdate  # only alerts
powershell -ExecutionPolicy Bypass -File .\scripts\windows\install-host-tasks.ps1 -Uninstall     # remove both
```

Without Docker (`install-task.ps1`) or on Linux there is no auto-updater yet: update with `git pull` and the
steps of that section. The bot's own alerts and `HEARTBEAT_URL` work everywhere.

### Rolling back an update (Windows with Docker)

The auto-updater already goes back by itself when a new version doesn't start. `rollback.ps1` is for an update that
starts fine but breaks something (for example the board looks wrong). In an elevated PowerShell in the RedBot folder:

```powershell
.\scripts\windows\rollback.ps1 -List              # what runs, what can be rolled back to, which backups exist
.\scripts\windows\rollback.ps1                    # back to the version before the current one
.\scripts\windows\rollback.ps1 -Version 0.20.4    # back to a specific release
.\scripts\windows\rollback.ps1 -RestoreDatabase   # also put the data back to right before that update
.\scripts\windows\rollback.ps1 -PauseUpdates      # and install nothing new until auto-update.ps1 -Resume
```

It backs up the database first, starts the previous version (kept on the server as image `redbot:previous`, so this
takes under a minute; older versions are built first), puts the folder on that release and posts to the alert
channel. The version you left is not installed again; the **next** release is, as usual. Members' entries, stats and
events from since the update are kept unless you add `-RestoreDatabase`. The host scripts in `scripts\windows` stay
at the newest version, so the watchdog and this script keep working after going back.

Rolling back keeps the data because database changes are backward compatible (only new tables and columns with
defaults). `tests/test_rollback_safety.py` checks that the two newest releases can open a database written by the
current code.

Linux (Docker): `git checkout vX.Y.Z && docker compose up -d --build` goes back to a release.

## Backups

The bot backs up its database (board, stats, events, recaps, wishlist, game servers) **every day** after
`BACKUP_HOUR` (default 4:00, in `TIMEZONE`), and the Windows auto-updater makes one **right before each update**.
A backup is a zip with the database (checked with SQLite's integrity check) and the game server password key.

| Where | What |
| --- | --- |
| `backups` folder in the data volume (`C:\data\backups` in the container) | The newest `BACKUP_KEEP_DAYS` daily backups (default 14) and the last 5 from before updates. |
| `BACKUP_COPY_DIR` on the host (default: the `backups` folder in the RedBot folder) | The Windows watchdog copies every new backup there within 5 minutes and keeps copies for 30 days. Survives the Docker volume being deleted. **Point it to another disk or a network share** (e.g. `BACKUP_COPY_DIR=D:\RedBot-backups`) so a broken disk doesn't take the backups with it. |
| **Backup channel in Discord** (`/redbot backup channel #channel`, recommended) | The daily backup is also posted to a private channel, **off the server**, so a broken disk doesn't take it along (Dominik's choice). Only a channel @everyone can't see is accepted, and only while the bot is in one server (the file holds every server's data). This copy leaves out the password key, so saved game server passwords can't be read from it. Up to 10 MB. |
| `BACKUP_WEBHOOK_URL` (optional, host) | Same, to a Discord webhook set in `.env`. |

Keep a copy of `.env` somewhere safe as well (it has the bot token and, if set, `SERVER_SECRET_KEY`).

Restore (Windows with Docker, elevated PowerShell in the RedBot folder):

```powershell
.\scripts\windows\restore-backup.ps1 -List                                         # all backups, newest first
.\scripts\windows\restore-backup.ps1                                               # the newest one
.\scripts\windows\restore-backup.ps1 -File redbot-daily-2026-12-18_030000.zip      # a specific one
```

A backup from the Discord channel: download the zip, copy it to the server, then
`restore-backup.ps1 -File C:\path\to\redbot-daily-....zip`.

It backs up the current state first, stops the bot, puts the backup in place (the replaced database is kept as
`redbot.sqlite3.before-restore-<time>`), starts the bot and waits until it's healthy. Everything after the backup is
lost, so it's for real emergencies. Elsewhere: stop the bot, run `python -m redbot.backup restore <file.zip>`
(`python -m redbot.backup list` shows the backups, `python -m redbot.backup create` makes one now), start the bot.

## Configuration

All settings are environment variables (or lines in `.env`), see [.env.example](.env.example).

| Variable | Default | Meaning |
| --- | --- | --- |
| `DISCORD_TOKEN` | – | Bot token (required). |
| `DEV_GUILD_ID` | empty | Only register the commands in this one server (for a test bot). By default they're registered in every server the bot is in. |
| `AUTO_DETECT_GAMES` | `true` | Read games from members' Discord status. |
| `DEFAULT_PLAYING_DAYS` | `1` | How many days a manual entry (`/playing`, **Add a game**, **Join**) lasts by default. |
| `BOARD_REFRESH_SECONDS` | `60` | How often the board is updated. |
| `DATABASE_PATH` | `redbot.sqlite3` | Where data is stored without Docker. With Docker it is always the data volume (`C:\data` / `/data`), whatever `.env` says. |
| `LOG_FILE` | empty | Also write the log to this file (rotated at 10 MB). |
| `TIMEZONE` | `Europe/Berlin` | Server time zone: the channel's calendar picture, the event menu, the weekly stats, and what members enter when planning unless they set `/timezone`. Everything else shows each member's own time. |
| `SESSION_REMINDER_MINUTES` | `15` | How many minutes before a planned event the reminder DM goes out (only for events with 🔔 Reminder). |
| `PRIVATE_REPLY_DELETE_MINUTES` | `5` | Default for how long private bot replies ("Only you can see this") stay before they disappear (`0` = never, max 14). Admins can change it per server with `/redbot private-replies`. |
| `ALERT_WEBHOOK_URL` | empty | Discord webhook for health alerts (bot, watchdog and auto-updater). |
| `ALERT_MENTION` | empty | Who to ping in alerts, e.g. `<@user id>` or `<@&role id>`. |
| `HEARTBEAT_URL` | empty | Called every minute while the bot is healthy (e.g. healthchecks.io), to notice when the whole server is down. |
| `HEALTH_FILE` | next to the database | Where the heartbeat file for the health check is written. |
| `SERVER_CHECK_SECONDS` | `60` | How often the game servers are checked (minimum 30). |
| `SERVER_SECRET_KEY` | empty | Key for encrypting game server passwords (any text). Empty: `redbot-secret.key` next to the database is created and used. Changing it makes saved passwords unreadable. |
| `BACKUP_KEEP_DAYS` | `14` | How many daily database backups are kept (`0` = no daily backups). |
| `BACKUP_HOUR` | `4` | Local hour (`TIMEZONE`) after which the day's backup is made. |
| `BACKUP_DIR` | `backups` next to the database | Where the bot writes backups without Docker. With Docker always `C:\data\backups` / `/data/backups`. |
| `BACKUP_COPY_DIR` | `backups` in the RedBot folder | Windows host: where the watchdog copies the backups to. Best on another disk or a network share. |
| `BACKUP_WEBHOOK_URL` | empty | Discord webhook that also gets the daily backup (without the password key). |
| `GAME_SERVER_HOST` | automatic | What the status check address `host` means. Without Docker `127.0.0.1`; in Docker `host.docker.internal` or the container's default gateway (the host's virtual network card). Set it to the host's LAN IP if the automatic one doesn't work. |

## Troubleshooting

**A game server shows 🔴 offline although it's running**
1. Press **✏️ Manage → Check now** on its card: it shows which address was asked and what went wrong
   (`no answer within 3 s`, `connection refused`, ...).
2. Valheim: the status check needs the **query port** (game port + 1, e.g. 2457) reachable, and the server must be
   started with **`-public 1`**. With `-public 0` (hidden from the server list) Valheim doesn't answer Steam queries
   at all, so the bot can't see it or its players (this was the cause on Redemption's server). The same goes for
   `-crossplay`. Other games with a "private / hidden" setting may behave the same way.
3. Server at a member's home or a rented server: the bot asks it over the internet, exactly like a player's game
   does. The **query port must be forwarded** in the router and allowed in the firewall (Valheim: UDP 2456-2457, Steam
   games: the query port, often 27015 UDP; Minecraft: TCP 25565). If friends can see the server in the in-game or
   Steam server browser, the bot can too.
4. "is a private/LAN address": the status check address points to a home network or `host`. Enter the public
   address (domain or public IP) instead, or let an admin add the server.
5. Server on the bot's own machine, checked at its public address: many routers don't let a machine reach itself
   that way. An admin types `host` into the status check field (**Manage → Change details**).
6. Windows container: `host` is the container's gateway, i.e. the host's virtual network card. The Windows
   firewall must allow the game's query port (UDP) on **all** network profiles, also for the virtual Docker network
   (`vEthernet (nat)`), not only "Private". Typical sign in the log or in **Check now**: `steam:…: no answer within
   3 s` but `tcp:…: connection refused` (the machine answers, the UDP query is dropped). Fix, in an admin PowerShell
   on the host (Valheim; use the game's ports for other games):
   ```powershell
   New-NetFirewallRule -DisplayName "Valheim query (RedBot)" -Direction Inbound -Protocol UDP -LocalPort 2456-2457 -Action Allow -Profile Any
   ```
   Then press **Check now** again. Alternative: set `GAME_SERVER_HOST=<the server's LAN IP>` in `.env` and run
   `docker-deploy.ps1` again (needs the same firewall rule).
7. Test from the bot's side: `docker exec redbot C:\Python\python.exe -m redbot.gameserver auto host 2456`
   (without Docker: `python -m redbot.gameserver auto 127.0.0.1 2456`).

**"DISCORD_TOKEN is not set" in the log**
1. Check the file is really called `.env` (not `.env.txt`): `Get-ChildItem -Force .env*`
2. Check it contains the token: `Select-String DISCORD_TOKEN .env` should show `DISCORD_TOKEN=...` with the token after `=`.
3. Docker reads `.env` only when the container is **created**. After changing `.env`, run the deploy script
   again (Windows) or `docker compose up -d` (Linux). `docker restart` is not enough.

**`/redbot board channel` says "Failed to convert … to TextChannel"** (0.1.1 and older), or the bot says it isn't a member
1. In the bot's log, the line `Logged in as … in N server(s): …` must list your server. If not, the bot was added
   without the `bot` scope: open the invite link (Setup, step 1.3) again and add it to the server.
2. Make sure the bot's role can **View Channel**, **Send Messages**, **Embed Links** and **Read Message History**
   in the board channel (channel settings → Permissions). Private channels need the role added explicitly.

**Is the update really running?**
Run `/version` in Discord (0.1.4 and newer). Or check the first lines of the log: `RedBot 0.1.4 logged in as …` and `Commands registered in 1 server(s): …`.
Windows: `cmd /c "docker logs redbot 2>&1" | findstr /C:"logged in" /C:"Commands registered"`.
If the version is old, the container wasn't rebuilt: see the next point.

**Updates don't arrive (`/version` shows an old version or doesn't exist)**
With the auto-updater: check `logs\auto-update.log` and the alert channel. A release that failed to start is
skipped until a newer one comes out; retry it with `auto-update.ps1 -Force`.

Without it: the folder is probably not on the `main` branch (very early copies were on a `claude/...` branch), or `git pull`
stopped with an error. Check with `git status`: it must say `On branch main` and `up to date with 'origin/main'`.
To fix it (keeps your `.env`):
```powershell
git fetch origin
git checkout -f -B main origin/main
git branch --set-upstream-to=origin/main main
powershell -ExecutionPolicy Bypass -File .\scripts\windows\docker-deploy.ps1
```

**The board doesn't change any more / old cards stay**
Run `/redbot board debug @member`. If it says *Board channel: not set*, the bot's database no longer knows the board
(for example because the container was recreated without its `redbot-data` volume). Run `/redbot board channel` again
and delete the old board messages by hand. Check the volume with `docker inspect redbot --format "{{json .Mounts}}"`:
it should list `redbot-data` mounted at `C:\data`.

**The bot forgets its settings (board channel etc.) after every update** (fixed in the next release after 0.6.2)
Up to 0.6.2, a line `DATABASE_PATH=redbot.sqlite3` in `.env` (copied from `.env.example`) made the bot keep its
database inside the container instead of the `redbot-data` volume, so every update started with an empty
database. The deploy scripts now always put it in the volume. Check it:
```powershell
docker exec redbot cmd /c "echo %DATABASE_PATH% && dir C:\data"
```
It must print `C:\data\redbot.sqlite3` and list `redbot.sqlite3` in `C:\data`. The bot's log also says
`Database: C:\data\redbot.sqlite3` at startup.

**Someone is playing but doesn't show up on the board**
Run `/redbot board debug @member`. It lists what the bot sees:
- *No activities visible*: the member has "Share your detected activities with others" turned off
  (Discord Settings → Activity Privacy), or the bot's Presence Intent is off (Developer Portal → Bot).
- An activity with type `custom`: that's a custom status text, not a detected game. Use `/playing` instead.
- *turned auto-detect off*: the member opted out with `/auto-detect`.

**"This command is outdated, please try again in a few minutes"**
Discord still has the old version of a command cached. Since 0.1.3 the bot updates its commands in every server
at startup, so restart the bot after an update and reload Discord (Ctrl+R). On 0.1.2 and older it can take up to
an hour.

**Red `NativeCommandError` around `docker logs` in PowerShell**
Not an error. Windows PowerShell shows everything a program writes to stderr in red, and Python logs to stderr.
Use `cmd /c "docker logs -f redbot 2>&1"` to see the log without it.

**"CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate"**
Fixed in 0.1.1: the bot brings its own certificate bundle. Run `git pull` and the deploy script again
(without Docker: `install-task.ps1` again, then restart the task).

**"The argument '.\scripts\windows\docker-deploy.ps1' ... does not exist"**
You're in a folder without the script: either an older download or the wrong folder. Go to the folder that
contains `Dockerfile.windows` and run `git pull`.

## Good to know

- **Private replies clean themselves up.** Discord shows the bot's "Only you can see this" replies at the bottom of
  the channel, below the board, calendar or wishlist, until you click **Dismiss message**. The bot deletes them
  after 5 minutes (admins: `/redbot private-replies`). While you are still using one (clicking its buttons, menus
  or opening a form from it), the 5 minutes start over. Discord only lets bots delete these replies within 15
  minutes of the last click, so the maximum is 14 minutes. Replies sent before a bot restart aren't deleted.
- **Icons** are looked up in this order, none of them needs an API key:
  1. an icon an admin set with `/redbot board game-icon`,
  2. Discord's own list of games it can detect (covers Riot, Battle.net, Epic, EA, Ubisoft, Xbox PC and Steam games;
     it also maps short names like "LoL" or "CS2" to the official name so everyone lands on the same card;
     generic aliases like "Test" or "Launcher", and aliases several games share, are ignored),
  3. the Steam store (also adds a link to the store page),
  4. the artwork shown in the member's Discord activity.

  Console and mobile games are often in none of these; an admin can set their icon once with `/redbot board game-icon`.
  A picture set with `/redbot board game-icon` always wins over the automatic artwork, in every place a game picture
  shows (board, game servers, events, Discord events, wishlist cards, recap).
- **Store links** (the game's name on a card links to it) come from Steam. Games that aren't on Steam (e.g. World
  of Warcraft on Battle.net) get none, so:
  - when a member adds such a game (**Add a game** or `/playing`), the reply says the bot couldn't find it on Steam
    and offers an **🔗 Add store link** button. Members can only fill in a *missing* link, not change one,
  - admins can set or change it any time with `/redbot board game-link game url`, and go back to the automatic
    link by leaving `url` empty.

  A link set by a member or admin is kept when the bot looks the game up again. It's an `https://` link and shows
  on every card for that game (board, events, servers, wishlist).
  Discord's game list is not an officially documented API. If Discord changes it, the bot keeps working and just
  falls back to Steam.
- **Pictures that don't load are left out.** Before a card (board, servers, events, wishlist) shows a game's artwork
  or icon, the bot checks that the link really loads (once a day per link, broken ones every 6 hours). A broken
  link is replaced by the next source that works (Steam's real header picture, then Discord's cover art), or the
  card shows no picture, instead of Discord's big empty "image not found" box. Steam artwork links come from the
  store's own data, because newer games no longer have the classic `.../steam/apps/<id>/header.jpg` link.
- **Automatic detection** only sees what members share publicly in their Discord status. If someone hides their
  activity in Discord, or uses `/auto-detect enabled:False`, they're not added automatically.
- The board's 12 messages are always edited in place and re-sorted on every refresh (most played at the bottom). Games older than the retention window drop off (checked every hour). If someone deletes
  one of the messages, the bot posts a replacement silently. Leave the board channel to the bot, otherwise other
  messages end up between the cards.
- "Played recently" comes from the same play-time log as `/stats`, so after updating, the board already shows what
  was played in the days before. Very short stretches (under a minute) aren't counted.

## App icon

The icon is in [`assets/icon/`](assets/icon/): `redbot-icon-bot.svg` (editable source) plus `redbot-icon-bot-1024.png`
and `redbot-icon-bot-512.png`. Discord wants at least 512x512; upload the 1024 px PNG for the sharpest result.

Discord shows bot avatars as circles, so everything important sits inside the center circle; the corners are background only.
To change it, edit the SVG and export it again at 1024x1024 (any browser, Inkscape or `rsvg-convert -w 1024`).

## Profile banner

The banner shown at the top of the bot's profile is in [`assets/banner/`](assets/banner/) (design "Bold red",
picked by Dominik on 2026-12-17): `redbot-banner-1500x600.png` (upload this one), plus `960x384` and `600x240`
copies. Discord crops profile banners to 5:2 and puts the round avatar over the bottom-left corner, so that corner
holds only background. Upload: Developer Portal → your application → **Bot** → **Banner** → upload → **Save Changes**.
`make_banner.py` redraws it (and the two other options that were considered) with Pillow:
`python assets/banner/make_banner.py out/`.

## Development

```bash
pip install -e ".[dev]"
pytest
```

Code layout: `redbot/cogs/playing.py` (member commands and activity detection),
`redbot/cogs/admin.py` (the `/redbot` server management commands), `redbot/board.py` (board rendering
and syncing), `redbot/games.py` (game names and Steam lookup), `redbot/db.py` (SQLite),
`redbot/cogs/sessions.py` + `redbot/planner.py` + `redbot/timeparse.py` (planned events and the calendar),
`redbot/raidhelper.py` + `redbot/cogs/raidhelper.py` (importing Raid-Helper events into the calendar),
`redbot/calendar_image.py` (the calendar picture, drawn with Pillow and the bundled Inter font in
`redbot/assets/fonts`, SIL Open Font License), `redbot/cogs/stats.py` + `redbot/stats.py` (play-time stats), `redbot/cogs/recap.py` + `redbot/recap.py` +
`redbot/recap_image.py` (activity recap: schedule, numbers, poster picture), `redbot/nice.py` (the 69 easter eggs:
Nice awards, nice price, Nice Day; medal picture in `redbot/assets/nice-medal.png`), `redbot/members.py` (member name lookup),
`redbot/cogs/wishlist.py` + `redbot/wishlist.py` + `redbot/wishdates.py` + `redbot/wishlist_image.py` (release
calendar, called wishlist in the code: message and card, date parsing, timeline picture),
`redbot/cogs/blackboard.py` + `redbot/blackboard.py` (Blackboard notes, prices, Plan event),
`redbot/prices.py` (prices on board cards and Blackboard notes, the All prices list),
`redbot/stores.py` (GOG and Microsoft Store price lookups), `redbot/cogs/prices.py` (All prices button,
`/redbot prices store-link`).
`redbot/backup.py` + `redbot/cogs/backup.py` (daily database backups, `/redbot backup`, `python -m redbot.backup`).
`tests/test_integration.py` runs the features together on a real bot; features must only use each other's public
functions.

**Stability checks** (run with everything else by `pytest`):
- `tests/test_board_check.py` builds the whole board of a busy server (12 messages, 80 players on one game, manual
  entries, old LFG entries, missing, broken and admin pictures) with the real board code and checks every message the way Discord
  would: 40 components, 4000 characters, button and menu limits, every shown picture attached, all pictures
  1200x480, every name listed, 📌 only on manual entries, no needless edits.
- `tests/test_recap_check.py` does the same for the recap post and `/stats` (every period, one member, no Attach
  Files, empty server).
- `tests/test_rollback_safety.py`: the two newest releases can still use a database written by the current code.
- `tests/test_windows_scripts.py` and `.github/scripts/check-powershell.ps1`: the host scripts parse on Windows
  PowerShell 5.1 (Windows Server 2019). Save `.ps1` files as **UTF-8 with BOM** when they contain non-ASCII text.

If you change the board, recap or stats on purpose and a check fails, update the check in the same pull request.

### Releases

Releases are automatic. **Pull requests never change the version number and never edit `CHANGELOG.md`.** That way,
pull requests that are worked on at the same time can't claim the same version or edit the same changelog lines,
so they don't get merge conflicts over release notes.

1. In your pull request, add your release notes as a **new file** in [changes/](changes/README.md), named after
   your change (e.g. `changes/steam-sale-adverts.md`), with a `### Added`, `### Changed`, `### Fixed` or
   `### Removed` section, **in the same pull request as the code** (never a separate one just for notes).
   README-, test- or docs-only changes need no file.
2. Merge it to `main`.

The **Release** workflow then merges every file in `changes/` into one new `## [x.y.z] - date` section of
[CHANGELOG.md](CHANGELOG.md) (minor if something was *Added* or *Removed*, otherwise patch) and deletes the files,
updates `pyproject.toml`, `redbot/__init__.py` and the version at the top of this README, commits that to `main` as
"Release vX.Y.Z", and creates the tag and a GitHub release with those notes. There is still one changelog and one
GitHub release per version. Code merged without a notes file is released anyway, with a `### Changed` line
made from the pull request title, so a forgotten note never needs a second pull request. Merges that change only
the README, tests or docs release nothing.
To force a bigger step (e.g. 1.0.0), run the Release workflow by hand in the Actions tab and choose the bump.
`python scripts/release_info.py pending` shows what the next release would contain.

The **Release** workflow runs all tests first and releases nothing if they fail.

The **Tests** workflow runs `pytest` on Linux and Windows and parses the PowerShell scripts on every PR. It fails if
a PR changes the version, writes notes into `CHANGELOG.md`, has a malformed file in `changes/`, or the version files
disagree, or when a PR changes code without adding notes (`python scripts/release_info.py check-pr
origin/main`). Pull `main` before you start new work, since the release commit changes it after every merge.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the full checklist for a pull request.
