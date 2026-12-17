"""Private ("Only you can see this") replies are deleted after the server's delay."""

import asyncio
import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from redbot import private_replies
from redbot.private_replies import PrivateReplyCleanup, meta_key

T = discord.InteractionResponseType
NOW = 1_000_000.0


class Sleeps:
    """Records how long the cleanup waits, without waiting."""

    def __init__(self):
        self.calls: list[float] = []

    async def __call__(self, seconds):
        self.calls.append(seconds)


def make(minutes=5, meta=None, clock=lambda: NOW):
    sleeps = Sleeps()
    meta = meta or {}

    async def get_meta(key):
        return meta.get(key)

    return PrivateReplyCleanup(minutes, get_meta, clock=clock, sleep=sleeps), sleeps


def interaction(rtype, *, message=None, guild_id=1, created=NOW, iid=77):
    return SimpleNamespace(
        id=iid, token=f"tok{iid}", guild_id=guild_id, message=message,
        expires_at=datetime.datetime.fromtimestamp(created + 900, tz=datetime.timezone.utc),
        response=SimpleNamespace(type=rtype), delete_original_response=AsyncMock(),
    )


def ephemeral_message(mid=500):
    return SimpleNamespace(id=mid, flags=SimpleNamespace(ephemeral=True))


async def settle():
    for _ in range(5):
        await asyncio.sleep(0)


async def test_ephemeral_reply_is_deleted_after_five_minutes():
    cleanup, sleeps = make()
    i = interaction(T.channel_message)
    cleanup.after_response(i, SimpleNamespace(message_id=500), ephemeral=True)
    await settle()
    assert sleeps.calls == [300]
    i.delete_original_response.assert_awaited_once()
    assert not cleanup.is_tracked(500)


async def test_public_replies_are_left_alone():
    cleanup, sleeps = make()
    i = interaction(T.channel_message)
    cleanup.after_response(i, SimpleNamespace(message_id=500), ephemeral=False)
    await settle()
    assert sleeps.calls == []
    i.delete_original_response.assert_not_awaited()


async def test_deferred_ephemeral_reply_is_tracked_too():
    cleanup, sleeps = make()
    i = interaction(T.deferred_channel_message)
    cleanup.after_response(i, SimpleNamespace(message_id=None), ephemeral=True)
    await settle()
    i.delete_original_response.assert_awaited_once()


async def test_server_setting_wins_and_zero_turns_it_off():
    cleanup, sleeps = make(meta={meta_key(1): "0", meta_key(2): "2"})
    off = interaction(T.channel_message, guild_id=1)
    cleanup.after_response(off, SimpleNamespace(message_id=1), ephemeral=True)
    two = interaction(T.channel_message, guild_id=2, iid=78)
    cleanup.after_response(two, SimpleNamespace(message_id=2), ephemeral=True)
    await settle()
    off.delete_original_response.assert_not_awaited()
    assert sleeps.calls == [120]
    two.delete_original_response.assert_awaited_once()


async def test_set_minutes_applies_without_reading_the_database_again():
    cleanup, _ = make(meta={meta_key(1): "3"})
    assert await cleanup.minutes_for(1) == 3
    cleanup.set_minutes(1, 99)
    assert await cleanup.minutes_for(1) == 14  # Discord tokens last 15 minutes


async def test_delay_never_passes_the_token_lifetime():
    # The reply was sent 12 minutes after the interaction started: only 3 minutes (minus a margin) are left.
    cleanup, sleeps = make(clock=lambda: NOW + 12 * 60)
    i = interaction(T.channel_message)
    cleanup.after_response(i, SimpleNamespace(message_id=500), ephemeral=True)
    await settle()
    assert sleeps.calls == [3 * 60 - private_replies.TOKEN_MARGIN]
    i.delete_original_response.assert_awaited_once()


async def test_clicking_a_button_on_the_reply_restarts_the_timer_with_the_new_token():
    gate = asyncio.Event()
    waits = []

    async def sleep(seconds):
        waits.append(seconds)
        await gate.wait()

    cleanup = PrivateReplyCleanup(5, None, clock=lambda: NOW, sleep=sleep)
    first = interaction(T.channel_message)
    cleanup.after_response(first, SimpleNamespace(message_id=500), ephemeral=True)
    await settle()
    click = interaction(T.message_update, message=ephemeral_message(500), iid=79)
    cleanup.after_response(click, None, ephemeral=False)
    await settle()
    assert len(waits) == 2  # the first timer was cancelled and a new one started
    gate.set()
    await settle()
    click.delete_original_response.assert_awaited_once()
    first.delete_original_response.assert_not_awaited()


async def test_opening_a_form_from_the_reply_postpones_it():
    cleanup, sleeps = make()
    first = interaction(T.channel_message)
    cleanup.after_response(first, SimpleNamespace(message_id=500), ephemeral=True)
    form = interaction(T.modal, message=ephemeral_message(500), iid=80)
    cleanup.after_response(form, None, ephemeral=False)
    await settle()
    first.delete_original_response.assert_awaited_once()  # the form has no own way to delete the reply
    form.delete_original_response.assert_not_awaited()


async def test_falls_back_to_the_older_token_if_the_new_one_fails():
    cleanup, _ = make()
    first = interaction(T.channel_message)
    cleanup.after_response(first, SimpleNamespace(message_id=500), ephemeral=True)
    click = interaction(T.deferred_message_update, message=ephemeral_message(500), iid=81)
    click.delete_original_response.side_effect = discord.HTTPException(MagicMock(status=400), "nope")
    cleanup.after_response(click, None, ephemeral=False)
    await settle()
    first.delete_original_response.assert_awaited_once()


async def test_dismissed_reply_is_no_error():
    cleanup, _ = make()
    i = interaction(T.channel_message)
    i.delete_original_response.side_effect = discord.NotFound(MagicMock(status=404), "gone")
    cleanup.after_response(i, SimpleNamespace(message_id=500), ephemeral=True)
    await settle()
    assert not cleanup.is_tracked(500)


async def test_untracked_old_reply_is_not_touched_without_a_way_to_delete_it():
    cleanup, sleeps = make()
    form = interaction(T.modal, message=ephemeral_message(900))
    cleanup.after_response(form, None, ephemeral=False)
    await settle()
    assert sleeps.calls == [] and not cleanup.is_tracked(900)


async def test_ephemeral_followups_are_deleted_with_the_interaction_token():
    cleanup, sleeps = make(meta={meta_key(3): "1"})
    cleanup.after_response(interaction(T.deferred_channel_message, guild_id=3, iid=90), None, ephemeral=True)
    message = SimpleNamespace(id=700, flags=SimpleNamespace(ephemeral=True), delete=AsyncMock())
    cleanup.after_followup(SimpleNamespace(token="tok90"), message)
    await settle()
    message.delete.assert_awaited_once()
    assert 60 in sleeps.calls


async def test_install_wraps_discord_and_can_be_undone():
    original = discord.InteractionResponse.send_message
    cleanup, _ = make()
    private_replies.install(cleanup)
    try:
        assert discord.InteractionResponse.send_message is not original
    finally:
        private_replies.uninstall()
    assert discord.InteractionResponse.send_message is original


async def test_wrapped_send_message_tracks_the_reply(monkeypatch):
    cleanup, sleeps = make()
    i = interaction(T.channel_message)

    async def fake_send(self, *args, **kwargs):
        return SimpleNamespace(message_id=600)

    monkeypatch.setattr(discord.InteractionResponse, "send_message", fake_send)
    private_replies.install(cleanup)
    try:
        response = SimpleNamespace(_parent=i)
        await discord.InteractionResponse.send_message(response, "hi", ephemeral=True)
        await settle()
    finally:
        private_replies.uninstall()
    i.delete_original_response.assert_awaited_once()


@pytest.fixture(autouse=True)
def _always_uninstall():
    yield
    private_replies.uninstall()
