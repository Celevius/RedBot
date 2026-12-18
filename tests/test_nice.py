"""The 69 easter eggs (nice.py): Nice awards in the recap, "(nice)" in /stats, Nice Day, nice price, admin switch."""

import io
import sys
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import discord
import pytest
from PIL import Image

from discord_check import discord_problems  # tests/discord_check.py
from redbot.blackboard import price_line
from redbot.bot import RedBot
from redbot.calendar_image import render_calendar_png
from redbot.config import Config
from redbot.db import PlayEntry
from redbot.nice import find_awards, is_nice_day, nice_duration, nice_price
from redbot.recap import RecapConfig, build_recap, render_recap
from redbot.stats import aggregate, render_member_stats, render_stats

TZ = ZoneInfo("Europe/Berlin")
H = 3600


def at(*args) -> float:
    return datetime(*args, tzinfo=TZ).timestamp()


def text_of(view) -> str:
    return str(view.to_components())


# ---------------------------------------------------------------------------------------------- the rules
@pytest.mark.parametrize("seconds,nice", [(69 * H, True), (68.6 * H, True), (69.4 * H, True), (69.6 * H, False),
                                          (69 * 60, False), (6 * H + 9 * 60, True), (169 * H, False), (6.9 * H, False)])
def test_nice_means_what_the_members_see(seconds, nice):
    assert nice_duration(seconds) is nice


def test_nice_price_and_day():
    assert nice_price(69, ["14,99€"]) and nice_price(0, ["6,69€"]) and nice_price(10, ["£0.69"])
    assert not nice_price(50, ["14,99€", "£6.90"]) and not nice_price(0, ["6,695€"])
    assert is_nice_day(datetime(2027, 9, 6).date()) and not is_nice_day(datetime(2027, 6, 9).date())


def test_price_line_tag_only_when_on():
    prices = {"DE": {"final": "9,69€", "initial": "29,99€", "discount": 69}}
    assert "nice price" in price_line(prices, nice=True)
    assert "nice price" not in price_line(prices)


# ---------------------------------------------------------------------------------------------- awards
def play(user, game, start, hours):
    return PlayEntry(user, game, game.title(), start, start + hours * H)


def test_awards_exact_time_milestones_and_sessions():
    since, until = at(2026, 12, 1), at(2027, 1, 1)
    old = at(2026, 11, 1)
    entries = [
        # 10: exactly 69 h this month (6 x 11.5 h)
        *[play(10, "valheim", since + i * 86400, 11.5) for i in range(6)],
        # 20: had 60 h of Helldivers before, plays 10 h now -> crosses 69 h
        *[play(20, "helldivers", old + i * 86400, 10) for i in range(6)],
        play(20, "helldivers", since + 3600, 10),
        # 30: 68 sessions before (67 short + 1 long), 2 now -> 69th session; already above 69 h in wow
        *[play(30, "wow", old + i * 1800, 0.1) for i in range(67)],
        play(30, "wow", old - 30 * 86400, 80),
        play(30, "wow", since + 7200, 0.5), play(30, "wow", since + 9000, 0.5),
    ]
    stats = aggregate(entries, since, until)
    awards = {(a.user_id, a.key): a.text for a in find_awards(entries, stats, since, until, "this month", "x")}
    assert awards[(10, "time:x")] == "played exactly **69 h** this month."
    assert "**69 h** in Helldivers" in awards[(20, "game:helldivers:69")]
    assert (30, "sessions:69") in awards
    assert not any(k[1].startswith("game:wow") for k in awards)  # crossed long ago
    only_exact = find_awards(entries, stats, since, until, "", "x", milestones=False)
    assert [a.key for a in only_exact] == ["time:x"] and only_exact[0].text == "played exactly **69 h**."


def test_award_card_follows_the_poster():
    since, until = at(2026, 12, 1), at(2027, 1, 1)
    entries = [play(10, "valheim", since + 3600, 69)]
    recap = build_recap(entries, set(), datetime.fromtimestamp(since, TZ), datetime.fromtimestamp(until, TZ), 0,
                        history_before=False)
    recap.easter_eggs = True
    recap.awards = find_awards(entries, recap.stats, since, until, recap.period_phrase, "x")
    assert recap.nice_total  # the whole server played 69 h too
    view = render_recap(recap, True, None, with_medal=True)
    text = text_of(view)
    assert "THE NICE AWARD" in text and "this month were very nice" in text and "<@10>" in text
    assert "The whole server played **69 h**" in text and "attachment://nice.png" in text
    assert discord_problems(view, [SimpleNamespace(filename="recap.png"), SimpleNamespace(filename="nice.png")]) == []
    recap.easter_eggs = False
    assert "NICE AWARD" not in text_of(render_recap(recap, True, None))


def test_stats_say_nice_only_when_on():
    entries = [play(10, "valheim", 0, 69)]
    stats = aggregate(entries, 0, 10**9)
    assert "69 h (nice)" in text_of(render_stats(stats, "All time", {10: "Luna"}, nice=True))
    assert "(nice)" not in text_of(render_stats(stats, "All time", {10: "Luna"}))
    member = text_of(render_member_stats(stats, "All time", "Luna", 10, nice=True, awards=3))
    assert "69 h (nice)" in member and "3 nice awards collected" in member


def test_nice_day_tile_is_gold():
    now = at(2027, 9, 1, 12)  # Wednesday; 6 September is the next Monday, inside the two weeks
    plain = Image.open(io.BytesIO(render_calendar_png([], now, TZ)))
    nice = Image.open(io.BytesIO(render_calendar_png([], now, TZ, nice=True)))
    assert plain.size == nice.size and plain.tobytes() != nice.tobytes()
    assert render_calendar_png([], at(2027, 3, 1, 12), TZ, nice=True) == render_calendar_png([], at(2027, 3, 1, 12), TZ)


# ---------------------------------------------------------------------------------------------- on the real bot
@pytest.fixture
async def bot(tmp_path, monkeypatch):
    b = RedBot(Config("x", str(tmp_path / "bot.sqlite3"), None, True, 3, 60))
    await b.db.connect()
    for ext in ("redbot.cogs.playing", "redbot.cogs.sessions", "redbot.cogs.stats", "redbot.cogs.recap",
                "redbot.cogs.admin"):
        await b.load_extension(ext)
    for cog in b.cogs.values():
        for loop in ("loop", "rescan", "remind_expiring"):
            if hasattr(cog, loop):
                getattr(cog, loop).cancel()
    guild = SimpleNamespace(id=1, get_member=lambda uid: SimpleNamespace(id=uid, display_name=f"M{uid}"))
    monkeypatch.setattr(b, "get_guild", lambda gid: guild if gid == 1 else None)
    yield b
    await b.db.close()


def fake_channel():
    msg = MagicMock(id=777)
    msg.edit = AsyncMock()
    channel = MagicMock(id=55)
    channel.send = AsyncMock(return_value=msg)
    channel.permissions_for.return_value = SimpleNamespace(attach_files=True)
    return channel


async def add_play(bot, user, game, start, hours):
    await bot.db.conn.execute(
        "INSERT INTO play_log (guild_id, user_id, game_key, game_name, source, started_at, ended_at) "
        "VALUES (1, ?, ?, ?, 'auto', ?, ?)", (user, game, game.title(), start, start + hours * H))
    await bot.db.conn.commit()


async def test_recap_gives_each_award_once(bot, monkeypatch):
    cog = bot.get_cog("Recap")
    channel = fake_channel()
    monkeypatch.setattr(sys.modules[type(cog).__module__], "get_text_channel", AsyncMock(return_value=channel))
    dec, jan, feb = datetime(2026, 12, 1, tzinfo=TZ), datetime(2027, 1, 1, tzinfo=TZ), datetime(2027, 2, 1, tzinfo=TZ)
    await add_play(bot, 10, "valheim", at(2026, 11, 1), 5)            # some history before
    await add_play(bot, 10, "valheim", at(2026, 12, 2), 12)
    await add_play(bot, 10, "valheim", at(2026, 12, 3), 12)
    await add_play(bot, 10, "valheim", at(2026, 12, 4), 12)
    await add_play(bot, 10, "valheim", at(2026, 12, 5), 12)
    await add_play(bot, 10, "valheim", at(2026, 12, 6), 12)
    await add_play(bot, 10, "valheim", at(2026, 12, 7), 9)             # 69 h in December, 74 h all time
    await add_play(bot, 20, "wow", at(2026, 12, 8), 3)                 # server total 72 h: not nice itself
    cfg = RecapConfig(channel_id=55, every="month")

    await cog.post(1, cfg, dec, jan)
    kwargs = channel.send.await_args.kwargs
    names = [f.filename for f in kwargs["files"]]
    assert names == ["recap.png", "nice.png"]
    assert discord_problems(kwargs["view"], kwargs["files"]) == []
    text = text_of(kwargs["view"])
    assert "played exactly **69 h** this month" in text and "crossed **69 h** in Valheim" in text
    assert not kwargs["allowed_mentions"].users  # nobody pinged
    assert await bot.db.count_awards(1, 10) == 2

    # Same month again (e.g. a second recap with a long look-back): nothing new to award
    await cog.post(1, cfg, dec, jan)
    assert "file" in channel.send.await_args.kwargs  # no award card, so no medal
    assert "NICE AWARD" not in text_of(channel.send.await_args.kwargs["view"])

    # Switched off: no card even for new hits
    await add_play(bot, 20, "wow", at(2027, 1, 3), 69)
    await bot.db.set_setting(1, "easter_eggs", 0)
    await cog.post(1, cfg, jan, feb)
    assert "NICE AWARD" not in text_of(channel.send.await_args.kwargs["view"])
    assert await bot.db.count_awards(1, 20) == 0


async def test_admin_switch(bot):
    admin = bot.get_cog("Admin")
    cmd = next(c for c in admin.redbot.commands if c.name == "easter-eggs")
    i = MagicMock(guild_id=1)
    i.response.send_message = AsyncMock()
    await cmd.callback(admin, i, False)
    assert await bot.db.get_setting(1, "easter_eggs") == 0
    assert "**off**" in i.response.send_message.await_args.args[0]
    await cmd.callback(admin, i, None)
    assert "**off**" in i.response.send_message.await_args.args[0]
    await cmd.callback(admin, i, True)
    assert "**on**" in i.response.send_message.await_args.args[0]


async def test_member_stats_show_collected_awards(bot):
    await bot.db.add_awards(1, [(10, "sessions:69", "x"), (10, "game:valheim:69", "y"), (10, "sessions:69", "x")])
    stats = bot.get_cog("Stats")
    member = MagicMock(spec=discord.Member, id=10, display_name="Luna")
    await add_play(bot, 10, "valheim", 0, 1)
    view = await stats.build(1, 0, 10**10, "All time", member)
    assert "2 nice awards collected" in text_of(view)


# ---------------------------------------------------------------------------------------------- second batch
def test_server_card_gold_at_6_of_9():
    from redbot.db import GameServer
    from redbot.gameserver import ServerStatus
    from redbot.server_cards import render_server_card
    server = GameServer(1, 1, 10, "valheim", "Valheim", "1.2.3.4", 2456, "steam", None, None, None, False, None,
                        None, 0)
    six_of_nine = ServerStatus(True, 0, 6, 9)
    gold = render_server_card(server, None, six_of_nine, nice=True)
    assert gold.children[0].accent_colour == 0xF5C442 and "6 / 9 players** · nice." in text_of(gold)
    assert "nice." not in text_of(render_server_card(server, None, six_of_nine))
    assert "nice." not in text_of(render_server_card(server, None, ServerStatus(True, 0, 6, 10), nice=True))


async def test_note_69_and_event_69(bot):
    db = bot.db
    for i in range(70):
        note = await db.add_note(1, "valheim", "Valheim", 10, None, 2, None, 10**10)
        if i == 68:
            note_69 = note
        if i == 5:
            await db.delete_note(note.id)  # removed notes still count
    assert await db.is_note_69(1, note_69.id) and not await db.is_note_69(1, note.id)
    from redbot.blackboard import render_note
    view = render_note(note_69, None, [10], nice=True, number_69=True)
    assert "Note #69" in text_of(view) and view.children[0].accent_colour == 0xF5C442
    assert "Note #69" not in text_of(render_note(note_69, None, [10], number_69=True))  # switched off

    for i in range(69):
        s = await db.create_planned(1, 10, "valheim", "Valheim", None, 10**9 + i, 10**9 + i + 3600, None)
    assert await db.event_number(1, s.id) == 69
    from redbot.planner import render_session_card
    card = render_session_card(s, None, {}, {}, 0, False, number_69=True)
    assert "#69, NICE." in text_of(card) and card.children[0].accent_colour == 0xF5C442


# ---------------------------------------------------------------------------------------------- /nice
async def test_nice_hall_of_fame(bot):
    db = bot.db
    await db.add_awards(1, [(10, "game:valheim:69", "crossed **69 h** in Valheim (all time).")])
    await db.add_awards(1, [(20, "sessions:69", "started their **69th** game session."),
                            (20, "time:x", "played exactly **69 h** this month.")])
    rows = await db.hall_of_fame(1)
    assert [(r[0], r[1]) for r in rows] == [(20, 2), (10, 1)]

    stats = bot.get_cog("Stats")
    i = MagicMock(guild_id=1, user=SimpleNamespace(id=10))
    i.response.send_message = AsyncMock()
    await stats.nice_command.callback(stats, i)
    kwargs = i.response.send_message.await_args.kwargs
    assert kwargs["ephemeral"] and kwargs["file"].filename == "nice.png"
    assert discord_problems(kwargs["view"], [kwargs["file"]]) == []
    text = text_of(kwargs["view"])
    assert "3 nice awards so far" in text and "**1st** <@20> · **2 awards**" in text
    assert "latest: crossed 69 h in Valheim (all time) ·" in text and "Your own: 1 award · nice." in text

    await db.set_setting(1, "easter_eggs", 0)
    await stats.nice_command.callback(stats, i)
    assert "view" not in i.response.send_message.await_args.kwargs


def test_empty_hall_of_fame():
    from redbot.nice import render_hall_of_fame
    view = render_hall_of_fame([], 10, False)
    assert "No nice awards yet" in text_of(view) and "Your own: 0 awards" in text_of(view)
    assert discord_problems(view, []) == []
