import json
import re
from django.http import Http404, HttpResponse, HttpResponsePermanentRedirect
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_safe
from .models import ArticlePage, LegacyPage, Office, Person, SiteProfile
from .pictures import uploaded_picture
from .rendering import cached_page, render_failure, render_legacy


@require_safe
def home(request):
    page = get_object_or_404(LegacyPage.objects.live().public(), source_file="index.html")
    return page.serve(request)


@require_safe
def legacy_page(request, filename):
    archive = re.fullmatch(r"uutiset-([2-9])", filename)
    if archive:  # Page addresses of the static news archive.
        return HttpResponsePermanentRedirect("/ajankohtaista.html?page=" + archive[1])
    source = filename + ".html"
    page = LegacyPage.objects.live().public().filter(source_file=source).first()
    if page is None:
        page = ArticlePage.objects.live().public().filter(legacy_file=source).first()
    if page is None:
        raise Http404
    return page.serve(request)


@require_safe
def site_data(request):
    people = [{"id": p.identifier, "name": p.name, "role": p.role, "phone": p.phone, "tel": p.tel, "email": p.email, "slug": p.profile_slug, "topic": p.topic, "image": p.original.get("image", ""), "imageUrl": uploaded_picture(p.image)["src"] if p.image else None} for p in Person.objects.select_related("image").prefetch_related("image__renditions")]
    offices = [{"id": o.identifier, "name": o.name, "street": o.street, "postal": o.postal, "phone": o.phone, "tel": o.tel, "hours": o.hours} for o in Office.objects.all()]
    profile = SiteProfile.objects.first()
    site = {"name": profile.name, "email": profile.email, "onCallPhone": profile.on_call_phone, "onCallTel": profile.on_call_tel} if profile else {}
    def encode(value):
        return json.dumps(value, ensure_ascii=True).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    response = HttpResponse(f"export const people = {encode(people)};\nexport const offices = {encode(offices)};\nexport const site = {encode(site)};\n", content_type="text/javascript; charset=utf-8")
    response["Cache-Control"] = "no-cache"
    return response


def _plain_error(text, status):
    return HttpResponse(text, status=status, content_type="text/plain; charset=utf-8")


def not_found(request, exception=None):
    """The firm's own page in Finnish. A missing file gets one line."""
    if re.search(r"\.(?!html$)[a-zA-Z0-9]{1,6}$", request.path):
        return _plain_error("Tiedostoa ei löytynyt.", 404)
    try:
        page = LegacyPage.objects.live().public().filter(source_file="404.html").first()
        return HttpResponse(cached_page(render_legacy, page, request), status=404)
    except Exception:
        return _plain_error("Sivua ei löytynyt.", 404)


def server_error(request):
    """Must work without the database, which may be what has failed."""
    try:
        return HttpResponse(render_failure(), status=500)
    except Exception:
        return _plain_error("Sivustolla on häiriö. Yritä hetken kuluttua uudelleen.", 500)
