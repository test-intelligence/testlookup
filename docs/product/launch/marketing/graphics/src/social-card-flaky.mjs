// Flaky tests card: the four signals of the flakiness score with their default weights
// (backend/app/services/flaky_score_service.py, DEFAULT_WEIGHTS), and the quarantine step.
import { Card, T } from './card.mjs';

const c = new Card({
  title: 'TestLookup: a flaky score from four signals',
  desc: 'Social card. Headline: A flaky score from four signals. Supporting line: A QA lead approves each quarantine. ci-verdict exits 0 when every failure is quarantined. A panel titled Flakiness score lists the four signals and their weights: result volatility 0.45, retries 0.25, environment instability 0.20 and duration variance 0.10. Below it, a quarantine moves from Proposed to Quarantined.',
});
const p = c.frame({
  headline: ['A flaky score', 'from four signals'],
  accent: 'four signals',
  support: 'A QA lead approves each quarantine. ci-verdict exits 0 when every failure is quarantined.',
});
const top = c.panelTitle(p, 'Flakiness score', 'Weight');

const signals = [['Result volatility', 0.45], ['Retries', 0.25], ['Environment instability', 0.2], ['Duration variance', 0.1]];
const rowH = 64;
signals.forEach(([name, weight], i) => {
  const y = top + 10 + i * rowH;
  c.text(p.left, y + 28, name, { maxW: p.inner - 70 });
  c.text(p.right, y + 28, weight.toFixed(2), { mono: true, fill: T.secondary, anchor: 'end' });
  c.rect(p.left, y + 42, p.inner, 8, { fill: T.raised, r: 4 });
  c.rect(p.left, y + 42, Math.round(p.inner * weight), 8, { fill: T.flaky, r: 4 });
});

// Quarantine: proposed, then quarantined once a QA lead approves.
const qy = top + 10 + signals.length * rowH + 10;
c.line(p.x, qy, p.x + p.w, qy);
const cy = qy + (p.y + p.h - qy) / 2;
const pw = c.chip(p.left, cy - 19, 'Proposed');
const qw = c.chip(p.right, cy - 19, 'Quarantined', { kind: 'flaky', align: 'right' });
const ax1 = p.left + pw + 12; const ax2 = p.right - qw - 12;
if (ax2 - ax1 < 32) c.problems.push('no room for the arrow between the two chips');
c.raw(`<path d="M${ax1} ${cy}L${ax2 - 2} ${cy}M${ax2 - 9} ${cy - 6}L${ax2 - 2} ${cy}L${ax2 - 9} ${cy + 6}" stroke="${T.muted}" stroke-width="1.75" fill="none" stroke-linecap="round" stroke-linejoin="round"/>`);
c.save('social-card-flaky');
