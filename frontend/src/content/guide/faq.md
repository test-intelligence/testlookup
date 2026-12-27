# Frequently asked questions

Short answers to common questions. The first half covers features; the second half, from [Problems: sending results](#problems-sending-results) on, covers what to do when something goes wrong. Many answers link to the page with the full details.

Defaults are those of a new install, and your administrator may have changed them. **Admin** in the sidebar is visible to QA leads and administrators only, and some pages under it are for administrators alone.

## About TestLookup

### What does TestLookup do, and what does it not do?

It collects test results from your pipelines, groups and explains failures, finds flaky tests and gives each release a Go or No-Go. It does not run your automated tests, and it does not measure code coverage. Your CI system and test framework stay as they are. See [What TestLookup is](/docs/introduction).

### Do I need an AI model?

No. Built-in rules classify failures without one. Flaky scores, the release gate, dashboards and keyword search do not use a model either. Ask AI, written explanations and test case generation do need one. See [How decisions are made](/docs/decisions).

### Does my data leave our network?

Not to an AI provider or an integration, unless an administrator allows it. Offline mode (`AI_OFFLINE_MODE`) is on by default. It blocks hosted AI models, Jira, GitHub, GitLab, outbound webhooks, and Slack, Teams or email servers outside your network. An administrator can allow the deployment's own Slack, Teams or mail host.

Offline mode is a rule inside the application, not a firewall. Single sign-on, trace export and the database addresses do not follow it. See [What leaves the deployment](/docs/security#what-leaves-the-deployment).

### What does the Coverage page show?

Which tests and suites ran in the time window. It is not code coverage. See [Coverage means executed, not code](/docs/dashboards#coverage-means-executed-not-code).

## Sending results

### How do I upload a report from the browser?

Open **Runs → Upload report** and drop in an `.xml`, `.trx`, `.json` or `.zip` file of up to 50 MB. If you choose several files, they become one run. Leave **Format** on **Auto-detect** unless detection gets it wrong. You need the QA engineer role or higher. See [Upload a report from the app](/docs/ingestion#upload-a-report-from-the-app).

### Which report formats are supported?

JUnit, TestNG, Allure, Cypress, Playwright, pytest, Robot Framework, Cucumber, NUnit, TRX and xUnit, or a `.zip` of them. The format is detected from the file's content. To set it yourself, add `-F "format=nunit"` to the upload, or `--format nunit` in the CLI. See [Supported formats](/docs/ingestion#supported-formats).

### How do I send results from CI?

Upload the report in a step that runs even when tests fail:

```bash
curl -X POST "$TESTLOOKUP_URL/api/v1/ingest/file" \
  -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  -F "project_id=$TESTLOOKUP_PROJECT" \
  -F "build_number=$BUILD_NUMBER" \
  -F "file=@reports/junit.xml"
```

`project_id` is the project's ID, not its name. The answer is `202` with a `task_id`, which means the report is queued, not that it has been read. The CLI does the same job and can wait for the result. See [CI integration](/docs/ingestion#ci-integration).

### Which API key should my pipeline use?

- **A personal key** needs the QA engineer role. Open **My profile** from the account menu, then **My API keys**. Give it the scopes `project:read` and `project:write` to upload results and read the verdict.
- **A streaming key** is tied to one project, and only an administrator can create it, under **Admin → Project → Streaming API keys**. It can stream and upload results, but it cannot run `testlookup ci-verdict`.

A key is shown once, so store it as a secret in CI straight away. See [API keys](/docs/administration#api-keys).

### How do I watch tests while they run?

Add a reporter SDK to your test runner. **Runs → Live → Connect a test runner** shows how. A report file uploaded at the end never appears on the Live page. Use one or the other: if you stream results and upload the same report, you get two runs. See [Watching runs live](/docs/live).

### What happens if I send the same build twice?

- **A report file** always creates a new run, with a suffix on the label, such as `build-42-2`.
- **A JSON batch** is added to the existing run with the same CI run address or, if you do not send one, the same build number.
- **A repeated request with the same `Idempotency-Key`** returns the first upload and creates nothing new.

For a CI job that may be re-run, pass a stable `--idempotency-key` to the CLI. See [Project and run resolution](/docs/ingestion#project-and-run-resolution).

### How do I fail a build only on real failures?

Upload with `--wait`, then ask for the verdict:

```bash
RUN_ID=$(testlookup upload file results.xml --project "$PROJECT_ID" \
  --build "$BUILD_ID" --wait -o json | jq -r .run_id)
testlookup ci-verdict "$RUN_ID" --project "$PROJECT_ID"
```

| Exit code | Meaning |
|---|---|
| `0` | Nothing failed, or every failure is quarantined |
| `1` | At least one failure is not quarantined |
| `2` | No verdict could be worked out, so the step fails to be safe |

A test that is flagged as flaky but not quarantined still counts as a real failure.

## Runs, failures and defects

### Who does a failure get assigned to?

When a run finishes, each failed test goes to the first of these that exists: the suite's owner, an ownership or CODEOWNERS match, one of the project's QA leads, the project manager, an administrator. If someone reassigns a failure by hand, that choice is kept. See [How failures get assigned](/docs/inbox#how-failures-get-assigned).

### The AI category is wrong. How do I correct it?

Choose **Correct** next to the AI result, pick the right category, then **Record correction**. You need the QA engineer role. The next time the same test fails in that project, your correction is used. For a pattern that affects many tests, a QA lead can add **Classification hints** on the **Failures** page. See [Correcting a classification](/docs/failure-analysis#correcting-a-classification).

### How do I turn a failure into a defect?

On the run's **Analysis** tab, choose **File defect** on a group of failures, then **Promote to Defect**. A QA lead must approve it under **Inbox → Approvals** if it goes to Jira, is Critical or High, or if the AI's confidence is below the threshold. Without a Jira project key, the defect stays in TestLookup. See [Promoting to a defect](/docs/failure-analysis#promoting-to-a-defect).

## Flaky tests and quarantine

### How does TestLookup decide that a test is flaky?

It looks at how often the result changes, how often the test is retried, whether results differ between environments, and how much the duration varies. A test needs at least 5 results before it gets a score. The score describes behaviour: it cannot tell a flaky test from a product bug that comes and goes. See [Flaky tests](/docs/flaky).

### Does quarantine skip the test?

No. The test still runs and its results are still stored. Quarantine only stops its failures from blocking the release gate and `testlookup ci-verdict`. A QA lead must approve each one, and it lasts 14 days by default. See [Quarantine on the Flaky tests page](/docs/flaky#quarantine-on-the-flaky-tests-page).

## Releases and reports

### How is a release's Go or No-Go decided?

From the latest result of each test in the release, when a QA lead evaluates it:

- **No-Go**: a test's latest result is failed or broken and the test is not quarantined, or an open Critical or High defect affects the release.
- **Not evaluated**: there is too little evidence, for example fewer than 5 tests with a result.
- **Go**: none of the above.

The project's gate policy can also make pull request tests and test plan runs count. See [Evaluating the release gate](/docs/releases#evaluating-the-release-gate).

### Why does a run say Go when its release says No-Go?

They are two separate answers. A run's recommendation looks at one run and can be **Go**, **Conditional** or **No-Go**. A release's verdict covers all of its main runs and its open defects, and is never Conditional.

### Can someone override a No-Go?

For a run, yes: a QA lead opens **Release gate → Override decision**, picks the new decision and gives a reason. The run needs a deep investigation first, and a gate policy can forbid the override. A release's verdict cannot be overridden. Fix the cause, then choose **Re-evaluate**. See [Overrides](/docs/releases#overrides).

### How do I stop a deployment when a release is No-Go?

Add this step to the pipeline:

```bash
testlookup release gate "2026.11" --project "Checkout"
```

It exits `0` for Go, `1` for No-Go, `3` when the release has no verdict yet, and `2` when TestLookup could not be reached. Add `--evaluate` to record a fresh verdict first; that needs a QA lead's key or a project key.

### Can I share a report with someone who has no account?

Yes, if you are a QA lead or administrator. On the run's **Release gate** page, open **⋯ → Share report**, choose how long the link should work (1, 7, 14 or 30 days), then **Create link**. Copy it straight away, because it is shown only once. You can revoke it later from the same form. See [Sharing and retention](/docs/reports#sharing-and-retention).

## Test cases

### Can I run manual test cases and keep the results?

Yes. Open a plan under **Test cases → Plans**, choose **Runs**, then **Start a run**. You can record a result and a note for each step, and earlier runs keep their results. If **Runs** is missing, ask an administrator to turn on the `test_plan_runs` feature flag. See [Plans, strategy and duplicates](/docs/test-management#plans-strategy-and-duplicates).

### Can TestLookup write test cases from our documents?

Yes, if an administrator has turned on **Enable Knowledge RAG** and a language model is available. Generated cases are saved as drafts with links to the passages they came from, and a person decides which to accept. See [Generating from documents](/docs/test-management#generating-from-documents).

## AI and assistants

### Which engine produced an explanation?

The analysis panel says **Produced by**, followed by the engine and model. In **Auto** mode, TestLookup uses its own trained classifier once it has learned from at least 200 labelled failures, then a language model, then the built-in rules.

### What does the confidence number mean?

It is the engine's own estimate from 0 to 100, not a measured chance of being right. An answer below the threshold, 80 by default, is marked for a person to review. See [Failure classification](/docs/decisions#failure-classification).

### Can Claude or another AI assistant use TestLookup?

Yes, through the TestLookup MCP server. The assistant acts as you or as an API key, so it can never do more than that account can. Most tools only read. Most of those that change something wait until a person approves them in the browser. Setup steps for each assistant are in the operator guide in the repository (`user-guide/assistant-connectors.md`). See [MCP server](/docs/integrations#mcp-server).

### Will the Fixer change my code?

Not by itself. It is off by default. When it is turned on, the most it does is open a **draft** pull request with a change to test code that has passed repeated runs. It never merges. See [The Investigator and the Fixer](/docs/ai-agents#the-investigator-and-the-fixer).

## Installing and running

### What do I need to install it?

Docker with Compose v2 and about 8 GB of free memory; local AI models need more. On Windows, run the commands from Git Bash or WSL. To try it from a clone of the repository, run `make quickstart`. `GETTING_STARTED.md` in the repository lists every install option.

### How do I back up and upgrade?

`make backup` saves the databases and stored files to `backups/`. The archive is not encrypted, and it does not include `.env`. Keep a separate copy of `APP_SECRET_KEY`, because stored secrets cannot be read without it.

Always back up before an upgrade. The upgrade steps depend on how you installed TestLookup and are in the repository (`docs/operations/deploy-compose.md`).

### What is the difference between make stop and make clean?

`make stop` stops the services and keeps your data. `make clean CONFIRM=yes` **permanently deletes all of it**.

### How long is data kept?

For good, until an administrator turns on scheduled purging under **Admin → Project → Retention & purge**. The suggested periods are 90 days for raw events, 180 for artifacts and 365 for runs. **Preview purge** shows what would go without deleting anything. See [Retention and purge](/docs/administration#retention-and-purge).

### How do I delete a project?

**Archive** on the **Projects** page hides a project and turns off its API keys, but keeps the data. To remove the data, an administrator uses **Admin → Project → Project data → Danger zone**. That cannot be undone. See [Project data](/docs/administration#project-data).

## Problems: sending results

### I got a 202, but no run appears

`202` means the upload is queued. Ask what happened to it, using the `task_id` from the answer:

```bash
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  "$TESTLOOKUP_URL/api/v1/ingest/uploads/<task_id>"
```

- **`failed`**: `error` gives the reason. A report with no test cases in it fails with `empty_report` and creates no run.
- **`succeeded`**: the run exists. Check the project selector and the time window on **Runs**.
- **Any other state**: it is still being processed.

### I get a 401 or "Invalid API key"

- **Authentication required**: no key arrived. Send it in the `X-API-Key` header, not as `Authorization: Bearer`.
- **Invalid API key**: the key is wrong or was cut short.
- **API key is inactive** or **has expired**: create a new one.

If the CLI ignores `TESTLOOKUP_API_KEY`, a sign-in saved with `testlookup auth login` is being used instead. Set `TESTLOOKUP_PROFILE=env` to use the variable.

### I get a 403 when I upload

The message names the cause:

- **Requires at least QA_ENGINEER role**: you need that role both on the instance and in the project. A key has its owner's role.
- **You do not have access to this project**: ask a QA lead to add you.
- **This API key is restricted to a different project**: use a key for the right project.
- **This API key cannot submit test results**: its scopes only allow reading. Create one with `project:write` or `stream:write`.
- **Streaming requires a project-scoped API key**: a personal key cannot stream results. Ask an administrator for a streaming key.

### What do 400, 413, 422 and 429 mean?

| Code | Cause | What to do |
|---|---|---|
| `400` | The file is empty, or `project_id` or `format` is not valid | Check the path after `file=@` first |
| `413` | The file is over 50 MB | Split the report |
| `422` | A field is not valid | The answer names it. In a JSON batch, `status` must be `PASSED`, `FAILED`, `SKIPPED` or `BROKEN`, in capitals |
| `429` | Too many uploads in a minute for the project | Wait for the time in the `Retry-After` header |

### I get a 503. Should I upload again?

Look for an `X-Upload-Task-ID` header in the answer. If it is there, the upload was saved, so check that task instead of sending the file again. If it is not there, nothing was saved: wait a few seconds and retry. The CLI does this for you.

### Why does my run say Stopped?

TestLookup could not call it passed or failed. Either no test was executed, for example because all of them were skipped, or some results had a status it could not read. Check the statuses your reporter sends.

### Why did one build turn into many runs?

`testlookup upload dir` sends each file separately, and each one becomes its own run. To get a single run, zip the folder and upload the `.zip`, or select all the files together in the browser.

### Why are my suite names wrong?

The suite name comes from the report. Results without one go to **Default Suite**, followed by the project name. Set the name in your test framework or reporter: renaming a suite only in TestLookup does not change what the next report sends. See [Suite-name resolution](/docs/ingestion#suite-name-resolution).

### Why is the Live page empty?

Only streamed runs appear there. Check the address, key and project in your reporter's settings, and select a single project in the top bar. A session that sends nothing for 5 minutes is closed, and the results that arrived are kept. See [When a live run looks wrong](/docs/live#when-a-live-run-looks-wrong).

### Why does ci-verdict exit with 2 when nothing failed?

It could not read a complete result, so it does not report a pass. Usual causes:

- The run does not exist yet. Upload with `--wait`.
- The run is still in progress. Add `--timeout-seconds 120`.
- The run has no tests, or it says **Stopped**.
- The key lacks the `project:read` scope, or `--project` names another project.

## Problems: pages and numbers

### A page is empty. What should I check first?

1. **Project**: is the right one selected? Some pages work on one project only and ask you to pick it.
2. **Time window**: most pages start at 30 days. Choose a longer one.
3. **Filters**: clear them.

If your old runs are gone from every page, ask an administrator whether the project was archived. See [Troubleshooting](/docs/troubleshooting).

### Why do two pages show different numbers?

Usually because their time windows differ, so compare those first. After that, look at what is counted: **Runs** counts every execution, while **Coverage** counts each test once. "Flaky tests" also differs, because Home, Failures and the Flaky tests page each use their own rule. See [When two pages disagree](/docs/dashboards#when-two-pages-disagree).

### Why does a chart show a dash instead of zero?

There was nothing to measure, for example on a day when every test was skipped. It does not mean zero. **Waiting to retry** means too many charts were requested at once; they load again by themselves.

### Tests are failing, but my Inbox is empty

The Inbox lists failures that are assigned to you and still waiting for review. The suites may have another owner, or the failures may be in another project. QA leads and administrators can switch **Scope** to **team** to see everyone's.

### Search does not find a failure I know exists

**Keyword** search looks for your exact words in the test name, suite, error message and tags. It does not look in stack traces. Try a shorter, distinctive part of the error message. To search by meaning, choose **Semantic** or **Hybrid**; new results can take up to an hour to appear there. See [Search and discovery](/docs/search).

### I renamed a test and lost its history

A test is recognised by its class name and test name together. If either changes, TestLookup sees a new test, and the old history stays under the old name.

### Where did a page go?

Several pages were merged, and their old addresses still work. Quarantine and the flaky coach are now tabs of **Flaky tests**, reviews are under **Inbox → Approvals**, and run intelligence is the run's **Analysis** tab. See [Old links still work](/docs/navigation#old-links-still-work).

## Problems: flaky tests and releases

### A flaky test is not flagged

It needs at least 3 results in the last 30 days to be listed, and 5 to get a score. The list is stored, so a QA engineer can press **Refresh** to update it. If your framework retries a test and reports only the final result, TestLookup never sees the failed attempts.

### A test is flagged as flaky, but it is really broken

Look at its history. If it fails every time, treat it as a regression and fix it instead of quarantining it. A **low** confidence label means there are fewer than 10 results, so the evidence is weak.

### Quarantine is not working

- **It is only proposed**: it starts when a QA lead approves it. A proposal expires after 7 days.
- **Earlier failures still count**: only results that arrive after the approval are left out.
- **It ended**: a check before the end date releases a test that has become stable.
- **"Quarantine is off for this project"**: an administrator must turn on the `flaky_auto_quarantine` feature flag.

### The release says Not evaluated, or did not change after a new run

A release verdict is not updated when new runs arrive. A QA lead must choose **Evaluate gate** or **Re-evaluate**. If it still says **Not evaluated**, the page gives the reason: usually fewer than 5 tests with a result, a run with results that were rejected, or an open defect with no severity.

### There is no decision report for my run

**Quick-look decision** means nobody has run a deep investigation yet: choose **Run deep investigation**. If the page says that no verified report is available, the last attempt did not pass its checks, and the panel lists which ones failed.

### An export or shared link is refused as pending review

An administrator has made human review of AI reports mandatory. A QA lead accepts the report under **Inbox → Approvals**, then you can try again. See [Review gate](/docs/administration#review-gate).

## Problems: AI features

### Everything says "needs human review"

You are probably using rules only. Keyword rules score between 55 and 75, which is always below the default threshold of 80. Set up a language model for better answers. Lowering the threshold only hides the label.

### The explanations are generic

The built-in rules probably wrote them, because no model was available. Check **Produced by** on the analysis. Once the model works again, run the analysis again.

### Ask AI is missing from the sidebar

It appears only in **Auto** or **LLM (AI Agent)** mode, with the `ask_ai_chat` feature flag on. An administrator changes the mode under **Admin → AI → AI configuration**. See [When Ask AI is available](/docs/ask-ai#when-ask-ai-is-available).

### The model shows Unreachable or Model Missing

- **Unreachable**: the local model server did not answer. On a Docker Compose install from a clone, `make dev-llm` starts it.
- **Model Missing**: the server works, but it does not have the model named in the settings. Pull that exact name, including the part after the colon.
- **Blocked Offline**: a hosted provider is selected while offline mode is on.

### Generating test cases from documents was refused

- **Knowledge RAG feature is not enabled**: ask an administrator to turn it on.
- **No usable evidence was retrieved from the selected sources**: check that the document has finished syncing, or reword your request.
- **A provider is unavailable or timed out**: check that the model is running, then try again.

A refused request saves nothing.

### My AI assistant gets a 401 from the MCP server

API keys are not accepted there until an operator sets `TESTLOOKUP_MCP_API_KEY_AUTH=true` and restarts the MCP server. If that is already done, check that the key has not expired and has the `project:read` scope.

## Problems: sign-in and permissions

### I forgot my password

Choose **Forgot password?** on the sign-in page. The email arrives only if your deployment has a mail server set up. Otherwise ask an administrator, who can open **Users**, choose **Send password reset link**, and pass the link to you. It works for 60 minutes.

### My account is locked

After 10 failed attempts an account is locked for 15 minutes by default. During that time even the right password is refused. Wait, or reset the password, which also removes the lock. **Too many login attempts** is a shorter limit: wait a minute. See [MFA and lockout](/docs/administration#mfa-and-lockout).

### I lost my authenticator

On the sign-in page, choose **Use a recovery code instead**. Then open **My profile**, turn two-factor sign-in off, which needs your password and another recovery code, and turn it on again with your new authenticator. If you have no codes left, the person who runs your server can remove two-factor sign-in from your account. The steps are in the operator guide in the repository (`user-guide/administration.md`).

### Nobody can sign in, and the error is 503

This is a server problem, not a password problem. The message says which part failed:

- **MFA is enabled but its stored secret cannot be read**: `APP_SECRET_KEY` was changed. Put the old value in `APP_SECRET_KEY_PREVIOUS` and restart.
- **Revocation status cannot be verified**: the cache or the database cannot be reached, or is overloaded. Restore that service.

### I have the right role but still get a 403

Check that you are a member of that project. When you change something, the lower of your instance role and your project role decides. Job roles, such as release manager or developer, open what a viewer opens. With an API key, check its scopes too. See [How your access is worked out](/docs/roles#how-your-access-is-worked-out).

## Problems: integrations and settings

### Jira, Slack, GitHub or a webhook does nothing

Check these in order:

1. **Offline mode.** It is on by default and blocks all of them. Only the server's configuration turns it off: set `AI_OFFLINE_MODE=false` and restart the backend and the workers.
2. **The feature flag**, for webhooks (`outbound_webhooks`), GitHub (`github_checks`) and GitLab (`gitlab`).
3. **Admin → Integrations → Integration health.** It shows the last error. A webhook that fails 10 times in a row is paused; choose **Re-enable** once it is fixed.

### I got a second Jira ticket for the same failure

If the open defect already has a Jira issue, TestLookup adds a comment to that issue instead of creating another. You get a new ticket when the earlier defect was closed, when the failure is a different one, or when the first ticket was created by hand in Jira and never linked.

### I turned on a feature flag and nothing changed

**Global** must be on: a list of projects alone does not turn a flag on. **Rollout %** must be above 0, and your project must be in the list if there is one. Then wait about 30 seconds. See [Feature flags](/docs/administration#feature-flags).

## Problems: installation and upgrades

### How do I check that the server is healthy?

- `/health/ready` checks the main databases and answers `200` or `503`. Use it for monitoring.
- `/health/details` lists every service. It needs a sign-in or an API key, and it answers `200` even when something is down, so read the content.
- `/health/ingestion` shows how much work is waiting.

### Runs show totals, but suites and tests are empty

Wait a few seconds for a new run. If it stays like that, one of the background workers is not reading every ingestion queue. This is a server setting, not a problem with your upload, and the results fill in once it is fixed. The operator guide in the repository explains how (`user-guide/troubleshooting.md`).

### The app will not start because a name or port is in use

Another copy is probably running. Names and ports are fixed, so one machine runs one copy, even from a different folder. Run `make stop` in the other copy. TestLookup uses ports 3000 (app), 8000 (API), 8002 (MCP), 5433, 27017, 6379 and 9000.

### I upgraded, but I still see the old screens

Refresh the page with Ctrl+Shift+R (Cmd+Shift+R on a Mac), because the browser may have kept the old version. If that does not help, check that the frontend container is running the new image. The version in the Help menu is the server's, so it does not prove that the screens were updated.

### Restore refuses to run

`make restore` stops when the backup and the installed version do not match, or when the archive is damaged. If the backup is from a newer version, upgrade first. If it is from an older one, `FORCE=1` goes ahead, but **everything written since that backup is lost**.

### An offline install cannot pull images

MongoDB is not in the offline bundle, so copy that image to your own registry first. If the error mentions `docker.io`, the offline settings were not used: on Docker Compose, add `-f docker-compose.airgap.yml`. More cases are in the operator guide in the repository (`user-guide/air-gapped-install.md`).

## Still stuck?

Read [Troubleshooting](/docs/troubleshooting) for more symptoms, or [Step-by-step workflows](/docs/workflows) for how to do a task from start to finish. When you report a problem, include the build shown in the **?** menu and the exact error message. Leave out passwords and API keys.

## Related

- [Getting started](/docs/getting-started)
- [Troubleshooting](/docs/troubleshooting)
- [Settings and administration](/docs/administration)
- [API, CLI, SDKs and MCP](/docs/integrations)
