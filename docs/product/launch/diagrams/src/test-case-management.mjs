// Test case management guide: the review lifecycle of an authored test case and who makes each move.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 824, {
  title: 'The review lifecycle of an authored test case',
  desc: 'With review required, a case moves from Draft to Review requested, Under review, Approved and Active. A tester requests the review and makes the approved case active; a QA engineer or higher claims and decides the review, and an author approves their own case only as a QA lead or administrator with a reason. Reject leads to Rejected and Request changes back to Draft. Needs update flags an approved or active case. Deprecate, Archive and Reinstate need a QA lead or administrator and a reason. With review off, the default, Make active moves a Draft straight to Active.',
});
d.heading('The review lifecycle of an authored test case', 'Nine states. The server checks every move against your role in the case\'s project. A Viewer changes nothing.');

const FX = 40, FW = 1120;
// ── Main path ────────────────────────────────────────────────────────────────
const MY = 122;
d.frame(FX, MY, FW, 342, 'Project setting "Require review before a test case becomes Active" is on');
const bw = 196, bh = 112, gap = 25, by = MY + 26;
const xs = [0, 1, 2, 3, 4].map((i) => FX + 20 + i * (bw + gap));
const main = [
  ['Draft', ['Every new, imported,', 'generated or promoted', 'case starts here.'], 'neutral', null],
  ['Review requested', ['Request review:', 'Tester or higher.'], 'amber', 'TESTER'],
  ['Under review', ['Claim review:', 'QA engineer or higher.'], 'amber', 'QA ENGINEER'],
  ['Approved', ['Approve: the claiming', 'reviewer. An author only', 'as a lead, with a reason.'], 'green', 'QA ENGINEER'],
  ['Active', ['Make active:', 'Tester or higher.'], 'green', 'TESTER'],
];
main.forEach(([t, lines, tone], i) => d.box(xs[i], by, bw, bh, t, lines, { tone }));
for (let i = 0; i < 4; i++) d.arrow([[xs[i] + bw, by + bh / 2], [xs[i + 1], by + bh / 2]]);

// Second row: what else can happen to a case under review, approved or active
const ry = by + bh + 76, rh = 104;
// Request changes: Under review -> Draft
const mid = by + bh + 30;
d.arrow([[xs[2] + 50, by + bh], [xs[2] + 50, mid], [xs[0] + bw / 2, mid], [xs[0] + bw / 2, by + bh]], { label: 'Request changes: back to Draft', labelAt: [(xs[0] + bw / 2 + xs[2] + 50) / 2, mid], color: C.amber });
// Reject: Under review -> Rejected
d.box(xs[1], ry, 2 * bw + gap, rh, 'Rejected', ['Reject: the reviewer who claimed it.', 'Then Request review again, or Back to draft.'], { tone: 'red' });
d.arrow([[xs[2] + 140, by + bh], [xs[2] + 140, ry]], { color: C.red });
// Needs update: Approved / Active -> Needs update
d.box(xs[3], ry, 2 * bw + gap, rh, 'Needs update', ['Needs update…: Tester or higher, with a reason.', 'From Approved or Active. Then Back to draft.'], { tone: 'amber' });
d.arrow([[xs[3] + bw / 2, by + bh], [xs[3] + bw / 2, ry]], { color: C.amber });
d.arrow([[xs[4] + bw / 2, by + bh], [xs[4] + bw / 2, ry]], { color: C.amber });

// ── Retire ───────────────────────────────────────────────────────────────────
const TY = MY + 342 + 34, th = 104, tw = (FW - 40 - 2 * 30) / 3;
d.frame(FX, TY, FW, th + 46, 'Retire and bring back: QA lead or administrator, always with a reason');
const tx = [0, 1, 2].map((i) => FX + 20 + i * (tw + 30));
d.box(tx[0], TY + 24, tw, th, 'Deprecated', ['Deprecate…: from Draft, Rejected, Approved,', 'Active or Needs update. The case can no', 'longer be edited.'], { tone: 'neutral' });
d.box(tx[1], TY + 24, tw, th, 'Archived', ['Archive…: from Deprecated only.', 'Nothing is deleted. Versions and the', 'audit trail stay.'], { tone: 'neutral' });
d.box(tx[2], TY + 24, tw, th, 'Back to Draft', ['Reinstate…: from Deprecated or Archived.', 'The case returns as a Draft and can be', 'edited again.'], { tone: 'blue' });
d.arrow([[tx[0] + tw, TY + 24 + th / 2], [tx[1], TY + 24 + th / 2]]);
d.arrow([[tx[1] + tw, TY + 24 + th / 2], [tx[2], TY + 24 + th / 2]]);

// ── Review off + where reviews wait ──────────────────────────────────────────
const BY = TY + th + 46 + 22, bh2 = 96, hw = (FW - 24) / 2;
d.box(FX, BY, hw, bh2, 'With the setting off (the default for every project)', [
  'Make active moves a Draft or a Needs update case straight to Active, and',
  'Back to draft returns an Active case to Draft. Request review stays available.',
], { tone: 'blue' });
d.box(FX + hw + 24, BY, hw, bh2, 'Where reviews wait', [
  'On the Approvals tab of Test cases, and in Inbox under Approvals. Only the',
  'reviewer who claimed a review decides it. A QA lead can release a claim.',
], { tone: 'neutral' });

d.footer('Every save and every move writes a new version of the case and an audit entry. Editing never changes the status.');
d.save(new URL('../test-case-management.svg', import.meta.url).pathname);
