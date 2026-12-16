"""Board cards (Discord "Components V2" layout) and their buttons.

One message per game:

    ┌──────────────────────────────────────────────┐
    │ NOW PLAYING · 4                              │
    │ World of Warcraft: Forever                   │
    │ ┌──────────────────────────────────────────┐ │
    │ │          wide game artwork               │ │
    │ └──────────────────────────────────────────┘ │
    │ UseLess · garkan17 · Seraneri                │
    │ 🔎 UseLess is looking for players: „raid“    │
    │ playing since 5 minutes ago                  │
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

from .db import Game, Session

log = logging.getLogger(__name__)

COLOR_PLAYING = 0xFF4B55  # Redemption red
COLOR_LFG = 0x3DDC84      # green when someone is looking for players
MAX_PLAYER_TEXT = 3000
CUSTOM_ID_KEY_LEN = 80     # custom_id is limited to 100 characters


def _name(s: Session, names: dict[int, str]) -> str:
    # Plain names instead of <@id> mentions: Discord only resolves mentions if the viewer's app has that member
    # loaded, otherwise people see raw IDs.
    name = names.get(s.user_id)
    return f"**{discord.utils.escape_markdown(name)}**" if name else f"<@{s.user_id}>"


def lfg_lines(players: list[Session], names: dict[int, str]) -> list[str]:
    lines = []
    for p in sorted((p for p in players if p.lfg), key=lambda p: p.started_at):
        line = f"🔎 {_name(p, names)} is **looking for players**"
        if p.note:
            line += f": „{discord.utils.escape_markdown(p.note)}“"
        lines.append(line)
    return lines


def player_text(players: list[Session], names: dict[int, str]) -> str:
    """Everyone on one line ("A · B · C"), then who is looking for players, then since when."""
    ordered = sorted(players, key=lambda p: (not p.lfg, p.started_at))
    shown: list[str] = []
    length = 0
    for i, p in enumerate(ordered):
        part = _name(p, names)
        if length + len(part) + 3 > MAX_PLAYER_TEXT:
            shown.append(f"… and {len(ordered) - i} more")
            break
        shown.append(part)
        length += len(part) + 3
    lines = [" · ".join(shown), *lfg_lines(players, names)[:10]]
    lines.append(f"-# playing since <t:{int(min(p.started_at for p in players))}:R>")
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


class LfgNoteModal(ui.Modal, title="Looking for players"):
    note = ui.TextInput(label="What are you looking for? (optional)", required=False, max_length=150,
                        placeholder="e.g. raid tonight, need a healer")

    def __init__(self, cog: Any, game_key: str) -> None:
        super().__init__()
        self.cog = cog
        self.game_key = game_key

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.set_lfg(interaction, self.game_key, self.note.value.strip() or None)


def render_card(game: Game | None, players: list[Session], names: dict[int, str] | None = None) -> ui.LayoutView:
    """Big card: header, wide game artwork, players, buttons. Without wide artwork the icon goes top right."""
    names = names or {}
    title = game.display_name if game else players[0].game_name
    key = game.game_key if game else players[0].game_key
    lfg_count = sum(1 for p in players if p.lfg)

    heading = f"-# NOW PLAYING · {len(players)}" + (f" · 🔎 {lfg_count} LOOKING FOR PLAYERS" if lfg_count else "")
    name = f"[{discord.utils.escape_markdown(title)}]({game.store_url})" if game and game.store_url \
        else discord.utils.escape_markdown(title)
    header = ui.TextDisplay(f"{heading}\n## {name}")

    container = ui.Container(accent_colour=COLOR_LFG if lfg_count else COLOR_PLAYING)
    if game and game.banner_url:
        container.add_item(header)
        container.add_item(ui.MediaGallery(discord.MediaGalleryItem(game.banner_url, description=title[:100])))
    elif game and game.icon_url:
        container.add_item(ui.Section(header, accessory=ui.Thumbnail(game.icon_url)))
    else:
        container.add_item(header)
    container.add_item(ui.TextDisplay(player_text(players, names)))
    container.add_item(ui.Separator())
    container.add_item(ui.ActionRow(BoardButton("join", key), BoardButton("lfg", key), BoardButton("leave", key)))

    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


def render_empty() -> ui.LayoutView:
    view = ui.LayoutView(timeout=None)
    view.add_item(ui.Container(
        ui.TextDisplay("### Nobody is playing right now\nUse `/playing` to tell everyone what you're playing. "
                       "Games in your Discord status show up here automatically."),
        accent_colour=COLOR_PLAYING,
    ))
    return view


def card_hash(view: ui.LayoutView) -> str:
    """Stable fingerprint, so unchanged cards aren't edited. The "v2:" prefix marks the card format."""
    payload = json.dumps(view.to_components(), sort_keys=True, default=str)
    return "v2:" + hashlib.sha1(payload.encode()).hexdigest()


def now() -> float:
    return time.time()
