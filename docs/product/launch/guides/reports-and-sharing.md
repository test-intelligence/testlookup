# Report on testing and share the results

Sooner or later someone asks "how is testing going?" and wants the answer as a file, a link or an email. TestLookup is an open-source software test intelligence product, and this guide lists every report and export it has: what each one contains, its format, who can produce it, where the button is and what it needs. QA leads and release managers do most of this work, and any project member can produce the files. The guide also covers email, digests, Slack, Teams and webhooks, and says plainly what the product does not send.

![Four readers, what to send each and what it needs. Your team gets saved views and chart exports; a manager gets the Summary Report, the Trends PDF or an email; an auditor gets the compliance pack and the evidence bundle; someone with no account gets a share link to one run report that a QA lead creates for 1 to 30 days and can revoke.](../diagrams/reports-and-sharing.webp)

*Pick the output by who will read it. The right column is what has to be in place first.*

## What you need

| Output | Minimum role | Flag, model or service |
|---|---|---|
| Summary Report on screen, **Export PDF**, **Export Excel**, background exports | Any project member | None |
| **Analysis report (1d)** and **(7d)** (one HTML file) | QA Engineer | None |
| Run **Export PDF**, **Download evidence bundle**, **Export analysis history** | Any project member | None |
| Chart **Export** (PNG, SVG, CSV), **Export CSV** on Failures and Coverage, Trends **Export PDF**, Value **Export** | Any project member | None |
| **Generate comparison report** on Compare | QA Engineer (the `analysis.trigger` permission) | None. A model only adds wording |
| Accept or reject a run report in **Inbox**, **Approvals** | QA Lead | None |
| **Share report** (a link that works without sign-in) | QA Lead | None. Without an analysis the report has counts only |
| **Generate pack** (compliance pack) | QA Lead. Download and **Verify**: any member | Flag `release_compliance_pack` |
| **Email report…** on Trends, digests, **Project notification policy** | QA Lead | An SMTP server. `SMTP_ENABLED` is off by default |
| Mail server on **Email (SMTP) & channels**, shared Slack and Teams channels on **Integrations** | Administrator | None |
| Consolidated email report, own notification channels | Any member, on **My notifications** | An SMTP server, or a Slack or Teams webhook |
| Outbound webhooks | QA Lead | Flag `outbound_webhooks` and `AI_OFFLINE_MODE=false` |

- **No language model is needed.** All of them work with no model and `AI_OFFLINE_MODE=true`. Where a model is configured it writes the summary text. Without one the text is built from the stored results and says so.
- **Flags.** `release_compliance_pack` and `outbound_webhooks` are on for a new install. An install upgraded from an older version keeps its stored value, which is off unless an administrator changed it. See [feature flags](../../../operations/feature-flags.md).
- **Offline mode is on by default.** `AI_OFFLINE_MODE=true` does not affect files you download or share links. It limits where email, Slack and Teams messages may go and stops outbound webhooks completely. Section 7 has the rules.
- **One project.** The Summary Report, the Trends PDF and the Trends email need one project selected in the top bar. They do not work in **All Projects**.

If no results are arriving yet, start with [Getting started for developers and SDETs](../getting-started/developer-sdet.md). For the first hour of a lead, including a shorter version of the sharing step, see [Getting started for QA leads and release managers](../getting-started/qa-lead-release-manager.md).

## How it works

### Three kinds of output

1. **Files made on request.** PDF, Excel, CSV, PNG, SVG, JSON, HTML and ZIP. The server or your browser builds the file when you click. Nothing is scheduled.
2. **One link.** A share link opens the report of one run without sign-in. It is the only thing in the product that a person with no account can open.
3. **Messages.** Email, Slack and Teams notifications, digests and outbound webhooks. They are sent by the server and follow the offline-mode rules.

The Summary Report, Trends PDF, run PDF and evidence bundle exports, and every creation, revocation and opening of a share link, write an audit record with who, what and when. The timing and execution-time CSV files, the Value JSON and the HTML analysis report do not. An anonymous viewer is recorded as `anonymous_share`.

### Two layouts, two aggregation modes

- A **run report** has two layouts. **Executive** has the pass rate, the recommendation, the risk score with its seven dimensions, the summary, blocking issues, the comparison with the last good run, the failure categories and an action plan. **Engineering** adds the failure clusters and the top failure analyses. The **Export PDF** buttons in the web app always produce Executive. Engineering is offered in the share dialog, the CLI and the API, and it is the layout of the PDF inside the evidence bundle.
- The summary report (**Reports**) has two aggregation modes. **Latest run per suite** is the default and answers "where do things stand now". **All runs in window** answers "what happened in this period". They count different things. See "Reading the numbers" below.

### Draft and accepted run reports

A run report that the analysis pipeline wrote has a review state: `pending_review`, `accepted`, `rejected` or `superseded`. A QA lead sets it in **Inbox**, **Approvals**, **Run reports**.

- By default the state is recorded and nothing is blocked. `REVIEW_GATE_ENFORCED` is `false`. An export of a report nobody accepted goes out, and the audit log gets a line `ai_report.distribution_would_refuse`, so you can measure what enforcement would stop.
- A report that holds model output carries one line at the top of the PDF and the shared page: "AI-generated, not reviewed by a person. Verify before acting." or "AI-generated; reviewed and accepted by a person." A run whose analysis pipeline ran without a model has no such line. A run that was never analysed is treated as unreviewed and carries the first line, although no model wrote anything.
- An administrator can enforce the gate, with the environment variable or with a date on the Review gate page at `/settings/review-gate`. Then a run PDF, a share link, the analysis history export and the structured JSON export of an unaccepted report answer `409` with the code `report_pending_review`. Two exceptions put the watermark "DRAFT - AI-generated, not human-reviewed" on the file instead: a project that allows unreviewed distribution, and a QA lead who calls the PDF endpoint with `include_unreviewed=true`.
- With the gate enforced, a rejected or superseded report is always refused: neither exception applies to it. With the gate off it still goes out, like any other.
- The evidence bundle is outside the gate. Its PDF is built with no review check, no watermark and no AI line.

## 1. Export the Summary Report

Open **Reports** in the sidebar. The page is the **Summary** tab of Reports.

1. Pick the window: **24h**, **7d**, **14d**, **30d** or **90d**. The release picker in the top bar and a saved view narrow it further.
2. Pick the **Aggregation**: **All runs in window** or **Latest run per suite**.
3. Open **⋯** and choose **Export PDF** or **Export Excel**. A message confirms "Summary PDF downloaded". The file is named like `summary-api_gateway_service-30d-latest.pdf`.

![The Summary Report with the window and aggregation controls, the Total tests, Pass %, Fail % and Broken % tiles, the Results by suite chart, and the open menu with Export PDF, Export Excel, the two background exports and the two analysis reports](images/reports-and-sharing-summary-report.png)

*The Summary Report with its export menu open.*

What is on the page, top to bottom: five tiles (**Total tests**, **Pass %**, **Fail %**, **Broken %**, **Flaky**), the **Results by suite** chart, the **Per-suite breakdown** table (Total, Pass, Fail, Skip, Broken, Pass %, Step %, Last run), a collapsed **Trend**, **Top failing tests** (the ten tests that failed most), and **Background exports** once you have used one.

What the files contain:

| File | Contents |
|---|---|
| PDF | A header block (project, release, test suite, window with its UTC dates, aggregation, pass-rate basis, generation time), **Headline** figures, a status pie, **Pass rate by suite, worst first**, a **Top failing tests** bar chart, the per-suite table, the top failing tests table, and **Engineering: failure step breakdown** for tests that have step data |
| Excel | Four sheets: **Report context**, **Totals**, **Suites** and **Top failing tests**. The last three each have a chart built from their own cells |

The export always carries the same window, release, suite and aggregation as the screen.

**Background exports.** **Export PDF in background** and **Export Excel in background** hand the work to the worker and list the file under **Background exports** with **Download** when it is ready. A project with more than 200,000 tests in the window (`REPORT_EXPORT_SYNC_MAX_TESTS`) goes to the background by itself. A finished file is kept for 7 days. The list shows only your own background exports.

**Analysis report.** **Analysis report (1d)** and **(7d)** download one HTML file with no outside resources, named like `testlookup-report-<project-name>-<yyyymmdd>-weekly.html` (the 1d report has no `-weekly`). Its sections are: Executive summary, Runs, Failures for investigation, Top failing tests, Top failure clusters, Failure kinds, Flaky & quarantine, Slowest tests, Release gate, Agent investigations, Open defects and Failures by owning team. The menu shows these two items to every role, but the server needs QA Engineer, so a Viewer or Tester gets an error message.

## 2. Export one run

Open a run from **Runs** and open **⋯** at the top right.

![A run page with its menu open: Trigger pipeline, Deep investigation, Refresh analysis, Export PDF, Download evidence bundle, Export analysis history, Compare to previous run, Release gate and Ask AI about this run](images/reports-and-sharing-run-menu.png)

*The run menu. The three export items are available to every project member.*

| Menu item | File | Contents |
|---|---|---|
| **Export PDF** | `report-<run>-executive.pdf` | The run report in the Executive layout, titled "TestLookup — Release Report" |
| **Download evidence bundle** | `evidence-<run>.zip` | `intelligence-snapshot.json`, `release-decision.json`, `provenance.json`, one `clusters/<cluster-id>.json` for each of the first 20 failure clusters, and `intelligence-report.pdf` in the Engineering layout |
| **Export analysis history** | `run-<build>-ai-history.json` | Every stored version of the run's analysis (up to 100), the differences between consecutive versions, and the stored analysis versions of each test (up to 1,000 rows), each with the engine that produced it and its review state |

**Analyse the run first.** These files are built from the stored analysis of the run. For a run that was uploaded and never analysed, the PDF has the counts, the failure categories, the comparison with the last good run and the lines "No executive summary available." and "AI-generated, not reviewed by a person. Verify before acting.", and `release-decision.json` is empty. To fill them, a QA engineer chooses **Deep investigation** in the same menu, if the item is offered, and waits for it to finish. An analysed run gives a fuller PDF: the recommendation and risk score, the blocking issues, the seven risk dimensions with their weights, and an action plan.

The evidence bundle is a plain ZIP. It has no manifest and no signature. For signed evidence use the compliance pack in section 5.

The **Evidence** tab of the run shows the same material on screen: the decision report with its facts, inferences and proposed actions, and the **Run Report** of the newest pipeline. This is the report a QA lead accepts or rejects:

1. Open **Inbox**, then **Approvals**. The **Run reports** group lists reports in the state **Awaiting review**.
2. Use **Open report** to read it, then **Accept** or **Reject**. The **State** filter shows Pending, Accepted, Rejected, Superseded or All.

A QA engineer sees the queue without the **Accept** and **Reject** buttons. The API answers `403` "This needs the QA Lead role or higher. Ask an administrator to change your role."

## 3. Export a chart, a table or a comparison

**Any chart.** Every chart frame has an **Export** button with **PNG image**, **SVG image** and **CSV data**, and a **Light background** switch for images that go into a document. The CSV holds the raw values behind the chart, with two comment lines for the chart title and the scope. **View as table** shows the same data on the page.

**Page-level exports.**

| Page | Where | Format |
|---|---|---|
| **Trends** | **⋯**, **Export PDF** | PDF: header block, key figures (pass rate, days with runs, executions, suites, last run), trend confidence, **Pass rate per day**, **Executions per day**, a daily table and a table of up to 50 suites |
| **Trends**, **Execution time** tab | **Export CSV** | CSV of the per-suite timing table |
| **Failures** | **⋯**, **Export CSV** | CSV, built in your browser from the table on screen |
| **Coverage** | **⋯**, **Export CSV** | CSV, built in your browser. Coverage here means which tests ran, not code coverage |
| Run, **Timing** tab | **Export CSV** | CSV of the run's timing |
| **Reports**, **Value** tab | **Export** | JSON only |
| **Activity log** and **Audit dashboard** (Admin) | **Export CSV** | CSV. The Activity log is in the Admin area, which QA leads see. The Audit dashboard export needs Administrator |

**Comparison report.** On **Runs**, **Compare**, pick two runs. The page classifies every difference between them. **Generate comparison report** adds a short written report with a risk level and a confidence figure. Without a model it is marked "deterministic fallback". The report is stored for that pair of runs and shown on the page. It has no file export of its own.

## 4. Share a run report with someone who has no account

The share link is on the **Run gate** page, and only there.

1. Open **Run gate** for the run. From a run page, use **⋯**, **Release gate**.
2. Open **⋯** and choose **Share report**. A form opens under the page header. The menu shows this item to every role, but **Create link** needs QA Lead and shows the server's refusal otherwise. The same menu has **Export PDF**, which downloads the Executive layout.
3. Choose the **Layout**: **Executive** or **Engineering**.
4. Choose **Link expires after**: **1 day**, **7 days**, **14 days** or **30 days**.
5. Press **Create link**, then **Copy**. Check that the link starts with an address the viewer can reach. The link is shown once. TestLookup stores only a hash of its token, so it cannot show the link again. If you lose it, revoke it and create another.

![The Share report form on the Run gate page with the Executive layout selected, an expiry of 7 days, the Create link button, and one active link created by qa_lead that expires in 7 days, has 3 views and has a Revoke button](images/reports-and-sharing-share-dialog.png)

*The share form after one link was created. The list shows who made each link, when it expires and how often it was opened.*

**Active links** lists every link of the run, with **Revoke** on those you may revoke: your own, and anyone's if you are a QA lead of the project.

**What the viewer sees.** The link opens one page on your instance's address: the build and branch, a line with who shared it and when it expires, the pass rate and counts, the recommendation with the risk score, the summary, blocking issues, risk dimensions, failure categories and the comparison with the last good run. The page has no navigation, no scripts and no links into the product. The same address with `/pdf` added downloads the report as a PDF. The viewer cannot reach any other run, page or project.

![The page an anonymous viewer sees: TestLookup Release Report for build rs-gateway-201, a line naming who shared it and when it expires, a pass rate of 77.8%, 18 tests, a No Go recommendation with risk score 47, the summary, two blocking issues and the start of the risk dimensions table](images/reports-and-sharing-shared-page.png)

*The shared page, opened without signing in.*

**When a link does not open.**

| The viewer gets | Reason |
|---|---|
| `403` "This share link has expired", "has been revoked" or "Invalid share link" | Expiry passed, someone pressed **Revoke**, or the address was mistyped |
| `403` "This share link is no longer valid" | The person who created it was deactivated or lost access to the project, or the project was archived |
| `404` | The report could not be built for the run. This is rare: a run that was never analysed still opens, with the counts, the failure categories, the comparison with the last good run and "No executive summary available." The API answer to creating such a link warns about a `404`, but the page opens |
| `409` "Report awaiting review" | The review gate is enforced and nobody accepted the report |
| A browser error | The link starts with your instance's public address. Set `PUBLIC_BASE_URL` so it is an address the viewer can reach, and make sure `/api/` on that address reaches the API |

## 5. Hand evidence to an auditor

A compliance pack is a ZIP of the evidence behind the decision on one release, with a checksum for every file and a signature.

1. Open **Releases**, open the release, and find the **Compliance Pack** panel.
2. Optionally type a note, then press **Generate pack**. A message confirms the size.
3. On the new row use **ZIP** to download it, **Public key** to download the signing key as a PEM file, and **Verify** to have the server check the stored pack.

![The Compliance Pack panel with the Generate pack button and one pack row: 17.9 KB, 13 files, a Signed chip with the key id, the SHA-256 of the manifest, the note, the buttons Verify, Public key, ZIP and Hold, and the result "Verified, 12 files match the manifest"](images/reports-and-sharing-compliance-pack.png)

*A generated pack after pressing Verify.*

The release needs at least one linked run, and either a run with a stored decision (after a deep investigation) or an evaluated release gate. Otherwise the server answers `409` with "Release has no linked test run" or "Release has no gate decision on record". With the flag off it answers `503`.

A pack holds 14 entries. The row in the panel shows 13 files: the 12 evidence files and the manifest. `signature.json` is the fourteenth entry.

| File | Contents |
|---|---|
| `README.md` | What the pack is and what each file is for |
| `release.json`, `run.json` | The release and the one run the pack covers: the newest linked run that has a stored decision or, when none has one, the newest linked run |
| `decision.json` | The run's decision with its override history |
| `release_gate_decision.json` | The release gate verdict and its history. This is the only place past release verdicts are exported |
| `policy_snapshot.json` | The gate policy in force, or the built-in defaults |
| `decision_trail.json`, `clusters.json`, `defects.json` | How the analysis reached the decision, the failure clusters, and linked defects |
| `audit_events.json`, `agent_activity.json`, `ai_history.json` | The newest 200 audit events of the project and 200 settings changes for the release, the newest 200 agent activity rows, and the newest 20 analysis versions of each kind for the run |
| `manifest.json` | The SHA-256 of each of the 12 files above |
| `signature.json` | An Ed25519 signature over the manifest's SHA-256, the pack id and the key id |

**Verify it away from the server.** The auditor needs the ZIP, the public key and the manifest hash shown on the row:

```bash
testlookup compliance-pack verify pack.zip \
  --public-key key.pem \
  --manifest-sha256 <sha256-from-the-pack-row>
```

```text
OK: signature valid (key k-63648987edbd6412), 12/12 files match
```

Exit code `0` means every file matches and, when you pass `--public-key`, the signature is valid. Without `--public-key` the signature is not checked and the output says so. `1` means a file, the manifest hash or the signature does not match. `2` means the ZIP or the key could not be read. A pack is kept for 2,557 days (about seven years) by default. A QA lead can place a **Legal hold**, which blocks retiring or deleting the pack. Only an administrator can retire or delete a pack or rotate the signing key.

What a pack is not: it records what was decided and on what evidence. It does not make a release compliant with any standard, and TestLookup holds no certification. The private key is stored encrypted in the same database as the data, so the signature does not protect against someone who controls both the database and the application secret. See [compliance packs](../../../../user-guide/compliance.md).

## 6. Send reports by email and on a schedule

Email is off until an administrator configures a mail server on **Admin → Integrations → Email (SMTP) & channels**: **Enable SMTP email delivery**, host, port, from address, and STARTTLS or implicit TLS. Plain SMTP is not supported. A QA lead can read the page and use **Send test email** but cannot save it. Until a server is set, every email feature below answers `Email is not configured — Admin → Integrations → Email (SMTP) & channels.`

**Email report… (Trends).** Open **Trends**, **⋯**, **Email report…** (QA Lead). Tick project members and add up to 5 other addresses, 10 recipients at most, then press **Send**. The mail is an HTML summary of the Trends page for its window, releases and suites. It is not a PDF and has no attachment. Each recipient gets a separate message that contains only the sections their role may see. An address that does not belong to a project member gets a short notice without the data. The activity log records the number of recipients, not the addresses.

**Consolidated email report.** On **My notifications**, any member can send themselves one email that covers 2 to 10 of their projects over 1 to 90 days. It goes only to your own account address.

**Digests.** Open **Admin → Integrations → Digests & views**. The page is in the Admin area, which QA leads and administrators see. The API behind it, `/api/v1/digests/subscriptions`, accepts any signed-in member. A digest subscription belongs to the person who creates it and is delivered to that person, so you cannot subscribe someone else.

| Field | Choices |
|---|---|
| **Schedule** | **Weekly**, **Daily**, **Per Run**, **Per Release**, **Per Suite**. **Weekly Retro** appears only with the `weekly_retro_digest` flag, which is off by default |
| **Channel** | **Email** (your account address), **Slack** or **Teams** (your own webhook from **My notifications**, else the instance's shared channel) |
| **Trigger** (per-run schedules) | **All Runs**, **Failed Only** (skips a run with no failed test), **Degraded Only** (skips a run at 90% pass rate or more) |
| **Saved view (optional)** | Narrows the digest to the filters of one of your saved views |
| **Attach analysis report** | Adds the HTML analysis report of section 1. Email only, daily or weekly only, and the subscription must name a project |

Daily and weekly digests are dispatched once a day at 07:00 UTC. There is no setting for the hour or the time zone. The first one arrives a day or a week after you subscribe. Per-run, per-release and per-suite digests are sent by email after a matching run is analysed, and a per-release digest carries the release's recorded gate verdict. The **Preview Digest** tab shows what a daily or weekly digest would contain: regressions, flaky tests, action items and top blockers.

There is no scheduled PDF or Excel delivery. The only attachment a scheduled message can carry is the HTML analysis report.

## 7. Notify people in Slack, Teams or another system

These carry notifications about events. They do not carry report files.

| Channel | Where it is set | Who |
|---|---|---|
| Your own email, Slack or Teams webhook, and which events you get | **My notifications** | Any member |
| The instance's shared Slack and Teams channels | **Admin → Integrations → Integrations** | Administrator. A QA lead can read the page |
| A team's own channel for its tests | **Admin → Project → Team channels**. Teams come from ownership rules | QA Lead |
| Which notifications a project sends | **Admin → Integrations → Email (SMTP) & channels → Project notification policy** | QA Lead |
| Outbound webhooks to any HTTP endpoint | **Admin → Integrations → Outbound webhooks** | QA Lead |

- **Project policy defaults.** State changes are on: test newly failing, recovered, newly flaky, quarantined, quarantine ended, quarantine past its SLA, ready to end quarantine. **Notify on every run** (run failed, run passed, high failure rate) is off.
- **Run report email.** A run notification by email carries the counts, up to 15 suites, up to 25 failing tests with their error text, whether each failure is new, the analysis summary and the release impact. A project can remove sections for a role, and you can remove sections from your own mail under **My email report sections**.
- **Outbound webhooks** post run, defect, release, quarantine and AI budget events, and test management events: a test case approved, changed or imported, a test plan completed, a test plan run closed, a baseline created. A subscription with a signing secret adds an `X-TestLookup-Signature` header with an HMAC-SHA256 of the body. A subscription is paused after repeated failed deliveries.

**What offline mode allows.** With `AI_OFFLINE_MODE=true`, the default:

| Destination | Rule |
|---|---|
| Mail server on your own network (loopback or a private address) | Allowed. If `OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS` is set, every recipient must be in one of those domains |
| Mail server outside your network | Refused unless its host is in `OFFLINE_NOTIFICATION_ALLOWED_HOSTS` and the recipient domains are listed in `OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS` |
| The instance's shared Slack or Teams webhook | Allowed on your own network, or when its host is in `OFFLINE_NOTIFICATION_ALLOWED_HOSTS` |
| A webhook a user or a team entered | Allowed only for a private address whose exact origin is in `WEBHOOK_PRIVATE_ALLOWED_ORIGINS`. A hosted Slack or Teams address is refused |
| Outbound webhooks | Nothing is delivered |

A refused delivery is stored as failed with the reason. It is not dropped silently. The host lists take names such as `smtp.example.com` or `.example.com` for subdomains. See [configuration](../../../operations/configuration.md) and [integrations](../../../operations/integrations.md).

## 8. Keep a view for next time

A saved view stores the filters of a page under a name, so the same report can be opened again or used for a digest.

1. On **Home**, **Trends**, **Coverage**, **Defects**, **Failures**, **Reports** or **Explorer**, set the window, suite and other filters.
2. Open **Views**, type a name and save.
3. In the list, mark a view as the default for that page, or share it with everyone in the project. Only the owner can edit or delete a view.

A shared view and a URL with filters work only for people who can sign in and are members of the project. They are not share links.

## Reading the numbers

The Summary Report, on screen and in its exports:

| Figure | What it counts | Over what |
|---|---|---|
| **Total tests**, **All runs in window** | Each distinct test once. The tile reads "per unique test" | Every run in the window |
| **Total tests**, **Latest run per suite** | The test counts of the latest run for each suite label, added up. The tile reads "per test execution". A run without a single suite label counts on its own, so this figure can be larger than the sum of the table below it | The latest run per suite label in the window |
| **Pass %**, **Fail %**, **Broken %** | Passed, failed or broken divided by **Total tests**. Skipped tests are in the divisor | As above |
| **weighted** (inside the Pass % tile) | Passed divided by passed + failed + broken: the same formula as the pass rate elsewhere, with skipped tests left out. In **All runs in window** it still counts each test once, so it can differ from Home | As above |
| **Flaky** | Tests with at least 5 results among their last 10, between 10% and 90% failed, and at least 2 changes between pass and fail. The same rule as the Home tile | Each test's last 10 results. It does not follow the window or the release filter |
| **Runs in window** | Runs counted for the headline: all of them, or one per suite label in latest mode | The window |
| **Per-suite breakdown** | One row per suite. **Step %** is the share of recorded test steps that passed, "—" when the suite has no step data | The window, by mode. Step % comes from the suite's latest run only |
| **Top failing tests**, **Failures** | Failed and broken results of the test | The window |

The two modes can be far apart. On one project with 68 runs in 30 days, **Latest run per suite** read 1,311 total tests at 90.2% and **All runs in window** read 104 at 72.1%, at the same moment. Both are right for what they count. Put the aggregation next to the number when you quote one. The exports print it in their header block.

The Trends PDF counts executions: its pass rate is per test execution, and its suite table counts broken tests as failed. For every other figure on Home, Trends and Failures see the quality metrics guide, [quality-metrics.md](quality-metrics.md).

## Automate it

Send your API key in the `X-API-Key` header, or a bearer token. Keep the key in an environment variable. Placeholders are in angle brackets.

```bash
curl -sS -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  -o summary.pdf \
  "https://testlookup.example.com/api/v1/reports/summary/pdf?project_id=<project-id>&days=30&mode=latest"
```

| Job | Endpoint |
|---|---|
| Summary Report as JSON, PDF, Excel | `GET /api/v1/reports/summary`, `/summary/pdf`, `/summary/xlsx` with `project_id`, `days` (1 to 365, default 7), `mode=window\|latest` (default `window`), `release_id`, `suite_name` |
| Background export | `POST /api/v1/reports/summary/exports?format=pdf\|xlsx&background=true`, then `GET /api/v1/reports/summary/exports/<id>` and `/download` |
| Analysis report (HTML) | `GET /api/v1/projects/<project-id>/reports/analysis?window=1d\|7d` |
| Trends PDF | `GET /api/v1/reports/trends/pdf?project_id=<id>&days=<1-90>` |
| Run PDF | `GET /api/v1/reports/runs/<run-id>/pdf?layout=executive\|engineering` |
| Evidence bundle | `GET /api/v1/reports/runs/<run-id>/evidence-bundle` |
| Analysis history | `GET /api/v1/runs/<run-id>/ai-history/export` |
| Run report as structured JSON | `GET /api/v1/runs/<run-id>/export?mode=executive\|developer\|manager`. No button in the web app uses it |
| Share link | `POST /api/v1/reports/runs/<run-id>/share` with `{"layout": "executive", "expiry_days": 7}` (1 to 30), `GET /api/v1/reports/runs/<run-id>/share-links`, `DELETE /api/v1/reports/share-links/<link-id>` |
| Shared report, no credentials | `GET /api/v1/shared/reports/<token>` and `/pdf` |
| Reviews | `GET /api/v1/projects/<project-id>/reviews`, `POST /api/v1/reviews/<id>/accept`, `/reject` |
| Compliance pack | `POST /api/v1/releases/<release-id>/compliance-pack`, `GET /api/v1/compliance-packs/<pack-id>/download`, `POST /api/v1/compliance-packs/<pack-id>/verify` |
| Email | `POST /api/v1/reports/email-trends`, `GET /api/v1/reports/email-trends/availability`, `POST /api/v1/reports/email-consolidated` |
| Timing CSV, Value JSON | `GET /api/v1/runs/<run-id>/timing.csv`, `GET /api/v1/value-metrics/export` |

Note that the API defaults to `mode=window` while the page defaults to **Latest run per suite**. Name the mode in scripts.

Accepting or rejecting a report needs a signed-in session (a bearer token from a login). An API key gets `403` with the code `interactive_login_required`, whatever its owner's role. The same holds for `testlookup reviews accept` and `reject`: use a profile made with `testlookup auth login`. The reject reason is one of `wrong_category`, `unsupported_claim`, `missing_evidence`, `contradiction`, `stale_data` or `other`.

**CLI.** The CLI is installed from your instance or from a clone, not from a package registry. See the [CLI, SDK and MCP guide](../../../../user-guide/cli-sdk-mcp.md).

```bash
testlookup reports pdf <run-id> --layout engineering --out-file report.pdf
testlookup reports share <run-id> --expires 7 --layout executive
testlookup reviews list <project-id>      # the open queue; add --state all for every state
testlookup reviews accept <review-id>
testlookup reviews reject <review-id> --reason <code>
testlookup compliance-pack list "<release>" --project "<project>"
testlookup compliance-pack generate "<release>" --project "<project>" --notes "sign-off"
testlookup compliance-pack download "<release>" --project "<project>" --out-file pack.zip
```

The CLI has no command for the Summary Report, the Trends PDF or the evidence bundle. Use `curl` with the endpoints above.

**MCP.** An assistant connected to the TestLookup MCP server can use `create_share_link`, `list_compliance_packs`, `generate_compliance_pack`, `verify_compliance_pack` and `check_run_release_readiness`. Creating a share link and generating a pack are writes: the assistant gets a hand-off, and nothing happens until you approve it in the browser. No MCP tool downloads a PDF or the Summary Report.

## Good to know

- **Share links exist for one run's report only.** There is no share link for a release, the Summary Report, Trends, a dashboard or a chart.
- **Nothing is delivered as PDF or Excel on a schedule.** Scheduled delivery is the digest, at 07:00 UTC, with an optional HTML attachment.
- **Digests are set up in the Admin area only.** A subscription belongs to one person, but the form is on **Digests & views**, and the Admin area is shown to QA leads and administrators.
- **The web app exports the Executive layout.** For an Engineering PDF use the CLI or the API, create a share link with that layout, or take the PDF inside the evidence bundle.
- **Human approval of a run report is not required by default.** The review is recorded. It blocks exports only after an administrator enforces the review gate.
- **A share link depends on its creator.** It stops when that account is deactivated or removed from the project, and it never outlives 30 days.
- **The header counts of a run PDF and of the shared page show passed, failed and skipped.** Broken tests are in the total and in the pass rate but have no column of their own there.
- **There is no PowerPoint or Word export, and Value metrics exports JSON only.**
- **Slack, Teams, email to outside servers and outbound webhooks are limited or off while `AI_OFFLINE_MODE=true`.** Downloads and share links are not affected.
- **Retention.** A background export is kept 7 days, a compliance pack about seven years, and a share link at most 30 days.

## Related

- [Getting started for QA leads and release managers](../getting-started/qa-lead-release-manager.md): the release decision that these reports describe.
- [Track a release and decide Go or No-Go](release-go-no-go.md), [quality metrics](quality-metrics.md), [failure analysis](failure-analysis.md) and [flaky tests](flaky-tests.md): the other use-case guides.
- [Dashboards](../../../../user-guide/dashboards.md) and [working with runs](../../../../user-guide/working-with-runs.md): the pages the exports come from.
- [Compliance packs](../../../../user-guide/compliance.md): contents, verification and limits in full.
- [Release gates](../../../../user-guide/release-gates.md): the recommendation shown in a run report.
- [Integrations](../../../operations/integrations.md) and [configuration](../../../operations/configuration.md): SMTP, Slack, Teams, webhooks and the offline-mode variables.
- [Feature flags](../../../operations/feature-flags.md): defaults for new and upgraded installs.
- The in-app guide at `/docs/reports` on your instance.
