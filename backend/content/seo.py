"""Search engine data that is not visible on the page: offices, people, news."""
import json
import re

from django.conf import settings
from django.http import HttpResponse
from django.views.decorators.http import require_safe

from .models import ArticlePage, LegacyPage, Office, Person, SiteProfile

COMPANY = "Asianajotoimisto Kontturi & Co Oy"
PROFILES = [
    "https://www.facebook.com/asianajotoimisto.kontturi",
    "https://www.instagram.com/asianajotoimisto_kontturi",
    "https://www.linkedin.com/company/attorneys-at-law-kontturi-&-co-ltd-",
]
SHARE_IMAGE = "assets/jakokuva.jpg"
OFFICE_PAGES = {"index.html", "yhteydenotto.html", "toimipaikat.html", "toimisto.html", "contact.html"}
NOT_LISTED = {"404.html", "index-tumma.html", "riidanratkaisu.html", "trainee-ohjelma.html"}


def absolute(path=""):
    if path.startswith(("http://", "https://")):
        return path
    return settings.WAGTAILADMIN_BASE_URL.rstrip("/") + "/" + path.lstrip("/")


def public_path(page):
    return "/" if getattr(page, "source_file", "") == "index.html" else page.url


def opening_hours(text):
    """"Arkisin 9–16" -> structured hours. Any other wording is left out."""
    match = re.fullmatch(r"\s*(?:arkisin|ma\s*[–-]\s*pe)\s+(?:klo\s+)?(\d{1,2})(?:[.:](\d\d))?\s*[–-]\s*(\d{1,2})(?:[.:](\d\d))?\s*", text, re.I)
    if not match:
        return None
    start, start_min, end, end_min = match.groups()
    return {
        "@type": "OpeningHoursSpecification",
        "dayOfWeek": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"],
        "opens": f"{int(start):02d}:{start_min or '00'}", "closes": f"{int(end):02d}:{end_min or '00'}",
    }


def split_postal(value):
    match = re.fullmatch(r"\s*(\d{5})\s+(.+?)\s*", value)
    return match.groups() if match else ("", value.strip())


def office_data(office, email):
    postal_code, city = split_postal(office.postal)
    data = {
        "@type": "LegalService", "@id": absolute(office.identifier + ".html") + "#toimipaikka",
        "name": f"{COMPANY}, {office.name}", "url": absolute(office.identifier + ".html"),
        "image": absolute("assets/tyotilanne-1100.webp"),
        "telephone": office.tel, "email": email, "areaServed": city,
        "address": {"@type": "PostalAddress", "streetAddress": office.street, "postalCode": postal_code, "addressLocality": city, "addressCountry": "FI"},
        "parentOrganization": {"@id": absolute() + "#toimisto"},
    }
    hours = opening_hours(office.hours)
    if hours:
        data["openingHoursSpecification"] = hours
    return data


def structured_data(page):
    profile = SiteProfile.objects.first()
    email = profile.email if profile else ""
    source = getattr(page, "source_file", "")
    company = {"@type": "Organization", "@id": absolute() + "#toimisto", "name": COMPANY, "url": absolute(), "logo": absolute("assets/kontturi-logo.svg"), "email": email, "sameAs": PROFILES}
    if isinstance(page, ArticlePage):
        article = {"@type": "NewsArticle", "headline": page.title, "url": absolute(public_path(page)), "publisher": {"@id": company["@id"]}}
        if page.publication_date:
            article["datePublished"] = page.publication_date.isoformat()
        return [company, article]
    if source in OFFICE_PAGES:
        return [company] + [office_data(office, email) for office in Office.objects.all()]
    office = Office.objects.filter(identifier=source.removesuffix(".html")).first()
    if office:
        return [company, office_data(office, email)]
    person = Person.objects.filter(profile_slug=source.removesuffix(".html")).first()
    if person:
        return [company, {"@type": "Person", "name": person.name, "jobTitle": person.role, "telephone": person.tel, "email": person.email, "url": absolute(public_path(page)), "worksFor": {"@id": company["@id"]}}]
    return []


def office_description(office):
    return f"Asianajotoimisto Kontturi & Co, {office.name}. {office.street}, {office.postal}. Puhelin {office.phone}. {office.hours}."


def share_image(page):
    """The picture that WhatsApp, LinkedIn and Facebook show beside a link."""
    if isinstance(page, ArticlePage) and page.show_cover:
        if page.cover_image:
            return page.cover_image.file.url
        if page.cover_asset:
            return page.cover_asset
    return SHARE_IMAGE


def add_share_data(soup, page):
    description = soup.find("meta", attrs={"name": "description"})
    values = {
        "og:type": "article" if isinstance(page, ArticlePage) else "website",
        "og:site_name": COMPANY,
        "og:locale": "en_GB" if soup.html and soup.html.get("lang") == "en" else "fi_FI",
        "og:title": soup.title.get_text().strip() if soup.title else page.title,
        "og:description": description.get("content", "") if description else "",
        "og:url": absolute(public_path(page)),
        "og:image": absolute(share_image(page)),
    }
    for name, value in values.items():
        if value:
            soup.head.append(soup.new_tag("meta", attrs={"property": name, "content": value}))
    soup.head.append(soup.new_tag("meta", attrs={"name": "twitter:card", "content": "summary_large_image"}))


def add_search_data(soup, page):
    if getattr(page, "source_file", "") in NOT_LISTED or soup.head is None:
        return
    for old in soup.select('link[rel="canonical"]'):
        old.decompose()
    soup.head.append(soup.new_tag("link", rel="canonical", href=absolute(public_path(page))))
    office = Office.objects.filter(identifier=getattr(page, "source_file", "").removesuffix(".html")).first()
    if office:
        # A search result should say what the page is, not only the city.
        if soup.title and not page.seo_title:
            soup.title.string = f"Asianajotoimisto {office.name} · Kontturi & Co"
        description = soup.find("meta", attrs={"name": "description"})
        layout = f"{office.original.get('street')}, {office.original.get('postal')}"
        if description and page.search_description in {"", layout}:
            description["content"] = office_description(office)
    add_share_data(soup, page)
    data = structured_data(page)
    if data:
        tag = soup.new_tag("script", type="application/ld+json")
        tag.string = json.dumps({"@context": "https://schema.org", "@graph": data}, ensure_ascii=False).replace("<", "\\u003c")
        soup.head.append(tag)


@require_safe
def sitemap(request):
    pages = list(LegacyPage.objects.live().public().exclude(source_file__in=NOT_LISTED)) + list(ArticlePage.objects.live().public())
    rows = []
    for page in pages:
        changed = f"<lastmod>{page.last_published_at.date().isoformat()}</lastmod>" if page.last_published_at else ""
        rows.append(f"<url><loc>{absolute(public_path(page))}</loc>{changed}</url>")
    body = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(sorted(rows)) + "\n</urlset>\n"
    return HttpResponse(body, content_type="application/xml; charset=utf-8")
