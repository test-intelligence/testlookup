# testlookup-cli

**TestLookup CLI: QA intelligence from your terminal.**

Upload test reports, inspect runs and failures, read AI analysis, and gate a CI
job on real (non-quarantined) failures without leaving the shell. The CLI talks
to a TestLookup server over its REST API. The only state it keeps is a saved
connection profile.

## Install

The CLI is not published to a package registry. It needs Python 3.11 or newer.

**From your deployment.** A TestLookup deployment serves the CLI as a wheel,
without a login. Ask it for the file name, then install that file:

```bash
curl -s https://testlookup.example.com/api/v1/sdk/cli/info
# {"available": true, "version": "0.4.0", "filename": "testlookup_cli-0.4.0-py3-none-any.whl", ...}
pip install https://testlookup.example.com/api/v1/sdk/cli/testlookup_cli-0.4.0-py3-none-any.whl
```

`"available": false` means the deployment was built without the wheel (images
built by CI and `k3ssetup/deploy-k3s.sh` include it).

**From source.** Install it from a clone of the repository:

```bash
git clone https://github.com/test-intelligence/testlookup.git
cd testlookup
python -m venv .venv && . .venv/bin/activate   # optional, recommended
pip install ./cli
testlookup --help
testlookup --version
```

The package is `testlookup-cli`; it installs one console script, `testlookup`.

## First run

```bash
testlookup init                     # asks for the server address and an API key
testlookup upload results.xml       # or a directory of reports
```

`init` checks the address and the key against the server, lists the projects
the key can read, and saves a profile with a default project. It then prints
the next command. On a terminal it asks for what was not given. In a script
nothing is asked: pass `--url`, `--api-key` and `--project`, or set
`TESTLOOKUP_URL` and `TESTLOOKUP_API_KEY`; every value that is missing is
named in one message (exit 2). `--api-key -` reads the key from standard
input. The key is never printed, and nothing is saved when the server refuses
it (exit 3) or cannot be reached. With several projects and no `--project`, a
script gets a profile without a default project and a line that says so.

## Connect and authenticate

There are two ways to authenticate. Use a login on a workstation and an API key
in CI.

**Interactive login (JWT).** `auth login` posts your username and password to
`/api/v1/auth/login`, stores the returned access and refresh tokens in a
profile, and makes that profile active. When the server answers 401, the CLI
refreshes the access token once with the refresh token and saves the new one.

```bash
testlookup auth login --url http://localhost:8000      # prompts for username and password
testlookup auth whoami                                 # active profile, URL, auth type; exit 3 when not signed in
testlookup doctor                                      # profile, reachability, auth in one verdict
```

In a script, give the password on stdin with `--password-stdin` (it needs
`--username`). `--password` / `-p` still works but prints a warning: other
users of the machine and CI logs can see a command line.

```bash
printenv TL_PASSWORD | testlookup auth login --url https://testlookup.example.com -u ci --password-stdin
```

When the server URL is plain `http://` and the host is not this machine, the
CLI prints one warning before it sends a password, token or API key: anyone on
the network path can read them. Use an `https://` URL.

**API key saved to a profile.** `testlookup auth login --url <url> --api-key -`
reads a key from standard input (or asks for it, hidden, on a terminal), checks
it against the server and saves it to the profile, so a shell needs no
variables. `--api-key <key>` works too and warns that a command line can be
seen by others. The key is never printed. `testlookup init` does the same and
also saves a default project.

**Saved profiles.** `auth profiles list` shows each saved profile with its
server, the kind of credentials it holds (never the credentials) and which one
is active; `auth profiles use <name>` makes one active; `auth profiles delete
<name>` removes one from this machine (`--yes` skips the question). Deleting a
profile does not revoke its API key or end its session on the server.

**API key (CI).** Set `TESTLOOKUP_URL` and `TESTLOOKUP_API_KEY` and do not run
`auth login` on the runner. The key is sent as the `X-API-Key` header. Create a
personal key in the web UI under **Admin → Account → My API keys**, or with
`testlookup keys create --name ci` while logged in (the raw key is shown once).
[Which key for which client](../frontend/src/content/guide/administration.md#api-keys)
says why the CLI takes a personal key and the reporters a project key.

```bash
export TESTLOOKUP_URL=https://testlookup.example.com
export TESTLOOKUP_API_KEY=qai_your_api_key_here
testlookup doctor
```

Accepting or rejecting an AI report review needs a signed-in user: `reviews
accept` and `reviews reject` refuse to run with an API key.

**When sign-in fails.** Every message starts with `Authentication failed.` and
exits 3, then says which of three things happened:

| What the server refused | What the message says |
|---|---|
| An API key | The key was rejected, its last four characters (never more), whether it came from `TESTLOOKUP_API_KEY` or a saved profile, and where to create a new one |
| A saved login that has expired | The saved session has expired; run `testlookup auth login` again |
| Nothing was sent | No credentials are configured; set `TESTLOOKUP_API_KEY` or run `testlookup auth login` |

`auth login` separates its own failures the same way: a wrong username or
password (exit 3), too many attempts with the time to wait (exit 1), a server
error, where the credentials were not checked (exit 1), a server that cannot be
reached (exit 1, the same `Cannot reach the TestLookup server at ...` line every
other command prints) and a URL without `http://` or `https://` (exit 2, before
anything is sent). The server's request id is printed when it sent one.

`auth whoami` exits 3 and says `Not signed in` on stderr when the selected
profile holds no credentials, so a script can test for a login with it.

**When nothing is configured.** With no saved profile and no `TESTLOOKUP_URL`,
the CLI uses `http://localhost:8000`. A connection failure then adds two lines
saying that no server is configured and how to set one, and `doctor` reports
`no profile configured; using the default http://localhost:8000` as a warning.
A `--profile` name that is neither saved nor backed by `TESTLOOKUP_URL` or
`TESTLOOKUP_API_KEY` is an error (exit 2) that lists the saved profiles:
`Profile 'x' does not exist. Known profiles: ...`. `auth login --profile x`
still creates it, and an unsaved name still selects the environment variables
when one of them is set.

`doctor` checks, in order, that a server URL is resolved, that the server
answers `GET /health/version` (and reports its version and build), and that the
credentials are accepted (an authenticated `GET /api/v1/projects`). It exits 1
only when a check fails outright; a reachable server with no credentials is a
warning, so it also works as a CI preflight. `health` reports the server's own
view of its dependencies (`GET /health/ready`) and exits non-zero unless the
status is `ready`.

## Configuration

| Setting | Where it comes from |
|---|---|
| Profile name | `--profile <name>` on a command, else `TESTLOOKUP_PROFILE`, else the `active_profile` file written by `auth login`, else `default` |
| Saved profiles | `profiles.json` in the per-user config directory: `~/.config/testlookup/` on Linux, `~/Library/Application Support/testlookup/` on macOS, `%LOCALAPPDATA%\testlookup\testlookup\` on Windows. Written owner-only (0600) on POSIX. |
| Server URL | The saved profile's `url`. If the selected profile is not saved: `TESTLOOKUP_URL` (also accepted: `TESTLOOKUP_ENDPOINT`), default `http://localhost:8000` |
| Credentials | The saved profile's tokens (from `auth login`) or API key (from `auth login --api-key` or `init`). If the selected profile is not saved: `TESTLOOKUP_API_KEY` (sent as `X-API-Key`; also accepted: `TESTLOOKUP_TOKEN`); without it, requests are unauthenticated |
| Project | `--project`, else `TESTLOOKUP_PROJECT`. `upload` then uses the profile's default project (saved by `init`). `ci-verdict --project` and `release evidence --project` assert a project and do not read the variable |
| Build, branch, commit (`upload`) | `--build`, `--branch`, `--commit`, else `TESTLOOKUP_BUILD`, `TESTLOOKUP_BRANCH`, `TESTLOOKUP_COMMIT`, else the CI system's variables, else git (see [CI context and commit ranges](#ci-context-and-commit-ranges)) |

`TESTLOOKUP_ENDPOINT` and `TESTLOOKUP_TOKEN` are the names the reporters use.
The CLI reads them so one set of variables serves both. `TESTLOOKUP_URL` and
`TESTLOOKUP_API_KEY` win when both names are set. `TESTLOOKUP_TOKEN` is read as
the reporters read it: a value that starts with `qai_` is an API key, any
other value is sent as a bearer token. `testlookup --help` and `testlookup
auth --help` end with an Environment section that lists these variables.

Resolution is all-or-nothing per profile: when the selected profile name exists
in `profiles.json`, the CLI uses it and ignores `TESTLOOKUP_URL` and
`TESTLOOKUP_API_KEY`. The environment variables are the fallback for a profile
name that has not been saved, which is the normal case on a CI runner. On a
machine that already has a saved `default` profile, select an unsaved name (for
example `TESTLOOKUP_PROFILE=env`) to use the environment variables instead.
When a saved profile is used while `TESTLOOKUP_API_KEY` or `TESTLOOKUP_URL` is
set, the CLI prints one warning on stderr naming the ignored variables (stdout,
and so `-o json`, is unchanged).
There is no global `--url` option; `auth login --url` sets the URL of the
profile it saves.

`auth logout` ends the session on the server (`POST /api/v1/auth/logout`, which
also revokes the user's refresh tokens), then removes the stored access token,
refresh token and API key from the profile and keeps its URL. It prints what it
removed. If the server cannot be reached, the stored credentials are still
removed and a warning says the session stays valid on the server until it
expires. Removing a stored API key does not revoke it: use `keys revoke` for
that. For a profile that is not saved (credentials from `TESTLOOKUP_API_KEY`),
`auth logout` changes nothing and says so.

## Command reference

Every group and command has `--help`, for example `testlookup upload file
--help`. Every option has a help line, and the help of every command ends with
examples that can be copied.

| Group | Subcommands | Purpose |
|---|---|---|
| `init` | (top-level command) | First set-up: check a server address and an API key, choose a default project, save a profile (see [First run](#first-run)) |
| `auth` | `login`, `logout`, `whoami`, `profiles list`, `profiles use <name>`, `profiles delete <name>` | Log in with username and password (saves a JWT profile; `--password-stdin` for scripts) or save an API key (`--api-key`), end the session and remove the stored credentials, show the active profile; list, switch and delete the saved profiles |
| `doctor` | (none; run `testlookup doctor`) | One-shot setup check: profile, server reachability and build, credentials |
| `health` | (none; run `testlookup health`) | Server readiness from `GET /health/ready`, with per-dependency detail |
| `projects` | `list`, `get <project-id>`, `export <project>`, `import <zip>` | List accessible projects, show one project; export a project's settings and test catalog as a signed ZIP (QA lead), import one as a NEW project (admin) (see [Exporting and importing a project](#exporting-and-importing-a-project)) |
| `runs` | `list`, `get <run-id>`, `timing <run-id>` | List runs from the last 30 days (`--days N`, `--days 0` for all time; `--project`, `--status`, `--page`, `--size`), with the window in the table title; show one run; how long a run took and where the time went (see [Execution time](#execution-time)) |
| `tests` | `list <run-id>`, `get <run-id> <test-id>` | The test results inside one run (authored test cases are `cases`). List a run's test cases (`--status`, `--suite`, `--page`, `--size`); show one test case, with `--show-steps` to summarise its step tree |
| `search` | (none; run `testlookup search "<query>"`) | Global search across tests, runs, suites, defects and more (`--types`, `--project`) |
| `intelligence` | `show <run-id>`, `refresh <run-id>` | Run intelligence summary (status, pass rate, release recommendation, executive summary); force a refresh. `intelligence history <run-id>` still works as another name of `ai-history`: help no longer lists it, and it prints one note on stderr naming `ai-history` |
| `ai-history` | (top-level command; `ai-history <run-id>`) | A run's stored AI analysis versions, and the diff of two (`--diff 1..latest`) (see [AI history](#ai-history)) |
| `compare-ai` | (top-level command; `compare-ai <run-id>`) | A run's AI analysis against the previous run's (same suite and branch, or `--baseline`); `--fail-on-verdict-regression` for CI (see [AI history](#ai-history)) |
| `deep` | `start`, `status`, `clusters`, `findings` (each takes `<run-id>`) | The deep analysis of a run: queue it, check its pipeline status, list failure clusters and findings. The Investigator agent is `investigations` |
| `reports` | `pdf <run-id>`, `share <run-id>` | Download a PDF report (`--out-file`, `--layout executive\|engineering`); create a time-limited share link (`--expires` 1-30 days) |
| `reviews` | `list <project-id>`, `accept <review-id>`, `reject <review-id>` | Human review of AI-generated reports (not code reviews): list the queue (`--state`, `--limit`), accept (`--notes`), reject (`--reason`, `--notes`) |
| `analytics` | `trends`, `chart`, `execution` | The chart data the UI draws, as a table, CSV or JSON (see [Chart data](#chart-data)); a project's execution time per suite and its duration regressions (see [Execution time](#execution-time)) |
| `keys` | `create`, `list`, `revoke <key-id>` | Create a personal API key (`--name`), list keys, revoke one (`--yes` skips the prompt) |
| `upload` | `<path>`, `file <path>`, `dir <directory>`, `change` | Upload one report file, or every `.xml`, `.json` and `.trx` file in a directory; a bare path chooses `file` or `dir` by what the path is (see [Uploading results](#uploading-results)). `change` reports a pull request |
| `ci-verdict` | (top-level command) | Quarantine-aware CI gate: exit 0 when every failure in a run is quarantined (see [Gating CI with ci-verdict](#gating-ci-with-ci-verdict)) |
| `compliance-pack` | `verify <zip>`, `list <release>`, `generate <release>`, `download <release> --out-file <zip>` | Verify a downloaded compliance pack offline: every file against its manifest and the Ed25519 signature (`--public-key`, `--manifest-sha256`, `--require-signature`, `--json`; see [Verifying a compliance pack](#verifying-a-compliance-pack)); list, build (QA lead) and download a release's packs (`--pack` for one id; default the newest) |
| `audit` | `verify`, `verify-export <file>` | Compare the deployment's audit records with their signed checkpoints (administrator); check a downloaded audit trail offline (see [Checking the audit records](#checking-the-audit-records)) |
| `release` | `gate <release>`, `evidence <release>`, `list` | The release's gate verdict as a CI exit code (`--evaluate`, `--fail-on`, `--fail-open`, `--json`; see [Gating a release](#gating-a-release)); advisory evidence for one build as JSON (see [Advisory release evidence](#advisory-release-evidence)); releases with their standing verdict |
| `quarantine` | `list`, `approve <id>`, `reject <id>`, `release <id>` | The Flaky › Quarantine queue; approve (`--reason`, `--days`), reject, release early (`--reason`) — QA lead |
| `defects` | `jira preview`, `jira create` | Preview or file a failure signature (`--fingerprint` or `--cluster`) as a Jira issue (`--target webhook` emits the outbound event instead) |
| `investigations` | `start <run-id>`, `list`, `show <id>` | The Investigator agent: start it on a run, a project's list, one investigation's cause and confidence. Failure clusters and findings are `deep` |
| `activity` | `list`, `show <event-id>`, `types`, `export --out-file <file>` | A project's activity ledger, newest first, as on its Activity tab (`--since 7d`, `--category`, `--event`, `--release`, `--all` follows the cursor; a page with more says so); one event's before/after diff; the event vocabulary; CSV / NDJSON export (QA lead) |
| `cases` | `list`, `get <id>`, `history <id>`, `export --out-file <file>`, `create`, `update <id>`, `import <file>` | A project's authored test cases from Test Management. Reading: the list (`--status`, `--type`, `--priority`, `--suite`, `--search`, `--owner`, `--automation`, `--requirement`, `--ai-generated`, `--include-archived`; `--all` reads every page, and a page with more says so); one case with its steps (a `TC-` short id resolves with `--project`); its saved versions; the export as a workbook, CSV or JSON (`--format`), or every saved version (`--history`) (see [Test cases](#test-cases)). Writing: create a draft, change a case, and add or update cases from a file (see [Writing test cases](#writing-test-cases)) |
| `plans` | `list`, `export <plan> --out-file <file>`, `run create <plan>` | A project's test plans with their result counts, and one plan's results as a workbook or CSV: one row per item with the case, the version run, the result, the tester, the date, the notes and the duration (see [Test plans](#test-plans)). `run create` starts a run of a plan, one for each `--environment` (see [Running a test plan](#running-a-test-plan)) |
| `results` | `record` | Record the result of one test case in a test plan run: a status, or a result for each step, with notes and a duration (see [Running a test plan](#running-a-test-plan)) |

## Common tasks

```bash
# Upload results after a test run (--project takes the project id or its name)
testlookup upload results.xml --wait        # project from TESTLOOKUP_PROJECT or the profile; build, branch, commit from CI or git
testlookup upload file results.xml --project "$PROJECT_ID" --build "$BUILD_ID" --wait
testlookup upload file results.xml --project "Payment Service" --build "$BUILD_ID" --wait

# Gate the job on real failures only
testlookup ci-verdict --run "$RUN_ID" --project "$PROJECT_ID"

# Look around
testlookup projects list
testlookup runs list --project "$PROJECT_ID" --status FAILED
testlookup tests list "$RUN_ID" --status FAILED
testlookup tests get "$RUN_ID" "$TEST_ID" --show-steps
testlookup cases list --project "$PROJECT_ID" --status draft --status review_requested
testlookup search "connection reset"
testlookup intelligence show "$RUN_ID"

# Human review of AI reports (accept and reject need `auth login`)
testlookup reviews list "$PROJECT_ID"
testlookup reviews accept "$REVIEW_ID" --notes "checked against the logs"
testlookup reviews reject "$REVIEW_ID" --reason unsupported_claim

# Reports
testlookup reports pdf "$RUN_ID" --out-file run-report.pdf --layout engineering
testlookup reports share "$RUN_ID" --expires 14
```

## Report a pull request from CI

Use `testlookup upload change --project "$TESTLOOKUP_PROJECT_ID"` (the project id or its name; `TESTLOOKUP_PROJECT` is read when the option is left out) with a project key and local PR history. The command sends a build report and leaves the pipeline running if collection or delivery fails. See [CI setup and examples](../user-guide/build-reported-changes.md) for exclusions, limits and supported CI variables.

## Uploading results

`testlookup upload file <path>` sends one report to `POST /api/v1/ingest/file`.
`testlookup upload dir <directory>` does the same for every `.xml`, `.json` and
`.trx` file directly in that directory (not recursive), one ingestion job per
file, and exits 1 if any file fails. `testlookup upload <path>` is either of
the two: a file goes to `upload file`, a directory to `upload dir`. A path that
does not exist is reported as such (exit 2).

When the project or the build cannot be found, one message names every missing
value with its option and its variable, and nothing is sent (exit 2).

| Option | Meaning |
|---|---|
| `-p`, `--project` | Project id or name. Default: `TESTLOOKUP_PROJECT`, then the profile's default project. A name is looked up first; a name no project has stops the command before any file is sent |
| `-b`, `--build` | Build number or identifier. Default: `TESTLOOKUP_BUILD`, then the CI system's build number, then the first 8 characters of the git commit. A detected build is printed on stderr (`Using build 512 (GITHUB_RUN_NUMBER), ...`) |
| `--branch`, `--commit` | Git branch and commit SHA. Default: `TESTLOOKUP_BRANCH` / `TESTLOOKUP_COMMIT`, then the CI system's variables, then git |
| `--release` | Release name |
| `-f`, `--format` | `auto` (default, detected from content), `junit`, `testng`, `allure`, `cypress`, `playwright`, `pytest`, `robot`, `cucumber`, `nunit`, `trx`, `xunit`. An unknown value is rejected before any request. |
| `--ci-provider`, `--repo`, `--pr-number`, `--ci-actor`, `--ci-run-url` | Override the auto-detected CI context |
| `--commit-range-base <ref>` | Pin the base of the collected commit range |
| `--no-commit-range` | Do not collect the commit range from local git. Branch, commit and build are then not read from git either (the CI system's variables still are) |
| `--environment <text>` | The environment the run executed against (`staging`, `prod`, ...); shown on the run and in its configuration drift |
| `--executed-at <ISO 8601>` | When the tests ran (`2026-11-20T23:10:00Z`, `2026-11-20T23:10:00+01:00` or `2026-11-20`; a time without a zone is UTC), sent as the `executed_at` form field. Charts and time windows then place the run on that day instead of the upload day, which matters for a backfill or a report uploaded the morning after. Checked before anything is sent: a value that is not ISO 8601, in the future, or more than 365 days ago (which the server would replace with the upload time) is a usage error (exit 2) |
| `--run-context-root <path>` | Directory whose lockfiles are hashed into the run context (default: the working directory) |
| `--runtime <KEY=VERSION>` | A runtime the tests ran on, e.g. `--runtime java=21.0.2`; repeatable. Beats `TESTLOOKUP_RUNTIME` per key |
| `--image-digest <NAME=sha256:...>` | An image the tests ran in, with its 64-hex digest; repeatable. Replaces `TESTLOOKUP_IMAGE_DIGESTS` |
| `--no-run-context` | Send no run context at all (same as `TESTLOOKUP_RUN_CONTEXT=0`) |
| `--no-ai` | Skip the AI analysis, the suite comparison and the automatic Investigator run of the uploaded run (sends `run_ai=false`) |
| `--wait` / `--no-wait` | Wait until the server has ingested the report and exit non-zero if it refuses it (over the result cap, unparseable, empty). When the upload carried a commit range, it also prints what became of it: `Commit range: stored`, or a warning when the server cut it, could not read it or failed to save it (the results are ingested either way). Default `--no-wait`: the command returns once the upload is accepted. |
| `--wait-timeout <seconds>` | How long `--wait` waits (default 600; for `upload dir` one budget covers every file) |
| `--idempotency-key <key>` | `upload file` only. Reuse the same key with the same account, project, file and metadata after an uncertain response on a receipt-aware server. Accepts 1–128 ASCII letters/digits or `_.:-`, starting with a letter/digit. A key is generated once per upload when omitted. |
| `--profile`, `-o`/`--output` | Profile to use; `table`, `json` or `yaml` output |

Admission 429 responses and 503 responses without an upload receipt retry with
the same key, honouring `Retry-After` (otherwise backing off from 0.5 s), within
five minutes. A 503 carrying an original task/run receipt switches to polling
that task and never sends a second upload. Confirmation polling stays within
the remaining five-minute budget and, with `--wait`, its shorter wait timeout.
If still pending, the command exits nonzero and JSON/YAML retains the original
IDs and state. A terminal processing failure also exits nonzero.

When the HTTP response is lost entirely, the CLI makes no automatic replay. Its
diagnostic includes the generated key. On a receipt-aware server, rerun
`upload file` with `--idempotency-key` and identical file/options to recover that
invocation. Keep the chosen key for that report when retrying from CI. Changed
content with the same key returns 409. A new independent upload uses a new key.
Older servers may ignore this optional header, so check any known receipt
before manually submitting again. See [upload recovery](../docs/operations/upload-client-recovery.md).

An ordinary 202 acceptance preserves the default `--no-wait` behavior. The
accepted upload's JSON carries `run_id` and `task_id`:

```bash
RUN_ID=$(testlookup upload file results.xml -p "$PROJECT_ID" -b "$BUILD_ID" --wait -o json | jq -r '.run_id')
```

### What an upload prints

With `-o json` or `-o yaml`, stdout is exactly one document and every other
line goes to stderr, for `upload file` and for `upload dir`:

- `upload file` prints one object: the server's answer (`status`, `run_id`,
  `task_id`, `total_results`; with `--wait` also `state` and `result`).
- `upload dir` prints one list with an object for each accepted file. Each
  object carries the same fields plus `file`, the file's name. The list is `[]`
  when no file was accepted. The summary line (`Uploaded 3/3 files (0 errors)`)
  is on stderr in these modes.

```bash
testlookup upload dir reports/ -p "$PROJECT_ID" -b "$BUILD_ID" --wait -o json \
  | jq -r '.[] | "\(.file) \(.run_id)"'
```

In table mode `upload dir` draws one table with a row for each file: file, run
id, status and tests. A file that was not accepted is a row too.

**Where to look next.** Set `TESTLOOKUP_WEB_URL` to the address people open
TestLookup at (for example `https://testlookup.example.com`) and each upload
prints `Open the run: <address>/runs/<run id>`; JSON and YAML carry it as
`run_url`. Without it the CLI prints the next command instead:
`Next: testlookup runs get <run id>`. The API address is not used for this,
because the web address is often a different one.

**Without `--wait`** the command returns as soon as the server has accepted the
file. Nothing has been read at that point, so a report the server cannot parse
still exits 0. The CLI says so on stderr and names `--wait` as the option that
fails the job on a bad file. The default stays `--no-wait`.

**With `--wait`** one line on stderr says what is being waited for and for how
long. On a terminal a progress line shows the state and the seconds waited; in
a CI log, where stderr is not a terminal, nothing more is printed until the
end. The command then ends with a sentence such as `3 tests: 2 passed, 1
failed.` (on stderr in JSON and YAML modes, where the counts are also in
`result`).

**A refused upload** (400, 409, 413, 422 and the rest) prints the server's
reason as a sentence, one line for each rejected field, and the request id,
the same way every other command does.

## Gating CI with ci-verdict

`testlookup ci-verdict <run-id>` (or `--run <run-id>`, the older spelling,
which still works; two different ids are a usage error) fetches the run's `FAILED` and `BROKEN`
test cases and the project's quarantine manifest
(`GET /api/v1/projects/{project_id}/quarantine/manifest`), then splits the
failures into real and quarantined. A failure counts as quarantined when its
fingerprint (`sha256(class_name::test_name)[:16]`, recomputed by the CLI)
matches a manifest entry, or, failing that, when its exact
`(test_name, suite_name)` pair does. It does not read the release-gate
verdict (GO / NO_GO); `testlookup intelligence show <run-id>` prints the run's
release recommendation, and the MCP `check_run_release_readiness` tool returns
the full decision. For a whole project, the MCP `check_release_readiness` tool
states the verdict `/overview` shows (GREEN / AMBER / RED, decided by the
server from the project's release-gate policy, with the hard caps that fired as
blockers, or "Pending" when the window has no executions); given a
`release_id`, it returns that release's stored gate decision
(`GET /api/v1/releases/{id}/gate`) and its blocking reasons.

| Option | Meaning |
|---|---|
| `--run <run-id>` | Run to judge (required) |
| `-p`, `--project <id or name>` | Assert the stored run belongs to this project. A name no project has is exit 2 (`project_not_found`), with or without `--fail-open` |
| `--strict` | Exit 1 on any failure, quarantined ones included |
| `--fail-open` | On an API or network error, exit 0 with a warning instead of 2. It does not apply to a run that is still in progress or empty |
| `--timeout-seconds N` | Wait up to N seconds for execution and durable result projection, polling up to every 5 s. Default 0 does not wait: a run that is still in progress exits 2 |
| `--allow-partial` | Judge the run as it is now, even when it is still in progress or holds zero tests |
| `--profile`, `-o`/`--output` | Profile to use; `table` or `json` (the full partition) |

The authorized run supplies the project ID. If an older server omits it, pass
`--project`; the CLI looks for the exact run ID in the authorized, all-time
run list for that project before reading its quarantine manifest.

For a closed live run, the run detail's `result_projection` reports whether
committed test rows match all outcome counters, along with the persisted
total, failed and broken counts. This excludes buffered rows and synthesized
ingestion-gap markers. A missing or incomplete projection blocks the verdict,
including with `--fail-open` or `--allow-partial`. Older batch servers can
supply authoritative failed and broken counts; an older live server or an
unknown origin requires the projection-aware server. With `-o json`, scope,
projection and wait refusals return `verdict: unavailable`, a stable `reason`
and `exit_code: 2`. Complete verdicts keep their existing JSON fields.

| Exit code | Meaning |
|---|---|
| `0` | No real failures; quarantined failures do not block (also: an infrastructure error with `--fail-open`) |
| `1` | At least one real (non-quarantined) failure, or any failure with `--strict` |
| `2` | API or network error, or the run was still in progress after `--timeout-seconds`. Fails closed by default. Also: the run is still in progress and no `--timeout-seconds` was given, or the run holds zero tests (nothing was ingested); pass `--allow-partial` to judge such a run anyway |

A run that is still in progress has no failed tests yet, and a run with zero
tests has nothing to judge, so neither counts as a pass. In a pipeline, upload
with `--wait` or give `ci-verdict` a `--timeout-seconds`.

CI recipes for GitHub Actions, Jenkins and GitLab are in
[Flaky tests](../user-guide/flaky-tests.md#gating-ci-on-real-failures-only-testlookup-ci-verdict).

## Chart data

```bash
testlookup analytics trends --project "$PROJECT_ID" --release "$RELEASE_ID" --suite checkout --days 90
testlookup analytics trends --project "$PROJECT_ID" --by suite -o csv > pass-rate-by-suite.csv
testlookup analytics chart --metric duration_p95 --group-by week --group-by environment -o json
```

`analytics trends` is `--metric pass_rate` per UTC day by default; `--by
<dimension>` adds one series per value (the 7 largest plus "other", unless
`--top-n` says otherwise). `analytics chart` takes any `--metric` over one or
two `--group-by` dimensions. Both take `--project` (omit it for every project
you can read), `--days` (default 30, 1-365) and `--top-n`. `--release` and
`--suite` repeat (OR within each, AND across); a release is a UUID or
`unattributed`, and an unreadable release refuses the whole request (exit 4).
Both read `GET /api/v1/analytics/chart-data`, the endpoint MCP's
`get_chart_data` reads too.

`--output` (`-o`; `--format` still works) is `table`, `json`, `yaml` or `csv`. `csv` writes
the UI export's layout (scope as `# Label,value` lines, a gap as an empty cell,
never 0) as UTF-8 with `\n` line ends and no BOM; `table` draws a sparkline per
series. The UI's Trends page draws its catalogue charts from the same endpoint,
but its pass-rate trend card reads `/metrics/trends`, which counts every run
that touched a suite whole, so under `--suite` that card and these commands
differ. The server allows 120 chart-data requests a minute per user.

## Jenkins pilot upload

Bind `TESTLOOKUP_URL` and a Jenkins-managed project-bound
`TESTLOOKUP_API_KEY` in the upload step. Select a dedicated unsaved CLI profile,
or an isolated job config directory, so a saved profile cannot override the
job's endpoint and credential. Set `TL_CI_PROFILE` to the chosen unsaved name.
Use a key unique to the job, build and report within the project, and retain
the same key and original input bytes for an uncertain retry. For a
human-initiated analysis pilot, pass `--no-ai` so this upload only intakes results.

```bash
testlookup upload file results.xml --project "$TL_PROJECT_ID" \
  --build "$BUILD_NUMBER" --commit "$GIT_COMMIT" --environment "$TL_ENVIRONMENT" \
  --idempotency-key "$TL_UPLOAD_KEY" --profile "$TL_CI_PROFILE" --wait --no-ai --output json
```

Run the upload after collecting the report, including when tests fail. Keep the
producer result and the upload step result separate in Jenkins. A successful
upload means TestLookup ingested the report. The stored release gate is read
separately. With a pending receipt, poll the existing task. When the submission
response was lost, a receipt-aware server can resume it with the same account,
project, metadata, file and key. Record any unresolved upload alongside the
original test result.

## Execution time

```bash
testlookup runs timing "$RUN_ID"                         # KPI line, suites, the 10 slowest tests, regressions
testlookup runs timing "$RUN_ID" --slowest 25 --json     # the REST body
testlookup runs timing "$RUN_ID" --fail-on-regression    # CI: exit 7 when the run got slower
testlookup analytics execution --project "$PROJECT_ID" --days 30 --branch main --suite checkout
```

`runs timing` reads `GET /api/v1/runs/{run_id}/timing` and prints a line such
as `Wall clock 9.0 s · Test time 17.4 s · Parallelism 1.9×`: the wall clock is
how long the run took on the clock, the test time is the sum of the test
durations, and parallelism is their ratio. Then the setup / test body /
teardown totals, the suites, the slowest `--slowest` tests (default 10, 1-100)
against their duration baselines, and the run's duration regressions (tests
slower than their baseline, suites slower than their history).

`analytics execution` reads `GET /api/v1/analytics/execution-metrics`, the
endpoint the UI's Trends > Execution time and MCP's `get_execution_metrics`
read. It needs `--project` and takes `--days` (default 30, compared with the
window of the same length before it), `--branch`, `--top` (1-100) and the
repeatable `--release` and `--suite`. It prints the totals, wall clock and
test time p50/p95 per suite with their change, the suite and test duration
regressions, and the slowest tests by p95.

A figure the test report did not carry is `not reported` (or `-` in a table),
never 0: a JUnit file has no timestamps, so a JUnit run has a test time but no
wall clock. A block the server could not judge prints its reason ("not enough
history (4 of 10)"). Both commands take `--json` (or `-o json`) for the REST
body. Slowness never changes the exit code unless you pass
`--fail-on-regression`, which exits `7` when the run has at least one
duration regression and `0` otherwise, including when the run could not be
judged (that is printed as a warning). The per-test CSV is the API's
`GET /api/v1/runs/{run_id}/timing.csv` (the Timing tab's Export CSV).

## AI history

Every AI analysis of a run is kept as a version (a re-analysis no longer
overwrites the last one), and a run's analysis can be compared with the
previous run's:

```bash
testlookup ai-history "$RUN_ID"                       # one row per stored version
testlookup ai-history "$RUN_ID" --diff 1..latest      # what changed between two versions
testlookup compare-ai "$RUN_ID" --fail-on-verdict-regression   # CI: exit 8 when the AI verdict got worse
```

`compare-ai` picks the previous run of the same primary suite on the same
branch (`--baseline <run-id>` overrides it) and prints the verdict change, new
and resolved root causes and the tests whose AI category changed. Without a
reachable LLM the summary is the deterministic one, and it says so.
`--fail-on-verdict-regression` exits `8` only when the verdict got worse; a
comparison it cannot judge prints a warning and exits `0`. Both commands take
`--json` (or `-o json`) for the REST body.

## Checking the audit records

```bash
testlookup audit verify                                                  # the records in the database
testlookup audit verify-export test-management-audit.json --public-key key.pem   # a file, on this computer
```

`audit verify` asks the deployment to compare all audit records with their signed checkpoints and waits for the
answer (`--timeout`, 1800 seconds by default). It needs an administrator. It prints one line for each table and names
each period in which a record was changed, removed or added; `--json` prints the answer as JSON. The deployment makes
checkpoints only with `AUDIT_SEAL_ENABLED=true`.

`audit verify-export` checks the JSON file from **Test Management › Audit log › Export**. It sends no request. With
`--public-key`, the key that verifies the deployment's compliance packs, it also checks who wrote the file. A CSV
export has nothing to check it against, so export JSON for this.

| Exit code | Meaning |
| --- | --- |
| `0` | Everything matches |
| `1` | Something was changed, removed or added |
| `2` | There is no answer: the check did not finish, there are no checkpoints yet, or the file cannot be read |
| `3`, `4`, `6` | Not signed in, not allowed, or the time was up |

## Verifying a compliance pack

A compliance pack generated since W11 carries `signature.json`: an Ed25519
signature by the deployment's key over the SHA-256 of `manifest.json`, the
pack id and the key id. `compliance-pack verify` checks a downloaded pack with
no server and no network: it reads the ZIP and the deployment's public key
(the PEM from `GET /api/v1/compliance-packs/signing-keys`, the release panel's
**Public key** button, or one a reviewer was given out of band).

```bash
testlookup compliance-pack verify pack.zip --public-key testlookup-compliance-k-1a2b3c4d5e6f7a8b.pem
testlookup compliance-pack verify pack.zip --public-key key.pem --manifest-sha256 "$RECORDED_SHA256"
testlookup compliance-pack verify pack.zip --public-key key.pem --require-signature   # an unsigned pack fails
testlookup compliance-pack verify pack.zip --json                                      # the verification as JSON
```

It checks every file the manifest lists against its SHA-256, refuses any file
the manifest does not list (except `signature.json`), compares the manifest
with `--manifest-sha256` when given (the digest recorded when the pack was
generated, shown in the app and in the download's `X-Manifest-Sha256`
header), and verifies the signature with `--public-key`. It prints one line,
for example `OK: signature valid (key k-1a2b3c4d5e6f7a8b), 12/12 files match`
or `TAMPERED: decision.json does not match the manifest` (one line per file
that does not match).

| Option | Meaning |
|---|---|
| `--public-key <pem>` | The deployment's Ed25519 public key. Without it the files are checked and the signature is not (`signature not checked`, exit 0) |
| `--manifest-sha256 <hex>` | The manifest digest recorded at generation; a different manifest is tampered |
| `--require-signature` | An unsigned pack exits 1. Needs `--public-key`, which already refuses an unsigned pack; with this flag `--allow-unsigned` cannot accept it |
| `--allow-unsigned` | With `--public-key`, accept a pack that carries no signature (one generated before packs were signed). Without it such a pack exits 1, because a signed pack with its signature removed looks the same |
| `--json` | Print the verification as JSON |

| Exit code | Meaning |
|---|---|
| `0` | Verified: every file matches and the signature is valid; or no `--public-key` was given, so the signature was not checked; or the pack is unsigned and `--allow-unsigned` was given (tamper-evident only) |
| `1` | Tampered: a file does not match or is not listed, the manifest does not match `--manifest-sha256`, the signature is invalid, or the pack is signed by another key than `--public-key` (both key ids are printed); with `--public-key`, also an unsigned pack, unless `--allow-unsigned` is given |
| `2` | The input could not be read (not a ZIP, a missing file, a key that is not an Ed25519 PEM), or a usage error |

What a valid signature proves: the deployment's key signed this exact
manifest. The private key is stored encrypted beside the deployment's data, so
it defends against storage-only tampering, not against an actor holding both
the database and `APP_SECRET_KEY`; keep the public key and the recorded digests
off-host for that. The command needs the `cryptography` package (a dependency
of the CLI since W11).

## Exporting and importing a project

`testlookup projects export <project> [-o FILE] [--force] [--no-wait] [--timeout 600]` exports a project's
**settings and test catalog** (suites, managed test cases and their versions, plans, strategies, releases,
gates, policies, integration settings, cadences, workflow definitions and agent configs) as one signed ZIP —
the same file the Project data page downloads. `<project>` is the project's id, name or slug. The command starts
the export (QA lead or admin; a running export of the same project is followed, not restarted), polls it every
2 seconds, then streams the archive to `FILE` (default `./<slug>-settings-catalog-<YYYYMMDD-HHMM>.zip`); an
existing file is never overwritten without `--force`. `--no-wait` prints the job id instead.

Members, API keys and secrets are never in the archive: integration secrets stay on the server and typed
secrets are redacted.

**Run history (0.4.0).** `--history [--days 30|90|365|all] [--max-runs N]` adds the run history of the window
(default 90 days, at most 2000 runs, newest first): runs, test results, AI analyses and their versions, failure
clusters, release decisions and gate history, stored documents (raw Allure results, HTTP exchanges, live events,
run summaries, AI versions, decision reports) and the attachments under each run's result-file prefix, copied byte
for byte and **unscanned** (text rows and documents are scrubbed of secrets). Runs still in progress and AI
pipelines still running are skipped; raw report uploads and pipeline scratch files never travel. The archive
may then be up to 2 GB; the default file name becomes `./<slug>-project-data-<YYYYMMDD-HHMM>.zip`,
the default `--timeout` 10800 seconds, and the success line reads `Exported <name>: <runs> runs, <rows> rows,
<documents> documents, <attachments> attachments (<size>)`. Without `--history` the request carries no body and
the archive is exactly the catalog export above. An older TestLookup that does not read the archive's format
refuses it and says to upgrade first.

`testlookup projects import FILE [--name NAME] [--new-copy] [--no-wait] [--timeout 10800]` creates a **new**
project from an export (admin; nothing is ever merged into an existing project). The file is checked locally
first — a missing file, an empty file, a file over 2 GB or one that is not a ZIP is refused without a request.
A file up to 50 MB is sent in one request; a larger one is sent in **parts of 32 MB** (one part read from disk at
a time, each with its SHA-256 in `X-Part-Sha256`) and then completed. An interrupted upload resumes: re-running
the same command finds the open upload and sends only the parts it lacks (`Resuming upload: 7 of 12 parts already
received`). The default name is
`<source> (imported)`, then `(imported 2)` …; `--name` picks one (refused when an active project already has it).
Re-running the same command with the same file and name creates **one** project — the second run prints
`Already imported as <name>` — because the request carries a deterministic `client_token` (a UUID derived from
the file's SHA-256 and the name); `--new-copy` makes a deliberate second copy. When the import finishes the CLI
prints the new project's name and id, the rows inserted per table, and every skipped / cleared / switched-off
line. An imported project sends nothing: webhooks, team channels, code-host integrations and notification rules
arrive switched off, run cadences arrive paused for 90 days, and authorship maps to people with the same username
here (otherwise it is cleared). A history import keeps every original timestamp, triggers nothing (no AI
analysis, notification, webhook or gate), pauses the new project's retention purge for 90 days and queues one
search rebuild; the CLI adds the history block — runs and their date range, test results, stored documents per
collection, attachments, anything not imported and why, the retention pause, how many imported runs are from the
last 7 days (an all-projects digest can list them) and whether search is being rebuilt. A refusal (a tampered or
newer archive, an invalid row or document, a part sent twice with different content) prints the server's
sentence and exits `1`.

```bash
testlookup projects export "Payment Service" --history --days all --out-file payment-history.zip
testlookup projects import payment-history.zip                # parts of 32 MB when over 50 MB; re-run to resume
testlookup projects export "Payment Service" --out-file payment-service.zip
testlookup projects import payment-service.zip                # -> Payment Service (imported)
testlookup projects import payment-service.zip                # -> Already imported as Payment Service (imported)
testlookup projects import payment-service.zip --new-copy     # -> Payment Service (imported 2)
```

## Test cases

`testlookup cases` reads and writes the authored test cases on the Test Management page (the `tests` group is
a run's results). It calls the routes the page calls, so it lists the same cases in the same order, newest
first. `--project` (an id or the exact name) is required on `list` and `export`, because a non-admin who names
no project gets an empty list.

```bash
# Drafts and review requests in one suite; -o json or -o yaml for every field and the full ids
testlookup cases list --project "Checkout Service" --status draft --status review_requested --suite checkout
# Every case, in pages of 200 (stops after 50 pages, and says so)
testlookup cases list --project "Checkout Service" --all -o json > cases.json
# One case with its steps, by the short id the UI prints; then its saved versions
testlookup cases get TC-1A2B3C --project "Checkout Service"
testlookup cases history TC-1A2B3C --project "Checkout Service"
# The Excel workbook the page's Export button downloads
testlookup cases export --project "Checkout Service" --priority P0 --out-file checkout-cases.xlsx
# The AI-generated drafts of one suite
testlookup cases export --project "Checkout Service" --suite checkout --status draft --ai-generated --out-file ai-drafts.xlsx
# The lossless export, which the import reads back: xlsx-v2, csv or json
testlookup cases export --project "Checkout Service" --format json --out-file checkout-cases.json
# Every saved version of the approved cases: what changed, who, when (QA lead)
testlookup cases export --project "Checkout Service" --status approved --history --out-file checkout-history.csv
# More than 10,000 cases: a server job writes the file, the command waits for it and downloads it
testlookup cases export --project "Checkout Service" --format csv --background --out-file all-cases.csv
```

- `list` takes the list's filters: `--status`, `--type` and `--priority` (repeat them for several; `P0`-`P3`
  are accepted), `--suite`, `--search` (title, description, tags, a `TC-` id prefix or a requirement key),
  `--owner me|<user-id>`, `--automation automated|not_automated`, `--requirement`, `--ai-generated` and
  `--include-archived`. `--suite` takes the suite's exact name, in any capitals. `--ai-generated` lists only the
  cases marked as AI-generated and `--no-ai-generated` only the others; with neither, both are listed.
  Without `--status`, deprecated and archived cases are left out. `--page` and `--size` (1-200, default 25)
  read one page; a page with more prints `N shown of M, more cases — pass --all, or --page K`.
- `get` and `history` take the case id, or the `TC-` short id with `--project`. A short id is looked up in the
  project's cases (archived ones included) and must match exactly one case id; none or several exits `2` and
  lists the candidates. A deprecated case needs its full id.
- `export` takes the same filters as `list` (`--status`, `--type`, `--priority`, `--suite`, `--search`,
  `--owner`, `--automation`, `--requirement`, `--ai-generated`), also with `--history` and `--background`. It has
  no `--include-archived`, because its default differs from `list`: without `--status` the file holds every
  status, deprecated and archived included. An older server's exports ignore `--suite` and `--ai-generated`
  without an error and write every suite, so update the server before you rely on them.
- `export --format` picks the file: `xlsx` is the workbook the page has always exported, with one expected
  result per case. `xlsx-v2`, `csv` and `json` are the lossless export: every step's action and expected result,
  the test data and the parameters (a masked value is never written), which `Import` reads back. With no
  `--format` the file's extension decides: `.csv` and `.json` mean that format, anything else the `xlsx` workbook.
- `export --history` writes one row per saved version of the selected cases instead of the cases: the version,
  when it was saved, the fields that changed, who changed it, where the change came from and its summary. It
  takes `--format csv|xlsx|json` (default `csv`, or by the file's extension) and the same filters. The server
  asks for QA lead. A selection of more than 50,000 versions is exported in the background (next item).
- `export --background` exports through a server job instead of one request: for more than 10,000 cases, or
  more than 50,000 versions with `--history`. The command starts the job, reads it every two seconds, then
  streams the file to `--output` and prints the row count. `--timeout` is how long it waits (default 1800
  seconds; exit `6` when it passes, and running the same command again keeps waiting for the same export).
  It writes `xlsx-v2`, `csv` or `json` (`csv`, `xlsx` or `json` with `--history`), not the plain `xlsx`
  workbook, and at most 100,000 rows. Without the flag, `export` switches to the job by itself when the
  server answers that the selection is too large, and says so. One export of a project runs at a time per
  person: if one with another kind, format or filters is already in progress, the command exits `1` and names
  what differs, and never saves that export's file as yours. The file is kept on the server for 24 hours. With
  an API key, starting a background export needs the `project:write` scope (a `project:read` key can use only
  the direct export). `--history` is a QA-lead export: a key limited to one project exports the history of that
  project and of no other, and a key with a scope list needs `project:admin` for it.
- A refusal exits with the codes below: `4` for a project or case you cannot read (or a project name that
  matches none or several), `5` for no such case, `2` for an unknown status or priority.

### Writing test cases

`create`, `update` and `import` use the routes the page uses, so the project's own fields, its required fields and
its review rules apply. Each prints what was saved and exits `0`, or prints the server's reason and exits with
another code, so a pipeline stops at the first refusal.

```bash
# A new case is always a draft. One --step for each step, with its expected result after "=>"
testlookup cases create --project "Checkout Service" --title "Refund a card payment" \
  --step "Open the order => The order opens" --step "Choose Refund => The money goes back" \
  --priority P1 --suite checkout --tag smoke
# Change one field and say why
testlookup cases update TC-1A2B3C --project "Checkout Service" --priority P2 --summary "Rarely used"
# Edit a case as a file: get it, change it, send it back
testlookup cases get TC-1A2B3C --project "Checkout Service" -o json > case.json
testlookup cases update TC-1A2B3C --project "Checkout Service" --file case.json
# Check a file, then add its cases; --update also changes the ones the file names by their ID
testlookup cases import cases.csv --project "Checkout Service" --dry-run
testlookup cases import cases.csv --project "Checkout Service" --update
# A file with its own column names and words
testlookup cases import old-tool.csv --project "Checkout Service" --dry-run \
  --map "Case name=Title" --map "Reviewer=" --map-value "Priority:Must have=high"
testlookup cases import old-tool.csv --project "Checkout Service" --mapping "Old tool"
# The scenarios of a Gherkin feature file, or of every feature file in a folder
testlookup cases import features/checkout.feature --project "Checkout Service" --dry-run
testlookup cases import features/ --project "Checkout Service" --update
# A TestRail export (Export to XML); --update when the export is imported again
testlookup cases import testrail-export.xml --project "Checkout Service" --dry-run
testlookup cases import testrail-export.xml --project "Checkout Service" --update --map "Assigned To=Owner"
# A Zephyr Scale export (Export to XML), read the same way
testlookup cases import zephyr-scale-export.xml --project "Checkout Service" --dry-run
# Xray's tests (Jira's Export, XML on a list of issues) and a qTest workbook (Test Case Detail report, unzipped)
testlookup cases import xray-export.xml --project "Checkout Service" --dry-run
testlookup cases import qtest-export.xlsx --project "Checkout Service" --update
```

- **`create`** takes `--title`, `--objective`, `--description`, `--preconditions`, `--step`, `--expected-result`,
  `--test-data`, `--type`, `--priority`, `--severity`, `--feature-area`, `--suite`, `--tag` and `--duration`, or a
  JSON object from `--file` (`-` reads standard input). An option wins over the same field of the file. `--file`
  also takes what has no option of its own, such as the folder and the project's own fields.
- **`update`** reads the case, sends only the fields that differ and says which version they were based on. If
  nothing differs it saves nothing. If somebody saved the case since, the server refuses the edit (exit `1`):
  a file from `cases get` carries the version it was read at, and `--expected-version` states one by hand.
- An edit never changes the status. Review requests, approvals, status changes and deleting stay on the page.
- **`--file`** also takes `external_ref`, the case's ID in another system, such as `testrail:C1234`. `cases get`
  prints it.
- **`import`** reads the `.csv`, `.xlsx` or Gherkin `.feature` file, the `.xml` export of TestRail, Zephyr Scale or Xray,
  or the `.xlsx` export of qTest, that the page's **Import** reads, or a folder or `.zip` of feature files. It checks the whole file first. If a row cannot be saved it lists the rows with their reasons, imports nothing and exits `2`;
  `--partial` imports the others. A case the project already has is skipped. With `--update`, a row whose **ID**
  names a case changes that case if its **Version** is still the current one, and `--dry-run` prints the old and the
  new value of each field that would change.
- **`import --map "Column in the file=TestLookup column"`** imports a column under another name, and `--map "Column="`
  leaves it out. **`--map-value "Priority:Must have=high"`** says what a priority or a type of the file means.
  **`--mapping NAME`** uses a mapping that was saved on the Test cases page; `--map` and `--map-value` win over it.
  Without a title column the command lists the columns of the file and exits `2`.
- **A `.feature` file** gives a test case for each scenario, and the messages name the line a scenario starts on.
  **A folder** sends every `.feature` file in it, also the ones in folders inside it, as one `.zip`; hidden folders
  and `node_modules` are left out, and a link is not followed. A `.zip` of feature files is sent as it is. The messages then name the file and
  the line, and a file that cannot be read is one row that is not imported. A scenario that was imported before is
  skipped; with `--update` it updates its test case, and what the file cannot say stays (priority, owner, status,
  the expected results of the steps). A renamed scenario is added as a new test case. The `--map` options have
  nothing to map. A feature file can be at most 5 MB, and the files of one import 20 MB together.
- **A TestRail `.xml` export** (TestRail's **Export to XML**) gives a test case for each case. The command says what
  TestRail's columns were read as: `TestRail ID` as External Ref (`testrail:C3863`), `Section` as Folder path (as
  Suite in a project without folders), `Steps` as Steps JSON, `Mission` as Objective, `Goals` as Description and
  `References` as Requirements. It lists the columns it did not import, such as `Assigned To`, `Estimate` and the
  TestRail project's own fields (`Field: ...`); `--map` imports one, and `--map-value` says what a priority means
  that TestLookup does not know. A case that was imported before is skipped; with `--update` it updates its test
  case, found by its TestRail ID, in the columns the file has. No **ID** or **Version** column is needed. TestRail's
  CSV and Excel exports are ordinary spreadsheets: import them with `--map`.
- **A Zephyr Scale `.xml` export** (**Export to XML** on the list of test cases; the product is now called Zephyr)
  gives a test case for each case, and the command says that it took the file for one. It reads `Key` as External
  Ref (`zephyr-scale:SHOP-T12`), `Name` as Title, `Folder` as Folder path (as Suite in a project without folders),
  `Component` as Feature Area, `Labels` as Tags, `Coverage` (the issue keys) as Requirements, `Precondition` as
  Preconditions and `Steps` as Steps JSON. The data of the steps is the case's Test Data, a line for each step. The
  priority `Normal` is read as medium, and the command says so; `--map-value "Priority:Normal=low"` reads it as
  something else. Formatted text is brought over as plain text, and a picture in it is left out with a note on the
  row. Not imported unless `--map` names them: `Owner (Zephyr Scale)` (a Jira user, who is seldom a TestLookup
  user), the project's own fields (`Field: ...`) and every other element of a case, each a column of its own.
  `--update` finds a case again by its key. The Excel export has a row for each step: use the XML export.
- **Xray's tests** are Jira issues: search for them in Jira Server or Data Center and choose **Export**, **XML**. The
  command says whose tests the file holds (`Xray`, `Zephyr Squad`, or `Jira`). It reads `Key` as External Ref
  (`jira:SHOP-12`), `Summary` as Title, `Test Repository Path` as Folder path (as Suite in a project without folders),
  `Test Type` as Type, `Component` as Feature Area, `Labels` as Tags, `Coverage` (the issues the test is linked to as
  **tests**) as Requirements and `Steps` as Steps JSON. Jira's priorities are read as TestLookup's (`Highest` and
  `Blocker` as critical, `Major` as high, `Minor`, `Trivial` and `Lowest` as low), and the command says so. Issues that
  are not tests are left out and counted. Not imported unless `--map` names them: `Assignee` and `Reporter` (the
  username, where the file has one; `--map "Assignee=Owner"` works when it is a username or e-mail address here),
  `Environment`, the versions, the other links and Jira's own fields (`Field: ...`). Xray for Jira Cloud keeps the steps
  outside the issue, so its tests are imported without steps. `--update` finds a test again by its key.
- **A qTest workbook** is the `.xlsx` of qTest Manager's **Test Case Detail** report. qTest downloads it in a `.zip`:
  unzip it first, and save an `.xls` file as `.xlsx`. A case is several rows there, one for each step; the command reads
  them as one case and names a case by its sheet and row (`MD-2 Homepage, row 5`). It reads `Id` as External Ref
  (`qtest:TC-7`), `Name` as Title, the module of the sheet as Folder path (as Suite in a project without folders),
  `Precondition` as Preconditions and the step rows as Steps JSON. The priority `Urgent` is read as critical and
  `Undecided` as medium. Not imported unless `--map` names them: `Assigned To`, `Attachments`, `Version (qTest)` and
  the qTest project's own fields (`Field: ...`). `--update` finds a case again by its qTest ID. Any other workbook is
  read as before: its first sheet, a row for each case.
- A file above 2,000 rows or 5 MB, or feature files above 1 MB together, is **imported in the background**, up to 50,000 rows and 50 MB: the command says so,
  waits for the check and the import (`--timeout`, 1800 seconds) and prints the same result. `--background` does it for
  a smaller file. If the time is up during the import, the command exits `6` and the import goes on; **Import** on the
  Test cases page lists it. A QA lead can undo an import there.
- **`import --apply-status`** also gives each case the status in the file's **Status** column, for a move from another
  tool. It needs an administrator. Nobody is recorded as the approver. A case that is in review keeps its status.
- With an API key that has scopes, writing needs `testcase:write` (or `project:write`), and `project:read`
  beside it, because the commands look the project and the case up first.

## Test plans

`testlookup plans` reads the project's test plans and starts their runs. `list` prints them newest first with their result
counts (`--status` narrows it; `-o json` or `-o yaml` for every field). `export` writes one plan's results as
data, where the page's Word and PDF exports are the plan as a document: one row per item with the case, its
current version and the version that was run, the result, the tester, the date, the notes and the duration.

```bash
testlookup plans list --project "Checkout Service"
# By id, or by the plan's exact name with --project; .csv writes CSV, anything else the workbook
testlookup plans export "Release 4.2 smoke" --project "Checkout Service" --out-file smoke-results.xlsx
testlookup plans export 7c1d2e3f-0000-4000-8000-000000000001 --format csv --out-file smoke-results.csv
```

A plan name that matches no plan, or several, exits `2` and lists the candidates with their ids. A plan in a
project you cannot read exits `4`; no such plan exits `5`.

### Running a test plan

`plans run create` starts a run of a plan: a copy of its test cases, each at its pinned version, that keeps its own
results. `results record` records the result of one test case in it.

```bash
# One run for each environment; -o json prints the ids for the next step
testlookup plans run create "Sprint 42" --project "Checkout Service" --build "$GIT_COMMIT" -e Chrome -e Safari
# A result for the whole case, in a run named by its id
testlookup results record --run 5e5b9005-8223-48f9-afcf-4d4227138e27 --case TC-1A2B3C --status passed --duration 3
# Results step by step, in the plan's newest run; the note goes after the second colon
testlookup results record --plan "Sprint 42" --project "Checkout Service" --case TC-1A2B3C \
  --step 1:passed --step "2:failed:The page was empty"
```

- `run create` takes `--name`, `--build`, `--release` and `--environment` (`-e`, a name or an id, repeat it for
  several). A tester or a role above starts a run and records results.
- `record` takes `passed`, `failed`, `blocked` or `skipped`. With steps and no `--status`, the result follows from
  the steps. If a step failed and `--status` says something else, `--notes` has to say why. Recording again adds a
  result; the earlier ones stay.
- `--plan` means the plan's newest run. If that run is closed, start a new one.
- With an API key that has scopes, both commands need `testplan:execute` (or `project:write`) and `project:read`.
  That key cannot change a test case, close a run or change a plan.

## Release names

Every `--release` and `<release>` takes a release id, `unattributed` (analytics), or the release's exact
**name**, then its exact **version**, case-insensitively; every `--project` takes an id or the project's exact
name. Names are not unique, so a name that matches several releases (or none) exits `4` and lists the
candidates with their ids (or the closest names) — the CLI never picks one.

## Gating a release

`testlookup release gate <release> [--project <name>]` prints the release's stored verdict (the one on its
release page: verdict, pass rate, evidence, blockers) and exits with a stable code, so a pipeline can block on it:

| Code | Meaning |
|---|---|
| `0` | `GO`, or `CONDITIONAL_GO` (unless `--fail-on CONDITIONAL_GO`) |
| `1` | `NO_GO` (or `CONDITIONAL_GO` with `--fail-on CONDITIONAL_GO`) |
| `3` | No verdict to act on: `NOT_EVALUATED` (not enough evidence) or never evaluated |
| `2` | Infrastructure error: network, 5xx, authentication, permission, an unknown or ambiguous release name. Fails closed; `--fail-open` exits `0` with a warning instead |

`--evaluate` records a fresh verdict first (QA lead or a project API key); it then appears in the release's
gate history. `--json` prints `{release_id, gate}`.

```yaml
# GitHub Actions
- name: Release gate
  run: testlookup release gate "2026.10" --project "Checkout Service" --evaluate --fail-on NO_GO
  env:
    TESTLOOKUP_URL: ${{ secrets.TESTLOOKUP_URL }}
    TESTLOOKUP_API_KEY: ${{ secrets.TESTLOOKUP_API_KEY }}
```

```yaml
# GitLab CI
release-gate:
  script:
    - testlookup release gate "2026.10" --project "Checkout Service" --fail-on NO_GO
```

## Advisory release evidence

`testlookup release evidence <release>` compares the release's stored gate decision with the runs that decision names, for one build. It only reads: it never evaluates the gate and adds nothing to the gate history.

```bash
testlookup release evidence "2026.12" --project "Checkout" \
  --commit 1234567890abcdef1234567890abcdef12345678 --environment ci \
  --suite checkout --suite payment --max-age-hours 24
```

`<release>` is an id, a name or a version. These options are all required: `--project` / `-p` (the project that owns the release, by id or exact name), `--commit` (the build's full Git commit hash, 40 or 64 hex characters), `--environment` (the execution environment the upload sent; compared exactly, case included), `--suite` (a suite the build is expected to have run; repeat it, 1 to 100 names) and `--max-age-hours` (how old the decision and its runs may be, 1 to 8760). `--profile` is optional.

It always prints JSON (`schema_version` 1) and exits `0` when the read succeeded, whatever the `status`, so read `status` in the pipeline. Errors use the exit codes in [Output and exit codes](#output-and-exit-codes).

| `status` | Meaning |
|---|---|
| `never_evaluated` | The release has no stored gate decision; `decision` is `null` |
| `insufficient` | The stored verdict is `NOT_EVALUATED`, or the decision names no usable set of runs |
| `review_required` | A decision exists and `issues` lists what does not match, for example `commit_mismatch`, `environment_mismatch`, `stale_run`, `stale_decision`, `required_suites_unproven` |
| `observed_match` | The runs the decision names match the commit and environment, are inside the age limit, and every expected suite has measured results |

`suites` gives each expected suite a `status` (`observed`, `missing`, `unknown`, `skipped_or_quarantined` or `unmeasured`) with its counts, and `matching_run_ids` lists the runs that matched. To block a pipeline on the verdict itself, use `release gate`.

## Output and exit codes

Every command that prints data takes `-o`/`--output` with `table` (default),
`json` or `yaml`, in any letter case, and `--json` as the shortcut for
`-o json`. Any other value is a usage error (exit 2) before a request is made.
`analytics trends` and `analytics chart` also take `csv`. `release evidence`
prints JSON by default. Six commands print a confirmation and have no
`--output`: `init`, `auth login`, `auth logout`, `auth profiles use`, `auth
profiles delete` and `upload change`. Errors, warnings and notes go to stderr,
so `-o json | jq` sees only the JSON document.

The commands that write a file (`reports pdf`, `projects export`, `activity
export`, `compliance-pack download`, `cases export`, `plans export`) name it
with `--out-file`. With `-o json` or `-o yaml` they print what they wrote as
one document (`file`, `bytes` and more).

Older spellings still work and print one `Note:` line on stderr; stdout and the
exit code are the same as before:

| Older spelling | Use |
|---|---|
| `--format table\|json\|yaml` for the output format | `--output` (`-o`) |
| `-o <file>` / `--output <file>` on the six commands that write a file | `--out-file <file>` |
| `reports pdf --out <file>` | `--out-file <file>` |

On those six commands a `-o` value that is not `table`, `json` or `yaml` is
taken as the file. `--format` remains the option for the format of a FILE:
the report format on `upload`, and the file format on `cases export`, `plans
export` and `activity export`.

Commands that show AI-generated reports (`intelligence show`) print the
report's review state and the AI disclaimer to stderr. `unknown` means the
server sent no review status: treat the report as an unreviewed draft.

Apart from `ci-verdict`, `release gate`, `compliance-pack verify` and `audit` (above), failures map to stable exit codes:

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | General error, server error (including 429), unreachable server, or a failed check (`doctor`, `health`, `upload dir`) |
| `2` | Validation error (HTTP 400/422), a command-line usage error, a server URL without `http://` or `https://`, or a `--profile` that does not exist |
| `3` | Authentication failed (HTTP 401), or `auth whoami` when not signed in |
| `4` | Permission denied (HTTP 403) |
| `5` | Not found (HTTP 404), or a project name no project has on `upload file`, `upload dir`, `runs list`, `search`, `projects get` and `reviews list` |
| `6` | Timed out (HTTP 408/504, or a client-side timeout) |
| `7` | `runs timing --fail-on-regression` only: the run has duration regressions |
| `8` | `compare-ai --fail-on-verdict-regression` only: the AI verdict got worse than the baseline's |

**Projects by name.** Every `--project` option, and the project argument of
`projects get` and `reviews list`, takes the project id or its exact name
(letter case and surrounding spaces do not matter). An id is used as it is; a
name costs one extra `GET /api/v1/projects`. A name no project has ends the
command with `Project 'X' not found. Run 'testlookup projects list'.` before
anything else is sent. When two projects share the name, the message lists
their ids and asks for one. An API key that may not list projects has to pass
the id. The `release`, `cases`, `plans`, `results`, `activity`, `analytics`,
`compliance-pack`, `quarantine`, `defects` and `investigations` commands keep
exit 4 for an unknown name, as before; `ci-verdict` exits 2, and `upload
change` prints the reason and exits 0, because it never fails a build.

## CI context and commit ranges

`upload` detects CI context from the standard environment variables of GitHub
Actions, GitLab CI, Jenkins, Azure DevOps, CircleCI and Bitbucket Pipelines:
the provider, repository, pull or merge request number, actor and run URL.
Precedence, lowest first: detection, then the `TESTLOOKUP_CI_PROVIDER`,
`TESTLOOKUP_CI_REPO`, `TESTLOOKUP_PR_NUMBER`, `TESTLOOKUP_CI_ACTOR` and
`TESTLOOKUP_CI_RUN_URL` environment variables, then the matching options.

The build number, branch and commit are detected too when they are not given
(`--build` / `TESTLOOKUP_BUILD`, `--branch` / `TESTLOOKUP_BRANCH`, `--commit` /
`TESTLOOKUP_COMMIT`). First the variables of the CI system that was detected:

| CI system | Build | Branch | Commit |
|---|---|---|---|
| GitHub Actions | `GITHUB_RUN_NUMBER` | `GITHUB_HEAD_REF` on a pull request, else `GITHUB_REF` (not for a tag) | the pull request's head commit from the event file, else `GITHUB_SHA` |
| GitLab CI | `CI_PIPELINE_IID`, else `CI_PIPELINE_ID` | `CI_MERGE_REQUEST_SOURCE_BRANCH_NAME`, else `CI_COMMIT_BRANCH` | `CI_COMMIT_SHA` |
| Jenkins | `BUILD_NUMBER` | `CHANGE_BRANCH`, else `BRANCH_NAME`, else `GIT_BRANCH` | `GIT_COMMIT` |
| Azure DevOps | `BUILD_BUILDNUMBER` | `SYSTEM_PULLREQUEST_SOURCEBRANCH`, else `BUILD_SOURCEBRANCH` | `SYSTEM_PULLREQUEST_SOURCECOMMITID`, else `BUILD_SOURCEVERSION` |
| CircleCI | `CIRCLE_BUILD_NUM` | `CIRCLE_BRANCH` | `CIRCLE_SHA1` |
| Bitbucket Pipelines | `BITBUCKET_BUILD_NUMBER` | `BITBUCKET_BRANCH` | `BITBUCKET_COMMIT` |

Then local git, for what is still missing: the branch checked out, the commit
at `HEAD`, and the first 8 characters of that commit as the build. Git is not
asked with `--no-commit-range` or `TESTLOOKUP_COMMIT_RANGE=0`. To send a run
without a branch or a commit from a CI job, unset the CI system's variables
for that step; there is no option that turns the detection off.

`upload` also collects the commit range (base..`HEAD`, up to 100 commits with
their changed files) from local git, so failures can be attributed to the
commits that plausibly caused them. Pin the base with `--commit-range-base` or
`TESTLOOKUP_COMMIT_RANGE_BASE`; turn collection off with `--no-commit-range` or
`TESTLOOKUP_COMMIT_RANGE=0`. Both detection and collection are best-effort and
never fail an upload. See
[Getting results in](../user-guide/getting-results-in.md#commit-range-who-changed-what)
for base selection and the shallow-clone caveat.

## Run context (configuration drift)

Since 0.2.0 `upload` sends a **run context** beside the file, so the run page's
**Changes** tab can say *Configuration drift: poetry.lock changed · java 21.0.1
→ 21.0.2* against the baseline build. Nothing is fetched over the network; the
CLI collects it once per command (`upload dir` stamps every file with the same
one):

- **Dependency fingerprints**: the sha256 of the raw bytes of each lockfile
  directly in `--run-context-root` (else `TESTLOOKUP_RUN_CONTEXT_ROOT`, else the
  working directory) — `poetry.lock`, `package-lock.json`, `yarn.lock`,
  `pnpm-lock.yaml`, `requirements.txt`, `pom.xml`, `build.gradle`, `go.sum`,
  `Cargo.lock`, `Gemfile.lock` and the rest of the list in
  [the client README](../client/README.md#run-context-runtime-and-dependency-drift).
  No directory walk; regular files of at most 50 MB.
- **Runtime**: `testlookup-cli` (this CLI's version) plus what you state with
  `--runtime KEY=VERSION` or `TESTLOOKUP_RUNTIME=java=21.0.2,node=20.11.1`. The
  CLI never records its own Python: it is not the runtime your tests ran on.
- **Images**: `--image-digest NAME=sha256:<64 hex>` or `TESTLOOKUP_IMAGE_DIGESTS`.
- **Environment**: only `TZ`, `LANG`, `LC_ALL`, `PYTHONHASHSEED`, `NODE_ENV`,
  `ImageOS`, `ImageVersion`, `RUNNER_OS`, `RUNNER_ARCH`, `CI_RUNNER_VERSION`,
  `CI_SERVER_VERSION` and `BUILD_IMAGE`; a token-shaped value is sent as
  `[REDACTED]`, a `user:password@` URL loses its password, each value is cut to
  200 characters.

A `--runtime` / `--image-digest` entry that is not `KEY=VALUE` with a valid
name and version is named in a warning and left out. If the server refuses the
context (an older server with a different allowlist), the upload is sent again
without it, once, with a warning: results are never lost to metadata. Turn it
off with `--no-run-context` or `TESTLOOKUP_RUN_CONTEXT=0`.

`--environment` labels the run (two uploads with `--environment staging` and
`--environment prod` show `environment staging → prod` as drift), and `--no-ai`
uploads without the AI analysis — a CI job that wants no AI cost.

## Backend error request IDs

HTTP failures include `[request_id=<id>]` in stderr when the response carries a
valid `X-Request-ID`. The ID accepts 1–128 ASCII letters, digits or `._:-`.
Malformed, duplicate and missing headers add no metadata. After authentication
or shedding retries, the final response supplies the failure's ID. A connection
failure without a response has no backend ID.

Successful response bodies and exit codes stay compatible. `doctor --output
json` adds an optional `request_id` to a failed check. Failed or uncertain upload
output can also carry this optional field beside its original task/run receipt.
An upload poll timeout identifies its most recent HTTP poll response when that
response provided a valid ID. This ID identifies the status request, and the
task/run IDs identify the asynchronous processing.

Give support the request ID, approximate time and operation. The reference OTLP
log exporter stores its SHA-256 ASCII digest as `request_id` metadata. Compute
that digest locally and filter it within the selected service, environment and
time range in [Loki](../docs/operations/log-storage.md); retain the existing site
and installation boundaries. Request IDs are diagnostic metadata and confer no
permissions.

## Further reading

- [CLI, SDKs and MCP server](../user-guide/cli-sdk-mcp.md): choosing between the CLI, the reporter SDKs and the MCP server
- [Getting results in](../user-guide/getting-results-in.md#3-cli): the CLI in CI pipelines

## Tests

```bash
python -m pytest cli/tests    # from the repository root
```
