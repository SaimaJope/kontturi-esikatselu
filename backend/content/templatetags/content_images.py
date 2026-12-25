"""Cover pictures for news: an uploaded image, or the file from the old site."""
import re
from functools import lru_cache
from math import ceil, inf
from pathlib import Path

from django import template
from django.conf import settings
from PIL import Image as PillowImage

from content.pictures import original_picture, uploaded_picture

register = template.Library()
register.simple_tag(uploaded_picture)


@lru_cache(maxsize=256)
def _asset_size(path, _modified):
    if path.endswith(".svg"):
        head = Path(path).read_text(encoding="utf-8")[:4000]
        box = re.search(r'viewBox="[\d.-]+[ ,]+[\d.-]+[ ,]+([\d.]+)[ ,]+([\d.]+)"', head)
        return (round(float(box[1])), round(float(box[2]))) if box else (480, 320)
    with PillowImage.open(path) as image:
        return image.size


def _asset(relative):
    root = (Path(settings.SITE_SOURCE_ROOT) / "assets").resolve()
    path = (root.parent / relative).resolve()
    return path if relative and path.is_relative_to(root) and path.is_file() else None


def _px(value):
    return f"{ceil(value - 0.05)}px"


def _on_phone(limit, width):
    """The picture fills the column until its own greatest width comes first."""
    if width + 40 >= limit:
        return f"(max-width: {limit}px) calc(100vw - 40px)"
    rule = f"(max-width: {limit}px) {_px(width)}"
    return f"(max-width: {ceil(width) + 40}px) calc(100vw - 40px), {rule}" if width > 320 else rule


# The browser chooses the file by the drawn width, which news.css limits by the
# height as well. tools/kuvat.py calculates the same for the static pages.
def article_sizes(shape, own_width, wide):
    if wide:
        return f"{_on_phone(860, 360 * shape)}, {_px(min(900, 360 * shape))}"
    return f"{_on_phone(860, min(own_width, 420 * shape))}, (max-width: 1050px) 28vw, {_px(min(own_width, 360, 520 * shape))}"


def list_sizes(shape):
    return f"{_on_phone(700, 210 * shape)}, (max-width: 1050px) {_px(min(144, 120 * shape))}, {_px(min(192, 144 * shape))}"


@register.simple_tag
def article_cover(article, place):
    """The cover for the news "list" or the "article" itself."""
    if not article.show_cover:
        return None
    if article.cover_image:
        cover = uploaded_picture(article.cover_image)
    else:
        path = _asset(article.cover_asset)
        if path is None:
            return None
        small = path.with_name(path.stem + "-thumb" + path.suffix)
        name = small.name if place == "list" and small.is_file() else path.name
        width, height = _asset_size(str(path), path.stat().st_mtime_ns)
        cover = {"src": "/" + str(Path(article.cover_asset).with_name(name)), "width": width, "height": height} | original_picture(article.cover_asset)
    # The same boundary as in the original news pages: broad photographs run
    # above the text, logos and portraits stand beside it.
    wide = cover["width"] >= 1000 and cover["width"] >= 1.9 * cover["height"]
    shape = cover["width"] / cover["height"]
    # The page draws a small picture in its own size, and learns the size from here.
    own_width = cover["width"] if article.cover_image or cover["width"] <= 300 else inf
    sizes = list_sizes(shape) if place == "list" else article_sizes(shape, own_width, wide)
    return cover | {"wide": wide, "sizes": sizes}
