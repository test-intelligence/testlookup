// Blog post "How the release gate decides": the inside of one gate evaluation, in the order the code runs it.
import { Diagram, C, textWidth } from './lib.mjs';
const d = new Diagram(1200, 800, {
  title: 'Inside one release gate evaluation',
  desc: 'Three stages of POST /api/v1/releases/{id}/gate/evaluate. Stage one, build_rollup: read the runs whose primary release is this one, walk them oldest to newest and keep the latest result of each test. Stage two, decide, first match wins: fewer than 5 tests with evidence gives NOT_EVALUATED; a latest result of FAILED or BROKEN that is not quarantined gives NO_GO; a truncated read gives NOT_EVALUATED; a run that rejected results gives NOT_EVALUATED; otherwise GO. Stage three, evaluate_release: the defect verdict is combined with the test verdict and the worse one wins, then record_decision appends a row to release_gate_decisions, which GET /gate reads back with a stale flag.',
});
d.heading('Inside one release gate evaluation', 'POST /api/v1/releases/{id}/gate/evaluate, in the order the code runs. Function and field names are from the backend.');

const X = 40, W = 1120, IX = X + 20, IW = W - 40;

// Stage 1: read
const y1 = 116;
d.frame(X, y1, W, 158, '1. Read: build_rollup()');
const g1 = 28, w1 = (IW - 2 * g1) / 3, by1 = y1 + 24, bh1 = 114;
d.box(IX, by1, w1, bh1, 'Primary runs only', [
  'Runs where test_runs.primary_release_id is this release, in the same project.',
  'The newest 2,000 are read. Secondary links are not.',
], { tone: 'blue' });
d.box(IX + w1 + g1, by1, w1, bh1, 'Latest result per test', [
  'Runs are walked oldest to newest by start_time. The key is suite plus fingerprint.',
  'SKIPPED and UNKNOWN never replace FAILED or BROKEN.',
], { tone: 'neutral' });
d.box(IX + 2 * (w1 + g1), by1, w1, bh1, 'ReleaseRollup', [
  'denominator, evidence_count, status_counts, quarantined, incomplete_runs, truncated,',
  'run_ids, attribution_mix',
], { tone: 'neutral' });
d.arrow([[IX + w1, by1 + bh1 / 2], [IX + w1 + g1, by1 + bh1 / 2]]);
d.arrow([[IX + 2 * w1 + g1, by1 + bh1 / 2], [IX + 2 * (w1 + g1), by1 + bh1 / 2]]);

// Stage 2: decide
const y2 = 304, fh2 = 214;
d.arrow([[X + W / 2, y1 + 158], [X + W / 2, y2]]);
d.frame(X, y2, W, fh2, '2. Decide: decide(), first match wins');
const g2 = 26, w2 = (IW - 4 * g2) / 5, by2 = y2 + 26, bh2 = 98;
const checks = [
  ['Evidence floor', ['evidence_count is under MIN_EVIDENCE, which is 5'], 'NOT_EVALUATED', 'amber'],
  ['Blocking tests', ['a latest result is FAILED or BROKEN and not quarantined'], 'NO_GO', 'red'],
  ['Truncated read', ['more than 2,000 runs or 500,000 results'], 'NOT_EVALUATED', 'amber'],
  ['Incomplete runs', ['a run rejected results at ingest'], 'NOT_EVALUATED', 'amber'],
];
checks.forEach(([title, lines, verdict, tone], i) => {
  const x = IX + i * (w2 + g2);
  d.box(x, by2, w2, bh2, title, lines, { tone: 'white' });
  d.step(x + w2 - 20, by2 + 22, i + 1, { color: C.muted });
  d.arrow([[x + w2, by2 + bh2 / 2], [x + w2 + g2, by2 + bh2 / 2]], { label: 'no' });
  const py = by2 + bh2 + 42;
  d.arrow([[x + w2 / 2, by2 + bh2], [x + w2 / 2, py]], { label: 'yes' });
  const pw = textWidth(verdict, 12, 600, true) + 22;
  d.pill(x + (w2 - pw) / 2, py + 2, verdict, { tone, mono: true });
});
d.box(IX + 4 * (w2 + g2), by2, w2, bh2, 'GO', ['no check matched'], { tone: 'green' });

// Stage 3: defects, record, read back
const y3 = 554, fh3 = 180;
d.arrow([[X + W / 2, y2 + fh2], [X + W / 2, y3]]);
d.frame(X, y3, W, fh3, '3. Combine and record: evaluate_release()');
const g3 = 26, w3 = (IW - 3 * g3) / 4, by3 = y3 + 26, bh3 = 132;
d.box(IX, by3, w3, bh3, 'defects_for_release()', [
  'Open CRITICAL or HIGH defect that affects the release: NO_GO.',
  'Open defect with no severity: NOT_EVALUATED.',
], { tone: 'amber' });
d.box(IX + w3 + g3, by3, w3, bh3, '_worse_of()', [
  'The test verdict and the defect verdict are combined.',
  'NO_GO outranks NOT_EVALUATED, which outranks GO.',
], { tone: 'neutral' });
d.box(IX + 2 * (w3 + g3), by3, w3, bh3, 'record_decision()', [
  'Appends a row to release_gate_decisions with is_current true.',
  'The previous row is kept with is_current false.',
], { tone: 'neutral' });
d.box(IX + 3 * (w3 + g3), by3, w3, bh3, 'GET /releases/{id}/gate', [
  'Returns the stored row. It does not recompute.',
  'stale compares the stored run_ids with the primary runs now.',
], { tone: 'blue' });
for (let i = 0; i < 3; i++) d.arrow([[IX + (i + 1) * w3 + i * g3, by3 + bh3 / 2], [IX + (i + 1) * (w3 + g3), by3 + bh3 / 2]]);

d.footer('A release verdict is GO, NO_GO or NOT_EVALUATED. Two gate policy settings can make it stricter. There is no override.');
d.save(new URL('../blog-how-the-release-gate-decides.svg', import.meta.url).pathname);
