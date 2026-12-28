# How TestLookup decides Go or No-Go for a release

*The release gate is a fixed rule over the latest result of each test in a release, plus the open defects that affect it.*

A release is tested by many pipeline runs over days or weeks. The same test fails on Monday and passes on Friday. Asking "did the last run pass" answers a different question from "can this release go out", and adding up every result lets one test that was re-run ten times outweigh nine that ran once.

TestLookup is an open-source software test intelligence product. Its release gate answers the second question with three possible verdicts: `GO`, `NO_GO` or `NOT_EVALUATED`. No model is involved. The rule lives mostly in `backend/app/services/release_rollup_service.py` and `release_gate_service.py`.

![How the release gate decides. It takes the latest result of each test in the runs linked to the release and asks four questions in order: fewer than 5 tests with a result, a failed test that is not quarantined, too much data to read in full, or a run that rejected some results. The first yes gives NOT_EVALUATED or NO_GO, and no match gives GO. Open defects are then added and the worse verdict wins. The result is saved as a snapshot with no override. Two gate policy settings can make the verdict stricter.](../diagrams/blog-how-the-release-gate-decides.webp)

*One evaluation, in the order the code runs it.*

## How a run reaches a release

When a run is ingested, `release_linker.link_run_or_default` tries five steps and stops at the first that produces a release. Each link stores which step made it in `link_source`.

| Order | Step | `link_source` | Detail |
|---|---|---|---|
| 1 | The run names a release | `explicit_client` | Name compared with `lower()`. An unknown name creates a release in `planning` |
| 2 | GitHub milestone on the run's pull request | `external_match` | Needs a GitHub integration. Returns nothing in offline mode |
| 3 | Attribution rule | `rule_match` | Enabled rules ordered by `priority`, then `created_at`, then `id`. Branch, build number and tag use a glob; environment must match whole |
| 4 | Cut-off window | `cutoff_window` | `cutoff_start_at` to `cutoff_end_at` holds the execution time. Narrowest window first, then lower version. The release's status is not checked |
| 5 | Active release when the tests ran | `active_release` | Read from the activation interval, not from today's flag |

Step 5 always has something to return. Every project is created with an active placeholder release named `Unreleased` (`AUTO_RELEASE_NAME`), and if a project is ever found without an active release at ingest, one is created. The comment on that constant says why it is not a guessed version number: runs would collect under a version that may never exist.

Both orderings that can tie end in `id`. The docstring of `release_attribution.py` gives the reason: a wrong attribution is invisible, because the run still shows a release, only the wrong one.

**Primary and secondary links.** A run can be linked to more than one release, but one link is its primary. The first link a run gets is primary. A later automatic link is added as secondary. When a person links the run by hand (**Link Run** or **Change release**, both stored as `manual_ui`) and the run was not already linked to that release, the new link becomes primary and the old one is kept as secondary. A partial unique index allows only one primary link per run, and the choice is copied to `test_runs.primary_release_id`.

The gate reads primary links only. A run with a secondary link to a release counts in that release's tiles, never in its verdict.

## What the gate reads

`build_rollup` selects the runs whose `primary_release_id` is the release, pinned to the release's own project. It sorts them oldest first by `start_time` (falling back to `created_at`), with the run id as tie-break, and walks every result. The identity of a test is its suite name plus its fingerprint. The fingerprint alone is a hash of class and test name, so two suites that each have a `test_login` would otherwise become one entry.

The result is one status for each distinct test: its latest.

- **A failure stands until the test runs again.** A later `SKIPPED` or `UNKNOWN` result does not replace `FAILED` or `BROKEN`. A later skip does replace a pass.
- **`BROKEN` blocks like `FAILED`.** The code comment: a test that errored before asserting anything did not prove the code works.
- **Evidence is `PASSED`, `FAILED` and `BROKEN`.** Skipped and unrecognised results stay in the denominator but are not evidence. Pass rate is passed over evidence, not over the denominator.
- **Quarantine is read from the result row.** At ingest, a test under an approved quarantine gets the tag `quarantined` on its result, while the `flaky_auto_quarantine` flag is on for the project. The rollup keeps the mark of the latest result. A quarantined failure stays in every count; only the verdict sets it aside. The evaluation response names them under `scorecard.quarantined_failures`.

The read is capped at 2,000 runs (`MAX_RUNS`, newest kept) and 500,000 results (`MAX_CASES`). Hitting either cap sets `truncated`. A run that rejected results at ingest is recorded in `incomplete_runs`.

![A release card and its detail. The card shows verdict Go, pass rate 100.0% over 16 tests, evidence 16 of 16 in scope, 4 runs. Below are the tiles Runs 4, Tests 40, Passed 37, Failed 3, Pass rate 93.8%, then the Release gate panel with Passed 16, Failed 0, Broken 0, Skipped 0, Unknown 0, and the Against the baseline block.](../guides/images/release-go-no-go-release-detail.png)

*The same release counted two ways. The gate panel counts 16 distinct tests by latest result. The Runs, Tests, Passed and Failed tiles add up 40 results across every linked run, and the Pass rate tile is the average of the runs' pass rates.*

## The evaluation order

`decide` applies four checks. The first that matches returns.

1. **Evidence floor.** Fewer than 5 distinct tests with evidence (`MIN_EVIDENCE`): `NOT_EVALUATED`.
2. **Blocking tests.** Any test whose latest result is `FAILED` or `BROKEN` and is not quarantined: `NO_GO`, with one reason per test.
3. **Truncated read.** A cap was hit: `NOT_EVALUATED`. A blocker found in part of a release still blocks, which is why this check comes after the blocking check.
4. **Incomplete runs.** A run rejected results: `NOT_EVALUATED`, because the missing rows could hold failures.
5. Otherwise `GO`.

`evaluate_release` then asks `release_defect_service` for a second verdict and keeps the worse of the two, ranked `NO_GO` over `NOT_EVALUATED` over `GO`.

- A defect counts when it is Open or In progress and affects the release. It affects the release if its `affects_releases` list names it. If that list is empty, the release it was found in is used instead.
- An open `CRITICAL` or `HIGH` defect gives `NO_GO`.
- An open defect with no severity gives `NOT_EVALUATED`. Per the module docstring, this is so the gate cannot be passed by leaving a field blank.

There is no pass-rate threshold in this path. A release at 60% where every failure is quarantined is `GO`, and one at 99.9% with a single unquarantined failure is `NO_GO`. Pass rate is reported beside the verdict.

## Where the gate policy fits

Mostly it does not. TestLookup has gate policies, with a risk-score Go threshold (default 20), a No-Go threshold (55), a pass-rate minimum (`RELEASE_PASS_RATE_THRESHOLD`, default 90) and a hard floor factor (0.7). Those drive the recommendation for one run, which can be `GO`, `CONDITIONAL_GO` or `NO_GO`, and which a QA lead can override.

`decide` takes no policy. Two settings of the project's policy are applied after it, and they can only make the verdict stricter: **PR test review (release only)**, which asks for reviewed pull request test evidence, and **Test plan runs block the release**, which counts the manual runs that name the release. When one of them decided what counts, the stored verdict names that policy. The verdict column accepts `CONDITIONAL_GO`, but a comment in `release_gate_decision_service.py` states that nothing emits it for a release. So a release is `GO`, `NO_GO` or `NOT_EVALUATED`, and its numbers (5, 2,000, 500,000, Critical and High) are constants in code.

## A worked example

Release `2.4.0` has three primary runs of `PaymentsSuite`. A QA lead approved a quarantine for `test_export` between run 2 and run 3.

| Test | Run 1 (Mon) | Run 2 (Wed) | Run 3 (Fri) | Latest |
|---|---|---|---|---|
| `test_login` | PASSED | PASSED | PASSED | PASSED |
| `test_transfer` | PASSED | PASSED | PASSED | PASSED |
| `test_payee_add` | PASSED | PASSED | | PASSED |
| `test_payee_limit` | PASSED | PASSED | | PASSED |
| `test_statement` | PASSED | | SKIPPED | SKIPPED |
| `test_refund` | FAILED | PASSED | | PASSED |
| `test_search` | FAILED | SKIPPED | | FAILED |
| `test_export` | | BROKEN | FAILED, tagged `quarantined` | FAILED, quarantined |

Eighteen results, eight distinct tests. `test_statement` ends as skipped, and `test_search` stays failed.

- Denominator 8. Evidence 7 (5 passed, 2 failed). Pass rate 5 ÷ 7 = 71.43%.
- Check 1: 7 is not under 5.
- Check 2: `test_search` is failed and not quarantined. Verdict `NO_GO`, one blocker. `test_export` is set aside.

Run 4 arrives on Saturday with `test_search` passing. Now 6 of 7 pass (85.71%), nothing blocks, no cap is hit, no run is incomplete: the test verdict is `GO`. With no open defect affecting the release, the release verdict is `GO`. The evaluation response lists `test_export` under `quarantined_failures`; the stored verdict shows one failed test in its counts and no name. An open High defect against `2.4.0` would keep it `NO_GO`.

## A verdict is a stored row

Attribution and quarantine tagging happen at ingest. The rollup and the checks do not run until someone asks. `POST /api/v1/releases/{id}/gate/evaluate` locks the release row, evaluates, and appends a row to `release_gate_decisions` holding the verdict, denominator, evidence count, status counts, run ids, attribution mix and blocking reasons. The previous row is kept with `is_current = false`. `?record=false` previews without writing.

`GET /api/v1/releases/{id}/gate` returns the stored row and does not recompute. Saturday's run 4 does not change Friday's `NO_GO`. The read compares the stored run ids with the release's primary runs now. With the example's values filled in by hand, and trimmed to the fields discussed here, the response has this shape:

```json
{
  "verdict": "NO_GO",
  "blocking_reasons_display": ["test_search (PaymentsSuite) is FAILED"],
  "blocking_total": 1,
  "scorecard": {
    "denominator": 8,
    "evidence_count": 7,
    "pass_rate": 71.43,
    "run_count": 3,
    "measured": true,
    "evidence_floor": 5
  },
  "from_snapshot": true,
  "stale": true,
  "runs_added_since": 1,
  "runs_removed_since": 0
}
```

`stale` is `null` when it cannot be told: the stored row has no run ids, or it was decided at the run cap. A release that was never evaluated answers 404, which is different from a stored `NOT_EVALUATED`.

**Phases and the baseline** reuse the same code. A phase gate is `build_rollup` narrowed to runs whose primary link carries that phase, then `decide`. Defects are not applied, and stored exit criteria are not checked (`exit_criteria_evaluated` is `false`). An empty phase is `NOT_EVALUATED`, not `GO`. With the `release_phase_gate_enforcement` flag on, completing a phase whose gate is not `GO` needs a reason. The baseline comparison builds a live rollup of both releases and returns `comparable: false` with a reason when there is no baseline or either side is not measured.

## The gate in a pipeline

`testlookup release gate <release>` reads the stored verdict and turns it into an exit code.

| Exit | Meaning |
|---|---|
| `0` | `GO` |
| `1` | `NO_GO` |
| `3` | No verdict: never evaluated, or `NOT_EVALUATED` |
| `2` | Error: server unreachable, key refused, unknown release, bad flag (`--fail-open` covers request errors, not a bad flag) |

Errors fail closed. `--fail-open` turns a request error into exit 0 with a warning; it does not change exit 3. `--fail-on CONDITIONAL_GO` exists, but a release never returns it.

The command has two forms, and `--json` prints `{"release_id": ..., "gate": ...}` with a different `gate` in each.

| Form | Call | What `gate` holds |
|---|---|---|
| `release gate <release>` | `GET /gate` | The stored body above, with `stale`, `runs_added_since`, `runs_removed_since`, `from_snapshot`, `decided_at`, `blocking_reasons_display` and `blocking_total`. `null` when the release was never evaluated |
| `release gate <release> --evaluate` | `POST /gate/evaluate` | The evaluation response: `verdict`, raw `blocking_reasons`, the live `scorecard` (with `truncated` and `quarantined_failures`), `defects`, `decision_id` and `recorded`. No `stale` fields |

`--evaluate` records a new verdict and exits on it. It does not read the stored row afterwards.

**Who may call it.** Evaluating needs the QA Lead role. With an API key, the key's owner must hold that role, and a key that has a scope list must include `project:admin`. Reading needs project membership. A key with a scope list also needs `project:read` (or `project:admin`).

**Two recipes.** With a `project:admin` key, evaluate and use the exit code:

```bash
testlookup release gate "$RELEASE" --project "$PROJECT" --evaluate
```

With a read-only key, read the stored verdict, then refuse one that no longer covers the release's runs. Do not add `--evaluate` here: its output has no `stale` field, so the check would always fail.

```bash
set -e
testlookup release gate "$RELEASE" --project "$PROJECT" --json > gate.json
jq -e '.gate.stale == false' gate.json
```

The first command stops the job on exit 1, 3 or 2. The `jq` check fails when `stale` is `true` or `null`.

## What it does not do

- It does not apply a pass-rate threshold or the policy's risk bands to a release, and it has no in-between verdict.
- It cannot be overridden. A verdict changes only when the inputs change and someone evaluates again.
- It does not re-evaluate when a run arrives. `stale` is in the API and CLI output only; no page shows it.
- It does not notice a result that changes inside a run it already counted.
- It does not stop a release from being marked Released. That check looks at phases only.
- It does not know which suites a release must run. Five tests with evidence satisfy the floor. `testlookup release evidence` is the separate check for named suites.
- Quarantine is not retroactive. A failure stored before the quarantine was approved keeps blocking until the test runs again.
- The quarantine tag is matched on the fingerprint alone, across the project. The gate's key is suite plus fingerprint, so a quarantine also sets aside a test with the same class and name in another suite.
- The stored verdict does not keep the list of quarantined failures. It is only in the evaluation response.
- "Latest" follows the run's `start_time`. An upload that does not send an execution time (`--executed-at` on the CLI) is stamped at ingest, so a late upload of old results can count as the newest. Runs ingested through the object-storage path are always stamped at ingest; that path has no execution-time field.

## Try it

1. Install the CLI from a clone (`pip install ./cli`) or from the wheel your instance serves, as described in [Getting started for developers and SDETs](../getting-started/developer-sdet.md).
2. Upload two or three result files with `testlookup upload file results.xml --project <project-id> --build <build> --release "2.4.0"`.
3. Run `testlookup release gate "2.4.0" --project <project-id> --evaluate --json` and read `gate.verdict`, `gate.blocking_reasons` and `gate.scorecard`.
4. Upload one more run, then run the command with `--json` and without `--evaluate`, and check `gate.stale` and `gate.runs_added_since`.

The web app steps are in [the Go or No-Go guide](../guides/release-go-no-go.md).

## Related

- [Track testing progress for a release and decide Go or No-Go](../guides/release-go-no-go.md)
- [Getting started for QA leads and release managers](../getting-started/qa-lead-release-manager.md)
- [Find and manage flaky tests](../guides/flaky-tests.md), for quarantine
- [Release gates](../../../../user-guide/release-gates.md) and [Defects](../../../../user-guide/defects.md) in the user guide
- [CLI, SDK and MCP](../../../../user-guide/cli-sdk-mcp.md)
- [Feature flags](../../../operations/feature-flags.md) and [Configuration](../../../operations/configuration.md)
