// Reports and sharing guide: which output suits which audience, and what each output needs.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 690, {
  title: 'Which TestLookup report suits which audience',
  desc: 'Four audiences and the output for each. The team, signed in: saved views, chart exports as PNG, SVG or CSV, and the run exports; any project member. A manager: the Summary Report as PDF or Excel, the Trends PDF, the Trends email to chosen people (a digest goes only to the person who subscribes); files need any member, email needs a QA lead and an SMTP server. An auditor: the compliance pack ZIP with a SHA-256 manifest and an Ed25519 signature, and the run evidence bundle; the pack needs a QA lead and the release_compliance_pack flag, the bundle any member. Someone without an account: a share link to one run report as a read-only page and PDF; needs a QA lead, lasts 1 to 30 days and can be revoked.',
});
d.heading('Pick the output by who will read it', 'Four audiences, the output that suits each, and what that output needs before it works.');

const X1 = 40, W1 = 250, X2 = 340, W2 = 440, X3 = 830, W3 = 330, H = 112, G = 18, Y0 = 134;
d.text(X1, 116, 'WHO READS IT', { size: 11, weight: 700, fill: C.muted });
d.text(X2, 116, 'WHAT TO SEND', { size: 11, weight: 700, fill: C.muted });
d.text(X3, 116, 'WHAT IT NEEDS', { size: 11, weight: 700, fill: C.muted });

const rows = [
  ['Your team', ['People with an account', 'and access to the project.'],
   'Saved views, chart and table exports', ['Views on seven pages, private or shared with the project.', 'Export on every chart: PNG image, SVG image, CSV data.', 'Run menu: Export PDF, evidence bundle, analysis history.'],
   'Project membership', ['Any role can save a view and export.', 'No flag, no model, no mail server.'], 'neutral'],
  ['A manager or stakeholder', ['Wants the state of testing', 'on one page, on a schedule.'],
   'Summary Report, Trends PDF, email', ['Reports: Export PDF and Export Excel for one project.', 'Trends: Export PDF, and Email report… to chosen people.', 'Digests & views: a digest for yourself, not for others.'],
   'Files: any member. Email: more', ['Email report… needs QA Lead and an SMTP', 'server that an administrator sets up.', 'SMTP_ENABLED is off by default.'], 'neutral'],
  ['An auditor', ['Needs evidence that can', 'be checked later.'],
   'Compliance pack and evidence bundle', ['Release page: Generate pack. A ZIP of 12 evidence files,', 'manifest.json (SHA-256) and signature.json (Ed25519).', 'Run menu: Download evidence bundle (ZIP, unsigned).'],
   'Pack: QA Lead and a flag', ['Flag release_compliance_pack. The release', 'needs a linked run and a decision.', 'Evidence bundle: any member.'], 'green'],
  ['Someone with no account', ['A customer, a vendor, another', 'team outside the instance.'],
   'Share link to one run report', ['Release gate page, ⋯, Share report. A read-only page and', 'a PDF, Executive or Engineering layout, no sign-in.', 'The only share link in the product.'],
   'QA Lead', ['Lasts 1, 7, 14 or 30 days. Revoke at any', 'time. Stops when its creator loses access', 'or the project is archived.'], 'amber'],
];
rows.forEach(([who, whoL, what, whatL, need, needL, tone], i) => {
  const y = Y0 + i * (H + G);
  d.box(X1, y, W1, H, who, whoL, { tone: 'blue' });
  d.box(X2, y, W2, H, what, whatL, { tone });
  d.box(X3, y, W3, H, need, needL, { tone: 'white' });
  d.arrow([[X1 + W1, y + H / 2], [X2, y + H / 2]]);
  d.arrow([[X2 + W2, y + H / 2], [X3, y + H / 2]], { dashed: true });
});
d.footer('Slack, Teams and outbound webhooks carry notifications and events, not report files, and are restricted while AI_OFFLINE_MODE=true (the default).');
d.save(new URL('../reports-and-sharing.svg', import.meta.url).pathname);
