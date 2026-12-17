"""Design B (Dominik): same-size pictures on every card, short player lines, "All players" button."""

import io
import time
from unittest.mock import AsyncMock, MagicMock

from PIL import Image

from redbot.banner_image import HEIGHT, WIDTH, Banners, banner_name, compose
from redbot.cards import all_players_text, player_text, render_card
from redbot.db import Game, RecentPlay, Session


def png(w, h, colour=(200, 40, 40)):
    out = io.BytesIO()
    Image.new("RGB", (w, h), colour).save(out, format="PNG")
    return out.getvalue()


def size(data):
    return Image.open(io.BytesIO(data)).size


def test_every_banner_has_the_same_size():
    assert size(compose(png(460, 215), "Steam header")) == (WIDTH, HEIGHT)   # wide: cropped
    assert size(compose(png(600, 800), "Discord cover")) == (WIDTH, HEIGHT)  # tall: centred on a blur
    assert size(compose(png(256, 256), "Icon")) == (WIDTH, HEIGHT)
    assert size(compose(None, "A game with a very long name that has no artwork at all, really")) == (WIDTH, HEIGHT)
    assert size(compose(b"not a picture", "Broken")) == (WIDTH, HEIGHT)


def test_banner_name_changes_with_the_picture():
    assert banner_name("https://a/1.jpg", "WoW") != banner_name("https://a/2.jpg", "WoW")
    assert banner_name("https://a/1.jpg", "WoW") == banner_name("https://a/1.jpg", "WoW")


async def test_banners_are_cached():
    b = Banners(None)
    b._download = AsyncMock(return_value=png(460, 215))
    first = await b.get("https://a/1.jpg", "WoW")
    second = await b.get("https://a/1.jpg", "WoW")
    assert first == second and b._download.await_count == 1


def s(uid, source="auto", lfg=False, note=None, started=None):
    return Session(1, uid, "wow", "WoW", note, lfg, source, started or time.time() - uid, None
                   if source == "auto" else time.time() + 86400)


def test_card_shows_at_most_five_names_per_line():
    live = [s(i) for i in range(1, 8)]
    recent = [RecentPlay(100 + i, "wow", "WoW", time.time() - 3600 * i) for i in range(1, 10)]
    text = player_text(live + [s(50, "manual")], recent)
    now_line, recent_line = [line for line in text.split("\n") if "**" in line]
    assert now_line.count("<@") == 5 and now_line.endswith("+2 more")
    assert recent_line.count("<@") == 5 and recent_line.endswith("+5 more")
    assert "<t:" not in text  # times are in "All players"
    card = str(render_card(Game("wow", "WoW", None, None, False, None), live + [s(50, "manual")], recent,
                           banner="banner-x.png").to_components())
    assert "attachment://banner-x.png" in card and "All players (17)" in card


def test_lfg_lines_are_capped():
    text = player_text([s(i, lfg=True, note=f"note {i}") for i in range(1, 5)])
    assert text.count("looking for players**") == 2 and "+2 more looking for players" in text


def test_all_players_lists_everyone_with_times():
    t = time.time()
    text = all_players_text("WoW", [s(1, started=t - 600), s(2, "manual")], [RecentPlay(3, "wow", "WoW", t - 7200)])
    assert "3 players" in text and "<@1> since" in text and "<@2> 📌 added manually" in text
    assert f"<@3> <t:{int(t - 7200)}:R>" in text


async def test_all_players_button_replies_privately(tmp_path):
    from redbot.cogs.playing import Playing
    from redbot.db import Database

    db = Database(str(tmp_path / "t.sqlite3"))
    await db.connect()
    await db.save_game(Game("wow", "WoW", None, None, False, time.time()))
    await db.upsert_session(s(10))
    bot = MagicMock()
    bot.db = db
    i = MagicMock()
    i.guild_id = 1
    i.user.id = 99
    i.response.send_message = AsyncMock()
    await Playing(bot).handle_board_button(i, "all", "wow")
    args, kwargs = i.response.send_message.await_args
    assert "<@10>" in args[0] and kwargs["ephemeral"]
    await db.close()
