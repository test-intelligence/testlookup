# Feature inventory 03: flaky tests, releases and Go/No-Go

Verified against source on `main` at `efda6699e` on 30 December 2026 (VERSION `0.1.1` plus the Unreleased CHANGELOG section); first verified at `ff9f251`. The CLI package has its own version, `0.4.0` (`cli/pyproject.toml:7`). All paths are repo-relative. "Default" means the value on a fresh install unless stated.

Roles, lowest to highest: `VIEWER`, `QA_ENGINEER`, `QA_LEAD`, `ADMIN`. Most QA-lead write routes also accept a project API key (`require_role(..., allow_project_key=True)`).

---

## Part A. Flaky tests

### A1. Two separate flaky detectors (read this first)

The Flaky tests page shows two numbers that come from two different calculations. Content must not merge them.

| | "Detected" list (the coach) | Flakiness score (4 signals) |
|---|---|---|
| What it is | A per-project list of tests with both passes and failures in the window, with a failure percentage, a recommendation and evidence | A 0 to 1 score per test, with a confidence band |
| Window | Last 30 days by default (`days` 1 to 365), newest 30 results per test, at least 3 results | Last 30 days, at most 200,000 rows per project per pass |
| When computed | On **Refresh**, and when the page data is rebuilt | Nightly at 06:10 UTC; also queued by **Refresh** for that one project |
| Code | `backend/app/services/test_health_coach_service.py:735-935` | `backend/app/services/flaky_score_service.py:67-93` |

A third, cheaper count feeds the dashboard "Flaky" tile and hard caps: last 10 runs per test, at least 5 runs, failure ratio between 0.1 and 0.9, at least 2 flips (`backend/app/services/metrics_service.py:1030-1045`). It can disagree with the Flaky tests page (`frontend/src/pages/flaky/flakyModel.ts:9-22`).

### A2. Flakiness score (four signals)

- **What it does:** gives each test a score from 0 to 1 as a weighted mean of four rates, and a separate confidence band based only on how many observations exist. Below 5 observations there is no score at all.
- **Weights (exact):** `result_volatility` 0.45, `retry_rate` 0.25, `environment_instability` 0.20, `duration_variance` 0.10. Weights are stored on each score row.
- **Confidence bands:** fewer than 5 observations = `none` (no score, reason such as "only 3 observation(s); 5 required"); 5 to 9 = `low`; 10 to 19 = `medium`; 20 or more = `high`.
- **Duration signal:** coefficient of variation, clamped at 1.0 (`DURATION_CV_CEILING`).
- **Where:** Flaky tests page (`/flaky`), Detected tab, column "Flakiness score (4 signals)" and the row detail.
- **Limits:** scores are per project; a newly uploaded run does not change the score until the nightly sweep or a Refresh; a skipped run is not an observation and is not a flip; a genuine intermittent product bug looks the same as a flaky test.
- **Evidence:** `backend/app/services/flaky_score_service.py:67-72` (weights), `:76-83` (bands), `:88` (ceiling), `:93` (row cap), `:239-249` (floor), `:359-364` (skipped runs left out); `backend/app/worker/celery_app.py:550-552` (06:10 UTC beat); `backend/app/routers/test_health.py:98-131` (Refresh queues the score).

### A3. How a test gets onto the Detected list, and its recommendation

- **Inclusion:** at least 3 results in the window, and at least one pass and one failure (FAILED or BROKEN). A test that only fails is not listed.
- **Recommendation ladder (by failure rate in the window):** 50% or more = `QUARANTINE`; 25% to 50% = `INVESTIGATE`; 10% to 25% = `MONITOR`; below 10% = `HEALTHY`.
- **Regression guard:** a test needs at least 2 pass/fail flips (`MIN_FLIPS_FOR_INTERMITTENCY = 2`) to be recommended for quarantine. A test with 50%+ failures but fewer than 2 flips, or labelled `persistent_regression` (rarely flips, one repeated error), is downgraded to `INVESTIGATE`.
- **Header counts:** "N tests flagged · M flaky (pass and fail alternately) · K quarantine candidates · last 30 days". Only rows with 2 or more flips count as "flaky"; a consistent failure is marked "consistent failure: look for a regression".
- **Evidence shown per test (row detail):** total and failed runs, flaky-since date, failure rate with a Wilson 95% confidence interval, ML flakiness confidence (only when a trained model exists), likely cause, failing step for step-based tests, stabilisation suggestions.
- **Likely-cause codes:** `in_run_retry`, `environmental`, `race_condition`, `intermittent`, `low_volatility`, `likely_regression`, `insufficient_data`, `indeterminate`.
- **Intermittency labels:** `insufficient_data` (under 3 runs or no failures), `intermittent_flaky`, `environmental_flaky`, `low_volatility_flaky`, `persistent_regression`. Volatility thresholds 0.40 (high) and 0.20 (low).
- **Where:** `/flaky` (Detected tab); `GET /api/v1/projects/{project_id}/flaky-coach` (any project member; `days` default 30, `limit` default 50, max 200); `POST /api/v1/projects/{project_id}/flaky-coach/refresh` (`QA_ENGINEER`+).
- **Evidence:** `backend/app/services/test_health_coach_service.py:97-99` (ladder), `:140-161` (flip guard), `:860-868` (inclusion), `:881` (Wilson), `:915-916` (regression downgrade); `backend/app/services/flaky_signals.py:33-34,48,164-185`; `backend/app/services/flaky_investigator.py:102-159,169-268`; `backend/app/routers/test_health.py:60-131`; `frontend/src/pages/flaky/flakyModel.ts:23-80`.

### A4. ML flakiness confidence

- **What it does:** an optional model trained nightly (03:30 UTC) on the project's own past quarantine decisions (approved/quarantined = flaky, rejected = not flaky). At 0.70 or above it supports the flaky verdict; at 0.30 or below it overrides the heuristics to "likely a real failure".
- **Limits:** returns nothing until a model has been trained, which needs past approve/reject decisions. The deterministic signals work without it.
- **Evidence:** `backend/app/services/ml/flaky_confidence.py:314-318`; `backend/app/services/flaky_investigator.py:34-35,114-120`; `backend/app/worker/celery_app.py:313-315`.

### A5. Flaky tests page

- **Route:** `/flaky` (sidebar "Flaky tests"). One project at a time. `/flaky-coach` and `/quarantine` redirect here.
- **Tabs (exact labels):** **Detected**, **Proposed**, **Quarantined**, **History**, **Policy**.
- **Tab contents by status:** Proposed = `PROPOSED`, `DETECTED`; Quarantined = `APPROVED`, `QUARANTINED`, `RECHECK_SCHEDULED`, `RE_QUARANTINED`; History = `RELEASED`, `REJECTED`, `EXPIRED`.
- **Evidence:** `frontend/src/App.tsx:196-198`; `frontend/src/pages/FlakyTestsPage.tsx:160-165`; `frontend/src/pages/flaky/flakyModel.ts:84-88`; `backend/app/models/postgres.py:8432-8441`.

### A6. Quarantine workflow (propose, review, quarantine, release)

- **What it does:** records a reviewed decision that a test is flaky. A quarantined test still runs and is still recorded. TestLookup then leaves its failures out of the release-level gate and out of `testlookup ci-verdict`. TestLookup does not skip, retry or change the test.
- **Feature flag:** `flaky_auto_quarantine`. **On** for a fresh install and for an upgraded install whose flag row was never edited (migration 0219); a row an admin changed keeps its value. Off = proposing returns `503`, the manifest is empty, proposals do not expire.
- **Propose (QA_LEAD+ or project key):** **Propose quarantine** on a Detected row, **Mute** on the Failures page, `POST /api/v1/quarantine`, MCP `propose_quarantine`. One live request per test per project; a repeat proposal updates the existing one.
- **Automatic proposals:** the flaky sentinel stage of the deep-investigation pipeline proposes a test when its verdict is flaky, its failure ratio is at or above the policy threshold (default 0.20) and it has at least the minimum runs (default 10). It looks at the last 20 passed, failed or broken results (skipped runs are left out) and at most 10 flaky-classified tests per pipeline run.
- **Review (QA_LEAD+ or project key):** **Approve** or **Reject** on the Proposed tab or Inbox approvals; `POST /api/v1/quarantine/{id}/approve`, `/reject`. Approval sets the status straight to `QUARANTINED`.
- **Optional two-person rule:** `QUARANTINE_APPROVER_MUST_DIFFER` (default `False`) stops a proposer approving their own proposal. `GOVERNANCE_REQUIRES_INTERACTIVE_SESSION` (default `False`) refuses an API key on approval.
- **Proposal expiry:** an undecided proposal becomes `EXPIRED` after 7 days (nightly maintenance, 04:00 UTC).
- **Due dates:** on approval the quarantine window is 14 days by default (1 to 90 on the request), and the SLA "stale" date comes from the project policy (default 14 days). Past the SLA the row is marked stale and a one-time `test.quarantine_stale` notification is sent.
- **Automatic recheck:** one day before the window ends the nightly job moves the row to `RECHECK_SCHEDULED` and evaluates results since quarantine start. Fewer than 10 results: extended 7 days. Failure ratio under 10%: `RELEASED` automatically ("auto-released after recheck"). Otherwise: `RE_QUARANTINED` with a fresh window and SLA clock.
- **Release (QA_LEAD+ or project key):** **End quarantine**, or **End quarantine now** when the row is "Ready to end quarantine"; `POST /api/v1/quarantine/{id}/release`; MCP `release_quarantine`, `promote_ready_quarantines` (batch cap 10).
- **Pass-streak tracking:** after each finalized run, consecutive fully passed runs are counted. At `promote_after_passes` (default 20): with `auto_promote` on the test is released; with it off (default) the row is flagged "Ready to end quarantine".
- **Audit:** every transition writes to the settings audit log and the project activity feed.
- **Evidence:** `backend/app/services/flaky_quarantine_service.py:59-77` (live vs active states), `:80` (7 days), `:83` (14 days), `:96` (10% recheck threshold), `:100-105` (policy defaults), `:890-915` (propose, flag no-op), `:1051-1110` (approve), `:1382-1390` (expiry), `:1445-1483` (recheck scheduling), `:1484-1620` (recheck cycle), `:1657-1700` (stale), `:1742-1760` (pass streak); `backend/app/routers/flaky_quarantine.py:297-333,335-376,379-383,631-655,234-262`; `backend/app/agents/flaky_sentinel_agent.py:125,199-204,241,346-375`; `backend/app/worker/nightly_schedule.py:15-17`; `backend/app/worker/tasks.py:5444-5477`; `backend/migrations/versions/0219_flaky_quarantine_on.py:44-52`; `backend/app/core/config.py:1209,1235`; `mcp/tools/quarantine.py:20,44,106,133,185,230,302,349`.

### A7. Quarantine policy (per project)

- **Where:** `/flaky?tab=policy`; `GET/PUT /api/v1/projects/{project_id}/quarantine/policy`. Read: any project member. Write: `QA_LEAD`+ or project key.
- **Fields, ranges, defaults (exact):** `sla_days` 14 (1 to 365); `auto_create_defect` off; `auto_promote` off; `promote_after_passes` 20 (1 to 1000); `detection_flip_rate_threshold` 0.20 (0 to 1); `detection_min_runs` 10 (1 to 1000); `max_active_quarantined` 8 (0 to 1000, 0 = no limit).
- **Limits:** `max_active_quarantined` only warns, it never blocks an approval. `PUT` replaces every field. A new SLA applies to later quarantines only. `auto_create_defect` files an internal TestLookup defect, not a Jira issue.
- **Evidence:** `backend/app/models/schemas.py:12029-12039`; `backend/app/routers/flaky_quarantine.py:525,564`; `backend/app/services/flaky_quarantine_service.py:100-105`; `backend/app/services/quarantine_health_service.py:35,89`.

### A8. Quarantine manifest

- **What it does:** a machine-readable list of the tests whose quarantine is in force right now, for CI to read.
- **Where:** `GET /api/v1/projects/{project_id}/quarantine/manifest` (any project member or key with project access); MCP resource `testlookup://projects/{project_id}/quarantine-manifest`.
- **Contents:** only `QUARANTINED`, `RECHECK_SCHEDULED`, `RE_QUARANTINED` rows. Each entry has `fingerprint`, `test_name`, `suite_name`, `class_name`. Sends an `ETag` and answers `304` to `If-None-Match`. Empty when the flag is off.
- **Evidence:** `backend/app/routers/flaky_quarantine.py:436-470`; `backend/app/services/flaky_quarantine_service.py:73-77,773,817`; `mcp/resources/registry.py:137`.

### A9. `testlookup ci-verdict` (fail CI only on real failures)

- **What it does:** after an upload, compares the run's FAILED/BROKEN tests with the quarantine manifest and sets the exit code, with no change to test code.
- **Command (exact):** `testlookup ci-verdict --run "$RUN_ID" --project "$PROJECT_ID"` (the run id may also be positional).
- **Flags (exact):** `--run`, `--project` / `-p` (asserts the run belongs to that project), `--strict` (exit 1 on any failure, quarantined included), `--fail-open` (exit 0 with a warning on API/network errors), `--timeout-seconds N` (default 0 = do not wait; polls every 5 s), `--allow-partial` (judge an unfinished or empty run), `--profile`, `--output` / `-o` `table|json`.
- **Exit codes:** `0` no real failures; `1` at least one non-quarantined failure (or any failure with `--strict`); `2` API/network error, run still in progress, zero tests, uninterpretable results, results rejected at ingest, run closed as STOPPED, or timeout. Fails closed by default. `--fail-open` does not turn a "run not ready" into a pass.
- **Matching:** by fingerprint `sha256(class_name::test_name)[:16]` recomputed client-side, falling back to an exact `(test_name, suite_name)` match.
- **JSON output:** `{verdict: "pass"|"fail", exit_code, strict, counts{real_failures, quarantined_failures, total_failures}, real_failures, quarantined_failures}`; on refusal `{verdict: "unavailable", reason, message, exit_code}`.
- **Limits:** it reads only the quarantine manifest. A test that is flagged flaky but not quarantined counts as a real failure. With the flag off every failure is real.
- **Evidence:** `cli/testlookup_cli/commands/ci_verdict.py:1-28,327-365,385-423`; `cli/testlookup_cli/verdict_logic.py:31-37,40-43,50-85,93-123`; `cli/testlookup_cli/app.py:100`.

### A10. GitHub check run and GitLab commit status (per run)

- **GitHub:** the check run concludes `success` with no failures, `neutral` when every failure is known-flaky or quarantined, otherwise `failure`. "Known-flaky" here is active quarantines plus the Detected (coach) list, which is wider than `ci-verdict`.
- **GitLab:** commit status is `success` or `failed` only. Any failure is `failed`; there is no neutral state.
- **Limit:** both report the run's test results. Neither posts the release-gate verdict.
- **Evidence:** `backend/app/services/github_checks_service.py:775-785,855-865`; `backend/app/services/gitlab_integration_service.py:958-965`.

### A11. Background jobs and pipeline stages for flaky tests

These are scheduled jobs and pipeline stages, not always-on agents.

| Name | What it is | When |
|---|---|---|
| Flaky sentinel | A stage of the deep-investigation pipeline. Investigates up to 10 flaky-classified tests of that run, builds a verdict with evidence, may propose quarantine | Per deep investigation |
| Anomaly detection | Stage 2 of the pipeline. Flags pass-rate regression against a median baseline (10 points, needs 3 prior runs), duration spikes (2x median, at least 1000 ms, 5 samples), and known-flaky tests that failed in the run | Per pipeline run |
| Quarantine maintenance | Expire proposals, schedule and run rechecks, mark stale | Nightly 04:00 UTC |
| Flaky score recompute | Four-signal scores | Nightly 06:10 UTC |
| Flaky confidence training | ML model from quarantine decisions | Nightly 03:30 UTC |
| Flaky classifier calibration | Measures classifier quality | Nightly 05:45 UTC |
| Flaky detection sweep | Detection timing records | Nightly 06:55 UTC |
| Weekly flaky debt reviews | Per-team review text of quarantined tests | Monday 07:10 UTC |

- **Suppression is off by design:** `ALLOW_SUPPRESSION = False` is a code constant. Nothing auto-suppresses a failure on a flaky verdict.
- **Evidence:** `backend/app/agents/workflow.py:93-94,135,702-708`; `backend/app/agents/flaky_sentinel_agent.py:87-125`; `backend/app/agents/anomaly_agent.py:1-19`; `backend/app/core/config.py:1070-1084`; `backend/app/worker/celery_app.py:313-315,445-448,470-472,543-552,582-584`; `backend/app/services/flaky_suppression_gate.py:42`.

### A12. The Fixer

- **What it really does:** for a project where it is enabled, it selects the flakiest tests among **active quarantines**, asks the configured model for a test-code-only patch, checks the patch touches only allowed paths, reruns the test in a sandbox, and in suggest mode opens a **draft** GitHub pull request for a patch that passed every rerun. It never merges.
- **Default state:** disabled, mode `shadow`, runner `none`, schedule `off`. In this state it does nothing visible.
- **Modes:** `shadow` (record only, no PR) and `suggest` (draft PR for validated fixes). `act` is rejected.
- **Defaults (exact):** `test_globs` = `tests/**`, `**/*.spec.*`, `**/*.test.*`; budgets `max_tests_per_run` 3, `max_attempts_per_test` 2, `validation_reruns` 5, `max_concurrent_open_prs` 2; schedules `daily` (06:00 UTC), `weekly` (Monday 06:15 UTC), `off`.
- **Runners:** `none` (always errors "no runner configured"), `docker` (patch applied and rerun in an ephemeral container on the worker), `workflow_dispatch` (reruns the unpatched default branch, records a baseline-only result, never opens a PR). Only `docker` can lead to a PR.
- **Prerequisites for a PR:** `AI_OFFLINE_MODE` off (it defaults to `True`, which blocks fix generation), a configured model, the GitHub integration, the Docker CLI reachable from the worker, a runner image and command template, suggest mode, at least one active quarantine.
- **Where:** **Admin → AI → AI agents** (`/settings/ai-agents`, Fixer card); attempts on `/settings/agent-activity`. `GET /api/v1/projects/{project_id}/fixer/config` (read), `POST /api/v1/projects/{project_id}/fixer/run` (project `QA_ENGINEER`+, returns 202), `GET /api/v1/projects/{project_id}/fixer/attempts`, `GET /api/v1/fixer/attempts/{attempt_id}`. Config is written at `/api/v1/projects/{project_id}/agent-configs/fixer` (QA lead).
- **Run refusals:** 403 disabled; 422 suggest mode with runner `none`; 409 a run already in flight; 503 broker unavailable.
- **Attempt statuses:** `selected`, `diagnosing`, `generating`, `validating`, then `validated`, `rejected_globs`, `failed_validation`, `pr_opened`, `error`, `skipped_budget`.
- **PR outcomes:** polled every 30 minutes; merged = `fixed`, closed unmerged = `not_fixed`.
- **Limits:** changes outside `test_globs`, anything under `.github/`, renames, mode changes, binary sections and symlinks are rejected before any code runs. Candidate selection uses no AI. There is no measured fix success rate in the repo.
- **Evidence:** `backend/app/agents/fixer/state.py:18-30,49-55`; `backend/app/services/fixer_service.py:46-47,114-123,239-257`; `backend/app/routers/fixer.py:167-190,196-255,259,290`; `backend/app/agents/fixer/pipeline.py:9-26,72-76,89,256-274,482-484,715,727`; `backend/app/services/test_patch_policy.py:83-104,109-166` (path and patch checks); `backend/app/agents/fixer/runners.py:685-697,702,923`; `backend/app/core/config.py:584`; `backend/app/worker/celery_app.py:477-491`; `frontend/src/App.tsx:258-259`; `frontend/src/pages/settings/AIAgentsPage.tsx:363-364`.

---

## Part B. Releases and Go/No-Go

### B1. Verdict vocabulary at each level (exact)

| Level | Values | Where it appears | Source |
|---|---|---|---|
| **Run recommendation** (one test run) | `GO`, `CONDITIONAL_GO`, `NO_GO` | Run gate page (`/release-gate`), `GET /api/v1/release-readiness/{run_id}`, runs list filter | `backend/app/services/run_verdict.py:42`; `backend/app/models/postgres.py:3351` |
| Run recommendation under the review gate | `PENDING_REVIEW` (API), shown as **PENDING** in the UI; `ADVISORY_GO`, `ADVISORY_NO_GO`, `ADVISORY_CONDITIONAL_GO` with `allow_advisory=true` (QA lead or admin) | Only when `REVIEW_GATE_ENFORCED` is on (default `False`) and the report is unreviewed | `backend/app/routers/release_readiness.py:53-79`; `backend/app/services/report_distribution_policy.py:227-262`; `backend/app/core/config.py:597`; `frontend/src/pages/ReleaseGatePage.tsx:61,71` |
| Run override | `GO`, `NO_GO`, `CONDITIONAL_GO` | Override form and API | `backend/app/routers/release_readiness.py:151-156`; `backend/app/models/postgres.py:10446` |
| **Release gate** (one release) | `GO`, `NO_GO`, `NOT_EVALUATED`; UI words **Go**, **No-Go**, **Not evaluated**, and **Not evaluated yet** when nobody has evaluated it | Releases page, `GET /api/v1/releases/{id}/gate`, `testlookup release gate`, MCP `get_release_gate`, digests | `backend/app/services/release_gate_service.py:58`; `backend/app/services/release_rollup_service.py:522-566`; `frontend/src/components/releases/gateCopy.ts:14-21` |
| **Phase gate** (one phase of a release) | `GO`, `NO_GO`, `NOT_EVALUATED` | Phase chip on the release page | `backend/app/services/release_phase_gate_service.py:75-76,209` |
| Policy rule action | `BLOCK`, `WARN`, `INFO`; evaluation result `PASS`, `BLOCK`, `WARN` | Gate "Why" tab, policy editor | `backend/app/services/policy_evaluator_service.py:42,53,408-431` |
| Pass-rate band (dashboard readiness) | band `red`/`orange`/`yellow`/`green`; verdict `GO`, `CONDITIONAL`, `NO_GO` (legacy `GREEN`/`AMBER`/`RED`) | Home, Trends, Live | `backend/app/services/metrics_service.py:597,1240-1305` |
| Advisory release evidence status | `never_evaluated`, `insufficient`, `review_required`, `observed_match` | `testlookup release evidence` | `backend/app/routers/releases.py:509-575` |

The release-level decision table can store `CONDITIONAL_GO` (`backend/app/services/release_gate_decision_service.py:36`), but no code path records it for a release (`frontend/src/components/releases/gateCopy.ts:57`).

### B2. The Release entity

- **What it is:** a named group of test runs in one project, with a version, status, planned date, owner, phases, an optional baseline release, and a recorded gate verdict.
- **Where:** Releases (`/releases`, `/releases/:releaseId`), sidebar section RELEASE. The page is readable by `QA_ENGINEER` and above; its write buttons need `QA_LEAD`. The top-bar release picker is available to everyone.
- **Create:** **New release** (name required; version, status Planning / In Progress / Released / Cancelled, planned date, description), or automatically when a run arrives naming a release that does not exist.
- **Roles:** create, edit, activate, sync, link a run, add or update a phase, evaluate the gate, record an outcome: `QA_LEAD`+ (project key accepted on most). Delete a release, delete a phase, unlink a run: `ADMIN`.
- **Sync:** **Sync releases** imports names and links from GitHub milestones or Jira fix versions. Blocked in offline mode or without credentials.
- **Evidence:** `backend/app/routers/releases.py:242,402,595,631,736,819,850,943,1149,1302,1316,1339` and the role lines listed under each; `frontend/src/App.tsx:222-227,336-340`; `frontend/src/components/layout/navConfig.ts:126-138`; `frontend/src/hooks/usePermissions.ts:30-32`.

### B3. Getting runs into a release (attribution)

- **Order used when a run arrives:** (1) the release the run names (`release_name`, `--release`, `TESTLOOKUP_RELEASE`); (2) a GitHub milestone on its pull request; (3) the project's attribution rules; (4) a release whose cut-off window holds the run; (5) the project's active release.
- **Attribution rules:** `/releases/attribution-rules`; `/api/v1/projects/{project_id}/attribution-rules`. Match on branch, build number or tag with `*` and `?`, or environment exactly (case-insensitive). Lowest priority number first. Preview runs a rule against the last 200 runs without saving.
- **Manual:** **Link Run** on a release, or **Change release** on a run (`QA_LEAD`+).
- **Evidence:** `backend/app/services/release_linker.py` (ladder); `backend/app/routers/release_attribution_rules.py`; `backend/app/models/postgres.py:5620-5623`; `frontend/src/App.tsx:195`. (The ladder wording is taken from `frontend/src/content/guide/releases.md:175-183`; this inventory section did not re-trace each rung in `release_linker.py` line by line.)

### B4. Tracking testing progress for a release

- **Phases:** types `planning`, `development`, `code_freeze`, `qa_testing`, `uat`, `staging`, `production`; statuses Pending, In Progress, Completed, Skipped. **Add Phase**, **Copy phases from…** (another release), **Draft from a PRD…** (heading parser, or the configured model when AI mode allows; nothing is saved until Create).
- **Phase gate:** each phase shows Go, No-Go or Not evaluated, computed live from the runs linked to that phase. **Record gate verdict** stores it (`QA_LEAD`+). A phase with no runs is Not evaluated, never Go.
- **Release scorecard:** pass rate, evidence count (tests with a PASSED/FAILED/BROKEN result), tests in scope, run count, count per status, blocking tests, comparison with the baseline release.
- **Portfolio view:** release health counts **In progress**, **Ready to release**, **Blocked**, **Released · 30d**, each with a 12-week sparkline; List and Calendar views; export schedule as `.ics` or `.csv`.
- **Mark as Released:** allowed only when every phase is completed or skipped.
- **Production outcome:** after release, record an `incident` or `rollback` with a reason of at least 3 characters.
- **Limits:** a phase's exit criteria are stored but not checked by the phase gate (`"exit_criteria_evaluated": False`). The 12-week trend uses today's status for past weeks. There is no stored list of required suites or required builds on a release.
- **Evidence:** `backend/app/core/release_planning.py:15-17`; `backend/app/services/release_phase_gate_service.py:75-93,147`; `backend/app/services/release_rollup_service.py:92-93,109,128,138-139,570-600`; `backend/app/services/release_service.py:538-555`; `backend/app/models/postgres.py:5576-5588`; `frontend/src/components/releases/KpiStrip.tsx:131-153`; `frontend/src/components/releases/health.ts:26-39`; `backend/app/routers/releases.py:327,345,362,965,1046,1083,1250,1278`.

### B5. The release-level gate (Go / No-Go / Not evaluated)

- **What it does:** when a QA lead clicks **Evaluate gate** (or **Re-evaluate**, or **Evaluate all in progress**), TestLookup reads the latest result of each test across the release's runs plus open defects, and records a verdict with its inputs. Two gate policy settings, when a policy turns them on, add pull request test evidence and test plan runs to what it reads (steps 7 and 8). It is a snapshot; new runs do not change it until someone evaluates again.
- **Rule (exact):**
  1. Fewer than 5 tests with evidence (`MIN_EVIDENCE = 5`): `NOT_EVALUATED`.
  2. Any test whose latest result is FAILED or BROKEN and is not quarantine-tagged: `NO_GO`, one reason per test.
  3. More runs or results than the read caps (2,000 runs, 500,000 results): `NOT_EVALUATED`.
  4. A run that rejected results at ingest: `NOT_EVALUATED`.
  5. Otherwise `GO`.
  6. Open defects are then combined, worst wins: an open CRITICAL or HIGH defect affecting the release = `NO_GO`; open defects with no severity = `NOT_EVALUATED`.
  7. Pull request test evidence, only when the project's own active policy has the `pr_draft_review` rule enabled, worst wins: a pending draft decision, an unapproved accepted case, a failed test or an unresolved possible bug = `NO_GO` ("PR tests need review or have failures."); missing results, no approved passing test, a release run that cannot be matched to one pull request snapshot, or evidence that is otherwise incomplete = `NOT_EVALUATED` ("PR test evidence is incomplete."). With the rule on, a release whose runs match no pull request is Not evaluated. Without the rule the evidence is recorded with the decision and changes nothing.
  8. Test plan runs, only when the effective policy sets `manual_runs.blocking` and the `test_plan_runs` flag is on, worst wins. Per plan and environment the newest run counts: a failed or blocked case in a closed run = `NO_GO`; a run still open, a closed run with cases not run, or more than 200 plan-and-environment pairs with a run = `NOT_EVALUATED`. Otherwise the runs are shown beside the verdict and change nothing.
- **Latest result per test:** a later SKIPPED or unrecognised result does not clear an earlier failure.
- **Quarantine exclusion:** based on a `quarantined` tag the server adds at ingest to results of tests under an active quarantine. A `quarantined` tag sent by the uploader is not trusted. The exclusion applies to results that arrived while the quarantine was active.
- **Where:** Releases page (card and gate panel); `POST /api/v1/releases/{release_id}/gate/evaluate` (`QA_LEAD`+ or project key); `GET /api/v1/releases/{release_id}/gate` (project members; `404` "This release has not been evaluated yet" is distinct from a `NOT_EVALUATED` verdict; includes `stale` when runs were added or removed since); `GET /api/v1/releases/{release_id}/gate/baseline`; `GET /api/v1/releases/{release_id}/manual-runs` (the release's test plan runs as the gate reads them, and whether they block).
- **Limits:** it does not use the gate policy's thresholds, bands, weights, hard caps or its other rules, and it has no `CONDITIONAL_GO`. The only policy settings it reads are the `pr_draft_review` rule and `manual_runs.blocking`, and both can only make the verdict stricter. It cannot be overridden; it can only be evaluated again. Past release-level verdicts are kept in the database and included in the compliance pack, but there is no API route or page that lists them.
- **Evidence:** `backend/app/services/release_gate_service.py:58,85-185,247,291`; `backend/app/services/release_rollup_service.py:128,138-139,478-491,499-506,522-566`; `backend/app/services/release_defect_service.py:42,192-209`; `backend/app/services/pr_release_evidence.py:25,44-48,68-75,208-232`; `backend/app/services/release_manual_run_service.py:30,96-127`; `backend/app/services/ingestion_pipeline.py:886-917`; `backend/app/routers/releases.py:436-495,576,888-905`; `backend/app/services/release_gate_decision_service.py:1-36`; `frontend/src/components/releases/GatePanel.tsx:194`.

### B6. The per-run recommendation (GO / CONDITIONAL_GO / NO_GO)

- **What it does:** for one run, scores seven risk dimensions into a composite risk score (0 to 100) and maps it, with the pass rate, to a recommendation. Blocking issues, conditions for GO, the policy used and the scoring model version are attached.
- **Seven dimensions and default weights:** user impact 0.25, environment sensitivity 0.10, reproducibility 0.15, regression likelihood 0.20, historical recurrence 0.10, blast radius 0.15, diagnosis confidence 0.05.
- **Decision order (exact):** (1) pass rate below hard floor factor (0.7) x pass-rate minimum = `NO_GO`; (2) composite at or above the NO_GO threshold (55) = `NO_GO`; (3) composite at or above the GO threshold (20) = `CONDITIONAL_GO`; (4) pass rate below the minimum (90) = `CONDITIONAL_GO`; (5) otherwise `GO`.
- **Then, each can only lower the verdict:** a floor (an open CRITICAL or HIGH defect = `NO_GO`; any failed test that is not quarantined and not classed flaky or infrastructure = at best `CONDITIONAL_GO`); policy rules (a failing `BLOCK` = `NO_GO`, a failing `WARN` turns `GO` into `CONDITIONAL_GO`, `INFO` is recorded only); pass-rate bands and hard caps.
- **One opt-in exception that softens:** failure-kind weighting (off unless a policy enables it) can drop a `NO_GO` to at most `CONDITIONAL_GO` when the only blocking failures are within an infrastructure or test-code budget. It never produces `GO`.
- **Two forms:**
  - **Quick look:** when no deep investigation has run, the page shows a recommendation computed on the spot from the run's totals and the effective policy (`synthesized=True`). Rules that need a deep investigation are listed as not checked. It is not stored and cannot be overridden.
  - **Stored decision:** produced by a deep investigation (`POST /api/v1/deep-investigate/{run_id}`, `QA_ENGINEER`+). Deep investigation is on by default (`DEEP_INVESTIGATION_ENABLED = True`) and runs without a language model (every stage has a deterministic fallback).
- **Scorer failure:** the stage stores `CONDITIONAL_GO` at risk 50 with "manual review required" and logs the substitution.
- **Model use:** the verdict is arithmetic. A model, when configured, only writes the reasoning text (`reasoning_source` is `llm` or `deterministic`).
- **Where:** Run gate (`/release-gate`, `/release-gate/:runId`), tabs **Why**, **Context**, **History**; `GET /api/v1/release-readiness/{run_id}` (anyone with access to the run; `404` "No release decision found. Trigger deep investigation first." applies to the stored decision API contract described in the user guide).
- **Evidence:** `backend/app/services/criticality_service.py:27,45-52,200-230,232-244,258-276`; `backend/app/core/config.py:1003-1004,1089-1095`; `backend/app/services/policy_evaluator_service.py:30,134-152,408-431,737-743`; `backend/app/services/release_council_service.py:85-230,408-472,709-722`; `backend/app/agents/release_risk_agent.py:86,130-146,363-411,741-791`; `backend/app/services/deep_investigation_gate.py:14-21,48-71`; `backend/app/routers/deep_investigation.py:125-143`; `backend/app/routers/release_readiness.py:53-121`; `frontend/src/App.tsx:190-191`.

### B7. The "council"

- **What it actually is:** `release_council_service`, a deterministic service that gathers the inputs of a run's decision (cluster scores, regression classifications, baseline diff, open defects by component) into an `input_snapshot` stored with the decision, and assembles the response the Release gate page shows. It is not a group of AI agents and nobody votes.
- **Evidence:** `backend/app/services/release_council_service.py:1-8,247,408-412`; `backend/app/routers/release_readiness.py:53` (`ReleaseCouncilResponse`).

### B8. Gate policies

- **What it does:** a versioned document of thresholds, bands, rules, hard caps and weights that the per-run recommendation, the dashboard readiness verdict and the chart target lines read. Two of its settings are read by the release-level gate instead (B5).
- **Where:** Releases, Gate policies (`/policies`, `/policies/:policyId`); `/api/v1/release-gate-policies`.
- **Scope:** one active policy per project, else one active system default, else the built-in ("hardcoded") values.
- **Fresh install:** no policy row exists. The built-in values apply: GO threshold 20, NO_GO threshold 55, pass-rate minimum 90 (`RELEASE_PASS_RATE_THRESHOLD`), hard floor factor 0.7, default weights. The page says "No active policy: the built-in rule applies."
- **Policy document defaults (when a policy is created):** thresholds 20 / 55 / 90 / 0.7; bands `orange_min` 90, `yellow_min` 95, `green_min` 99 (strictly increasing); hard caps `max_p0_defects` 0 (zero means none allowed), `max_flaky_count` 10 (0 disables), `max_new_failures_24h` 20 (0 disables). Breaching any hard cap forces red and `NO_GO`.
- **Band to verdict:** green = GO, yellow = GO, orange = CONDITIONAL, red = NO_GO. The GO line is `yellow_min`; below `orange_min` is the No-Go zone. Bands can only tighten a run's verdict.
- **Rule types (six):** `flaky_recurrence`, `open_defect_limit`, `perf_regression` (action BLOCK, WARN or INFO; default BLOCK in the evaluator), `dimension_ceiling` (BLOCK or WARN), `override_rules` (no action; `allow_override_to_go_from_no_go`, `require_reason_min_length`, optional `required_approvals`), `pr_draft_review` (UI label "PR test review (release only)"; no parameters; allowed in a project policy only, `422` in a system default; read when a release is evaluated, see B5). `perf_regression` and `pr_draft_review` are absent from every policy until added.
- **Test plan runs setting:** `manual_runs.blocking` (default `false`). On, a release's test plan runs count for the release-level verdict (B5). It has no part in the verdict on a single run.
- **Lifecycle:** create a draft (`POST`), edit (`PATCH`), **Publish** (`POST /{id}/publish`, deactivates the previous active version in that scope), **Deactivate**, delete a never-published draft (`DELETE`, 409 for a version ever published or named by a decision), **Policy Simulator** (`POST /simulate`), version history (`GET /history/{project_id}`, `/system-history`), effective policy (`GET /effective/{project_id}`).
- **Roles:** every write and simulate: `ADMIN` (a project-bound key may write drafts for its own project only). Read: any signed-in user with access. QA leads see the page read-only.
- **Database guarantee:** at most one active policy per scope (migration 0210).
- **Limits:** a policy's thresholds, bands, weights, hard caps and its other rules do not drive the release-level gate; only `pr_draft_review` and `manual_runs.blocking` reach it (B5). The home readiness verdict with no published policy uses a separate built-in rule: Go at 95%+ with no open defects and at most 5 flaky tests; Conditional from 85% with at most 5 open defects; otherwise No-Go.
- **Evidence:** `backend/app/routers/release_gate_policies.py:183,220,268,284,298,322-326,383-388,432-436,509-513,545-549,606-610,804-810,827-838`; `backend/app/services/policy_evaluator_service.py:80-128,134-152,594-683,737-743,749-776`; `backend/app/models/schemas.py:9655-9660,9674-9685,9688-9750,9794-9819`; `backend/app/services/metrics_service.py:1229-1233,1261-1305`; `backend/migrations/versions/0032_release_gate_policies.py:29-30` (no seed row); `frontend/src/App.tsx:260-269`; `frontend/src/pages/PolicyEditorPage.tsx:80,1097-1103`.

### B9. Overrides, approvals and decision history

- **Run-level override:** `POST /api/v1/release-readiness/{run_id}/override` with `override_recommendation` (`GO`, `NO_GO`, `CONDITIONAL_GO`) and a non-empty `reason`. `QA_LEAD`+ (project key accepted unless `GOVERNANCE_REQUIRES_INTERACTIVE_SESSION` is on). Needs a stored decision. UI: **Override decision** on the Release gate page, listed under **History**.
- **What is recorded:** before and after values, the actor, the reason; the computed verdict is kept. A `release.decided` webhook is sent with `overridden: true`.
- **Policy restrictions:** the `override_rules` rule can forbid NO_GO to GO and set a minimum reason length.
- **Optional multi-person approval:** `RELEASE_OVERRIDE_REQUIRED_APPROVALS` (default 0, range 0 to 5) or the policy's `required_approvals`. When above 0 the direct override answers `409` and an override request is made (`POST .../override-requests`); approvers are QA leads or admins other than the requester; requests expire after 72 hours by default.
- **Phase gate override:** see B10.
- **Release-level gate:** no override exists.
- **Determinism:** the stored run decision keeps its `input_snapshot`, the policy version and `SCORE_MODEL_VERSION = 2`; `POLICY_EVALUATOR_VERSION = "policy-evaluator:v3"`. A replay check (`release_policy_replay`) re-evaluates the frozen snapshot inside the deep pipeline's critic stage. Published policy versions are read-only.
- **Evidence:** `backend/app/routers/release_readiness.py:123-160,163-171,349-356,391,463-493`; `backend/app/services/release_council_service.py:1008-1050`; `backend/app/services/release_override_requests.py:65-78`; `backend/app/core/config.py:1209,1244-1246`; `backend/app/services/release_decision_webhook.py:1-14`; `backend/app/services/release_policy_replay.py:1-18`; `backend/app/agents/decision_report_critic_agent.py:37,541`; `backend/app/core/deps.py:2887-2900`.

### B10. Release phase enforcement

- **Flag:** `release_phase_gate_enforcement`. **On** for a new install (migration 0212, which only flips an install with no users and no projects); an upgraded install keeps its stored value (off unless an admin changed it). Reading the flag fails to off.
- **With it on:** setting a phase to Completed when its gate is not `GO` answers `409` with the gate's reasons unless the request carries `gate_override_reason`; setting a phase to Skipped needs `skip_reason`. Reasons are 3 to 1000 characters. Both are written to the access audit log and the activity feed (`release.phase_gate_overridden`, `release.phase_skipped`).
- **With it off:** phases complete without the check.
- **Role:** `QA_LEAD`+ (`PUT /api/v1/releases/{release_id}/phases/{phase_id}`).
- **Evidence:** `backend/app/services/release_service.py:936,939-977,979-1073`; `backend/app/routers/releases.py:129-138,1127-1134`; `backend/migrations/versions/0212_release_flags_on_for_new_installs.py`; `docs/operations/feature-flags.md:76,146`.

### B11. Blocking a pipeline on the verdict

**`testlookup release gate` (release-level verdict):**

- Command: `testlookup release gate <release> [--project/-p <project>] [--evaluate] [--fail-on NO_GO|CONDITIONAL_GO] [--fail-open] [--json] [--profile <name>]`. `<release>` is an id, a name or a version.
- Reads the stored verdict; `--evaluate` records a fresh one first (QA lead or project API key).
- Exit codes: `0` GO (or CONDITIONAL_GO unless `--fail-on CONDITIONAL_GO`); `1` NO_GO; `3` no verdict (NOT_EVALUATED or never evaluated); `2` infrastructure error, including an unknown or ambiguous release name. Fails closed; `--fail-open` turns `2` into `0` with a warning.

**`testlookup release evidence` (advisory, read-only):**

- Command (exact example): `testlookup release evidence "2026.12" --project "Checkout" --commit 1234567890abcdef1234567890abcdef12345678 --environment ci --suite checkout --suite payment --max-age-hours 24`
- All of `--project`, `--commit` (full 40 or 64 hex), `--environment` (exact, case-sensitive), `--suite` (1 to 100) and `--max-age-hours` (1 to 8760) are required. Prints schema version 1 JSON; a successful read exits 0 whatever the status.
- It checks whether the runs behind the stored release decision match the given commit, environment and suites within the age limit. It does not evaluate the gate or write history.

**`testlookup release list`:** `--project/-p`, `--status`, `--format/-o table|json|yaml`.

**MCP tools:**

- `get_release_gate(release, project=None, evaluate=False, approval_id=None)`: the stored release verdict (GO / NO_GO / NOT_EVALUATED), pass rate, evidence count, run count, blockers, decided time. Returns `evaluated: false` for a never-evaluated release. `evaluate=True` needs a browser-approved handoff.
- `check_release_readiness(project_id, days, release_id=None, max_age_hours=None)`: project metrics plus the stored gate of each in-progress release, or one release's stored gate. States: evaluated, unevaluated, unavailable, stale.
- No MCP tool reads advisory release evidence.

**REST for the per-run decision:** `POST /api/v1/deep-investigate/{run_id}` then poll `GET /api/v1/release-readiness/{run_id}` and fail on `NO_GO` (and `PENDING_REVIEW` when the review gate is enforced).

**Evidence:** `cli/testlookup_cli/commands/release.py:1-19,32-51,91-118,121-129,158-163`; `backend/app/routers/releases.py:509-575`; `backend/app/services/release_advisory_evidence.py:207`; `mcp/tools/release.py:193-287,289-302`.

### B12. Release evidence (two different "advisory evidence" features)

| | Advisory release evidence | Advisory run evidence |
|---|---|---|
| Question | Do the runs behind this release's stored decision match this build (commit, environment, suites, age)? | What changed between a baseline run and a target run? |
| Endpoint | `GET /api/v1/releases/{release_id}/gate/evidence` | `GET /api/v1/runs/compare/advisory` |
| Surface | `testlookup release evidence` | Runs, Compare, "Advisory test evidence" |
| Output | `status`, `issues` codes, per-suite `status` (`observed`, `missing`, `unknown`, `skipped_or_quarantined`, `unmeasured`) | Seven signals: new skip, missing test result, missing suite results, passed after a retry, quarantine approved, quarantine released, confirmed inventory retirement |
| Limit | Reads current stored rows, which can change after the decision; expected suites are supplied by the caller each time | 5,000 results per run; many refusal reasons (branch, environment, CI lane mismatch); precision not measured in production |

- **Evidence:** `backend/app/routers/releases.py:509-575`; `backend/app/services/release_advisory_evidence.py`; `docs/architecture/advisory-run-evidence.md:1-43`; `backend/app/routers/run_compare.py:42`.

### B13. Notifications and digests carrying the verdict

- A "quality gate failed" notification is staged when a release or phase verdict moves into `NO_GO` (not on a repeat).
- Daily, weekly and per-release digests carry the release's recorded verdict, never recomputed; an unevaluated release reads "not evaluated yet".
- **Evidence:** `backend/app/services/release_gate_service.py:142-169`; `backend/app/services/notification/gate_notifications.py`; `backend/app/services/digest_content_service.py`.

---

## Part C. Compliance packs

- **What it does:** builds a ZIP of the evidence behind a release decision at that moment, stores it, and lets people download and verify it.
- **Flag:** `release_compliance_pack`. **On** for a new install (migration 0212, same rule as B10); an upgraded install keeps its stored value. Off = generating answers `503`. Listing, downloading and verifying are never gated.
- **Prerequisites:** the release has at least one linked run, and either a stored run decision or an evaluated release gate. Otherwise `409` ("Release has no linked test run…" or "…evaluate the release gate first").
- **Files (12 listed in the manifest):** `README.md`, `release.json`, `run.json`, `decision.json`, `release_gate_decision.json`, `policy_snapshot.json`, `decision_trail.json`, `clusters.json`, `defects.json`, `audit_events.json`, `agent_activity.json`, `ai_history.json`; plus `manifest.json` (SHA-256 of every other file) and `signature.json`.
- **Scope:** one run per pack: the newest linked run that has a stored decision, else the newest linked run (then `decision.json` says the run decision is unavailable).
- **Integrity:** the manifest's SHA-256 is stored on the database row. New packs carry an Ed25519 signature by the deployment's own key. A pack is still generated, unsigned, if the key cannot be read.
- **Retention:** default 2,557 days (about 7 years). Hold (QA lead or admin), Retire and Delete (admin).
- **Where:** release page, Compliance Pack panel (**Generate pack**, **Verify**, **Public key**, **Download**); `POST /api/v1/releases/{release_id}/compliance-pack` (`QA_LEAD`+ or project key); `GET /api/v1/compliance-packs`; `GET /api/v1/compliance-packs/{pack_id}/download`; `POST /api/v1/compliance-packs/{pack_id}/verify`; signing key rotate `ADMIN` only; MCP `list_compliance_packs`, `generate_compliance_pack`, `verify_compliance_pack`; CLI `testlookup compliance-pack verify pack.zip --public-key <pem> --manifest-sha256 <hash>` (exit 0 valid, 1 tampered or bad signature, 2 unreadable; `--allow-unsigned` for older packs) and `testlookup compliance-pack list`.
- **Limits (state these whenever compliance is mentioned):**
  - TestLookup is not certified against SOC 2, GDPR, HIPAA, ISO or anything else. The guide's tables are an "enablement mapping" with a limits column, not a compliance claim.
  - No BAA. Not designed to store PHI.
  - The private signing key is stored encrypted under `APP_SECRET_KEY` in the same database. No HSM or KMS, no trusted timestamp, no certificate chain. Someone with the database and that secret can sign their own pack.
  - Audit tables are append-only in the application. The database can also refuse updates and deletes on them (migration 0314), but that protection is created switched off and an administrator has to switch it on. It stops mistakes, not a person who holds the database's own credentials.
  - Decision trail, audit events and AI history sections embed an error note instead of failing the pack, so a pack can have marked gaps.
  - Retiring or deleting a pack is written to the application log only.
- **Evidence:** `backend/app/services/compliance_pack_service.py:1-41,98,109,175-237,343-344,885-907,935-950`; `backend/migrations/versions/0314_audit_protection.py:1-26`; `backend/app/routers/compliance_packs.py:103,125,151-159,180,214-262,315,372,430-439,497-502`; `backend/app/services/compliance_signing.py`; `mcp/tools/compliance_pack.py:21,62,136`; `cli/testlookup_cli/commands/compliance_pack.py:42-63,190-194`; `user-guide/compliance.md:83,128,249-266`.

---

## Part D. Roles needed for each action

| Action | Minimum role | Evidence |
|---|---|---|
| View Flaky tests page, quarantine lists, policy, manifest | Project member (any role) | `backend/app/routers/test_health.py:64-65`; `backend/app/routers/flaky_quarantine.py:445,532` |
| Refresh flaky detection | `QA_ENGINEER` | `backend/app/routers/test_health.py:102` |
| Propose, approve, reject, release, promote quarantines; edit quarantine policy | `QA_LEAD` (or project key) | `backend/app/routers/flaky_quarantine.py:237,304,339,383,572,635` |
| Start a Fixer run | Project `QA_ENGINEER` | `backend/app/routers/fixer.py:207` |
| Change Fixer config | Project `QA_LEAD` | `backend/app/routers/agent_configs.py:96`; `backend/app/routers/fixer.py:178-190` |
| Read the Releases page | `QA_ENGINEER` | `frontend/src/hooks/usePermissions.ts:32` |
| Create, edit, activate, sync releases; phases; link runs; evaluate the release or phase gate; record outcome | `QA_LEAD` (or project key on most) | `backend/app/routers/releases.py:599,635,741,824,897,948,972,1052,1090,1133,1153,1284,1321` |
| Delete a release or phase; unlink a run | `ADMIN` | `backend/app/routers/releases.py:856,1309,1346` |
| Read a run's recommendation or a release's gate | Access to the run or release | `backend/app/routers/release_readiness.py:63`; `backend/app/routers/releases.py:461` |
| Start a deep investigation | `QA_ENGINEER` | `backend/app/routers/deep_investigation.py:130` |
| Override a run decision; request, approve or reject an override request | `QA_LEAD` | `backend/app/routers/release_readiness.py:127,356,468,481` |
| Create, edit, publish, deactivate, delete, simulate gate policies | `ADMIN` | `backend/app/routers/release_gate_policies.py:326,388,436,513,549,610` |
| Read gate policies | Signed-in user (UI: QA lead read-only) | `backend/app/routers/release_gate_policies.py:183-209` |
| Attribution rules: write / read | `QA_LEAD` (or project key) / any member | `backend/app/routers/release_attribution_rules.py:271,323,372` |
| Generate a compliance pack; place a hold | `QA_LEAD` | `backend/app/routers/compliance_packs.py:222` |
| Retire or delete a pack; rotate the signing key | `ADMIN` | `backend/app/routers/compliance_packs.py:159,439,502` |
| Change feature flags | `ADMIN` | `docs/operations/feature-flags.md:146-156` |

---

## Part E. Step by step

### (a) From uploaded results to a recorded Go/No-Go (QA lead)

1. Upload results and name the release (`--release`, `release_name` or `TESTLOOKUP_RELEASE`). If the name is new, the release is created. Without a name the run lands by rule, cut-off window or the active release.
2. Open **Releases** (`/releases`) and select the release. Check **Linked Test Runs**; use **Link Run** for any that are missing.
3. Optional: build the phase schedule (**Add Phase**, **Copy phases from…**, **Draft from a PRD…**) and move phases through their statuses. With phase enforcement on, completing a phase whose gate is not Go, or skipping one, needs a written reason.
4. Open **Flaky tests** → **Proposed** and approve or reject proposals, so known-flaky tests are quarantined before later runs arrive. Only results that arrive while a quarantine is active are excluded.
5. Triage real failures and make sure open defects have a severity. An unrated open defect makes the gate Not evaluated; an open Critical or High defect makes it No-Go.
6. Click **Evaluate gate**. TestLookup records Go, No-Go or Not evaluated with pass rate, evidence count, run count and the blocking list. If the project's own gate policy requires PR test review, or the gate policy in force makes test plan runs block, those count here too (B5).
7. Read the blockers. For a single run's detail, open **Run gate** for that run; run a deep investigation if you need a stored run decision that can be overridden.
8. If the decision is to proceed against a run-level NO_GO or CONDITIONAL_GO, use **Override decision** with a reason (run level only). The release-level verdict itself cannot be overridden; fix or quarantine, then **Re-evaluate**.
9. In CI, block the deploy step with `testlookup release gate "<release>"` (exit 0 Go, 1 No-Go, 3 no verdict, 2 error).
10. Click **Generate pack** to store the evidence ZIP, then **Mark as Released** once every phase is completed or skipped. Afterwards record an incident or rollback if one happens.

### (b) A flaky test from first detection to quarantine and back

1. The test accumulates results. With at least 3 results and both a pass and a failure in 30 days it appears on **Flaky tests → Detected** after the next refresh. With 5 or more observations it gets a four-signal score at the next nightly sweep (or after **Refresh**).
2. The row shows fail %, score with confidence band, a recommendation (Quarantine, Investigate, Monitor, Healthy) and, in the detail, the evidence and likely cause. A test that fails the same way every time is marked as a consistent failure and is not recommended for quarantine.
3. A QA lead clicks **Propose quarantine** with a reason (or the sentinel proposes it during a deep investigation). Status: `PROPOSED`.
4. A QA lead clicks **Approve** on **Proposed** (or the proposal expires after 7 days, or is rejected). Status: `QUARANTINED`, window 14 days, SLA due date from the policy.
5. While quarantined, the test still runs. New results are tagged at ingest, the release gate leaves its failures out, the manifest lists it, and `testlookup ci-verdict` does not fail the build on it.
6. Someone fixes the test in the repository. TestLookup counts consecutive passing runs.
7. Exit, whichever comes first:
   - A QA lead clicks **Release**.
   - After 20 consecutive passing runs the row reads **Ready to end quarantine** and a QA lead clicks **End quarantine now** (or it is released automatically if `auto_promote` is on).
   - The nightly recheck, one day before the window ends, releases it automatically when it has at least 10 results since quarantine start and under 10% failures; otherwise it is re-quarantined for another window, or extended 7 days if there are fewer than 10 results.
8. Status `RELEASED`; the row moves to **History**. The test counts again from its first untagged result. If it flakes again a new request is created.

---

## Doc/code disagreements and things not to claim

### Disagreements found

1. **Fixer config write path. Resolved in the guide.** `user-guide/fixer.md:26` said `GET/PUT /api/v1/projects/{project_id}/fixer/config (PUT requires QA Lead)`. It now says what the code does: that `PUT` always returns `405` and points to `/api/v1/projects/{project_id}/agent-configs/fixer`; the `GET` is marked deprecated (`backend/app/routers/fixer.py:167,178-190`).
2. **Fixer "act" mode. Resolved in the README.** `README.md:193` said a QA lead can raise the Investigator and the Fixer "to run approved actions". It now says the Fixer has no mode beyond suggest. The Fixer accepts only `shadow` and `suggest` (`backend/app/agents/fixer/state.py:18-20`). It never merges.
3. **Automatic recheck and auto-release were undocumented. Resolved in the guides.** `user-guide/flaky-tests.md:26`, `frontend/src/content/guide/flaky.md:90` and `architecture/FLAKY_INTELLIGENCE.md:146` now describe the recheck cycle: code releases or re-quarantines automatically at the end of each window (`backend/app/services/flaky_quarantine_service.py:1484-1620`). The feature-flag reference also mentions "rechecks" (`docs/operations/feature-flags.md:71`).
4. **"Flip rate" in quarantine policy and recheck is a failure ratio.** The sentinel compares `failed_count / len(statuses)` with `detection_flip_rate_threshold`, and the recheck computes `fails / total` (`backend/app/agents/flaky_sentinel_agent.py:241,346-353`; `backend/app/services/flaky_quarantine_service.py:1580`). The page and the text the backend writes now say "failure rate" (the policy field reads "Detection threshold (failure %)"); the API field names `detection_flip_rate_threshold` and `flip_rate` are unchanged. The four-signal score's "result volatility" is the real adjacent-flip rate. Do not describe the 20% detection threshold as "20% of runs flip".
5. **"The default policy is a starting point. Review it on a new instance."** This sentence is no longer in `user-guide/release-gates.md`. No policy row is seeded; a fresh install has no policy and uses built-in values (`backend/app/services/policy_evaluator_service.py:85-128`; `backend/migrations/versions/0032_release_gate_policies.py`).
6. **Who can open Releases. Resolved in the guide.** `frontend/src/content/guide/releases.md:9` said the page "is for QA leads and administrators"; it now names QA engineers too. Code lets `QA_ENGINEER` read it, with writes hidden (`frontend/src/components/layout/navConfig.ts:133-134`; `frontend/src/hooks/usePermissions.ts:32`).
7. **Fingerprint format. Resolved in the guide.** `user-guide/flaky-tests.md:57` said `sha256(class::name)` and now says the first 16 hex characters of it; code uses the first 16 hex characters (`cli/testlookup_cli/verdict_logic.py:40-43`).
8. **ci-verdict wording "quarantined or known-flaky". Resolved in the help text and the guide.** Both used the two words together; the command help now says "quarantined tests" (`cli/testlookup_cli/commands/ci_verdict.py:1-6,367`), and one printed line still reads "quarantined (known-flaky)" (`:312`). The CLI checks only the quarantine manifest (`cli/testlookup_cli/commands/ci_verdict.py:414-415`). The GitHub check run uses the wider set (quarantines plus the Detected list).
9. **"When signals disagree, the gate takes the worse answer" / rules "only ever push the verdict down".** `user-guide/release-gates.md:18` now names the exception. True for rules, bands, caps and the floor. The opt-in failure-kind weighting can soften a `NO_GO` to `CONDITIONAL_GO` (`backend/app/services/policy_evaluator_service.py:191-400`; `architecture/RELEASE_GATE.md:120-129`).
10. **Compliance pack contents list. Resolved.** `user-guide/compliance.md:9-19` omitted `agent_activity.json` and `release_gate_decision.json`, and the service docstring omitted `agent_activity.json`; both now list them. Code writes 12 files plus manifest and signature (`backend/app/services/compliance_pack_service.py:935-950`).
11. **Compliance pack described as holding "the GO / CONDITIONAL_GO / NO_GO verdict".** That is the run-level decision of one run. A pack can be generated with only a release-level verdict, in which case `decision.json` reports the run decision as unavailable (`backend/app/services/compliance_pack_service.py:885-907`). `user-guide/compliance.md:11` now says so.
12. **"Deterministic and auditable: each decision stores a snapshot of every input".** Holds for the stored run decision. The quick-look recommendation is computed on each read and not stored. The release-level decision stores counts, run ids, blocking reasons and status rollup. It stores no snapshot of a policy's thresholds, bands or weights, because it does not use them. Its `policy_snapshot` holds only the pull request test evidence and whether test plan runs blocked, and `policy_id` is set only when one of those two settings was in force (`backend/app/services/release_gate_service.py:64-82,147-164`).

### Do not claim

- That TestLookup is SOC 2, GDPR, HIPAA or ISO compliant or certified, or that a compliance pack makes a release compliant. Say it collects and signs evidence, and state the key-custody limit.
- That a signature proves a pack is authentic against an operator who holds the database and `APP_SECRET_KEY`, or that it carries a trusted timestamp.
- That TestLookup quarantines, skips, retries, reruns or disables tests in the user's pipeline. It records a decision and changes how it reads failures.
- That quarantine is automatic. The flag name is `flaky_auto_quarantine`, but a person approves every quarantine. Only proposals, expiry, rechecks and (optionally) releases are automatic.
- That the flag is on everywhere. It is on for fresh installs and untouched upgrades only. The two release flags are on for fresh installs only.
- That a quarantine retroactively removes old failures from a release verdict. The exclusion is a tag applied to results that arrive while the quarantine is active.
- That the release-level gate uses a gate policy's thresholds, bands or weights, has a Conditional Go, can be overridden, or updates itself when runs arrive. It is a manual snapshot with a fixed rule, which two gate policy settings (pull request test review, and test plan runs that block) can make stricter.
- That gate policies can be written by QA leads. Writing, publishing and simulating need an administrator.
- That there is a "release council" of AI agents or any voting. It is a deterministic data-assembly service.
- That the AI decides the verdict. The verdict is computed; a model only writes the explanation, when one is configured.
- That a release tracks "required suites" or "required builds". Expected suites exist only as parameters to `testlookup release evidence`. Phase exit criteria are stored but not evaluated.
- That GitHub or GitLab receive the release-gate verdict as a status. They receive per-run test results; GitLab has no neutral state.
- That the Fixer fixes flaky tests out of the box, works offline, or merges anything. It is disabled by default, generates nothing while `AI_OFFLINE_MODE` is on (the default), needs Docker on the worker and GitHub for a PR, and only opens draft PRs. No success rate is measured in the repo.
- That the flaky sentinel and anomaly detection are continuously running background agents. They are pipeline stages; the sentinel runs inside a deep investigation and examines at most 10 tests per run.
- That the ML flakiness confidence is available on a new install. It needs a trained model, which needs past quarantine decisions.
- That a flakiness score is instant. It is computed nightly or on Refresh, and needs 5 observations in 30 days.
- That the three flaky counts (dashboard tile, Detected list, four-signal score) are the same number.
- That `GO` means the release is safe. The code and guides define it as "nothing blocking was found in what was assessed".
- That there is a page or API listing past release-level verdicts. They are kept and exported in the compliance pack only.
- That the MCP server can read advisory release evidence. It has no tool for it.

### Not verified line by line in this pass

- Each rung of the attribution ladder inside `backend/app/services/release_linker.py` (taken from the in-app guide; rule matching fields confirmed in the model enum).
- The internals of `release_advisory_evidence.py` beyond its endpoint contract and issue codes.
- The inbox approvals UI wiring for quarantine proposals (files exist under `frontend/src/pages/inbox/`; the backend approve route is verified).
- The exact UI label "Mute" on the Failures page (the string exists in `frontend/src/pages/FailureAnalysisPage.tsx`; the click path was not walked).
