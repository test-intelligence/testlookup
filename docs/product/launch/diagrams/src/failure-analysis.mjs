// Failure analysis guide: how the Failures page turns raw failures into groups, categories and kinds.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 690, {
  title: 'From raw failures to groups, categories and kinds',
  desc: 'Failed and broken results in the selected window are read two ways. Grouping: the first line of each error message is turned into a signature by replacing numbers, hex ids and timestamps with a hash sign, lower-casing it and keeping 80 characters, and results with the same signature form one failure group. Classification: each analysed failure has one of six stored categories, and the Failures page rolls the categories up into four kinds. Product Bug becomes Product. Test Data, Automation Defect and Flaky become Test code. Infrastructure stays Infrastructure. Unknown stays Unknown, except that a Broken result with no category is shown as Infrastructure.',
});
d.heading('From raw failures to groups, categories and kinds', 'The Failures page reads the same failed and broken results two ways: by error text, and by stored category.');

// Input
d.box(40, 108, 1120, 58, 'Failed and broken results in the window', ['Every result with status Failed or Broken, for the project, suite and release you selected.'], { tone: 'blue' });

// Left: grouping by error text
const lx = 40, lw = 500;
d.frame(lx, 208, lw, 420, 'Groups tab');
d.box(lx + 20, 236, lw - 40, 88, '1. First line of the error message', ['Connection refused: orders-db:5432 (attempt 3)', 'Connection refused: orders-db:5432 (attempt 12)'], { mono: true, lineSize: 12 });
d.box(lx + 20, 364, lw - 40, 106, '2. Signature', ['connection refused: orders-db:# (attempt #)'], { mono: true, lineSize: 12 });
d.text(lx + 34, 438, 'Numbers, hex ids and timestamps become #. Lower case.', { size: 12.5, fill: C.muted, maxW: lw - 68 });
d.text(lx + 34, 456, 'The first 80 characters are kept.', { size: 12.5, fill: C.muted, maxW: lw - 68 });
d.box(lx + 20, 510, lw - 40, 98, '3. Failure group', ['Results with the same signature, largest group first, up to 200 groups. A signature seen once goes under "Seen once", a result with no message under "No error message".']);
d.arrow([[lx + lw / 2, 166], [lx + lw / 2, 234]]);
d.arrow([[lx + lw / 2, 324], [lx + lw / 2, 362]]);
d.arrow([[lx + lw / 2, 470], [lx + lw / 2, 508]]);

// Right: categories and kinds
const rx = 580, rw = 580;
d.frame(rx, 208, rw, 420, 'Categories and kinds');
const cx = rx + 20, cw = 250, kx = rx + 340, kw = 220;
d.text(cx, 244, 'Stored category', { size: 12.5, weight: 700, fill: C.muted });
d.text(kx, 244, 'Kind on the page', { size: 12.5, weight: 700, fill: C.muted });
const rows = [
  [258, 52, 'Product Bug', [], 'Product', 'red'],
  [322, 104, 'Test Data', [], 'Test code', 'amber'],
  [438, 52, 'Infrastructure', [], 'Infrastructure', 'teal'],
  [536, 76, 'Unknown', ['Also a failure not analysed yet.'], 'Unknown', 'neutral'],
];
const kh = 52;
for (const [y, h, cat, more, kind, tone] of rows) {
  d.box(cx, y, cw, h, cat, more, { tone: 'purple' });
  if (cat === 'Test Data') {
    d.text(cx + 14, y + 58, 'Automation Defect', { size: 15, weight: 700, fill: C.purple });
    d.text(cx + 14, y + 87, 'Flaky', { size: 15, weight: 700, fill: C.purple });
  }
  d.box(kx, y + (h - kh) / 2, kw, kh, kind, [], { tone });
  d.arrow([[cx + cw, y + h / 2], [kx - 2, y + h / 2]]);
}
// Broken nudge: no usable category + status Broken -> shown as Infrastructure
d.arrow([[kx + kw / 2, 548], [kx + kw / 2, 492]], { dashed: true, color: C.teal, label: 'when the status is Broken', labelAt: [kx + kw / 2, 519] });
d.arrow([[cx + 200, 166], [cx + 200, 256]]);
d.text(cx + 215, 190, 'analysis gives each failure one category', { size: 11.5, weight: 600, fill: C.muted });

d.footer('The kind is derived from the category each time it is shown and is not stored. Grouping and the roll-up to kinds never call a language model.');
d.save(new URL('../failure-analysis.svg', import.meta.url).pathname);
