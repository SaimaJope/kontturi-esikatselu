"""The public contact form. The message goes to the office by email and is not stored."""
import logging

from django import forms
from django.conf import settings
from django.core.cache import cache
from django.core.mail import EmailMessage
from django.http import Http404, JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.http import require_POST

from .models import Office, SiteProfile

logger = logging.getLogger(__name__)
MESSAGES_PER_HOUR = 60  # For the whole site, so a flood cannot fill the mailbox.

TOPICS = {
    "immateriaali": "Immateriaalioikeus", "insolvenssi": "Insolvenssioikeus", "hankinnat": "Julkiset hankinnat",
    "kiinteistot": "Kiinteistöt ja rakentaminen", "kunta": "Kuntaoikeus", "perhe": "Perhe ja perintö",
    "rikos": "Rikosoikeus", "sopimus": "Sopimusoikeus", "tietosuoja": "Tietosuoja-asiat",
    "tyo": "Työ- ja virkamiesoikeus", "yhdistys": "Yhdistys- ja säätiöoikeus", "ymparisto": "Ympäristöoikeus",
    "yritys": "Yritysjuridiikka", "muu": "Muu asia / en ole varma",
}


class ContactForm(forms.Form):
    topic = forms.ChoiceField(choices=list(TOPICS.items()))
    message = forms.CharField(max_length=2000)
    name = forms.CharField(max_length=120)
    email = forms.EmailField(max_length=160)
    phone = forms.CharField(max_length=40, required=False)
    office = forms.CharField(max_length=60, required=False)
    website = forms.CharField(required=False)  # Hidden from people, filled in by robots.

    def clean_name(self):
        return " ".join(self.cleaned_data["name"].split())

    def clean_phone(self):
        return " ".join(self.cleaned_data["phone"].split())


def recipient():
    profile = SiteProfile.objects.first()
    return settings.CONTACT_RECIPIENT or (profile.email if profile else "")


def compose(data):
    office = Office.objects.filter(identifier=data["office"]).first()
    office_name = office.name if office else "Ei toivetta"
    topic = TOPICS[data["topic"]]
    body = "\n".join([
        "Uusi yhteydenottopyyntö verkkosivuilta.", "",
        f"Aihe: {topic}", f"Toimipaikka: {office_name}", f"Nimi: {data['name']}",
        f"Sähköposti: {data['email']}", f"Puhelin: {data['phone'] or '-'}", "",
        "Viesti:", data["message"], "",
        "Vastaa tähän viestiin, niin vastaus menee suoraan lähettäjälle.",
    ])
    # The sender's name stays out of the subject, which is shown in notifications.
    return EmailMessage(subject=f"Yhteydenottopyyntö: {topic} ({office_name})", body=body, to=[recipient()], reply_to=[data["email"]])


@require_POST
def send(request):
    if not settings.CONTACT_FORM_ENABLED or not recipient():
        raise Http404
    form = ContactForm(request.POST)
    if not form.is_valid():
        return JsonResponse({"ok": False, "fields": list(form.errors)}, status=400)
    if form.cleaned_data["website"]:
        return JsonResponse({"ok": True})
    cache.add("contact-form-count", 0, 3600)
    if cache.incr("contact-form-count") > MESSAGES_PER_HOUR:
        logger.warning("Contact form: hourly limit reached.")
        return JsonResponse({"ok": False}, status=429)
    try:
        compose(form.cleaned_data).send()
    except Exception as error:  # The visitor is told to call or write instead.
        logger.error("Contact form: sending failed (%s).", type(error).__name__)
        return JsonResponse({"ok": False}, status=502)
    return JsonResponse({"ok": True})


def prepare_contact_form(soup, request):
    """Turn the preview form of the layout into a sending form, when enabled."""
    form = soup.select_one("#contact-form")
    if form is None or request is None or not settings.CONTACT_FORM_ENABLED or not recipient():
        return
    form["data-send-to"] = "/yhteydenotto/laheta"
    form["data-csrf"] = get_token(request)
    form.attrs.pop("aria-describedby", None)
    for node in soup.select(".demo-label, #demo-notice"):
        node.decompose()
    button = form.select_one('button[type="submit"]')
    button.contents[0].replace_with("Lähetä viesti ")
    trap = soup.new_tag("input", id="website", type="text", tabindex="-1", autocomplete="off", hidden="")
    trap["aria-hidden"] = "true"
    form.append(trap)
