// AI card: the three analysis engines and the offline switch, with their defaults.
import { Card, T } from './card.mjs';

const c = new Card({
  title: 'TestLookup: use AI on your terms',
  desc: 'Social card. Headline: Use AI on your terms. Supporting line: Works with no model. A local model by default. Offline mode is on by default. A panel lists the three analysis engines: the rules engine, which needs no model; the ML classifier, trained on your instance; and the language model, which is optional and local by default. Below them, the Offline mode switch is on, marked on by default.',
});
const p = c.frame({
  headline: ['Use AI on', 'your terms'],
  accent: 'your terms',
  support: 'Works with no model. A local model by default. Offline mode is on by default.',
});
const top = c.panelTitle(p, 'Analysis engines');

const engines = [
  ['Rules engine', 'Needs no model', true],
  ['ML classifier', 'Trained on your instance', true],
  ['Language model', 'Optional, local by default', false],
];
const rowH = 84;
engines.forEach(([name, note, solid], i) => {
  const y = top + i * rowH;
  if (i) c.line(p.left, y, p.right, y);
  // A filled dot for an engine that needs no language model, a ring for the optional one.
  if (solid) c.dot(p.left + 7, y + 26, 7, T.accent);
  else c.raw(`<circle cx="${p.left + 7}" cy="${y + 26}" r="6" fill="none" stroke="${T.accent}" stroke-width="2"/>`);
  c.text(p.left + 30, y + 33, name, { weight: 600, maxW: p.inner - 30 });
  c.text(p.left + 30, y + 61, note, { fill: T.muted, maxW: p.inner - 30 });
});

// The Offline switch, on.
const by = top + engines.length * rowH;
c.line(p.x, by, p.x + p.w, by);
const cy = by + (p.y + p.h - by) / 2;
c.text(p.left, cy - 4, 'Offline mode', { weight: 600, maxW: p.inner - 80 });
c.text(p.left, cy + 24, 'On by default', { fill: T.muted, maxW: p.inner - 80 });
c.rect(p.right - 56, cy - 15, 56, 30, { fill: T.accent, r: 15 });
c.dot(p.right - 15, cy, 11, '#ffffff');
c.save('social-card-ai');
