"""Game wishlist: the wishlist message, the per-game card, the add/edit form and their buttons (design B).

The wishlist channel holds ONE message that the bot edits in place:

    ┌────────────────────────────────────────────────────┐
    │ 🎮 Games we're waiting for                         │
    │ ┌────────────────────────────────────────────────┐ │
    │ │ picture: release timeline, one row per game    │ │
    │ │ (wishlist_image.py)                            │ │
    │ └────────────────────────────────────────────────┘ │
    │ Who will buy what                                  │
    │ Hollowfront · next: 🚀 Release · Q3 2027           │
    │ 🛒 @UseLess (Deluxe) @Luna  ·  ⭐ @Dominik           │
    │ ────────────────────────────────────────────────── │
    │ [ Open a game for dates, links and to sign up  ▾]  │
    │ [➕ Add a game] [📋 My wishlist]                   │
    └────────────────────────────────────────────────────┘

Picking a game opens its card just for you, with 🛒 I'll buy it / ⭐ Interested / Not for me, ✏️ Edit info and
📅 Edit dates (everyone), plus 🗑️ Remove for whoever added it and admins. Adding a game takes two forms: game info
(name, platforms, links, note), then dates (beta / early access, release, DLC / seasons).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

import discord
from discord import ui

from .db import Game, WishGame, WishInterest
from .wishdates import KIND_EMOJI, Milestone, date_fields, links_text, next_milestone

COLOR_WISHLIST = 0xFF4B55
COLOR_SOON = 0x3DDC84     # something comes out within the next 4 weeks
WISHLIST_FILE = "wishlist.png"
MAX_TEXT = 3400
MAX_NAMES = 12            # per game and status in the channel list, then "+N"
SOON_DAYS = 28


def _esc(text: str) -> str:
    return discord.utils.escape_markdown(text)


def _mentions(people: list[WishInterest], with_part: bool) -> str:
    """Clickable names. Posted without pings, then edited with user mentions allowed (edits never notify)."""
    shown = []
    for p in people[:MAX_NAMES]:
        part = f" ({_esc(p.part)})" if with_part and p.part else ""
        shown.append(f"<@{p.user_id}>{part}")
    more = f" +{len(people) - MAX_NAMES}" if len(people) > MAX_NAMES else ""
    return " ".join(shown) + more


def next_text(ms: list[Milestone], today: date) -> str:
    """"🚀 Release · Q3 2027", "Out now", "No date yet"."""
    if not ms:
        return "No date yet"
    nxt = next_milestone(ms, today)
    if nxt is None:
        return "✅ Out now"
    return f"{KIND_EMOJI[nxt.kind]} {nxt.name} · {nxt.text}"


def buyers(people: list[WishInterest]) -> list[WishInterest]:
    return [p for p in people if p.status == "buy"]


def interested(people: list[WishInterest]) -> list[WishInterest]:
    return [p for p in people if p.status == "interested"]


def render_wishlist(wishes: list[WishGame], people: dict[int, list[WishInterest]], today: date,
                    with_image: bool = True) -> ui.LayoutView:
    """The wishlist message. wishes: already in display order (next date first). people: wish id -> interest."""
    lines = []
    for w in wishes:
        who = people.get(w.id, [])
        line = f"**{_esc(w.game_name)}** · next: {next_text(w.milestones, today)}"
        b, i = buyers(who), interested(who)
        parts = []
        if b:
            parts.append("🛒 " + _mentions(b, with_part=True))
        if i:
            parts.append("⭐ " + _mentions(i, with_part=False))
        line += "\n-# " + ("  ·  ".join(parts) if parts else "nobody yet")
        lines.append(line)
    body = ""
    for line in lines:
        if len(body) + len(line) > MAX_TEXT:
            body += "\n-# … and more, pick a game from the list below"
            break
        body += ("\n" if body else "") + line

    soon = any((n := next_milestone(w.milestones, today)) and n.start and
               (n.start_date() - today).days <= SOON_DAYS for w in wishes)
    container = ui.Container(accent_colour=COLOR_SOON if soon else COLOR_WISHLIST)
    container.add_item(ui.TextDisplay("-# GAME WISHLIST\n## 🎮 Games we're waiting for"))
    if with_image:
        container.add_item(ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{WISHLIST_FILE}",
                                                                    description="Release timeline")))
    if wishes:
        text = "### Who will buy what\n" + body
    else:
        text = ("Nothing here yet. Press **➕ Add a game** for a game you're waiting for: its beta / early access, "
                "release or DLC dates, platforms and links. Then everyone can say if they'll buy it.")
    if not with_image:
        text += "\n-# The timeline picture needs the **Attach Files** permission for the bot in this channel."
    container.add_item(ui.TextDisplay(text))
    container.add_item(ui.Separator())
    if wishes:
        options = []
        for w in wishes[:25]:
            n = len(buyers(people.get(w.id, [])))
            description = f"Next: {next_text(w.milestones, today)}" + (f" · {n} will buy" if n else "")
            options.append(discord.SelectOption(label=w.game_name[:100], value=str(w.id),
                                                description=description[:100]))
        container.add_item(ui.ActionRow(PickWish(options)))
    container.add_item(ui.ActionRow(WishlistButton("add"), WishlistButton("mine")))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


def _day_ts(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, 12, tzinfo=timezone.utc).timestamp())


def milestone_line(m: Milestone, today: date) -> str:
    when = f"**{m.text}**"
    if m.precision == "day" and m.start_date() >= today:
        when += f" · <t:{_day_ts(m.start_date())}:R>"
    elif m.precision not in ("day", "tba"):
        when += " (rough date)"
    line = f"{KIND_EMOJI[m.kind]} {_esc(m.name)}: {when}"
    if m.end and m.end_date() < today:
        line = f"✔️ ~~{_esc(m.name)}: {m.text}~~ (out)"
    if m.source == "steam":
        line += " · *from Steam*"
    return line


def render_wish_card(w: WishGame, game: Game | None, people: list[WishInterest], names: dict[int, str],
                     today: date, can_remove: bool) -> ui.LayoutView:
    """One wishlist game, shown just to the member who picked it, with the buttons."""
    nxt = next_milestone(w.milestones, today)
    state = "OUT NOW" if w.milestones and nxt is None else (
        f"NEXT: {nxt.name.upper()} · {nxt.text}" if nxt else "NO DATE YET")
    title = f"[{_esc(w.game_name)}]({game.store_url})" if game and game.store_url else _esc(w.game_name)
    header = ui.TextDisplay(f"-# {state}\n## {title}")
    container = ui.Container(accent_colour=COLOR_WISHLIST)
    if game and game.banner_url:
        container.add_item(header)
        container.add_item(ui.MediaGallery(discord.MediaGalleryItem(game.banner_url, description=w.game_name[:100])))
    elif game and game.icon_url:
        container.add_item(ui.Section(header, accessory=ui.Thumbnail(game.icon_url)))
    else:
        container.add_item(header)

    lines = [milestone_line(m, today) for m in w.milestones] or ["No dates yet."]
    if w.platforms:
        lines.append("🖥️ " + " · ".join(_esc(p) for p in w.platforms))
    if w.links:
        lines.append("🔗 " + " · ".join(f"[{_esc(name)}]({url})" for name, url in w.links))
    if w.note:
        lines.append(f"📝 „{_esc(w.note)}“")

    def who(p: WishInterest, with_part: bool) -> str:
        name = names.get(p.user_id)
        shown = f"**{_esc(name)}**" if name else f"<@{p.user_id}>"
        return shown + (f" ({_esc(p.part)})" if with_part and p.part else "")

    b, i = buyers(people), interested(people)
    lines.append(f"\n🛒 **Will buy ({len(b)})**\n" + (" · ".join(who(p, True) for p in b) or "-# nobody yet"))
    if i:
        lines.append(f"⭐ **Interested ({len(i)})**\n" + " · ".join(who(p, False) for p in i))
    def person(uid: int) -> str:
        name = names.get(uid)
        return f"**{_esc(name)}**" if name else f"<@{uid}>"

    footer = f"-# Added by {person(w.added_by)}"
    if w.edited_by and w.edited_by != w.added_by:
        footer += f" · last edited by {person(w.edited_by)}"
    lines.append(footer + " · everyone can edit")
    container.add_item(ui.TextDisplay("\n".join(lines)))
    container.add_item(ui.Separator())
    container.add_item(ui.ActionRow(WishButton("buy", w.id), WishButton("interested", w.id),
                                    WishButton("out", w.id)))
    buttons = [WishButton("edit", w.id), WishButton("dates", w.id)] + ([WishButton("remove", w.id)] if can_remove else [])
    container.add_item(ui.ActionRow(*buttons))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


def buy_options(w: WishGame, today: date, current: str | None) -> list[discord.SelectOption]:
    """What a member can say they'll buy: each date of the game (beta / early access, release, DLC), or "not sure yet"."""
    options, seen = [], set()
    for m in w.milestones:
        if m.name in seen:
            continue
        seen.add(m.name)
        options.append(discord.SelectOption(label=m.name[:100], value=m.name[:100],
                                            description=m.text, default=m.name == current))
    options.append(discord.SelectOption(label="Not sure yet which", value="-"))
    return options[:25]


# ---------------------------------------------------------------- the two forms
# Discord forms hold 5 fields, and one form for everything was crowded (Dominik). So adding a game is two steps:
# 1. "Game info": game, platforms, links, note.  2. "Dates": beta / early access, release, DLC / seasons.
@dataclass
class InfoValues:
    """What a member typed in the info form, so it can be reopened filled in."""
    game: str = ""
    platforms: str = ""
    links: str = ""
    note: str = ""

    @classmethod
    def of(cls, w: WishGame) -> "InfoValues":
        return cls(w.game_name, ", ".join(w.platforms), links_text(w.links), w.note or "")


@dataclass
class DateValues:
    early: str = ""
    release: str = ""
    dlc: str = ""

    @classmethod
    def of(cls, w: WishGame) -> "DateValues":
        return cls(*date_fields(w.milestones))


class InfoModal(ui.Modal):
    def __init__(self, cog: Any, values: InfoValues | None = None, wish_id: int | None = None) -> None:
        super().__init__(title="Edit game info" if wish_id else "Step 1 of 2: Game info")
        v = values or InfoValues()
        self.cog, self.wish_id = cog, wish_id
        self.game = ui.TextInput(max_length=100, placeholder="e.g. Subnautica 2", default=v.game or None)
        self.platforms = ui.TextInput(required=False, max_length=120, placeholder="e.g. PC, PS5, Xbox",
                                      default=v.platforms or None)
        self.links = ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=800,
                                  placeholder="One per line, e.g.\nTrailer: https://youtu.be/…\nhttps://example.com",
                                  default=v.links or None)
        self.note = ui.TextInput(required=False, max_length=150, placeholder="e.g. Deluxe edition gets 3 days early "
                                 "access", default=v.note or None)
        self.add_item(ui.Label(text="Game", description=None if wish_id else "After Submit, press Next for the dates "
                               "(Discord can't open the second form by itself)", component=self.game))
        self.add_item(ui.Label(text="Platforms", description="Steam fills in PC/Mac/Linux if empty",
                               component=self.platforms))
        self.add_item(ui.Label(text="Links", description="Store page, trailer, website (Steam is added "
                               "automatically)", component=self.links))
        self.add_item(ui.Label(text="Note", component=self.note))

    def values(self) -> InfoValues:
        return InfoValues(self.game.value.strip(), self.platforms.value or "", self.links.value or "",
                          (self.note.value or "").strip())

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.save_info(interaction, self.values(), self.wish_id)


ROUGH = "Rough is fine: 9 Jan 2027, Feb 2027, Q3 2027, Summer 2027, 2028, TBA"


class DatesModal(ui.Modal):
    def __init__(self, cog: Any, wish_id: int, game_name: str, values: DateValues | None = None,
                 first_time: bool = False) -> None:
        title = f"{'Step 2 of 2: ' if first_time else ''}Dates for {game_name}"
        super().__init__(title=title[:45])
        v = values or DateValues()
        self.cog, self.wish_id = cog, wish_id
        self.early = ui.TextInput(required=False, max_length=200, placeholder="e.g. Feb 2027  or  Open beta: 9 Jan 2027",
                                  default=v.early or None)
        self.release = ui.TextInput(required=False, max_length=100, placeholder="e.g. Q3 2027",
                                    default=v.release or None)
        self.dlc = ui.TextInput(style=discord.TextStyle.paragraph, required=False, max_length=400,
                                placeholder="One per line, e.g.\nSeason 1: Q1 2028\nBig expansion: TBA",
                                default=v.dlc or None)
        self.add_item(ui.Label(text="🧪 Beta / Early access", description=ROUGH, component=self.early))
        self.add_item(ui.Label(text="🚀 Release", description="Leave empty to use Steam's date (if it's on Steam)",
                               component=self.release))
        self.add_item(ui.Label(text="➕ DLC / Seasons", description="Name: date, one per line", component=self.dlc))

    def values(self) -> DateValues:
        return DateValues(self.early.value or "", self.release.value or "", self.dlc.value or "")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.save_dates(interaction, self.wish_id, self.values())


class FixItView(ui.View):
    """"Fix it": opens the form again, filled in as before, so nothing has to be typed twice."""

    def __init__(self, modal_factory) -> None:
        super().__init__(timeout=900)
        self.modal_factory = modal_factory

    @ui.button(label="Fix it", emoji="✏️", style=discord.ButtonStyle.primary)
    async def fix(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await interaction.response.send_modal(self.modal_factory())


def step_two(wish: WishGame, text: str) -> ui.LayoutView:
    """After the info form, the wizard's "Next" step. Discord can't open a second form straight from a form's
    Submit (a form can only be answered with a message), so this message is just one big "Next" button."""
    container = ui.Container(accent_colour=COLOR_WISHLIST)
    container.add_item(ui.TextDisplay(f"✅ **Step 1 of 2 done.** {text}"))
    container.add_item(ui.ActionRow(WishButton("dates", wish.id, label="Next: dates →",
                                               style=discord.ButtonStyle.primary)))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


class BuyPartView(ui.View):
    """After "I'll buy it": which part (early access, release, a DLC ...)."""

    def __init__(self, cog: Any, wish: WishGame, today: date, current: str | None) -> None:
        super().__init__(timeout=900)
        self.cog, self.wish_id = cog, wish.id
        select = ui.Select(placeholder="Which part will you buy?", options=buy_options(wish, today, current))
        select.callback = self._picked
        self.select = select
        self.add_item(select)

    async def _picked(self, interaction: discord.Interaction) -> None:
        value = self.select.values[0]
        await self.cog.set_interest(interaction, self.wish_id, "buy", None if value == "-" else value, edit=True)


class RemoveView(ui.View):
    def __init__(self, cog: Any, wish_id: int) -> None:
        super().__init__(timeout=300)
        self.cog, self.wish_id = cog, wish_id

    @ui.button(label="Yes, remove it", emoji="🗑️", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await self.cog.remove_wish(interaction, self.wish_id)


# ---------------------------------------------------------------- persistent buttons
def _cog(interaction: discord.Interaction):
    return interaction.client.get_cog("Wishlist")


class PickWish(ui.DynamicItem[ui.Select], template=r"wl:pick"):
    """The dropdown under the timeline. Persistent: works after restarts."""

    def __init__(self, options: list[discord.SelectOption] | None = None) -> None:
        super().__init__(ui.Select(custom_id="wl:pick", placeholder="Open a game for dates, links and to sign up",
                                   options=options or [discord.SelectOption(label="-", value="0")]))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Select, match: re.Match[str], /):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        values = (interaction.data or {}).get("values") or ["0"]
        await _cog(interaction).show_wish(interaction, int(values[0]))


class WishlistButton(ui.DynamicItem[ui.Button], template=r"wl:(?P<action>add|mine)"):
    LABELS = {"add": ("Add a game", "➕", discord.ButtonStyle.success),
              "mine": ("My wishlist", "📋", discord.ButtonStyle.secondary)}

    def __init__(self, action: str) -> None:
        label, emoji, style = self.LABELS[action]
        super().__init__(ui.Button(label=label, emoji=emoji, style=style, custom_id=f"wl:{action}"))
        self.action = action

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match: re.Match[str], /):
        return cls(match["action"])

    async def callback(self, interaction: discord.Interaction) -> None:
        cog = _cog(interaction)
        if self.action == "add":
            await interaction.response.send_modal(InfoModal(cog))
        else:
            await cog.show_mine(interaction)


class WishButton(ui.DynamicItem[ui.Button],
                 template=r"wi:(?P<action>buy|interested|out|edit|dates|remove):(?P<id>\d+)"):
    LABELS = {
        "buy": ("I'll buy it", "🛒", discord.ButtonStyle.success),
        "interested": ("Interested", "⭐", discord.ButtonStyle.primary),
        "out": ("Not for me", None, discord.ButtonStyle.secondary),
        "edit": ("Edit info", "✏️", discord.ButtonStyle.secondary),
        "dates": ("Edit dates", "📅", discord.ButtonStyle.secondary),
        "remove": ("Remove", "🗑️", discord.ButtonStyle.danger),
    }

    def __init__(self, action: str, wish_id: int, label: str | None = None,
                 style: discord.ButtonStyle | None = None) -> None:
        default_label, emoji, default_style = self.LABELS[action]
        label, style = label or default_label, style or default_style
        if label != default_label:
            emoji = None  # "Next: dates →" reads like a wizard button without the calendar icon
        super().__init__(ui.Button(label=label, emoji=emoji, style=style, custom_id=f"wi:{action}:{wish_id}"))
        self.action = action
        self.wish_id = wish_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match: re.Match[str], /):
        return cls(match["action"], int(match["id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        await _cog(interaction).handle_button(interaction, self.action, self.wish_id)
