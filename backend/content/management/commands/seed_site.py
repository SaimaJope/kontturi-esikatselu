import json
import re
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.files import File
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from wagtail.images import get_image_model
from wagtail.log_actions import log
from wagtail.models import Collection, Page, Site

from content.blocks import blocks_for
from content.layouts import layout_description, layout_images, layout_texts, layout_title, sync_page
from content.models import ArticlePage, ImportedAsset, LegacyBlock, LegacyImage, LegacyPage, LegacyText, Office, Person, SiteProfile
from content.pictures import prepare_used
from content.rendering import GUIDE_FILE, editable_images, source_document


class Command(BaseCommand):
    help = "Import the Kontturi site, or bring an imported site to the current layouts. Editorial changes are preserved."

    def add_arguments(self, parser):
        parser.add_argument("--hostname", default="localhost")
        parser.add_argument("--port", type=int, default=8000)

    @transaction.atomic
    def handle(self, *args, **options):
        self.root = Path(settings.SITE_SOURCE_ROOT).resolve()
        source = (self.root / "site-data.js").read_text(encoding="utf-8")
        imported = {}
        for key in ("people", "offices", "site"):
            match = re.search(r"export const " + key + r"\s*=\s*(.*?);", source, flags=re.S)
            if match is None:
                raise CommandError("Cannot read original site-data.js")
            imported[key] = json.loads(match.group(1))
        self.sort_people(imported["people"])
        for order, value in enumerate(imported["people"]):
            person, _ = Person.objects.get_or_create(identifier=value["id"], defaults={"name": value["name"], "role": value["role"], "phone": value["phone"], "tel": value["tel"], "email": value["email"], "profile_slug": value["slug"], "topic": value.get("topic", ""), "sort_order": order if self.original_order else Person.objects.count(), "original": value})
            self.follow_source(person, value, {"name": "name", "role": "role", "phone": "phone", "tel": "tel", "email": "email", "topic": "topic"})
        for value in imported["offices"]:
            office, _ = Office.objects.get_or_create(identifier=value["id"], defaults={key: value[key] for key in ("name", "street", "postal", "phone", "tel", "hours")} | {"hours_en": "Weekdays 10 am–4 pm, Finnish time" if value["id"] == "jyvaskyla" else "Weekdays 9 am–4 pm, Finnish time", "original": value})
            self.follow_source(office, value, {key: key for key in ("name", "street", "postal", "phone", "tel", "hours")})
        value = imported["site"]
        profile, _ = SiteProfile.objects.get_or_create(key="site", defaults={"name": value["name"], "email": value["email"], "on_call_phone": value["onCallPhone"], "on_call_tel": value["onCallTel"], "original": value})
        self.follow_source(profile, value, {"name": "name", "email": "email", "on_call_phone": "onCallPhone", "on_call_tel": "onCallTel"})
        self.shared_values = {str(v) for group in (imported["people"], imported["offices"], [imported["site"]]) for item in group for k, v in item.items() if k in {"name", "role", "phone", "tel", "email", "street", "postal", "hours", "onCallPhone", "onCallTel"}}
        self.portraits = tuple("assets/" + person.original["image"] for person in Person.objects.all() if person.original.get("image"))
        self.collection = Collection.objects.filter(name="Sivuston alkuperäiset kuvat").first()
        if self.collection is None:
            self.collection = Collection.get_first_root_node().add_child(name="Sivuston alkuperäiset kuvat")

        root_page = LegacyPage.objects.filter(source_file="index.html").first()
        if root_page is None:
            tree_root = Page.get_first_root_node()
            root_page = self.create_page(tree_root, "index.html", slug="kontturi", title="Etusivu")
        first_import = not LegacyPage.objects.filter(source_file="ajankohtaista.html").exists()
        created = 0
        for source_path in sorted(self.root.glob("*.html")):
            if source_path.name in {"index.html", GUIDE_FILE} or source_path.name.startswith(("uutinen-", "uutiset-")):
                continue
            if not LegacyPage.objects.filter(source_file=source_path.name).exists():
                self.create_page(root_page, source_path.name)
                created += 1

        news = LegacyPage.objects.get(source_file="ajankohtaista.html")
        if first_import:
            original = source_document(GUIDE_FILE)
            body = original.select_one(".article-body")
            for button in body.select(".button"):
                button.decompose()
            article = ArticlePage(title=original.h1.get_text(" ", strip=True), slug="ensimmainen-yhteydenotto", intro=original.select_one(".page-lead").get_text(" ", strip=True), body="".join(str(node) for node in body.contents), category="Asioinnin tueksi", legacy_file=GUIDE_FILE, publication_date=None, search_description="Näin aloitat keskustelun asianajotoimiston kanssa.")
            image = self.import_image("assets/tyotilanne-1100.webp")
            if image:
                article.cover_image = image
                article.cover_alt = "Kontturi & Co:n asiantuntijat keskustelevat toimiston neuvottelutilassa."
            news.add_child(instance=article)
            article.save_revision().publish()
        self.import_news(news)
        lost = 0
        for page in LegacyPage.objects.all():
            for original, value in sync_page(page, self.shared_values, self.portraits):
                lost += 1
                log(instance=page, action="content.layout_text_removed", data={"original": original, "value": value})
                self.stdout.write(self.style.WARNING(f"Edit without a place in the new layout, kept in the page history: {page.source_file} | {original[:80]!r} | {value[:200]!r}"))
        site = Site.objects.filter(is_default_site=True).first()
        if site is None:
            Site.objects.create(hostname=options["hostname"], port=options["port"], site_name="Kontturi & Co", root_page=root_page, is_default_site=True)
        elif site.root_page_id != root_page.pk:
            site.root_page = root_page
            site.hostname = options["hostname"]
            site.port = options["port"]
            site.site_name = "Kontturi & Co"
            site.save()
        self.stdout.write(self.style.SUCCESS(f"Kontturi ready: {LegacyPage.objects.count()} pages, {ArticlePage.objects.count()} articles, {Person.objects.count()} experts, {Office.objects.count()} offices. Existing edits preserved. ({created} new child pages, {lost} edits without a place.)"))
        transaction.on_commit(self.prepare_pictures)

    def prepare_pictures(self):
        """Light sizes for pictures uploaded before this version. The site opens after this, so not too many at once."""
        left = prepare_used(seconds=120)
        if left:
            self.stdout.write(self.style.WARNING(f"{left} uploaded pictures are still shown as the original file. Run seed_site again to make their sizes."))

    def sort_people(self, source):
        """Follow the order of the source only if no editor has changed it."""
        people = list(Person.objects.order_by("sort_order", "name"))
        known = [value["id"] for value in source if any(person.identifier == value["id"] for person in people)]
        self.original_order = [person.identifier for person in people if person.identifier in known] == known
        if self.original_order:
            for order, value in enumerate(source):
                Person.objects.filter(identifier=value["id"]).exclude(sort_order=order).update(sort_order=order)

    def follow_source(self, record, value, fields):
        """Update shared details that nobody has edited; edited ones stay."""
        if record.original == value:
            return
        for field, key in fields.items():
            if key in value and getattr(record, field) == record.original.get(key, ""):
                setattr(record, field, value[key])
        record.original = value
        record.save()

    def import_news(self, parent):
        for path in sorted(self.root.glob("uutinen-*.html")):
            # Remember the import itself, so a news item deleted by an editor
            # does not come back when the site is updated.
            _, first_time = ImportedAsset.objects.get_or_create(source=path.name)
            if not first_time:
                continue
            soup = source_document(path.name)
            copy = soup.select_one(".news-story-copy")
            source = copy.select_one(".news-article-source").extract()
            link = source.select_one("p a")
            image = soup.select_one(".news-article-figure img")
            article = ArticlePage(
                title=soup.h1.get_text(" ", strip=True), slug=path.stem.removeprefix("uutinen-"),
                intro=soup.select_one(".page-lead").get_text(" ", strip=True),
                body="".join(str(node) for node in copy.contents).strip(), legacy_file=path.name,
                publication_date=date.fromisoformat(soup.select_one("time")["datetime"]),
                source_url=link["href"] if link else "", search_description=layout_description(soup),
                cover_asset=image["src"] if image else "", cover_alt=image.get("alt", "") if image else "")
            parent.add_child(instance=article)
            article.save_revision().publish()

    def create_page(self, parent, source_file, slug=None, title=None):
        soup = source_document(source_file)
        page = LegacyPage(title=title or layout_title(source_file, soup), slug=slug or Path(source_file).stem, source_file=source_file, search_description=layout_description(soup))
        parent.add_child(instance=page)
        for row in layout_texts(soup, self.shared_values):
            page.texts.add(LegacyText(**row))
        for order, (key, _selector, label, default) in enumerate(blocks_for(source_file)):
            page.blocks.add(LegacyBlock(key=key, label=label, visible=default, sort_order=order))
        for image in editable_images(soup):
            self.import_image(image["src"])
        for row in layout_images(soup, self.portraits):
            page.images.add(LegacyImage(**row))
        page.save_revision().publish()
        return page

    def import_image(self, relative):
        if not relative.startswith("assets/"):
            return None
        path = (self.root / relative).resolve()
        assets = (self.root / "assets").resolve()
        if not path.is_relative_to(assets) or path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"} or not path.is_file():
            return None
        imported = ImportedAsset.objects.filter(source=relative).select_related("image").first()
        if imported:
            return imported.image
        Image = get_image_model()
        with path.open("rb") as handle:
            image = Image(title=path.stem.replace("-", " ").capitalize(), collection=self.collection)
            image.file.save(path.name, File(handle), save=False)
            image.save()
        ImportedAsset.objects.create(source=relative, image=image)
        return image
