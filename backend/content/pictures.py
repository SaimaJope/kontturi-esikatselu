"""Light sizes and blurred placeholders for the pictures of the public pages.

The files of the original site have theirs ready in assets/koot, listed in
kuvat.json. The sizes of an uploaded picture are made when it is previewed or
published and kept as ordinary Wagtail renditions, the placeholder among them.
A visitor therefore never waits for them. Until they exist, the uploaded file
is shown as it is.
"""
import json
import logging
import re
import time
from base64 import b64encode
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import Lock
from urllib.parse import quote

from django.conf import settings
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import Q
from PIL import ExifTags, ImageCms, ImageFilter
from PIL import Image as PillowImage
from wagtail.images import get_image_model
from wagtail.images.models import Filter
from willow.image import WebPImageFile

logger = logging.getLogger(__name__)

MANIFEST = "assets/koot/kuvat.json"
WIDTHS = (320, 480, 720, 1080, 1440, 1800)
DEFAULT_WIDTH = 1080  # For the few browsers and robots that read only src.
PHOTO_QUALITY, GRAPHIC_QUALITY = 84, 90
SIZE = re.compile(r"width-\d+\|format-webp(?:-lossless|\|webpquality-\d+)")
PLACEHOLDER = "width-24|format-webp|webpquality-60"
LONGEST_PLACEHOLDER = 1500  # Characters in the page. A normal one has about 300.
# How a phone was held (EXIF orientation), and the turn that puts the photo upright.
Turn = PillowImage.Transpose
TURNS = {2: Turn.FLIP_LEFT_RIGHT, 3: Turn.ROTATE_180, 4: Turn.FLIP_TOP_BOTTOM, 5: Turn.TRANSPOSE, 6: Turn.ROTATE_270, 7: Turn.TRANSVERSE, 8: Turn.ROTATE_90}

# A phone photo takes about 100 MB for a moment, so they are made one by one.
_one_at_a_time = Lock()


@lru_cache(maxsize=2)
def _manifest(path, _modified):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def original_picture(relative):
    """Ready sizes of a file of the original site, or nothing."""
    path = Path(settings.SITE_SOURCE_ROOT) / MANIFEST
    try:
        entry = _manifest(str(path), path.stat().st_mtime_ns)[relative]
        stem = "/assets/koot/" + relative.removeprefix("assets/").rpartition(".")[0]
        return {"srcset": ", ".join(f"{stem}-{width}.webp {width}w" for width in entry["widths"]), "blur": entry["blur"]}
    except (OSError, ValueError, KeyError, TypeError):
        return {"srcset": "", "blur": ""}


@lru_cache(maxsize=512)
def _placeholder(_image, name):
    with default_storage.open(name, "rb") as file:
        content = file.read()
    data = "data:image/webp;base64," + b64encode(content).decode()
    if len(data) > LONGEST_PLACEHOLDER:
        return ""
    with PillowImage.open(BytesIO(content)) as tiny:
        return soft_placeholder(data, *tiny.size, tiny.has_transparency_data)


def soft_placeholder(data, width, height, clear):
    """Blur the tiny picture at its final size; merely stretched it would show as squares.

    The same wrapper as in tools/kuvat.py of the static site.
    """
    height = round(320 * height / width)
    # The blur would fade at the edges. An opaque picture gets its full cover back.
    edges = "<feColorMatrix values='1 0 0 0 0 0 1 0 0 0 0 0 1 0 0 0 0 0 99 0'/>"
    picture = f"<image width='320' height='{height}' preserveAspectRatio='none' filter='url(#s)' href='{data}'/>"
    if clear:
        # A cut-out melts away at the top and the sides, where its blur would end in a straight line.
        # At the bottom, where the body runs to the edge, it goes on as a mirror image.
        edges = ""
        picture = (f"<filter id='r'><feGaussianBlur stdDeviation='3'/></filter>"
                   f"<mask id='m' maskUnits='userSpaceOnUse' x='0' y='0' width='320' height='{height}'>"
                   f"<path d='M7 7H313V{height + 60}H7z' fill='#fff' filter='url(#r)'/></mask>"
                   f"<g mask='url(#m)'><g filter='url(#s)'><image id='i' width='320' height='{height}' preserveAspectRatio='none' href='{data}'/>"
                   f"<use href='#i' transform='matrix(1 0 0 -1 0 {2 * height})'/></g></g>")
    svg = (f"<svg xmlns='http://www.w3.org/2000/svg' width='320' height='{height}' viewBox='0 0 320 {height}'>"
           f"<filter id='s' x='0' y='0' width='1' height='1' color-interpolation-filters='sRGB'><feGaussianBlur stdDeviation='9'/>{edges}</filter>{picture}</svg>")
    return "data:image/svg+xml," + quote(svg, safe=":/=;,+")


def uploaded_picture(image):
    """What a page needs to show an uploaded picture. Never makes new files."""
    rows = list(image.renditions.all())
    placeholder = next((row for row in rows if row.filter_spec == PLACEHOLDER), None)
    # The placeholder is made last, so it proves that every size is there.
    sizes = sorted((row for row in rows if row is not placeholder and SIZE.fullmatch(row.filter_spec)), key=lambda row: row.width)
    if not placeholder or not sizes:
        return {"src": image.file.url, "width": image.width, "height": image.height, "srcset": "", "blur": ""}
    width, height = image.width, image.height
    if (width > height) != (sizes[-1].width > sizes[-1].height):
        width, height = height, width  # A phone held upright saves the photo sideways.
    try:
        blur = _placeholder(image.pk, placeholder.file.name)
    except Exception:  # Any answer of the object storage. The picture itself still works.
        logger.warning("The placeholder of uploaded picture %s could not be read.", image.pk, exc_info=True)
        blur = ""
    return {
        "src": next((row for row in reversed(sizes) if row.width <= DEFAULT_WIDTH), sizes[0]).url,
        "width": width, "height": height, "blur": blur,
        "srcset": ", ".join(f"{row.url} {row.width}w" for row in sizes),
    }


class Finished(Filter):
    """A Wagtail filter whose result has already been made."""
    def __init__(self, spec, data):
        super().__init__(spec)
        self.data = data

    def run(self, image, output, source=None):
        output.write(self.data)
        return WebPImageFile(output)


def _webp(picture, profile=None, **options):
    data = BytesIO()
    # Only the colour profile goes along: a phone writes the place into the rest.
    picture.save(data, "WEBP", icc_profile=profile, exif=b"", **options)
    return data.getvalue()


def _opened(source):
    """The picture as RGB or RGBA, and the colour profile it needs."""
    profile = source.info.get("icc_profile")
    if source.mode == "CMYK" and profile:
        return ImageCms.profileToProfile(source, ImageCms.ImageCmsProfile(BytesIO(profile)), ImageCms.createProfile("sRGB"), outputMode="RGB"), None
    if source.mode not in {"RGB", "RGBA", "P"} or not profile or profile[16:20] != b"RGB ":
        profile = None
    mode = "RGBA" if source.has_transparency_data else "RGB"
    source.load()
    picture = source if source.mode == mode else source.convert(mode)
    if picture.mode == "RGBA" and picture.getchannel("A").getextrema()[0] == 255:
        picture = picture.convert("RGB")
    return picture, profile


def _small_placeholder(picture, profile):
    width = min(24, picture.width)
    size = (width, max(1, int(picture.height * width / picture.width)))
    # Blurred before the last step: a browser would show sharp edges as squares.
    clear = picture.mode == "RGBA"
    tiny = (picture.convert("RGBa") if clear else picture).resize((4 * size[0], 4 * size[1]), PillowImage.Resampling.LANCZOS)
    tiny = tiny.filter(ImageFilter.GaussianBlur(1.6)).resize(size, PillowImage.Resampling.BOX)
    tiny = tiny.convert("RGBA") if clear else tiny
    if profile:
        try:
            tiny = ImageCms.profileToProfile(tiny, ImageCms.ImageCmsProfile(BytesIO(profile)), ImageCms.createProfile("sRGB"), outputMode=tiny.mode)
        except ImageCms.PyCMSError:
            pass
    return _webp(tiny, quality=60, alpha_quality=40)


def _make_sizes(image):
    with image.open_file() as file, PillowImage.open(file) as source:
        moving = source.format in {"PNG", "WEBP"} and getattr(source, "is_animated", False)
        if moving or source.mode.startswith(("I", "F")):
            return  # A smaller copy would stand still, or lose the greys of a scientific file.
        graphic = source.format == "PNG"
        turn = source.getexif().get(ExifTags.Base.Orientation, 1)
        sideways = turn in {5, 6, 7, 8}
        width, height = source.size[::-1] if sideways else source.size
        largest = min(width, WIDTHS[-1])
        # A JPEG can be opened at half of its size, which takes a quarter of the memory.
        share = 1.15 * largest / width
        source.draft(None, (max(1, int(source.width * share)), max(1, int(source.height * share))))
        picture, profile = _opened(source)

    done, lossless, smallest = {row.filter_spec for row in image.renditions.all()}, None, None
    for size in [step for step in WIDTHS if step <= 0.9 * largest] + [largest]:
        box = (size, max(1, int(height * size / width)))
        small = picture.resize(box[::-1] if sideways else box, PillowImage.Resampling.LANCZOS)
        if turn in TURNS:
            small = small.transpose(TURNS[turn])
        quality = GRAPHIC_QUALITY if graphic else PHOTO_QUALITY
        if lossless is None:
            # Logos and drawings stay exact when that costs next to nothing.
            smallest = small
            lossless = graphic and len(_webp(small, lossless=True)) <= 1.75 * len(_webp(small, quality=quality))
        spec = f"width-{size}|format-webp-lossless" if lossless else f"width-{size}|format-webp|webpquality-{quality}"
        if spec not in done:
            data = _webp(small, profile, lossless=True) if lossless else _webp(small, profile, quality=quality)
            image.create_rendition(Finished(spec, data))
    image.create_rendition(Finished(PLACEHOLDER, _small_placeholder(smallest, profile)))


def is_ready(image):
    return image.renditions.filter(filter_spec=PLACEHOLDER).exists()


def prepare(image):
    """Make the missing sizes of an uploaded picture. A failure never stops a publication."""
    try:
        if not is_ready(image):
            with _one_at_a_time:
                if not is_ready(image):
                    _make_sizes(image)
            getattr(image, "_prefetched_objects_cache", {}).pop("renditions", None)
        uploaded_picture(image)  # The placeholder is now in memory for the visitors.
        return True
    except Exception:
        logger.exception("The sizes of uploaded picture %s could not be made; the original file is shown.", image.pk)
        return False


def page_pictures(page):
    if hasattr(page, "cover_image"):
        return [page.cover_image] if page.cover_image else []
    return [row.image for row in page.images.select_related("image") if row.image]


def prepare_page(sender, instance, **_kwargs):
    transaction.on_commit(lambda: [prepare(image) for image in page_pictures(instance)])


def prepare_portrait(sender, instance, raw=False, **_kwargs):
    if instance.image_id and not raw:
        transaction.on_commit(lambda: prepare(instance.image))


def prepare_used(seconds):
    """Pictures uploaded before the sizes existed. Returns how many are left."""
    used = get_image_model().objects.filter(Q(person_portraits__isnull=False) | Q(legacy_replacements__page__live=True) | Q(article_covers__live=True))
    deadline, left = time.monotonic() + seconds, 0
    for image in used.distinct().prefetch_related("renditions"):
        if not ((time.monotonic() < deadline or is_ready(image)) and prepare(image)):
            left += 1
    return left
