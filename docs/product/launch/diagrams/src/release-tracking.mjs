// Release tracking guide: how a run is attributed to a release, and the life of a release from Planning to Released.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 924, {
  title: 'How a test run reaches a release, and the life of a release in TestLookup',
  desc: 'Top: the five checks, in order, that decide which release a new run is linked to: the release the run names, a GitHub milestone on its pull request, an attribution rule, a cut-off window, and the release that was active when the run executed. Middle: the run gets one primary release and, when its execution time falls inside a phase\'s planned dates, that phase. Bottom: a release moves from Planning to In Progress to Released; while it is in progress its phases each show a phase gate, a QA lead presses Evaluate gate to record Go, No-Go or Not evaluated, and a compliance pack can be generated. Marking a release Released checks the phases, not the verdict.',
});
d.heading('From a test run to a released release', 'Which release a run lands in, where the evidence attaches, and what each status change checks.');

// ── 1. Attribution: five checks in order ────────────────────────────────────
const FX = 40, FW = 1120, AY = 118, AH = 196;
d.frame(FX, AY, FW, AH, '1. A run arrives: the first match decides its release');
const n = 5, gap = 14, bw = (FW - 40 - gap * (n - 1)) / n, by = AY + 44, bh = 132;
const steps = [
  ['The run names it', ['--release on the CLI, or', 'the release setting of a', 'reporter. A new name', 'creates the release.'], 'blue'],
  ['GitHub milestone', ['On the run\'s pull', 'request, for a synced', 'release. Skipped while', 'offline mode is on.'], 'neutral'],
  ['Attribution rule', ['Branch, build number', 'or tag with * and ?,', 'or environment. Lowest', 'priority number first.'], 'blue'],
  ['Cut-off window', ['A release whose window', 'holds the time the', 'tests ran. Narrowest', 'window wins.'], 'neutral'],
  ['Active release', ['The release that was', 'active when the tests', 'ran. Every project', 'always has one.'], 'neutral'],
];
steps.forEach(([title, lines, tone], i) => {
  const x = FX + 20 + i * (bw + gap);
  d.box(x, by, bw, bh, title, lines, { tone, badge: String(i + 1) });
  if (i < n - 1) d.arrow([[x + bw, by + bh / 2], [x + bw + gap, by + bh / 2]]);
});
d.text(FX + 24, AY + 28, 'Checked left to right. A later check runs only when the earlier ones found nothing.', { size: 12.5, fill: C.muted, maxW: FW - 48 });

// ── Link ────────────────────────────────────────────────────────────────────
const LY = AY + AH + 34, LH = 86;
d.arrow([[FX + FW / 2 - 180, AY + AH], [FX + FW / 2 - 180, LY]]);
d.box(FX + 20, LY, 700, LH, 'Linked run', [
  'One primary release for each run: the one the gate reads. The run also joins the phase',
  'whose planned dates hold its execution time. With no such phase it has no phase.',
], { tone: 'neutral' });
d.box(FX + 20 + 700 + 40, LY, FW - 40 - 700 - 40, LH, 'By hand (QA lead)', [
  'Link Run on a release, or Change release',
  'on a run. Unlink needs an administrator.',
], { tone: 'blue' });
d.arrow([[FX + 20 + 700 + 40, LY + LH / 2], [FX + 20 + 700, LY + LH / 2]]);

// ── 2. Life of the release ──────────────────────────────────────────────────
const BY = LY + LH + 40, BH = 398;
d.arrow([[FX + FW / 2 - 180, LY + LH], [FX + FW / 2 - 180, BY]]);
d.frame(FX, BY, FW, BH, '2. The life of the release');
const sy = BY + 30, sh = 86;
const s1x = FX + 20, s1w = 250, s2x = s1x + s1w + 50, s2w = 440, s3x = s2x + s2w + 50, s3w = FW - 40 - s1w - s2w - 100;
d.box(s1x, sy, s1w, sh, 'Planning', [
  'New release. Made active, it', 'moves to In Progress.',
], { tone: 'neutral' });
d.box(s2x, sy, s2w, sh, 'In Progress', [
  'Runs arrive. Phases go from Pending to In Progress to',
  'Completed. The gate is evaluated as often as needed.',
], { tone: 'blue' });
d.box(s3x, sy, s3w, sh, 'Released', [
  'The active flag passes to the next', 'release. Cancelled ends it too.',
], { tone: 'green' });
d.arrow([[s1x + s1w, sy + sh / 2], [s2x, sy + sh / 2]]);
d.arrow([[s2x + s2w, sy + sh / 2], [s3x, sy + sh / 2]], { label: 'check', labelAt: [s2x + s2w + 25, sy + sh / 2 - 16] });

// Evidence row under In Progress
const ey = sy + sh + 44, eh = 132, ew = (FW - 40 - 2 * 16) / 3;
d.arrow([[s2x + s2w / 2, sy + sh], [s2x + s2w / 2, ey]]);
d.box(FX + 20, ey, ew, eh, 'Phases and phase gates', [
  'Types: Planning, Development, Code Freeze,',
  'QA Testing, UAT, Staging, Production.',
  'Each phase shows Go, No-Go or Not evaluated',
  'from its own runs. With enforcement on,',
  'completing one that is not Go needs a reason.',
], { tone: 'neutral' });
d.box(FX + 20 + ew + 16, ey, ew, eh, 'Evaluate gate (QA lead)', [
  'Reads the latest result of each test in the',
  'primary runs, and open defects that affect',
  'the release. Records a snapshot:',
], { tone: 'blue' });
let px = FX + 20 + ew + 16 + 14; const py = ey + 94;
px += d.pill(px, py, 'Go', { tone: 'green' }) + 8;
px += d.pill(px, py, 'No-Go', { tone: 'red' }) + 8;
d.pill(px, py, 'Not evaluated', { tone: 'amber' });
d.box(FX + 20 + 2 * (ew + 16), ey, ew, eh, 'Evidence you can take away', [
  'Generate pack: a signed ZIP of the decision.',
  'testlookup release gate: the stored verdict',
  'as an exit code. After release: Mark incident',
  'or Record rollback, with a reason.',
], { tone: 'neutral' });

// What the Released step checks
const cy = ey + eh + 22;
d.box(FX + 20, cy, FW - 40, 62, 'What marking a release Released checks', [
  'Every phase is Completed or Skipped. It does not check the release gate: a release that reads No-Go or was never evaluated can still be marked Released.',
], { tone: 'amber' });

d.footer('The release gate is a snapshot. A run that arrives later does not change it until someone presses Re-evaluate.');
d.save(new URL('../release-tracking.svg', import.meta.url).pathname);
