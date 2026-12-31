# Getting started

The shortest path from an empty account to a run you can explore. About ten minutes. Every other page assumes you have done this once.

> **Before you start.** You need a TestLookup URL and an account. Your administrator provides both — this guide never contains credentials. If you are the administrator setting up a fresh deployment, see [Administration](/docs/administration).

## 1. Sign in

Open your TestLookup URL and sign in with the username and password you were given. On success you land on **Home**.

- **First sign-in with a temporary password.** An account an administrator created for you (or a self-registered one, where registration is enabled) must set its own password first: the **Set your password** page asks for a new password (at least 8 characters), then sends you back to sign in with it.
- **Two-factor authentication.** If your account uses it, a second step (**One more step**) asks for the code from your authenticator app, or **Use a recovery code instead**. If your organisation requires two-factor sign-in and you have not set it up, you are asked to **Set up two-factor authentication** before you can continue. You can turn it on yourself any time under **My profile**.
- **Single sign-on.** When your organisation uses SSO, the sign-in page shows **Sign in with SSO**. If SSO is required, password sign-in is only available to administrator accounts.
- **No account?** Ask an administrator to create one under **Users**. If your organisation has turned self-registration on, the sign-in page also shows **Register**; such an account starts as a Viewer in no project, so it sees no data until an administrator adds it to a project and sets its role.

After 10 failed attempts in a row (the default), an account is locked for 15 minutes. If sign-in fails, check with your administrator that the account is active — see [Troubleshooting](/docs/troubleshooting#permission-and-access-problems).

## The first-run checklist

**? → Getting started** (`/getting-started`) is a setup checklist for the selected project. Each step has a **Set Up** button that opens the page where you do it, and is ticked when the app sees it done, not when you click through:

| Step | Ticked when |
|---|---|
| **Create a Project** | As soon as the project exists |
| **Upload Test Results** | The project has at least one run |
| **Connect Jira** | The Jira integration is enabled |
| **Connect Telemetry** | Splunk, OpenShift or Slack is enabled |
| **Open a Run's Analysis** | You have opened a run's **Analysis** tab |

Steps you do not need can be skipped (**Skip this step**, undone with **Restore**); skipped steps count as done. The checklist stays available from the Help menu after it is complete.

The checklist belongs to one project, and the page says which: **Setup steps for** and the project's name.

- With **All Projects** selected and several projects, the page asks you to **Choose a project to see its setup steps** and lists your projects as buttons. Choosing one selects that project for the whole app. **Choose another project** brings the list back.
- With one project, the page shows that project's steps.
- With no project, the first step is **Create a project**: a button for a QA lead or an administrator, and for any other role a sentence saying that one of them has to create it.

Below the steps, **Upload from the CLI** gives the commands for a first upload from a terminal, each with a **Copy** button and one button for all of them: install the CLI from this server (or from a clone of the repository when the server was built without the CLI package, which the panel says), `testlookup init` with this server's address and the project's name, and `testlookup upload results.xml`. The commands hold no key. `testlookup init` asks for one: create it under **My API keys** (the panel links the page) and paste it at the prompt. **From a test runner**, in the same panel, links to **Connect a test runner** on **Live**; the reporters need a project key, which an administrator creates under **Admin → Project → Streaming API keys**.

A project with no runs at all also shows a **Welcome to TestLookup** guide on **Home**, with the same first steps and copy-paste upload commands. Dismissing it hides it for that project only.

A project that already has runs shows a **Where to start** card on **Home** the first time you sign in: three pages for your role, a link to **Getting started** and a link to the guide page for your role. Close it with **×**; it stays closed for your account.

## 2. Create or pick a project

A **project** is the isolation boundary. Runs, tests, failures, defects and search results belong to exactly one project, and users only see projects they are a member of.

- **Admin → Project → Projects → New Project** creates one (`QA_LEAD` or higher). Give it a name and a slug (the slug cannot be changed later); a Jira project key and an OpenShift namespace are optional. You become a member, and the project gets a default QA-lead account that unassigned failures fall back to.
- Already have projects? Pick one from the project selector in the header. Below `QA_LEAD`, ask a QA lead or administrator to create a project or add you to one.

### "All Projects" mode

The selector also offers **All Projects**, which aggregates across every project you can see. Two things to know:

- Some pages are **project-scoped** and stay empty in All Projects mode until you pick one. If a page looks blank, check the selector first — it is the most common cause.
- Aggregate numbers in All Projects mode span projects with different suites and cadences. They are useful for spotting outliers, less useful as a single "quality score".

> **Note.** A project that has been deleted is *soft-deleted* — its rows remain but it disappears from listings, and its runs stop appearing in run lists. If historical runs vanished, ask an administrator whether the project was deleted.

## 3. Send your first test run

There are three routes in. Pick one. Sending results needs the `QA_ENGINEER` role or higher.

### Option A — upload a file (fastest to try)

Open **Runs** and click **Upload report**, then drop a report your suite already produces (JUnit XML, TestNG, Allure, Cypress, Playwright, pytest, Robot, Cucumber, NUnit, TRX, xUnit, or a zipped archive, up to 50 MB). TestLookup detects the format from the content. The upload form opens under the page header; in **All Projects**, it asks which project the run belongs to. See [Getting results in](/docs/ingestion#upload-a-report-from-the-app).

Upload is on for a new install. If there is no **Upload report** button, an administrator has turned it off (the `manual_upload` feature flag); use option B or C, or ask them to turn it back on.

### Option B — POST a JSON batch (good for a first API test)

`POST /api/v1/ingest` accepts a batch directly. `project_id`, `build_number` and `results` are required; each result needs `test_name` and `status`.

```bash
curl -X POST "$TESTLOOKUP_URL/api/v1/ingest" \
  -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
    "project_id": "<your-project-uuid>",
    "build_number": "local-1",
    "framework": "junit",
    "results": [
      {"test_name": "checkout_completes", "status": "PASSED", "duration_ms": 120, "suite_name": "Checkout"},
      {"test_name": "checkout_declines_expired_card", "status": "FAILED", "duration_ms": 90,
       "suite_name": "Checkout", "error_message": "AssertionError: expected 402, got 500"}
    ]
  }'
```

A successful call returns **202 Accepted** — the work is queued, not finished. See step 4.

### Option C — upload a report file over the API

```bash
curl -X POST "$TESTLOOKUP_URL/api/v1/ingest/file" \
  -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  -F "project_id=<your-project-uuid>" \
  -F "build_number=local-1" \
  -F "file=@target/surefire-reports/TEST-CheckoutTest.xml"
```

### Getting an API key

For the upload above, create a personal key under **Admin → Account → My API keys** (any `QA_ENGINEER` or higher can; without **Admin** in your sidebar, open **My profile** from the account menu, then **My API keys**). The key is shown **once** — store it in your CI secret store immediately. Ingestion endpoints accept either an `X-API-Key` header or a normal signed-in session, so you can experiment from the browser before wiring CI. [API keys](/docs/administration#api-keys) says which key each client needs: the reporters need a project key.

> **Warning.** Never commit an API key, paste it into a ticket, or put it in a build log. Treat it like a password. See [Security and privacy](/docs/security).

## 4. Confirm it arrived

Ingestion is asynchronous — `202` means *accepted for processing*, not *stored*. Verify:

1. Open **Runs**. Your `build_number` should appear within a few seconds.
2. Open the run. You should see per-test rows with statuses and durations.
3. If you sent a failure, it should appear in the failure views for that project.

Via the API:

```bash
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  "$TESTLOOKUP_URL/api/v1/runs?project_id=<your-project-uuid>&size=10"
```

The response is a page object: `{"items": [...], "total": N, "page": 1, "size": 10, "pages": N}`.

> **Tip.** Run listings default to the **last 30 days**. If you back-fill older history and cannot see it, pass `days=0` for all time.

## 5. Look around

With one run in, the useful next stops are:

- **Runs → your run** — per-test outcomes, durations, error text.
- A failed test — its category and the evidence behind it. See [Investigating failures](/docs/failure-analysis).
- **Dashboards** — mostly empty after one run; they need history. See [Dashboards and metrics](/docs/dashboards).

> **Important.** Most of TestLookup's value is comparative — flakiness, trends and regression detection all need history. One run tells it very little. Flakiness scoring, for example, reports nothing at all below **5 observations** of a test.

## Common first-run problems

Main source: [Troubleshooting](/docs/troubleshooting#index-by-symptom), the index of symptoms. The ones most often met on a first run:

- [Upload answers 202, but no run appears](/docs/troubleshooting#upload-answers-202-but-no-run-appears)
- [The upload is rejected as empty (400)](/docs/troubleshooting#upload-answers-400-409-413-422-or-429)
- [A page is blank, with no error](/docs/troubleshooting#a-page-is-empty-check-these-first)
- [401 from the API](/docs/troubleshooting#401-or-invalid-api-key)
- [Suite names look wrong](/docs/troubleshooting#suite-names-look-wrong); how a suite name is chosen is in [Suite-name resolution](/docs/ingestion#suite-name-resolution)

## The minimal end-to-end loop

```mermaid
flowchart LR
  A[Sign in] --> B[Create or pick a project]
  B --> C[Send a run<br/>upload, API or CI]
  C --> D{Run visible<br/>in Runs?}
  D -->|no| E[Check format,<br/>window, project scope]
  E --> C
  D -->|yes| F[Open a failure]
  F --> G[Read category + evidence]
  G --> H[Confirm or correct it]
```

**In words:** sign in, choose a project, send a run, and check it appears under Runs. If it does not, the usual causes are an unsupported format, a time window that excludes it, or the wrong project selected. Once the run is visible, open a failure, read the category and the evidence attached to it, and confirm or correct the classification.

## Where to go next

- **Wire it into CI** — [Getting results in](/docs/ingestion)
- **Learn the vocabulary** — [Concepts and terminology](/docs/concepts)
- **Understand the outputs** — [How decisions are made](/docs/decisions)
- **Task recipes** — [Step-by-step workflows](/docs/workflows)
