// Renderöi Teams-taustat lahde.html:stä: node render.js
// Versioista 1–4 tehdään lisäksi vaakasuunnassa peilattu kopio kansioon peilattu/.
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const variants = { 1: 'vaalea', 2: 'kuulas', 3: 'syva-sininen', 4: 'musta', 5: 'abstrakti' };
const mirrored = ['1', '2', '3', '4'];

(async () => {
  fs.mkdirSync(path.join(__dirname, 'peilattu'), { recursive: true });
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, deviceScaleFactor: 1 });
  for (const [v, name] of Object.entries(variants)) {
    await page.goto('file://' + path.join(__dirname, 'lahde.html') + '?v=' + v);
    await page.screenshot({ path: path.join(__dirname, `kontturi-teams-${v}-${name}.png`) });
    if (mirrored.includes(v)) {
      await page.addStyleTag({ content: 'body{transform:scaleX(-1)}' });
      await page.screenshot({ path: path.join(__dirname, 'peilattu', `kontturi-teams-${v}-${name}-peilattu.png`) });
    }
  }
  await browser.close();
})();
