from django.apps import AppConfig


class ContentConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "content"
    verbose_name = "Sivuston sisältö"

    def ready(self):
        from django.db.models.signals import post_save
        from wagtail.signals import page_published

        from .models import ArticlePage, LegacyPage, Person
        from .pictures import prepare_page, prepare_portrait

        page_published.connect(prepare_page, sender=LegacyPage)
        page_published.connect(prepare_page, sender=ArticlePage)
        post_save.connect(prepare_portrait, sender=Person)
