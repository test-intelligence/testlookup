// Launch card: the four parts of the one-line description, drawn as shapes.
import { Card, T, tone } from './card.mjs';

const c = new Card({
  title: 'TestLookup: know why tests failed, decide Go or No-Go',
  desc: 'Social card. Headline: Know why tests failed. Decide Go or No-Go. Supporting line: Open source, self-hosted, Apache-2.0. A panel shows four parts of the product as shapes: results as a bar of passed, failed and skipped tests, a failed test with the category Product Bug, a flaky test marked Quarantined, and the release gate with its Go and No-Go verdicts.',
});
const p = c.frame({
  headline: ['Know why tests', 'failed. Decide', 'Go or No-Go.'],
  accent: 'Go or No-Go.',
  support: 'Open source · Self-hosted · Apache-2.0',
});

// Results: a bar of result statuses with its legend. Shapes only, no figures.
// Flaky is a marker in the product, not a status, so it has its own row below.
c.text(p.left, p.y + 46, 'Results', { weight: 600, fill: T.secondary, maxW: p.inner });
const by = p.y + 64; const statuses = [['Passed', T.passed, 0.7], ['Failed', T.failed, 0.18], ['Skipped', T.skipped, 0.12]];
let sx = p.left; let lx = p.left;
statuses.forEach(([label, fill, share], i) => {
  const sw = Math.round(p.inner * share) - (i < statuses.length - 1 ? 4 : 0);
  c.rect(sx, by, sw, 12, { fill, r: 6 });
  sx += sw + 4;
  c.dot(lx + 6, by + 40, 6, fill);
  c.text(lx + 20, by + 47, label, { fill: T.muted });
  lx += 20 + c.width(label) + 28;
});
if (lx - 28 > p.right) c.problems.push('legend is wider than the panel');

// One row per finding: a status dot, a placeholder for the test name, and the product's own label.
const row = (y, label, kind, chip, nameW) => {
  c.line(p.x, y, p.x + p.w, y);
  c.text(p.left, y + 38, label, { weight: 600, fill: T.secondary, maxW: p.inner });
  c.dot(p.left + 6, y + 73, 6, tone(kind).hue);
  c.rect(p.left + 22, y + 68, nameW, 10, { fill: T.borderLight, r: 5 });
  c.chip(p.right, y + 54, chip, { kind, align: 'right' });
};
row(p.y + 132, 'Why it failed', 'failed', 'Product Bug', 150);
row(p.y + 240, 'Flaky tests', 'flaky', 'Quarantined', 120);

c.line(p.x, p.y + 348, p.x + p.w, p.y + 348);
c.text(p.left, p.y + 396, 'Release gate', { weight: 600, fill: T.secondary });
const ng = c.chip(p.right, p.y + 370, 'No-Go', { kind: 'failed', align: 'right' });
c.chip(p.right - ng - 10, p.y + 370, 'Go', { kind: 'passed', align: 'right' });
c.save('social-card-launch');
