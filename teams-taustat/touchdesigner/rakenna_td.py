# Rakentaa Kontturin animoidun Kuulas-taustan TouchDesigneriin.
#
# Käyttö: aseta KANSIO osoittamaan tähän kansioon (jossa pohja.png, maski.png, paallys.png ja aallot.glsl)
# ja aja Textportissa:
#     exec(open(r'C:/polku/teams-taustat/touchdesigner/rakenna_td.py', encoding='utf-8').read())
# tai aja sama sisältö MCP-palvelimen Python-suorituksen kautta.
#
# Tulos /project1:ssä: kolme Movie File In TOPia -> GLSL TOP (kontturi_aallot) -> Null (kontturi_out)
# -> Movie File Out (kontturi_tallennus, tallennus pois päältä).
# Aaltojen vaihe on GLSL TOPin uniform uPhase = 0…1 kymmenessä sekunnissa.

KANSIO = r'C:/polku/teams-taustat/touchdesigner'
KOHDE = op('/project1')
KIERROS_S = 10


def tee(tyyppi, nimi, x, y):
    vanha = KOHDE.op(nimi)
    if vanha:
        vanha.destroy()
    o = KOHDE.create(tyyppi, nimi)
    o.nodeX, o.nodeY = x, y
    return o


kerrokset = []
for i, tiedosto in enumerate(['pohja.png', 'maski.png', 'paallys.png']):
    t = tee(moviefileinTOP, 'kontturi_' + tiedosto.split('.')[0], -600, -400 - i * 160)
    t.par.file = KANSIO + '/' + tiedosto
    kerrokset.append(t)

koodi = tee(textDAT, 'kontturi_aallot_glsl', -350, -900)
koodi.text = open(KANSIO + '/aallot.glsl', encoding='utf-8').read()

glsl = tee(glslTOP, 'kontturi_aallot', -350, -560)
glsl.par.pixeldat = koodi
glsl.par.outputresolution = 'custom'
glsl.par.resolutionw = 1920
glsl.par.resolutionh = 1080
for t in kerrokset:                       # järjestys = sTD2DInputs[0..2]
    t.outputConnectors[0].connect(glsl)

vaihe = '(absTime.seconds % {0}) / {0}'.format(KIERROS_S)
if hasattr(glsl.par, 'vec0name'):         # uudemmat versiot
    glsl.par.vec0name = 'uPhase'
    glsl.par.vec0valuex.expr = vaihe
else:                                     # vanhemmat versiot
    glsl.par.uniname0 = 'uPhase'
    glsl.par.value0x.expr = vaihe

ulos = tee(nullTOP, 'kontturi_out', -100, -560)
glsl.outputConnectors[0].connect(ulos)

tallennus = tee(moviefileoutTOP, 'kontturi_tallennus', 150, -560)
ulos.outputConnectors[0].connect(tallennus)
tallennus.par.file = KANSIO + '/kontturi-teams-kuulas-aallot.mp4'

ulos.viewer = True
print('Kontturi-tausta rakennettu:', ulos.path, '| GLSL-varoitukset:', glsl.warnings(), glsl.errors())
