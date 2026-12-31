# Detect, score and quarantine flaky tests

A flaky test passes and fails on the same code. It turns builds red for no reason and teaches a team to ignore failures. TestLookup is an open-source software test intelligence product, and this guide covers its whole flaky-test job: how a test is detected, how it is scored, how a QA lead quarantines it, what a quarantine changes in the release gate and in CI, and how the test comes back. QA engineers do the detection and evidence part. QA leads decide on quarantines. Developers wire the result into the pipeline.

![The life of a quarantine request. A QA lead or the pipeline proposes it, and it stays PROPOSED until a QA lead approves or rejects it, or it expires after 7 days. An approved test is QUARANTINED for 14 days by default and rechecked one day before the window ends: under 10% failed it is RELEASED, otherwise it is RE_QUARANTINED. While in quarantine the test still runs, but the release gate and testlookup ci-verdict leave it out.](../diagrams/flaky-tests.webp)

*A quarantine request from proposal to release. Nothing is quarantined until an account with the QA Lead role approves it.*

## What you need

| Part of the job | Role | Flag, model or service |
|---|---|---|
| Open **Flaky tests**, read the list, the evidence, the quarantine tabs and the policy | Any project member | None |
| Press **Refresh** | QA Engineer or higher | None |
| Propose, approve, reject or release a quarantine, and edit the policy | QA Lead or higher | Feature flag `flaky_auto_quarantine`. Proposing is refused while it is off, and a quarantine has no effect |
| Run `testlookup ci-verdict` in a pipeline | An API key with the `project:read` scope | The CLI, installed from your instance or from a clone |
| Read the **Insights** card | Any project member | Feature flag `cross_run_insights`, on for every install |

- **No language model is needed.** Detection, the score, the recommendation, the likely cause and the whole quarantine workflow are arithmetic and rules. Every step in this guide works with no model and with `AI_OFFLINE_MODE=true`.
- **`flaky_auto_quarantine`** is on for a new install, and for an upgraded install where no administrator ever edited the flag. An install where an administrator changed it keeps that value. Despite its name, the flag does not quarantine anything by itself.
- **Data.** A test needs at least 3 results in the last 30 days to be listed and at least 5 to be scored. The 30 days count from when a result was uploaded, not from when the test ran. If you have no results yet, start with [Getting started for developers and SDETs](../getting-started/developer-sdet.md).

## How it works

### Three flaky counts, three rules

Three pages show a number of flaky tests. They use three separate calculations, so they rarely agree. A difference of ten tests between them is normal.

| Where | A test counts when | Window |
|---|---|---|
| **Home**, the **Flaky tests** tile | It has at least 5 results among its last 10, between 10% and 90% of them failed, and the result changed between pass and fail at least 2 times | Each test's last 10 results, whatever their age. The release filter does not apply |
| **Failures**, the **Flaky tests** figure and the "tests intermittent" line | It has at least 3 results, between 5% and 95% of them failed, and the result changed at least 2 times. Tests that a person marked as flaky during triage are added | The time window selected on the page: 1, 7, 14, 30 or 90 days |
| **Flaky tests**, the **Detected** tab | It has at least 3 results, with at least one pass and at least one failure. Tests that a person marked as flaky are added | The last 30 days, and the newest 30 results of each test |

A failure is a `FAILED` or `BROKEN` result everywhere. The Home figure is the one that gate policies read (the `max_flaky_count` hard cap) and that the Home banner uses. Use the **Flaky tests** page when you decide what to do about one test.

### The Detected list and its recommendation

The **Detected** tab is a work list. It is wider than "flaky": every test with both a pass and a failure in the window is on it. Each row gets a recommendation from its failure rate over the results used.

| Recommendation | Failure rate | Extra rule |
|---|---|---|
| **Quarantine** | 50% or more | The result must have changed between pass and fail at least 2 times. If not, or if the test rarely changes and fails with one repeated error, the row is lowered to **Investigate** |
| **Investigate** | 25% up to 50% | Also given to every test a person marked as flaky |
| **Monitor** | 10% up to 25% | |
| **Healthy** | Under 10% | |

A change between pass and fail is called a flip. One flip means a test broke, or was fixed. Two flips mean it came back to a state it had left, which is what intermittent means. That is why every rule above asks for 2.

**The "consistent failure" mark.** A row whose newest 10 results hold fewer than 2 flips reads "consistent failure: look for a regression" under the test name. Such a test is on the list because it has a pass and a failure, but it does not alternate. Treat it as a broken test or a fixed test, and do not quarantine it. The list shows alternating tests first and these rows after them.

The header line sums it up, for example: "49 tests flagged · 41 flaky (pass and fail alternately) · 1 quarantine candidate · last 30 days". Flagged is every row. Flaky is the rows without the mark. Quarantine candidates is the rows recommended for quarantine.

### The flakiness score (4 signals)

The score is a second, separate measure. It is a number from 0 to 1: the weighted mean of four rates.

| Signal | What it measures | Weight |
|---|---|---|
| Result volatility | Flips divided by the number of adjacent result pairs | 0.45 |
| Retries | The share of results where the test framework reported a retry inside the run | 0.25 |
| Environment instability | How far each environment's pass rate is from the test's overall pass rate. It is 0 when fewer than two named environments have results | 0.20 |
| Duration variance | The spread of the runtime (standard deviation divided by mean), capped at 1. It is read from the test's stored runtime baseline, which is not limited to 30 days | 0.10 |

- **Minimum.** A test with fewer than 5 results in the last 30 days has no score, and the column reads "insufficient". A test with enough results that the job has not scored yet reads "not scored yet". The column never shows 0 for a test without a score.
- **Confidence** comes only from the number of results: 5 to 9 is `low`, 10 to 19 is `medium`, 20 or more is `high`. It says how much was observed, not how flaky the test is.
- **When.** Scores are computed every night at 06:10 UTC. **Refresh** also queues the computation for the selected project. A new upload does not change a score until one of the two happens.
- **Limits per pass.** One pass reads at most 200,000 results for a project and scores every test in them.

A slow test is not a flaky test, so runtime has the smallest weight. A test with a high failure rate and few flips gets a low score: in the first screenshot below, `testRateLimitHeaders` fails 67% of the time and scores 0.09.

### What a quarantine is

A quarantine is a recorded, reviewed decision that a test is flaky. The test still runs and its results are still stored. While the quarantine is in force TestLookup does three things:

1. It adds the tag `quarantined` to each new result of that test when the result arrives.
2. It leaves those failures out of the release gate, and out of the rule that a failed test caps a run's recommendation at `CONDITIONAL_GO`.
3. It lists the test in the project's quarantine manifest, which `testlookup ci-verdict` reads.

TestLookup does not skip, retry, rerun or disable the test, and it does not change your test code or your pipeline. Results that arrived before the approval are not tagged afterwards.

## 1. Open Flaky tests and refresh

1. Select one project in the top bar. The page does not work in All Projects.
2. Click **Flaky tests** in the sidebar. The page has five tabs: **Detected**, **Proposed**, **Quarantined**, **History** and **Policy**.
3. Press **Refresh**. A message reads "Found 49 flaky tests", which is the number of tests the rebuild found. The list shows the first 50 of them. The scores follow a few seconds later: reload the page to see them.

![The Detected tab for the API Gateway Service project: the header counts, the recommendation filters Quarantine 1, Investigate 4, Monitor 25 and Healthy 19, and rows with a ten-result history, fail percentage, flakiness score with its confidence, recommendation and impact](images/flaky-tests-detected.png)

*The Detected tab. The second row is already quarantined, so its last column links to the Quarantined tab.*

The list is stored, not computed on each visit. It is built the first time the page is opened for a project and rebuilt each time someone presses **Refresh**. After a batch of new runs, refresh before you read it.

Use the **Recommendation** filters to narrow the list, and **Sort** to order it by **Impact** or by **Flakiness score**. The table shows the 50 rows with the highest impact, plus tests a person marked as flaky.

## 2. Read the evidence for one test

Click a row. The evidence opens under it.

![The evidence for testCheckoutCase03: flakiness score 0.66 with high confidence over 23 observations, its four signals and weights, 22 total runs and 8 failed runs since 25 November, a Wilson 95% interval of 20% to 57%, a likely cause of an in-run retry flake, and five stabilization actions](images/flaky-tests-evidence.png)

*The evidence under a Detected row. This test fails 36% of the time, but retries and environments that disagree lift its score to 0.66.*

- **Flakiness score (4 signals)**: the score, the confidence and number of observations, and one line for each signal as value × weight.
- **Total Runs**, **Failed Runs** and **Flaky Since**: the results used (at most the newest 30), how many failed, and the date of the earliest failure among them.
- **Failure rate 95% CI (Wilson)**: a confidence interval for the failure rate. 8 failures in 22 results gives 20% to 57%. The same rate over 220 results would give a much narrower interval. A wide interval means: collect more runs before you act.
- **Likely cause**: one sentence chosen by rules, in this order.

| Likely cause | Chosen when |
|---|---|
| Framework-confirmed in-run retry flake | Any result recorded a retry inside the run |
| Environmental / infrastructure noise | Result volatility 0.40 or more, and many different error messages |
| Concurrency / race condition | The failures have many different stack traces |
| Looks like a real regression | Result volatility 0.20 or less, and one repeated error |
| Intermittent flake | Result volatility 0.40 or more, and one repeated error |
| Emerging / low-volatility flake | None of the above |

- **Failing step (latest run)**: shown when the newest result recorded which step or assertion failed. The test in the screenshot has none. For a JUnit XML report, which has no steps, the step is named `failure` and the line under it is the assertion message.
- **Stabilization Actions**: suggested next steps for the recommendation and the signals. For a row with a failure rate of 50% or more and fewer than 2 flips they start with "Treat as a regression, not a flake". The texts are fixed templates, so read them with the likely cause: a row lowered to Investigate for a repeated error still gets the general Investigate advice.

There is also an ML flakiness confidence. One model for the instance is trained nightly on past approve and reject decisions from all projects. It needs 200 decided requests by default (`ML_MIN_TRAINING_SAMPLES`), with both approvals and rejections among them, so a new install does not have it. When it exists and is 0.30 or lower, it overrides the table above and the likely cause reads as a real failure.

## 3. Propose a quarantine

This step needs the QA Lead role. A QA engineer sees "—" in the **Quarantine** column, and **Mute** disabled on the Failures page.

1. On a Detected row, click **Propose quarantine**. A form opens under the row.
2. Fill in **Reason**. It is required and is kept with the request.
3. Click **Propose quarantine**. A message confirms "Quarantine proposal created — pending QA Lead approval under Flaky tests › Proposed." The row's last column now reads **Proposed ›**.

Nothing has changed for the test yet. A proposal has no effect on the release gate or on CI.

![The Proposed tab with one request for testCreateOrderIdempotency: proposed by QA Lead, flip rate 60%, window 10, status PROPOSED, and the actions Approve, Reject and File defect](images/flaky-tests-proposed.png)

*A proposal waiting for a decision. The column shown here as Flip rate is now called **Failure rate**.*

**File defect** opens a defect form for the test. The button is labelled **File Jira** when offline mode is off. It needs the QA Engineer role.

Other ways to propose:

- **Failures** page: **Mute** on a failing test opens "Mute test (propose quarantine)". It creates the same request.
- **The analysis pipeline.** When a deep investigation runs for a run, its flaky stage looks at up to 10 tests of that run that the analysis classified as flaky. It proposes a test when its own verdict is flaky, at least 20% of the test's last 20 results failed, and the test has at least 10 results. The 20% and the 10 come from the project's policy. These requests read "Detected automatically".
- **An agent action.** A deep investigation can suggest the action "Quarantine flaky offenders". When a QA lead approves that action, the test is proposed and approved in one step, so it goes straight to the **Quarantined** tab. The rule that the approver must differ from the proposer does not apply on this path.
- The API, the CLI and the MCP server: see [Automate it](#automate-it).

A test has one live request at a time. Proposing it again updates that request.

On the Proposed and Quarantined tabs, **Failure rate** is the share of results that failed and **Window** is the number of results it was measured over. It is a failure share, not a count of flips. Both are measured once, when the proposal is made, from the passed and failed results of the last 30 days. The Detected row keeps moving as runs arrive, so the two can differ. In the screenshots the request reads 60% over 10, and the Detected row, two runs later, 67% over 12.

## 4. Approve or reject

An account with the QA Lead role decides, on the **Proposed** tab or under **Inbox**, **Approvals**.

1. Click **Approve**. Add **Approval notes (optional)** and click **Confirm approve**. The message reads "Quarantine approved".
2. Or click **Reject**, add a **Rejection reason (optional)** and click **Confirm reject**. The request moves to **History**.

Approval puts the quarantine in force at once. The request moves to the **Quarantined** tab with the status `QUARANTINED`, an owner, and the date its SLA runs out.

![The Quarantined tab with testCreateOrderIdempotency: owner QA Lead, flip rate 60% over a window of 10, status QUARANTINED, SLA due 7 Jan 2027, and the actions Release and File defect](images/flaky-tests-quarantined.png)

*A quarantine in force. Approved on 24 December with the default 14-day SLA. The column shown here as Flip rate is now called **Failure rate**.*

Rules that apply to the decision:

- **Expiry.** A proposal nobody decides becomes `EXPIRED` after 7 days. The nightly maintenance job at 04:00 UTC does this.
- **Length.** The quarantine window is 14 days unless the request says otherwise. The page has no field for it. The API field `quarantine_duration_days` and the CLI option `--days` accept 1 to 90.
- **Who.** By default the person who proposed a test can also approve it, and an API key that belongs to a QA lead and has the `project:admin` scope (or no scopes) is accepted. Two environment settings change that, both off by default: `QUARANTINE_APPROVER_MUST_DIFFER=true` refuses an approval by the proposer, and `GOVERNANCE_REQUIRES_INTERACTIVE_SESSION=true` refuses an approval made with an API key, so a signed-in person must make it.
- **Record.** A proposal, an approval, a rejection, a release by a person, an expiry and a release by the pass streak are written to the audit log. The project's activity feed shows the proposal, the approval, the rejection and the release by a person. The nightly recheck (`RECHECK_SCHEDULED`, its release, `RE_QUARANTINED`) writes neither: read its result on the request itself.

## 5. Fail the pipeline only on real failures

After the upload step of your pipeline, add:

```bash
testlookup ci-verdict --run "$RUN_ID" --project "$TESTLOOKUP_PROJECT"
```

The command reads the run's failed and broken tests and the project's quarantine manifest, and sets its exit code.

| Exit code | Meaning |
|---|---|
| `0` | No real failures. Every failure, if any, is quarantined |
| `1` | At least one failure is not quarantined. With `--strict`, any failure |
| `2` | No verdict: an API or network error, a run that is still in progress, has no tests or belongs to another project, or results the server rejected or could not read |

A run where the quarantined test and one other test failed ends with exit code 1:

```text
✗ 1 REAL failure(s) (1 quarantined suppressed).
```

A later run where only the quarantined test failed ends with exit code 0:

```text
✓ All 1 failure(s) are quarantined (known-flaky) — not blocking.
```

| Flag | Effect |
|---|---|
| `--run` | The run to judge. The run id can also be the first argument |
| `--project`, `-p` | The project ID, not the name. Checks that the run belongs to this project before its manifest is used |
| `--strict` | Exit 1 on any failure, quarantined ones included |
| `--fail-open` | Exit 0 with a warning on an API or network error. It does not turn a run that is not ready into a pass |
| `--timeout-seconds N` | Wait up to N seconds for the run to finish, checking every 5 seconds. Default 0: do not wait |
| `--allow-partial` | Judge a run that is still in progress or has no tests |
| `--profile` | The saved CLI profile to use |
| `--output`, `-o` | `table` or `json`. JSON has `verdict`, `exit_code`, `counts` and both lists of failures |

The command reads only the manifest, at the moment it runs. So it also clears a run that was uploaded before the approval, and it stops clearing at the moment of release. A test that is on the Detected list, or proposed, but not approved, counts as a real failure. A test is matched by its fingerprint (the first 16 characters of the SHA-256 of `class_name::test_name`), or else by the exact test name and suite name. Installing the CLI and creating the key are in [Getting started for developers and SDETs](../getting-started/developer-sdet.md).

## 6. Follow a quarantine to its end

A quarantine is meant to be temporary. Four things can end or renew it.

- **A QA lead releases it.** On the **Quarantined** tab click **End quarantine**, add **Notes on ending the quarantine (optional)** and click **End quarantine**. The status becomes `RELEASED`.
- **The pass streak.** After each finished run that contains the test, TestLookup counts consecutive runs in which the test passed. Any failure resets the count to 0. At 20 runs (the policy's value) the row shows **Ready to end quarantine** and an **End quarantine now** button, which ends it in one click. If the policy has automatic release switched on, the test is released without anyone clicking.
- **The recheck.** One day before the window ends, the nightly job sets the status to `RECHECK_SCHEDULED` and counts the passed and failed results since the quarantine started. The request holds this status only for the moment between the two steps of the job.
  - Fewer than 10: the status goes back to `QUARANTINED`, the window is reset to end 7 days from now, and the request is checked again a day before that.
  - 10 or more, and under 10% failed: `RELEASED` automatically.
  - 10 or more, and 10% or more failed: `RE_QUARANTINED`. This is the renewal. A new window of the same length starts, with a new SLA date, and the pass streak starts again at 0. There is no limit on renewals: only the "stale" mark and the policy's warning push back.
- **The SLA.** This is a reminder, not an end. When a quarantine is older than the policy's SLA, its row shows "stale" with the number of days over, and one "quarantine stale" notification is sent. The quarantine stays in force.

The **History** tab lists released, rejected and expired requests. Once a test is released, its next results are no longer tagged, so its failures count again in the release gate and in `ci-verdict`. If it turns flaky again, a new request is made. The API also lists the statuses `DETECTED` and `APPROVED`. Nothing in the product sets them today, so do not wait for them.

## 7. Set the project's quarantine policy

Open the **Policy** tab. Everyone in the project can read it. A QA lead can change it and press **Save**.

![The Quarantine policy form: SLA 14 days, the unchecked option to file an internal defect when a quarantine is approved, the unchecked option to release automatically after 20 consecutive passes, detection threshold 20% with minimum runs 10, and a warning above 8 quarantined tests](images/flaky-tests-policy.png)

*The Policy tab with the defaults of a project that has not saved a policy.*

| Setting on the page | API field | Default | Range |
|---|---|---|---|
| SLA (days a test may stay quarantined) | `sla_days` | 14 | 1 to 365 |
| File an internal defect when a quarantine is approved | `auto_create_defect` | Off | |
| End quarantine automatically after N consecutive passes (checkbox) | `auto_promote` | Off | |
| End quarantine automatically after N consecutive passes (number) | `promote_after_passes` | 20 | 1 to 1000 |
| Detection threshold (failure %) | `detection_flip_rate_threshold` | 20% (0.20) | 0 to 1 |
| Minimum runs | `detection_min_runs` | 10 | 1 to 1000 |
| Warn when more than this many tests are quarantined | `max_active_quarantined` | 8 | 0 to 1000, 0 is no limit |

- The SLA does not set the length of a quarantine. The length is the 14-day window from step 4. With the defaults both dates fall on the same day.
- A new SLA applies to quarantines approved after the change.
- The detection threshold and minimum runs are used only by the pipeline's automatic proposals. They do not change the Detected list.
- The defect that the second setting files is an internal TestLookup defect. No Jira issue is created.
- The limit only warns. Past it, the Quarantined tab reads, for example, "12 tests are quarantined; this project's policy warns past 8." No approval is blocked.

## The Fixer

The Fixer is an optional agent that tries to repair quarantined tests. For a project where it is enabled, it picks the quarantined tests with the highest failure rate, asks the configured language model for a change to test code only, reruns the test with the change in a container, and can open a draft pull request on GitHub for a change that passed every rerun.

Be clear about its state before you plan on it:

- It is disabled by default, with mode `shadow`, no runner and no schedule. In that state it does nothing.
- It has two modes. `shadow` records what it would do. `suggest` opens draft pull requests. There is no mode that merges.
- It generates nothing while `AI_OFFLINE_MODE=true`, which is the default.
- A pull request also needs a configured model, the GitHub integration, and Docker available to the worker.
- The repository holds no measured figure for how often its changes work.

Its settings are on the **Fixer** card under **Admin → AI → AI agents**. A QA Lead configures it and can click **Run now** on the card. The API route `POST /api/v1/projects/<project-id>/fixer/run` accepts a project QA Engineer. See [The Fixer](../../../../user-guide/fixer.md).

## Reading the numbers

| Figure | What it counts | Over what |
|---|---|---|
| **Detected** tab count, "tests flagged" | Rows on the list: at most 50, plus tests a person marked as flaky | Last 30 days, as of the last Refresh |
| "flaky (pass and fail alternately)" | Rows with 2 or more flips in their newest 10 results, plus tests a person marked as flaky | Same |
| "quarantine candidate" | Rows recommended for quarantine | Same |
| **History** dots | The newest 10 results of the test, one dot each | Same |
| **Fail %** | Failed and broken results divided by the results used | Newest 30 results in the last 30 days |
| **Flakiness score (4 signals)** | The weighted mean of the four signals, with the confidence beside it | Last 30 days, as of the nightly job or the last Refresh |
| **Impact** | Failure rate × log2(results + 1) × 20, capped at 100. It only orders the list | Same results as Fail % |
| **Proposed**, **Quarantined**, **History** tab counts | Requests in each group of states | All time |
| **Failure rate** and **Window** on a request | The share of results that failed, and how many results that was measured over | At the time of the proposal or of the last recheck |
| **SLA due** | The approval date, or the date of the last renewal, plus the SLA days stored on the request at approval | |

## Automate it

**API.** Paths are under your instance address. A session works on every call. An API key works on the read calls with the `project:read` scope and on **Refresh** with `project:write`. The QA Lead calls need a key that belongs to a QA lead and has the `project:admin` scope or no scopes at all. The key created for CI in the developer guide has neither, so it gets `403` there. The same holds for the `testlookup quarantine approve`, `reject` and `release` commands.

| Call | What it does | Role |
|---|---|---|
| `GET /api/v1/projects/{project_id}/flaky-coach` | The Detected list with evidence and scores. `days` 1 to 365 (default 30), `limit` 1 to 200 (default 50) | Project member |
| `POST /api/v1/projects/{project_id}/flaky-coach/refresh` | What **Refresh** does | QA Engineer |
| `GET /api/v1/analytics/flaky-scores?project_id=` | Scores for the project, highest first | Project member |
| `GET /api/v1/analytics/flaky-tests?project_id=&days=` | The list behind the Failures figure | Project member |
| `GET /api/v1/quarantine?project_id=&status_filter=&live_only=` | Requests, newest first. The total is in the `X-Total-Count` header | Project member |
| `GET /api/v1/quarantine/stats?project_id=` | Number of requests in each state | Project member |
| `POST /api/v1/quarantine` | Propose. Needs `project_id` and `test_fingerprint`. Answers `503` when the flag is off | QA Lead |
| `POST /api/v1/quarantine/{id}/approve`, `/reject`, `/release` | Decide or release. Body: `notes`, and `quarantine_duration_days` on approve | QA Lead |
| `GET`, `PUT /api/v1/projects/{project_id}/quarantine/policy` | Read or replace the policy. `PUT` replaces every field | Member, QA Lead |
| `GET /api/v1/projects/{project_id}/quarantine/manifest` | The quarantines in force. Sends an `ETag` and answers `304` to `If-None-Match` | Project member |

**CLI.**

```bash
testlookup quarantine list --project "<project>" --live-only
testlookup quarantine approve <request-id> --reason "Flaky, fix in progress" --days 14
testlookup quarantine reject <request-id> --reason "Real regression"
testlookup quarantine release <request-id> --reason "Fixed"
testlookup ci-verdict --run "$RUN_ID" --project "$TESTLOOKUP_PROJECT"
```

The CLI has no command to propose a quarantine or to list the Detected tests.

**MCP server.** These tools exist for an AI assistant connected through the MCP server.

| Tool | What it does | Browser approval |
|---|---|---|
| `get_flaky_tests` | The flaky list for a project (the Failures rule) | No |
| `list_quarantine_requests`, `get_quarantine_stats` | Read requests and counts | No |
| `propose_quarantine` | Creates a proposal, or adds a reason to the live request | No |
| `approve_quarantine`, `reject_quarantine`, `release_quarantine` | Decide or release one request | Yes |
| `promote_ready_quarantines` | Lists tests that are ready to promote. With `dry_run=False` it releases at most 10 | Yes, to release |

A tool that needs approval first returns a review link. A QA lead opens it in a separate signed-in browser session, approves or rejects that exact action with a fresh MFA code (so the account needs MFA enabled), and the assistant then repeats the call. The server also offers two resources: `testlookup://projects/{project_id}/quarantine-manifest` and `testlookup://projects/{project_id}/flaky-tests`. See [Use agents and assistants](agents-and-assistants.md).

**Insights.** With the flag `cross_run_insights` on, an hourly job checks each project with rules, and its findings appear on the **Insights** card on Home and under **Inbox**, **Insights**. One check is about flakiness: "flake rising". It compares the last 7 days with the 7 days before, for each suite with at least 5 runs in both weeks, using the Failures rule (3 results, 5% to 95% failed, 2 flips). It reports a suite that has at least 3 flaky tests this week, at least twice as many as the week before, and at least 2 more.

## Good to know

- **Nothing is quarantined without an approval.** Proposals, expiry, the recheck and, if the policy says so, the release are automatic. The approval is not: an account with the QA Lead role makes it. By default that can be an API key. Set `GOVERNANCE_REQUIRES_INTERACTIVE_SESSION=true` if a signed-in person must make it.
- **The flag is not on everywhere.** With `flaky_auto_quarantine` off for a project, proposing answers `503`, the manifest is empty, existing quarantines are not applied, and proposals do not expire. A QA lead sees "Quarantine is off for this project" on the Detected tab. Approve, reject and release still answer, but an approval has no effect while the flag is off.
- **Quarantine does not reach back.** Only results that arrive while the quarantine is in force are left out of the release gate. Failures recorded before the approval still count there until newer results replace them. `ci-verdict` works differently: see step 5.
- **A real intermittent product defect looks the same as a flaky test.** The score and the recommendation measure behaviour, not cause. Read the evidence before you propose.
- **The Detected list is as fresh as the last Refresh, and the score as fresh as last night.** Neither changes at the moment a run is uploaded.
- **Nothing is quarantined by itself.** A place on the Detected list, a recommendation or a score never quarantines a test, and neither the release gate nor `ci-verdict` reads them. Two things do treat an unquarantined failure more gently: the run recommendation ignores a failure classified as flaky or infrastructure by a person or by a corroborated analysis, and the GitHub check (below) treats tests on the Detected list as known flaky.
- **Notifications.** The project's notification policy decides whether events are sent for a test that was quarantined, released, stale, or ready to leave quarantine. All four are on for a project that has not changed its policy. Email, Slack, Teams and webhooks deliver them only when configured, and outbound channels send nothing while `AI_OFFLINE_MODE=true`.
- **GitHub and GitLab.** With the GitHub integration on and offline mode off, a run's check concludes `neutral` when every failure is quarantined or on the Detected list. That set is wider than the one `ci-verdict` uses. The GitLab commit status has no neutral state.
- **Schedule, all UTC.** 03:30 model training from past decisions, 04:00 quarantine maintenance (expiry, recheck, stale), 06:10 flakiness scores, and every hour at :40 the Insights checks.

## Related

- [Getting started for QA engineers](../getting-started/qa-engineer.md): the first look at the Flaky tests page.
- [Getting started for developers and SDETs](../getting-started/developer-sdet.md): the CLI, API keys and `ci-verdict` in a pipeline.
- [Getting started for QA leads and release managers](../getting-started/qa-lead-release-manager.md): approvals in the Inbox and the release gate.
- [Track a release and decide Go or No-Go](release-go-no-go.md): how quarantined tests are treated by the gate.
- [Find out why tests failed](failure-analysis.md): the Failures page and **Mute**.
- [Quarantine policy and CI gating](../../../../user-guide/flaky-tests.md) and [The Fixer](../../../../user-guide/fixer.md) in the user guide.
- [Feature flags](../../../operations/feature-flags.md): `flaky_auto_quarantine` and how to limit it to some projects.
- The in-app guide at `/docs/flaky` on your instance.
