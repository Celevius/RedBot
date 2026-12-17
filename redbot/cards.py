"""Board cards (Discord "Components V2" layout) and their buttons.

One message per game:

    ┌──────────────────────────────────────────────┐
    │ 🟢 2 PLAYING NOW · 3 PLAYED RECENTLY         │
    │ World of Warcraft: Forever                   │
    │ ┌──────────────────────────────────────────┐ │
    │ │          wide game artwork               │ │
    │ └──────────────────────────────────────────┘ │
    │ 🟢 Playing now: UseLess · garkan17           │
    │ 🔎 UseLess is looking for players: „raid“    │
    │ playing since 5 minutes ago                  │
    │ 🕒 Last played: Seraneri 2 hours ago · …     │
    │ ──────────────────────────────────────────── │
    │ [🎮 I'm playing this too] [🔎 Looking for players] [Leave] │
    └──────────────────────────────────────────────┘

Limits that matter: 40 components and 4000 characters of text per message. A card uses about 10 components,
and the player list is cut off with "… and N more" well before the text limit.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from typing import Any

import discord
from discord import ui

from .db import Game, RecentPlay, Session

log = logging.getLogger(__name__)

COLOR_PLAYING = 0xFF4B55  # Redemption red
COLOR_LFG = 0x3DDC84      # green when someone is looking for players
COLOR_RECENT = 0x4E5058   # grey when nobody is playing it right now
MAX_PLAYER_TEXT = 3000
MAX_RECENT_SHOWN = 15
CUSTOM_ID_KEY_LEN = 80     # custom_id is limited to 100 characters


def _name(s: Session | RecentPlay) -> str:
    # A mention, so people can click it to open the profile and send a message. The board posts it without pinging
    # anyone and makes sure Discord apps can resolve it (see board.RESOLVE_MENTIONS).
    return f"<@{s.user_id}>"


def lfg_lines(players: list[Session]) -> list[str]:
    lines = []
    for p in sorted((p for p in players if p.lfg), key=lambda p: p.started_at):
        line = f"🔎 {_name(p)} is **looking for players**"
        if p.note:
            line += f": „{discord.utils.escape_markdown(p.note)}“"
        lines.append(line)
    return lines


def _join_capped(parts: list[str], limit: int) -> str:
    shown: list[str] = []
    length = 0
    for i, part in enumerate(parts):
        if length + len(part) + 3 > limit:
            shown.append(f"… and {len(parts) - i} more")
            break
        shown.append(part)
        length += len(part) + 3
    return " · ".join(shown)


def player_text(players: list[Session], recent: list[RecentPlay] | None = None) -> str:
    """Who Discord shows playing right now (and who looks for players), then who played it recently. Games members
    added by hand (Add a game, /playing) are listed under "Played recently", marked 📌 (Dominik)."""
    lines = []
    live = [p for p in players if p.source == "auto"]
    listed = sorted((p for p in players if p.source != "auto"), key=lambda p: (not p.lfg, -p.started_at))
    if live:
        ordered = sorted(live, key=lambda p: (not p.lfg, p.started_at))
        lines.append("🟢 **Playing now:** " + _join_capped([_name(p) for p in ordered], MAX_PLAYER_TEXT // 3))
    lines += lfg_lines(players)[:10]
    if live:
        lines.append(f"-# playing since <t:{int(min(p.started_at for p in live))}:R>")
    parts = [f"{_name(p)} 📌" for p in listed]
    parts += [f"{_name(r)} <t:{int(r.last_played)}:R>" for r in sorted(recent or [], key=lambda r: -r.last_played)]
    if parts:
        total = len(parts)
        text = _join_capped(parts[:MAX_RECENT_SHOWN], MAX_PLAYER_TEXT // 2)
        if total > MAX_RECENT_SHOWN and "… and" not in text:
            text += f" · … and {total - MAX_RECENT_SHOWN} more"
        lines.append("🕒 **Played recently:** " + text)
        if listed:
            lines.append("-# 📌 added manually")
    return "\n".join(lines)


class BoardButton(ui.DynamicItem[ui.Button], template=r"board:(?P<action>join|lfg|leave):(?P<key>[a-z0-9_]{1,80})"):
    """The three buttons under each card. Persistent: they keep working after a bot restart."""

    LABELS = {
        "join": ("I'm playing this too", "🎮", discord.ButtonStyle.success),
        "lfg": ("Looking for players", "🔎", discord.ButtonStyle.secondary),
        "leave": ("Leave", None, discord.ButtonStyle.secondary),
    }

    def __init__(self, action: str, key: str) -> None:
        label, emoji, style = self.LABELS[action]
        super().__init__(ui.Button(label=label, emoji=emoji, style=style,
                                   custom_id=f"board:{action}:{key[:CUSTOM_ID_KEY_LEN]}"))
        self.action = action
        self.key = key

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match: re.Match[str], /):
        return cls(match["action"], match["key"])

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("Playing")
        await cog.handle_board_button(interaction, self.action, self.key)


class StillPlayingButton(ui.DynamicItem[ui.Button],
                         template=r"board:still:(?P<answer>yes|no):(?P<guild>[0-9]{1,20}):(?P<key>[a-z0-9_]{1,55})"):
    """Yes / No under the "Are you still playing it?" DM. Persistent, so an answer after a restart still counts."""

    LABELS = {"yes": ("Yes, keep me on it", discord.ButtonStyle.success),
              "no": ("No, remove me", discord.ButtonStyle.secondary)}

    def __init__(self, answer: str, guild_id: int, key: str) -> None:
        label, style = self.LABELS[answer]
        super().__init__(ui.Button(label=label, style=style, custom_id=f"board:still:{answer}:{guild_id}:{key[:55]}"))
        self.answer, self.guild_id, self.key = answer, guild_id, key[:55]

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match: re.Match[str], /):
        return cls(match["answer"], int(match["guild"]), match["key"])

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("Playing")
        await cog.answer_still_playing(interaction, self.guild_id, self.key, self.answer == "yes")


def still_playing_view(guild_id: int, game_key: str) -> ui.View:
    view = ui.View(timeout=None)
    view.add_item(StillPlayingButton("yes", guild_id, game_key))
    view.add_item(StillPlayingButton("no", guild_id, game_key))
    return view


class LeaveConfirm(ui.View):
    """Asked after "Leave", so a misclick doesn't throw away an entry someone set for days."""

    def __init__(self, cog: Any, game_key: str) -> None:
        super().__init__(timeout=180)
        self.cog = cog
        self.game_key = game_key

    @ui.button(label="Remove me", style=discord.ButtonStyle.danger)
    async def remove(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await self.cog.leave_game(interaction, self.game_key)

    @ui.button(label="Keep it", style=discord.ButtonStyle.secondary)
    async def keep(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await interaction.response.edit_message(content="OK, nothing changed.", view=None)


class LfgNoteModal(ui.Modal, title="Looking for players"):
    note = ui.TextInput(label="What are you looking for? (optional)", required=False, max_length=150,
                        placeholder="e.g. raid tonight, need a healer")

    def __init__(self, cog: Any, game_key: str) -> None:
        super().__init__()
        self.cog = cog
        self.game_key = game_key

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.set_lfg(interaction, self.game_key, self.note.value.strip() or None)


class StoreLinkModal(ui.Modal, title="Add a store link"):
    url = ui.TextInput(label="Link to the game's store page", max_length=500,
                       placeholder="https://shop.battle.net/... or https://store.epicgames.com/...")

    def __init__(self, cog: Any, game_key: str) -> None:
        super().__init__()
        self.cog = cog
        self.game_key = game_key

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.member_game_link(interaction, self.game_key, self.url.value)


class AddLinkView(ui.View):
    """Under "Got it" when the game has no store link (e.g. not on Steam): lets the member add one."""

    def __init__(self, cog: Any, game_key: str) -> None:
        super().__init__(timeout=900)
        self.cog = cog
        self.game_key = game_key

    @ui.button(label="Add store link", emoji="🔗", style=discord.ButtonStyle.secondary)
    async def add(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await interaction.response.send_modal(StoreLinkModal(self.cog, self.game_key))


DAY_CHOICES = (1, 2, 3, 5, 7, 14)


class AddGameButton(ui.DynamicItem[ui.Button], template=r"board:add"):
    """"Add a game" on the last board message: opens a form, so nobody needs /playing."""

    def __init__(self) -> None:
        super().__init__(ui.Button(label="Add a game", emoji="➕", style=discord.ButtonStyle.primary,
                                   custom_id="board:add"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match: re.Match[str], /):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = interaction.client.get_cog("Playing")
        await interaction.response.send_modal(AddGameModal(cog, cog.bot.config.default_days))


class AddGameModal(ui.Modal, title="What are you playing?"):
    """Same as /playing. Only the game name is typed; everything else is picked, so nothing can be invalid."""

    def __init__(self, cog: Any, default_days: int) -> None:
        super().__init__()
        self.cog = cog
        self.game = ui.TextInput(max_length=100, placeholder="e.g. World of Warcraft, GTA V, Valheim")
        self.lfg = ui.Checkbox()
        self.note = ui.TextInput(required=False, max_length=150, placeholder="e.g. raid tonight, need a healer")
        days = sorted(set(DAY_CHOICES) | {default_days})
        self.days = ui.Select(options=[
            discord.SelectOption(label=f"{d} day{'s' if d != 1 else ''}", value=str(d), default=d == default_days)
            for d in days])
        self.add_item(ui.Label(text="Game", component=self.game))
        self.add_item(ui.Label(text="Looking for players?", description="Others see that you'd like company",
                               component=self.lfg))
        self.add_item(ui.Label(text="Note (optional)", component=self.note))
        self.add_item(ui.Label(text="Show it on the board for", component=self.days))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        game = self.game.value.strip()
        if not game:  # only spaces; Discord already requires the field
            await interaction.response.send_message("Please type the name of the game.", ephemeral=True)
            return
        days = int(self.days.values[0]) if self.days.values else None
        await self.cog.add_manual(interaction, game, bool(self.lfg.value), self.note.value.strip() or None, days)


def render_card(game: Game | None, players: list[Session], recent: list[RecentPlay] | None = None,
                server_line: str | None = None) -> ui.LayoutView:
    """Big card: header, wide game artwork, players, buttons. Without wide artwork the icon goes top right.
    server_line: status of the community's game server for this game (/redbot servers), if there is one."""
    recent = recent or []
    first = players[0] if players else recent[0]
    title = game.display_name if game else first.game_name
    key = game.game_key if game else first.game_key
    lfg_count = sum(1 for p in players if p.lfg)

    parts = []
    live = sum(1 for p in players if p.source == "auto")
    if live:
        parts.append(f"🟢 {live} PLAYING NOW")
    played_recently = len(players) - live + len(recent)
    if played_recently:
        parts.append(f"{played_recently} PLAYED RECENTLY")
    if lfg_count:
        parts.append(f"🔎 {lfg_count} LOOKING FOR PLAYERS")
    heading = "-# " + " · ".join(parts)
    name = f"[{discord.utils.escape_markdown(title)}]({game.store_url})" if game and game.store_url \
        else discord.utils.escape_markdown(title)
    header = ui.TextDisplay(f"{heading}\n## {name}")

    colour = COLOR_LFG if lfg_count else COLOR_PLAYING if players else COLOR_RECENT
    container = ui.Container(accent_colour=colour)
    if game and game.banner_url:
        container.add_item(header)
        container.add_item(ui.MediaGallery(discord.MediaGalleryItem(game.banner_url, description=title[:100])))
    elif game and game.icon_url:
        container.add_item(ui.Section(header, accessory=ui.Thumbnail(game.icon_url)))
    else:
        container.add_item(header)
    text = player_text(players, recent)
    if server_line:
        text = f"{server_line}\n{text}" if text else server_line
    container.add_item(ui.TextDisplay(text))
    container.add_item(ui.Separator())
    container.add_item(ui.ActionRow(BoardButton("join", key), BoardButton("lfg", key), BoardButton("leave", key)))

    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


MAX_ALSO_BUTTONS = 10   # games with their own Join button on the "Also played" tile (3 components each, limit 40)


class JoinPick(ui.DynamicItem[ui.Select], template=r"board:joinpick"):
    """"Join another game…" menu on the "Also played" tile, for games past the ones with their own button."""

    def __init__(self, options: list[discord.SelectOption] | None = None) -> None:
        super().__init__(ui.Select(custom_id="board:joinpick", placeholder="Join another game…",
                                   options=options or [discord.SelectOption(label="-", value="-")]))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Select, match: re.Match[str], /):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get("values") or []
        if values:
            cog = interaction.client.get_cog("Playing")
            await cog.handle_board_button(interaction, "join", values[0])


def render_also_played(more: list[tuple[str, str, int, float | None]]) -> ui.LayoutView:
    """Top board message: games that don't fit in the top 10, (key, name, players, last played or None = now),
    each with a Join button so people can join those as easily as the big cards (Dominik)."""
    container = ui.Container(ui.TextDisplay("### Also played\n-# Games not in the top 10. Press **Join** if you play "
                                            "one of them too."), accent_colour=COLOR_RECENT)
    for key, name, count, last in more[:MAX_ALSO_BUTTONS]:
        when = "🟢 playing now" if last is None else f"<t:{int(last)}:R>"
        line = f"**{discord.utils.escape_markdown(name)}**\n-# {count} player{'s' if count != 1 else ''} · {when}"
        join = BoardButton("join", key)
        join.item.label, join.item.emoji = "Join", "🎮"
        container.add_item(ui.Section(ui.TextDisplay(line[:1000]), accessory=join))
    rest = more[MAX_ALSO_BUTTONS:MAX_ALSO_BUTTONS + 25]
    if rest:
        options = [discord.SelectOption(label=name[:100], value=key[:100],
                                        description=f"{count} player{'s' if count != 1 else ''}")
                   for key, name, count, _ in rest]
        container.add_item(ui.ActionRow(JoinPick(options)))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


def render_footer() -> ui.LayoutView:
    """The last board message, right above the message box: "Add a game"."""
    view = ui.LayoutView(timeout=None)
    view.add_item(ui.Container(ui.TextDisplay("### Playing something?\nAdd it to the board, so others can join you."),
                               ui.ActionRow(AddGameButton()), accent_colour=COLOR_RECENT))
    return view


def render_empty(days: int = 0) -> ui.LayoutView:
    title = f"Nobody has played anything in the last {days} days" if days else "Nobody is playing right now"
    view = ui.LayoutView(timeout=None)
    view.add_item(ui.Container(
        ui.TextDisplay(f"### {title}\nPress **Add a game** below (or use `/playing`) to tell everyone what you're playing. "
                       "Games in your Discord status show up here automatically."),
        accent_colour=COLOR_PLAYING,
    ))
    return view


def render_spare() -> ui.LayoutView:
    """A board message that isn't needed right now. It's kept, so a new game can use it without a new post."""
    view = ui.LayoutView(timeout=None)
    view.add_item(ui.TextDisplay("-# ·"))
    return view


def card_hash(view: ui.LayoutView) -> str:
    """Stable fingerprint, so unchanged cards aren't edited. The "v2:" prefix marks the card format."""
    payload = json.dumps(view.to_components(), sort_keys=True, default=str)
    return "v2:" + hashlib.sha1(payload.encode()).hexdigest()


def now() -> float:
    return time.time()
