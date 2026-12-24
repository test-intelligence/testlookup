// Getting started index: which guide to read, by role.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 652, {
  title: 'Choose your getting started guide',
  desc: 'Four getting started guides by role: developer or SDET, QA engineer, QA lead or release manager, and platform administrator. Each shows what the reader does first and what they have at the end.',
});
d.heading('Choose your getting started guide', 'Four roles, four first hours. Each guide ends with something working on your own instance.');
const cols = [
  { tone: 'blue', who: 'Developer or SDET', q: '“Get my test results in from CI.”', steps: ['Create an API key', 'Upload a report', 'Open the run', 'Gate CI on real failures'], end: 'Every CI run lands in TestLookup' },
  { tone: 'purple', who: 'QA engineer', q: '“Tell me why these tests failed.”', steps: ['Open a failed run', 'Read the grouped failures', 'Correct a classification', 'Review flaky tests'], end: 'A triaged run with corrections saved' },
  { tone: 'green', who: 'QA lead or release manager', q: '“Is this release ready?”', steps: ['Create a release', 'Follow its test evidence', 'Evaluate the gate', 'Record the decision'], end: 'A Go / No-Go decision with its evidence' },
  { tone: 'amber', who: 'Platform administrator', q: '“Run it for the team, safely.”', steps: ['Install and sign in', 'Add projects and people', 'Choose how AI runs', 'Plan backup and retention'], end: 'An instance a team can use' },
];
const x0 = 40, gap = 20, w = (1200 - 80 - gap * 3) / 4;
cols.forEach((c, i) => {
  const x = x0 + i * (w + gap);
  d.box(x, 112, w, 96, c.who, [c.q], { tone: c.tone, titleSize: 16, lineSize: 13 });
  d.arrow([[x + w / 2, 208], [x + w / 2, 236]]);
  d.frame(x, 238, w, 262, null);
  c.steps.forEach((s, k) => {
    const y = 274 + k * 56;
    d.step(x + 30, y, k + 1, { color: C[c.tone] });
    d.text(x + 54, y + 5, s, { size: 13.5, weight: 600, maxW: w - 62 });
  });
  d.arrow([[x + w / 2, 500], [x + w / 2, 528]]);
  d.box(x, 530, w, 72, 'You end with', [c.end], { tone: c.tone, titleSize: 12.5, lineSize: 13 });
});
d.footer('All four use the same instance. Start with the administrator guide if nobody has installed TestLookup yet.');
d.save(new URL('../choose-your-path.svg', import.meta.url).pathname);
