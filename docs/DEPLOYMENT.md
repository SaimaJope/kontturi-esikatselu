# Deploying the CMS

The local demonstration is ready to run without paid accounts. Production is a
separate deployment: GitHub Pages cannot run a Python CMS or a database.

For the requested free persistent demonstration, use
[the Render Free + Neon Free guide](FREE_HOSTING.fi.md). Its `staging` mode
keeps password-only demo login while requiring HTTPS, PostgreSQL and external
object storage. The production guidance below is separate; do not provision
paid services for the free demonstration.

Use a managed application host with an EU region, managed PostgreSQL and a
persistent private media volume. The included Dockerfile runs as a non-root user
and serves WSGI with Waitress. A hosting provider must terminate HTTPS and forward
requests to port 8000. Select a service whose backup, patching and availability
terms meet the firm's needs. No service has been purchased or provisioned.

## Temporary shared demonstration

Run `start-shareable-demo.ps1` and use the current links it prints. The Windows
supervisor requests prevention of automatic idle sleep only while it runs;
stopping it releases the request, without changing system power settings or
keeping the screen on. The launcher warns if this request is unavailable, and
`scripts/share_demo.py --status` reports `idle_sleep_prevention_active`.

Keep the PC online and its lid open: this does not prevent manual sleep, lid
closure, shutdown or network loss. Those can invalidate the temporary tunnel.
If the public link stays unavailable after reconnecting, run
`stop-shareable-demo.ps1`, then `start-shareable-demo.ps1`, and share the new URL.
Saved content and accounts remain. A permanent host is needed for availability
independent of this PC; an idle-sleep request is not an uptime guarantee.

## Configuration

1. Create managed PostgreSQL with TLS and automated encrypted backups.
2. Mount a persistent writable media volume at `/var/lib/kontturi/media`. Do not
   rely on an ephemeral application filesystem for uploads.
3. Set production environment variables from `.env.example` using the host's
   secret manager. Generate `DJANGO_SECRET_KEY` with a cryptographically secure
   random generator. Do not reuse the local demo secret or account.
4. Set exact allowed hosts and HTTPS CSRF origins. Enable `TRUST_HTTPS_PROXY=1`
   only if the proxy strips client-supplied forwarded headers and supplies its
   own `X-Forwarded-Proto`. Configure Waitress/proxy trusted-header handling as
   appropriate for the host, and verify an HTTPS request is recognized as secure.
   Never trust all internet clients as proxies.
5. Run `python manage.py migrate --noinput`, `python manage.py seed_site`, and
   `python manage.py setup_roles`, and `python manage.py createsuperuser` from `backend/`. Import uses the checked-in
   public site content, not the local database. For moving edited demo content,
   plan a controlled database/media migration rather than rerunning the seed.
6. Run `python manage.py check --deploy`. Start the application and verify HTTPS,
   secure cookies, login, MFA, image upload, draft preview, publishing and rollback.
7. Create individual staff users. Assign the editor group for drafts and the
   publisher group for publication; reserve superuser access for the designated
   site owner and maintainers. Every
   admin session must complete MFA, including superusers.
8. Configure SMTP if editorial workflow notifications are needed. Password reset
   by email is disabled; maintainers can use Django's `changepassword` command.
9. Keep `INDEX_SITE=0` on staging. Approve the final content, production domain,
   redirects and privacy links before enabling indexing and switching DNS.

## Operations

- Put rate limits at the hosting edge on `/account/` and `/admin/` as well as the
  application's database-backed failed-password protection. Only trust client IP
  metadata from the hosting ingress. The application ignores user-supplied
  `X-Forwarded-For` values.
- Back up PostgreSQL and the media volume together, encrypted and with restricted
  access. Set retention with the owner and test a restore into an isolated staging
  environment. Revision history is not a database backup.
- Apply supported Django, Wagtail and dependency security updates. Re-run tests
  and review security advisories before deploying updates.
- Monitor failed logins, application errors, uptime, disk capacity and backup
  failures. Avoid logging request bodies, passwords or OTP secrets.
- HSTS applies to the application hostname after HTTPS is enabled; it does not
  preload or force unrelated subdomains.
- Remove departing staff promptly. Keep two separately secured maintenance
  accounts and documented offline recovery procedures.

The original `.html` URLs remain available. Do not invent old-site redirects:
obtain the actual old URL list and configure approved mappings in Wagtail's
redirects UI or at the hosting edge before domain migration. An `INDEX_SITE=1`
deployment still needs a content/SEO review; this demo does not claim to complete
the whole live-site migration.

## Sivupohjan päivittäminen, kun sisältöä on jo muokattu

`start_render.py` ajaa käynnistyksessä migraatiot ja komennon `seed_site`. Komento tuo uudet sivut, henkilöt ja uutiset ja siirtää tallennetut muokkaukset uuteen sivupohjaan:

- Muokattu teksti tai kuva seuraa omaa kohtaansa, vaikka sivulle tulee tai siltä poistuu muuta. Sama koskee julkaisematonta luonnosta.
- Muokkaamaton kohta saa sivupohjan uuden tekstin.
- Jos muokattu kohta on poistunut sivupohjasta, teksti jää näkyviin sivun historiaan ja komennon tulosteeseen. Sitä ei koskaan näytetä väärässä paikassa.
- Yhteystiedot päivittyvät vain, jos niitä ei ole muokattu. Poistettu uutinen ei palaa.

Ota tietokannasta varmuuskopio ennen päivitystä.

## Julkaisupäivä: verkkotunnus, vanhat osoitteet ja lomake

- `CMS_BASE_URL` on sivuston lopullinen osoite, esimerkiksi `https://kontturi.fi`. Siitä muodostuvat hakukoneille annettavat osoitteet ja `/sitemap.xml`.
- `CANONICAL_HOST` on sama osoite ilman `https://`-alkua. Muut verkkotunnukset lisätään `DJANGO_ALLOWED_HOSTS`-asetukseen, ja ne ohjautuvat tähän.
- `INDEX_SITE=1` avaa sivuston hakukoneille. Sitä ennen sivut ovat piilossa hauilta.
- Vanhan asianajotoimisto.com-sivuston osoitteet ohjautuvat uusille sivuille (`content/old_site.py`). Vanhan uutisen osoite löytyy uutisen kentästä "Alkuperäinen lähde", joten älä tyhjennä sitä.
- Tietosuojaseloste on vielä vanhalla sivustolla. Se tarvitsee oman sivun ennen verkkotunnuksen vaihtoa, tai linkki katkeaa.
- Sivut `yritysjuristi.html` ja `osuuskaupan-asiakasomistaja.html` linkittävät asiakkaiden kirjautumiseen vanhalla sivustolla. Kysy Kontturilta, ovatko ne käytössä, ja siirrä vanha sivusto tarvittaessa omaan osoitteeseen ennen verkkotunnuksen vaihtoa.
- Verkkotunnuksista muutetaan vain A- tai CNAME-tietue (pääosoite ja www). Nimipalvelimiin, MX- ja TXT-tietueisiin ei kosketa, koska sähköposti kulkee niiden kautta.
- Lomake lähettää, kun `CONTACT_FORM=1` ja `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` sekä `DEFAULT_FROM_EMAIL` on annettu. Viestit menevät sivuston yleiseen sähköpostiin. Kokeile ensin omalla osoitteella: `CONTACT_RECIPIENT`.

## Nopeus

Julkaistut sivut pidetään palvelimen muistissa ja vaihtuvat heti, kun jotain julkaistaan (`cached_page`). Lomakesivua ei pidetä muistissa, koska jokaisella kävijällä on oma tunnisteensa. Kuvan lisääminen puhelimesta voi viedä hetkellisesti noin 400 Mt muistia, joten 512 Mt on pienin mahdollinen palvelin.

## Varmuuskopio ja palautus

Palvelimen oma varmuuskopio ei yksin riitä. Ota lisäksi oma kopio kuukausittain ja aina ennen päivitystä, samoilla ympäristömuuttujilla kuin sivustolla:

```
python scripts/backup.py save kontturi-2027-01-18.zip
python scripts/backup.py restore kontturi-2027-01-18.zip
```

Kopiossa ovat tietokanta ja kuvat. Se sisältää myös käyttäjätilit, joten säilytä se salattuna. Palautus toimii vain tyhjään tietokantaan. Kokeile palautus ennen julkaisua ja sen jälkeen puolivuosittain.
