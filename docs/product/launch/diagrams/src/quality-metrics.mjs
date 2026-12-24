// Quality metrics guide: what a run, an execution and a test are, the pass-rate rule, and how a pass rate is judged.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 784, {
  title: 'How TestLookup counts runs, executions and tests, and how it judges a pass rate',
  desc: 'An example window holds three runs of the same 40 tests. That is 3 runs, 120 executions and 40 unique tests. The 120 executions split into 105 passed, 6 failed, 3 broken and 6 skipped. The pass rate is passed divided by passed plus failed plus broken: 105 of 114, or 92.1 percent. Skipped results are left out. Home, Runs, Trends, Coverage and Explorer count per execution. The Suites list counts each test once by its latest result and keeps skipped tests in the count. With no published gate policy, the Trends chart draws a GO line at 95 percent and a No-Go zone under 90 percent, and the Home banner uses its built-in rule: Go at 95 percent or more with no open defects and at most 5 flaky tests, Conditional from 85 percent with at most 5 open defects, otherwise No-Go.',
});
d.heading('One window of results, counted three ways', 'Example: three runs of the same 40 tests. Each page counts runs, executions or tests. Know which one you are reading.');

// Row A: the three units
const AY = 112, AH = 96, AW = 346, G = 41;
const a1 = 40, a2 = a1 + AW + G, a3 = a2 + AW + G;
d.box(a1, AY, AW, AH, '3 runs', [
  'One upload or one streamed build each.',
  'Runs page, Days with runs, Run cadence.',
], { tone: 'blue', titleSize: 17 });
d.box(a2, AY, AW, AH, '120 executions', [
  'Every test result in the window.',
  'Total executions, Sample, Executions.',
], { tone: 'neutral', titleSize: 17 });
d.box(a3, AY, AW, AH, '40 unique tests', [
  'Each test once, by class and test name.',
  'Unique tests (Coverage), Test cases (Suites).',
], { tone: 'neutral', titleSize: 17 });
d.arrow([[a1 + AW, AY + AH / 2], [a2, AY + AH / 2]]);
d.arrow([[a2 + AW, AY + AH / 2], [a3, AY + AH / 2]]);

// Row B: statuses of the 120 executions
const FY = 254, FH = 118;
d.frame(40, FY, 733, FH, 'The 120 executions by status');
const sw = 165, sy = FY + 24, sh = 74, sg = 14, s1 = 58;
d.box(s1, sy, sw, sh, '105 passed', ['PASSED'], { tone: 'green', mono: true });
d.box(s1 + (sw + sg), sy, sw, sh, '6 failed', ['FAILED'], { tone: 'red', mono: true });
d.box(s1 + 2 * (sw + sg), sy, sw, sh, '3 broken', ['BROKEN'], { tone: 'red', mono: true });
d.box(s1 + 3 * (sw + sg), sy, sw, sh, '6 skipped', ['SKIPPED'], { tone: 'neutral', mono: true });
d.arrow([[a2 + AW / 2, AY + AH], [a2 + AW / 2, FY]]);
d.box(814, FY, 346, FH, 'A failure is failed or broken', [
  'New failures · 24h, Top failing tests and',
  'the flaky counts all treat BROKEN the',
  'same as FAILED.',
], { tone: 'neutral' });

// Row C: the two pass rates
const CY = 418, CH = 124;
d.box(40, CY, 733, CH, 'Pass rate = passed ÷ (passed + failed + broken)', [
  '105 ÷ (105 + 6 + 3) = 92.1%. Skipped results are left out: they are neither a pass nor a fail.',
  'Counted per execution on Home, Runs, Trends, Coverage and Explorer. A window is the sum of its runs,',
  'so a small run cannot pull the figure down as much as a large one.',
], { tone: 'blue', titleSize: 17 });
d.box(814, CY, 346, CH, 'Suites list: the latest result', [
  'Each test counts once, by its latest result.',
  '36 of the 40 tests passed last time: 90.0%.',
  'Here the 2 skipped tests stay in the count.',
], { tone: 'amber' });
d.arrow([[406, FY + FH], [406, CY]]);
d.arrow([[a3 + AW / 2, AY + AH], [a3 + AW / 2, FY - 22], [1178, FY - 22], [1178, CY + CH / 2], [1160, CY + CH / 2]]);

// Row D: how the rate is judged
const DY = 590, DH = 144;
d.frame(40, DY, 1120, DH, 'How a pass rate is judged when no gate policy is published');
const jy = DY + 26, jh = 104;
d.text(58, jy + 12, 'Trends chart', { size: 13, weight: 700 });
const pw = 168, pg = 10, py = jy + 24, ph = 76;
d.box(58, py, pw, ph, 'Under 90%', ['No-Go zone, shaded'], { tone: 'red', titleSize: 14 });
d.box(58 + pw + pg, py, pw, ph, '90% to 95%', ['Below the GO line'], { tone: 'amber', titleSize: 14 });
d.box(58 + 2 * (pw + pg), py, pw, ph, '95% or more', ['GO line or above'], { tone: 'green', titleSize: 14 });
d.text(620, jy + 12, 'Home banner, built-in rule', { size: 13, weight: 700 });
const hw = 168;
d.box(620, py, hw, ph, 'Go', ['95%+, no open defects,', 'at most 5 flaky tests'], { tone: 'green', titleSize: 14, lineSize: 11.5 });
d.box(620 + hw + pg, py, hw, ph, 'Conditional', ['85%+ and at most', '5 open defects'], { tone: 'amber', titleSize: 14, lineSize: 11.5 });
d.box(620 + 2 * (hw + pg), py, hw, ph, 'No-Go', ['Everything else'], { tone: 'red', titleSize: 14, lineSize: 11.5 });
d.footer('With a published gate policy, both read its pass-rate bands (99 / 95 / 90 unless changed) and the Home banner also applies its hard caps.');
d.save(new URL('../quality-metrics.svg', import.meta.url).pathname);
