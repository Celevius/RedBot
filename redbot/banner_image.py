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


def banner_name(source: str | None, title: str) -> str:
    """Attachment file name. It changes with the picture, so a card whose art changed is edited."""
    digest = hashlib.sha1(f"{VERSION}|{source or ''}|{title}".encode()).hexdigest()[:12]
    return f"banner-{digest}.png"


class Banners:
    """Downloads and draws banners, keeping the last few in memory."""

    def __init__(self, session: aiohttp.ClientSession | None):
        self.session = session
        self._cache: OrderedDict[str, bytes] = OrderedDict()

    async def get(self, source: str | None, title: str) -> tuple[str, bytes]:
        name = banner_name(source, title)
        png = self._cache.get(name)
        if png is None:
            png = compose(await self._download(source), title)
            self._cache[name] = png
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        else:
            self._cache.move_to_end(name)
        return name, png

    async def _download(self, url: str | None) -> bytes | None:
        if not url or self.session is None:
            return None
        try:
            async with self.session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    return None
                data = await resp.content.read(MAX_DOWNLOAD + 1)
                return data if len(data) <= MAX_DOWNLOAD else None
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            log.info("Could not download artwork %s: %s", url, exc)
            return None
