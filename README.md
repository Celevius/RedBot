# RedBot

A Discord bot for the **Redemption** community server. It helps members see at a glance who is playing what
right now and who is looking for people to play with, so it's easy to get together.

Current version: **0.1.0** (see [CHANGELOG.md](CHANGELOG.md)).

## What it does

A **board channel** shows one card per game that is being played on the server:

- the game's icon (and a link to its Steam page if it has one), from Steam or Discord's own game list,
- everyone playing it, and since when,
- who is **looking for players** (listed first, card turns orange), with their note, e.g. "ranked, need 2 more".

Games get on the board in two ways:

1. **Manually** with `/playing` (works for every game, also console and mobile games).
2. **Automatically** from the "Playing ..." status Discord already shows for members. When they stop, they
   disappear from the board again.

The board refreshes every 60 seconds (configurable). It is deliberately not live, to stay well within
Discord's rate limits.

## Commands

| Command | Who | What it does |
| --- | --- | --- |
| `/playing game [looking_for_players] [note] [hours]` | everyone | Put yourself on the board. Expires after `hours` (default 3). Running it again replaces your entry. |
| `/stop-playing` | everyone | Remove yourself from the board. |
| `/auto-detect enabled` | everyone | Turn automatic detection of your Discord activity off or on for yourself. |
| `/board channel channel` | Manage Server | Choose the board channel. Old board messages are removed. |
| `/board refresh` | Manage Server | Rebuild the board right now. |
| `/board game-icon game image_url` | Manage Server | Set the picture for a game if the automatic one is wrong or missing. |

Rules: what a member types with `/playing` always wins over what is detected automatically. One entry per member.

## Setup

### 1. Create the bot in Discord

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications) and create an application.
2. **Bot** tab: reset/copy the token. Enable **Presence Intent** and **Server Members Intent**
   (only needed for automatic detection; set `AUTO_DETECT_GAMES=false` otherwise).
3. **OAuth2 → URL Generator**: scopes `bot` and `applications.commands`; bot permissions
   *View Channels*, *Send Messages*, *Embed Links*, *Read Message History*. Open the URL and add the bot to the server.

### 2. Run it

With Python 3.11+:

```bash
cp .env.example .env        # then put your token into .env
pip install -r requirements.txt
python -m redbot
```

Or with Docker (recommended on a server, works on any Linux machine incl. Raspberry Pi):

```bash
git clone https://github.com/Celevius/RedBot.git && cd RedBot
cp .env.example .env        # put the bot token into .env
docker compose up -d --build
docker compose logs -f      # should say "Logged in as ..."
```

Updating later: `git pull && docker compose up -d --build`. Data lives in the `redbot-data` volume and survives updates.

Without Docker, run `python -m redbot` as a service (e.g. systemd) so it restarts after a reboot.

The bot has to run 24/7. It needs very little: about 100 MB RAM, no open ports (it only connects out to Discord,
Steam and the Discord CDN), and no database server.

### 3. Set up the board

In Discord, create a channel such as `#now-playing`, ideally where only the bot can post, then run
`/board channel #now-playing`.

## Configuration

All settings are environment variables (or lines in `.env`), see [.env.example](.env.example).

| Variable | Default | Meaning |
| --- | --- | --- |
| `DISCORD_TOKEN` | – | Bot token (required). |
| `DEV_GUILD_ID` | empty | Server ID for instant slash-command registration while testing. |
| `AUTO_DETECT_GAMES` | `true` | Read games from members' Discord status. |
| `DEFAULT_PLAYING_HOURS` | `3` | How long a `/playing` entry lasts by default. |
| `BOARD_REFRESH_SECONDS` | `60` | How often the board is updated. |
| `DATABASE_PATH` | `redbot.sqlite3` | Where data is stored. |

## Good to know

- **Icons** are looked up in this order, none of them needs an API key:
  1. an icon an admin set with `/board game-icon`,
  2. Discord's own list of games it can detect (covers Riot, Battle.net, Epic, EA, Ubisoft, Xbox PC and Steam games;
     it also maps short names like "LoL" or "CS2" to the official name so everyone lands on the same card),
  3. the Steam store (also adds a link to the store page),
  4. the artwork shown in the member's Discord activity.

  Console and mobile games are often in none of these; an admin can set their icon once with `/board game-icon`.
  Discord's game list is not an officially documented API. If Discord changes it, the bot keeps working and just
  falls back to Steam.
- **Automatic detection** only sees what members share publicly in their Discord status. If someone hides their
  activity in Discord, or uses `/auto-detect enabled:False`, they're not added automatically.
- New games are added at the bottom of the board channel; existing cards are edited in place.

## Development

```bash
pip install -e ".[dev]"
pytest
```

Code layout: `redbot/cogs/playing.py` (commands and activity detection), `redbot/board.py` (board rendering
and syncing), `redbot/games.py` (game names and Steam lookup), `redbot/db.py` (SQLite).

### Releases

Releases are automatic. To ship a new version:

1. Bump the version in `pyproject.toml` and `redbot/__init__.py` (e.g. `0.2.0`).
2. Add a `## [0.2.0] - YYYY-MM-DD` section to [CHANGELOG.md](CHANGELOG.md).
3. Merge to `main`.

The **Release** workflow then creates the tag `v0.2.0` and a GitHub release with that changelog section as
release notes. If the version already has a tag, nothing happens, so merges without a version bump are fine.
The **Tests** workflow runs `pytest` on every PR and checks that the version and changelog agree
(`python scripts/release_info.py check`).
