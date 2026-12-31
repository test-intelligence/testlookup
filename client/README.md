# TestLookup reporters (client SDKs)

Reporters stream test results to a TestLookup server while the tests run, so a run shows up on **Runs → Live** (`/live`) as it executes and lands on Runs, Failures and Trends when it finishes. If you only need to upload a report file after the run, use the CLI (`testlookup upload file`, see [cli/README.md](../cli/README.md)) or `POST /api/v1/ingest/file` instead.

| Reporter | Directory | Hooks into | Docs |
|---|---|---|---|
| Python | `client/` (this directory) | pytest plugin, Robot Framework listener, `LiveStream`, `TestLookupReporter` | this page |
| Java | [client/java](java/README.md) | TestNG listener, JUnit 5 extension | [client/java/README.md](java/README.md) |
| JavaScript / TypeScript | [client/js](js/README.md) | Jest reporter, Mocha reporter, Playwright reporter, Vitest reporter, Cypress plugin (per spec), Cucumber JS formatter | [client/js/README.md](js/README.md) |
| Go | [client/go](go/README.md) | Go `testing` helpers | [client/go/README.md](go/README.md) |

None of the reporters is published to a package registry yet (PyPI, Maven Central, npm): install them from a clone of [github.com/test-intelligence/testlookup](https://github.com/test-intelligence/testlookup). The Go module is the exception: `go get` fetches it straight from this repository (see [client/go](go/README.md#module-and-install)). Runnable sample projects are in [client/examples](examples/README.md). The reporters do not share one configuration mechanism: [Setting names](#setting-names) below lists the name of each setting in every reporter, and [user-guide/cli-sdk-mcp.md](../user-guide/cli-sdk-mcp.md#configuration-discovery-per-sdk) compares where each reporter looks.

## Credentials

Two kinds of credential reach the streaming API, and the Python reporter has a class for each:

| Class | Credential | Header | Server endpoints |
|---|---|---|---|
| `LiveStream` (recommended) | A **project-scoped API key** with the `stream:write` scope (or no scopes) | `X-API-Key` | `POST /api/v1/stream/ingest`; the server derives the project from the key and creates the session on the first batch |
| `TestLookupReporter`, and the pytest plugin built on it | An API key, or a JWT access token (`/api/v1/auth/login`) | `X-API-Key` (key) or `Authorization: Bearer` (token) | `POST /api/v1/stream/sessions`, `/stream/events/batch`, `DELETE /stream/sessions/{id}` |

The token and the key resolve as a pair, the same way in every bundled reporter: one passed explicitly (argument or command-line option) wins; otherwise the first source holding either one wins, environment variables before the configuration file; within one source the API key wins. A value that starts with `qai_` is always sent as an API key, whichever option carries it.

The reporters need a project key ([which key for which client](../frontend/src/content/guide/administration.md#api-keys)). An ADMIN creates one under **Admin → Project → Streaming API keys** (`/settings/api-keys`; the dialog that shows the new key also offers a ready-made `testlookup.properties` block), or with `POST /api/v1/keys` and a `project_id`. Keys start with `qai_` and are shown once. See [docs/api/README.md](../docs/api/README.md#credential-types) for scopes and expiry.

## Setting names

One table for all four reporters, taken from their source. Use the recommended name; the older names keep working. An empty variable counts as not set. Where both variables for one setting are set, the recommended one wins.

| Setting | Recommended variable | `testlookup.properties` key | YAML key | Also accepted (older names) | Where a reporter differs |
|---|---|---|---|---|---|
| Server address | `TESTLOOKUP_ENDPOINT` | `testlookup.endpoint` | `server.url` | `TESTLOOKUP_URL`, `testlookup.url` (all four) | **Python:** `--testlookup-url`, `base_url=`, Robot `url=`. **JS:** option `baseUrl` (Jest, programmatic client), `testlookupUrl` (Mocha, Playwright, Vitest, Cypress, Cucumber). **Java:** `-Dtestlookup.endpoint` or `-Dtestlookup.url`; TestNG suite parameter `testlookup.url`; `Builder.baseUrl`. **Go:** `Config.BaseURL`; `New` and `NewFromEnv` read only `TESTLOOKUP_URL`; `LoadConfig()` reads both variables and the properties file |
| API key | `TESTLOOKUP_API_KEY` | `testlookup.api.key` | `auth.api_key` | `testlookup.api_key` (all four); `testlookup.apiKey` (JS, Java, Go; **not Python**) | **Python:** `--testlookup-api-key`, `api_key=`. **JS:** `apiKey` / `testlookupApiKey`. **Java:** `-Dtestlookup.api.key`, `-Dtestlookup.apiKey` or `-Dtestlookup.api-key`; TestNG suite parameter `testlookup.apiKey`; `Builder.apiKey`. **Go:** the client has no API-key setting (`LoadConfig()` returns the value, `Config` cannot take it); use a token |
| Token (JWT) | `TESTLOOKUP_TOKEN` | `testlookup.token` | `auth.token` | none | **Python:** `--testlookup-token`, `token=`. **JS:** `token` / `testlookupToken`. **Java:** `-Dtestlookup.token`; TestNG suite parameter `testlookup.token`; `Builder.token`. **Go:** `Config.Token` (the only credential) |
| Project | `TESTLOOKUP_PROJECT` | `testlookup.project` | `project.id` | `TESTLOOKUP_PROJECT_ID` (all four) | **Python:** `--testlookup-project`, `project_id=`, Robot `project=`; `LiveStream` takes the project from the key. **JS:** `projectId` / `testlookupProject`. **Java:** `-Dtestlookup.project` or `-Dtestlookup.projectId`; TestNG suite parameter `testlookup.projectId`; `Builder.projectId`. **Go:** `Config.ProjectID`; `New` and `NewFromEnv` read only `TESTLOOKUP_PROJECT_ID` |
| Build | `TESTLOOKUP_BUILD` | `testlookup.build` | `ci.build_number` | none | **Python:** `--testlookup-build`, `build_number=`; pytest default `pytest-<unix time>`. **JS:** `buildNumber` / `testlookupBuild`; default `<runner>-<ms>`. **Java:** `-Dtestlookup.build`, the same name as a TestNG suite parameter, `SessionOptions.buildNumber`; default `testng-<ms>` or `junit5-<ms>`. **Go:** `SessionOptions.BuildNumber`; `New` does not read the variable, and `SessionOptionsFromEnv()` reads `CI_BUILD_NUMBER`, `BUILD_NUMBER` or `GITHUB_RUN_NUMBER` instead |
| Branch | `TESTLOOKUP_BRANCH` | `testlookup.branch` | `ci.branch` | none | **Python:** `--testlookup-branch`, `branch=`. **JS:** `branch` / `testlookupBranch`. **Java:** `-Dtestlookup.branch`, TestNG suite parameter, `SessionOptions.branch`. **Go:** `SessionOptions.Branch`; `SessionOptionsFromEnv()` reads `CI_COMMIT_BRANCH`, `GIT_BRANCH` or `GITHUB_REF_NAME` instead |
| Commit | `TESTLOOKUP_COMMIT` | `testlookup.commit` | `ci.commit_hash` | none | **Python:** `commit_hash=` (no pytest option). **JS:** `commitHash` / `testlookupCommit`. **Java:** `-Dtestlookup.commit`, TestNG suite parameter, `SessionOptions.commitHash`. **Go:** `SessionOptions.CommitHash`; `SessionOptionsFromEnv()` reads `CI_COMMIT_SHA`, `GIT_COMMIT` or `GITHUB_SHA` instead |
| Environment (for example staging) | none | none | none | none | No reporter has this setting. Put the environment in the launch label (`TESTLOOKUP_LAUNCH`) or the build if you need it on the run |
| Enabled (on/off switch) | none | none | none | none | No reporter has a switch. A reporter is on when a server address, a credential and a project resolve, and off otherwise. To turn one off, leave those unset; for pytest, `-p no:testlookup` also works |

Notes:

- YAML is read by the Python, JS and Java reporters when a YAML parser is installed (PyYAML, the `yaml` package, `jackson-dataformat-yaml`; the Java `-all` jar bundles one), not by Go. A `testlookup.*` key written into a YAML file is not read; use the YAML key.
- Beyond this table, every reporter reads `TESTLOOKUP_LAUNCH`, `TESTLOOKUP_SUITE`, `TESTLOOKUP_RELEASE`, `TESTLOOKUP_FRAMEWORK` (in Go, the framework only through `LoadConfig()`) and the five CI-context variables. `TESTLOOKUP_CA_CERT`, `TESTLOOKUP_INSECURE` and `TESTLOOKUP_CAPTURE_HTTP` are read by Python and Java only. The commit-range and run-context variables and `TESTLOOKUP_STRICT` are read by Python only. The full Python list is under [Configuration](#configuration).
- The CLI reads `TESTLOOKUP_URL`, `TESTLOOKUP_API_KEY` and `TESTLOOKUP_PROFILE`. The first two mean the same in every reporter, so a job that runs the CLI and a reporter can set them once; no reporter reads `TESTLOOKUP_PROFILE`.
- The pytest plugin names a misspelt `TESTLOOKUP_*` variable or an unread config-file key in its header (see [What the plugin prints](#what-the-plugin-prints)). The JS, Java and Go reporters do not warn yet.

## Python

### Install (from source)

```bash
git clone https://github.com/test-intelligence/testlookup.git
pip install ./testlookup/client            # or: pip install -e ./testlookup/client while developing
pip install "./testlookup/client[yaml]"    # adds PyYAML, needed only for the legacy testlookup.yaml
```

The distribution is `testlookup-reporter` (Python 3.9 or newer, depends on `httpx`). It installs six modules, `testlookup_reporter`, `ci_context`, `commit_range`, `testlookup_robot_listener`, `run_context` and `http_capture`, and registers a pytest plugin through the `pytest11` entry point, so installing it is enough to make the plugin available.

### `LiveStream` (API key)

```python
import asyncio
from testlookup_reporter import LiveStream

async def main():
    async with LiveStream(
        base_url="https://testlookup.example.com",   # or testlookup.endpoint / TESTLOOKUP_ENDPOINT
        api_key="qai_your_api_key_here",              # or testlookup.api.key / TESTLOOKUP_API_KEY
        run_id="ci-build-42",                         # required: any stable id for this run
        launch_name="Smoke suite",
        build_number="42",
        branch="main",
    ) as stream:
        await stream.record("test_login", "PASSED", 120)
        await stream.record("test_logout", "FAILED", 340,
                            error="AssertionError: expected 200",
                            suite_name="auth", class_name="tests.test_auth")

asyncio.run(main())
```

- `record(test_name, status, duration_ms=0, *, suite_name, class_name, error, stack_trace, tags, metadata)`; status is `PASSED`, `FAILED`, `SKIPPED` or `BROKEN`. `log(message, level)` and `metric(name, value, unit)` send log lines and numeric metrics.
- Events are batched (50 events or 100 ms, whichever comes first; at most 1,000 per request) and retried with back-off; a 429 or 503 honours `Retry-After`. Each batch carries a client-generated `batch_id` reused on every retry, so the server de-duplicates a batch delivered twice.
- A heartbeat is sent after 30 s without events so a slow test does not look like a dead session.
- Leaving the `async with` block flushes the queue and posts a `run_complete` event, which finalises the run on the server. Call `await stream.close()` yourself if you do not use the context manager.

Other constructor options: `commit_hash`, `framework` (default `python`), `total_tests`, `machine_id`, `release_name`, `metadata`, the CI-context overrides (`ci_provider`, `ci_repo`, `pr_number`, `ci_actor`, `ci_run_url`), `commit_range_base`, `collect_commit_range`, `batch_size`, `batch_interval_ms`, `verify_ssl` (`True`, `False` or a CA bundle path).

### `TestLookupReporter` (session API)

```python
from testlookup_reporter import TestLookupReporter

reporter = TestLookupReporter(
    base_url="https://testlookup.example.com",
    api_key="qai_your_api_key_here",          # or token="<JWT access token>"
    project_id="<project UUID or name>",
)
async with reporter.session(build_number="build-42", branch="main") as session:
    await session.record("test_login", "PASSED", 120)
await reporter.aclose()
```

`session(...)` registers a live session, yields a `LiveSession` with the same `record` / `log` / `metric` methods, and closes the session on exit (`DELETE /stream/sessions/{id}`), which finalises the run on the server just as `LiveStream`'s `run_complete` does. It also accepts `commit_hash`, `total_tests`, `machine_id`, `launch_name`, `suite_name`, `release_name`, the CI-context fields and `commit_range`; any of build, branch, commit, launch, suite and release left out comes from configuration. Other constructor options: `framework` (default `testlookup.framework`, else `python`), `client_name`, `batch_size`, `batch_interval_ms`, `verify_ssl` (default from `testlookup.ca_cert_path` / `testlookup.insecure`), `commit_range_base`, `collect_commit_range`.

### pytest plugin

With the package installed, the plugin activates when it can resolve a server URL, a credential and a project, from command-line options or from configuration:

| Option | Environment variable | Meaning |
|---|---|---|
| `--testlookup-url` | `TESTLOOKUP_ENDPOINT` or `TESTLOOKUP_URL` | Server URL |
| `--testlookup-api-key` | `TESTLOOKUP_API_KEY` | API key (sent as `X-API-Key`) |
| `--testlookup-token` | `TESTLOOKUP_TOKEN` | JWT access token (sent as `Authorization: Bearer`; a `qai_` value is sent as an API key) |
| `--testlookup-project` | `TESTLOOKUP_PROJECT` or `TESTLOOKUP_PROJECT_ID` | Project UUID or name |
| `--testlookup-build` | `TESTLOOKUP_BUILD` | Build number (default `pytest-<unix time>`) |
| `--testlookup-branch` | `TESTLOOKUP_BRANCH` | Git branch |
| `--testlookup-launch` | `TESTLOOKUP_LAUNCH` | Launch label |
| `--testlookup-capture-http` | `TESTLOOKUP_CAPTURE_HTTP` | Send each test's HTTP exchanges (off by default; see [below](#capturing-http-exchanges---testlookup-capture-http)) |
| `--testlookup-strict` | `TESTLOOKUP_STRICT` | Exit non-zero when results were meant to be sent and were not (off by default; see [Strict mode](#strict-mode)) |

An option left unset falls back to its environment variable and then the configuration file, exactly as in the next section; commit, suite, release, framework (default `pytest`) and the TLS settings come from there too. The plugin reports each test as `PASSED`, `FAILED`, `SKIPPED` or `BROKEN` (a setup or teardown error), with the test file as the suite, and closes the session when pytest finishes.

#### What the plugin prints

The plugin adds one line under pytest's header and one closing line before pytest's own count, so a run says whether its results reached TestLookup. No line shows a key or a token; a password or query string in the server address is left out.

```text
testlookup: live reporting ON -> https://testlookup.example.com, project EverGreen, build build-42
...
testlookup: 120 results sent, 0 failed to send (run 7c9e6679-7425-40de-944b-e07fc1f90ae7)
```

| Situation | Header line | Closing line |
|---|---|---|
| Reporting works | `testlookup: live reporting ON -> <server address>, project <project>, build <build>` | `testlookup: <n> results sent, 0 failed to send (run <run id>)` |
| A setting is missing | `testlookup: reporting OFF: TESTLOOKUP_PROJECT is not set` (every missing one of `TESTLOOKUP_ENDPOINT`, `TESTLOOKUP_API_KEY`, `TESTLOOKUP_PROJECT` is listed) | none |
| The server cannot be reached | `testlookup: reporting OFF: the server at <server address> is unreachable. The tests run as normal.` | `testlookup: no results sent: the server at <server address> is unreachable. The test run itself was not affected.` |
| The server rejects the key or token | the same, with `rejected the API key or token (401)` | the same, with `rejected the API key or token (401)` |
| Another refusal | the same, with `refused the request (403)` or `answered HTTP <status>` | the same |
| Results lost during the run | the `ON` line | `testlookup: <n> results sent, <m> failed to send (run <run id>): <reason>. The test run itself was not affected.` |
| The reporter cannot start (for example `TESTLOOKUP_CA_CERT` names a missing file) | `testlookup: reporting OFF: the reporter could not start (<error type>)` | none |

- **Nothing configured, nothing printed.** A project that only has the package installed, with no `--testlookup-*` option, no reporter variable and no configuration file, gets no line at all. Variables of other TestLookup tools (`TESTLOOKUP_PROFILE`, `TESTLOOKUP_MCP_*` and so on) do not count.
- **`pytest -q`** shows no header, so an `OFF` line moves to the end of the run. `--no-summary` hides the closing line.
- **Misspelt settings.** A set variable whose name is close to a setting, such as `TESTLOOKUP_APIKEY`, gets its own line: `testlookup: unknown setting TESTLOOKUP_APIKEY (did you mean TESTLOOKUP_API_KEY?)`. So does a `testlookup.*` key in `testlookup.properties`, or a key in the YAML file, that the Python reporter does not read. A variable that resembles no setting is left alone, because the server and its other tools use many `TESTLOOKUP_*` names. At most five such lines are printed.
- The closing line gives the run id; the plugin does not know the run's web address, because the server does not send one.

#### Strict mode

By default a reporting problem never changes pytest's exit status. With strict mode on, a run that would have exited 0 exits **1** when it was meant to report and did not:

- reporting was on, and the session could not be started or any result failed to send; or
- reporting is off although a TestLookup option, variable or configuration file is present (the half-configured case, for example a misspelt variable).

A run whose tests failed keeps its own exit status. The closing line then ends with `Strict mode is on, so pytest exits with status 1.` Turn it on with `pytest --testlookup-strict`, `TESTLOOKUP_STRICT=1` (`1` / `true` / `yes` / `on`), `testlookup.strict=true` (`reporting.strict: true` in YAML), or in `pytest.ini`:

```ini
[pytest]
testlookup_strict = true
```

The ini option on its own does not make an unconfigured machine fail: a developer with no TestLookup setting at all still gets a normal run with no extra line.

### Robot Framework listener

`testlookup_robot_listener.py` (in the same ZIP) is a Listener API v3 listener on the same core:

```bash
robot --listener testlookup_robot_listener.TestLookupListener tests/
robot --listener "testlookup_robot_listener.TestLookupListener:project=<project-id>:url=https://testlookup.example.com" tests/
```

Arguments (`url`, `project`, `api_key`, `token`, `build`, `branch`, `launch`) win over `TESTLOOKUP_*` and the
config file. Each test is one result when it ends (PASS / FAIL / SKIP / NOT RUN -> PASSED / FAILED / SKIPPED),
its suite's long name as the suite. Robot Framework 5, 6 and 7.

### Configuration

Precedence, highest first: constructor arguments (or plugin options), then environment variables, then **one** configuration file, then built-in defaults.

**Configuration file.** The first file found in this order is read; the others are ignored:

1. `./testlookup.properties`
2. `./.testlookup/testlookup.properties`
3. `./testlookup.yaml`
4. `./.testlookup/config.yaml`
5. `~/.testlookup/testlookup.properties`
6. `~/.testlookup/config.yaml`

`testlookup.properties` is the preferred format (`key=value` or `key: value`, `#` and `!` comments). The YAML form is the legacy nested schema shown in [testlookup.yaml.example](testlookup.yaml.example) and is skipped unless PyYAML is installed.

```properties
testlookup.endpoint=https://testlookup.example.com
testlookup.api.key=qai_your_api_key_here
testlookup.project=<project UUID or name>
testlookup.launch=Smoke suite
```

**Keys and variables**

| Property | Environment variable | Used for |
|---|---|---|
| `testlookup.endpoint` (alias `testlookup.url`) | `TESTLOOKUP_ENDPOINT` (canonical) or `TESTLOOKUP_URL` (legacy); `TESTLOOKUP_ENDPOINT` wins if both are set | Server URL |
| `testlookup.api.key` (alias `testlookup.api_key`) | `TESTLOOKUP_API_KEY` | API key (`X-API-Key`) |
| `testlookup.token` | `TESTLOOKUP_TOKEN` | JWT access token (`Authorization: Bearer`) |
| `testlookup.project` | `TESTLOOKUP_PROJECT` (canonical) or `TESTLOOKUP_PROJECT_ID` (legacy) | Project UUID or name (`TestLookupReporter` and the plugin; `LiveStream` takes the project from the key) |
| `testlookup.launch` | `TESTLOOKUP_LAUNCH` | Launch label; also the suite fallback |
| `testlookup.suite` | `TESTLOOKUP_SUITE` | Default suite for records that name none |
| `testlookup.release` | `TESTLOOKUP_RELEASE` | Release of the run. Blank: the project's default release |
| `testlookup.build`, `testlookup.branch`, `testlookup.commit` | `TESTLOOKUP_BUILD`, `TESTLOOKUP_BRANCH`, `TESTLOOKUP_COMMIT` | CI metadata |
| `testlookup.framework` | `TESTLOOKUP_FRAMEWORK` | Framework label (default `python`; the pytest plugin's default is `pytest`) |
| `testlookup.ca_cert_path` | `TESTLOOKUP_CA_CERT` | CA bundle (file or directory) to verify the server's certificate with; only that CA is trusted |
| `testlookup.insecure` | `TESTLOOKUP_INSECURE` | `true` disables certificate verification (logs a warning; never in CI) |
| `testlookup.ci_provider`, `testlookup.ci_repo`, `testlookup.pr_number`, `testlookup.ci_actor`, `testlookup.ci_run_url` | `TESTLOOKUP_CI_PROVIDER`, `TESTLOOKUP_CI_REPO`, `TESTLOOKUP_PR_NUMBER`, `TESTLOOKUP_CI_ACTOR`, `TESTLOOKUP_CI_RUN_URL` | Override the detected CI context |
| `testlookup.commit_range`, `testlookup.commit_range_base` | `TESTLOOKUP_COMMIT_RANGE`, `TESTLOOKUP_COMMIT_RANGE_BASE` | Commit-range collection (see below) |
| `testlookup.run_context`, `testlookup.run_context_root` | `TESTLOOKUP_RUN_CONTEXT`, `TESTLOOKUP_RUN_CONTEXT_ROOT` | Run context on/off and the lockfile directory (see below) |
| — | `TESTLOOKUP_RUNTIME`, `TESTLOOKUP_IMAGE_DIGESTS` | Runtimes and image digests to record in the run context (see below) |
| `testlookup.capture_http` | `TESTLOOKUP_CAPTURE_HTTP` | pytest plugin only: send each test's HTTP exchanges (see below) |
| `testlookup.strict` | `TESTLOOKUP_STRICT` | pytest plugin only: [strict mode](#strict-mode) |

The YAML file uses nested keys instead of `testlookup.*`: `server.url`, `auth.api_key`, `auth.token`, `auth.ca_cert_path`, `auth.insecure`, `project.id`, `reporting.launch_name`, `reporting.suite_name`, `reporting.release_name`, `reporting.framework`, `reporting.capture_http`, `reporting.strict`, `ci.build_number`, `ci.branch`, `ci.commit_hash`, `ci.provider`, `ci.repo`, `ci.pr_number`, `ci.actor`, `ci.run_url`, `ci.collect_commit_range`, `ci.commit_range_base`, `ci.collect_run_context`, `ci.run_context_root`, `ci.runtime` and `ci.image_digests`. Three more keys exist only in YAML, for `TestLookupReporter`: `reporting.client_name` (default the host name), `reporting.batch_size` (default 50) and `reporting.batch_interval_ms` (default 100).

Every variable except the two marked pytest plugin only applies the same way to `TestLookupReporter`, the pytest plugin and `LiveStream` (except the token and project, which `LiveStream` does not use). The names for the main settings in the other reporters are in [Setting names](#setting-names). An empty environment variable counts as unset. Keep keys and tokens in environment variables or CI secrets rather than in a committed file.

### CI context and commit range

The reporter detects the CI provider, repository, pull/merge request number, actor and run URL from the standard variables of GitHub Actions, GitLab CI, Jenkins, Azure DevOps and CircleCI (`ci_context.py`); configuration and `TESTLOOKUP_CI_*` variables override detection, and explicit arguments override both. Branch, build number and commit are not detected by the reporter; set them yourself. The CLI's `upload` does detect them: it reads the build number, the branch and the commit from the same CI systems' variables, and from the local git checkout outside CI (see [CI context and commit ranges](../cli/README.md#ci-context-and-commit-ranges)).

It also collects the commit range (base..`HEAD`, up to 100 commits with their changed files) from the local git checkout (`commit_range.py`) so the server can attribute failures to commits. Pin the base with `commit_range_base=` / `TESTLOOKUP_COMMIT_RANGE_BASE`, or turn collection off with `collect_commit_range=False` / `TESTLOOKUP_COMMIT_RANGE=0`. Both are best-effort and never fail a run; a shallow clone yields a head-only range. Details: [user-guide/getting-results-in.md](../user-guide/getting-results-in.md#commit-range-who-changed-what).

### Run context (runtime and dependency drift)

Since 1.2.0 every session also carries a **run context** (`run_context.py`): what the run ran on, so the run page's **Changes** tab can say *Configuration drift: poetry.lock changed · python 3.11.8 → 3.11.9* against the baseline build. A run sent by an older reporter reads "Not recorded by this reporter", never "no drift".

What is captured — nothing is fetched over the network:

- **Runtime**: `python`, `implementation`, `os`, `testlookup-reporter` and, when pytest is running, `pytest`. `TESTLOOKUP_RUNTIME=java=21.0.2,node=20.11.1` adds (or overrides, per key) the versions your tests really use; an entry that is not a lower-case name and a version string is dropped.
- **Dependency fingerprints**: the sha256 of the raw bytes of each lockfile found **directly** in one root directory — `poetry.lock`, `Pipfile.lock`, `uv.lock`, `pdm.lock`, `requirements.txt`, `requirements-dev.txt`, `package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`, `npm-shrinkwrap.json`, `pom.xml`, `build.gradle`, `build.gradle.kts`, `gradle.lockfile`, `go.sum`, `Cargo.lock`, `Gemfile.lock`, `composer.lock`. No directory walk, no glob; regular files of at most 50 MB; symlinks are skipped. The root is `run_context_root=` / `TESTLOOKUP_RUN_CONTEXT_ROOT` / `testlookup.run_context_root`, else the working directory (point it at the service directory in a monorepo). A CRLF checkout hashes differently from an LF one: the bytes differ, by design.
- **Image digests**: only what you state — `TESTLOOKUP_IMAGE_DIGESTS=app=sha256:<64 hex>,db=sha256:<64 hex>`.
- **Environment**: only these 12 variables, when set: `TZ`, `LANG`, `LC_ALL`, `PYTHONHASHSEED`, `NODE_ENV`, `ImageOS`, `ImageVersion`, `RUNNER_OS`, `RUNNER_ARCH`, `CI_RUNNER_VERSION`, `CI_SERVER_VERSION`, `BUILD_IMAGE`. Each value is cut to 200 characters; a value shaped like a token (`ghp_…`, `glpat-…`, `xoxb-…`, `AKIA…`, any unbroken 40+ character run) is sent as `[REDACTED]`, and `scheme://user:password@` loses its password. The server re-applies both rules and its own redactor before anything is stored.

Turn it off with `collect_run_context=False`, `TESTLOOKUP_RUN_CONTEXT=0` or `testlookup.run_context=false`. Collection never fails a run: any problem omits the field, and if a server refuses the context (an older server with a different allowlist) the reporter logs a warning and sends the session or batch again without it, once. `LiveStream` sends it as the typed `meta.run_context`; a `"run_context"` key inside your own `metadata` is ignored by the server.

### Capturing HTTP exchanges (`--testlookup-capture-http`)

Since 1.3.0 the pytest plugin can record the HTTP requests each test makes and send them beside its result (`http_capture.py`), so the test's page shows an **HTTP exchanges** tab and the deep investigation can compare response fields with earlier runs ("field `price` missing from GET /api/products/{id}; drift since build 41"). It is **off unless you ask**: `pytest --testlookup-capture-http`, `TESTLOOKUP_CAPTURE_HTTP=1` (`1` / `true` / `yes` / `on`; `0` / `false` turns a config file's setting off) or `testlookup.capture_http=true` (`reporting.capture_http: true` in YAML). Without it nothing is wrapped.

- **What is captured:** calls made through `requests` (`Session.send`) and `httpx` (`Client.send`, `AsyncClient.send`) between a test's setup and its result: method, URL, status, duration, start time, the transport error's class name, both header sets and text bodies (JSON, `text/*`, XML, form; a binary content type keeps its headers but not its body). The reporter's own traffic to TestLookup is never captured, and a streamed response (`stream=True`, `client.stream(...)`) is never read — its body is recorded as not captured, so your test keeps the whole stream.
- **Caps:** at most 20 exchanges per test (the rest are counted, not sent) and 64 KiB per body (cut and marked); the server stores at most 16 KiB of each body and 1 000 exchanges per run.
- **Redacted before it leaves your machine** — and again on the server, with the same rules (`sdk-vectors/http_exchange.json` is the shared specification): the values of `Authorization`, `Proxy-Authorization`, `Cookie`, `Set-Cookie`, `X-API-Key`, `X-Auth-Token`, `X-Amz-Security-Token` and other credential headers (and any header whose name ends in `token`, `secret`, `password`, `api-key`, `signature`, `credential`, `-key`, `auth`, `session` or `sessionid`, such as `Ocp-Apim-Subscription-Key` or `X-Auth`; `Idempotency-Key`, `Sec-WebSocket-Key`, `Surrogate-Key` and `X-Cache-Key` are not credentials and keep their values); query values of `token`, `access_token`, `api_key`, `key`, `code`, `password`, `pwd`, `secret`, `sig`, `signature`, `session`, `jwt`, `otp`, `pin` and similar, and of any parameter named like a secret (`session_token`, `clientSecret`, `db_password`); the password in `user:password@`; JSON values under keys like `password`, `client_secret`, `apiKey`, `*_token`; and, anywhere, bearer tokens, JWTs, provider tokens (`ghp_…`, `glpat-…`, `xoxb-…`, `sk-…`, `AKIA…`, any unbroken 40+ character run), e-mail addresses and phone / card / IPv4 shapes become `[REDACTED]`. Redaction goes by name and by shape, so it is best effort: a credential under a name no rule knows, in a value with no recognisable shape, is uploaded as it is. Review a captured run of your suite before turning capture on in CI.
- **Never a test failure:** the exchanges go in one `POST /api/v1/stream/http-exchanges` per test with the result's own test name; a refusal or a network error is logged once per session and counted (`LiveSession.http_exchange_stats`), and your results are unaffected. `LiveStream` and the Robot listener do not capture yet.

A self-contained demo (no server under test) is `examples/python/http_capture_demo/test_products.py`; its docstring has the two commands (the second with `DEMO_DROP_PRICE=1`, which drops `price` from the product answer).

### Replay-safe live identity

All bundled reporters serialise a client-generated `batch_id` once before the first POST and reuse it verbatim for transport and back-pressure retries. The server derives each event's identity as SHA-256 of `session_id`, `batch_id` and the event's zero-based position in the batch, so event order is part of the wire contract and must not change on retry. `batch_id` is optional on the server so older reporters stay wire-compatible.

## Downloading reporters from a running server

`GET /api/v1/sdk` (no sign-in needed) lists the reporters a server can hand out, and `GET /api/v1/sdk/{python|java|js|go}` downloads one: a ZIP of the sources, or for Java the prebuilt `-all` JAR when the image contains one. The files come from the `client/` directory staged into the backend image (or mounted at `SDK_PATH`); images built by CI contain the sources only.

## Tests

```bash
python -m pytest client/tests    # from the repository root
```
