// Tekee TouchDesigneria varten kolme kerrosta Kuulas-taustasta (../lahde.html?v=2): node tee-kerrokset.js
const { chromium } = require('playwright');
const path = require('path');

const layers = {
  // Pohjaliukuma ilman lasipintaa, logoa ja rakeisuutta (rakeisuus välkkyy videopakkauksessa).
  'pohja.png': { css: '.v2 .plane,.v2 .logo,.v2 .grain{display:none}' },
  // Maski: valkoinen = tumma puoli, musta = lasipinta.
  'maski.png': { css: '.v2{background:#fff!important}.v2 .plane{opacity:1!important;filter:brightness(0)}.v2 .logo,.v2 .grain{display:none}' },
  // Lasipinta ja logo läpinäkyvällä pohjalla.
  'paallys.png': { css: 'html,body,.v2{background:transparent!important}.v2 .grain{display:none}', transparent: true },
};

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
  for (const [file, { css, transparent }] of Object.entries(layers)) {
    await page.goto('file://' + path.join(__dirname, '..', 'lahde.html') + '?v=2');
    await page.addStyleTag({ content: css });
    await page.screenshot({ path: path.join(__dirname, file), omitBackground: !!transparent });
  }
  await browser.close();
})();
