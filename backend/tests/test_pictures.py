"""Light sizes and blurred placeholders: from the manifest and from uploads."""
import json
import re
from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.conf import settings
from django.core.cache import caches
from django.core.cache.backends.base import DEFAULT_TIMEOUT
from django.core.files.base import ContentFile
from django.db import connection
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from PIL import ExifTags, ImageCms
from PIL import Image as PillowImage
from wagtail.images import get_image_model
from wagtail.models import Page

from content import pictures
from content.layouts import sync_page
from content.models import ArticlePage, LegacyImage, LegacyPage, Person
from content.rendering import render_article, render_legacy, root_relative_assets, widened

OLD_BLUR = "data:image/webp;base64,VANHA+/="
LAYOUT = """<!doctype html><html lang="fi"><head><title>Etusivu · Kontturi</title>
<link rel="stylesheet" href="styles.css?v=1"><link rel="stylesheet" href="kuvat.css?v=1">
<script src="kuvat.js?v=1" type="module"></script></head><body><main id="main"><h1>Otsikko</h1>
{photo}
<article class="person-card"><a href="harri.html"><div class="person-photo profile-portrait--irti">{portrait}</div><h3>Harri</h3></a></article>
<div class="news-heading"><p>Sivu 1 / 1</p></div><div class="news-list"></div>
</main></body></html>"""
PLAIN_PHOTO = '<img src="assets/tyo-1100.webp" width="1800" height="900" alt="Työ">'
LIGHT_PHOTO = f'<img src="assets/tyo-1100.webp" srcset="assets/koot/tyo-1100-480.webp 480w, assets/koot/tyo-1100-1800.webp 1800w" sizes="(max-width: 700px) calc(100vw - 40px), 500px" width="1800" height="900" alt="Työ" data-sumu style="object-position:top;--sumu:url({OLD_BLUR})">'
PORTRAIT = f'<img src="assets/harri.webp" srcset="assets/koot/harri-240.webp 240w" sizes="(max-width: 700px) 45vw, 300px" width="600" height="800" alt="" data-sumu style="--sumu:url({OLD_BLUR})">'


def picture_bytes(size=(2400, 1600), mode="RGB", kind="JPEG", orientation=None, **options):
    """Soft shapes, so that the file resembles a photograph and shows which way is up."""
    picture = PillowImage.linear_gradient("L").resize(size)
    if mode == "RGB":
        picture = PillowImage.merge("RGB", (picture, picture.transpose(PillowImage.Transpose.ROTATE_180), picture))
    elif mode == "RGBA":
        picture = PillowImage.merge("RGBA", [PillowImage.new("L", size, 40)] * 3 + [picture.point(lambda value: 255 if value > 127 else 0)])
    if orientation:
        exif = PillowImage.Exif()
        exif[ExifTags.Base.Orientation] = orientation
        exif.get_ifd(ExifTags.IFD.GPSInfo)[1] = "N"
        options["exif"] = exif
    data = BytesIO()
    picture.save(data, kind, **options)
    return data.getvalue()


@override_settings(ALLOWED_HOSTS=["testserver", "localhost"])
class PictureTestCase(TestCase):
    def setUp(self):
        folder = TemporaryDirectory(prefix="kontturi-test-pictures-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        changed = override_settings(MEDIA_ROOT=self.root / "media", SITE_SOURCE_ROOT=self.root, PROJECT_ROOT=self.root)
        changed.enable()
        self.addCleanup(changed.disable)
        pictures._placeholder.cache_clear()
        caches["pages"].clear()

    def upload(self, name="kuva.jpg", data=None):
        return get_image_model().objects.create(title=name, file=ContentFile(data or picture_bytes(), name=name))

    def opened(self, rendition):
        with rendition.file.open("rb") as file, PillowImage.open(file) as picture:
            picture.load()
            return picture

    def layout(self, photo=LIGHT_PHOTO):
        (self.root / "index.html").write_text(LAYOUT.format(photo=photo, portrait=PORTRAIT), encoding="utf-8")

    def home(self):
        return Page.objects.get(depth=1).add_child(instance=LegacyPage(title="Etusivu", slug="pictures-home", source_file="index.html"))


class UploadedSizeTests(PictureTestCase):
    def test_sideways_phone_photo_is_upright_light_and_without_its_place(self):
        profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
        image = self.upload(data=picture_bytes((2400, 1600), orientation=6, icc_profile=profile))
        self.assertTrue(pictures.prepare(image))
        sizes = sorted((row for row in image.renditions.all() if row.filter_spec != pictures.PLACEHOLDER), key=lambda row: row.width)
        self.assertEqual([(row.width, row.height) for row in sizes], [(320, 480), (480, 720), (720, 1080), (1080, 1620), (1440, 2160), (1600, 2400)])
        for row in sizes:
            opened = self.opened(row)
            self.assertEqual((opened.format, opened.size), ("WEBP", (row.width, row.height)))
            self.assertFalse(dict(opened.getexif()))
            self.assertEqual(opened.info["icc_profile"], profile)
        # The dark end of the red gradient is at the top of the file, so on the right when upright.
        self.assertLess(opened.getpixel((opened.width - 5, 900))[0], opened.getpixel((5, 900))[0])
        shown = pictures.uploaded_picture(image)
        self.assertEqual((shown["width"], shown["height"]), (1600, 2400))
        self.assertIn("width-1080", shown["src"])
        self.assertEqual(shown["srcset"].count("w,"), 5)
        self.assertNotIn("original_images", str(shown))
        self.assertTrue(shown["blur"].startswith("data:image/svg+xml,"))
        self.assertIn("data:image/webp;base64,", shown["blur"])
        self.assertNotRegex(shown["blur"], r"[\s()\"'<>#]")  # It stands unquoted in url().
        self.assertLess(len(shown["blur"]), 1200)

    def test_small_picture_is_never_enlarged(self):
        image = self.upload(data=picture_bytes((350, 200)))
        pictures.prepare(image)
        self.assertEqual({row.width for row in image.renditions.all()}, {24, 350})

    def test_cut_out_keeps_its_transparency_and_a_drawing_stays_exact(self):
        image = self.upload("logo.png", picture_bytes((900, 600), "RGBA", "PNG"))
        pictures.prepare(image)
        rows = {row.width: row for row in image.renditions.all()}
        self.assertEqual(sorted(rows), [24, 320, 480, 720, 900])
        self.assertIn("lossless", rows[900].filter_spec)
        for width in (24, 900):
            self.assertEqual(self.opened(rows[width]).mode, "RGBA")
            self.assertEqual(self.opened(rows[width]).getchannel("A").getextrema(), (0, 255))

    def test_unusual_files(self):
        for name, data in {
            "cmyk.jpg": self.saved(PillowImage.new("CMYK", (500, 400), (0, 200, 200, 0)), "JPEG"),
            "grey.jpg": self.saved(PillowImage.new("L", (500, 400), 90), "JPEG"),
            "palette.png": self.saved(PillowImage.new("RGB", (500, 400), "red").convert("P"), "PNG"),
        }.items():
            with self.subTest(name=name):
                image = self.upload(name, data)
                self.assertTrue(pictures.prepare(image))
                self.assertTrue(pictures.uploaded_picture(image)["blur"])
        moving = self.saved(PillowImage.new("RGB", (500, 400), "red"), "WEBP", save_all=True, append_images=[PillowImage.new("RGB", (500, 400), "blue")])
        self.assertIn("original_images", self.shown("moving.webp", moving)["src"])

    def saved(self, picture, kind, **options):
        data = BytesIO()
        picture.save(data, kind, **options)
        return data.getvalue()

    def shown(self, name, data):
        image = self.upload(name, data)
        pictures.prepare(image)
        return pictures.uploaded_picture(image)

    def test_failure_leaves_the_original_and_does_not_stop_anything(self):
        image = self.upload()
        Path(image.file.path).write_bytes(picture_bytes()[:4000])
        with self.assertLogs("content.pictures", "ERROR"):
            self.assertFalse(pictures.prepare(image))
        self.assertEqual(pictures.uploaded_picture(image)["src"], image.file.url)
        Path(image.file.path).unlink()
        with self.assertLogs("content.pictures", "ERROR"):
            self.assertFalse(pictures.prepare(image))

    def test_sizes_are_made_once_and_older_uploads_are_found(self):
        used, unused = self.upload("used.jpg"), self.upload("unused.jpg")
        Person.objects.create(identifier="harri", name="Harri", profile_slug="harri", image=used, original={"image": "harri", "name": "Harri"})
        self.assertEqual(pictures.prepare_used(seconds=0), 1)
        self.assertEqual(pictures.prepare_used(seconds=60), 0)
        self.assertFalse(unused.renditions.exists())
        with patch("content.pictures._make_sizes") as make:
            self.assertEqual(pictures.prepare_used(seconds=0), 0)
        make.assert_not_called()

    @override_settings(MEDIA_STORAGE="s3", STORAGES={"default": {"BACKEND": "django.core.files.storage.InMemoryStorage"}, "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}})
    def test_sizes_work_with_storage_that_has_no_local_files(self):
        image = self.upload()
        self.assertTrue(pictures.prepare(image))
        shown = pictures.uploaded_picture(image)
        self.assertTrue(shown["blur"])
        response = self.client.get(shown["src"])
        self.assertEqual((response.status_code, response["Content-Type"]), (200, "image/webp"))
        response.close()

    def test_unreadable_placeholder_does_not_break_the_page(self):
        image = self.upload()
        pictures.prepare(image)
        pictures._placeholder.cache_clear()
        with patch("content.pictures.default_storage.open", side_effect=ConnectionError), self.assertLogs("content.pictures", "WARNING"):
            shown = pictures.uploaded_picture(image)
        self.assertEqual(shown["blur"], "")
        self.assertIn("1800w", shown["srcset"])


class RenderedPictureTests(PictureTestCase):
    def setUp(self):
        super().setUp()
        self.layout()

    def replaced(self, image):
        page = self.home()
        page.images.add(LegacyImage(key=0, label="tyo-1100.webp", image=image, alt_text="Oma kuva"))
        return page

    def photo(self, page, request=None):
        return BeautifulSoup(render_legacy(page, request), "html.parser").select_one("main > img")

    def test_original_files_keep_their_sizes_and_placeholder(self):
        soup = BeautifulSoup(render_legacy(self.home()), "html.parser")
        photo = soup.select_one("main > img")
        self.assertEqual(photo["srcset"], "/assets/koot/tyo-1100-480.webp 480w, /assets/koot/tyo-1100-1800.webp 1800w")
        self.assertEqual(photo["style"], f"object-position:top;--sumu:url({OLD_BLUR})")
        self.assertTrue(photo.has_attr("data-sumu"))

    def test_published_upload_replaces_every_trace_of_the_original(self):
        image = self.upload(data=picture_bytes((1200, 1600)))
        page = self.replaced(image)
        with self.captureOnCommitCallbacks(execute=True):
            page.save_revision().publish()
        photo = self.photo(LegacyPage.objects.get(pk=page.pk))
        self.assertNotIn("VANHA", str(photo))
        self.assertNotIn("assets/", str(photo))
        self.assertNotIn("original_images", str(photo))
        self.assertEqual((photo["width"], photo["height"], photo["alt"]), ("1200", "1600", "Oma kuva"))
        self.assertEqual(photo["sizes"], "(max-width: 700px) calc(100vw - 40px), 500px")
        self.assertRegex(photo["srcset"], r"^/media/images/\S+ 320w, .* 1200w$")
        self.assertRegex(photo["style"], r"^object-position:top;--sumu:url\(data:image/svg\+xml,[^()\s\"']+\)$")
        for url in [photo["src"]] + re.findall(r"/media/\S+", photo["srcset"]):
            response = self.client.get(url)
            self.assertEqual((response.status_code, response["Content-Type"]), (200, "image/webp"))
            response.close()

    def test_portrait_is_prepared_when_the_person_is_saved(self):
        page = self.home()
        with self.captureOnCommitCallbacks(execute=True):
            Person.objects.create(identifier="harri", name="Harri", profile_slug="harri", image=self.upload(), original={"image": "harri", "name": "Harri"})
        portrait = BeautifulSoup(render_legacy(page), "html.parser").select_one(".person-photo img")
        self.assertNotIn("VANHA", str(portrait))
        self.assertIn(" 1800w", portrait["srcset"])
        # An ordinary photo gets the framed layout, as wide as the text on a phone. A
        # landscape photo in a tall place needs more pixels than the place is wide.
        self.assertNotIn("profile-portrait--irti", portrait.parent["class"])
        self.assertEqual(portrait["sizes"], "(max-width: 700px) calc(calc(100vw - 40px) * 2), (max-width: 700px) 90vw, 600px")
        self.assertNotIn("original_images", self.client.get("/site-data.js").content.decode())

    def test_visitor_never_waits_but_an_editor_previews_the_real_thing(self):
        image = self.upload()
        page = self.replaced(image)
        page.save()
        with patch("content.pictures._make_sizes") as make:
            photo = self.photo(page)
        make.assert_not_called()
        self.assertEqual(photo["src"], image.file.url)
        self.assertFalse({"srcset", "sizes", "data-sumu"} & set(photo.attrs))
        self.assertEqual(photo["style"], "object-position:top")
        request = RequestFactory().get("/")
        request.is_preview = True
        self.assertIn("srcset", self.photo(page, request).attrs)

    @override_settings(PAGE_CACHE_ENABLED=True, CMS_DEMO_MODE=False)
    def test_page_waiting_for_sizes_is_kept_only_for_a_moment(self):
        page = self.replaced(self.upload())
        page.save()
        with patch.object(type(caches["pages"]), "set") as save:
            self.assertContains(self.client.get("/"), "/media/original_images/")
            self.assertEqual(save.call_args.args[2], 30)
            pictures.prepare(page.images.first().image)
            self.assertNotContains(self.client.get("/"), "/media/original_images/")
            self.assertIs(save.call_args.args[2], DEFAULT_TIMEOUT)

    def test_number_of_queries_does_not_grow_with_the_uploads(self):
        page = self.home()
        counts = []
        for number in range(3):
            image = self.upload(f"kuva-{number}.jpg", picture_bytes((400, 300)))
            pictures.prepare(image)
            Person.objects.create(identifier=f"p{number}", name=f"Henkilö {number}", profile_slug=f"p{number}", image=image, original={"image": "harri", "name": "x"})
            with CaptureQueriesContext(connection) as queries:
                render_legacy(LegacyPage.objects.get(pk=page.pk))
            counts.append(len(queries))
        self.assertEqual(len(set(counts)), 1, counts)

    def test_edits_survive_when_an_older_version_gets_the_light_layout(self):
        self.layout(PLAIN_PHOTO)
        page = self.replaced(self.upload())
        LegacyImage.objects.filter(page=page).delete()
        page.save_revision().publish()
        sync_page(page, {"Harri"}, ("assets/harri",))
        page = LegacyPage.objects.get(pk=page.pk)
        rows = list(page.images.all())
        self.assertEqual([row.source for row in rows], ["assets/tyo-1100.webp"])
        rows[0].image, rows[0].alt_text = self.upload(), "Oma kuva"
        page.images = rows
        page.save_revision().publish()
        self.layout(LIGHT_PHOTO)
        self.assertEqual(sync_page(page, {"Harri"}, ("assets/harri",)), [])
        page = LegacyPage.objects.get(pk=page.pk)
        for saved in (page, page.get_latest_revision_as_object()):
            self.assertEqual([(row.image_id, row.alt_text) for row in saved.images.all()], [(rows[0].image_id, "Oma kuva")])

    def test_script_and_stylesheet_addresses_change_with_their_content(self):
        for name in ("kuvat.css", "kuvat.js"):
            (self.root / name).write_text("a", encoding="utf-8")
        def addresses():
            soup = BeautifulSoup(LAYOUT, "html.parser")
            root_relative_assets(soup)
            return soup.select_one('link[href*="kuvat"]')["href"], soup.script["src"], soup.link["href"]
        first = addresses()
        self.assertRegex(first[0], r"^/kuvat\.css\?v=[0-9a-f]{12}$")
        self.assertRegex(first[1], r"^/kuvat\.js\?v=[0-9a-f]{12}$")
        self.assertEqual(first[2], "/styles.css?v=1")
        (self.root / "kuvat.js").write_text("bb", encoding="utf-8")
        self.assertNotEqual(addresses()[1], first[1])


    def test_layout_without_pictures_gets_the_files_for_an_uploaded_one(self):
        for name in ("kuvat.css", "kuvat.js"):
            (self.root / name).write_text("a", encoding="utf-8")
        image = self.upload()
        pictures.prepare(image)
        plain = re.sub(r"<link[^>]*kuvat[^>]*>|<script.*?</script>|<article.*</article>", "", LAYOUT, flags=re.S)
        (self.root / "index.html").write_text(plain.format(photo='<img src="assets/tyo-1100.webp" alt="">'), encoding="utf-8")
        page = self.home()
        self.assertNotIn("kuvat.", render_legacy(page))
        page.images.add(LegacyImage(key=0, label="tyo-1100.webp", image=image))
        soup = BeautifulSoup(render_legacy(page), "html.parser")
        self.assertRegex(soup.select("head link[rel=stylesheet]")[-1]["href"], r"^/kuvat\.css\?v=")
        self.assertRegex(soup.select_one("head script[type=module]")["src"], r"^/kuvat\.js\?v=")


class NewsCoverTests(PictureTestCase):
    def setUp(self):
        super().setUp()
        (self.root / "assets/news").mkdir(parents=True)
        (self.root / "assets/koot").mkdir()
        (self.root / "assets/news/x.jpg").write_bytes(picture_bytes((900, 1200)))
        (self.root / "assets/news/x-thumb.jpg").write_bytes(picture_bytes((225, 300)))
        self.layout()
        for name in ("ajankohtaista.html", "uutinen-katri-virtanen-lakimieheksi.html"):
            (self.root / name).write_text((self.root / "index.html").read_text(encoding="utf-8"), encoding="utf-8")
        self.news = self.home().add_child(instance=LegacyPage(title="Ajankohtaista", slug="ajankohtaista", source_file="ajankohtaista.html"))

    def article(self, **fields):
        number = ArticlePage.objects.count()
        return self.news.add_child(instance=ArticlePage(title="Uutinen", slug=f"uutinen-{number}", legacy_file=f"uutinen-{number}.html", intro="Johdanto", body="<p>Teksti</p>", publication_date=date(2026, 1, 1 + number), **fields))

    def covers(self, article):
        listed = BeautifulSoup(render_legacy(self.news), "html.parser").select_one(".news-list img")
        return listed, BeautifulSoup(render_article(article), "html.parser").select_one(".news-article-figure img")

    def write_manifest(self, text=None):
        entry = {"assets/news/x.jpg": {"size": [900, 1200], "widths": [160, 900], "blur": "data:image/webp;base64,UUSI"}}
        (self.root / pictures.MANIFEST).write_text(text or json.dumps(entry), encoding="utf-8")

    def test_cover_of_the_old_site_uses_the_manifest(self):
        self.write_manifest()
        listed, large = self.covers(self.article(cover_asset="assets/news/x.jpg"))
        self.assertEqual((listed["src"], large["src"]), ("/assets/news/x-thumb.jpg", "/assets/news/x.jpg"))
        for image in (listed, large):
            self.assertEqual(image["srcset"], "/assets/koot/news/x-160.webp 160w, /assets/koot/news/x-900.webp 900w")
            self.assertEqual(image["style"], "--sumu:url(data:image/webp;base64,UUSI)")
            self.assertTrue(image.has_attr("data-sumu"))
            self.assertEqual((image["width"], image["height"]), ("900", "1200"))

    def test_without_a_usable_manifest_the_cover_is_as_before(self):
        article = self.article(cover_asset="assets/news/x.jpg")
        for manifest in (None, "{", "[]", "{}", '{"assets/news/x.jpg": {"widths": [160]}}'):
            with self.subTest(manifest=manifest):
                if manifest:
                    self.write_manifest(manifest)
                for image in self.covers(article):
                    self.assertFalse({"srcset", "sizes", "style", "data-sumu"} & set(image.attrs))
                    self.assertTrue(image["src"].startswith("/assets/news/x"))

    def test_uploaded_cover_is_light_in_the_list_and_in_the_article(self):
        with self.captureOnCommitCallbacks(execute=True):
            article = self.article(cover_image=self.upload(data=picture_bytes((1500, 1000))), cover_alt="Kansi")
            article.save_revision().publish()
        for image in self.covers(article):
            self.assertIn(" 1500w", image["srcset"])
            self.assertIn("--sumu:url(data:image/svg+xml", image["style"])
            self.assertNotIn("original_images", str(image))


class StaticNewsTests(TestCase):
    def test_sizes_are_the_same_as_on_the_static_news_pages(self):
        root = Path(settings.SITE_SOURCE_ROOT)
        read = lambda name: BeautifulSoup((root / name).read_text(encoding="utf-8"), "html.parser")
        if not read("ajankohtaista.html").select_one("img.news-thumbnail[data-sumu]"):
            self.skipTest("The static pages have no light sizes yet.")
        names = ("srcset", "sizes", "style", "loading", "fetchpriority", "src")
        look = lambda image: {name: image.get(name) for name in names}
        home = Page.objects.get(depth=1).add_child(instance=LegacyPage(title="Etusivu", slug="static-home", source_file="index.html"))
        news = home.add_child(instance=LegacyPage(title="Ajankohtaista", slug="ajankohtaista", source_file="ajankohtaista.html"))
        for number, path in enumerate(sorted(root.glob("uutinen-*.html"))):
            page = read(path.name)
            root_relative_assets(page)
            expected = page.select_one(".news-article-figure img")
            article = news.add_child(instance=ArticlePage(title=path.stem, slug=path.stem, intro="x", body="<p>x</p>", legacy_file=path.name, publication_date=date.fromisoformat(page.select_one("time")["datetime"]), cover_asset=expected["src"].lstrip("/")))
            with self.subTest(page=path.name):
                shown = BeautifulSoup(render_article(article), "html.parser").select_one(".news-article-figure img")
                self.assertEqual(look(shown), look(expected))
        listed = {}
        for name in ("ajankohtaista.html", "uutiset-2.html", "uutiset-3.html", "uutiset-4.html"):
            page = read(name)
            root_relative_assets(page)
            listed |= {image["src"]: image for image in page.select("img.news-thumbnail")}
        for number in range(1, 5):
            page = BeautifulSoup(render_legacy(news, RequestFactory().get("/", {"page": number})), "html.parser")
            for image in page.select("img.news-thumbnail"):
                with self.subTest(image=image["src"]):
                    self.assertEqual({name: image.get(name) for name in names[:3]}, {name: listed[image["src"]].get(name) for name in names[:3]})


class DeliveryTests(SimpleTestCase):
    def test_sizes_attribute_grows_with_the_shape(self):
        self.assertEqual(widened("(max-width: 560px) 45vw, (max-width: 1100px) 24vw, 220px", 1.5), "(max-width: 560px) 67.5vw, (max-width: 1100px) 36vw, 330px")
        self.assertEqual(widened("(max-width: 860px) calc(100vw - 40px), min(90vw, 300px)", 2), "(max-width: 860px) calc(calc(100vw - 40px) * 2), calc(min(90vw, 300px) * 2)")
        self.assertEqual(widened("auto, 300px", 2), "auto, 600px")

    @override_settings(ALLOWED_HOSTS=["testserver"])
    def test_ready_sizes_are_served_like_the_other_files(self):
        with TemporaryDirectory() as folder, override_settings(PROJECT_ROOT=Path(folder)):
            target = Path(folder) / "assets/koot/news"
            target.mkdir(parents=True)
            (target / "x-480.webp").write_bytes(picture_bytes((480, 320), kind="WEBP"))
            response = self.client.get("/assets/koot/news/x-480.webp")
            self.assertEqual((response.status_code, response["Content-Type"], response["Cache-Control"]), (200, "image/webp", "public, max-age=86400, stale-while-revalidate=2592000"))
            response.close()
