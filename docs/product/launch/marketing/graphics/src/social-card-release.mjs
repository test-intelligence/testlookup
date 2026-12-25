// Release card: the three verdicts of the release gate and the exit code the CLI gives for each.
import { Card, T } from './card.mjs';

const c = new Card({
  title: 'TestLookup: a Go or No-Go for each release',
  desc: 'Social card. Headline: A Go or No-Go for each release. Supporting line: A fixed rule, a stored verdict, and an exit code for your pipeline. A panel titled Release gate lists the three verdicts with the exit code of the command testlookup release gate: Go exits 0, No-Go exits 1, Not evaluated exits 3.',
});
const p = c.frame({
  headline: ['A Go or No-Go', 'for each release'],
  accent: 'Go or No-Go',
  support: 'A fixed rule, a stored verdict, and an exit code for your pipeline.',
});
const top = c.panelTitle(p, 'Release gate', 'Exit code');

const verdicts = [['Go', 'passed', '0'], ['No-Go', 'failed', '1'], ['Not evaluated', 'neutral', '3']];
const rowH = 84;
verdicts.forEach(([label, kind, code], i) => {
  const y = top + i * rowH;
  if (i) c.line(p.left, y, p.right, y);
  c.chip(p.left, y + rowH / 2 - 19, label, { kind });
  c.text(p.right, y + rowH / 2 + 7, code, { mono: true, anchor: 'end' });
});

// The command a pipeline runs. It takes the release as its argument.
const by = top + verdicts.length * rowH;
c.line(p.x, by, p.x + p.w, by);
const ty = by + (p.y + p.h - by) / 2 + 7;
c.text(p.left, ty, '$', { mono: true, fill: T.muted });
c.text(p.left + 26, ty, 'testlookup release gate', { mono: true, fill: T.secondary, maxW: p.inner - 26 });
c.save('social-card-release');
