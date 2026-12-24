// QA engineer guide: what happens to one failed test, and how a correction is reused.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 708, {
  title: 'What happens to one failed test',
  desc: 'A report is uploaded, parsed and stored. The ingestion stage collects the failed tests and the root_cause_analysis stage classifies each one: first a saved human correction, then a project classification hint, then an engine. In Auto mode one engine is chosen when the analysis starts: the ML classifier if one is trained, otherwise a language model if one is reachable, otherwise the rules engine. A confidence gate with a default threshold of 80 marks low results for review. The analysis is stored. A QA engineer confirms or corrects it, and a correction is reused the next time the same test fails.',
});
d.heading('What happens to one failed test', 'From an uploaded report to a stored analysis you can review. Your correction is reused the next time the test fails.');

// Row 1: upload and pipeline stages
const y1 = 112, h1 = 84;
d.box(100, y1, 300, h1, 'Upload a report', ['From CI, the CLI, an SDK or Upload report. Parsed and stored as a run.'], { tone: 'blue' });
d.box(450, y1, 300, h1, 'ingestion stage', ['Collects the failed and broken tests of the run.'], { tone: 'purple' });
d.box(800, y1, 340, h1, 'root_cause_analysis stage', ['Gives each failed test one category. The first match below wins.'], { tone: 'purple' });
d.arrow([[400, y1 + h1 / 2], [448, y1 + h1 / 2]]);
d.arrow([[750, y1 + h1 / 2], [798, y1 + h1 / 2]]);

// Frame: the order inside root_cause_analysis
const fy = 244, fh = 150;
d.frame(80, fy, 1080, fh, 'Order of checks for each failed test. In Auto mode, one of 3, 4 or 5 is chosen when the analysis starts', { tone: 'white' });
const by = fy + 28, bh = 100, bw = 192, gap = 20, bx = (i) => 100 + i * (bw + gap);
d.box(bx(0), by, bw, bh, '1. Your correction', ['This test was corrected before: reuse it, confidence 95.'], { tone: 'amber' });
d.box(bx(1), by, bw, bh, '2. Classification hint', ['A project rule written by a QA lead matches.'], { tone: 'neutral' });
d.box(bx(2), by, bw, bh, '3. ML classifier', ['Used once a classifier has been trained on this instance.'], { tone: 'purple' });
d.box(bx(3), by, bw, bh, '4. Language model', ['Used when there is no classifier and a model is reachable.'], { tone: 'purple' });
d.box(bx(4), by, bw, bh, '5. Rules engine', ['Used when neither is there, and as the fallback on an error.'], { tone: 'purple' });
for (let i = 0; i < 2; i++) d.arrow([[bx(i) + bw, by + bh / 2], [bx(i + 1) - 2, by + bh / 2]]);
// from the stage box down into the frame
d.arrow([[970, y1 + h1], [970, fy - 2]]);

// Row 3: gate, store, review
const y3 = 438, h3 = 92;
d.box(100, y3, 290, h3, 'Confidence gate', ['Confidence of 80 or more passes (default). Lower is marked for review.'], { tone: 'amber' });
d.box(440, y3, 300, h3, 'Stored analysis', ['Category, confidence, evidence and the engine that answered. Kept as a version.'], { tone: 'neutral' });
d.box(790, y3, 350, h3, 'You: Confirm or Correct', ['QA engineer or higher. A result below the gate shows Pending Human Review.'], { tone: 'blue' });
d.arrow([[350, fy + fh], [350, y3 - 2]]);
d.arrow([[390, y3 + h3 / 2], [438, y3 + h3 / 2]]);
d.arrow([[740, y3 + h3 / 2], [788, y3 + h3 / 2]]);

// Row 4: correction loop
const y4 = 574, h4 = 76;
d.box(790, y4, 350, h4, 'Correction recorded', ['Also a label for the next ML training run.'], { tone: 'amber' });
d.arrow([[965, y3 + h3], [965, y4 - 2]], { label: 'Correct', color: C.amber, labelAt: [1004, y3 + h3 + 22] });
d.arrow([[790, y4 + h4 / 2], [52, y4 + h4 / 2], [52, by + bh / 2], [bx(0) - 2, by + bh / 2]], { label: 'applied the next time the same test fails', color: C.amber, labelAt: [420, y4 + h4 / 2] });

d.footer('Checks 1, 2, 3 and 5 make no language-model call. A model, when configured, is used only at check 4.');
d.save(new URL('../qa-engineer-failure-analysis.svg', import.meta.url).pathname);
