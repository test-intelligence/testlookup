# How TestLookup scores flaky tests and runs a quarantine

*A flakiness score in TestLookup is a weighted mean of four measured rates, a recommendation is a failure rate with a flip check, and a quarantine is a reviewed state machine. None of it calls a language model.*

A test that passes and fails on the same code turns a build red for no reason and teaches the team to rerun instead of read. TestLookup is an open-source software test intelligence product, and its answer has three parts: a score that says how unstable a test is and on what evidence, a recommendation that refuses to call a broken test flaky, and a quarantine that a person approves and that a nightly job rechecks.

![Two calculations over the last 30 days of stored results. The Detected list takes tests that both pass and fail and turns the failure rate of the newest 30 results into Quarantine, Investigate, Monitor or Healthy. The flakiness score combines pass and fail changes (0.45), retries (0.25), environment differences (0.20) and duration changes (0.10) into a score from 0 to 1. A quarantine starts only when a QA lead approves a request.](../diagrams/blog-how-flaky-tests-are-scored.webp)

## A flip, and why intermittent means two

Everything starts from one definition in `backend/app/services/flaky_signals.py`. A result is a failure when its status is `FAILED` or `BROKEN`. A flip is a change between failed and not failed in two adjacent results of the same test. One constant is imported by the detectors that decide whether a test is intermittent:

```python
MIN_FLIPS_FOR_INTERMITTENCY = 2
```

The comment above it gives the reason. One flip is a state change: the test broke, or it was fixed. Only at the second flip does the test return to a state it had already left, which is what intermittent means. The constant lives in one place because three detectors had each derived flakiness from a failure ratio alone, and each had admitted stable regressions as flaky.

## The score: four rates and a weighted mean

`flaky_score_service.compute_score` takes four signals, each already a rate between 0 and 1, and returns their weighted mean rounded to 4 decimals.

| Signal | How it is computed | Weight |
|---|---|---|
| `result_volatility` | Flips divided by the number of adjacent result pairs (results minus 1) | 0.45 |
| `retry_rate` | The share of results where `retry_count` is above 0 or `is_flaky_run` is set | 0.25 |
| `environment_instability` | The mean distance between each environment's pass rate and the overall pass rate, times 2, capped at 1 | 0.20 |
| `duration_variance` | `stddev_ms / mean_ms` from the test's row in `perf_baselines`, capped at 1 | 0.10 |

The module's docstring calls the weighted mean "deliberately the dullest possible combiner". A windowed Bayesian posterior was the obvious design, but a census of the projects on the reference deployment found a median of 5 to 12 runs per test, and a posterior over so few observations is mostly its prior. Volatility weighs most because a flip on unchanged code is the closest thing to direct evidence. Duration weighs least because, as the code says, a slow test is not a flaky test.

**What history a test needs.** `score_project` reads the results of the last 30 days, counted from when each run was received. A test with fewer than 5 results (`MIN_OBSERVATIONS`) gets no score and no row, because a stored zero would read as "measured, and clean". The page shows "insufficient".

**Confidence is a separate field.** It comes from the number of results only: 5 to 9 is `low`, 10 to 19 is `medium`, 20 or more is `high`. A test seen 5 times and a test seen 500 times can both score 0.5.

**Weights are stored with each score.** Every `flaky_score` row holds its components and weights, so anyone can recompute a score from the API:

```json
{
  "test_fingerprint": "…",
  "test_name": "…",
  "score": 0.2198,
  "components": {"result_volatility": 0.444, "retry_rate": 0.0, "environment_instability": 0.0, "duration_variance": 0.2},
  "weights": {"result_volatility": 0.45, "retry_rate": 0.25, "environment_instability": 0.2, "duration_variance": 0.1},
  "observation_count": 10,
  "confidence": "medium"
}
```

That is one entry of `items` from `GET /api/v1/analytics/flaky-scores`, trimmed, with the values of the example below.

### Which signals your reports really feed

| Signal | Fed by | Stays 0 when |
|---|---|---|
| `retry_rate` | `retry_count` and `is_flaky_run`, set by two parsers: Playwright JSON (attempts beyond the first, and Playwright's own `flaky` status) and Allure (several results with the same `historyId` in one upload) | The reports come from any other parser, JUnit XML included, or from a reporter SDK: a live `test_result` event has no retry field |
| `environment_instability` | The run's `environment` value. Without one it is derived: the OpenShift namespace, or the CI provider, with a branch class (`mainline`, `release` or `topic`) when the run has a branch. Runs with none of these are left out | Fewer than two known environments have results |
| `duration_variance` | `perf_baselines`, a running mean and standard deviation per test, not limited to 30 days | The feature flag `perf_regression_detection` was never on. It is on for a new install, not for an upgraded one |

A project that uploads JUnit XML and whose runs all resolve to a single known environment can score at most 0.55, and at most 0.45 if its duration baseline was never fed. Fewer projects sit under that ceiling than it sounds. A project that builds `main` and feature branches on one CI system has two environments, and a run with a CI provider and no branch is still a known environment of its own. It holds, for example, when every run sends the same `environment` value, runs in the same OpenShift namespace, comes from one CI provider and one branch class, or carries none of these. Compare scores inside a project, not across projects.

## A worked example

Take a test with ten results in the window, oldest first:

```text
P P F P P P F F P P
```

Flips happen after results 2, 3, 6 and 8: 4 flips over 9 adjacent pairs, so `result_volatility` is 0.444. Suppose JUnit XML reports from one environment, and a baseline of 2,000 ms mean and 400 ms standard deviation.

| Signal | Value | × weight |
|---|---|---|
| `result_volatility` | 0.444 | 0.1998 |
| `retry_rate` | 0 | 0 |
| `environment_instability` | 0 | 0 |
| `duration_variance` | 400 / 2000 = 0.2 | 0.0200 |
| **Score** | | **0.2198**, confidence `medium` |

Now suppose the same ten results came from Playwright with a retry on three of them, and from two environments: six results on one, all passed, and four on the other, with the three failures. `retry_rate` is 0.3. The pass rates are 1.0 and 0.25 against 0.7 overall, so the distances are 0.3 and 0.45, their mean is 0.375, and `environment_instability` is 0.75.

```text
0.444 × 0.45 + 0.3 × 0.25 + 0.75 × 0.20 + 0.2 × 0.10 = 0.4448
```

For contrast, a test that passed five times and then failed five times has 1 flip over 9 pairs. Its volatility is 0.111 and its score, with no other signal, is 0.05, although half of its results failed. The test broke. It is not flaky.

In the screenshot, 0.68 × 0.45 + 0.70 × 0.25 + 0.88 × 0.20 + 0 × 0.10 = 0.657, displayed as 0.66.

![The evidence under a Detected row: flakiness score 0.66, high confidence over 23 observations, and one line for each of the four signals as value times weight](../guides/images/flaky-tests-evidence.png)

## The Detected list, its bands and the likely cause

The recommendation on the **Detected** tab does not come from the score. `refresh_flaky_coach` takes every test with at least 3 results in the last 30 days, keeps the newest 30 results of each, drops tests that lack either a pass or a failure, and divides failures by results.

| Failure rate | Recommendation |
|---|---|
| 50% or more | `QUARANTINE`, but only with 2 or more flips in those results. Otherwise `INVESTIGATE` |
| 25% up to 50% | `INVESTIGATE` |
| 10% up to 25% | `MONITOR` |
| Under 10% | `HEALTHY` |

A second check lowers `QUARANTINE` to `INVESTIGATE` when the test rarely flips and fails with one repeated error (volatility 0.20 or less, error diversity under 0.5, no retry). Tests that a person marked as flaky during triage are added to the list as `INVESTIGATE` whatever their history. The broken test above fails 50% of the time with 1 flip, so it reads `INVESTIGATE`, with the advice "Treat as a regression, not a flake".

Each row stores its newest 10 statuses. A row with fewer than 2 flips among them carries the mark "consistent failure: look for a regression" and is left out of the page's count of flaky tests. The row also stores a Wilson 95% interval for the failure rate.

The **Likely cause** line is not stored with the row. It is worked out each time the page loads, from the test's newest 30 results at that moment, so it can change after an upload even though the recommendation beside it waits for **Refresh**. The first match wins.

| Order | Condition | Likely cause (first words) |
|---|---|---|
| 1 | Any result recorded a retry | Framework-confirmed in-run retry flake |
| 2 | Volatility 0.40 or more, and error diversity 0.5 or more | Environmental / infrastructure noise |
| 3 | Stack trace diversity 0.5 or more | Concurrency / race condition |
| 4 | Volatility 0.20 or less, and error diversity under 0.5 | Low volatility with a single repeated error |
| 5 | Volatility 0.40 or more, and error diversity under 0.5 | Intermittent flake |
| 6 | None of the above | Emerging / low-volatility flake |

Diversity is the number of distinct error lines (or stack traces) divided by the number of failures that have one, after run-specific values are normalised. One thing overrides the table: a gradient-boosting classifier trained nightly on past approve and reject decisions, which a new install does not have. When it gives a test 0.30 or less, the line reads as a likely real failure.

## When the numbers are recomputed

Neither stored number changes when a run is uploaded.

| Result | Stored in | Recomputed |
|---|---|---|
| Detected list | `flaky_coach_results` | When someone with the QA Engineer role presses **Refresh**, and once when the page is opened for a project with no stored list |
| Score | `flaky_score` | By the Celery task `recompute_flaky_scores`: every night at 06:10 UTC for each active project, when **Refresh** queues it for one project, and after a project import |

One scoring pass reads at most 200,000 results for a project, newest first, and logs a warning when that cuts the window. It then scores every test in those results. There is no limit on the number of tests.

## The quarantine state machine

A score or a recommendation never quarantines a test. A quarantine is a row in `flaky_quarantine_requests`, and only `flaky_quarantine_service.py` is meant to change its status. The workflow sits behind the feature flag `flaky_auto_quarantine`. Despite its name, the flag only enables the workflow.

| Status | How a request gets there | Who |
|---|---|---|
| `PROPOSED` | A proposal from the page, the API or the MCP server, or from the flaky stage of a deep investigation | An account with the QA Lead role, or the analysis pipeline |
| `QUARANTINED` | Approve. Or a recheck that found fewer than 10 results | QA Lead. The nightly job |
| `REJECTED` | Reject | QA Lead |
| `EXPIRED` | The proposal is older than 7 days | The nightly job at 04:00 UTC |
| `RECHECK_SCHEDULED` | `recheck_at` has passed | The nightly job |
| `RE_QUARANTINED` | The recheck found 10 or more results and 10% or more failed | The nightly job |
| `RELEASED` | Release, or the recheck found under 10% failed, or the pass streak with automatic release on | QA Lead, the nightly job, or the run that completed the streak |

A test has at most one live request at a time. Approval sets `QUARANTINED` directly. The agent action `quarantine.apply`, once a QA lead approves it, proposes and approves in one step. The enum also lists `DETECTED` and `APPROVED`, and nothing sets them.

Approval sets two dates.

| Field | Default and range | What it does |
|---|---|---|
| `quarantine_duration_days` | 14, 1 to 90, set through the API field or `testlookup quarantine approve --days` | The recheck window. One day before it ends, the recheck counts the passed and failed results since the quarantine started. Fewer than 10: the window is extended by 7 days. 10 or more: the test is released, or a new window of the same length starts |
| `sla_days` | 14, 1 to 365, from the project's policy | Sets `stale_at`. A quarantine past that date is marked stale and one notification is sent. The SLA ends nothing |

The pass streak is a third way out. Each finished run in which the test passed adds one to a counter, and any failure resets it. At 20 (the policy's `promote_after_passes`) the row is marked ready to promote, or released at once if `auto_promote` is on. It is off by default.

By default the proposer may approve their own proposal, and so may an API key whose owner is a QA lead or administrator and that has the `project:admin` scope, or no scopes at all. `QUARANTINE_APPROVER_MUST_DIFFER=true` and `GOVERNANCE_REQUIRES_INTERACTIVE_SESSION=true` tighten that.

## What a quarantine changes downstream

The effect is one tag. When a run is stored, `_apply_quarantine_tags` looks up the tests in `QUARANTINED`, `RECHECK_SCHEDULED` or `RE_QUARANTINED` and adds the tag `quarantined` to their results in that run. Only the server writes it: the tag is removed from every upload, because a client that could send it would exempt its own failures.

Two readers act on the tag. The release gate takes each test's latest result in the release and lists a failed or broken one as blocking unless that result is tagged. The run recommendation does not count a tagged failure among the failures that hold a release. Separately, `testlookup ci-verdict` reads the project's quarantine manifest when it runs and exits 0 when every failure of the run is on it.

The tag changes the verdict and nothing else. The test still runs, and its failures stay in the release's pass rate and totals. The rollup lists them under `quarantined_failures`, so a Go that set failures aside does not read as a clean one. The tag does not reach back: a failure stored before the approval keeps blocking the gate until the test runs again. After a release from quarantine, the next result counts again.

## What it does not do

- It does not tell a flaky test from an intermittent product defect. Both flip. The score measures behaviour, not cause.
- It does not skip, retry or disable a test, and it changes nothing in your pipeline.
- It does not keep a stored score that the window no longer supports. A scoring pass that read the whole window removes every score it did not renew: a test that was renamed, removed or switched off, and a test that fell under 5 results. When the 200,000-result limit cut the window, a score goes only after 30 days without renewal.
- It does not count a skipped result. Only passed, failed and broken results count, so a failure next to a skip is not a flip.
- It does not order results by when the tests ran. Flips follow the order in which runs were received, so a late or backfilled upload changes the flip count.
- It does not end a quarantine on a date. The recheck, the pass streak or a QA lead ends one. With the flag off, no tag is written and the manifest is empty, so every failure counts as real.
- It has no CLI command to propose a quarantine or to list scores. Use the API for both.

## Try it

1. Upload at least five runs of the same suite in which one test passes in some runs and fails in others. A Detected row needs 3 or more results with both a pass and a failure, and a score needs 5. [Getting started for developers and SDETs](../getting-started/developer-sdet.md) shows how.
2. Signed in as a QA engineer or above, open **Flaky tests**, select the project and press **Refresh**. Reload after a few seconds and click a row to see the four components.
3. Read the same scores from the API, with a key that has the `project:read` scope:

```bash
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  "https://testlookup.example.com/api/v1/analytics/flaky-scores?project_id=<project-id>"
```

4. Follow [Detect, score and quarantine flaky tests](../guides/flaky-tests.md) to propose and approve a quarantine.

## Related

- [Detect, score and quarantine flaky tests](../guides/flaky-tests.md): the step-by-step guide.
- [Track a release and decide Go or No-Go](../guides/release-go-no-go.md): the release gate.
- [Getting started for QA leads and release managers](../getting-started/qa-lead-release-manager.md): approvals.
- [Quarantine policy and CI gating](../../../../user-guide/flaky-tests.md) in the user guide.
- [Feature flags](../../../operations/feature-flags.md): `flaky_auto_quarantine` and `perf_regression_detection`.
