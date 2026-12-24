"""Saved edits follow their sentence when the layout files change."""
from datetime import date
from io import StringIO
from tempfile import TemporaryDirectory

from bs4 import BeautifulSoup
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings

from content.layouts import BASELINE, move_images, move_texts
from content.models import ArticlePage, LegacyPage, LegacyText, Person


def rows(*texts):
    return [{"pk": index + 1, "key": index, "label": "Kappale · " + text[:150], "original": text, "value": text, "sort_order": index} for index, text in enumerate(texts)]


class MoveTests(SimpleTestCase):
    def values(self, saved, layout):
        result, lost = move_texts(saved, rows(*layout), {})
        return [row["value"] for row in result], lost

    def test_edit_follows_its_sentence_past_new_and_removed_texts(self):
        saved = rows("Etusivu", "Vanha painike", "Palvelemme kolmessa kaupungissa.", "Ota yhteyttä")
        saved[2]["value"] = "Oma teksti"
        values, lost = self.values(saved, ["Etusivu", "Uusi kappale", "Palvelemme kolmessa kaupungissa.", "Ota yhteyttä"])
        self.assertEqual(values, ["Etusivu", "Uusi kappale", "Oma teksti", "Ota yhteyttä"])
        self.assertEqual(lost, [])

    def test_only_the_edited_one_of_equal_texts_keeps_the_edit(self):
        saved = rows("Joensuu", "Ota yhteyttä", "Jyväskylä", "Ota yhteyttä")
        saved[3]["value"] = "Soita meille"
        values, _ = self.values(saved, ["Uusi", "Joensuu", "Ota yhteyttä", "Jyväskylä", "Ota yhteyttä"])
        self.assertEqual(values, ["Uusi", "Joensuu", "Ota yhteyttä", "Jyväskylä", "Soita meille"])

    def test_edit_without_a_place_is_reported_and_never_misplaced(self):
        saved = rows("Etusivu", "Etkö ole varma, mihin palveluun asiasi kuuluu?")
        saved[1]["value"] = "Oma teksti"
        values, lost = self.values(saved, ["Etusivu", "Kolme kaupunkia."])
        self.assertEqual(values, ["Etusivu", "Kolme kaupunkia."])
        self.assertEqual(lost, [("Etkö ole varma, mihin palveluun asiasi kuuluu?", "Oma teksti")])

    def test_untouched_text_takes_the_new_wording_of_the_layout(self):
        values, _ = self.values(rows("Yrityksille. Yksityisille. Yhdessä eteenpäin."), ["Yrityksille. Yksityisille. Julkisyhteisöille. Yhdessä eteenpäin."])
        self.assertEqual(values, ["Yrityksille. Yksityisille. Julkisyhteisöille. Yhdessä eteenpäin."])

    def test_replacement_image_and_alt_text_follow_the_file(self):
        def image(key, source, **extra):
            return {"pk": key + 1, "key": key, "label": source.split("/")[-1], "source": source, "alt_text": "", "original_alt": "", "image": None, "sort_order": key} | extra
        saved = [image(0, "assets/a.webp"), image(1, "assets/b.webp", image=7, alt_text="Oma kuvaus")]
        result, lost = move_images(saved, [image(0, "assets/uusi.webp"), image(1, "assets/a.webp"), image(2, "assets/b.webp")], {})
        self.assertEqual([(row["image"], row["alt_text"]) for row in result], [(None, ""), (None, ""), (7, "Oma kuvaus")])
        self.assertEqual(lost, [])


@override_settings(ALLOWED_HOSTS=["testserver", "localhost"])
class UpgradeTests(TestCase):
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

    def seed(self):
        output = StringIO()
        call_command("seed_site", stdout=output)
        return output.getvalue()

    def make_old(self, page):
        """Return a page to the state in which the October version saved it."""
        page.texts.all().delete()
        texts = BASELINE[page.source_file]["texts"]
        for key, text in enumerate(texts):
            page.texts.add(LegacyText(key=key, label="Kappale · " + text[:150], value=text, sort_order=key))
        page.save_revision().publish()

    def edit(self, page, start, value, publish):
        draft = page.get_latest_revision_as_object()
        texts = list(draft.texts.all())
        next(row for row in texts if row.value.startswith(start)).value = value
        draft.texts = texts
        revision = draft.save_revision()
        if publish:
            revision.publish()

    def test_october_edits_survive_the_update_live_and_in_a_draft(self):
        home = LegacyPage.objects.get(source_file="index.html")
        self.make_old(home)
        self.edit(home, "Palvelemme Joensuussa", "Julkaistu muokkaus", True)
        self.edit(home, "Selvitämme yhdessä", "Pelkkä luonnos", False)
        self.seed()
        public = self.client.get("/").content.decode()
        self.assertIn("Julkaistu muokkaus", public)
        self.assertNotIn("Pelkkä luonnos", public)
        self.assertIn("Tutustu palvelutarjontaamme", public)
        home.refresh_from_db()
        draft = home.get_latest_revision_as_object()
        self.assertIn("Pelkkä luonnos", [row.value for row in draft.texts.all()])
        self.assertEqual({row.pk for row in draft.texts.all()}, set(LegacyText.objects.filter(page=home).values_list("pk", flat=True)))
        draft.save_revision().publish()
        self.assertIn("Pelkkä luonnos", self.client.get("/").content.decode())

    def test_second_run_changes_nothing(self):
        before = list(LegacyText.objects.order_by("pk").values())
        revisions = {page.pk: page.live_revision.content for page in LegacyPage.objects.all()}
        self.assertIn("0 new child pages, 0 edits without a place", self.seed())
        self.assertEqual(list(LegacyText.objects.order_by("pk").values()), before)
        self.assertEqual({page.pk: page.live_revision.content for page in LegacyPage.objects.all()}, revisions)

    def test_shared_details_follow_the_source_only_until_edited(self):
        heidi = Person.objects.get(identifier="heidi")
        heidi.original = heidi.original | {"role": "Asianajosihteeri", "phone": "013 000 000"}
        heidi.role = "Asianajosihteeri"
        heidi.phone = "013 999 999"
        heidi.save()
        self.seed()
        heidi.refresh_from_db()
        self.assertEqual((heidi.role, heidi.phone), ("Toimistopäällikkö", "013 999 999"))

    def test_deleted_news_does_not_return(self):
        ArticlePage.objects.get(legacy_file="uutinen-perintoviikot-2022.html").delete()
        self.seed()
        self.assertFalse(ArticlePage.objects.filter(legacy_file="uutinen-perintoviikot-2022.html").exists())

    def test_news_keep_their_addresses_order_and_pictures(self):
        soup = BeautifulSoup(self.client.get("/ajankohtaista.html").content, "html.parser")
        source = BeautifulSoup((self.root() / "ajankohtaista.html").read_text(encoding="utf-8"), "html.parser")
        links = lambda document: [a["href"].lstrip("/") for a in document.select(".news-item-link")]
        self.assertEqual(links(soup), links(source))
        self.assertEqual(soup.select_one(".news-heading p").get_text(), "Sivu 1 / 4")
        self.assertEqual(len(soup.select(".news-thumbnail")), 9)
        self.assertNotIn("ensimmainen-yhteydenotto.html", links(soup))
        for page in (2, 3, 4):
            archive = BeautifulSoup((self.root() / f"uutiset-{page}.html").read_text(encoding="utf-8"), "html.parser")
            response = self.client.get(f"/uutiset-{page}.html", follow=True)
            self.assertEqual(response.redirect_chain[0], (f"/ajankohtaista.html?page={page}", 301))
            self.assertEqual(links(BeautifulSoup(response.content, "html.parser")), links(archive))
        article = self.client.get("/uutinen-yhteistyo-eekoon-kanssa.html")
        self.assertContains(article, "/assets/news/news-yhteistyo-eekoon-kanssa.svg")
        self.assertContains(article, "Kontturi &amp; Co:n alkuperäinen uutinen")

    def test_new_article_appears_first_without_a_picture(self):
        news = LegacyPage.objects.get(source_file="ajankohtaista.html")
        article = news.add_child(instance=ArticlePage(title="Uusi uutinen", slug="uusi", intro="Johdanto", body="<p>Leipäteksti</p>", publication_date=date(2027, 1, 18)))
        first = BeautifulSoup(self.client.get("/ajankohtaista.html").content, "html.parser").select_one(".news-item")
        self.assertEqual(first.h3.get_text(), "Uusi uutinen")
        self.assertNotIn("has-image", first["class"])
        response = self.client.get(article.url)
        self.assertContains(response, "Leipäteksti")
        self.assertNotContains(response, "news-article-figure")

    def test_directory_stays_alphabetical_and_uploaded_portrait_gets_a_frame(self):
        from wagtail.images import get_image_model
        from wagtail.images.tests.utils import get_test_image_file
        soup = BeautifulSoup(self.client.get("/asiantuntijat.html").content, "html.parser")
        source = BeautifulSoup((self.root() / "asiantuntijat.html").read_text(encoding="utf-8"), "html.parser")
        names = lambda document: [node.get_text() for node in document.select(".person-card h3")]
        self.assertEqual(names(soup), names(source))
        self.assertContains(self.client.get("/pirjo-makela.html"), "profile-portrait--irti")
        person = Person.objects.get(profile_slug="pirjo-makela")
        person.image = get_image_model().objects.create(title="Uusi", file=get_test_image_file())
        person.save()
        response = self.client.get("/pirjo-makela.html")
        self.assertNotContains(response, "portrait--irti")
        self.assertContains(response, person.image.file.url)

    def root(self):
        from pathlib import Path
        from django.conf import settings
        return Path(settings.SITE_SOURCE_ROOT)
