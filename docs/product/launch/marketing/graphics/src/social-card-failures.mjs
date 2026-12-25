// Failure analysis card: one failed test, six stored categories.
import { Card, T, tone } from './card.mjs';

const c = new Card({
  title: 'TestLookup: each failed test gets one of six categories',
  desc: 'Social card. Headline: Each failed test gets one of six categories. Supporting line: Rules and an ML classifier need no language model. Your corrections are reused. A panel shows a failed test and the six failure categories: Product Bug, Infrastructure, Test Data, Automation Defect, Flaky and Unknown, with Product Bug selected.',
});
const p = c.frame({
  headline: ['Each failed test', 'gets one of', 'six categories'],
  accent: 'six categories',
  support: 'Rules and an ML classifier need no language model. Your corrections are reused.',
});

// The failed test: a status dot, a placeholder for its name, and its status.
c.dot(p.left + 6, p.y + 42, 6, T.failed);
c.rect(p.left + 22, p.y + 37, 170, 10, { fill: T.borderLight, r: 5 });
c.chip(p.right, p.y + 23, 'Failed', { kind: 'failed', align: 'right' });
const top = p.y + 84;
c.line(p.x, top, p.x + p.w, top);

// The six stored categories, in the order the product lists them. The first is drawn as the chosen one.
c.text(p.left, top + 38, 'Failure category', { weight: 600, fill: T.secondary, maxW: p.inner });
const cats = ['Product Bug', 'Infrastructure', 'Test Data', 'Automation Defect', 'Flaky', 'Unknown'];
const gap = 10; const tw = (p.inner - gap) / 2; const th = 80; const gy = top + 58;
const chosen = tone('accent');
cats.forEach((name, i) => {
  const tx = p.left + (i % 2) * (tw + gap); const ty = gy + Math.floor(i / 2) * (th + gap);
  const on = i === 0;
  c.rect(tx, ty, tw, th, { fill: on ? chosen.fill : T.raised, stroke: on ? T.accent : T.border, r: 10 });
  const words = name.split(' ');
  // A two-word name goes on two lines when it is wider than its tile.
  const lines = c.width(name, on ? 600 : 400) > tw - 20 ? words : [name];
  lines.forEach((l, j) => c.text(tx + tw / 2, ty + th / 2 + 7 + (j - (lines.length - 1) / 2) * 26, l, { weight: on ? 600 : 400, fill: on ? T.text : T.secondary, anchor: 'middle', maxW: tw - 20 }));
});
c.save('social-card-failures');
