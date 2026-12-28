// Product overview: what goes in, the five things TestLookup does, and what comes out.
// Light background and box style of the launch diagrams (../../../diagrams/src/lib.mjs).
import { C, Diagram, wrap } from '../../../diagrams/src/lib.mjs';
import { wordmark } from './card.mjs';

const d = new Diagram(1200, 780, {
  title: 'What TestLookup does',
  desc: 'On the left, what you send: results from CI pipelines, report files in 11 formats, reporter SDKs and the CLI. In the middle, the five things TestLookup does: collect results from every pipeline, find out why tests failed, deal with flaky tests, track a release and decide Go or No-Go, and use AI on your terms. On the right, what you get: a verdict for CI, a Go or No-Go for each release, reports, notifications and an AI assistant through the MCP server.',
});
d.heading('What TestLookup does', 'Open-source, self-hosted software test intelligence: test results in, decisions out.');

const top = 124; const bottom = 716; const pad = 16;
const L = { x: 40, w: 290 }; const Mid = { x: 380, w: 440 }; const R = { x: 870, w: 290 };

// Left: what you send (blue = input).
d.frame(L.x, top, L.w, bottom - top, 'What you send');
const inputs = [
  ['CI pipelines', ['Jenkins, GitHub Actions and GitLab pipelines upload results with the CLI or curl'], 106, false],
  ['Report files', ['11 formats or a .zip, auto-detected: JUnit, TestNG, Allure, Cypress, Playwright, pytest, Robot Framework, Cucumber, NUnit, TRX and xUnit'], 142, false],
  ['Reporter SDKs', ['Live results from Python, Java, JavaScript or TypeScript, and Go test runs'], 106, false],
  ['The CLI', ['testlookup upload file', 'testlookup ci-verdict', 'testlookup release gate'], 100, true],
];
let y = top + 24;
for (const [title, lines, h, mono] of inputs) {
  d.box(L.x + pad, y, L.w - pad * 2, h, title, lines, { tone: 'blue', mono, lineSize: mono ? 12 : 12.5 });
  y += h + 30;
}

// Middle: the five things, in the order used everywhere.
d.frame(Mid.x, top, Mid.w, bottom - top, '', { tone: 'neutral' });
d.raw(wordmark('light', Mid.x + Mid.w / 2, top + 20, 34, 'center'));
const things = [
  ['Collect results from every pipeline', 'Every file upload creates a run. Runs, Suites, Trends and Search show quality over time.'],
  ['Find out why tests failed', 'Six failure categories, set by rules, an ML classifier or an optional language model.'],
  ['Deal with flaky tests', "A four-signal flakiness score, and quarantine with a QA lead's approval."],
  ['Track a release and decide Go or No-Go', 'Releases, phases and evidence. The release gate applies one fixed rule.'],
  ['Use AI on your terms', 'Works with no model. A local model by default. Hosted providers only if you turn offline mode off.'],
];
const rowH = 90; const rowGap = 12; const rx = Mid.x + pad; const rw = Mid.w - pad * 2;
y = top + 74;
things.forEach(([title, line], i) => {
  d.raw(`<rect x="${rx}" y="${y}" width="${rw}" height="${rowH}" rx="10" fill="#ffffff" stroke="${C.border}" stroke-width="1.5"/>`);
  d.step(rx + 28, y + rowH / 2, i + 1);
  const tx = rx + 54; const tw = rw - 54 - 12;
  d.text(tx, y + 29, title, { size: 15, weight: 700, maxW: tw });
  wrap(line, 12.5, tw).forEach((l, j) => d.text(tx, y + 50 + j * 17.5, l, { size: 12.5, fill: C.muted, maxW: tw + 1 }));
  y += rowH + rowGap;
});

// Right: what you get.
d.frame(R.x, top, R.w, bottom - top, 'What you get');
const outputs = [
  ['A verdict for CI', 'testlookup ci-verdict exits 0, 1 or 2. A quarantined failure does not fail the build.', 'neutral'],
  ['Go or No-Go', 'For each release, the release gate records Go, No-Go or Not evaluated.', 'green'],
  ['Reports', 'Summary report as PDF or Excel, a run report as PDF and an evidence bundle.', 'neutral'],
  ['Notifications', 'Email, Slack and Teams, limited by offline mode. Outbound webhooks need it off.', 'amber'],
  ['An AI assistant', "Through the MCP server. Thirteen of its write tools wait for a person's approval.", 'purple'],
];
const oh = (bottom - top - 24 - 24 - 4 * 10) / 5;
y = top + 24;
for (const [title, line, tone] of outputs) {
  d.box(R.x + pad, y, R.w - pad * 2, oh, title, [line], { tone });
  y += oh + 10;
}

const mid = (top + bottom) / 2;
d.arrow([[L.x + L.w, mid], [Mid.x, mid]], { color: C.blue });
d.arrow([[Mid.x + Mid.w, mid], [R.x, mid]], { color: C.blue });
d.footer('Free and open source under Apache-2.0. Run it yourself with Compose, Kubernetes or OpenShift, or as an air-gapped install.');
d.save(new URL('../product-overview.svg', import.meta.url).pathname);
