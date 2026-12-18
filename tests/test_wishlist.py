"""Game wishlist: date parsing, the timeline picture, the wishlist message and the buttons on a real RedBot."""

import sys
from datetime import date
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from redbot.db import Game
from redbot.games import SteamRelease, steam_appid
from redbot.wishdates import (DateError, Milestone, date_fields, date_text, finished_since, next_milestone,
                              parse_date, parse_date_fields, parse_links, parse_platforms)
from redbot.wishlist import DetailsModal, DetailValues, MainModal, MainValues
from redbot.wishlist_image import TimelineRow, render_wishlist_png

from test_integration import bot  # noqa: F401  (the real-bot fixture)

TODAY = date(2026, 12, 17)


def dates(early="", release="", dlc=""):
    return parse_date_fields(early, release, dlc, TODAY)


@pytest.mark.parametrize("text,start,end,precision,shown", [
    ("9 Jan 2027", "2027-01-09", "2027-01-09", "day", "9 Jan 2027"),
    ("09.01.2027", "2027-01-09", "2027-01-09", "day", "9 Jan 2027"),
    ("2027-01-09", "2027-01-09", "2027-01-09", "day", "9 Jan 2027"),
    ("Jan 9, 2027", "2027-01-09", "2027-01-09", "day", "9 Jan 2027"),   # how Steam writes it
    ("9. Januar 2027", "2027-01-09", "2027-01-09", "day", "9 Jan 2027"),
    ("Feb 2027", "2027-02-01", "2027-02-28", "month", "Feb 2027"),
    ("02.2027", "2027-02-01", "2027-02-28", "month", "Feb 2027"),
    ("Q3 2027", "2027-07-01", "2027-09-30", "quarter", "Q3 2027"),
    ("H2 2027", "2027-07-01", "2027-12-31", "half", "H2 2027"),
    ("Summer 2027", "2027-06-01", "2027-08-31", "season", "Summer 2027"),
    ("Sommer 2027", "2027-06-01", "2027-08-31", "season", "Summer 2027"),
    ("late 2027", "2027-09-01", "2027-12-31", "part", "Late 2027"),
    ("2028", "2028-01-01", "2028-12-31", "year", "2028"),
    ("TBA", None, None, "tba", "TBA"),
    ("Coming soon", None, None, "tba", "TBA"),
])
def test_parse_date_understands_vague_dates(text, start, end, precision, shown):
    s, e, p = parse_date(text, TODAY)
    assert (s and s.isoformat(), e and e.isoformat(), p) == (start, end, precision)
    assert date_text(Milestone("release", None, start, end, p)) == shown


@pytest.mark.parametrize("text", ["next week", "31.02.2027", "Q5 2027", "1850"])
def test_parse_date_rejects_nonsense_with_a_helpful_message(text):
    with pytest.raises(DateError):
        parse_date(text, TODAY)


def test_dates_form_fields():
    ms = dates("Open beta: 9 Jan 2027\nFeb 2027", "Q3 2027", "DLC Season 1: 2028\nBig expansion: TBA")
    assert [(m.kind, m.label, m.text) for m in ms] == [
        ("early_access", "Open beta", "9 Jan 2027"), ("early_access", None, "Feb 2027"), ("release", None, "Q3 2027"),
        ("dlc", "Season 1", "2028"), ("dlc", "Big expansion", "TBA")]
    assert [m.name for m in ms] == ["Open beta", "Beta / Early access", "Release", "DLC: Season 1",
                                    "DLC: Big expansion"]
    # Round trip into the edit form.
    assert dates(*date_fields(ms)) == ms
    assert dates() == []


def test_dates_form_lists_every_problem():
    with pytest.raises(DateError) as err:
        dates("soon-ish", "someday", "Season 1: Q9 2027")
    text = str(err.value)
    assert "Beta / Early access" in text and "someday" in text and "DLC / Seasons" in text


def test_old_beta_entries_become_beta_early_access():
    m = Milestone.from_dict({"kind": "beta", "label": None, "start": "2027-01-09", "end": "2027-01-09",
                             "precision": "day"})
    assert (m.kind, m.name) == ("early_access", "Beta")


def test_next_milestone_and_finished():
    ms = dates("1 Dec 2026", "Q1 2027")
    assert next_milestone(ms, TODAY).kind == "release"
    assert finished_since(ms) is None or finished_since(ms) > TODAY
    out = dates(release="1 Nov 2026")
    assert next_milestone(out, TODAY) is None and finished_since(out) == date(2026, 11, 1)
    assert finished_since(dates(release="TBA")) is None


def test_platforms_and_links():
    assert parse_platforms("pc, PlayStation 5 / xbox series x and Switch 2") == ["PC", "PS5", "Xbox", "Switch 2"]
    assert parse_links("https://youtu.be/abc\nWebsite: https://example.com/game") == [
        ("Trailer", "https://youtu.be/abc"), ("Website", "https://example.com/game")]
    with pytest.raises(DateError):
        parse_links("javascript:alert(1)")
    assert steam_appid("https://store.steampowered.com/app/892970/") == 892970


def test_timeline_png_renders_all_kinds_of_dates():
    rows = [TimelineRow("Hollowfront", dates("9 Jan 2027", "18.03.2027", "Q3 2027"), 2),
            TimelineRow("A very long game name that does not fit", dates(release="2029"), 0),
            TimelineRow("Mythic Tavern", dates("TBA"), 0),
            TimelineRow("Old", dates(release="1 Nov 2026"), 1)]
    assert render_wishlist_png(rows, TODAY).startswith(b"\x89PNG")
    assert render_wishlist_png([], TODAY).startswith(b"\x89PNG")
    assert render_wishlist_png(rows * 5, TODAY).startswith(b"\x89PNG")  # more rows than fit


async def test_forms_fit_discord_limits():
    assert len(MainModal(MagicMock(), MainValues(game="X", release="2027")).children) == 5
    modal = DetailsModal(MagicMock(), 1, "A game with a really long name, longer than a title", DetailValues())
    assert len(modal.children) == 2 and len(modal.title) <= 45


# ---------------------------------------------------------------- on the real bot
def interaction(user_id=10, admin=False):
    i = MagicMock()
    i.guild_id = 1
    i.user.id = user_id
    i.user.guild_permissions = discord.Permissions(manage_guild=admin)
    i.response.send_message = AsyncMock()
    i.response.edit_message = AsyncMock()
    i.response.send_modal = AsyncMock()
    i.response.defer = AsyncMock()
    i.followup.send = AsyncMock()
    return i


@pytest.fixture
def wl(bot, monkeypatch):  # noqa: F811
    cog = bot.get_cog("Wishlist")
    monkeypatch.setattr(cog, "today", lambda: TODAY)

    async def resolve(name, *a, **k):
        steam = "https://store.steampowered.com/app/123/" if name == "Subnautica 2" else None
        game = Game(game_key=name.lower().replace(" ", ""), display_name=name, icon_url=None, store_url=steam,
                    banner_url=None, icon_locked=False, looked_up_at=0)
        await bot.db.save_game(game)  # like the real resolver
        return game
    bot.resolver = MagicMock(resolve=AsyncMock(side_effect=resolve))
    bot.http_session = MagicMock()
    return cog


async def add(wl, game, early="", release="", dlc="", user=10, platforms="", links="", note=""):
    """Like a member: the main form (game, dates, platforms), then optionally links and a note."""
    i = interaction(user)
    await wl.save_main(i, MainValues(game, early, release, dlc, platforms), None)
    w = await wl.bot.db.find_wish(1, game.lower().replace(" ", ""))
    if w and (links or note):
        await wl.save_details(interaction(user), w.id, DetailValues(links, note))
    return i, (await wl.bot.db.get_wish(w.id) if w else None)


async def test_main_form_then_optional_details(bot, wl):  # noqa: F811
    i = interaction()
    await wl.save_main(i, MainValues("Hollowfront", "Feb 2027", "Q3 2027", "Season 1: 2028", "PC"), None)
    text = i.followup.send.await_args.args[0]
    card = str(i.followup.send.await_args.kwargs["view"].to_components())
    assert "Added **Hollowfront**" in text and "Step" not in text
    assert "wi:details:" in card and "wi:buy:" in card
    w = (await bot.db.guild_wishes(1))[0]
    assert [m.kind for m in w.milestones] == ["early_access", "release", "dlc"] and w.platforms == ["PC"]
    d = interaction()
    await wl.handle_button(d, "details", w.id)
    assert "Links & note" in d.response.send_modal.await_args.args[0].title
    await wl.save_details(interaction(), w.id, DetailValues("Trailer: https://youtu.be/x", "Deluxe = 3 days early"))
    w = await bot.db.get_wish(w.id)
    assert w.links == [("Trailer", "https://youtu.be/x")] and w.note == "Deluxe = 3 days early"
    # Editing game & dates keeps links and note; the old "dates" button opens the same form.
    await wl.save_main(interaction(), MainValues("Hollowfront", release="Q4 2027", platforms="PC, PS5"), w.id)
    w = await bot.db.get_wish(w.id)
    assert w.platforms == ["PC", "PS5"] and w.links and w.note and [m.text for m in w.milestones] == ["Q4 2027"]
    old_card = interaction()
    await wl.handle_button(old_card, "dates", w.id)
    assert old_card.response.send_modal.await_args.args[0].title == "Edit game & dates"


async def test_add_game_fills_release_date_and_link_from_steam(bot, wl, monkeypatch):  # noqa: F811
    lookup = AsyncMock(return_value=SteamRelease(True, "Q2 2027", ["PC"]))
    monkeypatch.setattr(sys.modules[type(wl).__module__], "lookup_steam_release", lookup)
    i, w = await add(wl, "Subnautica 2", early="Feb 2027")
    assert [(m.kind, m.text, m.source) for m in w.milestones] == [("early_access", "Feb 2027", "typed"),
                                                                 ("release", "Q2 2027", "steam")]
    assert w.links == [("Steam", "https://store.steampowered.com/app/123/")] and w.platforms == ["PC"]
    assert "from Steam" in i.followup.send.await_args.args[0]
    # The edit form doesn't contain Steam's date, so editing never turns it into a typed one.
    assert MainValues.of(w).release == ""
    # Links & note without the Steam link: it stays anyway.
    await wl.save_details(interaction(), w.id, DetailValues("https://example.com", ""))
    w = await bot.db.get_wish(w.id)
    assert [name for name, _ in w.links] == ["Steam", "example.com"]

    # Adding the same game again is refused.
    i2 = interaction(20)
    await wl.save_main(i2, MainValues(game="Subnautica 2"), None)
    assert "already on the release calendar" in i2.followup.send.await_args.args[0]


async def test_typed_release_wins_over_steam(bot, wl, monkeypatch):  # noqa: F811
    lookup = AsyncMock(return_value=SteamRelease(True, "Q2 2027", []))
    monkeypatch.setattr(sys.modules[type(wl).__module__], "lookup_steam_release", lookup)
    _, w = await add(wl, "Subnautica 2", release="9 Jan 2027", platforms="PC")
    assert [(m.text, m.source) for m in w.milestones] == [("9 Jan 2027", "typed")]
    lookup.assert_not_awaited()


async def test_bad_input_offers_fix_it(bot, wl):  # noqa: F811
    i = interaction()
    await wl.save_main(i, MainValues("Hollowfront", release="someday"), None)
    assert "Fix it" in i.response.send_message.await_args.args[0]
    assert await bot.db.guild_wishes(1) == []
    _, w = await add(wl, "Hollowfront")
    bad_link = interaction()
    await wl.save_details(bad_link, w.id, DetailValues("not a link", ""))
    assert "Fix it" in bad_link.response.send_message.await_args.args[0]


async def test_buy_interest_and_wishlist_message(bot, wl):  # noqa: F811
    _, w = await add(wl, "Hollowfront", "Open beta: 9 Jan 2027", "Q3 2027", platforms="PC, PS5",
                     links="https://youtu.be/x")
    # Two parts: "I'll buy it" asks which.
    i = interaction(20)
    await wl.handle_button(i, "buy", w.id)
    assert "Which part" in i.response.send_message.await_args.args[0]
    await wl.set_interest(interaction(20), w.id, "buy", "Open beta")
    await wl.set_interest(interaction(30), w.id, "interested", None)
    view, png = await wl.wishlist(1)
    text = str(view.to_components())
    assert "Hollowfront" in text and "<@20> (Open beta)" in text and "⭐ <@30>" in text
    assert "attachment://wishlist.png" in text and png.startswith(b"\x89PNG")
    # Not for me
    await wl.set_interest(interaction(30), w.id, None, None)
    assert [p.user_id for p in await bot.db.wish_interest(w.id)] == [20]
    # My wishlist
    i = interaction(20)
    await wl.show_mine(i)
    assert "will buy (Open beta)" in i.response.send_message.await_args.args[0]


async def test_everyone_can_edit_but_only_adder_and_admins_remove(bot, wl):  # noqa: F811
    _, w = await add(wl, "Hollowfront", release="2027", user=10)
    i = interaction(20)
    await wl.show_wish(i, w.id)
    card = str(i.response.send_message.await_args.kwargs["view"].to_components())
    assert "wi:edit" in card and "wi:details" in card and "wi:remove" not in card
    await wl.handle_button(i, "edit", w.id)
    i.response.send_modal.assert_awaited_once()
    # Another member changes the date; the card says who changed it last.
    await wl.save_main(interaction(20), MainValues("Hollowfront", release="Q3 2027"), w.id)
    w = await bot.db.get_wish(w.id)
    assert w.milestones[0].text == "Q3 2027" and w.edited_by == 20
    i = interaction(20)
    await wl.show_wish(i, w.id)
    assert "last edited by" in str(i.response.send_message.await_args.kwargs["view"].to_components())
    await wl.handle_button(i, "remove", w.id)
    assert "Only whoever added" in i.response.send_message.await_args.args[0]
    admin = interaction(30, admin=True)
    await wl.show_wish(admin, w.id)
    assert "wi:remove" in str(admin.response.send_message.await_args.kwargs["view"].to_components())
    await wl.remove_wish(admin, w.id)
    assert await bot.db.guild_wishes(1) == []


async def test_old_wishlist_table_gets_edited_by_column(tmp_path):
    import aiosqlite
    from redbot.db import Database
    path = str(tmp_path / "old.sqlite3")
    async with aiosqlite.connect(path) as conn:
        await conn.execute("CREATE TABLE wishlist (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, "
                           "game_key TEXT NOT NULL, game_name TEXT NOT NULL, milestones TEXT NOT NULL DEFAULT '[]', "
                           "platforms TEXT NOT NULL DEFAULT '[]', links TEXT NOT NULL DEFAULT '[]', note TEXT, "
                           "added_by INTEGER NOT NULL, created_at REAL NOT NULL, steam_checked_at REAL, "
                           "UNIQUE (guild_id, game_key))")
        await conn.execute("INSERT INTO wishlist (guild_id, game_key, game_name, added_by, created_at) "
                           "VALUES (1, 'x', 'X', 10, 0)")
        await conn.commit()
    db = Database(path)
    await db.connect()
    assert (await db.guild_wishes(1))[0].edited_by is None
    await db.close()


async def test_released_games_leave_after_30_days(bot, wl):  # noqa: F811
    old = await bot.db.add_wish(1, "old", "Old", dates(release="1 Oct 2026"), [], [], None, 10)
    recent = await bot.db.add_wish(1, "new", "New", dates(release="1 Dec 2026"), [], [], None, 10)
    tba = await bot.db.add_wish(1, "tba", "TBA", dates(release="TBA"), [], [], None, 10)
    await wl._tidy()
    assert {w.id for w in await bot.db.guild_wishes(1)} == {recent.id, tba.id}
    assert old.id not in {w.id for w in await bot.db.guild_wishes(1)}


async def test_steam_dates_are_refreshed(bot, wl, monkeypatch):  # noqa: F811
    await bot.db.save_game(Game(game_key="sub", display_name="Sub", icon_url=None,
                                store_url="https://store.steampowered.com/app/123/", banner_url=None, icon_locked=False, looked_up_at=0))
    w = await bot.db.add_wish(1, "sub", "Sub", [Milestone("release", None, "2027-04-01", "2027-06-30", "quarter",
                                                          "steam")], [], [], None, 10)
    lookup = AsyncMock(return_value=SteamRelease(True, "Mar 5, 2027", []))
    monkeypatch.setattr(sys.modules[type(wl).__module__], "lookup_steam_release", lookup)
    await wl._refresh_steam()
    assert (await bot.db.get_wish(w.id)).milestones[0].text == "5 Mar 2027"
    await wl._refresh_steam()  # checked less than a day ago: no new lookup
    assert lookup.await_count == 1


async def test_sync_posts_then_edits_in_place(bot, wl, monkeypatch):  # noqa: F811
    await bot.db.set_setting(1, "wishlist_channel_id", 55)
    channel = MagicMock()
    posted = MagicMock(id=777)
    posted.edit = AsyncMock()
    channel.send = AsyncMock(return_value=posted)
    edit = AsyncMock()
    channel.get_partial_message.return_value.edit = edit
    monkeypatch.setattr(sys.modules[type(wl).__module__], "get_text_channel", AsyncMock(return_value=channel))
    assert await wl.sync(1)
    sent = channel.send.await_args.kwargs
    assert sent["allowed_mentions"].users is False and sent["file"].filename == "wishlist.png"
    await wl.sync(1)
    assert edit.await_count == 0
    await bot.db.add_wish(1, "x", "X", dates(release="2027"), [], [], None, 10)
    await wl.sync(1)
    assert channel.send.await_count == 1 and edit.await_count == 1


async def test_wishlist_loop_runs_without_errors(bot, wl, monkeypatch, caplog):  # noqa: F811
    await bot.db.set_setting(1, "wishlist_channel_id", 55)
    monkeypatch.setattr(sys.modules[type(wl).__module__], "get_text_channel", AsyncMock(return_value=None))
    await wl.loop.coro(wl)
    assert "Wishlist loop failed" not in caplog.text
