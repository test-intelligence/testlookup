# Troubleshooting

Symptoms first, with the check to run for each.

This page is the one index of symptoms. Every symptom the documentation answers is listed in [Index by symptom](#index-by-symptom) with a link to its answer, and each answer is written in one place: here, in the [FAQ](/docs/faq), on the page of the feature, or, when the fix needs access to the server, in the operator guide in the repository ([user-guide/troubleshooting.md](https://github.com/test-intelligence/testlookup/blob/main/user-guide/troubleshooting.md)).

## A page is empty: check these first

Most "missing data" reports are one of these:

1. **Project scope**: is the selector on the right project, or on All Projects? Some pages work on one project only and ask you to pick it.
2. **Time window**: run listings and most pages start at **30 days**. Choose a longer one.
3. **Filters**: clear them.
4. **Archived or deleted project**: an archived or soft-deleted project vanishes from listings and its runs stop appearing. If your old runs are gone from every page, ask an administrator.

Check these before anything else.

## Index by symptom

### Sending results

| Symptom | Where the answer is |
|---|---|
| [There is no Upload report button on Runs](#there-is-no-upload-report-button-on-runs) | This page |
| [Upload answers 202 (accepted), but no run appears](#upload-answers-202-but-no-run-appears) | This page |
| [The upload failed with `empty_report`](#the-upload-failed-with-empty_report) | This page |
| [401 or "Invalid API key"](#401-or-invalid-api-key) | This page |
| [403 when I upload](#403-when-i-upload) | This page |
| [400, 409, 413, 422 or 429](#upload-answers-400-409-413-422-or-429) | This page |
| [503: should I upload again?](#upload-answers-503) | This page |
| [Wrong format detected](#wrong-format-detected) | This page |
| [Suite names look wrong](#suite-names-look-wrong) | This page |
| [A run says Stopped](/docs/faq#why-does-my-run-say-stopped) | FAQ |
| [One build turned into many runs](/docs/faq#why-did-one-build-turn-into-many-runs) | FAQ |
| [The Live page is empty, or a live run looks wrong](/docs/live#when-a-live-run-looks-wrong) | Watching runs live |
| [`ci-verdict` exits with 2 when nothing failed](/docs/faq#why-does-ci-verdict-exit-with-2-when-nothing-failed) | FAQ |
| Runs show totals, but suites and tests are empty | [FAQ](/docs/faq#runs-show-totals-but-suites-and-tests-are-empty); the fix is in the operator guide |
| A reporter says "Streaming requires a project-scoped API key" | [403 when I upload](#403-when-i-upload) and [API keys](/docs/administration#api-keys) |

### Pages and numbers

| Symptom | Where the answer is |
|---|---|
| [A page or every dashboard is empty](#a-page-is-empty-check-these-first) | Check these first |
| [Two pages show different numbers](/docs/dashboards#when-two-pages-disagree) | Dashboards and metrics |
| [Trends are missing](#trends-are-missing) | This page |
| [The Inbox is empty while tests fail](#the-inbox-is-empty) | This page |
| [A chart says "Waiting to retry"](#a-chart-says-waiting-to-retry) | This page |
| [A chart shows a dash or "Not measured"](#a-chart-shows-a-dash-or-not-measured) | This page |
| ["View in 3D" shows the 2D chart](#view-in-3d-shows-the-2d-chart-with-a-note) | This page |
| [Search does not find a failure I know exists](#search-does-not-find-a-failure-i-know-exists) | This page |
| [Recently ingested data is not searchable](#recently-ingested-data-is-not-searchable) | This page |
| [I renamed a test and lost its history](/docs/faq#i-renamed-a-test-and-lost-its-history) | FAQ |
| [A page is gone from the sidebar](/docs/faq#where-did-a-page-go) | FAQ |

### Analysis and AI features

| Symptom | Where the answer is |
|---|---|
| [No analysis on a run](#no-analysis-on-a-run) | This page |
| [A pipeline says Done with gaps](#a-pipeline-says-done-with-gaps) | This page |
| [The explanations are generic](#the-explanations-are-generic) | This page |
| [An agent timed out](#an-agent-timed-out) | This page |
| [Everything says "needs human review"](/docs/faq#everything-says-needs-human-review) | FAQ |
| [Ask AI is missing from the sidebar](#ask-ai-is-missing-from-the-sidebar) | This page |
| [Ask AI says the month's budget is used up](#ask-ai-says-the-projects-ai-budget-for-the-month-is-used-up) | This page |
| [Root cause refuses to run](#root-cause-refuses-to-run) | This page |
| [The model shows Unreachable or Model Missing](/docs/faq#the-model-shows-unreachable-or-model-missing) | FAQ |
| [Generating test cases from documents was refused](/docs/faq#generating-test-cases-from-documents-was-refused) | FAQ |
| My assistant gets a 401 from the MCP server | [FAQ](/docs/faq#my-ai-assistant-gets-a-401-from-the-mcp-server); every other assistant symptom is in the operator guide ([assistant-connectors.md](https://github.com/test-intelligence/testlookup/blob/main/user-guide/assistant-connectors.md#troubleshooting)) |

### Flaky tests, releases and reports

| Symptom | Where the answer is |
|---|---|
| [A test is flagged as flaky, but it is not](#a-test-is-flagged-that-is-not-flaky) | This page |
| [A known flaky test is not flagged](#a-known-flaky-test-is-not-flagged) | This page |
| [Quarantine is not working, or is off for this project](#quarantine-is-not-working) | This page |
| [The release says Not evaluated, or did not change after a new run](/docs/faq#the-release-says-not-evaluated-or-did-not-change-after-a-new-run) | FAQ |
| [The page asks for a reason when I complete or skip a phase](#the-page-asks-for-a-reason-when-i-complete-or-skip-a-phase) | This page |
| ["Release compliance pack feature is disabled"](#release-compliance-pack-feature-is-disabled) | This page |
| [There is no decision report for my run](#there-is-no-decision-report) | This page |
| [A report looks stale](#a-report-looks-stale) | This page |
| [An export or shared link is refused as pending review](#an-export-or-shared-link-is-refused-as-pending-review) | This page |

### Sign-in and permissions

| Symptom | Where the answer is |
|---|---|
| [403 on something I expect to see](#403-on-something-you-expect-to-see) | This page |
| [I forgot my password](/docs/faq#i-forgot-my-password) | FAQ |
| [My account is locked](/docs/faq#my-account-is-locked) | FAQ |
| [I lost my authenticator](/docs/faq#i-lost-my-authenticator) | FAQ |
| [Nobody can sign in, and the error is 503](/docs/faq#nobody-can-sign-in-and-the-error-is-503) | FAQ |

### Integrations and settings

| Symptom | Where the answer is |
|---|---|
| [Jira, Slack, GitHub or a webhook does nothing](/docs/faq#jira-slack-github-or-a-webhook-does-nothing) | FAQ |
| [Outbound webhook "Test" says no delivery was enqueued](#outbound-webhook-test-says-no-delivery-was-enqueued) | This page |
| [A second Jira ticket for the same failure](/docs/faq#i-got-a-second-jira-ticket-for-the-same-failure) | FAQ |
| [A feature flag seems to do nothing](#a-feature-flag-seems-to-do-nothing) | This page |
| A pull request draft is missing, skipped or failed | Operator guide ([pull-request-drafts.md](https://github.com/test-intelligence/testlookup/blob/main/user-guide/pull-request-drafts.md#troubleshooting)) |

### Installation and upgrades

| Symptom | Where the answer is |
|---|---|
| [Is the server healthy?](/docs/faq#how-do-i-check-that-the-server-is-healthy) | FAQ |
| [The app will not start because a name or port is in use](/docs/faq#the-app-will-not-start-because-a-name-or-port-is-in-use) | FAQ |
| [I upgraded, but I still see the old screens](/docs/faq#i-upgraded-but-i-still-see-the-old-screens) | FAQ |
| [Restore refuses to run](/docs/faq#restore-refuses-to-run) | FAQ |
| An offline install cannot pull images | [FAQ](/docs/faq#an-offline-install-cannot-pull-images); more cases in the operator guide ([air-gapped-install.md](https://github.com/test-intelligence/testlookup/blob/main/user-guide/air-gapped-install.md#10-troubleshooting)) |
| A Docker Compose or k3s deployment does not come up | Operator guide ([deploy-compose.md](https://github.com/test-intelligence/testlookup/blob/main/docs/operations/deploy-compose.md#troubleshooting), [deploy-k3s.md](https://github.com/test-intelligence/testlookup/blob/main/docs/operations/deploy-k3s.md#troubleshooting)) |

## Ingestion

### There is no Upload report button on Runs

The `manual_upload` feature flag is off. It is on for a new install; an administrator turns it back on under **Admin → System → Feature flags**. Until then, send results through the API, the CLI or an SDK. If the button is there but greyed out, your role is below `QA_ENGINEER`.

### Upload answers 202, but no run appears

`202` means the upload was accepted and is queued. Ask what happened to it, using the `task_id` from the answer:

```bash
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  "$TESTLOOKUP_URL/api/v1/ingest/uploads/<task_id>"
```

- **`failed`**: `error` gives the reason. A report with no test cases in it fails with [`empty_report`](#the-upload-failed-with-empty_report) and creates no run.
- **`succeeded`**: the run exists. Check the project selector and the time window on **Runs**.
- **Any other state**: it is still being processed. Wait a few seconds and refresh.

### The upload failed with `empty_report`

The file was read but held no test cases, so no run was created. Open the report: a summary-only file has nothing to ingest. If it does hold test cases, the format was detected wrongly; send it with an explicit format.

### 401 or "Invalid API key"

- **Authentication required**: no key arrived. Send it in the `X-API-Key` header, not as `Authorization: Bearer`.
- **Invalid API key**: the key is wrong or was cut short.
- **API key is inactive** or **has expired**: create a new one.

If the CLI ignores `TESTLOOKUP_API_KEY`, a sign-in saved with `testlookup auth login` is being used instead. Set `TESTLOOKUP_PROFILE=env` to use the variable.

### 403 when I upload

The message names the cause:

- **This needs the QA Engineer role or higher**: you need that role both on the instance and in the project. A key has its owner's role.
- **You do not have access to this project**: ask a QA lead to add you.
- **This API key is restricted to a different project**: use a key for the right project.
- **This API key cannot submit test results**: its scopes only allow reading. Create one with `project:write` or `stream:write`.
- **Streaming requires a project-scoped API key**: a personal key cannot stream results. Ask an administrator for a project key (a [streaming key](/docs/concepts#s)); see [API keys](/docs/administration#api-keys).

### Upload answers 400, 409, 413, 422 or 429

| Code | Cause | What to do |
|---|---|---|
| `400` | The file is empty, or `project_id` or `format` is not valid | A zero-byte file is usually a wrong path after `file=@`: check it locally with `ls -l` |
| `409` | The same `Idempotency-Key` was sent with a different file or settings | Use a new key for a different upload |
| `413` | The file is over 50 MB | Split the report |
| `422` | A field is not valid | The answer names it. In a JSON batch, `status` must be `PASSED`, `FAILED`, `SKIPPED` or `BROKEN`, in capitals |
| `429` | Too many uploads in a minute for the project | Wait for the time in the `Retry-After` header |

### Upload answers 503

Look for an `X-Upload-Task-ID` header in the answer. If it is there, the upload was saved, so check that task (`GET /api/v1/ingest/uploads/<task_id>`) or repeat the same request with the same `Idempotency-Key`; do not send the file as a new upload. If it is not there, nothing was saved: wait a few seconds and retry. The CLI does this for you.

### Wrong format detected

Detection reads content markers. A file missing its distinctive marker is read as Allure if its name ends in `.json`, and as JUnit otherwise. Send with an explicit format or convert to JUnit XML.

### Suite names look wrong

The suite name comes from the report where present and is inferred otherwise; some frameworks declare it only at session level. Results without one go to **Default Suite**, followed by the project name. Set the name in your test framework or reporter: renaming a suite only in TestLookup does not change what the next report sends. See [Suite-name resolution](/docs/ingestion#suite-name-resolution).

## Analysis

### No analysis on a run

Analysis runs after finalisation on its own queue. Check the run finalised; check whether analysis is queued rather than failed.

### A pipeline says Done with gaps

It finished, but at least one step failed and the run went on without it. The reason is beside the status (hover it to see every step and why), or open **Agent stages** on the run's **Evidence** tab.

### The explanations are generic

The built-in rules probably wrote them, because no model was configured or available. Check **Produced by** on the analysis; the routing record names the resolved mode and the reason. Once the model works again, run the analysis again.

### An agent timed out

Its declared fallback applies and is recorded. The run continues; the stage is marked as having fallen back.

## Flaky classification

### A test is flagged that is not flaky

Check the confidence band first. The list starts at 3 results in 30 days, but below 5 there is no [flakiness score](/docs/concepts#f), and a **low** band (fewer than 10 results) is weak evidence. Look at the raw history: flipping, or consistently failing? If it fails every time, treat it as a regression and fix it instead of quarantining it. Check whether environment disagreement is driving it.

### A known flaky test is not flagged

It needs at least 3 results in the last 30 days to be listed, and 5 to get a score. The list is stored, so a QA engineer can press **Refresh** to update it. If your framework retries a test and reports only the final result, TestLookup never sees the failed attempts.

### Quarantine is not working

- **It is only proposed**: it starts when a QA lead approves it. A proposal expires after 7 days.
- **Earlier failures still count**: only results that arrive after the approval are left out.
- **It ended**: a check before the end date releases a test that has become stable.
- **"Quarantine is off for this project"**: [quarantine](/docs/concepts#q) proposals need the `flaky_auto_quarantine` feature flag. It is on by default; if an administrator turned it off, they turn it back on under **Admin → System → Feature flags**.

## Dashboards

### Trends are missing

Not enough history. Trends need runs over time.

### The Inbox is empty

The Inbox lists failures that are assigned to you and still waiting for review. Failures are assigned to suite owners first and then spread across the project's QA leads, often onto a synthetic default QA-lead account. QA leads of the project and administrators: switch **Scope** to **team**. Everyone else: your suites may have another owner, or the failures may be in another project; see [Your inbox and approvals](/docs/inbox#how-failures-get-assigned).

### A chart says "Waiting to retry"

Too many chart requests in a minute, usually many tabs or a script on the same account. The chart retries by itself; if it gives up, press **Retry**.

### A chart shows a dash or "Not measured"

There was nothing to measure for that point, for example a day with only skipped tests. It is not zero. See [Charts and visual analysis](/docs/charts).

### "View in 3D" shows the 2D chart with a note

The browser does not offer WebGL 2, or graphics acceleration is off. The 2D chart has the same points.

## AI features

### Ask AI is missing from the sidebar

Ask AI needs analysis in **Auto** or **LLM (AI Agent)** mode and the `ask_ai_chat` flag on. In **Rules** or **ML** mode it is hidden; an administrator changes the mode under **Admin → AI → AI configuration**. See [Ask AI](/docs/ask-ai#when-ask-ai-is-available).

### Ask AI says the project's AI budget for the month is used up

The project reached its LLM cost budget. An administrator can raise it under **Admin → AI → LLM cost budget**.

### Root cause refuses to run

Deep investigation needs the `QA_ENGINEER` role and **Deep Investigation** ticked under **Admin → AI → AI configuration**. It runs in every analysis mode, **Rules** included.

### An export or shared link is refused as pending review

Your administrator has made human review of run reports mandatory. A QA lead accepts the report under **Inbox → Approvals**, then try again. See [Review gate](/docs/administration#review-gate).

## Workflow pages that say they are off

"Quarantine is off for this project" is under [Quarantine is not working](#quarantine-is-not-working).

### Outbound webhook "Test" says no delivery was enqueued

Outbound webhooks need the `outbound_webhooks` flag on and [offline mode](/docs/concepts#o) off.

### "Release compliance pack feature is disabled"

Generating a [compliance pack](/docs/concepts#c) needs the `release_compliance_pack` flag (on for a new install; an upgraded install may still have it off). Existing packs can always be listed and downloaded.

### The page asks for a reason when I complete or skip a phase

Release phase enforcement (`release_phase_gate_enforcement`) is on: the phase's gate is not GO, or the phase is being skipped. The reason form, under the phase, quotes the gate; enter a reason of at least 3 characters to go ahead, or Cancel to leave the phase unchanged. The reason is recorded in the audit log and the activity feed. See [Releases and gates](/docs/releases#phases).

## Search

### Search does not find a failure I know exists

**Keyword** mode (the default, every kind of record) matches the words themselves, not their meaning. It looks in the test name, suite, error message and tags, not in stack traces: search for a short, distinctive part of the error message, the test name or the build number. To match by meaning, choose **Semantic** or **Hybrid**; they cover test results only, so the scope moves to **Tests**. When the semantic index cannot answer, a banner above the results says so (for example *Semantic index unavailable — showing keyword results.*) and the rows below are keyword matches. A filter such as `branch:main` that a kind cannot apply means that kind was not searched; the line under the query box says which. See [Search and discovery](/docs/search).

### Recently ingested data is not searchable

Keyword search reads the database, so a new result is found at once. Semantic and Hybrid read the semantic index, which takes in new test results every hour; a QA lead or an administrator can press **Re-index now** in **Searchable data** on the Search page to rebuild it for the selected project.

## Permission and access problems

### 403 on something you expect to see

Project membership, not just role: membership is the isolation boundary, so check that you are a member of that project. When you change something, the lower of your instance role and your project role decides. Job roles, such as release manager or developer, open what a viewer opens. With an API key, check its scopes too. See [How your access is worked out](/docs/roles#how-your-access-is-worked-out).

A `401` from the API is under [401 or "Invalid API key"](#401-or-invalid-api-key).

### A feature flag seems to do nothing

**Global** (`enabled_global`) is the master switch: a list of projects (`enabled_projects`) only narrows an enabled flag, so setting only the project list leaves it off everywhere. **Rollout %** (`rollout_percent`) must be above 0, and your project must be in the list if there is one. Then wait about 30 seconds. See [Feature flags](/docs/administration#feature-flags).

## Reports

### There is no decision report

**Quick-look decision** means nobody has run a deep investigation yet: choose **Run deep investigation**. If the run's **Analysis** tab says **No verified decision report is available**, the last report failed its own checks and was withheld. That is the intended behaviour; the message names the checks that failed. If an earlier report passed, the page shows that one and says so.

### A report looks stale

Reports record a moment. Re-running analysis creates a new one rather than updating the old.

## Related

- [Frequently asked questions](/docs/faq)
- [Step-by-step workflows](/docs/workflows)
- [Getting started](/docs/getting-started)
- [Administration](/docs/administration)
