"""Search data, redirects from the old site and the contact form."""
import json
import re
from io import StringIO
from tempfile import TemporaryDirectory

from bs4 import BeautifulSoup
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, SimpleTestCase, TestCase, override_settings

from content.contact import TOPICS
from content.models import ArticlePage, LegacyPage, Office
from content.old_site import PARTNERS, SECTIONS, SERVICES
from content.seo import opening_hours

MESSAGE = {"topic": "perhe", "message": "Tarvitsen apua.\nMääräaika on perjantai.", "name": "Testi Henkilö", "email": "testi@example.com", "phone": "", "office": "jyvaskyla", "website": ""}
SENDING = {"CONTACT_FORM_ENABLED": True, "CONTACT_RECIPIENT": "vastaanottaja@example.com"}


class OpeningHoursTests(SimpleTestCase):
    def test_only_a_clear_wording_becomes_structured_hours(self):
        self.assertEqual((opening_hours("Arkisin 9–16")["opens"], opening_hours("Arkisin 9–16")["closes"]), ("09:00", "16:00"))
        self.assertEqual(opening_hours("ma-pe klo 8.30-16")["opens"], "08:30")
        self.assertIsNone(opening_hours("Sopimuksen mukaan"))


@override_settings(ALLOWED_HOSTS=["testserver"], WAGTAILADMIN_BASE_URL="https://kontturi.example.invalid")
class PublicSiteTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.media = TemporaryDirectory()
        cls.media_settings = override_settings(MEDIA_ROOT=cls.media.name)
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
