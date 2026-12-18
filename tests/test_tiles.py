"""Design B (Dominik): same-size pictures on every card, short player lines, "All players" button."""

import io
import time
from unittest.mock import AsyncMock, MagicMock

from PIL import Image

from redbot.banner_image import HEIGHT, WIDTH, Banners, banner_name, compose, file_name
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


def test_file_name_changes_exactly_when_the_picture_does():
    """Dominik: after 0.20.1 cards kept the name banner, because the file name (= what the board compares) didn't
    change when the art finally loaded."""
    art = compose(png(460, 215), "WoW")
    assert file_name(art) == file_name(compose(png(460, 215), "WoW"))
    assert file_name(art) != file_name(compose(None, "WoW"))
    assert banner_name("https://a/1.jpg", "WoW") != banner_name("https://a/2.jpg", "WoW")


async def test_unreadable_art_is_retried_later():
    b = Banners(None)
    b._download = AsyncMock(return_value=b"<html>not a picture</html>")
    name, picture = await b.get("https://a/1.jpg", "WoW")
    assert picture == compose(None, "WoW") and b._failed


async def test_banners_are_cached():
    b = Banners(None)
    b._download = AsyncMock(return_value=png(460, 215))
    first = await b.get("https://a/1.jpg", "WoW")
    second = await b.get("https://a/1.jpg", "WoW")
    assert first == second and b._download.await_count == 1


def s(uid, source="auto", lfg=False, note=None, started=None):
    return Session(1, uid, "wow", "WoW", note, lfg, source, started or time.time() - uid, None
                   if source == "auto" else time.time() + 86400)


def test_card_shows_every_name():
    """Dominik: every name on the card, not only 5 (only a safety limit for Discord's 4000 characters)."""
    live = [s(i) for i in range(1, 8)]
    recent = [RecentPlay(100 + i, "wow", "WoW", time.time() - 3600 * i) for i in range(1, 10)]
    text = player_text(live + [s(50, "manual")], recent)
    now_line, recent_line = [line for line in text.split("\n") if "**" in line]
    assert now_line.count("<@") == 7 and "more" not in now_line
    assert recent_line.count("<@") == 10 and "more" not in recent_line
    assert "<t:" not in text  # times are in "All players"
    card = str(render_card(Game("wow", "WoW", None, None, False, None), live + [s(50, "manual")], recent,
                           banner="banner-x.png").to_components())
    assert "attachment://banner-x.png" in card and "All players (17)" in card
    huge = player_text([s(10**17 + i) for i in range(200)])
    assert len(huge) < 2000 and huge.endswith("more")


def test_old_lfg_entries_show_no_lfg_lines():
    text = player_text([s(i, lfg=True, note=f"note {i}") for i in range(1, 5)])
    assert "looking for players" not in text and "note 1" not in text and text.count("<@") == 4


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


async def test_artwork_is_downloaded_completely_even_when_it_arrives_in_pieces():
    """v0.20.0 read only the first piece of each picture, so every card showed the name banner (Dominik)."""
    import asyncio

    import aiohttp
    from aiohttp import web

    out = io.BytesIO()
    Image.effect_noise((460, 215), 50).convert("RGB").save(out, format="PNG")
    data = out.getvalue()

    async def slow(request):
        resp = web.StreamResponse()
        await resp.prepare(request)
        for i in range(0, len(data), 4096):
            await resp.write(data[i:i + 4096])
            await asyncio.sleep(0)
        return resp

    async def missing(request):
        return web.Response(status=404)

    app = web.Application()
    app.router.add_get("/art.png", slow)
    app.router.add_get("/gone.png", missing)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        async with aiohttp.ClientSession() as session:
            banners = Banners(session)
            assert await banners._download(f"http://127.0.0.1:{port}/art.png") == data
            name, picture = await banners.get(f"http://127.0.0.1:{port}/art.png", "Deep Rock Galactic")
            assert name == file_name(picture) and picture != compose(None, "Deep Rock Galactic")
            # Art that doesn't load: name banner for now (another file name, so the card is redrawn once the art
            # loads), retried later.
            name, picture = await banners.get(f"http://127.0.0.1:{port}/gone.png", "Valheim")
            assert picture == compose(None, "Valheim") and name == file_name(picture)
            assert banners._failed
    finally:
        await runner.cleanup()


def test_admin_picture_wins_over_the_automatic_art():
    """Dominik: /redbot board game-icon didn't change the card picture (the wide art always won)."""
    from redbot.board import card_picture

    auto = Game("wow", "WoW", "https://discord/icon.png", None, False, None, banner_url="https://steam/header.jpg")
    assert card_picture(auto) == "https://steam/header.jpg"
    admin = Game("wow", "WoW", "https://example.com/wow.png", None, True, None, banner_url="https://steam/header.jpg")
    assert card_picture(admin) == "https://example.com/wow.png"
    assert "https://example.com/wow.png" in str(render_card(admin, [s(1)]).to_components())  # without Attach Files


def test_add_a_game_wording():
    from redbot.cards import render_footer

    text = str(render_footer().to_components())
    assert "Playing something else?" in text and "you just need to start the game for them to appear" in text
    assert "Alternatively you can manually add one to the board by clicking below." in text


def test_games_without_art_get_the_animated_confused_gif():
    """Dominik: a game without any art shows the confused Travolta GIF, still moving and as wide as the other cards."""
    from redbot.banner_image import STRIP_HEIGHT, strip, with_badge
    gif = compose(None, "Some Indie Game")
    img = Image.open(io.BytesIO(gif))
    assert img.format == "GIF" and img.n_frames > 10 and img.size == (WIDTH, HEIGHT)
    assert len(gif) < 3 * 1024 * 1024  # far below Discord's upload limit
    assert file_name(gif).endswith(".gif") and file_name(png(10, 10)).endswith(".png")
    assert compose(b"not a picture", "Broken") == gif and compose(None, "Another game") == gif
    for changed, height in ((strip(gif, "-50%"), STRIP_HEIGHT), (with_badge(gif, "-50% on Steam"), HEIGHT)):
        img = Image.open(io.BytesIO(changed))  # a sale badge or the Blackboard strip keeps it animated
        assert img.format == "GIF" and img.n_frames > 10 and img.size == (WIDTH, height)
        assert len(changed) < 3 * 1024 * 1024


def test_name_banner_if_the_gif_file_is_missing(monkeypatch, tmp_path):
    from redbot import banner_image
    monkeypatch.setattr(banner_image, "NO_ART_GIF", tmp_path / "gone.gif")
    banner_image._no_art_gif.cache_clear()
    try:
        picture = compose(None, "Valheim")
        assert picture.startswith(b"\x89PNG") and size(picture) == (WIDTH, HEIGHT)
    finally:
        banner_image._no_art_gif.cache_clear()
