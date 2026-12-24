// Blog post "How TestLookup scores flaky tests": the two calculations behind the Detected tab.
import { Diagram, C } from './lib.mjs';
const d = new Diagram(1200, 790, {
  title: 'How a flakiness score and a recommendation are computed in TestLookup',
  desc: 'Stored results of the last 30 days (test_cases and test_case_history) feed two separate calculations. refresh_flaky_coach rebuilds the Detected list: tests with at least 3 results, a pass and a failure, and a recommendation from the failure rate with a flip check. recompute_flaky_scores computes four signals for each test with at least 5 results, result_volatility weight 0.45, retry_rate weight 0.25, environment_instability weight 0.20 and duration_variance weight 0.10, and compute_score stores their weighted mean in the flaky_score table with a confidence band from the number of results. The Likely cause line is not stored; get_flaky_coach works it out on each page load, and adds tests a person marked as flaky during triage. Neither result quarantines a test: a QA lead approves a quarantine request.',
});
d.heading('Two calculations behind the Detected tab', 'Both read stored results of the last 30 days. Neither calls a language model, and neither quarantines a test.');

// Input
d.box(40, 116, 230, 484, 'Stored results', [
  'test_cases and test_case_history',
  'for the project, last 30 days',
  'by received time.',
  '',
  'Per result: status, error',
  'message, stack trace,',
  'retry_count, is_flaky_run.',
  '',
  'Per run: environment, or the',
  'CI provider and branch class.',
  '',
  'Per test: perf_baselines',
  '(mean_ms, stddev_ms),',
  'not limited to 30 days.',
], { tone: 'blue' });

// Lane A: the Detected list
const AX = 310, AY = 116, AW = 850, AH = 158;
d.frame(AX, AY, AW, AH, 'Detected list: on Refresh, or when the project has no stored list');
const ay = AY + 24, ah = 116;
d.box(AX + 16, ay, 250, ah, 'refresh_flaky_coach', [
  'Tests with 3 or more results,',
  'at least one pass and one',
  'failure. Newest 30 results each.',
], { tone: 'purple' });
d.box(AX + 290, ay, 284, ah, 'Recommendation', [
  'Failure rate: 50% Quarantine, 25%',
  'Investigate, 10% Monitor, else Healthy.',
  'Under 2 flips: never Quarantine.',
], { tone: 'amber' });
d.box(AX + 598, ay, 236, ah, 'flaky_coach_results', [
  'One row per test: failure rate,',
  'Wilson interval, impact,',
  'newest 10 statuses.',
], { tone: 'neutral' });
d.arrow([[270, ay + ah / 2], [AX + 16, ay + ah / 2]]);
d.arrow([[AX + 266, ay + ah / 2], [AX + 290, ay + ah / 2]]);
d.arrow([[AX + 574, ay + ah / 2], [AX + 598, ay + ah / 2]]);

// Lane B: the score
const BX = 310, BY = 308, BW = 850, BH = 292;
d.frame(BX, BY, BW, BH, 'Flakiness score: nightly at 06:10 UTC, on Refresh, after a project import');
const by = BY + 24, sh = 56, sg = 8, colH = sh * 4 + sg * 3;
d.box(BX + 16, by, 232, colH, 'recompute_flaky_scores', [
  'score_project reads at most',
  '200,000 results, newest first,',
  'and scores at most 500 tests',
  'in one pass, not ranked.',
  '',
  'Under 5 results: no score',
  'is stored.',
], { tone: 'purple', titleSize: 14.5 });
const sx = BX + 272, sw = 314;
const signals = [
  ['result_volatility × 0.45', 'Flips ÷ adjacent result pairs.'],
  ['retry_rate × 0.25', 'Share of results with an in-run retry.'],
  ['environment_instability × 0.20', 'Pass rate per environment vs overall.'],
  ['duration_variance × 0.10', 'stddev_ms ÷ mean_ms, capped at 1.'],
];
signals.forEach(([title, line], i) => {
  const y = by + i * (sh + sg);
  d.box(sx, y, sw, sh, title, [line], { tone: 'purple', titleSize: 14 });
  d.arrow([[BX + 248, y + sh / 2], [sx, y + sh / 2]]);
  d.arrow([[sx + sw, y + sh / 2], [BX + 610, y + sh / 2]]);
});
d.box(BX + 610, by, 224, colH, 'compute_score', [
  'Weighted mean of the four',
  'rates, 0 to 1, 4 decimals.',
  '',
  'Stored in flaky_score with',
  'its components and weights.',
  '',
  'confidence from the count',
  'only: 5 to 9 low, 10 to 19',
  'medium, 20 or more high.',
], { tone: 'neutral' });
d.arrow([[270, by + colH / 2], [BX + 16, by + colH / 2]]);

// What follows
d.box(40, 660, 1120, 86, 'What reads these numbers', [
  'The Detected tab shows both for each test. A recommendation or a score never quarantines a test, and the release gate and testlookup ci-verdict read neither.',
  'A quarantine starts when an account with the QA Lead role approves a request. From then on, new results of the test get the quarantined tag when they are stored.',
], { tone: 'green' });
d.text(40, 622, 'A flip is a change between failed (FAILED or BROKEN) and not failed in two adjacent results of one test, in the order the runs were received.', { size: 12.5, fill: C.muted, maxW: 1120 });
d.text(40, 641, 'Not stored: the Likely cause line is worked out on each page load. Tests a person marked as flaky during triage are added to the list.', { size: 12.5, fill: C.muted, maxW: 1120 });
d.save(new URL('../blog-how-flaky-tests-are-scored.svg', import.meta.url).pathname);
