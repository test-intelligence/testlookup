// QA lead / release manager guide: the two Go / No-Go levels and where to read the release verdict.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 826, {
  title: 'Two levels of Go / No-Go in TestLookup',
  desc: 'Left: the per-run recommendation, GO, CONDITIONAL_GO or NO_GO, computed from one run with the gate policy or the built-in defaults. Right: the per-release gate, GO, NO_GO or NOT_EVALUATED, recorded when a QA lead presses Evaluate gate, with a fixed rule. Bottom: where each verdict can be read: the Release gate page, the Releases page, the testlookup release gate command with its exit codes, and the MCP tools get_release_gate and check_release_readiness.',
});
d.heading('Two levels of Go / No-Go', 'A recommendation for each run, and a recorded gate for each release. They use different rules and can disagree.');

const LX = 40, RX = 610, W = 550, FY = 116, FH = 488, bx = 20, bw = W - 40;
d.frame(LX, FY, W, FH, 'Per run: recommendation');
d.frame(RX, FY, W, FH, 'Per release: gate');

// Inputs
d.box(LX + bx, FY + 24, bw, 104, 'One test run', [
  'Computed for every run. Uses the published gate policy, or the built-in',
  'defaults: GO threshold 20, NO_GO threshold 55, pass rate minimum 90%.',
  'Only an administrator can create or publish a gate policy.',
], { tone: 'blue' });
d.box(RX + bx, FY + 24, bw, 104, 'All runs linked to one release', [
  'Recorded when a QA lead presses Evaluate gate. Reads the latest result',
  'of each test, plus open defects that affect the release.',
  'Fixed rule. Two policy settings can make it stricter.',
], { tone: 'blue' });
d.arrow([[LX + W / 2, FY + 128], [LX + W / 2, FY + 150]]);
d.arrow([[RX + W / 2, FY + 128], [RX + W / 2, FY + 150]]);

// Outcomes, worst first on both sides
const oy = FY + 152, oh = 96, og = 12;
d.box(LX + bx, oy, bw, oh, 'NO_GO', [
  'Pass rate under 63% (0.7 x 90), or risk score 55 or more, or an open',
  'Critical or High defect in the project, or a failing BLOCK rule.',
], { tone: 'red' });
d.box(LX + bx, oy + oh + og, bw, oh, 'CONDITIONAL_GO', [
  'Risk score 20 to 54, or pass rate under 90%, or a failing WARN rule, or',
  'a failed test that is not quarantined, flaky or infrastructure.',
], { tone: 'amber' });
d.box(LX + bx, oy + 2 * (oh + og), bw, 64, 'GO', [
  'None of the above: risk score under 20 and pass rate 90% or more.',
], { tone: 'green' });

d.box(RX + bx, oy, bw, oh, 'NO_GO', [
  'A test whose latest result is FAILED or BROKEN and not quarantined,',
  'or an open Critical or High defect that affects the release.',
], { tone: 'red' });
d.box(RX + bx, oy + oh + og, bw, oh, 'NOT_EVALUATED', [
  'Fewer than 5 tests with a result, an open defect with no severity, a run',
  'that rejected results at ingest, or over 2,000 runs or 500,000 results.',
], { tone: 'amber' });
d.box(RX + bx, oy + 2 * (oh + og), bw, 64, 'GO', [
  'None of the above. There is no CONDITIONAL_GO for a release.',
], { tone: 'green' });

const ny = oy + 2 * oh + 64 + 2 * og + 26;
d.text(LX + bx, ny, 'A QA lead can override a stored run decision, with a reason.', { size: 12.5, weight: 600, fill: C.ink, maxW: bw });
d.text(RX + bx, ny, 'No override. Fix or quarantine, then press Re-evaluate.', { size: 12.5, weight: 600, fill: C.ink, maxW: bw });

// Where to read
d.arrow([[LX + W / 2, FY + FH], [LX + W / 2, FY + FH + 40]]);
d.arrow([[RX + W / 2, FY + FH], [RX + W / 2, FY + FH + 40]]);
const ry = FY + FH + 42, rh = 112;
d.box(LX, ry, W, rh, 'Release gate page', [
  'Sidebar: Release gate. Tabs Why, Context and History.',
  'Override decision, Export PDF and Share report (a read-only link',
  'to this run\'s report, valid 1 to 30 days) are here.',
], { tone: 'neutral' });
const tw = (W - 2 * 14) / 3;
d.box(RX, ry, tw, rh, 'Releases page', [
  'Go, No-Go or Not evaluated on each release, with the blocking list.',
], { tone: 'neutral' });
d.box(RX + tw + 14, ry, tw, rh, 'CLI in a pipeline', [], { tone: 'neutral' });
d.text(RX + tw + 28, ry + 52, 'testlookup release gate', { size: 10.5, mono: true, fill: C.ink, maxW: tw - 20 });
d.text(RX + tw + 28, ry + 74, 'Exit 0 GO, 1 NO_GO,', { size: 12.5, fill: C.muted, maxW: tw - 24 });
d.text(RX + tw + 28, ry + 92, '3 no verdict, 2 error', { size: 12.5, fill: C.muted, maxW: tw - 24 });
d.box(RX + 2 * (tw + 14), ry, tw, rh, 'MCP tools', [], { tone: 'neutral' });
d.text(RX + 2 * (tw + 14) + 14, ry + 52, 'get_release_gate', { size: 10.5, mono: true, fill: C.ink, maxW: tw - 20 });
d.text(RX + 2 * (tw + 14) + 14, ry + 72, 'check_release_readiness', { size: 10.5, mono: true, fill: C.ink, maxW: tw - 20 });
d.text(RX + 2 * (tw + 14) + 14, ry + 96, 'Read the stored gate', { size: 12.5, fill: C.muted, maxW: tw - 24 });

d.footer('The release verdict is a snapshot: new runs do not change it until someone evaluates the gate again.');
d.save(new URL('../release-go-no-go.svg', import.meta.url).pathname);
