// Renderöi Teams-taustat lahde.html:stä: node render.js
const { chromium } = require('playwright');
const path = require('path');

const variants = { 1: 'vaalea', 2: 'kuulas', 3: 'syva-sininen', 4: 'musta', 5: 'abstrakti' };

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
  for (const [v, name] of Object.entries(variants)) {
    await page.goto('file://' + path.join(__dirname, 'lahde.html') + '?v=' + v);
    await page.screenshot({ path: path.join(__dirname, `kontturi-teams-${v}-${name}.png`) });
  }
  await browser.close();
})();
