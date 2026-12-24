// Flaky tests guide: the states of a quarantine request, from proposal to release.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 800, {
  title: 'The life of a quarantine request in TestLookup',
  desc: 'A QA lead or the flaky stage of the analysis pipeline proposes a test. The request is PROPOSED until an account with the QA Lead role approves it, rejects it, or seven days pass and it expires. Approved, it is QUARANTINED for 14 days by default. One day before the window ends a nightly job rechecks it: RECHECK_SCHEDULED, then RELEASED when under 10 percent of at least 10 results failed, otherwise RE_QUARANTINED for a new window. A QA lead can release it at any time. While the quarantine is in force the test still runs, and its failures are left out of the release gate and of testlookup ci-verdict.',
});
d.heading('The life of a quarantine request', 'No test is quarantined until an account with the QA Lead role approves. Proposals, expiry and the recheck are automatic.');

// Who proposes
const AY = 116, AH = 98;
d.box(40, AY, 540, AH, 'A QA lead proposes', [
  'Propose quarantine on a Detected row, Mute on the Failures page,',
  'POST /api/v1/quarantine, or the MCP tool propose_quarantine.',
], { tone: 'blue' });
d.box(620, AY, 540, AH, 'The pipeline proposes', [
  'The flaky stage of a deep investigation: verdict flaky, 20% or more of',
  'the last 20 results failed, at least 10 results (project policy).',
], { tone: 'purple' });
d.arrow([[190, AY + AH], [190, 268]]);
d.arrow([[890, AY + AH], [890, 240], [270, 240], [270, 268]]);

// Proposed
const PY = 270, PH = 124;
d.box(40, PY, 320, PH, 'PROPOSED', [
  'Proposed tab, and Inbox, Approvals.',
  'Waits for an account with the',
  'QA Lead role. Nothing changes yet.',
], { tone: 'amber' });

// In force
const FX = 440, FY = 268, FW = 720, FH = 196;
d.frame(FX, FY, FW, FH, 'Quarantine in force: Quarantined tab');
const bw = 222, by = FY + 26, bh = 112, g = 11, b1 = FX + 16, b2 = b1 + bw + g, b3 = b2 + bw + g;
d.box(b1, by, bw, bh, 'QUARANTINED', [
  '14 days by default (1 to 90).',
  'SLA date from the policy,',
  '14 days by default.',
], { tone: 'neutral' });
d.box(b2, by, bw, bh, 'RECHECK_SCHEDULED', [
  'Nightly job, one day before',
  'the window ends. Reads the',
  'results since the start.',
], { tone: 'neutral', titleSize: 14.5 });
d.box(b3, by, bw, bh, 'RE_QUARANTINED', [
  '10% or more failed: a new',
  'window, a new SLA date,',
  'and another recheck.',
], { tone: 'neutral' });
d.arrow([[360, by + bh / 2], [b1, by + bh / 2]], { label: 'Approve', labelAt: [400, by + bh / 2 - 16] });
d.arrow([[b1 + bw, by + bh / 2], [b2, by + bh / 2]]);
d.arrow([[b2 + bw, by + bh / 2], [b3, by + bh / 2]]);
d.text(b1, FY + FH - 22, 'Fewer than 10 passed or failed results at the recheck: QUARANTINED again for 7 more days.', { size: 12.5, fill: C.muted, maxW: FW - 32 });

// Ends
const EY = 520, EH = 104;
d.box(40, EY, 150, EH, 'REJECTED', ['A QA lead', 'rejects it.'], { tone: 'neutral' });
d.box(210, EY, 150, EH, 'EXPIRED', ['No decision', 'in 7 days.'], { tone: 'neutral' });
d.box(FX, EY, FW, EH, 'RELEASED', [
  'A QA lead presses Release or Promote out. Or the recheck finds that under 10% of 10 or more results',
  'failed. Or the test passes in 20 runs in a row and the policy releases automatically (off by default).',
], { tone: 'green' });
d.arrow([[115, PY + PH], [115, EY]], { label: 'Reject', labelAt: [115, 458] });
d.arrow([[285, PY + PH], [285, EY]], { label: 'Expire', labelAt: [285, 458] });
d.arrow([[FX + FW / 2, FY + FH], [FX + FW / 2, EY]]);
d.text(40, EY + EH + 22, 'REJECTED, EXPIRED and RELEASED requests are listed on the History tab.', { size: 12.5, fill: C.muted, maxW: 1120 });

// Effect
d.box(40, 672, 1120, 82, 'What a quarantine in force changes', [
  'The test still runs and its results are stored. New results get the quarantined tag when they arrive. Their failures are left out of the',
  'release gate, and testlookup ci-verdict does not fail the build on them. Nothing in your pipeline is skipped, retried or changed.',
], { tone: 'neutral' });
d.footer('Needs the flaky_auto_quarantine feature flag, on for a new install. An agent action that a QA lead approves proposes and approves in one step.');
d.save(new URL('../flaky-tests.svg', import.meta.url).pathname);
