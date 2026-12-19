"""Store prices: the "💶 All prices" list and /redbot prices store-link. The lookups are in prices.py / stores.py."""

from __future__ import annotations

import logging
import time

import discord
from discord.ext import commands

from .. import stores
from ..prices import all_prices_text, fetch, price_line

log = logging.getLogger(__name__)

SHOP_CHOICES = stores.SHOPS   # GOG, Microsoft Store, Battle.net (Steam's link is /redbot board game-link)


class Prices(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    async def show_all(self, interaction: discord.Interaction, key: str) -> None:
        """The private list behind "💶 All prices (N)" on board cards and Blackboard notes."""
        game = await self.bot.db.get_game_by_key_prefix(key)
        found = await self.bot.db.get_prices(game.game_key) if game else None
        if game is None or not found:
            await interaction.response.send_message("No prices known for this game yet. RedBot checks them every "
                                                    "few hours.", ephemeral=True)
            return
        prices, checked = found
        await interaction.response.send_message(all_prices_text(game.display_name, prices, checked or None),
                                                ephemeral=True, suppress_embeds=True)

    async def store_link(self, interaction: discord.Interaction, game: str, shop: str, url: str | None,
                         hide: bool) -> None:
        """/redbot prices store-link: fix a store's link for a game (wrong edition found by name, or a Battle.net
        link), hide a store for the game, or go back to automatic (no url, no hide)."""
        if shop not in SHOP_CHOICES:
            await interaction.response.send_message(f"Pick one of: {', '.join(SHOP_CHOICES)}.", ephemeral=True)
            return
        url = (url or "").strip() or None
        if url and (not url.startswith("https://") or " " in url or len(url) > 500):
            await interaction.response.send_message("Please use a full https:// link to the game's store page.",
                                                    ephemeral=True)
            return
        if url and shop == stores.GOG and not stores.gog_slug(url):
            await interaction.response.send_message(
                "That isn't a GOG game page. It looks like `https://www.gog.com/en/game/deep_rock_galactic`.",
                ephemeral=True)
            return
        if url and shop == stores.MICROSOFT and not stores.ms_id(url):
            await interaction.response.send_message(
                "That isn't a Microsoft Store or Xbox game page. It ends with the product id, e.g. "
                "`https://www.xbox.com/de-DE/games/store/deep-rock-galactic/9NBLGGH4R315`.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        db = self.bot.db
        resolved = await self.bot.resolver.resolve(game)
        name = discord.utils.escape_markdown(resolved.display_name)
        await db.set_store_link(resolved.game_key, shop, "" if hide else url)
        old = await db.get_prices(resolved.game_key)
        old_prices = dict(old[0]) if old else {}
        # A new link means a new product: forget the store's remembered id so the link's product is used.
        old_prices["ids"] = {k: v for k, v in (old_prices.get("ids") or {}).items() if k != shop}
        prices, answered = await fetch(self.bot.http_session, db, resolved, old_prices)
        now = time.time()
        await db.save_prices(resolved.game_key, prices, now)
        await self._update_notes(resolved.game_key, prices, now)
        await self.bot.board.sync(interaction.guild_id)
        if hide:
            text = f"**{shop}** is no longer shown for **{name}**."
        elif url:
            text = f"**{name}** now uses this {shop} link: <{url}>"
        else:
            text = f"**{name}** finds its {shop} price automatically again."
        line = price_line(prices)
        text += f"\nPrice line now: {line}" if line else "\nNo price found for it yet."
        if not answered:
            text += "\n-# A store didn't answer just now; RedBot tries again in about 30 minutes."
        await interaction.followup.send(text, ephemeral=True, suppress_embeds=True)

    async def _update_notes(self, game_key: str, prices: dict, now: float) -> None:
        """Blackboard notes keep their own copy of the prices: give them the new ones right away."""
        blackboard = self.bot.get_cog("Blackboard")
        for n in await self.bot.db.all_notes():
            if n.game_key != game_key:
                continue
            await self.bot.db.update_note(n.id, prices=prices, prices_checked_at=now)
            if blackboard is not None:
                await blackboard.refresh_note(n.id)


async def setup(bot) -> None:
    await bot.add_cog(Prices(bot))
