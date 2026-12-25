#!/usr/bin/env python3
"""Sivuston kuvien kokoversiot ja sumeat esikuvat.

    python3 tools/kuvat.py            tee kuvat, kuvat.json ja sivujen kuvamerkinnät
    python3 tools/kuvat.py --kuvat    vain assets/koot/**
    python3 tools/kuvat.py --sivut    vain sivujen srcset, sizes, data-sumu ja --sumu

Alkuperäiset kuvat jäävät paikoilleen. Jokaisesta sivuilla käytetystä kuvasta
tehdään assets/koot/<polku ilman päätettä>-<leveys>.webp, eikä kuvaa koskaan
suurenneta. Ajon voi toistaa: samoista kuvista syntyy samat tiedostot, ja
tarpeettomiksi jääneet kokoversiot poistetaan.

Uusi kuva: lisää tiedosto assets-kansioon ja <img src="..." width height alt>
sivulle, aja tämä komento. Tarvitsee Python 3:n ja Pillow'n (WebP, LittleCMS).
"""
import base64
import io
import json
import math
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from urllib.parse import quote

from PIL import Image, ImageCms, ImageFilter, ImageOps

JUURI = Path(__file__).resolve().parent.parent
KOOT = JUURI / 'assets' / 'koot'
MANIFESTI = KOOT / 'kuvat.json'
VERSIO = '20261225-1'
RASTERI = ('.png', '.jpg', '.jpeg', '.webp', '.gif')
ETUSIVU = 'assets/office-meeting-poster.webp'

# Sivulla näkyvä tiedosto on itsekin pienennös: versiot tehdään isoimmasta.
ISOIN = {
    'assets/tyotilanne-1100.webp': 'assets/tyotilanne.webp',
    'assets/yhteistyo-muistiinpanot-900.webp': 'assets/yhteistyo-muistiinpanot-1400.webp',
}

# ---------------------------------------------------------------- koot ja laatu

# Leveydet on valittu mitatuista kuvapaikoista: CSS-leveys x näytön tiheys (1, 2 ja 3).
# Selain ottaa pienimmän version, joka riittää, joten portaat ovat juuri näiden yläpuolella.
# Suurin versio on alkuperäisen kokoinen, ellei kuva näy missään niin isona.
LEVEYDET = {
    'irti': (480, 640, 880, 1100),
    'henkilo': (240, 360, 480, 600, 720),
    'uutinen': (160, 200, 300, 420, 640, 800, 960, 1080, 1200),
    'leveä uutinen': (160, 200, 300, 420, 640, 800, 960, 1080, 1200, 1800),
    'logo': (200, 400, 600),
    'valokuva': (480, 640, 820, 1080, 1440, 1800),
    'etusivu': (640, 960, 1280),
}
# Valokuvat ja piirrokset, joissa on tekstiä, sekä tasaväriset merkit ja logot.
TEKSTI = re.compile(r'news-(sovittelun|oikeusjaksaa|cloudian)')
MERKKI = re.compile(r'assets/partners/|news-(perintoviikot|yhteistyo-koillismaan)')
# Puhelimessa etusivun kuvasta näkyy vain keskiosa tumman pinnan alla: täysi
# tarkkuus, mutta vain näkyvä kaistale. {sivu: (rajauksen leveys, ikkunan enimmäisleveys)}
PUHELINRAJAUS = {'index.html': (940, 440), 'in-english.html': (760, 480)}
# CSS-taustat. Liukuvärissä JPEG säilyttää hienon rakeen, WebP raidoittuisi.
TAUSTAT = {'assets/k-syva.jpg': (1600, 2560)}


def ryhma(src, w, h):
    if src.startswith('assets/news/'):
        return 'leveä uutinen' if w / h > 1.8 else 'uutinen'
    if src.startswith('assets/partners/'):
        return 'logo'
    if src.endswith('-irti.webp'):
        return 'irti'
    if src == ETUSIVU:
        return 'etusivu'
    return 'valokuva' if src in ISOIN else 'henkilo'


def leveydet(r, w, h):
    """Alkuperäistä selvästi pienemmät portaat ja itse alkuperäinen leveys."""
    portaat = LEVEYDET[r]
    valitut = [p for p in portaat if p <= 0.9 * w]
    if r in ('uutinen', 'leveä uutinen', 'valokuva'):
        valitut = [tasaleveys(p, h / w) for p in valitut]
    return valitut + [w] if w <= portaat[-1] * 1.12 else valitut


def tasaleveys(p, suhde):
    """Lähin leveys, jolla korkeus osuu lähes tasapikselille.

    Näiden kuvien korkeus tulee sivulla tiedoston kuvasuhteesta, joten pyöristys
    siirtäisi alla olevaa sisältöä pikselin murto-osan.
    """
    ehdokkaat = sorted(range(p - p // 60, p + p // 60 + 1), key=lambda w: abs(w - p))
    virheet = {w: abs(round(w * suhde) / (w * suhde) - 1) for w in ehdokkaat}
    return next((w for w in ehdokkaat if virheet[w] < 5e-5), min(ehdokkaat, key=virheet.get))


def avaa(polku):
    """Kuva oikein päin, sRGB-väreissä, RGB- tai RGBA-muodossa."""
    kuva = Image.open(polku)
    icc = kuva.info.get('icc_profile')
    lapikuultava = kuva.mode in ('RGBA', 'LA', 'PA') or 'transparency' in kuva.info
    kuva = ImageOps.exif_transpose(kuva)
    if icc and kuva.mode in ('RGB', 'RGBA', 'CMYK', 'L'):
        profiili = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        if 'srgb' not in ImageCms.getProfileDescription(profiili).lower():
            kuva = ImageCms.profileToProfile(
                kuva, profiili, ImageCms.createProfile('sRGB'),
                outputMode='RGBA' if lapikuultava else 'RGB')
    kuva = kuva.convert('RGBA' if lapikuultava else 'RGB')
    if lapikuultava and kuva.getchannel('A').getextrema()[0] == 255:
        kuva = kuva.convert('RGB')
    return kuva


def pienenna(kuva, w):
    if w == kuva.width:
        return kuva
    h = max(1, round(kuva.height * w / kuva.width))
    return kuva.resize((w, h), Image.Resampling.LANCZOS)


def siisti_alfa(kuva):
    """Irrotettujen kuvien taustaan jäänyt näkymätön utu (alle 4/255) pois: se vie turhaan tilaa."""
    if kuva.mode == 'RGBA':
        kuva = kuva.copy()
        kuva.putalpha(kuva.getchannel('A').point(lambda a: 0 if a < 4 else a))
    return kuva


def webp(kuva, **asetukset):
    puskuri = io.BytesIO()
    kuva.save(puskuri, 'WEBP', method=6, **asetukset)
    return puskuri.getvalue()


def pakkaa(kuva, src, r):
    """Silmin erottumaton laatu, tarkistettu alkuperäiseen verraten kasvoista, hiuksista ja teksteistä.

    Enintään 820 pikselin versiot näkyvät tavallisella tai kaksinkertaisella näytöllä
    pikseli pikselistä: laatu 88, jolloin myös kankaan kudos säilyy. Isommat menevät vain
    tiheille näytöille: laatu 85.
    """
    w, h = kuva.size
    if TEKSTI.search(src):
        return webp(kuva, quality=92, alpha_quality=100)
    if MERKKI.search(src):  # terävä reuna valkoisella: häviötön, ellei se paina kaksinkertaisesti
        haviollinen = webp(kuva, quality=92, alpha_quality=100)
        havioton = webp(kuva, lossless=True, quality=100)
        return havioton if len(havioton) <= 2 * len(haviollinen) else haviollinen
    if r == 'etusivu':  # aina tumman pinnan alla
        return webp(kuva, quality=80)
    if w <= 820:
        return webp(kuva, quality=88, alpha_quality=80)
    # Hyvin rakeinen tai kudottu pinta peittää pakkausjäljen: tiheällä näytöllä riittää vähempi.
    for laatu in (85, 82, 79):
        data = webp(kuva, quality=laatu, alpha_quality=80)
        if len(data) * 8 <= 1.2 * w * h:
            break
    return data


def sumu(kuva, logo=False):
    """Pieni sumea esikuva data-osoitteena (noin 1000–1500 merkkiä), läpinäkyvyys säilyy."""
    lapikuultava = kuva.mode == 'RGBA'
    for w, laatu, alfa in ((24, 60, 60), (24, 45, 40), (22, 35, 30), (20, 25, 20), (18, 10, 10)):
        if kuva.width < kuva.height:
            w = max(12, round(w * math.sqrt(kuva.width / kuva.height)))
        w = min(w, kuva.width)
        h = max(1, round(kuva.height * w / kuva.width))
        # Sumennetaan ennen viimeistä pienennystä: jyrkät reunat näkyisivät selaimessa ruutuina.
        pieni = kuva.convert('RGBa') if lapikuultava else kuva
        pieni = pieni.resize((4 * w, 4 * h), Image.Resampling.LANCZOS)
        if lapikuultava:
            # Tyhjää yläpuolelle, jotta kuvan yläreunaan ulottuva pää ei katkea suoraan viivaan.
            pieni = pieni.transform((4 * w, 4 * h + 12), Image.Transform.AFFINE, (1, 0, 0, 0, 1, -12))
        pieni = pieni.filter(ImageFilter.GaussianBlur(1.6))
        if lapikuultava:
            pieni = pieni.crop((0, 12, 4 * w, 4 * h + 12))
        pieni = pieni.resize((w, h), Image.Resampling.BOX)
        data = webp(pieni.convert('RGBA') if lapikuultava else pieni, quality=laatu, alpha_quality=alfa)
        uri = 'data:image/webp;base64,' + base64.b64encode(data).decode()
        if len(uri) < 520:
            break
    return pehmea(uri, w, h, lapikuultava or logo, logo)


def pehmea(uri, w, h, haipyy, logo):
    """Kääre, joka sumentaa esikuvan vasta näytön koossa: pelkkä venytetty pikkukuva näkyisi ruutuina."""
    korkeus = round(320 * h / w)
    # Reunalla sumennus haalistuisi. Peittävässä kuvassa läpinäkyvyys palautetaan täyteen.
    reunat = "<feColorMatrix values='1 0 0 0 0 0 1 0 0 0 0 0 1 0 0 0 0 0 99 0'/>"
    sisalto = f"<image width='320' height='{korkeus}' preserveAspectRatio='none' filter='url(#s)' href='{uri}'/>"
    if haipyy:
        # Irrotettu kuva häipyy tyhjään ylhäältä ja sivuilta, ettei sumennus katkea suoraan viivaan.
        # Alareuna jatkuu peilikuvana, koska vartalo jatkuu siellä kuvan reunaan asti. Logo häipyy joka puolelta.
        alas = korkeus - 7 if logo else korkeus + 60
        reunat = ""
        sisalto = (f"<filter id='r'><feGaussianBlur stdDeviation='3'/></filter>"
                   f"<mask id='m' maskUnits='userSpaceOnUse' x='0' y='0' width='320' height='{korkeus}'>"
                   f"<path d='M7 7H313V{alas}H7z' fill='#fff' filter='url(#r)'/></mask>"
                   f"<g mask='url(#m)'><g filter='url(#s)'><image id='i' width='320' height='{korkeus}' preserveAspectRatio='none' href='{uri}'/>"
                   f"<use href='#i' transform='matrix(1 0 0 -1 0 {2 * korkeus})'/></g></g>")
    svg = (f"<svg xmlns='http://www.w3.org/2000/svg' width='320' height='{korkeus}' viewBox='0 0 320 {korkeus}'>"
           f"<filter id='s' x='0' y='0' width='1' height='1' color-interpolation-filters='sRGB'><feGaussianBlur stdDeviation='9'/>{reunat}</filter>{sisalto}</svg>")
    return 'data:image/svg+xml,' + quote(svg, safe=":/=;,+")


def kasittele(src):
    lahde = JUURI / ISOIN.get(src, src)
    kuva = avaa(lahde)
    r = ryhma(src, *kuva.size)
    enintaan = lahde.stat().st_size
    versiot = {}
    # Isoimmasta pienimpään: versio ei saa painaa alkuperäistä enempää, ja kapeampi
    # jätetään pois, jos se ei ole seuraavaa ainakin kahdeksan prosenttia kevyempi.
    for w in reversed(leveydet(r, *kuva.size)):
        pieni = siisti_alfa(pienenna(kuva, w))
        data = pakkaa(pieni, src, r)
        laatu = 84
        while len(data) >= enintaan and laatu >= 68:
            data = webp(pieni, quality=laatu, alpha_quality=80)
            laatu -= 4
        if versiot and len(data) > 0.92 * len(versiot[min(versiot)]):
            continue
        versiot[w] = data
    runko = str(Path('assets/koot') / Path(src).relative_to('assets').with_suffix(''))
    tiedostot = {f'{runko}-{w}.webp': data for w, data in versiot.items()}
    if src == ETUSIVU:
        for leveys, _ in PUHELINRAJAUS.values():
            reuna = (kuva.width - leveys) // 2
            rajattu = kuva.crop((reuna, 0, reuna + leveys, kuva.height))
            tiedostot[f'{runko}-puhelin-{leveys}.webp'] = webp(rajattu, quality=64)
    return src, {'size': list(kuva.size), 'widths': sorted(versiot), 'blur': sumu(kuva, r == 'logo')}, tiedostot


def taustat():
    for src, koot in TAUSTAT.items():
        kuva = avaa(JUURI / src)
        for w in koot:
            puskuri = io.BytesIO()
            pienenna(kuva, w).save(puskuri, 'JPEG', quality=82, subsampling=2, optimize=True, progressive=True)
            yield f'assets/koot/{Path(src).stem}-{w}.jpg', puskuri.getvalue()


def kirjoita(polku, data):
    if not polku.exists() or polku.read_bytes() != data:
        polku.parent.mkdir(parents=True, exist_ok=True)
        polku.write_bytes(data)


def tee_kuvat():
    manifesti, valmiit = {}, dict(taustat())
    with ProcessPoolExecutor() as pooli:
        for src, tieto, tiedostot in pooli.map(kasittele, sivujen_kuvat()):
            manifesti[src] = tieto
            for nimi, data in tiedostot.items():
                if nimi in valmiit:
                    sys.exit(f'Kaksi kuvaa tuottaisi saman tiedoston {nimi}')
                valmiit[nimi] = data
    for nimi, data in valmiit.items():
        kirjoita(JUURI / nimi, data)
    kirjoita(MANIFESTI, (json.dumps(manifesti, ensure_ascii=False, indent=1) + '\n').encode())
    for vanha in [p for p in KOOT.rglob('*') if p.is_file() and p != MANIFESTI]:
        if vanha.relative_to(JUURI).as_posix() not in valmiit:
            vanha.unlink()
    print(f'{len(manifesti)} kuvaa, {len(valmiit)} tiedostoa, {sum(map(len, valmiit.values())) / 1e6:.1f} Mt')


# ------------------------------------------------------------- sivujen merkinnät

IMG = re.compile(r'<img\b[^>]*>')
ETUSIVUN_KUVA = re.compile(r'(?:<picture>\s*<source[^>]*>\s*)?(<img class="hero-poster"[^>]*>)(?:\s*</picture>)?')


def lue(tagi, nimi):
    osuma = re.search(rf'\s{nimi}="([^"]*)"', tagi)
    return osuma.group(1) if osuma else ''


def aseta(tagi, nimi, arvo):
    """Vaihtaa tai lisää attribuutin; None poistaa sen."""
    uusi = '' if arvo is None else f' {nimi}' if arvo is True else f' {nimi}="{arvo}"'
    vanha = re.compile(rf'\s{nimi}(?:="[^"]*")?(?=[\s>])')
    if vanha.search(tagi):
        return vanha.sub(lambda _: uusi, tagi, count=1)
    return tagi[:-1] + uusi + '>'


def avain(src):
    """x-thumb.jpg käyttää alkuperäisen x.jpg:n kokoja ja esikuvaa."""
    iso = re.sub(r'-thumb(\.\w+)$', r'\1', src)
    return iso if iso != src and (JUURI / iso).exists() else src


def on_sisaltokuva(tagi):
    """Rasterikuva, joka ei ole pelkkä koriste. Etusivun iso kuva lasketaan mukaan."""
    koriste = lue(tagi, 'aria-hidden') == 'true' and lue(tagi, 'class') != 'hero-poster'
    return lue(tagi, 'src').lower().endswith(RASTERI) and not koriste


def sivujen_kuvat():
    return sorted({avain(lue(tagi, 'src')) for sivu in JUURI.glob('*.html')
                   for tagi in IMG.findall(sivu.read_text('utf-8')) if on_sisaltokuva(tagi)})


def px(arvo):
    return f'{math.ceil(arvo - 0.05)}px'


def ikkunan_levyinen(leveys, raja):
    """Kuva on ikkunan levyinen (reunat 40 px), kunnes sen oma enimmäisleveys tulee vastaan."""
    if leveys <= 320:
        return f'(max-width: {raja}px) {px(leveys)}'
    if leveys + 40 >= raja:
        return f'(max-width: {raja}px) calc(100vw - 40px)'
    return f'(max-width: {math.ceil(leveys) + 40}px) calc(100vw - 40px), (max-width: {raja}px) {px(leveys)}'


def uutiskuvan_koko(suhde, w, levea):
    """Uutissivun kuva. CSS rajaa leveyden ja korkeuden (news.css, .news-article-figure).

    Arvo ei saa jäädä näkyvää leveyttä pienemmäksi: CSS:ssä on width:auto, joten
    selain ottaa kuvan luontaisen leveyden tästä. Enintään 300 pikseliä leveä kuva
    näytetään omassa koossaan.
    """
    if levea:
        return f'{ikkunan_levyinen(360 * suhde, 860)}, {px(min(900, 360 * suhde))}'
    oma = w if w <= 300 else math.inf
    return (f'{ikkunan_levyinen(min(oma, 420 * suhde), 860)}, (max-width: 1050px) 28vw, '
            f'{px(min(oma, 360, 520 * suhde))}')


def listakuvan_koko(suhde):
    """Uutislistan kuva: object-fit contain laatikossa 100 % x 210, 144 x 120 tai 192 x 144."""
    return (f'{ikkunan_levyinen(210 * suhde, 700)}, (max-width: 1050px) {px(min(144, 120 * suhde))}, '
            f'{px(min(192, 144 * suhde))}')


def logon_koko(src, suhde):
    """Yhteistyökumppanin logo: (korkeus leveällä, korkeus puhelimessa) tiedostosta partnerships.css."""
    iso, pieni = {'pko': (108, 86), 'uef': (98, 86), 'mtk': (84, 72), 'iba': (84, 72),
                  'muisti': (84, 72), 'sbl': (64, 60)}.get(Path(src).stem, (76, 66))
    return f'(max-width: 760px) {px(min(155, pieni * suhde))}, {px(min(190, iso * suhde))}'


# Työtilannekuva: sivu -> todellinen leveys, kun object-fit: cover rajaa kuvasta osan.
TYOTILANNE = {
    'index.html': '(max-width: 640px) calc(100vw - 40px), (max-width: 900px) 600px, (max-width: 1390px) 45vw, 624px',
    'index-tumma.html': '(max-width: 700px) calc(100vw - 40px), (max-width: 1240px) 40.5vw, 500px',
    'in-english.html': '(max-width: 520px) 478px, (max-width: 700px) 92vw, (max-width: 1000px) 703px, 816px',
    'palvelut.html': '(max-width: 700px) 1px, (max-width: 1000px) 475px, 541px',  # puhelimessa piilossa
    'toimisto.html': '(max-width: 640px) calc(100vw - 40px), (max-width: 1390px) 92vw, 1280px',
    'meille-toihin.html': '(max-width: 478px) 478px, (max-width: 701px) 100vw, (max-width: 835px) 835px, 100vw',
}


def koko(sivu, html, tagi, tieto):
    """Kuvan todellinen leveys sivulla CSS-pikseleinä (sizes)."""
    src, luokka = lue(tagi, 'src'), lue(tagi, 'class')
    w, h = tieto['size']
    if 'portrait-image' in luokka:
        k = 1.12 if 'portrait-tatu' in luokka else 1  # tämä kuva on kehystään leveämpi
        # 41vw on puhelimessa hieman alle todellisen (42,7vw): 480 pikselin versio
        # riittää 390 pisteen näytöllä, tarkkuus on silloin 2,9-kertainen.
        if sivu == 'asiantuntijat.html':
            portaat, loppu = ((400, 41), (700, 45), (1120, 29), (1390, 21.5)), 299
        elif sivu == 'index.html':
            portaat, loppu = ((1390, 29.3),), 405
        elif sivu == 'index-tumma.html':
            portaat, loppu = ((700, 92), (1390, 29.3)), 405
        else:
            portaat, loppu = ((400, 41), (560, 45), (860, 29.5), (1100, 21.6), (1390, 17.2)), 238
        return ', '.join([f'(max-width: {raja}px) {round(vw * k, 1):g}vw' for raja, vw in portaat] + [px(loppu * k)])
    if src.endswith('-irti.webp'):
        if 'profile-portrait--irti' in html:
            return '(max-width: 700px) 430px, (max-width: 900px) 460px, (max-width: 1120px) 540px, 640px'
        return '(max-width: 700px) 430px, (max-width: 900px) 470px, 580px'
    if luokka == 'news-thumbnail':
        return listakuvan_koko(w / h)
    if src.startswith('assets/news/'):
        return uutiskuvan_koko(w / h, w, 'news-story--wide' in html)
    if src.startswith('assets/partners/'):
        return logon_koko(src, w / h)
    if src == ETUSIVU:
        return '(max-width: 960px) 853px, (max-width: 1390px) 92vw, 1280px'
    if 'tyotilanne' in src and sivu in TYOTILANNE:
        return TYOTILANNE[sivu]
    if 'yhteistyo-muistiinpanot' in src:
        return '(max-width: 640px) calc(100vw - 40px), (max-width: 900px) 92vw, (max-width: 1390px) 41vw, 568px'
    sys.exit(f'{sivu}: kuvan {src} paikalle ei ole kokoa, lisää se funktioon koko()')


def merkitse(sivu, html, tagi, manifesti):
    if not on_sisaltokuva(tagi):
        return tagi
    nimi = avain(lue(tagi, 'src'))
    tieto = manifesti[nimi]
    runko = str(Path('assets/koot') / Path(nimi).relative_to('assets').with_suffix(''))
    tagi = aseta(tagi, 'srcset', ', '.join(f'{runko}-{w}.webp {w}w' for w in tieto['widths']))
    tagi = aseta(tagi, 'sizes', koko(sivu, html, tagi, tieto))
    tagi = aseta(tagi, 'data-sumu', True)
    tyyli = re.sub(r'--sumu:url\([^)]*\);?', '', lue(tagi, 'style')).rstrip('; ')
    return aseta(tagi, 'style', f'{tyyli};'.lstrip(';') + f'--sumu:url({tieto["blur"]})')


# Heti näkyvät kuvat: (sivut, kuvien luokka tai osa src:stä, montako heti, saako ensimmäinen etusijan)
HETI = (
    (r'asiantuntijat', 'portrait-image', 4, True),
    (r'ajankohtaista|uutiset-\d', 'news-thumbnail', 2, True),
    (r'uutinen-.*', 'assets/news/', 1, True),
    (r'meille-toihin', 'tyotilanne', 1, True),
    (r'yhteistyossa', 'muistiinpanot', 1, True),
    (r'index', 'tyotilanne', 1, False),
)


def heti_nakyvat(sivu, html):
    for sivut, tunniste, montako, etusija in HETI:
        if not re.fullmatch(sivut, sivu.removesuffix('.html')):
            continue
        laskuri = 0

        def muuta(osuma):
            nonlocal laskuri
            tagi = osuma.group()
            if tunniste not in lue(tagi, 'class') + ' ' + lue(tagi, 'src'):
                return tagi
            laskuri += 1
            if laskuri > montako:
                return tagi
            if lue(tagi, 'loading') == 'lazy':
                tagi = aseta(tagi, 'loading', 'eager')
            return aseta(tagi, 'fetchpriority', 'high') if etusija and laskuri == 1 else tagi
        html = IMG.sub(muuta, html)
    return html


def paan_merkinnat(html):
    """kuvat.css viimeiseksi tyylitiedostoksi ja kuvat.js ennen muita skriptejä."""
    html = re.sub(r'[ \t]*<link rel="stylesheet" href="kuvat\.css[^>]*>\n', '', html)
    html = re.sub(r'[ \t]*<script src="kuvat\.js[^>]*></script>\n', '', html)
    viimeinen = list(re.finditer(r'[ \t]*<link rel="stylesheet"[^>]*>\n', html))[-1]
    html = (html[:viimeinen.end()] + f'  <link rel="stylesheet" href="kuvat.css?v={VERSIO}">\n' + html[viimeinen.end():])
    return re.sub(r'([ \t]*<script src="app\.js)', lambda m: f'  <script src="kuvat.js?v={VERSIO}" type="module"></script>\n' + m[1], html, count=1)


def tee_sivut():
    manifesti = json.loads(MANIFESTI.read_text('utf-8'))
    for polku in sorted(JUURI.glob('*.html')):
        sivu, html = polku.name, polku.read_text('utf-8')
        if not any(map(on_sisaltokuva, IMG.findall(html))):
            continue
        html = IMG.sub(lambda m: merkitse(sivu, html, m.group(), manifesti), html)
        html = heti_nakyvat(sivu, html)
        # Video on näkymätön, kunnes se pyörii: poster lataisi saman kuvan toiseen kertaan.
        html = re.sub(r'(<video\b[^>]*) poster="[^"]*"', r'\1', html)
        if sivu in PUHELINRAJAUS:
            leveys, ikkuna = PUHELINRAJAUS[sivu]
            lahde = f'assets/koot/{Path(ETUSIVU).stem}-puhelin-{leveys}.webp'
            html = ETUSIVUN_KUVA.sub(
                lambda m: f'<picture><source media="(max-width: {ikkuna}px)" srcset="{lahde}">{m[1]}</picture>', html)
        kirjoita(polku, paan_merkinnat(html).encode())


if __name__ == '__main__':
    if '--sivut' not in sys.argv:
        tee_kuvat()
    if '--kuvat' not in sys.argv:
        tee_sivut()
