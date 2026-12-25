// Renders each social card SVG in this folder's parent to a 1200 x 630 PNG beside it.
// Needs Playwright with its Chromium, and the Inter and JetBrains Mono fonts installed.
//   NODE_PATH=frontend/node_modules node docs/product/launch/marketing/graphics/src/export-png.mjs
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { createRequire } from 'node:module';

const WIDTH = 1200; const HEIGHT = 630; const MAX_BYTES = 300 * 1000;

let chromium;
try {
  // require() also searches NODE_PATH, which import() does not.
  ({ chromium } = createRequire(import.meta.url)('playwright'));
} catch {
  console.error('Playwright is not installed where this script can find it.\nRun it with NODE_PATH set to a node_modules folder that has it, for example:\n  NODE_PATH=frontend/node_modules node docs/product/launch/marketing/graphics/src/export-png.mjs');
  process.exit(1);
}

const dir = new URL('../', import.meta.url);
const cards = readdirSync(dir).filter((f) => /^social-card-.*\.svg$/.test(f)).sort();
let browser;
try {
  browser = await chromium.launch();
} catch (e) {
  console.error(`Playwright could not start Chromium. Install it once with "npx playwright install chromium" where Playwright is installed.\n${String(e.message).split('\n')[0]}`);
  process.exit(1);
}
try {
  const page = await browser.newPage({ viewport: { width: WIDTH, height: HEIGHT }, deviceScaleFactor: 1 });
  for (const file of cards) {
    const out = new URL(file.replace(/\.svg$/, '.png'), dir).pathname;
    await page.setContent(`<body style="margin:0">${readFileSync(new URL(file, dir), 'utf8')}</body>`);
    await page.evaluate(() => document.fonts.ready);
    const box = await page.locator('svg').boundingBox();
    if (box.width !== WIDTH || box.height !== HEIGHT) throw new Error(`${file} is ${box.width} x ${box.height}, not ${WIDTH} x ${HEIGHT}`);
    await page.locator('svg').screenshot({ path: out });
    const bytes = statSync(out).size;
    console.log(`wrote ${out} (${WIDTH} x ${HEIGHT}, ${bytes} bytes)`);
    if (bytes > MAX_BYTES) { console.error(`${file}: the PNG is over ${MAX_BYTES} bytes`); process.exitCode = 1; }
  }
} finally {
  await browser.close();
}
