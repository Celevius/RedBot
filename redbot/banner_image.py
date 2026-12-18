"""Same-size game pictures for the board cards (Dominik: tiles had different widths).

Discord sizes a card's picture by its shape: Steam's wide header art made wide cards, Discord's square cover art
made narrow ones. So the bot redraws every game's artwork onto one fixed canvas and attaches it to the card:

- wide art (Steam headers) is cropped to fill the canvas,
- tall or square art (Discord covers, icons) sits in the middle on a blurred, darkened copy of itself,
- a game without any art gets a dark banner with its name.

Pictures are cached in memory, keyed by their source, so a card only downloads its art once.
"""

from __future__ import annotations

import hashlib
import io
import logging
import time
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path

import aiohttp
from PIL import Image, ImageDraw, ImageFilter, ImageFont

log = logging.getLogger(__name__)

WIDTH, HEIGHT = 1200, 480          # 2.5 : 1, Steam's header art (2.14 : 1) loses only a thin strip when cropped
CROP_ABOVE = 1.8                   # art at least this wide is cropped to fill; narrower art is centred on a blur
MAX_DOWNLOAD = 8 * 1024 * 1024
CACHE_SIZE = 60
RETRY_AFTER = 30 * 60             # a picture that didn't download is tried again after this
VERSION = "1"                      # bump to redraw every banner after changing the drawing
FONT_DIR = Path(__file__).parent / "assets" / "fonts"
BG = (43, 45, 49)


@lru_cache(maxsize=None)
def _font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONT_DIR / "Inter-Bold.otf"), size)


def compose(art: bytes | None, title: str) -> bytes:
    """The banner as PNG bytes. Falls back to the name-only banner if the art can't be read."""
    canvas = None
    if art:
        try:
            canvas = _from_art(Image.open(io.BytesIO(art)).convert("RGB"))
        except Exception:  # broken or unsupported file: the name banner below is fine
            log.info("Could not read the artwork for %s", title)
    if canvas is None:
        canvas = _name_banner(title)
    out = io.BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue()


def _cover(img: Image.Image, w: int, h: int) -> Image.Image:
    scale = max(w / img.width, h / img.height)
    resized = img.resize((max(w, round(img.width * scale)), max(h, round(img.height * scale))), Image.LANCZOS)
    left, top = (resized.width - w) // 2, (resized.height - h) // 2
    return resized.crop((left, top, left + w, top + h))


def _from_art(img: Image.Image) -> Image.Image:
    if img.width / img.height >= CROP_ABOVE:
        return _cover(img, WIDTH, HEIGHT)
    # Blurred background at quarter size (cheap), then the whole picture in the middle.
    small = _cover(img, WIDTH // 4, HEIGHT // 4).filter(ImageFilter.GaussianBlur(6))
    canvas = small.resize((WIDTH, HEIGHT), Image.BILINEAR)
    canvas = Image.blend(canvas, Image.new("RGB", canvas.size, (0, 0, 0)), 0.45)
    scale = HEIGHT / img.height
    fg = img.resize((max(1, round(img.width * scale)), HEIGHT), Image.LANCZOS)
    canvas.paste(fg, ((WIDTH - fg.width) // 2, 0))
    return canvas


def _name_banner(title: str) -> Image.Image:
    canvas = Image.new("RGB", (WIDTH, HEIGHT), BG)
    draw = ImageDraw.Draw(canvas)
    hue = int(hashlib.md5(title.lower().encode()).hexdigest(), 16)
    accent = (80 + hue % 150, 80 + (hue >> 8) % 150, 80 + (hue >> 16) % 150)
    draw.rectangle((0, HEIGHT - 16, WIDTH, HEIGHT), fill=accent)
    size = 96
    while size > 36 and draw.textlength(title, font=_font(size)) > WIDTH - 120:
        size -= 6
    text = title
    while draw.textlength(text, font=_font(size)) > WIDTH - 120 and len(text) > 4:
        text = text[:-2].rstrip() + "…"
    draw.text((WIDTH // 2, HEIGHT // 2 - 8), text, font=_font(size), fill=(242, 243, 245), anchor="mm")
    return canvas


STRIP_HEIGHT = 300   # Blackboard notes: the board's picture cut to a flat 1200x300 strip (Dominik picked design B)
BADGE_RED = (237, 66, 69)


def _draw_badge(img: Image.Image, text: str, size: int) -> None:
    """A red label in the top right corner, e.g. "-50%" during a Steam sale."""
    draw = ImageDraw.Draw(img)
    font = _font(size)
    w = draw.textlength(text, font=font)
    pad = size * 0.45
    x1, y0 = img.width - 32, 28
    x0, y1 = x1 - w - 2 * pad, y0 + size * 1.5
    draw.rounded_rectangle((x0, y0, x1, y1), radius=int(size * 0.3), fill=BADGE_RED)
    draw.text(((x0 + x1) / 2, (y0 + y1) / 2), text, font=font, fill=(255, 255, 255), anchor="mm")


def _png(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def with_badge(banner: bytes, text: str) -> bytes:
    """A board banner with a sale label ("-50% on Steam", Dominik picked sale design 2)."""
    img = Image.open(io.BytesIO(banner)).convert("RGB")
    _draw_badge(img, text, 56)
    return _png(img)


def strip(banner: bytes, badge: str | None = None) -> bytes:
    """The middle of a board banner as a flat strip, so every Blackboard note is equally wide and stays short.
    badge: e.g. "-50%" during a Steam sale, drawn as a red label in the top right corner."""
    img = Image.open(io.BytesIO(banner)).convert("RGB")
    top = max(0, (img.height - STRIP_HEIGHT) // 2)
    img = img.crop((0, top, img.width, top + STRIP_HEIGHT))
    if badge:
        _draw_badge(img, badge, 52)
    return _png(img)


def file_name(png: bytes) -> str:
    """Attachment file name, from the picture's content: a card is edited exactly when its picture changed.
    (0.20.0/0.20.1 named it after the art's link, so a card stuck on the name banner was never redrawn.)"""
    return f"banner-{hashlib.sha1(png).hexdigest()[:12]}.png"


def readable(data: bytes) -> bool:
    try:
        Image.open(io.BytesIO(data)).load()
        return True
    except Exception:
        return False


def banner_name(source: str | None, title: str) -> str:
    """Cache key for a banner (which art, which title, which drawing version)."""
    digest = hashlib.sha1(f"{VERSION}|{source or ''}|{title}".encode()).hexdigest()[:12]
    return f"banner-{digest}.png"


class Banners:
    """Downloads and draws banners, keeping the last few in memory."""

    def __init__(self, session: aiohttp.ClientSession | None):
        self.session = session
        self._cache: OrderedDict[str, bytes] = OrderedDict()
        self._failed: dict[str, float] = {}  # source -> retry after

    async def get(self, source: str | None, title: str) -> tuple[str, bytes]:
        """(file name, PNG). The file name comes from the picture itself, so whenever the picture changes (new art,
        or the art finally loads after a name banner) the card is edited; an unchanged picture never causes an edit.
        If the art can't be loaded, the name banner is used for now and the download is tried again after
        RETRY_AFTER."""
        key = banner_name(source, title)
        png = self._cache.get(key)
        if png is not None:
            self._cache.move_to_end(key)
            return file_name(png), png
        if source and self._failed.get(source, 0) > time.time():
            png = self._remember(banner_name(None, title), lambda: compose(None, title))
            return file_name(png), png
        art = await self._download(source)
        if art is not None and not readable(art):
            log.warning("Artwork %s for %s isn't a picture the bot can read, using the name banner", source, title)
            art = None
        if source and art is None:
            self._failed[source] = time.time() + RETRY_AFTER
            png = self._remember(banner_name(None, title), lambda: compose(None, title))
            return file_name(png), png
        self._failed.pop(source or "", None)
        png = compose(art, title)
        return file_name(png), self._remember(key, lambda: png)

    def _remember(self, key: str, make) -> bytes:
        png = self._cache.get(key)
        if png is None:
            png = self._cache[key] = make()
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        return png

    async def _download(self, url: str | None) -> bytes | None:
        if not url or self.session is None:
            return None
        try:
            async with self.session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    log.warning("Artwork %s answered %s, using the name banner", url, resp.status)
                    return None
                # content.read(n) returns whatever has arrived so far (often the first few KB), so read to the end.
                data = bytearray()
                async for chunk in resp.content.iter_chunked(64 * 1024):
                    data += chunk
                    if len(data) > MAX_DOWNLOAD:
                        log.info("Artwork %s is too big, using the name banner", url)
                        return None
                return bytes(data)
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            log.warning("Could not download artwork %s: %s", url, exc)
            return None
