# Getting started for QA engineers

This guide is for the person who looks at failed test runs every day and decides what each failure means. TestLookup is an open-source software test intelligence product: it stores every test run, groups and classifies the failures, and tracks flaky tests and release readiness. In about an hour you will have read the Home dashboard, opened a failed run, seen its failures grouped by error, read the stored analysis of one test, corrected its category, checked the flaky list, and filed a defect. Everything in steps 1 to 7 works with no language model.

![One failed test from upload to a stored analysis: the report is parsed, the ingestion stage collects failed tests, the root_cause_analysis stage checks for a saved correction, then a classification hint, then the ML classifier, a language model and the rules engine. A confidence gate marks low results for review, the analysis is stored, and a correction is applied the next time the same test fails](../diagrams/qa-engineer-failure-analysis.svg)

*Each failed test gets one stored analysis. A correction you record is applied directly the next time the same test fails.*

## Before you start

You need:

- A running TestLookup instance with at least one project that has runs. If nobody has installed TestLookup yet, start with the [platform administrator guide](platform-administrator.md). If the project has no runs yet, the [developer and SDET guide](developer-sdet.md) shows how to send them.
- An account with the **QA Engineer** role in that project. A Viewer or Tester can read every page in this guide, but cannot correct a classification, start an analysis, refresh flaky detection or create a defect.
- A few steps need a **QA Lead**: proposing or approving a quarantine, reassigning a failure, and accepting or rejecting a run report. Each step says so.

The examples use **E-Commerce Platform**, a project in the demo data set, which has sample runs, failures and stored analyses. Your own numbers and test names will differ.

Roles are ranked Viewer, Tester, QA Engineer, QA Lead, Admin. Your role in a project is the lower of your instance role and your project role.

## 1. Sign in and pick a project

1. Open your instance, for example `https://testlookup.example.com`, and sign in with your email or username and password. A development install also shows quick-login buttons on the sign-in page.
2. In the top bar, open the project selector (it reads **— Select project —**) and choose your project.
3. Leave the release picker next to it on **All releases** for now.

The sidebar shows **Home** and **Inbox**, then four groups: **Investigate** (Runs, Failures, Flaky tests), **Quality** (Trends, Suites, Test cases, Reports), **Release** (Release gate, Releases) and **Assist** (Ask AI). The search box is in the top bar.

Most pages have their own time-window buttons (**24h**, **7d**, **14d**, **30d**, **90d**). The window you pick is remembered in your browser and shared between pages. The default is 30 days.

## 2. Read the Home dashboard

Click **Home**. The page title is **Dashboard**.

![The Dashboard header for the E-Commerce Platform demo project: a No-Go readiness banner with pass rate, new failures in 24 hours and sample size, above five tiles for total executions, average pass rate, new failures in 24 hours, flaky tests and active defects](images/qa-engineer-home-dashboard.png)

*The readiness banner and the five tiles for the demo project, over the last 30 days.*

The banner at the top is a readiness signal for the project in the selected window. It shows a pill and a short phrase: **Go** (release cleared, or go with watch), **Conditional** (review before release), **No-Go** (release blocked by unresolved failures) or **Pending** (awaiting evidence). Next to it are **Pass rate**, **New failures · 24h** and **Sample**. Open **How this verdict is decided** at the bottom of the page to see the inputs. This banner is not the recorded decision for a release. That is on the **Releases** page and is covered in the [QA lead and release manager guide](qa-lead-release-manager.md).

The five tiles:

| Tile | What it counts | Click to open |
|---|---|---|
| **Total executions** | Test results in the window | Runs |
| **Avg pass rate** | Passed divided by passed, failed and broken. Skipped tests are left out | |
| **New failures · 24h** | Failed or broken results from the last 24 hours, whatever window is selected | Failures |
| **Flaky tests** | Tests whose recent runs mix passes and failures (see step 6) | Flaky tests |
| **Active defects** | Defects that are Open or In progress | Defects |

Below the tiles are the **Pass rate trend** and **Status breakdown** charts, then two tabs: **Top failing** (the tests with the most failures and a **Failure categories** chart) and **Activity**.

## 3. Open a failed run

1. Click **Runs**. The **Test Runs** table lists each build with its status, test counts, pass rate and timing. Use the status filter to show only **Failed** runs.
2. Click a failed build. In the demo project, open the newest build named `build-…` on branch `main`.

A run has five tabs:

| Tab | What you use it for |
|---|---|
| **Tests** | Every result. The chips (**failed**, **passed**, **skipped**) filter the table. Columns: Test Name, Suite, Status, Duration, Category |
| **Analysis** | The run-level picture: verdict, risk, blocking issues, and failures grouped into clusters with **File defect** on each |
| **Changes** | What changed since the last good run: new failures, resolved failures and the pass-rate difference. The commit list needs a GitHub integration and offline mode off |
| **Evidence** | The run report and the pipeline stages that produced it |
| **Timing** | Wall clock, summed test time, slowest tests. Wall clock shows "not reported" when the report had no timestamps |

The **⋯** menu on the run has **Trigger pipeline**, **Deep investigation**, **Refresh analysis**, **Export PDF**, **Download evidence bundle**, **Export analysis history**, **Compare to previous run**, **Release gate** and **Ask AI about this run**. Starting a pipeline or a deep investigation needs QA Engineer.

A run report is marked **Draft: awaiting human review** until a QA Lead accepts it in **Inbox**, **Approvals**. By default this review is recorded but not enforced: a draft report can still be exported.

## 4. See failures grouped and classified

Click **Failures**. The page title is **Failure Analysis**. It answers three questions for the window: what is failing, is it new, and what kind of failure is it.

**Is it new or repeating.** The banner gives one verdict for the window: **First-time failure**, **Repeat failure**, **Flaky**, **Recovering** or **Stable**. In the **Top failing tests** table, the **Signal** column marks each test as a repeat failure or as flaky with its failure rate. The tiles show **Repeat failures**, **Flaky tests**, **Uncategorized**, **Total executions** and **Median time to fix**. To compare one run with the one before it, use **Compare** under Runs, which labels each test as a new failure, still failing, fixed and so on.

**Grouped by error.** Open the **Groups** tab.

![The Failure groups table on the Failures page: ten groups ranked by failure count, each with the first line of its error message, failures, share, tests, runs, first seen, last seen, category and a trend line](images/qa-engineer-failure-groups.png)

*Failures in the demo project grouped by the first line of the error message, largest group first.*

Failures are grouped by the first line of the error message, after numbers, ids and timestamps are replaced so that the same error with different values lands in one group. This is text matching, not a model. One group with seven tests usually means one cause, so start with the largest group. Failures with no error message are counted separately under the table.

**Classified.** Every analysed failure has one of these stored categories:

| Category | Meaning |
|---|---|
| **Product Bug** | A regression in the product under test |
| **Infrastructure** | Environment, network or platform failure |
| **Test Data** | Bad fixture, missing seed data or a stale snapshot |
| **Automation Defect** | The test code is broken, not the product |
| **Flaky** | Intermittent: passes on retry, a race or a fixture issue |
| **Unknown** | Not classified, or no rule matched. Counted in the **Uncategorized** tile |

The **Kind** column and the **Categories** tab roll these up into three broader kinds: **Product**, **Test code** and **Infrastructure**, plus **Unknown**.

Each row has three actions. **Suspects** ranks commits since the last green run. **Jira** opens a prefilled Jira issue (step 7). **Mute** proposes a quarantine and needs a QA Lead (step 6).

## 5. Read one analysis and correct it

1. Go back to your failed run and, on the **Tests** tab, click a failed test. A panel opens on the right. In the demo project, pick a test whose result shows **Pending Human Review**, for example `testSearchCase02`.

![The test panel for testSearchCase02: the error message "Search returned 24 results, expected 25", and a Triage result card with the category Test Data, a Pending Human Review marker, the note "low confidence, needs human review" and an estimated confidence of 78%](images/qa-engineer-test-analysis.png)

*A stored analysis from the demo data set. Confidence 78 is below the default threshold of 80, so the result is marked for review.*

2. Read the panel from top to bottom:
   - **Error and stack trace**: what the test reported.
   - **Triage result**: the category, the confidence, and a line that says what produced the result (the rules engine, the ML classifier, a named model, or human review).
   - **Suggested root cause**, **Confidence + why**, **Investigation trail**, **All recommended actions** and **Evidence**: what the result rests on.
   - The tabs underneath: **History** (this test across recent runs), **Steps**, **Details** and **Triage evidence**.
3. If a failed test has no analysis yet, click **Analyse Root Cause** to analyse it now.
4. If the category is right, click **Confirm**. If it is wrong, click **Correct**.
5. In **Correct classification**, choose the right category (**Flaky**, **Product Bug**, **Infrastructure**, **Test Data** or **Automation Defect**), add an optional comment, and click **Record correction**.

You see the message "Correction recorded — feeds the next training export." and the panel changes:

![The same panel after the correction: the Triage result card reads "Produced by human review", the category is Product Bug, and the result is labelled "Corrected by a person" with human-corrected confidence 95%](images/qa-engineer-corrected-result.png)

*After the correction the result is labelled as corrected by a person, with confidence 95.*

What happens next:

- **The same test, next failure.** When this test fails again in the same project, TestLookup applies your category before any engine runs. The new result has confidence 95 and is not marked for review. A test is "the same" when its class name and test name match.
- **Training.** Corrections and confirmations are labels for the ML classifier, which retrains nightly once the instance has at least 200 labelled failures.
- **Scope.** A correction covers one test. To classify every failure that matches a pattern, ask a QA Lead to add a classification hint for the project (API only: `/api/v1/projects/<project-id>/classification-hints`).

The confidence threshold (default 80) is a setting, not a measure of accuracy. A result below it is marked **Pending Human Review**. A result above it has not been checked by anyone until you confirm it.

## 6. Check flaky tests

Click **Flaky tests**. The page works on one project at a time and has five tabs: **Detected**, **Proposed**, **Quarantined**, **History** and **Policy**.

In plain terms, a test is listed on **Detected** when it has at least three results in the last 30 days and both a pass and a failure among them. Each row shows:

- **Fail %**: the share of its results that failed.
- **Flakiness score (4 signals)**: a 0 to 1 score built from pass/fail flips, retries, differences between environments and runtime spread. It needs at least five observations and is computed nightly. Click **Refresh** (QA Engineer or higher) to compute it now for your project. Until then the column reads "not scored yet".
- **Recommendation**: **Quarantine**, **Investigate**, **Monitor** or **Healthy**, based on the failure rate. A test that fails the same way without alternating is marked "consistent failure: look for a regression" and is not recommended for quarantine.

Click a row to see the evidence: total and failed runs, the date it started, a confidence interval for the failure rate, the likely cause and suggested actions.

**The numbers differ between pages, by design.** The **Flaky tests** tile on Home, the flaky count on Failures and the header of this page use three separate calculations with different windows and thresholds. In the demo project they read 35, 40 and 45 on the same day. Use this page when you decide what to do about one test, and treat the Home tile as a trend indicator.

**Quarantine** is a recorded decision that a test is flaky. A quarantined test still runs and its results are still stored. TestLookup leaves its later failures out of the release gate and out of the `testlookup ci-verdict` CI check. Nothing in your test suite is skipped or changed.

- A **QA Lead** proposes a quarantine with **Propose quarantine** on a Detected row, or **Mute** on the Failures page. As a QA engineer you see **Mute** disabled with the note "QA Lead role required".
- A **QA Lead** approves or rejects the proposal on the **Proposed** tab or in **Inbox**, **Approvals**. Every quarantine is approved by a person. An undecided proposal expires after 7 days.
- The feature flag `flaky_auto_quarantine` controls the workflow. It is on for a new install. When it is off, proposing is not available.
- The **Policy** tab shows the project's settings, for example an SLA of 14 days. Only a QA Lead can change them.

Your part is the evidence: find the flaky tests, read the likely cause, and tell your QA Lead which ones to quarantine and which are real regressions.

## 7. Work your Inbox, search, and file a defect

**Inbox.** Click **Inbox**. It has four tabs:

| Tab | Contents |
|---|---|
| **Assigned to me** | Failed and broken tests assigned to you that are still pending review. **Update status** sets one to Reviewed & approved, Defect created, Automation script issue, Flaky test or Won't fix, which removes it from the list |
| **Approvals** | Run reports, quarantine proposals and test cases waiting for a decision. You can see the queue. Only a QA Lead can accept or reject run reports and quarantine proposals |
| **Activity** | What you did and what involves you |
| **Insights** | Hourly checks across runs, for example rising flakiness. No model is involved |

Failures are assigned automatically when a run finishes: to the suite owner if the suite has one, otherwise to one of the project's QA leads. So a QA engineer's list stays empty until a suite is assigned to them or a QA Lead uses **Reassign**. A QA Lead also gets a **Mine** / **Team** switch, and the tab is then called **Team failures**. The sidebar badge on Inbox counts failures assigned to you across all projects.

**Search.** Type in the top-bar box and press Enter, for example part of an error message such as `expected 25`. The **Search** page lists matching tests, runs, suites, defects, flaky tests and releases, with a **Scope** filter for each. **Keyword** mode is a case-insensitive substring match and always works. **Semantic** and **Hybrid** modes cover test results only and need the optional vector store and an embedding model. Without them, search falls back to keyword results.

**File a defect.** There are three ways, and they need different things:

| Where | What it does | Needs |
|---|---|---|
| **Failures**, **Defects** tab, **New defect** | Creates a defect in TestLookup with a title, severity (P0 to P3), failure category, test name, suite and an optional Jira link | QA Engineer. Works with no integration |
| Run, **Analysis** tab, **File defect** on a cluster | Promotes a failure cluster to a defect. Leave the Jira project key blank for a local draft. A promotion that names a Jira project, or is Critical or High, waits for a QA Lead in Inbox, Approvals | QA Engineer |
| **Jira** on a Failures row, or **Create Jira Defect** in the test panel | Opens a prefilled Jira issue for you to confirm. If an open defect with the same error is already linked to an issue, that issue gets a comment instead of a duplicate | QA Engineer, Jira configured, and `AI_OFFLINE_MODE=false` |

Offline mode is on by default (`AI_OFFLINE_MODE=true`). While it is on, nothing is sent to Jira and the **Jira** button is disabled with a note that says so. **New defect** still works, and you can paste the link of an issue you opened by hand.

After **Create defect**, you see "Defect … created" and the defect is in the table on the **Defects** page, where QA engineers can change its status, assign it and link a Jira issue.

## 8. Ask AI, when a model is configured

**Ask AI** answers questions about one project in plain language, such as "What failed in the latest build, and why?". It answers from read-only lookups of runs, failures, test history, flaky tests, quarantine and release-gate data, and each answer shows how it was looked up and links the builds and tests it names.

It needs a reachable language model, the analysis mode set to **Auto** or **LLM**, and the `ask_ai_chat` flag (on by default). With no reachable model the page opens but a question returns an error instead of an answer. Your administrator sets the model under **Admin**, **AI**. See the [platform administrator guide](platform-administrator.md).

## What you have now

- You can read the Home dashboard and know what each of the five tiles counts.
- You opened a failed run and know which of its five tabs answers which question.
- You saw failures grouped by error message and classified into six categories.
- You read one stored analysis with its evidence and recorded a correction that is applied the next time that test fails.
- You know how a test gets on the flaky list, and who proposes and approves a quarantine.
- You created a defect that needs no integration, and you know what the Jira path needs.

## Good to know

- **What works with no language model.** Parsing, grouping by error, the rules engine, the ML classifier, corrections, flaky detection and scoring, quarantine, Insights, keyword search, the release gate and defects in TestLookup. A model adds written explanations, deeper per-test investigation and Ask AI.
- **Which engine answers.** In the default Auto mode the order is: a trained ML classifier, then a language model if one is configured, then the rules engine. The ML classifier needs at least 200 labelled failures on your instance before it is trained. Each stored analysis records which engine answered.
- **Rules results are usually marked for review.** With the default threshold of 80, the rules engine's keyword matches score 55 to 75, so they show **Pending Human Review**. This is expected.
- **Confidence is not accuracy.** It is the engine's own estimate. TestLookup publishes no accuracy figure for any engine.
- **Unknown is a category.** Not every failure gets one of the five named categories.
- **"Coverage" means test execution.** The Coverage page shows which tests and suites ran. TestLookup does not import or report code coverage.
- **Flaky numbers.** A flakiness score appears only after the nightly job or a **Refresh**, and a flaky test that is real but intermittent product behaviour looks the same as a flaky test. Read the evidence before you propose a quarantine.
- **Outbound integrations are off by default.** Jira, Slack, Teams, GitHub, GitLab, webhooks and hosted models do nothing while `AI_OFFLINE_MODE=true`.

## Next steps

- [Triaging failures](../../../../user-guide/triaging-failures.md): the full reference for the Failures page and the Inbox.
- [Working with runs](../../../../user-guide/working-with-runs.md): run tabs, compare and exports.
- [Flaky tests](../../../../user-guide/flaky-tests.md): detection, quarantine and the CI verdict.
- [Defects](../../../../user-guide/defects.md): the Defects page and the Jira connection.
- [AI features](../../../../user-guide/ai-features.md): analysis modes, the confidence threshold and Ask AI.
- [Roles and permissions](../../../../user-guide/roles-and-permissions.md): what each role can do.
- [Feature flags](../../../operations/feature-flags.md): defaults for a new install and an upgraded one.
- The in-app guide at `/docs/failure-analysis`, `/docs/flaky` and `/docs/inbox` on your instance.
- Other getting-started guides: [developer and SDET](developer-sdet.md), [QA lead and release manager](qa-lead-release-manager.md), [platform administrator](platform-administrator.md), and the [index](./README.md).
