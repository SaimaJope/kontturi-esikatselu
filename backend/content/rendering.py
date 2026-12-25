"""Render trusted layouts with escaped, structured editorial content.

Original HTML is application code. Nothing entered in the CMS is treated as a
template, a filesystem path, or unrestricted HTML.
"""
import re
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote, urlsplit

import nh3
from bs4 import BeautifulSoup, Comment, NavigableString
from django.conf import settings
from django.core.cache import caches
from django.core.cache.backends.base import DEFAULT_TIMEOUT
from django.core.paginator import Paginator
from django.db.models import F
from django.http import Http404
from django.template.loader import render_to_string
from django.utils.safestring import mark_safe
from wagtail.rich_text import expand_db_html

from .contact import prepare_contact_form
from .blocks import blocks_for
from .seo import add_search_data
from .demo import append_refresh_script, published_version, render_version
from .pictures import page_pictures, prepare, uploaded_picture

GUIDE_FILE = "ensimmainen-yhteydenotto.html"
ARTICLE_LAYOUT = "uutinen-katri-virtanen-lakimieheksi.html"
ARTICLES_PER_PAGE = 9


def source_document(filename):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.html", filename or ""):
        raise Http404("Unknown page layout")
    root = Path(settings.SITE_SOURCE_ROOT).resolve()
    path = (root / filename).resolve()
    if path.parent != root or not path.is_file():
        raise Http404("Unknown page layout")
    return BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")


# The news list is built from the published articles, never edited as page text.
GENERATED = ["news-list", "news-pagination"]


def editable_nodes(soup):
    main = soup.find("main")
    if main is None:
        return []
    nodes = []
    for node in main.find_all(string=True):
        if isinstance(node, Comment) or not node.strip():
            continue
        if node.find_parent(["script", "style", "svg", "noscript", "form", "select", "textarea"]):
            continue
        if node.find_parent(id="receipt-view") or node.find_parent(id="form-view"):
            continue
        if any(parent.get("aria-hidden") == "true" for parent in node.parents if getattr(parent, "attrs", None)):
            continue
        if node.find_parent(class_=GENERATED) or is_page_count(node):
            continue
        nodes.append(node)
    return nodes


def is_page_count(node):
    return node.parent.name == "p" and "news-heading" in (node.parent.parent.get("class") or [])


def editable_images(soup):
    main = soup.find("main")
    if main is None:
        return []
    return [node for node in main.find_all("img") if node.get("src") and node.get("aria-hidden") != "true" and not node.find_parent(class_=GENERATED)]


def belongs_to(text, node):
    """Does a saved text still belong to this place in the layout?

    Rows saved before the layout changed carry only a label, whose end is the
    start of the text they replaced. Never put an old edit in a wrong place.
    """
    current = str(node).strip()
    if text.original:
        return text.original == current
    _kind, separator, start = text.label.partition(" · ")
    return not separator or current.startswith(start)


def replace_text(node, value):
    old = str(node)
    prefix = old[:len(old) - len(old.lstrip())]
    suffix = old[len(old.rstrip()):]
    node.replace_with(NavigableString(prefix + str(value) + suffix))


def _replace_values(root, values, attributes=False):
    values = {str(old): str(new) for old, new in values.items() if old and old != new}
    if not values or root is None:
        return
    for node in list(root.find_all(string=True)):
        if not isinstance(node, Comment) and not node.find_parent(["script", "style", "svg"]):
            replacement = values.get(str(node).strip())
            if replacement is not None:
                replace_text(node, replacement)
    if attributes:
        for tag in root.find_all(True):
            for attr in ("href", "aria-label", "data-person-name", "alt", "title"):
                value = tag.get(attr)
                if not isinstance(value, str):
                    continue
                for old, new in values.items():
                    if value == old:
                        value = new
                    elif attr == "href" and value in ("tel:" + old, "mailto:" + old):
                        value = value.split(":", 1)[0] + ":" + new
                    elif attr in ("aria-label", "alt", "title") and old in value:
                        value = value.replace(old, new)
                tag[attr] = value


def widened(sizes, factor):
    """The sizes attribute for a picture that is wider in shape than the one it replaces.

    A wide picture in a tall frame is cropped at the sides, so the browser
    needs more pixels than the frame is wide.
    """
    parts, depth = [""], 0
    for character in sizes:
        depth += {"(": 1, ")": -1}.get(character, 0)
        if character == "," and not depth:
            parts.append("")
        else:
            parts[-1] += character
    for index, part in enumerate(parts):
        # An optional media condition, then the length: "(max-width: 700px) 90vw".
        condition, length = re.fullmatch(r"((?:.*\)\s+)?)(.*)", part.strip(), re.S).groups()
        number = re.fullmatch(r"([\d.]+)([a-z]+)", length)
        if number:
            length = f"{round(float(number[1]) * factor, 1):g}{number[2]}"
        elif length != "auto":
            length = f"calc({length} * {factor:.3g})"
        parts[index] = condition + length
    return ", ".join(parts)


def _set_image(node, image):
    picture = uploaded_picture(image)
    try:
        factor = picture["width"] / picture["height"] * int(node["height"]) / int(node["width"])
    except (KeyError, ValueError, ZeroDivisionError):
        factor = 1
    slot = node.get("width", "600")
    sizes = node.attrs.pop("sizes", f"(max-width: {slot}px) 100vw, {slot}px")
    # Nothing of the replaced picture may stay, least of all its blurred placeholder.
    for attribute in ("srcset", "data-sumu"):
        node.attrs.pop(attribute, None)
    style = re.sub(r"--sumu\s*:\s*url\([^)]*\)\s*;?", "", node.attrs.pop("style", "")).strip().rstrip(";")
    node["src"] = picture["src"]
    node["width"] = str(picture["width"])
    node["height"] = str(picture["height"])
    if picture["srcset"]:
        node["srcset"] = picture["srcset"]
        node["sizes"] = widened(sizes, factor) if factor > 1.1 else sizes
    if picture["blur"]:
        node["data-sumu"] = ""
        style += (";" if style else "") + f"--sumu:url({picture['blur']})"
    if style:
        node["style"] = style


def international_phone(value):
    return "+358 " + value[1:] if value.startswith("0") else value


def apply_shared_content(soup, source_file=""):
    from .models import Office, Person, SiteProfile
    people = list(Person.objects.select_related("image").prefetch_related("image__renditions"))
    for person in people:
        original = person.original
        regions = []
        if source_file == person.profile_slug + ".html" and soup.main:
            regions.append(soup.main)
        for region in soup.select(".person-card, .expert-feature"):
            if region.find("a", href=re.compile(re.escape(person.profile_slug) + r"\.html(?:$|[?#])")) or (original.get("name") and original["name"] in region.get_text(" ", strip=True)):
                regions.append(region)
        values = {original.get(key): getattr(person, key) for key in ("name", "role", "phone", "tel", "email")}
        for region in regions:
            _replace_values(region, values, attributes=True)
            if person.role != original.get("role"):
                for role in region.select(".person-role, .profile-role"):
                    role.clear()
                    role.append(NavigableString(person.role))
        _replace_values(soup, {original.get("name"): person.name}, attributes=True)
        if person.image:
            for image in soup.find_all("img"):
                if re.fullmatch(r"/?assets/" + re.escape(original.get("image", "__none__")) + r"(?:-irti)?(?:-\d+)?\.webp", image.get("src", "")):
                    # The layout without a frame needs a cut-out portrait. An
                    # ordinary uploaded photo gets the framed layout instead,
                    # which on a phone is as wide as the text.
                    frame = image.parent
                    framed = [name for name in frame.get("class", []) if not name.endswith("--irti")]
                    if framed != frame.get("class", []) and image.get("sizes"):
                        image["sizes"] = "(max-width: 700px) calc(100vw - 40px), " + image["sizes"]
                    frame["class"] = framed
                    _set_image(image, person.image)
                    if not image.get("class"):
                        image["class"] = ["portrait-image"]
        for option in soup.select("#person option"):
            if option.get("value") == person.identifier:
                option.string = person.name

    # The expert directory stays in alphabetical order, as Kontturi asked. The
    # editable order applies to the people on the home page.
    for container in soup.select("#people-cards"):
        cards = list(container.select(":scope > .person-card"))
        for person in people:
            for card in cards:
                if card.find("a", href=re.compile(re.escape(person.profile_slug) + r"\.html(?:$|[?#])")):
                    container.append(card.extract())

    for office in Office.objects.all():
        original = office.original
        regions = []
        if source_file == office.identifier + ".html" and soup.main:
            regions.append(soup.main)
        for region in soup.select(".office"):
            if region.find(string=lambda value: value and value.strip() == original.get("name")):
                regions.append(region)
        values = {original.get(key): getattr(office, key) for key in ("name", "street", "postal", "phone", "tel", "hours")}
        values[international_phone(original.get("phone", ""))] = international_phone(office.phone)
        values[original.get("postal", "") + ", Finland"] = office.postal + ", Finland"
        for region in regions:
            _replace_values(region, values, attributes=True)
            for link in region.find_all("a", href=re.compile(r"^https://www\.google\.com/maps/")):
                link["href"] = "https://www.google.com/maps/search/?api=1&query=" + quote(office.street + ", " + office.postal)
            if soup.html.get("lang") == "en" and office.hours_en:
                for hours in region.select(".office-hours"):
                    hours.string = office.hours_en
        # The main office number is also present in the shared footer/contact UI.
        for region in soup.select(".site-footer, .english-contact-methods, .contact-direct, .mobile-contact-links"):
            _replace_values(region, {original.get("phone"): office.phone, international_phone(original.get("phone", "")): international_phone(office.phone), original.get("tel"): office.tel}, attributes=True)
        for option in soup.select("#office option"):
            if option.get("value") == office.identifier:
                option.string = office.name

    profile = SiteProfile.objects.first()
    if profile:
        original = profile.original
        _replace_values(soup, {original.get("email"): profile.email, original.get("onCallPhone"): profile.on_call_phone, international_phone(original.get("onCallPhone", "")): international_phone(profile.on_call_phone), original.get("onCallTel"): profile.on_call_tel}, attributes=True)
        brand = original.get("name")
        if brand and brand != profile.name:
            for node in list(soup.find_all(string=True)):
                if not isinstance(node, Comment) and not node.find_parent(["script", "style", "svg"]) and brand in str(node) and profile.name not in str(node):
                    node.replace_with(NavigableString(str(node).replace(brand, profile.name)))


@lru_cache(maxsize=64)
def _fingerprint(path, _modified):
    return sha256(Path(path).read_bytes()).hexdigest()[:12]


def root_relative_assets(soup):
    # Stylesheets and scripts have a one-hour browser cache. A content fingerprint
    # makes published layout fixes available without editing every source page.
    for tag in soup.find_all(True):
        for attribute in ("src", "href", "poster"):
            value = tag.get(attribute)
            if isinstance(value, str) and value and not value.startswith(("/", "#")) and not re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:", value):
                tag[attribute] = "/" + value
        attribute = "src" if tag.name == "script" else "href" if tag.name == "link" and "stylesheet" in tag.get("rel", []) else None
        name = re.fullmatch(r"/([a-z0-9-]+\.(?:css|js))(?:[?#].*)?", tag.get(attribute, "")) if attribute else None
        if name:
            path = Path(settings.PROJECT_ROOT) / name[1]
            if path.is_file():
                tag[attribute] = f"/{name[1]}?v={_fingerprint(str(path), path.stat().st_mtime_ns)}"
        if tag.get("srcset"):
            parts = []
            for candidate in tag["srcset"].split(","):
                candidate = candidate.strip()
                if candidate.startswith("assets/"):
                    candidate = "/" + candidate
                parts.append(candidate)
            tag["srcset"] = ", ".join(parts)


def add_picture_files(soup):
    """A layout without pictures of its own lacks the files that sharpen an uploaded one."""
    if soup.select_one("img[data-sumu]") and not soup.select_one('link[href*="kuvat.css"]') and (Path(settings.PROJECT_ROOT) / "kuvat.css").is_file():
        soup.head.append(soup.new_tag("link", rel="stylesheet", href="kuvat.css"))
        soup.head.append(soup.new_tag("script", src="kuvat.js", type="module"))


def set_metadata(soup, page):
    robots = soup.find("meta", attrs={"name": "robots"})
    if robots and getattr(settings, "INDEX_SITE", False) and getattr(page, "source_file", "") not in {"404.html", "index-tumma.html"}:
        robots["content"] = "index, follow"
    if soup.title and (page.seo_title or getattr(page, "source_file", "") != "index.html"):
        soup.title.string = (page.seo_title or page.title) + " · Kontturi & Co"
    description_text = page.search_description or getattr(page, "intro", "")[:250]
    if description_text:
        description = soup.find("meta", attrs={"name": "description"})
        if description:
            description["content"] = description_text


def sanitize_rich_text(value):
    expanded = expand_db_html(str(value))
    return nh3.clean(expanded, tags={"p", "h2", "h3", "h4", "strong", "b", "em", "i", "ul", "ol", "li", "a", "blockquote", "br", "hr"}, attributes={"a": {"href", "title"}}, url_schemes={"http", "https", "mailto", "tel"}, strip_comments=True, link_rel="noopener noreferrer")


def hide_blocks(soup, page):
    """Remove the sections an editor has switched off (see blocks.py)."""
    states = {block.key: block.visible for block in page.blocks.all()}
    for key, selector, _label, default in blocks_for(page.source_file):
        if not states.get(key, default):
            for node in soup.select(selector):
                node.decompose()


def render_news_list(soup, page, request):
    from .models import ArticlePage
    articles = (ArticlePage.objects.live().public().child_of(page).exclude(legacy_file=GUIDE_FILE)
                .select_related("cover_image").prefetch_related("cover_image__renditions").order_by(F("publication_date").desc(nulls_last=True), "-first_published_at", "-pk"))
    pagination = Paginator(articles, ARTICLES_PER_PAGE).get_page(request.GET.get("page", 1) if request else 1)
    fragment = BeautifulSoup(render_to_string("content/article_list.html", {"articles": pagination, "pagination": pagination}), "html.parser")
    for selector in (".news-list", ".news-pagination"):
        old, new = soup.select_one(selector), fragment.select_one(selector)
        if old and new:
            old.replace_with(new)
        elif old:
            old.decompose()
    count = soup.select_one(".news-heading p")
    if count:
        count.string = f"Sivu {pagination.number} / {pagination.paginator.num_pages}"


def cached_page(render, page, request):
    """Keep the finished page until any published content changes.

    The key holds the same digest of public content as the demo refresh, so a
    draft never shows and a publication is visible on the next request.
    """
    if not settings.PAGE_CACHE_ENABLED or getattr(request, "is_preview", False):
        return render(page, request)
    number = request.GET.get("page", "") if getattr(page, "source_file", "") == "ajankohtaista.html" else ""
    if number and not re.fullmatch(r"\d{1,3}", number):
        return render(page, request)
    key = f"{published_version()}:{page.pk}:{number}"
    html = caches["pages"].get(key)
    if html is None:
        html = render(page, request)
        # The contact form carries a security token of one visitor.
        if "data-csrf=" not in html:
            # A new upload is shown as it is for the moment its sizes take.
            waiting = settings.MEDIA_URL + "original_images/" in html
            caches["pages"].set(key, html, 30 if waiting else DEFAULT_TIMEOUT)
    return html


def prepare_preview(page, request):
    """An editor waits a moment for the sizes of a new picture, a visitor never."""
    if getattr(request, "is_preview", False):
        for image in page_pictures(page):
            prepare(image)


def render_legacy(page, request=None):
    demo_version = render_version(request)
    prepare_preview(page, request)
    soup = source_document(page.source_file)
    nodes = editable_nodes(soup)
    for text in page.texts.all():
        if text.key < len(nodes) and belongs_to(text, nodes[text.key]):
            replace_text(nodes[text.key], text.value)
    images = editable_images(soup)
    for replacement in page.images.select_related("image").prefetch_related("image__renditions"):
        if replacement.key < len(images):
            node = images[replacement.key]
            if Path(node["src"]).name != replacement.label:
                continue
            node["alt"] = replacement.alt_text
            if replacement.image:
                _set_image(node, replacement.image)
    if page.source_file == "ajankohtaista.html":
        render_news_list(soup, page, request)
    hide_blocks(soup, page)
    apply_shared_content(soup, page.source_file)
    prepare_contact_form(soup, request)
    set_metadata(soup, page)
    add_search_data(soup, page)
    add_picture_files(soup)
    root_relative_assets(soup)
    append_refresh_script(soup, demo_version)
    return str(soup)


def shows_source(url):
    """After the domain change the old address leads back to this same page."""
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    own = {name.removeprefix("www.") for name in settings.ALLOWED_HOSTS}
    return bool(url) and host not in own


def render_article(page, request=None):
    demo_version = render_version(request)
    prepare_preview(page, request)
    guide = page.legacy_file == GUIDE_FILE
    soup = source_document(GUIDE_FILE if guide else ARTICLE_LAYOUT)
    markup = render_to_string("content/article_main.html" if guide else "content/news_main.html", {"page": page, "show_source": shows_source(page.source_url), "safe_body": mark_safe(sanitize_rich_text(page.body))})
    soup.main.replace_with(BeautifulSoup(markup, "html.parser"))
    apply_shared_content(soup)
    set_metadata(soup, page)
    add_search_data(soup, page)
    add_picture_files(soup)
    root_relative_assets(soup)
    append_refresh_script(soup, demo_version)
    return str(soup)


def render_failure():
    """The page for a failure of the site, built from the layout file alone."""
    soup = source_document("404.html")
    soup.title.string = "Häiriö sivustolla · Kontturi & Co"
    soup.select_one("main .eyebrow").string = "Häiriö"
    soup.select_one("main h1").string = "Sivusto ei juuri nyt vastaa."
    soup.select_one("main .page-lead").string = "Yritä hetken kuluttua uudelleen. Voit myös soittaa meille tai lähettää sähköpostia."
    root_relative_assets(soup)
    return str(soup)
