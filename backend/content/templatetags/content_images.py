"""Cover pictures for news: an uploaded image, or the file from the old site."""
import re
from functools import lru_cache
from pathlib import Path

from django import template
from django.conf import settings
from PIL import Image as PillowImage

register = template.Library()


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


def _describe(url, thumbnail, size):
    width, height = size
    # The same boundary as in the original news pages: broad photographs run
    # above the text, logos and portraits stand beside it.
    return {"url": url, "thumbnail": thumbnail, "width": width, "height": height, "wide": width >= 1000 and width >= 1.9 * height}


@register.simple_tag
def article_cover(article, rendition):
    if not article.show_cover:
        return None
    if article.cover_image:
        image = article.cover_image.get_rendition(rendition)
        original = article.cover_image
        return _describe(image.url, image.url, (image.width, image.height)) | {
            "wide": original.width >= 1000 and original.width >= 1.9 * original.height}
    path = _asset(article.cover_asset)
    if path is None:
        return None
    thumbnail = article.cover_asset
    small = path.with_name(path.stem + "-thumb" + path.suffix)
    if small.is_file():
        thumbnail = str(Path(article.cover_asset).with_name(small.name))
    return _describe("/" + article.cover_asset, "/" + thumbnail, _asset_size(str(path), path.stat().st_mtime_ns))
