"""Checks a message the way Discord would before accepting it (shared by the board, recap and /stats checks)."""

from __future__ import annotations

import io

import discord
from PIL import Image

# Discord's limits for one message with Components V2 (https://discord.com/developers/docs/components/reference).
MAX_COMPONENTS = 40
MAX_TEXT = 4000
MAX_BUTTON_LABEL = 80
MAX_CUSTOM_ID = 100
MAX_ROW_ITEMS = 5
MAX_SELECT_OPTIONS = 25
MAX_OPTION_TEXT = 100
MAX_GALLERY_ITEMS = 10
ACTION_ROW, BUTTON, STRING_SELECT, TEXT_DISPLAY, THUMBNAIL, MEDIA_GALLERY = 1, 2, 3, 10, 11, 12


def walk(components: list[dict]):
    for c in components:
        yield c
        yield from walk(c.get("components", []))
        if "accessory" in c:
            yield from walk([c["accessory"]])


def discord_problems(view: discord.ui.LayoutView, files: list[discord.File]) -> list[str]:
    """Everything Discord would reject in this message (or show broken). Empty list = fine."""
    problems = []
    components = view.to_components()
    every = list(walk(components))
    if len(every) > MAX_COMPONENTS:
        problems.append(f"{len(every)} components (Discord allows {MAX_COMPONENTS})")
    text = sum(len(c.get("content", "")) for c in every if c["type"] == TEXT_DISPLAY)
    if text > MAX_TEXT:
        problems.append(f"{text} characters of text (Discord allows {MAX_TEXT})")
    ids = [c["custom_id"] for c in every if "custom_id" in c]
    if len(ids) != len(set(ids)):
        problems.append(f"duplicate custom_id in {ids}")
    attached = {f.filename for f in files}
    for c in every:
        if "custom_id" in c and len(c["custom_id"]) > MAX_CUSTOM_ID:
            problems.append(f"custom_id longer than {MAX_CUSTOM_ID}: {c['custom_id']}")
        if c["type"] == BUTTON and len(c.get("label") or "") > MAX_BUTTON_LABEL:
            problems.append(f"button label too long: {c['label']}")
        if c["type"] == ACTION_ROW and len(c["components"]) > MAX_ROW_ITEMS:
            problems.append(f"action row with {len(c['components'])} items")
        if c["type"] == STRING_SELECT:
            options = c.get("options", [])
            if not 1 <= len(options) <= MAX_SELECT_OPTIONS:
                problems.append(f"select menu with {len(options)} options")
            for o in options:
                if len(o["label"]) > MAX_OPTION_TEXT or len(o["value"]) > MAX_OPTION_TEXT:
                    problems.append(f"select option too long: {o}")
        if c["type"] == MEDIA_GALLERY and not 1 <= len(c["items"]) <= MAX_GALLERY_ITEMS:
            problems.append(f"media gallery with {len(c['items'])} items")
        urls = [i["media"]["url"] for i in c.get("items", [])] + ([c["media"]["url"]] if c["type"] == THUMBNAIL else [])
        for url in urls:
            if url.startswith("attachment://") and url[len("attachment://"):] not in attached:
                problems.append(f"{url} is shown but not attached (Discord shows an empty box)")
            if not url.startswith(("attachment://", "https://")):
                problems.append(f"picture link Discord can't load: {url}")
    return problems


def picture_problems(png: bytes, width: int, heights: tuple[int, ...]) -> list[str]:
    """A picture the bot attaches: a real PNG of the expected size, small enough for Discord (10 MB)."""
    try:
        img = Image.open(io.BytesIO(png))
        img.load()
    except Exception as exc:
        return [f"not a picture: {exc}"]
    problems = []
    if img.format != "PNG":
        problems.append(f"{img.format}, not PNG")
    if img.width != width or img.height not in heights:
        problems.append(f"size {img.size}, expected {width} x {heights}")
    if len(png) > 10 * 1024 * 1024:
        problems.append(f"{len(png) / 1e6:.1f} MB (Discord allows 10 MB)")
    return problems
