"""The servers channel: one card per game server that members host, plus a header with "Add a server".

    ┌──────────────────────────────────────────────┐
    │ 🟢 ONLINE                                    │
    │ Valheim                                      │
    │ ┌──────────────────────────────────────────┐ │
    │ │          wide game artwork               │ │
    │ └──────────────────────────────────────────┘ │
    │ 🟩🟩🟩⬛⬛⬛⬛⬛⬛⬛  3 / 10 players            │
    │ „Redemption Valheim“ · hosted by @Luna       │
    │ 🔒 Login for @Valheim crew                   │
    │ [🔑 Show login] [✏️ Manage]                   │
    └──────────────────────────────────────────────┘

The login (address and password) is never in the card. "Show login" answers only the member who pressed it,
and only if they may see it (see Servers.can_see_login).
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

import discord
from discord import ui

from .db import Game, GameServer
from .nice import COLOR_NICE
from .gameserver import ServerStatus, parse_address

COLOR_ONLINE = 0x3DDC84
COLOR_OFFLINE = 0xFF4B55
COLOR_UNKNOWN = 0x4E5058


def _esc(text: str) -> str:
    return discord.utils.escape_markdown(text)


def players_text(status: ServerStatus) -> str:
    if status.players is None:
        return ""
    return f"{status.players}/{status.max_players}" if status.max_players else str(status.players)


def status_line(status: ServerStatus | None, *, players: bool = True) -> str | None:
    """One line for the planner and the board, e.g. "🟢 Server online · 3/10 players". None while unknown."""
    if status is None:
        return None
    if not status.online:
        return "🔴 Server offline"
    text = "🟢 Server online"
    count = players_text(status)
    if players and count:
        text += f" · {count} player{'s' if status.players != 1 else ''}"
    return text


def server_status_line(client: Any, guild_id: int, game_key: str, *, players: bool = True) -> str | None:
    """Public helper for the other features (board, calendar, session cards): the status of this game's server
    in this Discord server, or None if there is none or it hasn't been checked yet. Reads the cache of the
    Servers cog only, so it is cheap and never waits for the network."""
    get_cog = getattr(client, "get_cog", None)
    cog = get_cog("Servers") if callable(get_cog) else None
    game_status = getattr(cog, "game_status", None)
    if not callable(game_status):
        return None
    status = game_status(guild_id, game_key)
    return status_line(status, players=players) if isinstance(status, ServerStatus) else None


BAR_SEGMENTS = 10


def players_bar(status: ServerStatus) -> str | None:
    """🟩🟩🟩⬛⬛⬛⬛⬛⬛⬛  **3 / 10 players** (design: A's artwork + C's players bar, Dominik 2026-12-16).
    None when the server doesn't report players (TCP check)."""
    if status.players is None:
        return None
    if not status.max_players:
        return f"👥 **{status.players} player{'s' if status.players != 1 else ''}**"
    filled = round(min(status.players, status.max_players) / status.max_players * BAR_SEGMENTS)
    if status.players and not filled:
        filled = 1  # one player still shows
    bar = "🟩" * filled + "⬛" * (BAR_SEGMENTS - filled)
    return f"{bar}  **{status.players} / {status.max_players} players**"


def last_players_line(server: GameServer, status: ServerStatus | None) -> str | None:
    """When players were last on the server. "Right now" while they are, so the card isn't edited every check."""
    if status and status.online and (status.players or 0) > 0:
        return "👥 Last players: right now"
    if server.players_seen_at:
        ts = int(server.players_seen_at)
        return f"👥 Last players: <t:{ts}:f> (<t:{ts}:R>)"
    if status and status.online and status.players == 0:
        return "👥 No players seen yet"  # only when the check can count players (Steam query)
    return None


def is_6_of_9(status: ServerStatus | None) -> bool:
    """6 of 9 players online: the 69 easter egg (nice.py)."""
    return bool(status and status.online and status.players == 6 and status.max_players == 9)


def render_server_card(server: GameServer, game: Game | None, status: ServerStatus | None,
                       online_since: float | None = None, nice: bool = False) -> ui.LayoutView:
    """nice: the 69 easter eggs are on; at 6 / 9 players the card gets a gold frame and says so."""
    if status is None:
        heading, colour = "⚪ CHECKING …", COLOR_UNKNOWN
    elif status.online:
        heading, colour = "🟢 ONLINE", COLOR_ONLINE
    else:
        heading, colour = "🔴 OFFLINE", COLOR_OFFLINE
    title = game.display_name if game else server.game_name
    name = f"[{_esc(title)}]({game.store_url})" if game and game.store_url else _esc(title)
    header = ui.TextDisplay(f"**{heading}**\n## {name}")

    gold = nice and is_6_of_9(status)
    container = ui.Container(accent_colour=COLOR_NICE if gold else colour)
    if game and game.wide_picture:  # an admin's picture (/redbot board game-icon) wins
        container.add_item(header)
        container.add_item(ui.MediaGallery(discord.MediaGalleryItem(game.wide_picture, description=title[:100])))
    elif game and game.icon_url:
        container.add_item(ui.Section(header, accessory=ui.Thumbnail(game.icon_url)))
    else:
        container.add_item(header)

    lines = []
    bar = players_bar(status) if status and status.online else None
    if bar:
        lines.append(bar + (" · nice." if gold else ""))
    first = f"Hosted by <@{server.owner_id}>"
    if status and status.name:
        first = f"„{_esc(status.name[:80])}“ · " + first
    lines.append(first)
    if status and status.online and online_since:
        lines.append(f"🕒 Online since <t:{int(online_since)}:R>")
    elif status and not status.online and online_since:
        lines.append(f"🕒 Offline since <t:{int(online_since)}:R>")
    seen = last_players_line(server, status)
    if seen:
        lines.append(seen)
    if server.join_address or server.password:
        # No role name on the public card (Dominik): who to ask is enough, the button tells each member if they may.
        lines.append("🔒 Login details: ask the host if you can't see them")
    container.add_item(ui.TextDisplay("\n".join(lines)))
    container.add_item(ui.Separator())
    buttons = [ServerButton("manage", server.id)]
    if server.join_address or server.password:
        buttons.insert(0, ServerButton("login", server.id))
    container.add_item(ui.ActionRow(*buttons))
    view = ui.LayoutView(timeout=None)
    view.add_item(container)
    return view


def render_servers_header(count: int, host_role_id: int | None) -> ui.LayoutView:
    who = f"admins and <@&{host_role_id}>" if host_role_id else "admins"
    text = ("-# GAME SERVERS\n## 🖥️ Our game servers\n"
            + (f"{count} server{'s' if count != 1 else ''} below. Status and players are checked every minute. "
               if count else "No servers yet. ")
            + f"Login details are only shown to the people the host allows.\n-# Servers can be added by {who}.")
    view = ui.LayoutView(timeout=None)
    view.add_item(ui.Container(ui.TextDisplay(text), ui.ActionRow(AddServerButton()), accent_colour=COLOR_UNKNOWN))
    return view


def view_hash(view: ui.LayoutView) -> str:
    payload = json.dumps(view.to_components(), sort_keys=True, default=str)
    return hashlib.sha1(payload.encode()).hexdigest()


def _cog(interaction: discord.Interaction):
    return interaction.client.get_cog("Servers")


class ServerButton(ui.DynamicItem[ui.Button], template=r"srv:(?P<action>login|manage):(?P<id>\d+)"):
    LABELS = {"login": ("Show login", "🔑", discord.ButtonStyle.primary),
              "manage": ("Manage", "✏️", discord.ButtonStyle.secondary)}

    def __init__(self, action: str, server_id: int) -> None:
        label, emoji, style = self.LABELS[action]
        super().__init__(ui.Button(label=label, emoji=emoji, style=style, custom_id=f"srv:{action}:{server_id}"))
        self.action = action
        self.server_id = server_id

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match: re.Match[str], /):
        return cls(match["action"], int(match["id"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        if self.action == "login":
            await _cog(interaction).show_login(interaction, self.server_id)
        else:
            await _cog(interaction).manage(interaction, self.server_id)


class AddServerButton(ui.DynamicItem[ui.Button], template=r"srv:add"):
    def __init__(self) -> None:
        super().__init__(ui.Button(label="Add a server", emoji="➕", style=discord.ButtonStyle.success,
                                   custom_id="srv:add"))

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: ui.Button, match: re.Match[str], /):
        return cls()

    async def callback(self, interaction: discord.Interaction) -> None:
        await _cog(interaction).open_form(interaction, None)


def own_check_address(server: GameServer | None) -> str | None:
    """What the form's query field shows: only an address the host typed there themselves. A server that is checked
    at its join address (field left empty) shows an empty field, so nothing looks filled in automatically."""
    if server is None:
        return None
    if server.join_address and parse_address(server.join_address) == (server.check_address, server.check_port):
        return None
    return f"{server.check_address}:{server.check_port}"


class ServerModal(ui.Modal):
    """Add or change a server. Only the game and the join address are needed; the rest is optional."""

    def __init__(self, cog: Any, server: GameServer | None = None, password: str | None = None) -> None:
        super().__init__(title="Change server" if server else "Add a game server")
        self.cog = cog
        self.server_id = server.id if server else None
        self.game = ui.TextInput(max_length=100, placeholder="e.g. Valheim",
                                 default=server.game_name if server else None)
        self.join = ui.TextInput(max_length=200, placeholder="e.g. myserver.net:2456 or 203.0.113.7:2456",
                                 default=server.join_address if server else None)
        self.password = ui.TextInput(required=False, max_length=200, placeholder="Leave empty if there is none",
                                     default=password)
        self.check = ui.TextInput(required=False, max_length=200, default=own_check_address(server),
                                  placeholder="e.g. myserver.net:2457 (admins: host:2457)")
        defaults = [discord.Object(id=server.access_role_id)] if server and server.access_role_id else []
        self.role = ui.RoleSelect(required=False, placeholder="Nobody but you and the admins",
                                  default_values=defaults)
        self.add_item(ui.Label(text="Game", component=self.game))
        self.add_item(ui.Label(text="Join address", description="What players type to connect (kept private)",
                               component=self.join))
        self.add_item(ui.Label(text="Password (optional)", description="Stored encrypted, shown only with the login",
                               component=self.password))
        self.add_item(ui.Label(text="Who may see the login?", component=self.role))
        self.add_item(ui.Label(text="Query address:port (optional)",
                               description="Never filled in for you. Empty = check the join address. Valheim: 2457",
                               component=self.check))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        role = self.role.values[0] if self.role.values else None
        await self.cog.save_from_form(interaction, self.server_id, game=self.game.value.strip(),
                                      join=self.join.value.strip(), password=self.password.value,
                                      check=self.check.value.strip(), role_id=role.id if role else None)


class PickServer(ui.View):
    """/redbot servers list: pick a server (admins see all), then the same buttons as "Manage"."""

    def __init__(self, cog: Any, servers: list[GameServer]) -> None:
        super().__init__(timeout=600)
        self.cog = cog
        self.select = ui.Select(placeholder="Pick a server to change, check or remove", options=[
            discord.SelectOption(label=f"#{s.id} {s.game_name}"[:100], value=str(s.id),
                                 description=f"{s.check_address}:{s.check_port}"[:100])
            for s in servers[:25]])
        self.select.callback = self._picked
        self.add_item(self.select)

    async def _picked(self, interaction: discord.Interaction) -> None:
        await self.cog.manage(interaction, int(self.select.values[0]))


class ManageView(ui.View):
    """Shown only to the host (or an admin) after pressing "Manage"."""

    def __init__(self, cog: Any, server_id: int) -> None:
        super().__init__(timeout=600)
        self.cog = cog
        self.server_id = server_id

    @ui.button(label="Change details", emoji="✏️", style=discord.ButtonStyle.primary)
    async def change(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await self.cog.open_form(interaction, self.server_id)

    @ui.button(label="Check now", emoji="🔄", style=discord.ButtonStyle.secondary)
    async def check_now(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await self.cog.check_now(interaction, self.server_id)

    @ui.button(label="Remove server", emoji="🗑️", style=discord.ButtonStyle.danger)
    async def remove(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await self.cog.remove(interaction, self.server_id)
