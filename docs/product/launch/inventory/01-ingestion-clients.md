# Feature inventory 01: getting results in, and the clients

Scope: report ingestion (formats, REST, upload receipts, UI upload, drop folder), live streaming and reporter SDKs, the `testlookup` CLI, CI integration, REST API basics, the MCP server, and first-run install paths.

Verified against the code of `main` at commit `efda6699e` on 30 December 2026 (`VERSION` = 0.1.1, plus the Unreleased CHANGELOG section); every section was re-checked. Paths are repo-relative. "Guide" means a narrative doc; every claim below was checked in source unless it is marked **not verified**.

Component versions in the tree today:

| Component | Version | Evidence |
|---|---|---|
| Product | 0.1.1 | `VERSION` |
| CLI (`testlookup-cli`) | 0.4.0, Python >= 3.11 | `cli/pyproject.toml:7,11` |
| Python reporter (`testlookup-reporter`) | 1.3.0, Python >= 3.9 | `client/pyproject.toml:7,10`, `client/testlookup_reporter.py:81` |
| JS/TS reporter (`testlookup-reporter`) | 1.0.0 | `client/js/package.json` |
| Java reporter (`io.testlookup:testlookup-reporter`) | 1.0.0, Java 11 | `client/java/pom.xml:8-10,26` |
| Go reporter module | `github.com/test-intelligence/testlookup/client/go`, Go 1.21 | `client/go/go.mod` |

---

## 1. Supported report formats and auto-detection

**What it does.** A user sends a test report file and TestLookup parses it into a run with per-test rows. Eleven named formats are accepted, plus `auto` (the default), which detects the format from the file content, plus a zip archive of result files.

**The 11 formats** (exact `format` values): `junit`, `testng`, `allure`, `cypress`, `playwright`, `pytest`, `robot`, `cucumber`, `nunit`, `trx`, `xunit`. The twelfth accepted value is `auto`.

| `format` | What it is |
|---|---|
| `junit` | JUnit / Surefire XML (also what `pytest --junitxml` writes) |
| `testng` | `testng-results.xml` |
| `allure` | Allure result JSON |
| `cypress` | Mochawesome JSON |
| `playwright` | Playwright `--reporter=json` |
| `pytest` | pytest-json-report (`pytest --json-report`) |
| `robot` | Robot Framework `output.xml` |
| `cucumber` | Cucumber JSON (`--format json`) |
| `nunit` | NUnit 3 XML |
| `trx` | Visual Studio TRX (`dotnet test --logger trx`) |
| `xunit` | xUnit.net v2 XML |

**Auto-detection.** Reads the file name and the first 4 KB. Order: TestNG, Robot, NUnit, TRX, xUnit, JUnit (XML markers), then Playwright, pytest, Cypress, Cucumber, Allure (JSON markers). A `.json` file matching none is treated as Allure; anything else defaults to JUnit.

**Zip archives.** A file with zip magic bytes or a `.zip` name is routed to the archive parser whatever `format` says.

**Feature flags.** `cypress_ingest` and `playwright_ingest` gate those two parsers. Both are on by default (seeded off by migration 0063, turned on by 0099). With one off, a single file of that format gets `503`, and matching entries inside a zip are skipped.

**Limits.**
- File size: 50 MB per upload (`413` beyond it). An empty file is `400`.
- Results per upload or JSON batch: 50,000 (`INGEST_MAX_RESULTS_PER_UPLOAD`, `MAX_RESULTS_PER_INGEST`).
- Zip: 200 MB total uncompressed, 5,000 entries, 50 MB per entry, compression ratio 100 (`MAX_ARCHIVE_*`).
- An unknown `format` value is `400`.

**Samples in the repo.** Only four formats have sample files: `samples/junit/auth-suite.xml`, `samples/junit/payment-suite.xml`, `samples/allure/allure-results.json`, `samples/cypress/cypress-results.json`, `samples/playwright/playwright-results.json`.

**Evidence.** `backend/app/routers/ingest.py:46` (50 MB), `:96-109` (empty), `:505-508` (format set), `:607-614`, `:671-710` (zip and flag gate), `:961-1068` (detection); parsers `backend/app/services/{allure,cucumber,cypress,nunit,playwright,pytest,robot,testng,trx,xunit}_parser.py`; `backend/app/core/config.py:181,360-363,390`; `backend/app/services/safe_archive.py:33-36`; `backend/migrations/versions/0063_seed_cypress_playwright_flags.py`, `0099_enable_cypress_playwright_ingest_by_default.py`; `samples/README.md`.

---

## 2. File ingest REST endpoint

**What it does.** Uploads one report file (or zip) into a project as a new run. The API answers `202 Accepted` at once and workers parse the file in the background.

**Where.** `POST /api/v1/ingest/file` (multipart form).

**Required fields.** `file`, `project_id` (UUID), `build_number`.

**Optional fields.** `format` (default `auto`), `branch`, `commit_hash`, `release_name`, `run_ai` (default `true`), `ci_provider`, `ci_repo`, `pr_number`, `ci_actor`, `ci_run_url`, `jenkins_job`, `environment`, `executed_at` (ISO-8601), `commit_range` (JSON text), `run_context` (JSON text). Optional header `Idempotency-Key`.

**Response.** `run_id`, `task_id`, `total_results` (always 0 for a file; unknown until parsed).

**Example (from the guide; field names match the code).**
```bash
curl -X POST "http://localhost:8000/api/v1/ingest/file" \
  -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  -F "file=@test-results.xml" \
  -F "project_id=$PROJECT_ID" \
  -F "build_number=$BUILD_ID" \
  -F "branch=$BRANCH" \
  -F "format=auto"
```

**Who.** `QA_ENGINEER` or above, as an instance role and in the target project (the lower of the two decides). The caller must be a member of the project. A project-bound key can only target its own project. A scoped API key needs `stream:write`, `project:write` or `project:admin`.

**Behaviour to know.**
- Each file upload creates a new run. (The guide says a repeated build number gets a suffix such as `ci-1234-2`; the suffix logic is in the worker and was **not verified** here. The router mints a fresh run id per request: `ingest.py:712-715`.)
- `ci_run_url` is kept only when it is an http(s) URL.
- A `commit_range` that is not a JSON list or object is `422`; more than 100 commits are cut.
- Admission: per-project rate limit of 200 batches per minute (`INGEST_RATE_LIMIT_PER_MINUTE`, `429`), and Redis memory backpressure at 75% of `maxmemory` (`503`).

**Evidence.** `backend/app/routers/ingest.py:511-798`; role checks `backend/app/core/deps.py:1745-1812`; `backend/app/core/config.py:349,417`.

---

## 3. JSON batch ingest REST endpoint

**What it does.** Accepts test results that the caller already has in structured form (a custom runner or script) without a report file.

**Where.** `POST /api/v1/ingest` (JSON body).

**Required.** `project_id`, `build_number`, `results` (1 to 50,000 items). The guide states each result needs `test_name` and a `status` of `PASSED`, `FAILED`, `SKIPPED` or `BROKEN` (upper case).

**Optional.** `branch`, `commit_hash`, `framework`, `release_name`, `ci_provider`, `ci_repo`, `pr_number`, `ci_actor`, `ci_run_url`, `jenkins_job`, `environment`, `executed_at`, `run_ai`, `run_context`; per result `http_exchanges`. Header `Idempotency-Key`.

**Behaviour.** A batch with the same CI identity (build number plus CI provider, repository, job and run URL when sent) joins the existing run. A batch for a run that was deleted from the project is refused with `409`.

**Who.** Same as file ingest.

**Evidence.** `backend/app/routers/ingest.py:250-362` (route), `:365-382` (409 for a deleted build), `:394-463` (run identity); `backend/app/models/schemas.py:8008-8012`.

---

## 4. Upload receipts, idempotency and resume

**What it does.** Every upload gets a durable receipt. A CI job can poll how processing ended, repeat a request safely, and resume an upload whose queueing was not confirmed.

**Endpoints.**
- `GET /api/v1/ingest/uploads/{task_id}`: the receipt. `state` is `pending`, `parsing`, `ingesting`, `succeeded` or `failed`. Also `progress`, `result`, `error`, `payload_state` (`reserved`, `ready`, `deleted`), `accepted_at`, `payload_ready_at`, `completed_at`.
- `POST /api/v1/ingest/uploads/{task_id}/retry`: re-queues a retained upload under its original identity (`202`).
- `POST /api/v1/ingest/uploads/{task_id}/cleanup`: removes the temporary queued payload of a finished upload (`409` while it is unresolved).

**Idempotency.** Header `Idempotency-Key`, pattern `^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$` (1 to 128 characters). The identical request with the same key returns the first upload's `task_id` and `run_id`. The same key with different content or metadata is `409`.

**Unconfirmed dispatch.** A `503` carrying `Location`, `X-Upload-Task-ID` and `X-Upload-Run-ID` means the upload was recorded and may still be processed: poll it, or repeat the identical request with the same key. A `503` without those headers recorded nothing.

**Limits.** At most 100 unresolved uploads per project (`503` with `Retry-After: 60`). One upload is prepared at a time per API process (`503` with `Retry-After: 1`). Receipts are kept 30 days after completion (`RECEIPT_RETENTION_DAYS`).

**Who.** Reading a receipt: any member of the receipt's project (a key bound to another project gets `403`). Retry and cleanup: the ingest role (`QA_ENGINEER`+) in that project.

**Status.** The receipt work is recent; journeys for it are in the Unreleased CHANGELOG (TL-CLI-007, TL-CLI-008).

**Evidence.** `backend/app/routers/ingest.py:52-68,123-141,159-247,259-266,801-951`; `backend/app/services/upload_receipts.py:17,21`; `backend/app/worker/upload_receipts.py:29`.

---

## 5. Manual Upload in the UI

**What it does.** A signed-in user uploads report files from the browser.

**Where.** **Runs** page (`/runs`), **Upload** button; deep link `/runs?upload=1`. The form opens under the page header and asks for the project itself, so it works in the All Projects view.

**Form fields.** Project, file(s), Format, Build label, Release, Branch, Commit. Accepts `.xml`, `.json`, `.zip`, `.trx`; several files may be picked; limit 50 MB.

**Flag.** `manual_upload`. Seeded off by migration 0092; migration 0201 turns it on only for a database with no user and no project, so it is **on for a new install** and unchanged on an upgraded one. With it off the button is hidden.

**Who.** `QA_ENGINEER` or above (the page shows a reason when a lower role follows the deep link).

**Gaps.** A UI upload carries no run context and no commit range (those come from the CLI or the Python SDK).

**Evidence.** `frontend/src/pages/RunsPage.tsx:1448-1477`; `frontend/src/components/runs/UploadReportModal.tsx:454-455,478,512,570-573`; `frontend/src/services/reportUploadService.ts:70`; `frontend/src/App.tsx:164`; `backend/migrations/versions/0092_manual_upload_feature_flag.py`, `0201_manual_upload_on_for_new_installs.py`.

---

## 6. Drop-folder ingestion (exists, off by default)

**What it does.** A CI job holding an object-store credential writes results under `<project>/runs/<build>/` and then writes `upload_complete.json` last. A background sweep, once a minute, queues each new sentinel for ingestion. Allure results go under `allure/*-result.json`, TestNG reports under `testng/*.xml`.

**Switches. Both must be set; both are off by default.**
- Environment setting `DROP_FOLDER_PRINCIPAL_ISOLATION=true` (default `False`).
- Feature flag `drop_folder_watcher` (seeded by migration 0254, set off by 0269).

**Limits.** Per sweep: 300 new folders checked, 300 pending folders re-checked, 100 ingestions queued. A folder with no sentinel is abandoned after 24 hours. One object may be at most 50 MB (`INGEST_DROP_MAX_OBJECT_BYTES`). Sentinels already present at the first sweep are not ingested. Only Allure and TestNG layouts are documented for this path. `POST /webhooks/minio` exists for an immediate pick-up from an external MinIO.

**Evidence.** `backend/app/services/drop_folder_watcher.py:1-23,72-79`; `backend/app/worker/celery_app.py:707-711` (`crontab(minute="*")`); `backend/app/core/config.py:261,395`; `backend/app/routers/webhooks.py:115`; migrations `0254_drop_folder_watcher.py`, `0269_drop_folder_watcher_off.py`.

---

## 7. Live streaming API and the Live page

**What it does.** A reporter opens a live session, sends test results in batches while the suite runs, and closes the session. The run is visible on the Live page while it executes and becomes a normal run afterwards.

**Endpoints (`/api/v1/stream`).**

| Method and path | Purpose | Auth |
|---|---|---|
| `POST /api/v1/stream/sessions` | Open a session | JWT bearer or `X-API-Key` |
| `GET /api/v1/stream/sessions/{session_id}` | Session status | JWT or API key |
| `DELETE /api/v1/stream/sessions/{session_id}` | Close the session (finalises the run) | JWT or API key |
| `POST /api/v1/stream/events/batch` | Send a batch of events | `X-Session-Token` header (the token returned when the session was opened) |
| `POST /api/v1/stream/ingest` | Session-less streaming, used by Python `LiveStream` | **Project-scoped API key only**, with `stream:write` (or a legacy unscoped key); JWT not accepted |
| `POST /api/v1/stream/http-exchanges` | One test's captured HTTP exchanges | JWT or API key |
| `GET /api/v1/stream/active` | Sessions shown on the Live page | signed-in user |
| `GET /api/v1/stream/sse/{project_id}` | Server-sent events feed | bearer token |
| `WS /ws/live/{project_id}` | WebSocket push to the Live page | |
| `POST /ws/events/{run_id}` | Single-event ingest (one event per call) | project `X-API-Key`; the legacy `X-Webhook-Secret` is refused with `403` unless `LIVE_EVENTS_REQUIRE_PROJECT_KEY=false` (default `True`) |

**Live page.** Route `/live` (**Runs → Live**). Shows a status strip (current sessions, tests, pass rate), a sessions table (sortable, filterable, paginated), a pipeline events feed (last 200 events) and a collapsed "Connect a test runner" section with SDK snippets and download buttons for Python (.zip), Java (.jar), JavaScript/TS (.zip) and Go (.zip). It polls `GET /api/v1/stream/active` and listens on the WebSocket. Completed-sessions window: 24h / 7d / 14d / 30d.

**Who.** Writing results needs `QA_ENGINEER`+ in the project (same rule as file ingest).

**Limits.** 200 batches per project per minute; 20,000 single events per project per minute on `/ws/events`; live buffer capped at 50,000 events per run; session TTL 86,400 seconds.

**Evidence.** `backend/app/routers/stream.py:115-119,154,177,219,242-246,287,345,450`; `backend/app/routers/live.py:763,997-1002,1076-1084`; `backend/app/core/deps.py:1398-1433`; `backend/app/core/config.py:349,354,425,1174`; `backend/app/services/stream_service.py:61`; `frontend/src/pages/LiveExecutionPage.tsx:1-30,185,282-300`; `frontend/src/App.tsx:201`.

---

## 8. Reporter SDKs (`client/`)

None is published to PyPI, npm or Maven Central. All install from a clone; a running deployment also serves them at `GET /api/v1/sdk/{python|java|js|go}` (see section 12).

### 8.1 Python (`client/`, `testlookup-reporter` 1.3.0)

- **Hooks:** a **pytest plugin** (auto-registered through the `pytest11` entry point), a **Robot Framework listener** (`testlookup_robot_listener.TestLookupListener`, Listener API v3), and two programmatic classes, `LiveStream` (project API key, `POST /api/v1/stream/ingest`) and `TestLookupReporter` (API key or JWT, session routes).
- **Install:** `pip install ./testlookup/client` (add `[yaml]` for the legacy YAML config). Depends on `httpx`.
- **pytest options:** `--testlookup-url`, `--testlookup-api-key`, `--testlookup-token`, `--testlookup-project`, `--testlookup-build`, `--testlookup-branch`, `--testlookup-launch`, `--testlookup-capture-http`.
- **Robot:** `robot --listener testlookup_robot_listener.TestLookupListener tests/`
- **Extras only the Python SDK has:** commit range from local git, run context (runtime versions, lockfile hashes), HTTP exchange capture (`requests`, `httpx`; opt-in).
- **Evidence:** `client/pyproject.toml:7,10,27-28,36`; `client/testlookup_reporter.py:81,204-224,552,896,1243,1735-1754`; `client/testlookup_robot_listener.py:1-14,55-58`; `client/commit_range.py`, `client/run_context.py`, `client/http_capture.py`; examples `client/examples/python/`.

### 8.2 Java (`client/java`, 1.0.0)

- **Hooks:** a **TestNG listener** (`io.testlookup.testng.TestLookupListener`, auto-registered through `META-INF/services/org.testng.ITestNGListener`) and a **JUnit 5 extension** (`io.testlookup.junit5.TestLookupExtension`, with a `META-INF/services` entry). Programmatic `io.testlookup.TestLookupReporter`.
- **HTTP capture:** RestAssured filter `io.testlookup.restassured.TestLookupRestAssuredFilter` (RestAssured is a `provided` dependency; the user adds it).
- **Install:** `mvn -f client/java/pom.xml install`, then depend on `io.testlookup:testlookup-reporter:1.0.0`. `make build-java-sdk` / `make build-java-sdk-docker` build the fat jar.
- **Built against:** Java 11, TestNG 7.13.0, JUnit 6.1.3 by default in the pom (README says Jupiter 5.x or 6.x), RestAssured 5.5.7, all `provided`.
- **Gaps:** sends CI context; does not send commit range or run context.
- **Evidence:** `client/java/pom.xml:8-10,26,44-49,88-109`; `client/java/src/main/java/io/testlookup/{testng/TestLookupListener,junit5/TestLookupExtension,restassured/TestLookupRestAssuredFilter,ConfigLoader,CiContext}.java`; `client/java/src/main/resources/META-INF/services/*`; `Makefile:456-462`; examples `client/examples/java/testng_smoke`, `testng_realistic`.

### 8.3 JavaScript / TypeScript (`client/js`, 1.0.0)

Six framework adapters plus a programmatic client (package exports):

| Framework | Import path | Granularity | Minimum version stated in source |
|---|---|---|---|
| Jest | `testlookup-reporter/jest-reporter` | per test | (README: jest 27+) |
| Mocha | `testlookup-reporter/mocha-reporter` | per test | (README: mocha 9+) |
| Playwright Test | `testlookup-reporter/playwright-reporter` | each attempt as it ends; one suite per Playwright project | `@playwright/test` >= 1.30 |
| Vitest | `testlookup-reporter/vitest-reporter` | per test | `vitest` >= 1.0 |
| Cypress | `testlookup-reporter/cypress-plugin` | **per spec** (results arrive together at `after:spec`); needs `cypress run` | `cypress` >= 10 |
| Cucumber JS | `testlookup-reporter/cucumber-formatter` | per scenario | `@cucumber/cucumber` >= 8 |

- **Install:** `npm ci && npm run build && npm pack` in `client/js`, then install the tarball. Not on npm.
- **Gaps:** no commit range, no run context, no HTTP capture.
- **Evidence:** `client/js/package.json` (exports); `client/js/src/{jest-reporter,mocha-reporter,playwright-reporter,vitest-reporter,cypress-plugin,cucumber-formatter,live-adapter,config-loader,ci-context,testlookup-reporter}.ts`; tests `client/js/tests/live-adapters.test.mjs`, `package-exports.test.mjs`.

### 8.4 Go (`client/go`)

- **Hooks:** a reporter plus helpers for Go's `testing` package (`NewTestReporter`, `RecordTest`, `RunTest`, `RunSuite`, `RecordBenchmark`). Standard library only.
- **Auth:** **JWT bearer token only** (`TESTLOOKUP_TOKEN`); no API-key option. `testlookup.Login(ctx, baseURL, username, password)` obtains one.
- **Env vars read by `New(Config{})` / `NewFromEnv()`:** `TESTLOOKUP_URL`, `TESTLOOKUP_TOKEN`, `TESTLOOKUP_PROJECT_ID`, `TESTLOOKUP_SUITE` (else `TESTLOOKUP_LAUNCH`), `TESTLOOKUP_RELEASE`. `SessionOptionsFromEnv()` reads `CI_BUILD_NUMBER`/`BUILD_NUMBER`/`GITHUB_RUN_NUMBER`, `CI_COMMIT_BRANCH`/`GIT_BRANCH`/`GITHUB_REF_NAME`, `CI_COMMIT_SHA`/`GIT_COMMIT`/`GITHUB_SHA`.
- **Defaults:** batch size 50 (max 1000), flush every 100 ms.
- **Gaps:** no config file is read automatically (`LoadConfig()` is a helper the caller must apply); no commit range, run context or HTTP capture.
- **Evidence:** `client/go/testlookup/client.go:68-69,111-132,379`; `client/go/testlookup/testing_helper.go:66-189`; `client/go/testlookup/config_loader.go:46`; `client/go/go.mod`.

### 8.5 Shared configuration (Python, Java, JS)

- **Config files, first found wins:** `./testlookup.properties`, `./.testlookup/testlookup.properties`, `./testlookup.yaml`, `./.testlookup/config.yaml`, `~/.testlookup/testlookup.properties`, `~/.testlookup/config.yaml`.
- **Precedence:** explicit arguments, then (Java) JVM system properties, then environment variables, then the config file, then defaults.
- **Properties keys:** `testlookup.endpoint`, `testlookup.api.key`, `testlookup.token`, `testlookup.project`, `testlookup.launch`, `testlookup.suite`, `testlookup.release`, `testlookup.build`, `testlookup.branch`, `testlookup.commit`, `testlookup.framework` (Python also: `testlookup.ci_provider`, `testlookup.ci_repo`, `testlookup.pr_number`, `testlookup.ci_actor`, `testlookup.ci_run_url`, `testlookup.commit_range`, `testlookup.commit_range_base`, `testlookup.run_context`, `testlookup.run_context_root`, `testlookup.capture_http`, `testlookup.ca_cert_path`, `testlookup.insecure`).
- **Environment variables common to Python, Java and JS:** `TESTLOOKUP_ENDPOINT` (canonical) / `TESTLOOKUP_URL` (legacy), `TESTLOOKUP_API_KEY`, `TESTLOOKUP_TOKEN`, `TESTLOOKUP_PROJECT` / `TESTLOOKUP_PROJECT_ID`, `TESTLOOKUP_BUILD`, `TESTLOOKUP_BRANCH`, `TESTLOOKUP_COMMIT`, `TESTLOOKUP_LAUNCH`, `TESTLOOKUP_SUITE`, `TESTLOOKUP_RELEASE`, `TESTLOOKUP_FRAMEWORK`. Python and Java also read `TESTLOOKUP_CA_CERT` and `TESTLOOKUP_INSECURE`; Java reads `TESTLOOKUP_CAPTURE_HTTP`.
- **Credential rule:** an API key is sent as `X-API-Key`; a token as `Authorization: Bearer`. A value starting with `qai_` is always sent as an API key.
- **Evidence:** `client/testlookup_reporter.py:204-300,484-515`; `client/java/src/main/java/io/testlookup/ConfigLoader.java`; `client/js/src/config-loader.ts`; `client/testlookup.yaml.example`.

---

## 9. The `testlookup` CLI (`cli/`)

**What it does.** A terminal and CI wrapper over the REST API: upload reports, read runs and analysis, gate a pipeline on a release verdict or on real failures.

**Install.** Not on PyPI. Two ways:
1. From the deployment: `GET /api/v1/sdk/cli/info` returns `available`, `version`, `filename`, `download_url`, `sha256`; then `pip install <server>/api/v1/sdk/cli/<filename>`. Both routes need no login. `available: false` means the image was built without the wheel.
2. From a clone: `pip install ./cli`.

Console script: `testlookup`. `testlookup --version` / `-V` prints the version.

**Configuration.** Saved profiles in `profiles.json` in the per-user config directory (`testlookup auth login`). If the selected profile (`--profile`, else `TESTLOOKUP_PROFILE`, else the active one, else `default`) is not saved, it falls back to `TESTLOOKUP_URL` (default `http://localhost:8000`) and `TESTLOOKUP_API_KEY` (sent as `X-API-Key`). A saved profile wins over the variables. The CLI does not read `testlookup.properties`.

**Command groups: 24 groups and 3 top-level commands.**

| Group | Subcommands |
|---|---|
| `auth` | `login`, `logout`, `whoami` |
| `doctor` | (single command) profile, server reachability and build, credentials |
| `health` | (single command) `GET /health/ready` |
| `projects` | `list`, `get`, `export`, `import` |
| `runs` | `list`, `get`, `timing` |
| `tests` | `list`, `get` |
| `cases` | `list`, `get`, `history`, `export`, `create`, `update`, `import` |
| `search` | (single command) |
| `intelligence` | `show`, `refresh`, `history` |
| `deep` | `start`, `status`, `clusters`, `findings` |
| `reports` | `pdf`, `share` |
| `reviews` | `list`, `accept`, `reject` |
| `analytics` | `trends`, `execution`, `chart` |
| `keys` | `create`, `list`, `revoke` |
| `upload` | `file`, `dir`, `change` |
| `compliance-pack` | `verify`, `list`, `generate`, `download` |
| `audit` | `verify`, `verify-export` |
| `release` | `gate`, `evidence`, `list` |
| `quarantine` | `list`, `approve`, `reject`, `release` |
| `defects` | `jira preview`, `jira create` |
| `investigations` | `start`, `list`, `show` |
| `activity` | `list`, `show`, `types`, `export` |
| `plans` | `list`, `export`, `run create` |
| `results` | `record` |
| top-level | `ci-verdict`, `ai-history`, `compare-ai` |

**`upload file <path>`** options: `--project/-p` (UUID, required), `--build/-b` (required), `--branch`, `--commit`, `--release`, `--ci-provider`, `--repo`, `--pr-number`, `--ci-actor`, `--ci-run-url`, `--commit-range-base`, `--no-commit-range`, `--environment`, `--executed-at`, `--run-context-root`, `--no-run-context`, `--runtime KEY=VERSION`, `--image-digest NAME=sha256:...`, `--no-ai`, `--format/-f` (default `auto`), `--wait`, `--wait-timeout` (default 600 s), `--idempotency-key`, `--profile`, `--output/-o`.
- Always sends an `Idempotency-Key`.
- Retries `429` and `503` admission answers for up to 300 seconds.
- `--wait` polls the receipt and fails the step when the server refuses the report.

**`upload dir <directory>`** uploads every `*.xml`, `*.json` and `*.trx` file directly in the folder (same options, no `--idempotency-key`).

**`upload change`** reports a pull request snapshot from the local git checkout to `POST /api/v1/projects/{id}/change-requests/upload`. It is not a report upload. Options: `--project/-p` (required), `--repo`, `--pr`, `--base`, `--head`, `--title`, `--exclude` (repeatable), `--root`, `--profile`. It needs API-key authentication (a saved API-key profile, or `TESTLOOKUP_API_KEY`), and a failure prints "Change upload skipped" and still exits 0.

```bash
testlookup upload file results.xml --project "$PROJECT_ID" --build "$BUILD_ID"
testlookup upload file results.xml -p <project-id> -b build-42 --runtime java=21.0.2 --environment staging --no-ai
```

**`release gate <release>`** (release id, name or version): options `--project/-p`, `--evaluate` (record a fresh verdict; QA lead or a project API key), `--fail-on NO_GO|CONDITIONAL_GO`, `--fail-open`, `--json`. Reads `GET /api/v1/releases/{id}/gate`, or `POST /api/v1/releases/{id}/gate/evaluate` with `--evaluate`.

**`release evidence <release>`**: required `--project`, `--commit`, `--environment`, `--suite` (repeatable), `--max-age-hours` (1 to 8760). Prints advisory evidence as JSON from `GET /api/v1/releases/{id}/gate/evidence`. Exit 0 means the read succeeded, not that the evidence is good.

**`ci-verdict <run-id>`** (or `--run`): compares the run's `FAILED` and `BROKEN` tests with the project's quarantine manifest. Options include `--strict`, `--timeout-seconds`, `--allow-partial`, `--fail-open`. It does not read the release gate.

**Exit codes.**

| Scope | Code | Meaning |
|---|---|---|
| General | 0 | success |
| | 1 | error (including server 5xx, a `409` refusal, unreachable server) |
| | 2 | validation (HTTP 400/422) |
| | 3 | authentication (401) |
| | 4 | permission (403) |
| | 5 | not found (404) |
| | 6 | timeout (408/504 or transport timeout) |
| | 7 | `runs timing --fail-on-regression`: duration regressions |
| | 8 | `compare-ai --fail-on-verdict-regression`: AI verdict got worse |
| `release gate` | 0 | GO, or CONDITIONAL_GO (unless `--fail-on CONDITIONAL_GO`) |
| | 1 | NO_GO (or CONDITIONAL_GO with `--fail-on CONDITIONAL_GO`) |
| | 2 | infrastructure error (fails closed; `--fail-open` makes it 0) |
| | 3 | no verdict: NOT_EVALUATED or never evaluated |
| `ci-verdict` | 0 | no real (non-quarantined) failures |
| | 1 | a real failure; with `--strict`, any failure |
| | 2 | API/network error, run still in progress, zero tests, or not gradable |
| `compliance-pack verify` | 0 / 1 / 2 | verified / tampered, signed by a different key than `--public-key`, or unsigned when a signature is required / unreadable file (`EXIT_VERIFIED`, `EXIT_TAMPERED`, `EXIT_UNREADABLE`; the paths to each code were not read line by line) |

Note that code 3 means "authentication failed" for most commands and "no verdict" for `release gate`, and `release gate` reports an auth failure as 2.

**Evidence.** `cli/pyproject.toml`; `cli/testlookup_cli/app.py:67-105`; `cli/testlookup_cli/errors.py:28-40,72-86`; `cli/testlookup_cli/config.py:12,70,85-122`; `cli/testlookup_cli/commands/upload.py:29,45-47,283-312,318-374,467-541,742-743`; `cli/testlookup_cli/commands/release.py:1-19,32-51,91-156`; `cli/testlookup_cli/commands/ci_verdict.py:1-28`; `cli/testlookup_cli/commands/doctor.py:1-27`; `cli/testlookup_cli/commands/parity.py:19-23`; `cli/testlookup_cli/commands/case_writes.py:155,203,319`; `cli/testlookup_cli/commands/plans.py:90,121`; `cli/testlookup_cli/commands/plan_runs.py:24-25,56,162`; `cli/testlookup_cli/commands/audit.py:84,112`; `cli/testlookup_cli/commands/compliance_pack.py:32-34`; `backend/app/routers/sdk.py:153-159,245-282`.

---

## 10. CI integration

### 10.1 CI context for pull requests

**What it does.** The CLI and every SDK detect the CI provider, repository, pull/merge request number, triggering user and job URL from standard environment variables and attach them to the run.

**Providers detected (6):** GitHub Actions (`GITHUB_ACTIONS`), GitLab CI (`GITLAB_CI`), Jenkins (`JENKINS_URL`; PR number from `CHANGE_ID` on multibranch builds; job link from `BUILD_URL`), Azure DevOps (`TF_BUILD`), CircleCI (`CIRCLECI`), Bitbucket Pipelines (`BITBUCKET_BUILD_NUMBER`; PR number from `BITBUCKET_PR_ID`).

**Overrides.** CLI flags `--ci-provider`, `--repo`, `--pr-number`, `--ci-actor`, `--ci-run-url`; environment variables `TESTLOOKUP_CI_PROVIDER`, `TESTLOOKUP_CI_REPO`, `TESTLOOKUP_PR_NUMBER`, `TESTLOOKUP_CI_ACTOR`, `TESTLOOKUP_CI_RUN_URL`; REST fields `ci_provider`, `ci_repo`, `pr_number`, `ci_actor`, `ci_run_url`.

**Evidence.** `cli/testlookup_cli/ci_context.py:15-20,128-182`; `client/ci_context.py:172-178`; `client/js/src/ci-context.ts:160-165`; `client/java/src/main/java/io/testlookup/CiContext.java:157-162`; `client/go/testlookup/cicontext.go:124-130`; `backend/app/routers/ingest.py:534-541`.

### 10.2 GitHub checks and PR comments; GitLab MR notes and commit status

**What it does.** After a run with a matching repository and PR number is ingested, TestLookup can post a GitHub check run on the commit and a sticky PR summary comment; for GitLab, a sticky merge-request note and a commit status.

**Flags.** `github_checks` (covers checks and PR comments) and `gitlab`. Both were seeded off (migrations 0067, 0111); migration 0234 turns them on only for a brand-new database, so they are **on for a new install**, unchanged on an upgrade.

**Other conditions that must all hold.** A per-project integration must be configured and enabled (repository and token), and **`AI_OFFLINE_MODE` must be false**. `AI_OFFLINE_MODE` defaults to `True` and is a hard switch for every outbound call, so on a default install nothing is posted to GitHub or GitLab.

**Evidence.** `backend/app/services/github_checks_service.py:1-30,102-124,975-990`; `backend/app/services/github_pr_comment_service.py:14-17,548-551`; `backend/app/services/gitlab_integration_service.py:1-27,125-144`; `backend/app/core/config.py:584`; `backend/migrations/versions/0234_github_app_auth.py:31-40`.

### 10.3 Commit range and run context (CLI and Python SDK only)

- **Commit range:** read from the local git checkout, no token or network. At most 100 commits. Opt out with `--no-commit-range`, `TESTLOOKUP_COMMIT_RANGE=0`. Base override: `--commit-range-base`, `TESTLOOKUP_COMMIT_RANGE_BASE`.
- **Run context:** runtime versions, lockfile SHA-256 hashes, image digests, an allowlist of environment variables. CLI flags `--no-run-context`, `--run-context-root`, `--runtime`, `--image-digest`.
- The Java, JS and Go SDKs send neither.
- **Evidence:** `cli/testlookup_cli/commit_range.py`, `cli/testlookup_cli/run_context.py`, `client/commit_range.py`, `client/run_context.py`; `backend/app/routers/ingest.py:466-502,556-563,615-631`. (The per-variable base-selection rules in the guide were not re-verified line by line.)

### 10.4 Sample CI files in the repo

| File | What it is |
|---|---|
| `user-guide/reference/testlookup-gitlab-ci.yml` | GitLab CI recipe with two jobs: `testlookup_upload` (JUnit artifact upload) and `testlookup_live` (Python SDK streaming). Needs `TESTLOOKUP_URL`, `TESTLOOKUP_API_KEY`, `TESTLOOKUP_PROJECT`. |
| `user-guide/reference/testlookup-fixer-validate.yml` | Fixer validation workflow (outside this inventory's scope) |
| `integrations/github/factory-shadow/action.yml` | A composite GitHub Action for an advisory "factory shadow evidence" verifier lane. It is a specialised internal verification tool, not a general upload action. |
| `user-guide/flaky-tests.md` (Jenkins declarative section, line 84) | A Jenkins snippet for `ci-verdict` |

There is **no** general-purpose "upload to TestLookup" GitHub Action, no Jenkins plugin, and no sample `Jenkinsfile`, CircleCI or Azure Pipelines file for users (`e2e-runner/Jenkinsfile.release-e2e` is the project's own release test job).

### 10.5 Jenkins

Jenkins support is: CI-context detection (`JENKINS_URL`, `CHANGE_ID`, `BUILD_URL`), the `jenkins_job` field on both ingest endpoints (part of a run's identity), and `jenkins_job` in the drop-folder sentinel. There is no Jenkins plugin. Evidence: `cli/testlookup_cli/ci_context.py:145-150`; `backend/app/routers/ingest.py:316,541`.

---

## 11. REST API basics

**Authentication methods.**

| Method | How | Notes |
|---|---|---|
| Session JWT | `POST /api/v1/auth/login` (form `username`, `password`) returns an access token; send `Authorization: Bearer <token>` | Access token lifetime **30 minutes** by default (`JWT_ACCESS_TOKEN_EXPIRE_MINUTES`), refresh token 7 days |
| API key | `X-API-Key: qai_...` | Keys start with `qai_`, shown once at creation. An API key sent as a bearer token is not accepted |

**Two kinds of API key.**

| Kind | UI location | Who can create | Bound to |
|---|---|---|---|
| Personal ("My API keys") | **Admin → Account → My API keys**, `/settings/my-api-keys` | `QA_ENGINEER` and above | The owner; carries the owner's role and project memberships |
| Project streaming key ("Streaming API keys") | **Admin → Project → Streaming API keys**, `/settings/api-keys` | `ADMIN` only (project-scoped keys) | One project; required by `POST /api/v1/stream/ingest` |

**Key endpoints.** `POST /api/v1/keys`, `GET /api/v1/keys`, `DELETE /api/v1/keys/{key_id}` (all `QA_ENGINEER`+). CLI: `testlookup keys create|list|revoke`.

**Scopes (7).** `project:read`, `stream:write`, `project:write`, `project:admin` (implies read and write), `ai`, and two narrow write scopes: `testcase:write` (create, import and edit test cases) and `testplan:execute` (start test plan runs and record results). An empty scope list is a legacy full-access key. Optional deployment settings: `API_KEY_REQUIRE_SCOPES` (default `False`), `API_KEY_MAX_LIFETIME_DAYS` (default 0 = no limit).

**API reference.** Swagger UI at `/api-docs`, ReDoc at `/api-docs/redoc`, OpenAPI JSON at `/api-docs/openapi.json`. Assets are served locally (no CDN). Controlled by `API_DOCS_ENABLED` (default `True`). FastAPI's default `/docs` and `/redoc` are disabled; in the web app `/docs` is the in-app user guide.

**Evidence.** `backend/app/core/deps.py:152-246,1398-1433`; `backend/app/routers/api_keys.py:32,66-71,243-248,269,335,375`; `backend/app/core/config.py:805-806,1195,1198,1261`; `backend/app/main.py:298-315`; `backend/app/routers/api_docs.py:26-27,103,116`; `frontend/src/components/layout/settingsNav.ts:55,66`; `frontend/src/App.tsx:212,253`.

---

## 12. SDK and CLI downloads served by the deployment

**What it does.** A running instance hands out the CLI wheel and the SDK sources, so a user does not need a clone.

**Endpoints (no login).**
- `GET /api/v1/sdk`: list of downloads with `available`.
- `GET /api/v1/sdk/cli/info`, `GET /api/v1/sdk/cli/{filename}`: the CLI wheel (response header `X-Checksum-Sha256`).
- `GET /api/v1/sdk/python`: `testlookup-python-sdk.zip`.
- `GET /api/v1/sdk/java`: `testlookup-reporter-1.0.0-all.jar` if built into the image, else `testlookup-java-sdk.zip` (sources).
- `GET /api/v1/sdk/js`: `testlookup-js-sdk.zip`. `GET /api/v1/sdk/go`: `testlookup-go-sdk.zip`.

**Where in the UI.** Download buttons on the Live page ("Connect a test runner"); the first-run guide on Overview shows the CLI install command when the wheel is available.

**Limits.** `503` when SDK files are not present in the image/mount; the CLI wheel exists only in images that staged it.

**Evidence.** `backend/app/routers/sdk.py:21,110-157,202-384`; `frontend/src/pages/LiveExecutionPage.tsx:282-300`; `frontend/src/hooks/useCliWheel.ts:12-16`; `frontend/src/components/onboarding/firstRunSteps.ts:74-94`; `docker-compose.yml` (mount `./client:/app/client_sdks:ro`).

---

## 13. MCP server (`mcp/`)

**What it does.** A Model Context Protocol server that lets an AI assistant or agent query TestLookup and propose changes. Every tool call becomes a REST call as a TestLookup user, so role and project checks are the API's own.

**Counts (verified by counting decorators): 92 tools (69 read-only, 23 that write), 11 resources, 7 prompts. 24 read-only tools are loaded by default.**

**Toolsets.** `TESTLOOKUP_MCP_TOOLSETS` chooses which tools are registered (`mcp/toolsets.py`): `core` (24, all read-only, always loaded and the only set by default), `triage` (37), `test-management` (10), `admin` (21), separated by commas, or `all`. A call to a tool of a set that is not loaded is answered with the set and the setting that loads it; nothing is sent to TestLookup.

**How it is run.** Not published to a registry; run from a clone. The container image and CI use Python 3.14.
```bash
pip install -r mcp/requirements.txt      # or: make mcp-install
python mcp/server.py                     # stdio (default); or: make mcp-start
python mcp/server.py --transport http    # Streamable HTTP at /mcp and SSE at /sse, port 8002 by default (--port); or: make mcp-http
python mcp/server.py --transport sse     # SSE alone; or: make mcp-sse
docker compose up -d mcp                 # or: make mcp-sse-docker; published on 127.0.0.1:8002
```
The `mcp` Compose service is part of the default stack, so `make quickstart` starts it (Streamable HTTP at `http://localhost:8002/mcp`, SSE at `/sse`).

**Authentication.** A TestLookup user with a JWT, or a TestLookup API key: `TESTLOOKUP_API_KEY` on stdio, and a network caller's bearer value only when `TESTLOOKUP_MCP_API_KEY_AUTH=true` (off by default).
- stdio: `TESTLOOKUP_API_KEY`, or `TESTLOOKUP_USERNAME` / `TESTLOOKUP_PASSWORD`, with which the server logs in on the first call. The `login` tool (in the `admin` toolset) can sign in for the session.
- Network transports (Streamable HTTP and SSE): every request carries `Authorization: Bearer <access token>`, validated against the API on each request. With `TESTLOOKUP_MCP_OAUTH=true` (off by default) a token from the OAuth sign-in is accepted too.

**Settings (`TESTLOOKUP_` prefix).** `TESTLOOKUP_API_URL` (default `http://localhost:8000`; the address people open TestLookup at works too, unless `TESTLOOKUP_MCP_FIND_API_ADDRESS=false`), `TESTLOOKUP_API_KEY`, `TESTLOOKUP_USERNAME`, `TESTLOOKUP_PASSWORD`, `TESTLOOKUP_MCP_TOOLSETS` (default empty, which loads `core`), `TESTLOOKUP_REQUEST_TIMEOUT` (120 s), `TESTLOOKUP_AUTH_TIMEOUT` (5 s), `TESTLOOKUP_AUTH_MAX_CONNECTIONS` (50), `TESTLOOKUP_MCP_ALLOWED_HOSTS` (default loopback only: `127.0.0.1:*,localhost:*,[::1]:*`), `TESTLOOKUP_MCP_ALLOWED_ORIGINS`, `TESTLOOKUP_MCP_READ_ONLY` (default `false`), `TESTLOOKUP_MCP_MAX_RESULT_CHARS` (default `50000`; a longer tool result or resource is cut and says so; `0` turns the limit off), `TESTLOOKUP_MCP_DISABLED_TOOLS`, `TESTLOOKUP_WEB_URL` (the browser address used for links in `search` and `fetch` results), `TESTLOOKUP_MCP_OAUTH` (default `false`; needs `TESTLOOKUP_MCP_RESOURCE_URL`, `TESTLOOKUP_MCP_OAUTH_ISSUER` and `TESTLOOKUP_MCP_RESOURCE_SECRET`), `TESTLOOKUP_ENV_FILE`. The server reads `.env` only from next to `server.py` (or the file `TESTLOOKUP_ENV_FILE` names), never from the working directory.

**The 92 tools by module.**

| Module | Tools |
|---|---|
| auth (3) | `login`, `health_check`, `whoami` |
| projects (3) | `list_projects`, `get_project`, `create_project` |
| runs (6) | `list_test_runs`, `get_run_details`, `list_test_cases`, `get_test_case`, `get_test_step_flips`, `get_run_timing` |
| metrics (2) | `get_dashboard_metrics`, `get_test_trends` |
| analytics (8) | `get_flaky_tests`, `get_failure_categories`, `get_top_failing_tests`, `get_coverage_report`, `get_defects`, `get_ai_analysis_summary`, `get_chart_data`, `get_execution_metrics` |
| analysis (2) | `trigger_ai_analysis`, `search_tests` |
| intelligence (6) | `get_run_intelligence`, `refresh_intelligence`, `get_run_summary`, `get_ai_history`, `diff_ai_versions`, `compare_ai_with_previous` |
| deep (4) | `trigger_deep_analysis`, `get_pipeline_status`, `get_failure_clusters`, `get_deep_findings` |
| investigations (3) | `start_investigation`, `get_investigation`, `list_investigations` |
| agents (4) | `list_agents`, `get_agent`, `invoke_agent`, `get_agent_invocation` |
| agent_actions (1) | `list_agent_actions` |
| reviews (1) | `list_pending_reviews` |
| search (2) | `search_test_cases`, `global_search` |
| search_fetch (2) | `search`, `fetch` |
| release (3) | `get_release_gate`, `check_release_readiness`, `list_releases` |
| reports (2) | `check_run_release_readiness`, `create_share_link` |
| activity (2) | `list_project_activity`, `get_activity_event` |
| test_management (2) | `list_managed_test_cases`, `get_managed_test_case` |
| test_management_writes (3) | `create_draft_test_case`, `propose_test_case_edit`, `record_test_result` |
| test_plan_runs (2) | `list_test_plans`, `get_test_plan_run` |
| pr_drafts (3) | `list_pull_requests`, `get_pr_draft_status`, `request_pr_drafts` |
| decision_trail (1) | `get_decision_trail` |
| compliance_pack (3) | `list_compliance_packs`, `generate_compliance_pack`, `verify_compliance_pack` |
| quarantine (7) | `list_quarantine_requests`, `get_quarantine_stats`, `approve_quarantine`, `reject_quarantine`, `propose_quarantine`, `release_quarantine`, `promote_ready_quarantines` |
| billing (3) | `get_billing_overview`, `get_project_llm_usage`, `get_project_llm_quota` |
| defects (2) | `list_defects`, `preview_defect` |
| governance (6) | `list_release_gate_policies`, `list_saved_views`, `list_digest_subscriptions`, `list_ownership_rules`, `list_feature_flags`, `check_feature_flag` |
| feedback (2) | `correct_classification`, `record_fix_outcome` |
| assignments (2) | `get_assignment_options`, `assign_failure` |
| notifications (2) | `get_transition_policy`, `set_transition_policy` |

**Read vs write.**
- **Browser-approved writes (16 tools take `approval_id`):** `invoke_agent`, `assign_failure`, `generate_compliance_pack`, `correct_classification`, `record_fix_outcome`, `set_transition_policy`, `approve_quarantine`, `reject_quarantine`, `release_quarantine`, `promote_ready_quarantines` (when `dry_run=false`), `get_release_gate` (only with `evaluate=true`), `create_share_link`, `create_draft_test_case`, `propose_test_case_edit`, `record_test_result`, `request_pr_drafts`.
- **Writes sent directly, with no approval handoff (6):** `create_project`, `trigger_ai_analysis`, `trigger_deep_analysis`, `refresh_intelligence`, `start_investigation`, `propose_quarantine` (a proposal that still needs a QA lead's approval in TestLookup).
- **`preview_defect` is preview-only** (named `create_defect` before, with a `dry_run` argument it no longer takes): it returns the server's preview, the status `pending_human_review` and `file_defect_url`, the address of the TestLookup page where a signed-in person submits it; MCP never files the Jira issue.
- `verify_compliance_pack` uses POST but writes nothing. `login` signs a stdio session in; the server does not mark it read-only, which makes 23 tools that write (16 + 6 + `login`). Everything else is a read: 69 tools.

**The write-approval safety model.**
1. The first call of an approved-write tool creates a proposal (`POST /api/v1/mcp/write-approvals`) and returns `approval_id`, `review_url`, `expires_at`. Nothing is changed.
2. A person opens the review page (`/mcp-approvals/:approvalId`) in a **different signed-in browser session**, sees the exact action and arguments, and approves with a **fresh MFA code** (TOTP or a recovery code), or rejects. An account without MFA cannot approve (`approval_mfa_required`).
3. The agent repeats the same call with the same arguments and `approval_id`. The backend consumes a single-use receipt bound to the proposer, credential, project, action, arguments and target state, then performs the write.
4. Approvals expire after **5 minutes** (`APPROVAL_TTL`). Arguments are capped at 384 KB. Expired, changed or replayed proposals do nothing.
5. Backend routes need `QA_ENGINEER`+ to propose, or, for a caller below that rank such as an agent identity, the `testcase.request_drafts` permission (`backend/app/routers/mcp_write_approvals.py:21,104`); the underlying REST route's own role check still applies to the write (for example QA lead for quarantine approval).

**Other safety controls.** `TESTLOOKUP_MCP_READ_ONLY=true` refuses every POST/PUT/PATCH/DELETE that would change data (answer `code: read_only`). `TESTLOOKUP_MCP_DISABLED_TOOLS` removes named tools. Id arguments must be UUIDs. Text copied from test reports is wrapped as untrusted data in results. SSE has DNS-rebinding protection (Host allowlist). The server itself does not rate-limit.

**Resources (11).** `testlookup://projects`, `testlookup://projects/{project_id}`, `.../metrics`, `.../runs/latest`, `.../quarantine-manifest`, `.../flaky-tests`, `.../defects/open`, `testlookup://runs/{run_id}`, `testlookup://runs/{run_id}/failures`, `testlookup://runs/{run_id}/investigation`, `testlookup://tests/{run_id}/{test_id}`.

**Prompts (7).** `investigate_failure`, `release_readiness_report`, `weekly_quality_digest`, `flakiness_investigation`, `defect_triage_session`, `suite_health_check`, `fix_this_flaky_test`.

**Evidence.** `mcp/server.py:112-114,315-394,400-422`; `mcp/config.py:44-102`; `mcp/tools/*.py` (decorator count per file sums to 90; `mcp/tests/snapshots/tool_catalogue.json` lists the same 90, 16 with `approval_id`); `mcp/tool_annotations.py`; `mcp/token_verifier.py:1-10,110-172`; `mcp/resources/registry.py`; `mcp/prompts/templates.py`; `mcp/write_approval.py:1-8,59-103`; `mcp/client.py:583-589,717`; `mcp/Dockerfile:2,86`; `.github/workflows/ci.yml:1824-1827`; `backend/app/routers/mcp_write_approvals.py:20-21,51-55,100-221`; `backend/app/services/mcp_write_approval_service.py:1-8,52,56,77-164,630-655`; `backend/migrations/versions/0280_mcp_write_approvals.py`; `frontend/src/App.tsx:205`; `docker-compose.yml:607-635`; `Makefile:466-483`.

---

## 14. Install paths for a first run

### 14.1 Build from a clone: `make quickstart`

```bash
git clone https://github.com/test-intelligence/testlookup.git
cd testlookup
make quickstart
```

`quickstart` is an alias for `demo`. It: creates `.env` with random secrets in development mode if none exists (`scripts/gen-dev-env.sh`, which also sets `DEV_AUTO_LOGIN_ENABLED=true`); runs `docker compose up -d --build`; waits for `http://localhost:8000/health/ready`; uploads `samples/junit/*.xml` into the first project through `POST /api/v1/ingest/file` using a dev-login admin token (`scripts/demo/upload-samples.sh`; each wait is limited to 300 seconds and a failed upload fails the target). The `seed-init` container seeds demo data automatically.

**Prerequisites (from the Makefile recipe and guide):** Docker with Compose v2, Bash, Git, GNU Make, and `curl` and `python3` on the host for the sample upload. The guide states about 8 GB of free memory (**not verified**).

**Related targets.** `make dev` (same stack, no sample upload), `make dev-llm` (adds Ollama and ChromaDB via the `local-llm` profile and pulls models), `make dev-lite` (`docker-compose.dev-lite.yml`, minimal stack; it has no beat process), `make smoke`, `make stop`, `make clean`, `make seed-data`, `make seed-data-reset`, `make create-admin`.

**Evidence.** `Makefile:47-48,50-85,427-449`; `scripts/demo/upload-samples.sh`; `scripts/gen-dev-env.sh:166`.

### 14.2 Release installer: `install.sh`

Installs published images without a clone: downloads `docker-compose.release.yml` and related files into `./testlookup`, verifies the release's signed manifest and image digests with the GitHub CLI (`gh`), writes a `.env` with random secrets, and runs `docker compose up`. Builds nothing.

**Variables.** `TL_DIR` (default `./testlookup`), `TL_REF`, `TESTLOOKUP_VERSION`, `TL_PROFILE` (`demo` adds the demo projects; `local-llm` also supported; comma-separated), `TL_GCP_VM=1`, `TL_NO_UP=1`, `TL_RAW_BASE`, `TL_RELEASE_BASE`, `TL_LATEST_RELEASE_URL`.

**Sign-in.** User `admin` with `INITIAL_ADMIN_PASSWORD` from `testlookup/.env` (per the guide; the installer does not print it). No Quick Login in this mode.

**Caveats.** Needs `gh` with `gh release verify-asset` and `gh attestation verify`. The guide says release 0.1.0 has no signed installer, so this path needs release 0.1.1 or later. The clone has a `v0.1.1` tag; whether the 0.1.1 release and its signed assets are published was **not verified** (no network check).

**Evidence.** `install.sh:1-56,110-111`; `docker-compose.release.yml:31-32,543-548`; `GETTING_STARTED.md:16-24,47-50`.

### 14.3 Compose files

| File | Purpose |
|---|---|
| `docker-compose.yml` | Development stack built from source (default for `make dev` / `quickstart`) |
| `docker-compose.dev-lite.yml` | Minimal stack for low-resource machines |
| `docker-compose.release.yml` | Published images; `--profile demo` adds seed data, `--profile local-llm` adds models |
| `docker-compose.demo.yml` | Override for the public read-only demo (all writes refused, one-click demo sign-in) |
| `docker-compose.airgap.yml` | Air-gapped install override |
| `docker-compose.gcp-vm.yml` | Single-VM GCP override |
| `docker-compose.monitoring.yml`, `.monitoring-auth.yml`, `.alerting.yml`, `.telemetry.yml`, `.infrastructure-metrics.yml`, `.objectives.yml` | Observability add-ons (outside this inventory's scope) |

### 14.4 Default ports (development stack, all bound to 127.0.0.1 by default)

| Port | Service |
|---|---|
| 3000 | Web app (frontend) |
| 8000 | API (`/api-docs`, `/health/ready`) |
| 8002 | MCP server (Streamable HTTP at `/mcp`, SSE at `/sse`) |
| 5433 | PostgreSQL (host port; 5432 in the container) |
| 27017 | MongoDB |
| 6379 | Redis-compatible cache |
| 9000 | S3-compatible object store |
| 5555 | Flower (worker monitor) |
| 11434 | Ollama (`local-llm` profile only) |
| 8001 | ChromaDB (`local-llm` profile only) |

`<SERVICE>_PUBLISH_ADDR=0.0.0.0` in `.env` exposes a port on purpose (`BACKEND_PUBLISH_ADDR`, `FRONTEND_PUBLISH_ADDR`, `POSTGRES_PUBLISH_ADDR`, `MINIO_PUBLISH_ADDR`, `OLLAMA_PUBLISH_ADDR`). Evidence: `docker-compose.yml:42-44,97,139,183,240,270,330,542,556,614`.

### 14.5 Demo data

`backend/scripts/seed_dev_data.py` creates **three projects**: "E-Commerce Platform" (`ecommerce-platform`), "Mobile Banking App" (`mobile-banking`), "API Gateway Service" (`api-gateway`); six suites (AuthSuite, PaymentSuite, PerformanceSuite, SecuritySuite, SearchSuite, SmokeSuite); environments dev/staging/prod; releases "v1.0.0 — Initial Release" and "v1.1.0 — Performance Improvements"; a test plan and test strategy per project; and **nine users**: `admin`, `qa_lead`, `qa_engineer`, `tester`, `viewer`, `release_manager`, `project_manager`, `product_manager`, `developer` (emails `@testlookup.dev`, random passwords). The release compose comment says "30 days of history". Evidence: `backend/scripts/seed_dev_data.py:88-106,136-141,270-299`; `docker-compose.yml:579-600`; `docker-compose.release.yml:543-548`.

### 14.6 Dev quick login

In development mode the login page shows a panel titled "Dev environment — quick login (no password required)" with one button per role. It calls `POST /api/v1/auth/dev-login?role=<role>`. The endpoint works only when `APP_ENV=development` **and** `DEV_AUTO_LOGIN_ENABLED=true`; otherwise it answers 404. Accepted roles: `admin`, `qa_lead`, `qa_engineer`, `tester`, `viewer`, `release_manager`, `project_manager`, `product_manager`, `developer`. `.env.example` ships `APP_ENV=production` and `DEV_AUTO_LOGIN_ENABLED=false`; only `gen-dev-env.sh` (the clone path) turns it on. Evidence: `backend/app/routers/auth.py:700-711,807-835`; `frontend/src/pages/LoginPage.tsx:35,269-273,316-319`; `.env.example:12,50`; `backend/app/core/config.py:779`.

---

## Doc/code disagreements and things not to claim

**Docs understate or contradict the code** (re-checked on 30 December 2026; items marked "Corrected" no longer disagree)

1. **JS/TS frameworks.** Corrected: `user-guide/getting-results-in.md:131`, `user-guide/cli-sdk-mcp.md:77` and the table in `client/README.md:9` now name all six adapters (Jest, Mocha, Playwright, Vitest, Cypress, Cucumber JS), as the code and package exports do (`client/js/src/*.ts`, `client/js/package.json`). Content may claim all six. Qualify Cypress: results arrive per spec, not per test.
2. **Python Robot Framework listener.** Corrected: the user guides' SDK summaries now name it (`user-guide/getting-results-in.md:131`, `user-guide/cli-sdk-mcp.md:77`); it exists (`client/testlookup_robot_listener.py`).
3. **MCP and Jira.** Corrected: `user-guide/cli-sdk-mcp.md:164` now says `preview_defect` only previews. In code `preview_defect` (named `create_defect` before) is preview-only and never files the issue (`mcp/tools/defects.py`). Do not claim an agent can file Jira tickets through MCP. (The CLI's `defects jira create` is a separate path.)
4. **MCP write approval.** Corrected: `user-guide/cli-sdk-mcp.md:156,164` now describes the browser plus MFA approval step that 16 write tools require. Do not describe MCP writes as running unattended; an approver needs MFA enrolled.
5. **JWT lifetime.** Corrected: `client/js/README.md:30` and `client/go/README.md:29` now say 30 minutes. The default is **30 minutes** (`backend/app/core/config.py:805`). The lifetime matters for the Go SDK, which is JWT-only: a suite longer than 30 minutes needs a fresh token or a server-side setting change.
6. **Python module count.** Corrected: `client/README.md:37` now says six modules; `client/pyproject.toml:36` lists six (`testlookup_reporter`, `ci_context`, `commit_range`, `testlookup_robot_listener`, `run_context`, `http_capture`).
7. **"Everything else installs from a clone".** Corrected: `user-guide/cli-sdk-mcp.md:11` now says the deployment serves the CLI wheel and the SDK downloads at `GET /api/v1/sdk/{python,java,js,go}`, and the Live page has download buttons.
8. **Version strings in docs.** `user-guide/getting-results-in.md:257-258` says "Python SDK 1.2.0 or later" and "CLI 0.2.0 or later" for run context; the tree is Python reporter 1.3.0 and CLI 0.4.0 (those are "since" versions, not current ones).
9. **`dev-login` docstring.** Corrected: it now lists the nine roles the code accepts (`backend/app/routers/auth.py:700-711,820-822`).
10. **`ingest.py` module docstring.** Corrected: lines 1-10 now name all 11 formats the route supports.
11. **"Quick Login" label.** Docs and Makefile output say "Quick Login buttons"; the on-screen heading is "Dev environment — quick login (no password required)".
12. **`upload dir` error text.** Corrected: it now says "No .xml, .json or .trx files found" (`cli/testlookup_cli/commands/upload.py:540`).

**Off by default, conditional, or narrower than it sounds**

- **Drop folder:** off by default behind two switches, needs an external object store with per-project credentials, and does nothing on `dev-lite`. Do not present it as a standard path.
- **GitHub checks / PR comments and GitLab MR notes / commit status:** flags are on for new installs, but nothing is posted while `AI_OFFLINE_MODE=true`, which is the default, and each project needs an integration configured. Do not imply they work out of the box.
- **`manual_upload`, `github_checks`, `gitlab` flags:** "on" only for fresh databases; upgraded installs keep their old value (possibly off).
- **Go SDK:** JWT only, no API key, no automatic config file.
- **Commit range, run context:** CLI and Python SDK only. **HTTP exchange capture:** Python pytest plugin and Java (RestAssured) only, opt-in.
- **`POST /api/v1/stream/ingest`** (Python `LiveStream`): project-scoped key only, and only an ADMIN can create a project-scoped key.
- **MCP:** accepts an API key on stdio (`TESTLOOKUP_API_KEY`), and from a network caller only when `TESTLOOKUP_MCP_API_KEY_AUTH=true`, which is off by default (`mcp/config.py`). Do not claim that a key works against a default deployment. OAuth sign-in, which ChatGPT on the web needs, is built and off by default (`MCP_OAUTH_ENABLED`); on 2026-12-30 Claude and ChatGPT both connected from their websites to a TestLookup with demo data and called read tools. Claim that both connect for reading; do not claim writes, deep research or the mobile apps, which were not tried (`docs/architecture/mcp-oauth-design.md`). The server has no rate limiting of its own.
- **No package registry:** the CLI, the Python/JS/Java SDKs and the MCP server are not on PyPI, npm, Maven Central or an MCP registry. Do not write an install of the CLI or a reporter by its package name alone, as if it came from a registry. Install from a clone or from the wheel an instance serves.
- **No general GitHub Action, no Jenkins plugin.** `integrations/github/factory-shadow` is a specialised verifier action.
- **Sample files:** only JUnit, Allure, Cypress and Playwright have samples; `make quickstart` uploads only the two JUnit files.
- **Dev quick login** exists only on the clone/development path; the release installer path signs in as `admin` with a generated password.
- **CLI exit code 3** has two meanings (auth failure in general; "no verdict" for `release gate`).

**Not verified**

- Whether release 0.1.1 and the Go tag `client/go/v0.1.1` are published. The clone has the tags `v0.1.1` and `client/go/v0.1.1`, and `client/go/README.md` uses `go get ...@v0.1.1`; the remote and the release page were not checked.
- The repeated-build-number suffix for file uploads (`ci-1234-2`), which lives in the worker.
- The "about 8 GB memory", "about 1 GB images" and "10 minutes" figures in `GETTING_STARTED.md`.
- The per-format timing table and the detailed redaction lists in `user-guide/getting-results-in.md` (parsers and redaction code were not read line by line).
- Which conditions lead to each `compliance-pack verify` exit code (the three constants were read, `cli/testlookup_cli/commands/compliance_pack.py:32-34`; the paths were not), and the `doctor` exit code (read from docs/docstrings only).
- The per-provider commit-range base rules.
- Nothing was run: no stack was started and no command was executed against a server. All findings are from reading source.
