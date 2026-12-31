# Getting started for developers and SDETs

This guide is for the person who owns test automation and the CI pipeline. TestLookup is an open-source software test intelligence product: it stores every test run, groups and classifies the failures, and tracks flaky tests and release readiness. In about an hour you will have an API key, a first report uploaded three ways, a run you can read in the web app, the same upload running in CI, and a pipeline step that fails only on failures nobody has quarantined.

![Three ways to send results to TestLookup. A report file or a JSON batch gets a 202 answer with a run_id and a task_id and is parsed by a worker; a live stream shows on the Live page. Each ends as a run on the run page, and testlookup ci-verdict turns that run into exit code 0 for no real failures, 1 for a failure that is not quarantined, or 2 for a run that is not ready or an error.](../diagrams/developer-sdet-results-flow.webp)

*Results go in as a file, a JSON batch or a live stream. Each one ends as a run you can open, and `testlookup ci-verdict` turns that run into an exit code.*

## Before you start

You need:

- **A running TestLookup instance** and its address. This guide writes `https://testlookup.example.com`. If nobody has installed TestLookup yet, start with [Getting started for platform administrators](platform-administrator.md). On a development install the web app is at `http://localhost:3000` and the API at `http://localhost:8000`.
- **The QA engineer role or above, and membership of the project you send results to.** Sending results and owning an API key both need QA engineer, in the instance and in the project. Viewer, Tester and the job roles (Developer and the manager roles) can read runs but cannot upload or create a key. Ask an administrator to change your role if **Upload report** is greyed out (its tooltip reads "QA Engineer role required") or **My API keys** says "Your role cannot own API keys". If the button is not there at all, the `manual_upload` flag is off: see step 2.
- **A project.** The examples use the demo project "API Gateway Service". You need its project ID (a UUID). Step 3 shows how to list it.
- **A clone of the repository**, for the sample reports, the CLI and the reporter SDKs: `git clone https://github.com/test-intelligence/testlookup.git && cd testlookup`. The commands in this guide run from that directory. The sample reports are in `samples/junit/`. Your own `pytest --junitxml=results.xml` or Surefire output works the same way.
- **Python 3.11 or later** for the `testlookup` command-line tool.

No language model is needed for anything in this guide.

## 1. Create an API key

There are two kinds of key. Pick the first one for now.

| Kind | Where | Who can create it | Use it for |
|---|---|---|---|
| Personal key | Account menu, **My profile**, then **My API keys** (`/settings/my-api-keys`) | QA engineer and above | Your scripts, the CLI, CI uploads, the pytest plugin. The key acts as you, in every project you belong to. |
| Project streaming key | **Admin → Project → Streaming API keys** (`/settings/api-keys`) | Administrator only | A CI credential bound to one project. Required by `POST /api/v1/stream/ingest`, which the Python `LiveStream` class uses. |

To create a personal key:

1. Open the account menu at the top right, select **My profile**, then **My API keys** under **Account** (or go to `/settings/my-api-keys`). Select **Generate key**.
2. Enter a **Key name**, for example `ci-pipeline`, and an **Expiry (days, optional)**, for example `90`.
3. Under **Scopes (leave empty for full access)**, select `project:read` and `project:write`.
4. Select **Generate**. Copy the key, which starts with `qai_`, and then select **Done**. The key is shown once.

![The Generate my API key form with the name ci-pipeline, a 90 day expiry, and the project:read and project:write scopes selected](images/developer-sdet-api-key.png)

*A key for CI needs `project:write` to upload and `project:read` to list projects, read runs and compute a verdict.*

Keep both scopes. A key with only `project:write` can upload and read its own upload receipt, but `testlookup projects list` and `testlookup ci-verdict` answer "Permission denied" because they read.

Put the address and key in your shell. The CLI reads both variables when no profile has been saved with `testlookup auth login`.

```bash
export TESTLOOKUP_URL="https://testlookup.example.com"
export TESTLOOKUP_API_KEY="qai_your_api_key_here"
```

## 2. Upload a report in the web app

1. Select your project in the top bar, then open **Runs**.
2. Select **Upload report**. The **Upload test report** form opens under the page header.
3. Drop a report file on the form, or click to browse. The form accepts `.xml`, `.trx`, `.json` and `.zip`, several files at once (they are sent as one zip and become one run), up to 50 MB each and 50 MB for the zipped set.
4. Leave **Format** on **Auto-detect**. Open **Optional metadata** and fill in **Build label** and **Branch** so the run is easy to find later.
5. Select **Upload**.

![The Upload test report form on the Runs page with payment-suite.xml selected, Format set to Auto-detect, and a build label and branch filled in](images/developer-sdet-upload-form.png)

*The upload form on the Runs page. Every field under Optional metadata can be left empty.*

The form shows "Processed 8 tests" with the passed, failed and broken counts, and a **View run** button. The run also appears at the top of the Runs table with an **Uploaded** tag.

The **Upload report** button depends on the `manual_upload` feature flag. It is on for a new install. An install upgraded from an older version keeps its old setting, which may be off. An administrator can turn it on under **Admin → System → Feature flags**.

## 3. Upload with curl and follow the receipt

`POST /api/v1/ingest/file` takes a multipart form. `file`, `project_id` and `build_number` are required.

First get the project ID. Any tool that can call the API works. With curl:

```bash
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" "$TESTLOOKUP_URL/api/v1/projects"
```

Then upload:

```bash
export TESTLOOKUP_PROJECT="<project-id>"

curl -s -X POST "$TESTLOOKUP_URL/api/v1/ingest/file" \
  -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  -H "Idempotency-Key: build-101-auth" \
  -F "file=@samples/junit/auth-suite.xml" \
  -F "project_id=$TESTLOOKUP_PROJECT" \
  -F "build_number=build-101" \
  -F "branch=main" \
  -F "format=auto"
```

The API answers `202 Accepted` at once. A worker parses the file in the background.

```json
{"status":"accepted","run_id":"<run-id>","task_id":"<task-id>","total_results":0}
```

`total_results` is always 0 for a file, because the count is not known until the file is parsed. To see how the upload ended, read its receipt:

```bash
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  "$TESTLOOKUP_URL/api/v1/ingest/uploads/<task-id>"
```

The receipt's `state` moves through `pending`, `parsing` and `ingesting`, and ends at `succeeded` or `failed`. For the sample file the finished receipt contains (other fields left out):

```json
{"state":"succeeded","result":{"total":6,"passed":3,"failed":2,"broken":0,"skipped":1,"rejected":0,"complete":true}}
```

When the state is `succeeded`, the run is on the Runs page and at `/runs/<run-id>`.

The `Idempotency-Key` header is optional and useful in CI. Sending the identical request again with the same key never creates a second run. Once the first upload has finished, it returns the first upload's `run_id` and `task_id`. While the first upload is still being processed, it answers `503` and names the receipt to poll in the `Location` and `X-Upload-Task-ID` headers. The same key with a different file or different fields answers `409`.

If you have results but no report file, `POST /api/v1/ingest` takes a JSON body with `project_id`, `build_number` and a `results` list. Each result needs a `test_name` and a `status` of `PASSED`, `FAILED`, `SKIPPED` or `BROKEN`. The answer has the same shape. A second batch with the same build number adds to the same run.

## 4. Install the CLI and upload from a terminal

The `testlookup` CLI is not on PyPI. Install it in one of two ways.

**From your instance.** A deployment can serve the CLI as a wheel. Check first:

```bash
curl -s "$TESTLOOKUP_URL/api/v1/sdk/cli/info"
```

If the answer has `"available": true`, install the file it names: `pip install "$TESTLOOKUP_URL<download_url>"`. If it answers `{"available":false, ...}`, that build does not include the wheel. Images built by the project's CI stage the wheel. A stack built straight from a clone usually does not.

**From your clone.** This always works:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install ./cli
testlookup --version
```

Check the connection, find the project, and upload:

```bash
testlookup doctor
testlookup projects list -o json
testlookup upload file samples/junit/payment-suite.xml \
  --project "$TESTLOOKUP_PROJECT" --build build-102 --branch main --wait
```

`testlookup doctor` prints three checks: the profile and address, that the server is reachable, and that the credentials are accepted. Use `-o json` on `projects list` to see full project IDs, because the table view shortens them on a narrow terminal.

`--wait` follows the upload receipt for you and exits non-zero if the server refuses the report. A successful upload ends with:

```text
✓ Ingested — run_id=<run-id>
✓ Commit range: stored
```

When you run `upload file` inside a git checkout, the CLI also sends the commit range (the commits since the base, with their changed files and authors, read from local git) and a run context: the hashes of the lockfiles in the working directory, the CLI version, any runtime versions you pass with `--runtime`, and the values of a short fixed list of environment variables. The run's **Changes** tab uses them. Add `--no-commit-range` or `--no-run-context` to leave them out.

## 5. Open the run and read it

Open **Runs** and select your build, or go to `/runs/<run-id>`. The header shows the build, branch, status, suite and release. A run has five tabs.

![A run page for build gs-cli-102 on the Tests tab, with status chips for 1 failed, 1 broken and 6 passed, and a table of tests with suite, status, duration and category](images/developer-sdet-run-tests.png)

*The Tests tab of an uploaded run. The two failing tests already carry a category.*

| Tab | What it shows |
|---|---|
| **Tests** | Every test with its suite, status, duration and failure category. The status chips (failed, broken, passed, skipped) filter the table. Select a test to open its error, steps and history. |
| **Analysis** | How this run compares with the previous one: new failures, resolved groups, and the analysis history. |
| **Changes** | What changed since the last good run: pass rate difference, new failures, the commits sent with the run, and configuration drift. |
| **Evidence** | The analysis pipeline's stages and the run report. |
| **Timing** | Wall clock, summed test time, parallelism and the slowest tests. |

Categories on the Tests tab appear a short time after the upload. They come from the built-in classifier, so they are there without a language model. Written explanations of a failure need a model, which an administrator sets up.

## 6. Add the upload to CI

A CI job needs three variables stored as secrets: `TESTLOOKUP_URL`, `TESTLOOKUP_API_KEY` and `TESTLOOKUP_PROJECT` (the project ID). The steps are the same on any CI system:

```bash
# Install the CLI: from a clone, or the wheel from your instance.
git clone --depth 1 https://github.com/test-intelligence/testlookup.git /tmp/testlookup
pip install /tmp/testlookup/cli

# Run the tests. Keep going when they fail: failures are what you want to upload.
pytest --junitxml=results.xml || true

RUN_ID=$(testlookup upload file results.xml \
  --project "$TESTLOOKUP_PROJECT" \
  --build "$BUILD_NUMBER" \
  --branch "$BRANCH_NAME" --commit "$COMMIT_SHA" \
  --wait -o json | python3 -c "import sys, json; print(json.load(sys.stdin)['run_id'])")
```

Replace `BUILD_NUMBER`, `BRANCH_NAME` and `COMMIT_SHA` with your CI system's own variables. Pass the branch and commit yourself. The CLI does not read them from the environment. If the upload fails, `RUN_ID` is empty and the next step exits 2.

The CLI does detect the CI context on its own: the provider, repository, pull or merge request number, the user who started the job and the job URL. It recognises GitHub Actions, GitLab CI, Jenkins, Azure DevOps, CircleCI and Bitbucket Pipelines from their standard environment variables. The flags `--ci-provider`, `--repo`, `--pr-number`, `--ci-actor` and `--ci-run-url` override what it finds.

For a complete file to copy, see the tracked GitLab CI sample at [`user-guide/reference/testlookup-gitlab-ci.yml`](../../../../user-guide/reference/testlookup-gitlab-ci.yml). It has one job that uploads a JUnit file and one that streams live. The repository has no general-purpose GitHub Action or Jenkins plugin for uploading results. On those systems, run the shell steps above.

## 7. Fail the pipeline only on real failures

Add one more step after the upload:

```bash
testlookup ci-verdict --run "$RUN_ID" --project "$TESTLOOKUP_PROJECT"
```

`ci-verdict` compares the run's failed and broken tests with the project's quarantine list. A quarantined test is one that an account with the QA lead role has approved as flaky. It still runs and is still recorded, but it does not fail this step.

| Exit code | Meaning |
|---|---|
| `0` | No real failures. Every failure, if any, is quarantined. |
| `1` | At least one failure is not quarantined. With `--strict`, any failure. |
| `2` | The verdict could not be computed: an API or network error, or a run that cannot be judged yet (still in progress, no tests, results the server rejected or could not read, or a run from another project). |

The step fails closed, so a TestLookup outage does not turn a build green. `--fail-open` changes exit 2 to 0 for API and network errors only. `--timeout-seconds 120` waits for a run that is still finishing, which is what you want after a live stream. `--allow-partial` judges a run as it is now. `-o json` prints the verdict and both lists of failures.

On a project with nothing quarantined yet, every failure is real, so the sample auth suite exits 1 and lists its two failing tests. That is the expected first result. The list gets shorter as your QA lead reviews flaky tests.

To block a deploy job on a whole release, use `testlookup release gate "<release>" --project "$TESTLOOKUP_PROJECT"`. It reads the release's stored verdict and exits `0` for Go, `1` for No-Go, `3` when there is no verdict to act on (never evaluated, or evaluated as Not evaluated), and `2` on an error or an unknown release name. A QA lead evaluates the gate. See [Getting started for QA leads and release managers](qa-lead-release-manager.md).

## 8. Optional: stream results live with a reporter SDK

A reporter SDK sends each test as it finishes, so a long suite is visible on the **Live** tab at the top of **Runs** (`/live`) while it runs. No report file is needed. The SDKs are not on PyPI, npm or Maven Central. Install them from a clone.

Worked example with pytest:

```bash
pip install ./client

# TESTLOOKUP_URL, TESTLOOKUP_API_KEY and TESTLOOKUP_PROJECT are already set.
export TESTLOOKUP_BUILD="build-103"

pytest
```

The plugin registers itself when the package is installed and turns on when it finds an address, a credential and a project. The same values can be passed as `--testlookup-url`, `--testlookup-api-key`, `--testlookup-project` and `--testlookup-build`, or kept in a `testlookup.properties` file. When pytest ends, the run is on the Live page as a completed session and on the Runs page like any other run. Use the reporter or the file upload in one job, not both, or the same tests are recorded as two runs.

Reporters in the repository:

| Language | Frameworks | Notes |
|---|---|---|
| Python (`client/`) | pytest, Robot Framework | Also sends commit range and run context. |
| Java (`client/java`) | TestNG, JUnit 5 | Build with `mvn -f client/java/pom.xml install`. |
| JavaScript and TypeScript (`client/js`) | Jest, Mocha, Playwright Test, Vitest, Cypress, Cucumber JS | Build first with `npm install` and `npm run build` in `client/js`. Cypress results arrive once per spec file, not per test. |
| Go (`client/go`) | Go `testing` | Signs in with a user token, not an API key. |

## 9. Optional: connect an AI assistant

The repository includes a Model Context Protocol server in `mcp/`. It lets an AI assistant read runs, failures, flaky tests and release gates from your instance. Start it from a clone with `pip install -r mcp/requirements.txt` and `python mcp/server.py`, or use the `mcp` service of the Compose stack. It signs in as a TestLookup user with a username and password or an access token, or uses an API key (over the network only when the operator sets `TESTLOOKUP_MCP_API_KEY_AUTH=true`). Sixteen of its tools make sensitive changes, such as approving a quarantine, reassigning a failure or editing a test case. Each of those first creates a proposal that a person approves in the web app with a fresh multi-factor code, so the approver needs multi-factor authentication set up. Other tools write directly with the signed-in user's role, for example `create_project`, `propose_quarantine` and `trigger_ai_analysis`. Set `TESTLOOKUP_MCP_READ_ONLY=true` to refuse every change.

## What you have now

- A personal API key with the two scopes a pipeline needs.
- The same report uploaded from the web app, from curl and from the CLI, and a receipt you can poll.
- A run you can read across its five tabs.
- A CI step that uploads every run with its CI context, and a second step that fails only on failures that are not quarantined.
- Optionally, a test suite that streams to the Live page.

## Good to know

- **Limits.** One upload is at most 50 MB and 50,000 results. A zip may hold up to 5,000 entries and 200 MB uncompressed. A project accepts 200 batches per minute and at most 100 unfinished uploads at a time. A file over 50 MB answers `413`. A report with too many results ends as a `failed` receipt. Over the per-minute or unfinished-upload limits the API answers `429` or `503`, and the CLI retries those for up to five minutes.
- **Formats.** Eleven are accepted: `junit`, `testng`, `allure`, `cypress`, `playwright`, `pytest`, `robot`, `cucumber`, `nunit`, `trx` and `xunit`. `auto` detects the format from the file content. Sample files exist only for JUnit, Allure, Cypress and Playwright.
- **Each file upload is a new run.** The CLI sends a fresh random `Idempotency-Key` on every invocation, which covers its own retries only. If a job may be re-run with the same report, pass `--idempotency-key "$BUILD_NUMBER-results"` so the second attempt returns the first run. Receipts are kept for 30 days after the upload finishes.
- **Session tokens are short.** A signed-in session token lasts 30 minutes by default. Use an API key for CI. The Go reporter signs in with a token. It needs a valid one when the session opens and again when it closes, so a suite longer than the token lifetime must sign in again before closing.
- **Timing depends on the report.** A report with no timestamps shows "Wall clock not reported". The summed test time is still shown.
- **Pull request feedback is off until it is set up.** GitHub checks, pull request comments, GitLab merge request notes and commit statuses need a project integration, the `github_checks` or `gitlab` flag (on for a new install) and `AI_OFFLINE_MODE=false`. The default is `AI_OFFLINE_MODE=true`, which blocks GitHub, GitLab, Jira and outbound webhooks.
- **Quarantine has a flag.** `flaky_auto_quarantine` is on for a new install. With it off, the quarantine list is empty and `ci-verdict` treats every failure as real. A test that is flagged as flaky but not quarantined also counts as real.
- **The CLI has its own settings.** A profile saved with `testlookup auth login` takes priority. `TESTLOOKUP_URL` and `TESTLOOKUP_API_KEY` are used only when the active profile name is not saved. On a shared runner, set `TESTLOOKUP_PROFILE=env` so the variables are used. The CLI does not read `testlookup.properties`. The reporter SDKs do.

## Next steps

- [Getting results in](../../../../user-guide/getting-results-in.md): every ingest field, format and recovery case.
- [CLI, SDKs and MCP](../../../../user-guide/cli-sdk-mcp.md): the full command list and SDK configuration.
- [Working with runs](../../../../user-guide/working-with-runs.md) and [Flaky tests](../../../../user-guide/flaky-tests.md): what to do with the runs you now have.
- [Upload client recovery](../../../operations/upload-client-recovery.md): what a pipeline should do when an upload is not confirmed.
- [Feature flags](../../../operations/feature-flags.md): the flags named in this guide and their defaults.
- The in-app guide at `/docs/ingestion`, `/docs/runs` and `/docs/live` on your instance, and the API reference at `/api-docs` on the API address.
- The other guides: [QA engineer](qa-engineer.md), [QA lead or release manager](qa-lead-release-manager.md), [platform administrator](platform-administrator.md), and the [index](README.md).
