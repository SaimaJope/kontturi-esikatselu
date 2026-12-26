import mimetypes
import re
from pathlib import Path

from django.conf import settings
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404, HttpResponse
from django.utils.cache import get_conditional_response
from django.utils.http import http_date
from django.views.decorators.http import require_safe

from content.rendering import fingerprint

ROOT_ASSETS = frozenset(path.name for pattern in ("*.css", "*.js") for path in settings.PROJECT_ROOT.glob(pattern))
SOURCE_EXTENSIONS = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".woff2", ".woff", ".mp4", ".ico"}
UPLOAD_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


TEXT_EXTENSIONS = {".css", ".js", ".svg"}


def _requested_range(request, size):
    """One byte range as (first, last), or None for the whole file."""
    match = re.fullmatch(r"bytes=(\d{0,18})-(\d{0,18})", request.headers.get("Range", "").strip())
    if not match or match.groups() == ("", "") or "If-Range" in request.headers:
        return None
    first, last = match.groups()
    if not first:
        return max(0, size - int(last)), size - 1
    return int(first), min(int(last), size - 1) if last else size - 1


def _file_response(request, root: Path, name: str, extensions):
    if "\\" in name or "\x00" in name or any(part.startswith(".") for part in name.split("/")):
        raise Http404
    root = root.resolve()
    candidate = (root / name).resolve()
    if not candidate.is_relative_to(root) or candidate.suffix.lower() not in extensions or not candidate.is_file():
        raise Http404
    status = candidate.stat()
    modified = int(status.st_mtime)
    content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
    unchanged = get_conditional_response(request, last_modified=modified)
    span = _requested_range(request, status.st_size)
    if unchanged is not None:
        response = unchanged
    elif span is not None:
        # iPhones and Safari play a video only from a server that sends it in parts.
        first, last = span
        if first > last:
            response = HttpResponse(status=416)
            response["Content-Range"] = f"bytes */{status.st_size}"
        else:
            with candidate.open("rb") as stream:
                stream.seek(first)
                response = HttpResponse(stream.read(last - first + 1), status=206, content_type=content_type)
            response["Content-Range"] = f"bytes {first}-{last}/{status.st_size}"
    elif candidate.suffix.lower() in TEXT_EXTENSIONS:
        response = HttpResponse(candidate.read_bytes(), content_type=content_type)
    else:
        response = FileResponse(candidate.open("rb"), content_type=content_type)
    response["Accept-Ranges"] = "bytes"
    response["Last-Modified"] = http_date(modified)
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "public, max-age=3600"
    return response


@require_safe
def source_asset(request, path):
    response = _file_response(request, settings.PROJECT_ROOT / "assets", path, SOURCE_EXTENSIONS)
    # Pictures and fonts come from the browser's own store. After a day it asks for
    # a newer file in the background, so a returning visitor never waits for them.
    response["Cache-Control"] = "public, max-age=86400, stale-while-revalidate=2592000"
    return response


@require_safe
def root_asset(request, filename):
    if filename not in ROOT_ASSETS:
        raise Http404
    response = _file_response(request, settings.PROJECT_ROOT, filename, {".css", ".js"})
    path = settings.PROJECT_ROOT / filename
    # The address of a published page's stylesheet or script changes with its content.
    if response.status_code == 200 and request.GET.get("v") == fingerprint(str(path), path.stat().st_mtime_ns):
        response["Cache-Control"] = "public, max-age=31536000, immutable"
    return response


@require_safe
def public_image(request, path):
    if path.split("/", 1)[0] not in {"images", "original_images", "avatar_images"}:
        raise Http404
    if settings.MEDIA_STORAGE == "s3":
        if ("\\" in path or "\x00" in path or any(part.startswith(".") for part in path.split("/"))
                or Path(path).suffix.lower() not in UPLOAD_EXTENSIONS):
            raise Http404
        try:
            stream = default_storage.open(path, "rb")
        except FileNotFoundError:
            raise Http404
        response = FileResponse(stream, content_type=mimetypes.guess_type(path)[0] or "application/octet-stream")
        response["Cache-Control"] = "public, max-age=3600"
        response["X-Content-Type-Options"] = "nosniff"
        return response
    return _file_response(request, settings.MEDIA_ROOT, path, UPLOAD_EXTENSIONS)


@require_safe
def health(request):
    return HttpResponse("ok", content_type="text/plain")


@require_safe
def robots(request):
    sitemap = "Sitemap: " + settings.WAGTAILADMIN_BASE_URL.rstrip("/") + "/sitemap.xml\n"
    body = "User-agent: *\nDisallow: /admin/\nDisallow: /account/\n" + sitemap if settings.INDEX_SITE else "User-agent: *\nDisallow: /\n"
    return HttpResponse(body, content_type="text/plain")
