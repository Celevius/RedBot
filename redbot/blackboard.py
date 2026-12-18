"""Blackboard: "I'd like to play X, who's in?" notes (Dominik picked design A, 2026-12-18).

The blackboard channel holds one message per note, newest at the bottom, and below them the "Pin a note" message,
which the bot moves down (deletes and posts again) whenever a note is added, so the button is always at the bottom:

    ┌──────────────────────────────────────────────┬──────────┐
    │ LOOKING FOR PLAYERS · pinned by @garkan17     │ picture  │
    │ Deep Rock Galactic                            │          │
    │ 🗓️ When: This weekend                          └──────────┘
    │ 👥 Players: 🟢🟢⚪⚪ 2 of 4 · 2 more wanted                  │
    │ ✋ In: @garkan17 @Luna                                       │
    │ 🏷️ Steam: -50% 14,99€ · £12.49 (was 29,99€ · £24.99)        │
    │ 📝 Fresh save, any level welcome                          │
    │ [✋ I'm in] [📅 Plan event] [Leave] [🗑️ Remove]              │
    │ -# Expires in 21 days unless it's planned                   │
    └──────────────────────────────────────────────────────────────┘

New notes are posted as normal messages (Dominik: members should be notified that someone wants to play
something); names are mentions without pings. "Plan event" opens the usual date picker; everyone who is in gets
signed up as Going and the note is taken off.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

import discord
from discord import ui

from .db import BlackboardNote, Game
from .nice import COLOR_NICE, nice_price

COLOR_OPEN = 0x5865F2    # still looking for players
COLOR_READY = 0x3DDC84   # enough players to plan it
COLOR_FOOTER = 0xFF4B55
NOTE_DAYS = 21           # a note leaves the blackboard this long after it was pinned, unless it's planned before
MAX_PLAYERS = 50         # the most players a note can ask for (2 .. MAX_PLAYERS, or empty = any number)
PRICE_COUNTRIES = ("DE", "GB")  # Dominik 2026-12-18: the shared card shows a few currencies (€ and £)


def _esc(text: str) -> str:
    return discord.utils.escape_markdown(text)


def parse_players(text: str) -> int:
    """The form's player count (Dominik: typed, may be empty). 0 = no number given, any number welcome.
    Raises ValueError with a message for the member."""
    text = text.strip()
    if not text:
        return 0
    if not text.isdigit() or not 2 <= int(text) <= MAX_PLAYERS:
        raise ValueError(f"**{_esc(text[:20])}** isn't a player count. Type a number from 2 to {MAX_PLAYERS}, "
                         "or leave it empty if any number is fine.")
    return int(text)


def is_ready(n: BlackboardNote, joined: int) -> bool:
    """Enough players to plan it. A note without a number is never "ready"; it can be planned any time."""
    return bool(n.players) and joined >= n.players


def count_text(joined: int, wanted: int) -> str:
    return f"{joined} of {wanted}" if wanted else f"{joined} in"


def players_line(joined: int, wanted: int) -> str:
    if not wanted:
        return f"{joined} in · any number welcome"
    dots = "🟢" * min(joined, wanted) + "⚪" * max(0, wanted - joined)
    if joined >= wanted:
        return f"{dots} **{joined} of {wanted}** · enough to play!"
    return f"{dots} {joined} of {wanted} · {wanted - joined} more wanted"


def price_line(prices: dict, nice: bool = False) -> str | None:
    """'🏷️ Steam: -50% 14,99€ · £12.49 (was 29,99€ · £24.99)', '💶 Steam: 19,99€ · £15.99', 'Free to play'.
    None when the game isn't on Steam or Steam had no answer yet.
    nice: the 69 easter eggs are on; -69% or a price ending in 69 cents gets a "nice price" tag."""
    found = [prices[c] for c in PRICE_COUNTRIES if isinstance(prices.get(c), dict)]
    if not found:
        return None
    if any(p.get("free") for p in found):
        return "🆓 Free to play on Steam"
    priced = [p for p in found if p.get("final")]
    if not priced:
        return "-# 💶 Steam: no price yet"
    now = " · ".join(p["final"] for p in priced)
    discount = max(p.get("discount", 0) for p in priced)
    if discount:
        was = " · ".join(p["initial"] for p in priced if p.get("initial"))
        tag = " · *nice price*" if nice and nice_price(discount, [p["final"] for p in priced]) else ""
        return f"🏷️ **Steam sale: -{discount}%** **{now}**" + (f" (was ~~{was}~~)" if was else "") + tag
    return f"💶 Steam: {now}" + (" · *nice price*" if nice and nice_price(0, [p["final"] for p in priced]) else "")


def sale_badge(prices: dict) -> str | None:
    """'-50%' while the game is on sale on Steam (for the picture strip), else None."""
    discounts = [p.get("discount", 0) for c in PRICE_COUNTRIES if isinstance(p := prices.get(c), dict)]
    best = max(discounts, default=0)
    return f"-{best}%" if best else None


def render_note(n: BlackboardNote, game: Game | None, joined: list[int], now: float | None = None,
                nice: bool = False, number_69: bool = False, banner: str | None = None) -> ui.LayoutView:
    """One note in the blackboard channel, with its buttons. nice: the 69 easter eggs are on (nice.py);
    number_69: this is the 69th note pinned on the server (gold frame, with nice on).
    banner: file name of the flat picture strip attached to the message (Dominik: every note equally wide).
    Without it (no Attach Files permission) the game's picture shows small on the right."""
    now = now or time.time()
    ready = is_ready(n, len(joined))
    state = "READY TO PLAN" if ready else "LOOKING FOR PLAYERS"
    title = f"[{_esc(n.game_name)}]({game.store_url})" if game and game.store_url else _esc(n.game_name)
    header = ui.TextDisplay(f"-# {state} · pinned by <@{n.author_id}>\n## {title}")
    gold = nice and number_69
    container = ui.Container(accent_colour=COLOR_NICE if gold else COLOR_READY if ready else COLOR_OPEN)
    picture = game.wide_picture or game.icon_url if game else None
    if banner:
        container.add_item(header)
        container.add_item(ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{banner}",
                                                                    description=n.game_name[:100])))
    elif picture:
        container.add_item(ui.Section(header, accessory=ui.Thumbnail(picture)))
    else:
        container.add_item(header)
    lines = [f"🗓️ **When:** {_esc(n.time_frame)}" if n.time_frame else "🗓️ **When:** open, let's find a time",
             f"👥 **Players:** {players_line(len(joined), n.players)}",
             "✋ **In:** " + (" ".join(f"<@{uid}>" for uid in joined) or "nobody yet")]
    price = price_line(n.prices, nice)
    if price:
        lines.append(price)
    if n.note:
        lines.append(f"📝 {_esc(n.note)}")
    if gold:
        lines.append("-# 🏅 Note #69 on this blackboard. nice.")
    container.add_item(ui.TextDisplay("\n".join(lines)))
    container.add_item(ui.Separator())
    container.add_item(ui.ActionRow(NoteButton("join", n.id), NoteButton("plan", n.id, ready),
                                    NoteButton("leave", n.id), NoteButton("remove", n.id)))
    left = max(0, n.expires_at - now)
    container.add_item(ui.TextDisplay(
        f"-# Comes off the blackboard <t:{int(n.expires_at)}:R> unless it's planned" if left > 0
        else "-# Expired"))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


def render_footer() -> ui.LayoutView:
    """The message with the "Pin a note" button, always the newest one in the channel."""
    container = ui.Container(accent_colour=COLOR_FOOTER)
    container.add_item(ui.TextDisplay(
        "-# BLACKBOARD\n### 📌 Want to play something? Pin a note.\n"
        "Say which game, roughly when and how many people you need. Others press **✋ I'm in**. When enough "
        "people are in, **📅 Plan event** turns it into an event with everyone signed up."))
    container.add_item(ui.ActionRow(FooterButton("pin"), FooterButton("mine")))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


# ---------------------------------------------------------------- the form
@dataclass
class NoteValues:
    game: str = ""
    time_frame: str = ""
    players: str = ""
    note: str = ""


class PinModal(ui.Modal):
    def __init__(self, cog: Any, values: NoteValues | None = None) -> None:
        super().__init__(title="Pin a note", timeout=900)
        v = values or NoteValues()
        self.cog = cog
        self.game = ui.TextInput(max_length=100, placeholder="e.g. Deep Rock Galactic", default=v.game or None)
        self.time_frame = ui.TextInput(required=False, max_length=60,
                                       placeholder="e.g. this weekend, sometime in January, on release day",
                                       default=v.time_frame or None)
        self.players = ui.TextInput(required=False, max_length=3, placeholder="e.g. 4  (empty = any number)",
                                    default=v.players or None)
        self.note = ui.TextInput(required=False, max_length=150, placeholder="e.g. fresh save, any level welcome",
                                 default=v.note or None)
        self.add_item(ui.Label(text="Game", component=self.game))
        self.add_item(ui.Label(text="When, roughly?", description="Optional", component=self.time_frame))
        self.add_item(ui.Label(text="How many players in total?", description="You included. Optional",
                               component=self.players))
        self.add_item(ui.Label(text="Note", description="Optional", component=self.note))

    def values(self) -> NoteValues:
        return NoteValues(self.game.value.strip(), (self.time_frame.value or "").strip(),
                          (self.players.value or "").strip(), (self.note.value or "").strip())

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.pin(interaction, self.values())


class RemoveNoteView(ui.View):
    def __init__(self, cog: Any, note_id: int) -> None:
        super().__init__(timeout=300)
        self.cog, self.note_id = cog, note_id

    @ui.button(label="Yes, take it down", emoji="🗑️", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await self.cog.remove(interaction, self.note_id)


# ---------------------------------------------------------------- persistent buttons
def _cog(interaction: discord.Interaction):
    return interaction.client.get_cog("Blackboard")


class FooterButton(ui.DynamicItem[ui.Button], template=r"bb:(?P<action>pin|mine)"):
    LABELS = {"pin": ("Pin a note", "📌", discord.ButtonStyle.success),
              "mine": ("My notes", "📋", discord.ButtonStyle.secondary)}

    def __init__(self, action: str) -> None:
        label, emoji, style = self.LABELS[action]
        super().__init__(ui.Button(label=label, emoji=emoji, style=style, custom_id=f"bb:{action}"))
        self.action = action

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match: re.Match[str], /):
        return cls(match["action"])

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = _cog(interaction)
        if self.action == "pin":
            await interaction.response.send_modal(PinModal(cog))
        else:
            await cog.show_mine(interaction)


class NoteButton(ui.DynamicItem[ui.Button], template=r"bb:(?P<action>join|plan|leave|remove):(?P<id>\d+)"):
    LABELS = {
        "join": ("I'm in", "✋", discord.ButtonStyle.success),
        "plan": ("Plan event", "📅", discord.ButtonStyle.secondary),
        "leave": ("Leave", None, discord.ButtonStyle.secondary),
        "remove": ("Remove", "🗑️", discord.ButtonStyle.secondary),
    }

    def __init__(self, action: str, note_id: int, highlight: bool = False) -> None:
        label, emoji, style = self.LABELS[action]
        if highlight:
            style = discord.ButtonStyle.primary
        super().__init__(ui.Button(label=label, emoji=emoji, style=style, custom_id=f"bb:{action}:{note_id}"))
        self.action = action
        self.note_id = note_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match: re.Match[str], /):
        return cls(match["action"], int(match["id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await _cog(interaction).handle_button(interaction, self.action, self.note_id)
