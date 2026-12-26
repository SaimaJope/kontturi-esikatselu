"""Search data, redirects from the old site and the contact form."""
import json
import re
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.core import mail
from django.core.cache import cache, caches
from django.core.management import call_command
from django.test import Client, SimpleTestCase, TestCase, override_settings

from content.contact import TOPICS
from content.models import ArticlePage, LegacyPage, Office
from content.old_site import PARTNERS, SECTIONS, SERVICES
from content.seo import opening_hours
from content.views import server_error

MESSAGE = {"topic": "perhe", "message": "Tarvitsen apua.\nMääräaika on perjantai.", "name": "Testi Henkilö", "email": "testi@example.com", "phone": "", "office": "jyvaskyla", "website": ""}
SENDING = {"CONTACT_FORM_ENABLED": True, "CONTACT_RECIPIENT": "vastaanottaja@example.com"}


class OpeningHoursTests(SimpleTestCase):
    def test_only_a_clear_wording_becomes_structured_hours(self):
        self.assertEqual((opening_hours("Arkisin 9–16")["opens"], opening_hours("Arkisin 9–16")["closes"]), ("09:00", "16:00"))
        self.assertEqual(opening_hours("ma-pe klo 8.30-16")["opens"], "08:30")
        self.assertIsNone(opening_hours("Sopimuksen mukaan"))


@override_settings(ALLOWED_HOSTS=["testserver"], WAGTAILADMIN_BASE_URL="https://kontturi.example.invalid")
class SiteCase(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.media = TemporaryDirectory()
        cls.media_settings = override_settings(MEDIA_ROOT=Path(cls.media.name))
        cls.media_settings.enable()
        super().setUpClass()

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        cls.media_settings.disable()
        cls.media.cleanup()

    @classmethod
    def setUpTestData(cls):
        call_command("seed_site", stdout=StringIO())

    def setUp(self):
        cache.clear()

    def soup(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, path)
        return BeautifulSoup(response.content, "html.parser")

    def data(self, path):
        return json.loads(self.soup(path).select_one('script[type="application/ld+json"]').string)["@graph"]


@override_settings(ALLOWED_HOSTS=["testserver"], WAGTAILADMIN_BASE_URL="https://kontturi.example.invalid")
class PublicSiteTests(SiteCase):
    def test_offices_are_described_with_the_edited_details(self):
        Office.objects.filter(identifier="jyvaskyla").update(phone="020 111 2222", tel="+358201112222")
        offices = {item["address"]["addressLocality"]: item for item in self.data("/") if item["@type"] == "LegalService"}
        self.assertEqual(set(offices), {"Joensuu", "Jyväskylä", "Lappeenranta"})
        self.assertEqual(offices["Jyväskylä"]["telephone"], "+358201112222")
        self.assertEqual(offices["Jyväskylä"]["openingHoursSpecification"]["opens"], "10:00")
        self.assertEqual(offices["Lappeenranta"]["url"], "https://kontturi.example.invalid/lappeenranta.html")
        page = self.soup("/jyvaskyla.html")
        self.assertEqual(page.title.string, "Asianajotoimisto Jyväskylä · Kontturi & Co")
        self.assertIn("020 111 2222", page.find("meta", attrs={"name": "description"})["content"])

    def test_person_and_news_have_their_own_data(self):
        self.assertEqual(self.data("/tatu-hirvonen.html")[1]["name"], "Tatu Hirvonen")
        article = ArticlePage.objects.live().exclude(source_url="").first()
        self.assertEqual(self.data(article.url)[1]["headline"], article.title)

    def test_sitemap_lists_public_pages_that_open(self):
        LegacyPage.objects.get(source_file="hinnasto.html").unpublish()
        addresses = re.findall(r"<loc>(.*?)</loc>", self.client.get("/sitemap.xml").content.decode())
        self.assertIn("https://kontturi.example.invalid/", addresses)
        self.assertFalse([value for value in addresses if "hinnasto" in value or "404" in value])
        for address in addresses:
            path = address.removeprefix("https://kontturi.example.invalid")
            self.assertEqual(self.client.get(path).status_code, 200, path)
            self.assertEqual(self.soup(path).select_one('link[rel="canonical"]')["href"], address)

    def test_every_known_old_address_leads_to_an_open_page(self):
        old = [f"/lakipalvelut/{slug}" for slug in [*SERVICES, "riidanratkaisu"]] + [f"/yhteistyossa/{slug}" for slug in PARTNERS] + [f"/{section}" for section in SECTIONS]
        old += ["/asiantuntijat/tatu-hirvonen", "/asiantuntijat/hillevi-kontturi-karvinen", "/palveluksessasi/anniina-korjus/", "/asiantuntijat/poistunut-henkilo"]
        for address in old:
            response = self.client.get(address)
            self.assertEqual(response.status_code, 301, address)
            self.assertEqual(self.client.get(response["Location"]).status_code, 200, address)
        self.assertEqual(self.client.get("/lakipalvelut/perhe-ja-perintooikeus")["Location"], "/perhe-ja-perinto.html")
        self.assertEqual(self.client.get("/asiantuntijat/hillevi-kontturi-karvinen")["Location"], "/hillevi-kontturi.html")
        self.assertEqual(self.client.get("/asiantuntijat/poistunut-henkilo")["Location"], "/asiantuntijat.html")
        guide = "/yhteistyossa/osuuskaupan-asiakasomistaja/asiakasomistajakirjasto/kauppa-ja-sopimusoikeus"
        self.assertEqual(self.client.get(guide)["Location"], "/osuuskaupan-asiakasomistaja.html")

    def test_old_news_lead_to_the_same_news(self):
        articles = [article for article in ArticlePage.objects.live() if "asianajotoimisto.com/uutiset/" in article.source_url]
        self.assertGreater(len(articles), 25)
        for article in articles:
            old = article.source_url.split("asianajotoimisto.com")[1]
            self.assertEqual(self.client.get(old)["Location"], article.url, old)
        self.assertEqual(self.client.get("/uutiset/tuntematon")["Location"], "/ajankohtaista.html")

    @override_settings(CANONICAL_HOST="kontturi.example.invalid", ALLOWED_HOSTS=["kontturi.example.invalid", "vanha.example.invalid"])
    def test_other_domain_leads_to_the_main_domain(self):
        response = self.client.get("/uutiset?x=1", headers={"host": "vanha.example.invalid"})
        self.assertEqual((response.status_code, response["Location"]), (301, "https://kontturi.example.invalid/uutiset?x=1"))
        self.assertEqual(self.client.get("/", headers={"host": "kontturi.example.invalid"}).status_code, 200)

    def test_form_does_not_send_unless_enabled(self):
        self.assertIsNone(self.soup("/yhteydenotto.html").select_one("form").get("data-send-to"))
        self.assertEqual(self.client.post("/yhteydenotto/laheta", MESSAGE).status_code, 404)
        self.assertEqual(mail.outbox, [])

    @override_settings(**SENDING)
    def test_message_reaches_the_office_and_reply_goes_to_the_sender(self):
        page = self.soup("/yhteydenotto.html")
        self.assertTrue(page.select_one("form")["data-csrf"])
        self.assertNotIn("ei lähetä", page.main.get_text())
        self.assertEqual({option["value"] for option in page.select("#topic option")} - {""}, set(TOPICS))
        self.assertEqual(self.client.post("/yhteydenotto/laheta", MESSAGE).json(), {"ok": True})
        message = mail.outbox[0]
        self.assertEqual((message.to, message.reply_to), (["vastaanottaja@example.com"], ["testi@example.com"]))
        self.assertEqual(message.subject, "Yhteydenottopyyntö: Perhe ja perintö (Jyväskylä)")
        self.assertIn("Määräaika on perjantai.", message.body)

    @override_settings(**SENDING)
    def test_robots_bad_input_floods_and_foreign_sites_send_nothing(self):
        self.assertEqual(self.client.post("/yhteydenotto/laheta", MESSAGE | {"website": "x"}).status_code, 200)
        for bad in ({"email": "ei-osoite"}, {"topic": "vieras"}, {"message": ""}, {"email": "a@example.com\nBcc: b@example.com"}):
            self.assertEqual(self.client.post("/yhteydenotto/laheta", MESSAGE | bad).status_code, 400, bad)
        self.assertEqual(Client(enforce_csrf_checks=True).post("/yhteydenotto/laheta", MESSAGE).status_code, 403)
        cache.set("contact-form-count", 60, 3600)
        self.assertEqual(self.client.post("/yhteydenotto/laheta", MESSAGE).status_code, 429)
        self.assertEqual(mail.outbox, [])

    @override_settings(**SENDING, EMAIL_BACKEND="tests.test_search_and_contact.BrokenBackend")
    def test_failed_sending_is_told_and_log_has_no_personal_data(self):
        with self.assertLogs("content.contact", "ERROR") as log:
            self.assertEqual(self.client.post("/yhteydenotto/laheta", MESSAGE).status_code, 502)
        self.assertNotIn("testi@example.com", "".join(log.output))


class BrokenBackend:
    def __init__(self, *args, **kwargs):
        pass

    def send_messages(self, messages):
        raise ConnectionError("testi@example.com")


@override_settings(ALLOWED_HOSTS=["testserver"], WAGTAILADMIN_BASE_URL="https://kontturi.example.invalid")
class SharedLinkTests(SiteCase):
    def shared(self, url):
        soup = BeautifulSoup(self.client.get(url).content, "html.parser")
        return {tag["property"]: tag["content"] for tag in soup.select('meta[property^="og:"]')}

    def test_a_shared_link_shows_title_text_and_picture(self):
        data = self.shared("/rikosoikeus.html")
        self.assertIn("Rikosoikeus", data["og:title"])
        self.assertTrue(data["og:description"])
        self.assertEqual(data["og:url"], "https://kontturi.example.invalid/rikosoikeus.html")
        self.assertEqual(self.client.get(data["og:image"].removeprefix("https://kontturi.example.invalid")).status_code, 200)
        self.assertEqual(self.shared("/in-english.html")["og:locale"], "en_GB")

    def test_every_news_item_has_a_picture_that_exists(self):
        for article in ArticlePage.objects.live():
            data = self.shared(article.url)
            self.assertEqual(data["og:type"], "article")
            self.assertEqual(self.client.get(data["og:image"].removeprefix("https://kontturi.example.invalid")).status_code, 200, article.title)


@override_settings(ALLOWED_HOSTS=["testserver"], WAGTAILADMIN_BASE_URL="https://kontturi.example.invalid")
class DeliveryTests(SiteCase):
    """Speed, video for iPhones and error pages."""

    def setUp(self):
        super().setUp()
        caches["pages"].clear()

    def test_a_kept_page_changes_as_soon_as_something_is_published(self):
        with override_settings(PAGE_CACHE_ENABLED=True):
            self.assertNotContains(self.client.get("/hinnasto.html"), "020 999 8888")
            with patch("content.models.LegacyPage.get_url", side_effect=AssertionError("built again")):
                self.assertEqual(self.client.get("/hinnasto.html").status_code, 200)
            Office.objects.filter(identifier="joensuu").update(phone="020 999 8888")
            self.assertContains(self.client.get("/hinnasto.html"), "020 999 8888")
            page = LegacyPage.objects.get(source_file="hinnasto.html")
            texts = list(page.texts.all())
            texts[0].value = "Julkaistu muutos"
            page.texts = texts
            page.save_revision()
            self.assertNotContains(self.client.get("/hinnasto.html"), "Julkaistu muutos")
            page.save_revision().publish()
            self.assertContains(self.client.get("/hinnasto.html"), "Julkaistu muutos")

    def test_the_form_token_of_one_visitor_is_never_given_to_another(self):
        with override_settings(PAGE_CACHE_ENABLED=True, **SENDING):
            tokens = {BeautifulSoup(Client().get("/yhteydenotto.html").content, "html.parser").select_one("#contact-form")["data-csrf"] for _ in range(3)}
        self.assertEqual(len(tokens), 3)

    def test_video_is_sent_in_parts(self):
        url = "/assets/office-meeting.mp4"
        whole = b"".join(self.client.get(url).streaming_content)
        part = self.client.get(url, headers={"Range": "bytes=10-19"})
        self.assertEqual((part.status_code, part.content, part["Content-Range"]), (206, whole[10:20], f"bytes 10-19/{len(whole)}"))
        self.assertEqual(self.client.get(url, headers={"Range": "bytes=-5"}).content, whole[-5:])
        self.assertEqual(self.client.get(url, headers={"Range": f"bytes={len(whole)}-"}).status_code, 416)
        for wrong in ("bytes=5-1,7-9", "lines=1-2", "bytes=-", "bytes=a-b"):
            self.assertEqual(self.client.get(url, headers={"Range": wrong}).status_code, 200, wrong)

    def test_unchanged_files_are_not_sent_again(self):
        first = self.client.get("/styles.css")
        again = self.client.get("/styles.css", headers={"If-Modified-Since": first["Last-Modified"]})
        self.assertEqual((again.status_code, again.content), (304, b""))

    def test_browser_keeps_files_until_they_change(self):
        soup = BeautifulSoup(self.client.get("/").content, "html.parser")
        address = soup.select_one('link[href^="/styles.css"]')["href"]
        self.assertIn("immutable", self.client.get(address)["Cache-Control"])
        for other in ("/styles.css", "/styles.css?v=20260912-menu"):
            self.assertEqual(self.client.get(other)["Cache-Control"], "public, max-age=3600", other)
        self.assertIn("max-age=86400", self.client.get("/assets/montserrat-400.woff2")["Cache-Control"])
        self.assertEqual(self.client.get("/site-data.js")["Cache-Control"], "no-cache")

    def test_text_is_compressed_but_the_admin_and_images_are_not(self):
        encoding = {"Accept-Encoding": "gzip"}
        self.assertEqual(self.client.get("/", headers=encoding).get("Content-Encoding"), "gzip")
        self.assertIsNone(self.client.get("/account/login/", headers=encoding).get("Content-Encoding"))
        self.assertIsNone(self.client.get("/assets/k-syva.jpg", headers=encoding).get("Content-Encoding"))

    def test_error_pages_are_in_finnish(self):
        missing = self.client.get("/ei-ole-olemassa")
        self.assertContains(missing, "ei vienyt perille", status_code=404)
        self.assertContains(missing, 'href="/palvelut.html"', status_code=404)
        self.assertEqual(self.client.get("/ei-ole.php").content.decode(), "Tiedostoa ei löytynyt.")
        with self.assertNumQueries(0):
            failure = server_error(None)
        self.assertEqual(failure.status_code, 500)
        self.assertIn("ei juuri nyt vastaa", failure.content.decode())

    def test_link_to_the_old_article_disappears_when_the_domain_moves_here(self):
        article = ArticlePage.objects.filter(source_url__contains="asianajotoimisto.com").first()
        self.assertContains(self.client.get(article.url), "alkuperäinen uutinen")
        with override_settings(ALLOWED_HOSTS=["testserver", "www.asianajotoimisto.com"]):
            self.assertNotContains(self.client.get(article.url), "alkuperäinen uutinen")
