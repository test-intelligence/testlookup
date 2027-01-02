# Getting results in

Everything TestLookup knows starts here. This page covers every route in, what happens to a report after it arrives, and how to tell whether it worked.

## The routes in

| Route | How | Best for |
|---|---|---|
| **Upload in the app** | **Runs → Upload report** | Trying TestLookup, or a one-off report |
| **File upload over the API** | `POST /api/v1/ingest/file` | Reports your framework already writes, from CI |
| **JSON batch** | `POST /api/v1/ingest` | Custom harnesses, scripts, quick tests |
| **Streaming / live** | a reporter SDK, or `POST /api/v1/stream/ingest` | Long suites you want to watch as they run |
| **CLI** | `testlookup upload file` | CI pipelines with a shell step |

File uploads and JSON batches accept either an `X-API-Key` header or a signed-in session. `POST /api/v1/stream/ingest` accepts only an API key bound to one project, such as a **Streaming API key**.

> **Who can send results.** Sending results needs the `QA_ENGINEER` role or above in that project, whatever the route; viewers and testers get `403`. An API key acts with its owner's role.

## Upload a report from the app

1. Open **Runs** and click **Upload report** (or go to `/runs?upload=1`).
2. Drop one or more report files, or click to browse: `.xml`, `.trx`, `.json` or `.zip`, up to **50 MB**. Several files are zipped together in the browser; a `.zip` must be uploaded on its own.
3. In **All Projects**, choose the **Project**. Otherwise the selected project is used.
4. Leave **Format** on **Auto-detect** unless detection gets it wrong.
5. Optionally open **Optional metadata** to set a **Build label**, **Release**, **Branch** and **Commit**. Without a build label, one is generated.
6. **Upload**. The upload form, which opens under the page header, shows the report being processed, then **View run** opens it.

If **Upload confirmation pending** appears, use **Check status** to follow that
upload. If a connection drops before a receipt arrives, keep the form open and
retry with the same files and settings. Changing the selection or settings
starts another attempt. Closing or reloading the form ends its local recovery
state, so check the original run before uploading the report again.

Ticking **Skip analysis** makes the upload faster: the run gets no analysis, no suite comparison report and no automatic Investigator run. Transition notifications are still sent. You can start the analysis later from the run's page.

The **Upload report** button is controlled by the `manual_upload` feature flag. It is **on** for a new install; an administrator can turn it off under **Admin → System → Feature flags**, for example to make CI the only way in. If the button is missing, that flag is off. If it is greyed out with "QA Engineer role required", your role is below `QA_ENGINEER`.

## API keys

Main source: [API keys](/docs/administration#api-keys), which defines the two kinds of key and says which one each client uses.

Scripts, CI jobs and SDKs authenticate with an API key in the `X-API-Key` header. A **personal key** (**Admin → Account → My API keys**) acts as you and suits the CLI and your own scripts. A **project key** (**Admin → Project → Streaming API keys**) is bound to one project and, unless it was made **Read only**, can only send results: by streaming, file upload or JSON batch. The reporters need a project key. `POST /api/v1/keys` creates either kind. A key is shown **once**; store it in your CI secret store straight away.

## Streaming while tests run

An uploaded report arrives after the suite finishes. A **reporter SDK** instead streams each test result as it completes, so the run appears on [Runs → Live](/docs/live) while it is still executing and its partial results are visible straight away. SDKs exist for Python (pytest), Java (TestNG and JUnit 5), JavaScript/TypeScript (Jest and Mocha) and Go; download them from **Connect a test runner** on the Live page. When the suite finishes, the SDK closes the session and the run is finalised like any other.

## Drop folder (external policy-capable object store)

The bundled S3 store has one root account and does **not** support direct CI uploads. Use the authenticated upload API or CLI there. With an external S3 / MinIO server, an operator can enable this path only after giving each project a separate write-only principal restricted to its own prefix, setting `DROP_FOLDER_PRINCIPAL_ISOLATION=true` on the workers, and enabling the `drop_folder_watcher` feature flag.

A CI job holding that project-scoped credential can hand results over without calling the API:

1. Write the results under `<project>/runs/<build>/` in the results bucket (`MINIO_BUCKET_NAME`, `test-telemetry` by default): Allure results as `allure/*-result.json`, TestNG reports as `testng/*.xml`. `<project>` is the project's id or its slug.
2. Write `<project>/runs/<build>/upload_complete.json` **last**. It is a small JSON object: `build_number` (defaults to `<build>`), and optionally `jenkins_job`, `branch`, `commit_hash`, `trigger_source`, `release_name`, `ocp_pod_name`, `ocp_namespace`. The project always comes from the folder, never from the file.

The run appears on **Runs** within about two minutes. A background sweep (the *drop-folder watcher*) lists each active project's `runs/` folder every minute and queues each new `upload_complete.json` for processing; no bucket notification or webhook is needed. Things to know:

- **Use a new build folder for every run.** A folder is picked up once; writing `upload_complete.json` again in the same folder does not process it again.
- **Earlier folders are not processed.** Folders that already had `upload_complete.json` when the watcher first ran are recorded and skipped.
- **A folder without `upload_complete.json` stops being checked after 24 hours.** Write it within a day of the first file.
- The watcher runs in the beat and worker processes. It refuses storage access unless `DROP_FOLDER_PRINCIPAL_ISOLATION=true`, and the `drop_folder_watcher` feature flag is off by default under **Admin → System → Feature flags**. The minimal `docker-compose.dev-lite.yml` stack has no beat process, so the drop folder does nothing there.
- An external MinIO can also notify `POST /webhooks/minio` for an immediate pick-up.

Anyone who can write to another prefix can file a run in that project, because the folder names the project. Never give CI the bundled `MINIO_ACCESS_KEY`; use the authenticated API there.

## Capturing HTTP exchanges

The Python pytest plugin (reporter 1.3.0 or later) can record the HTTP calls each test makes through `requests` or `httpx`: method, URL, status, duration, headers and bodies. It is **off by default**: turn it on per run with `pytest --testlookup-capture-http`, `TESTLOOKUP_CAPTURE_HTTP=1`, or `testlookup.capture_http=true` in `testlookup.properties`. The reporter's own calls to TestLookup are never recorded.

The Java SDK records RestAssured calls once you register its filter, `io.testlookup.restassured.TestLookupRestAssuredFilter`, with `RestAssured.filters(...)` or on one request. Registering it turns capture on; `TESTLOOKUP_CAPTURE_HTTP=0` turns it off again. Your project brings RestAssured 5.x; the SDK does not.

**Redacted before it is stored.** The reporter redacts first and the server redacts again before anything is written:

- header values such as `Authorization`, `Cookie`, `Set-Cookie`, `X-API-Key` and any header whose name ends in `token`, `secret`, `password`, `api-key`, `signature` or `credential`;
- query values such as `access_token`, `api_key`, `code`, `sig` and the password of a `user:password@host` URL;
- in bodies, the value of a JSON key named like a credential (`password`, `client_secret`, `apiKey` …), plus bearer tokens, e-mail addresses, provider tokens (`ghp_…`, `glpat-…`, `AKIA…`) and any run of 40 or more key-like characters.

Each removed value reads `[REDACTED]`. Review one captured run before enabling capture in CI: a secret in a shape these rules do not know would be kept.

**Caps.** 20 exchanges per test, 1,000 per run, bodies stored up to 16 KB after redaction (a cut body ends with a truncation note). Anything over a cap is counted, never an error, and a malformed exchange never costs the run its results.

**Where it shows.** Open a test from its run and pick the **HTTP exchanges** tab. A deep investigation with the `contract_validation` stage on compares each JSON response's fields with the project's earlier runs of the same endpoint and reports a missing field or a changed type with the build it drifted from. Exchanges follow the project's raw-events retention and are deleted with their run; a held run keeps them.

Over the API, send `http_exchanges` on each result of `POST /api/v1/ingest` (add `"run_ai": false` to skip the analysis), or post a live test's exchanges to `POST /api/v1/stream/http-exchanges`.

## Attaching a run to a release

A run joins a [release](/docs/releases) when it arrives with a release name: **Release** in the upload form, `release_name` on the API, `--release` on the CLI, or the SDK's release setting. A QA lead can also set or change it afterwards with **Set release** on the run's page.

## Supported formats

Format is detected from the **content**, not the filename. The parser dispatch lives in `worker/tasks.py`; the sniffing rules in `routers/ingest._detect_format`.

| Format | Detected by |
|---|---|
| **TestNG** | `<testng-results`, or a `configurationmethod` marker |
| **Robot Framework** | `<robot` root element |
| **NUnit 3** | `<test-run` root element |
| **Visual Studio TRX** | `<TestRun` plus the VisualStudio TeamTest namespace |
| **xUnit.net v2** | `<assemblies`, or `<assembly` with a `test-framework` attribute |
| **JUnit / Surefire** | `<testsuite` or `<testsuites` — also the default |
| **Playwright** | JSON with a top-level `config` containing `projects` |
| **pytest** (`--json-report`) | JSON with top-level `exitcode` **and** `root` |
| **Cypress** (Mochawesome) | JSON with top-level `stats` carrying `passes` / `failures` |
| **Cucumber** | JSON array of feature objects with `elements` |
| **Allure** | Allure result JSON (object or array) |
| **Archive** | A zip containing any of the above |

XML markers are checked before JSON, most-specific first. TRX in particular contains no `<testsuite` marker, so without its own rule it would fall through to the JUnit default and parse to **zero results** — the ordering is deliberate.

> **Note.** If your format is not listed, convert to JUnit XML (nearly every framework can emit it) or post a JSON batch directly.

## What happens after you send it

```mermaid
sequenceDiagram
  participant CI as CI / framework
  participant API as Ingest endpoint
  participant Q as Queue
  participant W as Worker
  participant DB as Run history
  participant AN as Analysis pipeline

  CI->>API: results + project_id + build_number
  API->>API: authenticate, validate, reject empty
  API->>Q: record the upload, store it, enqueue
  API-->>CI: 202 Accepted (task_id, run_id)
  Q->>W: dispatch
  W->>W: detect format, parse
  W->>W: normalise statuses, resolve suite, fingerprint
  W->>DB: create run, upsert test cases
  W->>DB: finalise run (totals, pass rate)
  W->>AN: trigger analysis
  AN->>DB: categories, scores, summaries
```

**In words:** the endpoint authenticates and validates, records the upload, puts it on the queue and returns **202 Accepted** with a `task_id` and a `run_id`: the work is queued, not done. If it cannot confirm that the queue took the upload, it answers `503` with the task ID instead. A worker picks it up, detects the format, parses it, normalises each result, resolves the suite name, computes a [fingerprint](/docs/concepts#f) per test, creates the run and upserts the test cases, then finalises the run totals. Finalisation triggers the [analysis pipeline](/docs/concepts#a), which writes categories, scores and summaries back.

> **Important.** `202` means *accepted*, not *stored*. A report that parses to zero results still returned 202. Always verify — see [Confirming it worked](#confirming-it-worked).

For a file, the initial `total_results` of `0` means parsing is pending. Read `result.total` on the completed receipt for the stored count. A JSON batch returns the submitted row count at acceptance.

Send JSON as UTF-8. A byte order mark is accepted. For XML, use UTF-8 or declare the file's encoding. The reader also recognises UTF-16 byte order marks.

## Key behaviours

### Project and run resolution

`project_id` and `build_number` name the run. What happens when the same build arrives twice depends on how it was sent:

- **JSON batch and SDK deliveries** (`POST /api/v1/ingest`, the SDK reporters) with the same CI identity join one run. The identity is the CI run URL when one is sent, and the build number and job when it is not; the CI provider and repository count in both cases. So a CI retry of the same job adds to its run, two jobs with different run URLs stay two runs even if they share a build number, and two batches with the same run URL join one run even if their build numbers differ.
- **File uploads** (the upload form, `POST /api/v1/ingest/file`, `testlookup upload`) always create a new run. A repeated build number gets a suffix (`main-1865-2`, `main-1865-3`) so both runs stay visible. The one exception is the same request repeated with the same `Idempotency-Key` header, which returns the first upload's run.
- A JSON batch or SDK delivery for a run that was **deleted** from the project is refused with `409`. Send it again under a new build number.

> **Tip.** Joining a run adds the new results to it; it does not replace the run's other fields. A value the first delivery did not send (a CI link, a pull request number) is filled in; one it did send is kept.

In GitHub Actions, sending the same workflow URL for `unit` and `e2e` joins their results. Send the two job URLs in `ci_run_url` for separate runs.

For the same account and project, an `Idempotency-Key` belongs to one request across both upload routes. A change to the file, batch or metadata requires a new key. Reusing the key for a different request returns HTTP 409.

### When the tests ran

Both routes take an optional `executed_at` (ISO-8601, for example `2026-11-20T08:15:00Z`): the time the tests ran. Send it when you upload results some time after the run, such as a backfill or a report sent the next morning. Without it, the time the results arrive is used. The same applies to times in the future or more than 365 days old. For an older time, the upload receipt includes `result.executed_at_warning` with the time used.

### Test fingerprints

Each test gets a **fingerprint** — a stable identity derived from its name and location — so the same test can be followed across runs and branches. History, flakiness and regression detection all depend on it. Rename a test and its history follows the old fingerprint.

Live runs and uploads use the same class and name for the fingerprint. Within a report, a repeated name in different suites or examples can identify separate tests. Send a complete report so the reader can tell them apart. A repeated result for the same test in a live session replaces the previous status.

### Suite-name resolution

Suite comes from the report where present. When it is absent, TestLookup infers it, and for some frameworks the suite is only declared at session level. This is the most common source of "the suite name looks wrong" — see [Troubleshooting](/docs/troubleshooting).

An execution's suite is what the reporter sent, and nothing changes it afterwards: moving a test to another suite in the catalogue (**Fix tagging** on Coverage, **Move** on a suite's page) files the test under that suite for Test Management, Suites and the coverage map, but its executions — past and future — keep the label they arrived with. To label future runs, set the suite in your reporter (the suite name in the report itself, or the SDK reporters' `TESTLOOKUP_SUITE` / `testlookup.suite` default for records that name none).

### Status normalisation

Framework-specific outcomes are mapped onto a common vocabulary — passed, failed, broken, skipped, unknown. **Broken** (an error rather than an assertion failure) is kept distinct from **failed**, because they mean different things when you are triaging.

### Empty and malformed input

A zero-byte upload is rejected with **400** rather than accepted. Earlier behaviour accepted it, auto-detected it as JUnit, and parsed it to zero results — success reported, nothing ingested. A parse error is recorded as a parse error rather than surfacing as an empty run.

## Confirming it worked

1. **Runs** should list your `build_number` within seconds.
2. Open it — per-test rows with statuses and durations.
3. Or via API:

```bash
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  "$TESTLOOKUP_URL/api/v1/runs?project_id=<uuid>&size=10"
```

Returns `{"items": [...], "total": N, "page": 1, "size": 10, "pages": N}`.

To follow one upload, read its receipt with the `task_id` from the `202`:

```bash
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  "$TESTLOOKUP_URL/api/v1/ingest/uploads/<task_id>"
```

`state` moves through `pending`, `parsing` and `ingesting` to `succeeded` or `failed`, and `error` says why a report failed. `testlookup upload file ... --wait` does the same.

> **Tip.** Listings default to the **last 30 days** and exclude runs belonging to deleted projects. Pass `days=0` for all time. If a run is missing, check the window and the project before assuming ingestion failed.

## CI integration

The pattern is the same everywhere: run tests, then post the report. With the CLI (this server serves it as a wheel: see [API, CLI, SDKs and MCP](/docs/integrations) for the install):

```bash
testlookup upload file reports/junit.xml --project "$TESTLOOKUP_PROJECT" --build "$CI_BUILD_NUMBER"
```

Or with `curl`:

```bash
# after your test step, regardless of its exit code
curl -sf -X POST "$TESTLOOKUP_URL/api/v1/ingest/file" \
  -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  -F "project_id=$TESTLOOKUP_PROJECT" \
  -F "build_number=$CI_BUILD_NUMBER" \
  -F "branch=$CI_BRANCH" \
  -F "file=@reports/junit.xml"
```

> **Important.** Run the upload step **even when tests fail** — that is exactly the run you want recorded. In most CI systems that means an `always()` / `if: always()` condition.

Store the API key in your CI secret store. See [API, CLI, SDKs and MCP](/docs/integrations).

The SDKs and the CLI also attach **CI context** (repository, pull-request number, a link back to the CI run) and, from the CLI and Python SDK, the **commit range** since the base branch, which powers pull-request comments and suspect-commit ranking. Pipeline recipes for those, and for failing a build only on real (non-quarantined) failures, are in the operator guide in the repository (`user-guide/getting-results-in.md` and `user-guide/flaky-tests.md`).

## Troubleshooting

Main source: [Troubleshooting](/docs/troubleshooting#ingestion), the index of symptoms. The ones met while sending results:

- [Upload answers 202, but no run appears](/docs/troubleshooting#upload-answers-202-but-no-run-appears)
- [Upload answers 400, 409, 413, 422 or 429](/docs/troubleshooting#upload-answers-400-409-413-422-or-429)
- [Upload answers 503](/docs/troubleshooting#upload-answers-503)
- [401 or "Invalid API key"](/docs/troubleshooting#401-or-invalid-api-key)
- [Wrong format detected](/docs/troubleshooting#wrong-format-detected)
- [Suite names look wrong](/docs/troubleshooting#suite-names-look-wrong)

## Related

- [Getting started](/docs/getting-started)
- [Concepts and terminology](/docs/concepts)
- [Troubleshooting](/docs/troubleshooting)
