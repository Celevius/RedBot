"""/redbot backup ...: where the daily database backup goes off the server, and backups on request.

The backup file holds the data of every server the bot is in, so it is only posted when the bot is in a single
server, and only to a channel @everyone can't see.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

import discord
from discord.ext import commands

from ..backup import human_size, list_backups
from .sessions import check_channel

log = logging.getLogger(__name__)

BACKUP_PERMISSIONS = (("View Channel", "view_channel"), ("Send Messages", "send_messages"),
                      ("Attach Files", "attach_files"))


def _ago(when: dt.datetime) -> str:
    return f"<t:{int(when.timestamp())}:R>"


class Backup(commands.Cog):
    def __init__(self, bot) -> None:
        self.bot = bot

    @property
    def manager(self):
        return self.bot.backups

    async def set_channel(self, interaction: discord.Interaction, channel: Any | None) -> None:
        if interaction.guild is None:
            await interaction.response.send_message("This only works inside a server.", ephemeral=True)
            return
        if channel is None:
            await self.manager.set_offsite_channel(None, None)
            await interaction.response.send_message(
                "Backups are no longer posted to Discord. They are still made every day on the server.", ephemeral=True)
            return
        if len(self.bot.guilds) > 1:
            await interaction.response.send_message(
                f"I'm in {len(self.bot.guilds)} servers, and a backup holds the data of all of them, so I won't post it "
                "into one server's channel. The host can set `BACKUP_WEBHOOK_URL` in `.env` instead.", ephemeral=True)
            return
        target, problem = await check_channel(self.bot, interaction.guild, channel.id, BACKUP_PERMISSIONS)
        if problem:
            await interaction.response.send_message(problem, ephemeral=True)
            return
        if target.permissions_for(interaction.guild.default_role).view_channel:
            await interaction.response.send_message(
                f"Everyone can see {target.mention}. The backup holds everyone's play history and settings, so pick "
                "a channel only admins can see.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.manager.set_offsite_channel(interaction.guild.id, target.id)
        try:
            _, sent = await self.manager.backup_now()
        except Exception as exc:
            log.exception("Backup on request failed")
            await interaction.followup.send(f"Saved the channel, but the backup failed: {exc}", ephemeral=True)
            return
        posted = "The first one is already there." if sent else "Posting the first one failed, see the alert channel."
        await interaction.followup.send(
            f"🗄️ The daily database backup now also goes to {target.mention}, so it survives a broken disk on the "
            f"server. {posted}", ephemeral=True)

    async def now(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            path, sent = await self.manager.backup_now()
        except Exception as exc:
            log.exception("Backup on request failed")
            await interaction.followup.send(f"⚠️ The backup failed: {exc}", ephemeral=True)
            return
        where = f" and posted to {', '.join(sent)}" if sent else \
            ". It isn't copied off the server: pick a private channel with `/redbot backup channel`"
        await interaction.followup.send(
            f"🗄️ Backup saved on the server ({human_size(path.stat().st_size)}){where}.", ephemeral=True)

    async def status(self, interaction: discord.Interaction) -> None:
        m = self.manager
        backups = list_backups(m.backup_dir)
        daily = [b for b in backups if b.kind == "daily"]
        target = await m.offsite_channel()
        lines = ["### 🗄️ Database backups"]
        if m.keep_days <= 0:
            lines.append("⚠️ Daily backups are **off** on the server (`BACKUP_KEEP_DAYS=0`).")
        elif daily:
            lines.append(f"Last daily backup {_ago(daily[0].created)} ({human_size(daily[0].size)}). "
                         f"{len(daily)} daily backups kept (up to {m.keep_days}), made after {m.hour}:00.")
        else:
            lines.append(f"No daily backup yet. The first one is made after {m.hour}:00.")
        updates = [b for b in backups if b.kind == "before-update"]
        if updates:
            lines.append(f"Last backup before an update: {_ago(updates[0].created)} ({updates[0].note}).")
        if target:
            off = f" Last copy posted {_ago(m.last_offsite)}." if m.last_offsite else ""
            lines.append(f"Off the server: <#{target[1]}>.{off}")
        elif m.webhook_url:
            lines.append("Off the server: the webhook in `BACKUP_WEBHOOK_URL`.")
        else:
            lines.append("⚠️ **Not copied off the server.** A broken disk would take the backups along. "
                         "Pick a private channel with `/redbot backup channel`.")
        if m.last_error:
            lines.append(f"⚠️ Last attempt failed: {m.last_error}")
        await interaction.response.send_message("\n".join(lines), ephemeral=True)


async def setup(bot) -> None:
    await bot.add_cog(Backup(bot))
