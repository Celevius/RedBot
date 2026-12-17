"""Private bot replies ("Only you can see this") disappear on their own after a few minutes.

Discord shows ephemeral replies at the bottom of the channel, under the board/calendar/wishlist messages, until the
member clicks "Dismiss message". With many commands and buttons that pile up and hide the actual cards.

How it works:
- Every ephemeral reply the bot sends (to a command, button, menu or form) is remembered with a way to delete it.
- After the server's delay (default 5 minutes, `/redbot private-replies`) it is deleted.
- While a member is still using a reply (clicks a button or menu on it, opens a form from it), the timer starts over,
  so a card isn't pulled away mid-use.
- Discord only lets a bot delete an ephemeral reply through the interaction's token, which is valid for 15 minutes.
  So the delay is at most 14 minutes and a reply is always deleted before its newest token runs out.

All of this hooks into discord.py's reply methods once (`install`), so every feature, also future ones, is covered
without each `send_message(..., ephemeral=True)` having to remember it.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import discord

log = logging.getLogger(__name__)

DEFAULT_MINUTES = 5
MAX_MINUTES = 14  # Discord interaction tokens are valid for 15 minutes
TOKEN_LIFETIME = 15 * 60.0
TOKEN_MARGIN = 30.0  # delete at the latest this many seconds before the newest token expires

Deleter = Callable[[], Awaitable[Any]]


def meta_key(guild_id: int) -> str:
    return f"private_reply_minutes:{guild_id}"


@dataclass
class _Tracked:
    guild_id: int | None
    # (delete function, when its token expires), newest last
    deleters: list[tuple[Deleter, float]] = field(default_factory=list)
    task: asyncio.Task | None = None


class PrivateReplyCleanup:
    def __init__(self, default_minutes: int = DEFAULT_MINUTES,
                 get_meta: Callable[[str], Awaitable[str | None]] | None = None,
                 clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep):
        self.default_minutes = clamp_minutes(default_minutes)
        self._get_meta = get_meta
        self._clock = clock
        self._sleep = sleep
        self._minutes: dict[int, int] = {}
        self._tracked: dict[int, _Tracked] = {}
        # interaction token -> (expires at, guild id), so follow-up messages know their deadline and server
        self._tokens: dict[str, tuple[float, int | None]] = {}

    # ------------------------------------------------------------------ settings
    async def minutes_for(self, guild_id: int | None) -> int:
        if guild_id is None:
            return self.default_minutes
        if guild_id not in self._minutes:
            value = await self._get_meta(meta_key(guild_id)) if self._get_meta else None
            try:
                self._minutes[guild_id] = clamp_minutes(int(value)) if value not in (None, "") else self.default_minutes
            except ValueError:
                self._minutes[guild_id] = self.default_minutes
        return self._minutes[guild_id]

    def set_minutes(self, guild_id: int, minutes: int) -> None:
        """Remember a server's new delay (the caller saves it in the database)."""
        self._minutes[guild_id] = clamp_minutes(minutes)

    # ------------------------------------------------------------------ tracking
    def remember_token(self, token: str, expires_at: float, guild_id: int | None) -> None:
        now = self._clock()
        if len(self._tokens) > 500:
            self._tokens = {t: v for t, v in self._tokens.items() if v[0] > now}
        self._tokens[token] = (expires_at, guild_id)

    def token_info(self, token: str) -> tuple[float, int | None]:
        return self._tokens.get(token, (self._clock() + TOKEN_LIFETIME - 60, None))

    def track(self, message_id: int, deleter: Deleter, expires_at: float, guild_id: int | None) -> None:
        """A new private reply: delete it after the delay."""
        entry = self._tracked.get(message_id)
        if entry is None:
            entry = self._tracked[message_id] = _Tracked(guild_id)
        entry.deleters.append((deleter, expires_at))
        self._restart(message_id, entry)

    def touch(self, message_id: int, deleter: Deleter | None = None, expires_at: float | None = None,
              guild_id: int | None = None) -> None:
        """A member is using a private reply: start its timer over. A fresh deleter (from the new interaction)
        keeps it deletable for longer; without one the timer can only move up to the old token's limit."""
        entry = self._tracked.get(message_id)
        if entry is None:
            if deleter is None or expires_at is None:
                return  # not ours to clean up (e.g. sent before a restart) and no way to delete it
            entry = self._tracked[message_id] = _Tracked(guild_id)
        if deleter is not None and expires_at is not None:
            entry.deleters.append((deleter, expires_at))
        self._restart(message_id, entry)

    def is_tracked(self, message_id: int) -> bool:
        return message_id in self._tracked

    def stop(self) -> None:
        for entry in self._tracked.values():
            if entry.task:
                entry.task.cancel()
        self._tracked.clear()

    def _restart(self, message_id: int, entry: _Tracked) -> None:
        if entry.task and not entry.task.done():
            entry.task.cancel()
        try:
            entry.task = asyncio.get_running_loop().create_task(self._expire(message_id, entry))
        except RuntimeError:  # no running loop (only in tests that don't need the timer)
            entry.task = None

    async def _expire(self, message_id: int, entry: _Tracked) -> None:
        try:
            minutes = await self.minutes_for(entry.guild_id)
            if minutes <= 0:
                return
            now = self._clock()
            latest = max(expires for _, expires in entry.deleters) - TOKEN_MARGIN
            await self._sleep(max(0.0, min(minutes * 60.0, latest - now)))
            # Newest token first; older ones as a fallback while they are still valid.
            for deleter, expires in reversed(entry.deleters):
                if self._clock() >= expires:
                    continue
                try:
                    await deleter()
                    return
                except discord.NotFound:
                    return  # the member already dismissed it
                except discord.HTTPException as e:
                    log.debug("Could not delete private reply %s: %s", message_id, e)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Deleting private reply %s failed", message_id)
        finally:
            if self._tracked.get(message_id) is entry and entry.task is asyncio.current_task():
                del self._tracked[message_id]

    # ------------------------------------------------------------------ hooks
    def after_response(self, interaction: discord.Interaction, result: Any, ephemeral: bool) -> None:
        """Called right after the bot answered an interaction (reply, deferral, edit or form)."""
        expires = interaction.expires_at.timestamp()
        guild_id = interaction.guild_id
        self.remember_token(interaction.token, expires, guild_id)
        rtype = interaction.response.type
        T = discord.InteractionResponseType
        if ephemeral and rtype in (T.channel_message, T.deferred_channel_message):
            message_id = getattr(result, "message_id", None) or -interaction.id
            self.track(message_id, interaction.delete_original_response, expires, guild_id)
        message = interaction.message
        if message is not None and message.flags.ephemeral:
            # The member used a button, menu or form on a private reply: they are still busy with it.
            if rtype in (T.message_update, T.deferred_message_update):
                # Now this interaction's original response is that message, deletable with a fresh token.
                self.touch(message.id, interaction.delete_original_response, expires, guild_id)
            else:
                self.touch(message.id)

    def after_followup(self, webhook: discord.Webhook, message: Any) -> None:
        if message is None or not message.flags.ephemeral:
            return
        expires, guild_id = self.token_info(webhook.token or "")
        self.track(message.id, message.delete, expires, guild_id)


def clamp_minutes(minutes: int) -> int:
    return max(0, min(MAX_MINUTES, int(minutes)))


# ---------------------------------------------------------------------- discord.py hooks
_active: PrivateReplyCleanup | None = None
_originals: dict[str, Any] = {}


def install(cleanup: PrivateReplyCleanup) -> None:
    """Hook the cleanup into discord.py's reply methods (once per process; a later call swaps the cleanup)."""
    global _active
    _active = cleanup
    if _originals:
        return
    R = discord.InteractionResponse

    def wrap_response(name: str, ephemeral_of: Callable[[dict], bool]):
        original = getattr(R, name)
        _originals[name] = original

        @functools.wraps(original)
        async def wrapper(self, *args, **kwargs):
            result = await original(self, *args, **kwargs)
            if _active is not None:
                try:
                    _active.after_response(self._parent, result, ephemeral_of(kwargs))
                except Exception:
                    log.exception("Private reply cleanup failed")
            return result

        setattr(R, name, wrapper)

    wrap_response("send_message", lambda kw: bool(kw.get("ephemeral")))
    wrap_response("defer", lambda kw: bool(kw.get("ephemeral")))
    wrap_response("edit_message", lambda kw: False)
    wrap_response("send_modal", lambda kw: False)

    original_send = discord.Webhook.send
    _originals["webhook_send"] = original_send

    @functools.wraps(original_send)
    async def send(self, *args, **kwargs):
        if _active is None or not kwargs.get("ephemeral") or self.type is not discord.WebhookType.application:
            return await original_send(self, *args, **kwargs)
        kwargs["wait"] = True  # we need the message to delete it later
        message = await original_send(self, *args, **kwargs)
        try:
            _active.after_followup(self, message)
        except Exception:
            log.exception("Private reply cleanup failed")
        return message

    discord.Webhook.send = send


def uninstall() -> None:
    """Undo `install` (used by tests)."""
    global _active
    _active = None
    for name, original in _originals.items():
        if name == "webhook_send":
            discord.Webhook.send = original
        else:
            setattr(discord.InteractionResponse, name, original)
    _originals.clear()
