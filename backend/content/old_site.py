"""Permanent redirects from the addresses of the earlier asianajotoimisto.com site."""
from django.http import HttpResponsePermanentRedirect
from django.views.decorators.http import require_safe

from .models import ArticlePage, LegacyPage

SERVICES = {
    "asuntokauppariidat": "kiinteistot-ja-rakentaminen",
    "immateriaalioikeus": "immateriaalioikeus",
    "insolvenssioikeus": "insolvenssioikeus",
    "julkiset-hankinnat": "julkiset-hankinnat",
    "kuntajuristi": "kuntajuristi",
    "perhe-ja-perintooikeus": "perhe-ja-perinto",
    "rikosoikeus": "rikosoikeus",
    "sopimusoikeus": "sopimusoikeus",
    "tietosuoja-asiat": "tietosuoja-asiat",
    "tyo-ja-virkamiesoikeus": "tyo-ja-virkamiesoikeus",
    "yhdistys-ja-saatiooikeus": "yhdistys-ja-saatiooikeus",
    "ymparistooikeus": "ymparistooikeus",
    "yritysjuridiikka": "yritysjuridiikka",
}
PEOPLE = {"hillevi-kontturi-karvinen": "hillevi-kontturi"}
PARTNERS = {"osuuskaupan-asiakasomistaja": "osuuskaupan-asiakasomistaja", "yritysjuristi": "yritysjuristi"}
# Old section -> its new main page. An old address without a page of its own
# (a removed service, a person who has left) leads to the main page, and a page
# below another one (a partner's guides) leads to the page above it.
SECTIONS = {
    "lakipalvelut": "palvelut",
    "asiantuntijat": "asiantuntijat",
    "palveluksessasi": "asiantuntijat",
    "yhteistyossa": "yhteistyossa",
    "uutiset": "ajankohtaista",
    "trainee-ohjelma": "meille-toihin",
    "ota-yhteytta": "yhteydenotto",
}


def _is_public(name):
    return LegacyPage.objects.live().public().filter(source_file=name + ".html").exists()


def new_address(section, slug=""):
    if section == "uutiset" and slug:
        # Every imported article remembers its original address.
        article = ArticlePage.objects.live().public().filter(source_url__regex=rf"/uutiset/{slug}/?$").first()
        if article:
            return article.url
    page = {
        "lakipalvelut": SERVICES, "yhteistyossa": PARTNERS,
    }.get(section, {}).get(slug)
    if section in {"asiantuntijat", "palveluksessasi"} and slug:
        page = PEOPLE.get(slug, slug)
    if not page or not _is_public(page):
        page = SECTIONS[section]
    return f"/{page}.html"


@require_safe
def redirect_old_address(request, section, slug=""):
    return HttpResponsePermanentRedirect(new_address(section, slug))
