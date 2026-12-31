# Getting started for developers

This guide is for the application developer whose change failed tests and who wants to know why. TestLookup is an open-source software test intelligence product: it stores every test run, groups and classifies the failures, and tracks flaky tests and release readiness. In about half an hour you will have found your run, read what failed and what changed since the last good run, checked whether a failure is a known flaky test, compared two runs, and requested a comparison report. Nothing in this guide needs a language model.

**How this guide was checked:** checked in code only, at commit `efda6699e`. The steps were not walked on a running instance, and it has no screenshots yet.

Sending results from a pipeline is a different job. It is covered in [Getting started for developers and SDETs](developer-sdet.md) and needs the QA Engineer role.

## Before you start

You need:

- A running TestLookup instance with a project that already has runs. If it has none, the [developer and SDET guide](developer-sdet.md) shows how to send them.
- An account with the **Developer** role, and membership of the project. Ask an administrator or your QA Lead. Developer can be your main role, or an extra role added to a rank you already hold.

**What the Developer role is.** TestLookup has five ranks: Viewer, Tester, QA Engineer, QA Lead, Admin. Beside them are four job roles: Developer, Release Manager, Project Manager and Product Manager. A job role is not a rank. It gives you two things:

- **The Viewer rank.** Every check that names only a rank treats a job role as a Viewer. The web app hides and disables controls by rank, so most pages look the same to you as to a Viewer.
- **A named set of permissions.** A check that names a permission lets you through if your role holds it. The Developer set includes `analysis.trigger`, which step 6 uses.

If Developer is an extra role on top of QA Engineer or a higher rank, your rank decides and the [QA engineer guide](qa-engineer.md) applies to you as well.

For an action that changes something, your account and your project membership must both hold the permission. A project role can lower what you may do in that project. It cannot raise it.

## 1. Sign in and find your run

1. Sign in and choose your project in the project selector in the top bar.
2. Click **Runs**. The page title is **Test Runs**. The tabs at the top are **History**, **Live** and **Compare**.
3. Click the build for your change.

The sidebar shows **Home** and **Inbox**, then **Runs**, **Failures**, **Flaky tests**, **Trends**, **Suites**, **Test cases**, **Reports** and **Release gate**. **Ask AI** appears only when its flag is on and the analysis mode uses a language model. **Releases** and **Admin** are not shown to you: Releases needs the QA Engineer rank and Admin needs QA Lead. If you open `/releases` directly, you are sent back to the dashboard.

On the Runs page, **Upload report** (shown when the `manual_upload` flag is on) and the buttons that start a pipeline are disabled for you, with the tooltip "QA Engineer role required".

## 2. Read what failed

A run has five tabs: **Tests**, **Analysis**, **Changes**, **Evidence** and **Timing**. You can open all five.

1. On **Tests**, use the status chips to show only failed tests. The table has a **Category** column with the stored failure category of each failed test.
2. Click a failed test. The panel shows **Error and stack trace**, and the tabs **History**, **Steps** and **Details**.

What you do not get on a single test: its full stored analysis, with the evidence and the recommended actions. The test's **History** tab still shows, for each run, the category, the confidence and the first 300 characters of the root cause. In place of the **Triage result** card you see "Root cause analysis is available to QA engineers and above." The **Triage evidence** tab is not shown, and there is no **Analyse Root Cause** button. Reading one test's stored analysis, starting one and correcting one all need the QA Engineer rank.

The run-level **Analysis** tab is different. It has no rank check, so you can read it.

In the run's **⋯** menu you do not see **Trigger pipeline** or **Deep investigation**. Both need the QA Engineer rank. **Compare to previous run** is there, and is disabled when the run has no suite.

## 3. See what changed since the last good run

Open the **Changes** tab. The first card is titled **What changed since the last good run**. If no earlier run of the branch passed every test, the title names the nearest earlier run above a pass-rate threshold instead, and a note under the baseline says so.

The card shows:

- Three figures: **Pass rate delta**, **New failures** and **Resolved**, and the baseline build they are measured against.
- **New failures**: up to 10 tests that fail now and did not fail in the baseline. **Narrow**, on a row whose test has a stored identity, walks that one test back to its own last pass.
- The commit list, headed **Commits since build #N**. It lists up to 5 commits with the short hash, message and author.

Where the commits come from:

- **From the run itself.** When the pipeline sent a commit range with the results, the list carries the line "Commits supplied with the run (no GitHub call)." The CLI sends this range when it uploads from inside a git checkout. See step 4 of the [developer and SDET guide](developer-sdet.md).
- **From GitHub.** Otherwise the list is read through the project's GitHub integration. That needs offline mode off, the `github_checks` flag on, and a project GitHub integration that is enabled, has a token and names the run's repository.

When there is no list, the card says why in one line, for example "Commit list unavailable: offline mode (AI_OFFLINE_MODE=true)." or "Commit list unavailable: this run carries no commit hash."

Below the first card are **Likely affected tests** (this run's tests ranked against the changed files), a **Configuration drift** card when the run has drift data against the baseline, and **Did anything get slower?**. At the bottom are three links: **Compare with build #N**, **Compare with the previous run** and **Open Compare**.

## 4. Check the Failures page

Click **Failures**. The page title is **Failure Analysis**. It has four tabs: **Groups**, **By suite**, **Scatter** and **Categories**. **Groups** puts failures with the same first error line together (ignoring values that change from run to run, such as ids and counts), so one group with many tests usually has one cause.

The row actions on a failing test:

| Action | For you | Needs |
|---|---|---|
| **Suspects** | Works. It ranks the commits in the run's commit range against the failing test, and says so when the run has no commit range | Any project member |
| **Jira** | Disabled, with "QA Engineer role required" | QA Engineer, plus a working delivery path: Jira set up with offline mode off, or a webhook receiver |
| **Mute** | Disabled, with "QA Lead role required" | QA Lead |

## 5. Check whether it is a known flaky test

Click **Flaky tests**. The page works on one project at a time and has five tabs: **Detected**, **Proposed**, **Quarantined**, **History** and **Policy**. If your failing test is on **Detected** or **Quarantined**, the failure may not come from your change.

You can read every tab. You do not see the **Refresh** button, which needs the QA Engineer rank: the page tells you to "Ask a QA engineer to refresh the analysis." **Propose quarantine** is not offered to you. Proposing and approving a quarantine need the QA Lead rank.

## 6. Compare two runs and request a comparison report

Click **Runs**, then the **Compare** tab. The page title is **Run Compare**. There are two ways to pick the runs:

- **Latest suite comparison.** Choose a **Suite name** and click **Compare latest**. It compares the latest completed run of the suite with the previous completed run on the same branch. One project must be selected in the top bar.
- **Manual historical comparison.** Choose a **Left run (baseline)** and a **Right run (target)**, then click **Compare**. **Suite scope** limits both pickers to one suite.

The result shows a card for each side, four figures (**Pass rate**, **Failed tests**, **New failures**, **Duration**) and a table of tests whose status or duration differs. The filter buttons are **All**, **New failures**, **Regressed**, **Still failing**, **Duration spikes**, **Fixed**, **New tests**, **Removed** and **Renamed**. A **Coverage changes** button, when it is shown, lists tests whose skipped or unknown status changed between the runs. It is about which tests ran, not about code coverage. The table lists at most the first 500 differences.

**Generate comparison report.** When no report exists for the pair of runs, the page says "No comparison report exists for these runs yet." and shows the **Generate comparison report** button.

- **Why you can use it.** The button and the API route behind it check the `analysis.trigger` permission, not a rank. The Developer role holds that permission, as do QA Engineer and above and the Release Manager role. A Viewer, a Tester, a Project Manager or a Product Manager sees the line "A user with analysis permission in this project can request one." in place of the button. You need the Developer role on your account and in the project.
- **What it produces.** A **Comparison Report** panel with a risk level, a confidence figure out of 100, a short summary, and the lists **Key differences**, **New risks** and **Actions**.
- **Whether it needs a model.** No. TestLookup first tries the configured language model. If no model answers, if the project has reached its model cost cap, or if the model's summary states figures that do not match the comparison, the report is built from the comparison figures alone and is marked "deterministic fallback".
- **What else to know.** The report is saved. Everyone who can open the comparison sees it afterwards, and asking again returns the saved report. If writing it takes more than 60 seconds, it is queued and appears on the page when it is ready. The request is recorded in the project's activity. The button is not offered while the page says **Per-test comparison unavailable**, which means one of the two runs has incomplete test detail.

## 7. What a pull request or merge request shows

This section applies only when the integration is on. On a default install it is off and nothing is posted: `AI_OFFLINE_MODE=true` is the default, and it blocks every call to GitHub and GitLab. Posting also needs a GitHub or GitLab integration set up for the project and the `github_checks` or `gitlab` flag. Both flags are on for a new install and keep their stored value on an upgraded one.

**GitHub check.** A check run named "TestLookup · *project*" on the run's commit. The run must carry the full 40-character commit hash.

- The conclusion is `success` when nothing failed, `failure` when something did, and `neutral` when every failure is a known flaky or quarantined test.
- The summary lists the build, branch, the passed, failed, broken and skipped counts, the pass rate, and the counts **Newly failed**, **Known flaky** and **Fixed** against a baseline run.
- Up to 50 failures are attached to source lines as annotations. Failures with no file and line in the stack trace are listed under "Failures without a source location".

**GitHub pull request comment.** One comment for each pull request and TestLookup project. Later runs update the same comment. The run must carry the pull request number and the repository, which the CLI and the reporter SDKs detect in CI, and the repository must be the one the integration names.

- A headline with passed out of total and the pass rate, then the failed, broken and skipped counts.
- **Newly failed** (up to 10 tests, each with the first line of its error), **Known flaky** (up to 5, with a note that these tests are historically flaky and likely not caused by the pull request) and **Fixed** (up to 5).
- In the default mode a green run with nothing fixed adds no new comment. It does update a comment that is already there.

**GitLab.** The merge request gets one note with the same body as the GitHub comment. The commit gets a status named "TestLookup · *project*" that is `success` when nothing failed and `failed` otherwise. GitLab statuses have no neutral state, so a run whose failures are all known flaky is still `failed`.

The check, the comment and the status link back to TestLookup only when the operator has set `PUBLIC_BASE_URL`. The link is built as `/intelligence/<run id>`. The web app's route table at this commit has no page at that path, so if the link opens a not-found page, open the run from **Runs** ([issue 950](https://github.com/test-intelligence/testlookup/issues/950)). Without `PUBLIC_BASE_URL` the check summary still carries the bare path, which is not a working link.

## 8. What the email report contains for you

Email needs SMTP, which is off by default. If your instance sends run emails, the sections you receive depend on your roles.

The Developer role can receive seven of the eight sections:

| Section | Developer |
|---|---|
| **Project details** | Yes |
| **Run and build details** | Yes |
| **Test result totals** | Yes |
| **Suite breakdown** | Yes |
| **Failing tests and diagnostics** | Yes |
| **AI analysis** | Yes |
| **Trends and comparisons** | Yes |
| **Release and quality gate** | No |

- If you hold more than one role, you get the sections of all of them, within what both your account and your project membership allow. A QA Lead or administrator can narrow the sections of a role for one project.
- To turn sections off for yourself, open the account menu, **My notifications**, then **My email report sections**. Clear the sections you do not want and click **Save sections**. **Use role defaults** goes back to the full set for your roles.
- In the plain-text email, the result totals are under `RESULTS`, the failing tests under `FAILING TESTS` and the suites under `BY TEST SUITE`. One email lists at most 25 failing tests and 15 suites.
- The AI part passes the same review check as other channels. When a run's analysis is waiting for review and the check refuses it, the email says "AI analysis for this run is awaiting human review, so its conclusions are not included here." The counts, failing tests and error text are still included.

A sample is in the repository at [`samples/email-reports/roles/developer.txt`](../../../../samples/email-reports/roles/developer.txt).

## What you cannot do, and who can

| You cannot | It needs |
|---|---|
| Read the full stored analysis of one test, or start or correct one | QA Engineer |
| Create an API key. **My API keys** shows "Your role cannot own API keys" | QA Engineer |
| Upload a report or send results | QA Engineer |
| Start a pipeline or a deep investigation on a run | QA Engineer |
| Refresh the flaky test list | QA Engineer |
| Open a Jira issue from a Failures row | QA Engineer |
| Open **Releases** | QA Engineer |
| Propose or approve a quarantine | QA Lead |
| Open **Admin** | QA Lead |

The Developer permission set also names uploading results, correcting a classification, creating an API key and proposing a quarantine for a failure you own. At this commit the routes for those actions check a rank, so they still refuse a Developer. Ask for the QA Engineer rank if you need them.

## Good to know

- **No model is needed.** Runs, failures, categories from the rules engine, flaky tests, compare and the comparison report all work without a language model. A model adds written explanations.
- **Offline mode is on by default.** While `AI_OFFLINE_MODE=true`, nothing is sent to GitHub, GitLab or Jira, and the commit list on the Changes tab shows only commits that came with the run.
- **A category is not a verdict.** The **Category** column is a stored classification from rules, an ML classifier or a language model. It comes with a confidence that is the engine's own estimate. A QA engineer can read the evidence behind it and correct it.
- **Known flaky has two sources.** In the pull request comment, a test counts as known flaky when it is under an active quarantine or is on the project's flaky list.

## Next

- [Getting started for developers and SDETs](developer-sdet.md): send results from CI and fail a pipeline only on failures that are not quarantined.
- [Getting started for QA engineers](qa-engineer.md): what the stored analysis of a test contains and how it is corrected.
- [Working with runs](../../../../user-guide/working-with-runs.md): run tabs, compare and exports.
- [Triaging failures](../../../../user-guide/triaging-failures.md): the Failures page in full.
- [Flaky tests](../../../../user-guide/flaky-tests.md): detection and quarantine.
- [Roles and permissions](../../../../user-guide/roles-and-permissions.md): what each role can do.
- [Integrations](../../../operations/integrations.md) and [feature flags](../../../operations/feature-flags.md): what an administrator sets up before a pull request gets a check or a comment.
- The other guides are listed in the [index](README.md).
