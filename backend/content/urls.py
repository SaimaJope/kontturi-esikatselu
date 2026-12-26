from django.urls import path, re_path
from . import contact, demo, old_site, seo, views

urlpatterns = [
    path("__demo/version", demo.version, name="content_demo_version"),
    path("", views.home, name="content_home"),
    path("site-data.js", views.site_data, name="content_site_data"),
    path("sitemap.xml", seo.sitemap, name="content_sitemap"),
    path("yhteydenotto/laheta", contact.send, name="content_contact_send"),
    re_path(r"^(?P<section>" + "|".join(old_site.SECTIONS) + r")(?:/(?P<slug>[a-z0-9-]+)(?:/[a-z0-9/-]*)?)?/?$", old_site.redirect_old_address, name="content_old_address"),
    path("<slug:filename>.html", views.legacy_page, name="content_legacy_page"),
]
