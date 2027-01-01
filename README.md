<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/product/brand/wordmark-dark.svg">
    <img src="docs/product/brand/wordmark-light.svg" alt="TestLookup" width="300">
  </picture>
</p>

<p align="center">
  <b>Know why your software tests fail. Know when your release is ready.</b><br>
  Open-source, self-hosted software test intelligence: collect test results from every CI, find the cause behind failing and flaky tests, and decide each release with evidence.
</p>

<p align="center">
  <a href="https://testlookup.app"><b>Website</b></a> ·
  <a href="https://testlookup.app/docs/">Docs</a> ·
  <a href="#quick-start"><b>Quick start</b></a> ·
  <a href="https://testlookup.app/demo/"><b>Demo</b></a> ·
  <a href="https://testlookup.app/features/">Features</a> ·
  <a href="https://testlookup.app/roadmap/">Roadmap</a>
</p>

<p align="center">
  <a href="https://github.com/test-intelligence/testlookup/actions/workflows/ci.yml"><img src="https://github.com/test-intelligence/testlookup/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="https://scorecard.dev/viewer/?uri=github.com/test-intelligence/testlookup"><img src="https://api.scorecard.dev/projects/github.com/test-intelligence/testlookup/badge" alt="OpenSSF Scorecard"></a>
  <a href="https://github.com/test-intelligence/testlookup/releases/latest"><img src="https://img.shields.io/github/v/release/test-intelligence/testlookup?label=release" alt="Latest release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue.svg" alt="License: Apache-2.0"></a>
  <a href="https://github.com/orgs/test-intelligence/packages?repo_name=testlookup"><img src="https://img.shields.io/badge/images-ghcr.io-2496ED.svg" alt="Container images on GitHub Container Registry"></a>
  <a href="https://codespaces.new/test-intelligence/testlookup?quickstart=1"><img src="https://github.com/codespaces/badge.svg" alt="Open in GitHub Codespaces" height="20"></a>
</p>

<p align="center">
  <img src="docs/product/screenshots/readme-hero.png" alt="TestLookup shows a project's pass rate for each of the last 14 days against the GO line, with the trend called out, and lists the failing tests classified as product or infrastructure failures with repeat and flaky signals" width="820">
</p>

A CI system tells you that a build went red. It does not tell you whether the 37 failures are one broken service, a flaky test that has failed twice a week since spring, an expired test certificate, or a real regression in the code you are about to release. Answering that usually means opening logs across several pipelines and keeping notes in a spreadsheet.

TestLookup is a test intelligence application that you run on your own servers. It collects the results your test suites already produce, keeps their history for every project, and helps you answer three questions faster: **what broke, whether it matters, and whether it has broken before.** It does not run your tests. Your CI system, test framework and test code stay as they are, and TestLookup reads the reports they emit.

- **Every result in one place.** Reports from Jenkins, GitHub Actions, GitLab or any other CI are kept per project with their history. It reads JUnit XML, pytest, Playwright, Cypress, TestNG, Allure and [more formats](#collect-results-from-every-pipeline).
- **Failures with a reason.** Each failing test gets a category (product bug, test data, automation defect, flaky, infrastructure or unknown), a confidence and the evidence behind it, and is grouped with the failures that look alike.
- **Flaky tests you can name.** Each test gets a flakiness score from its run history, shown with the signals behind it, and "not enough data" instead of a guess when the history is short.
- **A release verdict you can audit.** Each run gets a GO, CONDITIONAL_GO or NO_GO recommendation, computed under a versioned policy, with the blockers, the policy version and every override on record. Each release gets a Go or No-Go gate verdict from fixed checks on its linked runs' results and open defects.
- **Private by default.** It runs on your own servers. AI analysis is optional and uses a local model by default; hosted model providers stay blocked until you allow them. There is no telemetry, analytics or update check.
- **Open to your tools.** A REST API, a CLI, live reporters for Python, Java, JavaScript and Go, and an MCP server that lets AI assistants query results with the caller's own permissions.

Further down: the [project goals](#project-goals), each [feature area](#features) in detail, and the [benefits for each role](#why-testlookup).

## Start here

Find your situation. Each row names the one document to read first.

| Your situation | Read first | It takes you through |
|---|---|---|
| Evaluating TestLookup | [GETTING_STARTED.md](GETTING_STARTED.md) | Running it on one machine with demo projects, looking around, and importing your own report |
| Installing it for a team | [Deployment guide](docs/operations/deployment.md) | Choosing a deployment mode, then secrets, TLS, backups, upgrades and health checks |
| A QA engineer on an instance that already runs | [Getting started for QA engineers](docs/product/launch/getting-started/qa-engineer.md) | Triaging a failed run, reading and correcting the analysis, and reviewing flaky tests |
| A QA lead or release manager | [Getting started for QA leads and release managers](docs/product/launch/getting-started/qa-lead-release-manager.md) | Creating a release, following its test evidence and recording a Go or No-Go decision |
| An administrator | [Getting started for platform administrators](docs/product/launch/getting-started/platform-administrator.md) | Signing in for the first time, health, projects and people, API keys for CI, feature flags, how AI runs, retention and backups |

Another role (tester, developer, viewer, project or product manager)? The [getting started index](docs/product/launch/getting-started/README.md) has a guide for each. Which page is the main source for each subject is in the [operator guide](user-guide/README.md#one-main-page-per-subject).

## Quick start

| Way to try it | You need | Wait |
|---|---|---|
| [Guided tours](https://testlookup.app/demo/) in the browser: real screens of a first run, failure triage and a release review | Nothing | None |
| [GitHub Codespace](https://codespaces.new/test-intelligence/testlookup?quickstart=1): the full app with demo data | A GitHub account. It runs on your Codespaces allowance, on a 4-core machine | A few minutes for the first build |
| [Build from a clone](#build-from-a-clone) on your machine | Docker, Git and GNU Make | 10 minutes or more for the first build |
| [Install a release](#install-an-authenticated-release) from published images | Docker, a current GitHub CLI, and release 0.1.1 or later | About 5 minutes |

The two local options need Docker with Compose v2 and Bash (Git Bash or WSL on Windows), about 8 GB of free memory, and free ports 3000, 8000, 8002, 5433, 6379, 9000 and 27017; see the [sizing guide](user-guide/sizing.md) for disk. They use the same ports and container names, so only one copy runs on a machine.

### Build from a clone

```bash
git clone https://github.com/test-intelligence/testlookup.git
cd testlookup
make quickstart
```

`make quickstart` writes a development `.env` with random secrets, builds and starts the stack, loads demo projects and uploads the sample reports from `samples/junit/` (that step runs `curl` and `python3` on your machine). It builds every image from source, so allow 10 minutes or more the first time (CI's own build of the three app images takes about 9 minutes).

Then open [localhost:3000](http://localhost:3000). A clone runs in development mode, so the login page shows **Quick Login** buttons that need no password; choose **Admin**.

To add local models, run `make dev-llm` instead. `make dev-llm` waits for Ollama and pulls the pinned models: `qwen2.5:7b-instruct` (default, Apache-2.0), `qwen2.5:14b-instruct-q5_K_M` and `nomic-embed-text:v1.5`. Download time and inference speed depend on your hardware.

### Install an authenticated release

This option builds nothing. It pulls the published `ghcr.io/test-intelligence/testlookup` images by the digests of a signed release, and it checks the installer against that release before running it.

> **This needs release 0.1.1 or later.** Release 0.1.0 was published without the signed installer, so it cannot be installed this way.

Besides Docker and Bash you need `curl` or `wget`, and a current [GitHub CLI](https://cli.github.com/) with support for immutable release-asset and artifact attestation verification (Ubuntu 24.04's stock `gh` 2.45 is too old). Run `gh auth login` first or set `GH_TOKEN` with Contents and Attestations read access. Then run this command to install the latest eligible release with demo projects.

```bash
(installer="$(gh api --hostname github.com -H 'Accept: application/vnd.github.raw+json' repos/test-intelligence/testlookup/git/blobs/d7bc661d3b22a6628cf1d8b008521cacede88261)" && TL_PROFILE=demo bash -c "$installer")
```

- **Time and size:** the images are about 1 GB to download (0.95 GB for linux/amd64, measured on 11 November 2026). On a 100 Mbit/s connection, expect about 5 minutes from the command to a working dashboard.
- **Then:** open [localhost:3000](http://localhost:3000) and sign in as `admin`. The installer never prints the password: it is in `testlookup/.env` as `INITIAL_ADMIN_PASSWORD` (readable by you only; `grep '^INITIAL_ADMIN_PASSWORD=' testlookup/.env` shows it), and you choose a new one at the first sign-in. The demo projects load in the background after the database is ready.

The [bootstrap](scripts/release/install-bootstrap.sh) verifies the installer against the immutable release and its signed build provenance before running it. For a specific release, a team install without demo data, or local models, see [Deploy for a team](#deploy-for-a-team).

Both local options serve the dashboard at [localhost:3000](http://localhost:3000), the in-app guide at `/docs` and the API reference at [localhost:3000/api-docs](http://localhost:3000/api-docs). [GETTING_STARTED.md](GETTING_STARTED.md) walks through a first run step by step, from sign-in to your own report.

## Send your first results

From CI, or any machine that can reach the API, upload a report with a personal API key (create it under **Admin → Account → My API keys**; [which key for which client](frontend/src/content/guide/administration.md#api-keys)):

```bash
curl --fail-with-body http://localhost:8000/api/v1/ingest/file \
  -H "X-API-Key: $TL_API_KEY" \
  -F project_id=<project-id> -F build_number=<build> -F format=auto -F file=@results.xml
```

The CLI does the same with `testlookup upload file results.xml -p <project-id> -b <build>`; it is not on PyPI, so install it from your deployment (the in-app getting-started guide shows the command) or from a clone with `pip install -e cli/`.

In a pipeline, run the upload even when the tests fail: that is the run you most want recorded. There are recipes for [GitHub Actions, Jenkins and GitLab CI](user-guide/flaky-tests.md#gating-ci-on-real-failures-only-testlookup-ci-verdict), which also fail the build only on failures that are not quarantined as flaky. The [API guide](docs/api/README.md) has copy-paste requests, and the [CLI, SDK and MCP guide](user-guide/cli-sdk-mcp.md) covers the live reporters for pytest, TestNG/JUnit 5, Jest/Mocha and Go.

## Project goals

TestLookup is built so that a team can trust what its test results say and act on them. The project has six goals:

1. **Give test results a memory.** Keep every run from every pipeline in one place per project, with one identity for each test across runs, so that "has this failed before?" always has an answer.
2. **Turn a failure list into a short list of causes.** Classify each failure, group the ones that look alike and compare them with earlier runs. What a person confirms or corrects is recorded and reused, so triage does not start from scratch every time.
3. **Make release readiness a decision you can repeat and explain.** A run recommendation is arithmetic over recorded evidence under a versioned policy, and a release verdict comes from fixed checks on test results and open defects. Neither is generated text. Each run decision keeps its evidence, its policy version and any override with the reason given.
4. **Keep your data under your control.** Everything runs on infrastructure you operate, the core analysis works without any AI model, and offline mode, which is on by default, blocks hosted model providers and outbound integrations until an administrator allows them.
5. **Keep people in the loop.** AI-generated conclusions are labelled and carry their evidence, confidence and origin, and the decisions stay with people: a QA lead approves each quarantine, a person approves each action an agent proposes, and a gate override needs a named user and a reason.
6. **Stay open.** The code is Apache-2.0, and the same data is available through a documented REST API, a CLI, SDKs and an MCP server, so your results are not locked into one tool.

### What TestLookup does not do

- **It does not run tests.** It does not execute, retry, quarantine or modify them. A quarantine in TestLookup is a recommendation and a record: the test still runs in your pipeline and is still recorded, and only its failures stop counting against the release gate.
- **It does not decide whether you release.** The release gate gives a recommendation with its reasoning attached. `GO` means that nothing blocking was found in what was assessed, not that the release is safe.
- **It does not guarantee a root cause.** A generated explanation is a suggestion to confirm, like the first hypothesis a colleague would offer.
- **It does not replace your CI system or test framework,** and its coverage pages show which tests ran, not code coverage.

## Features

<p align="center">
  <img src="docs/product/screenshots/overview-kpis.png" alt="Overview: total executions, average pass rate, new failures in 24 hours, flaky tests and active defects, each with a 30-day sparkline" width="100%">
</p>
<p align="center">
  <img src="docs/product/screenshots/overview-pass-rate-trend.png" alt="Overview: pass rate and executions for each of the last 30 days" width="38%">
  <img src="docs/product/screenshots/suite-run-history.png" alt="Suite run history: passed and failed executions for each of the last 30 days" width="60%">
</p>
<p align="center">
  <img src="docs/product/screenshots/test-library-health.png" alt="Test library insights: a health score, automation coverage, the review queue, strategy gaps and recent activity" width="70%">
</p>

<sub>Screenshots: captured on 11 November 2026 from the images built at commit 347f5abd, with seeded demo data and one demo run a day. See [docs/product/screenshots](docs/product/screenshots/README.md).</sub>

### Collect results from every pipeline

TestLookup reads what your CI and test frameworks already emit, so nothing in your tests has to change.

- **Ways in:** upload a report in the web app, post it from CI to the REST API or with the CLI, send JSON batches, or stream results while the tests run with the reporters for pytest, TestNG and JUnit 5, Jest and Mocha, and Go. A drop folder in S3-compatible storage is also available and is off by default.
- **Formats, detected from the file's content:** JUnit XML (the default), TestNG, NUnit 3, xUnit.net v2, Visual Studio TRX, pytest (`--json-report`), Robot Framework, Cucumber JSON, Allure results, Cypress (Mochawesome) and Playwright JSON, or a zip archive of any of them.
- **History that lines up:** each run is stored per project with every test's outcome, duration and error text, and a test keeps one identity across runs, so trends, comparisons and flakiness scores work across builds, environments and releases.
- **Made for CI:** an upload is queued and processed by background workers, a request repeated with the same `Idempotency-Key` does not create a second run, and a run can name the release it belongs to.
- **Request and response capture** for API tests (pytest with `requests` or `httpx`, Java with RestAssured) is optional, off by default, and redacted before anything is stored.

### Dashboards, trends and search

- **Home, Runs and Live:** the project's release readiness and key numbers, every run with its verdict, and a live view of runs that are streaming results.
- **Trends:** pass rate drawn against the GO line and No-Go zone of your gate policy, with execution time, the slowest tests and duration percentiles.
- **Coverage:** a map of which tests ran, with heatmaps of suite pass rate by environment or by release. It is coverage of test execution, not code coverage.
- **Explorer:** compare suites, environments and releases side by side, save a view, and share it as a URL. Charts export to PNG, SVG and CSV.
- **Insights:** hourly checks across runs, made without any AI call, for suites and tests that are getting slower, flakiness that is rising and coverage that is dropping.
- **Expected runs:** set a cadence for a pipeline and TestLookup reports the runs that did not arrive.
- **Search:** one box for tests, runs, suites, defects, flaky tests and releases, with keyword search by default and semantic or hybrid search over test results when the optional ChromaDB store is enabled.
- **Charts that do not guess:** an empty chart means there is no data, never a zero filled in.

### Failure analysis

- **A category for every failure:** Product Bug, Test Data, Automation Defect, Flaky, Infrastructure or Unknown, with a confidence and the evidence it rests on.
- **Three engines, one record:** built-in rules, a trained ML classifier and, if you configure one, a language model. A router chooses between them and records which one produced each result. With no model at all, the rules and the classifier still do the work.
- **Clusters:** failures that look alike are grouped, so one investigation can cover many failing tests, and each failure is compared with previous runs to separate new regressions from known problems.
- **Corrections that stick:** a correction is stored beside the original answer, is applied first the next time the same test is analysed, and is what the ML classifier learns from. QA leads can also write per-project hints ("error message contains this text: use this category").
- **Ownership:** a failure is assigned to its suite's owner, or to the owner found through a path rule or CODEOWNERS match, and appears in that person's inbox.
- **From failure to defect:** promote a cluster or a failing test to a defect and, if you use Jira, file it there. High-severity and low-confidence promotions wait for approval, and fully automatic promotion is off by default.
- **Deep investigation:** a multi-step root-cause analysis across a run's failure clusters, with a time and cost estimate shown before it starts. It needs a language model.

### Flaky tests

- **A score that shows its working:** a weighted mean of four signals from the run history: result volatility, retry rate, environment instability and duration variance.
- **Honest about thin data:** the score comes with a confidence band based on the number of observations, and with fewer than five there is no score at all.
- **Quarantine as a reviewed record:** TestLookup proposes, a QA lead approves or rejects, and an approved quarantine has a due date (14 days by default). A quarantined test keeps running and keeps being recorded; it is only left out of the release gate's failure signal.
- **CI that fails on real failures only:** `testlookup ci-verdict` fails a build on the failures that are not quarantined, with recipes for GitHub Actions, Jenkins and GitLab CI.

### Release gate

- **Two levels:** each run gets a recommendation (`GO`, `CONDITIONAL_GO` or `NO_GO`) with a risk score, the blocking issues and the conditions for GO. Each release gets a gate verdict (Go, No-Go or Not evaluated) worked out from its linked runs' results and open defects.
- **Policies you control:** thresholds, pass-rate bands and rules such as a flaky recurrence limit, an open defect limit or a performance regression rule. Policies are versioned (draft, then publish), two versions can be compared, and the Policy Simulator shows what a policy would decide for a run before you publish it.
- **Deterministic scoring:** seven risk dimensions (user impact, environment sensitivity, reproducibility, regression likelihood, historical recurrence, blast radius and diagnosis confidence) feed a fixed order of decision rules. The same inputs give the same verdict, and a past verdict keeps the policy version that produced it.
- **Overrides on record:** a QA lead can override a verdict with a required reason, and the override history stays with the decision.
- **Evidence to hand over:** a decision PDF, a read-only share link to one run's report, and a compliance pack that collects the evidence behind a release decision in one ZIP file.

### AI analysis, Ask AI and agents

AI is optional. Classification, flakiness scores and the release gate work without a language model; a model adds explanations, summaries and investigation on top.

- **Your choice of model:** local runtimes (Ollama by default, LM Studio, LocalAI or vLLM) work in the default offline mode. Hosted providers (OpenAI, Gemini, Anthropic or OpenRouter) can be used only after an administrator turns offline mode off.
- **Ask AI:** ask questions about a project in plain language. Each answer lists the lookups it made and links to the runs and tests it used. The lookups are read-only, and a suggested action changes nothing until you submit it yourself.
- **An analysis pipeline with limits:** each stage is read-only, may propose an action, or may change records. Two stages write records. Triage records an internal defect for a failure that passes its confidence check, and a Jira ticket for it waits for a person's approval. Automatic defect promotion is off until an administrator enables it.
- **Checked before publication:** a run's decision report is verified by a separate critic stage, which can reject publication.
- **Investigator and Fixer agents:** the Investigator reasons about failure clusters and the Fixer proposes fixes for flaky tests as draft pull requests. The Fixer is off until a QA lead turns it on. Both start in shadow mode, where they only record what they would do. A QA lead can raise them to suggest mode, where each proposed action waits for a person to approve it. The Fixer has no mode beyond suggest and never merges a pull request.
- **Budgets:** a monthly AI budget per project, with spend metered against it.
- **AI assistants:** the [MCP server](mcp/README.md) lets Claude Desktop, Claude Code, Cursor, VS Code and other MCP clients read results and close the triage loop (propose quarantines, correct classifications, prepare defect previews for a person to submit). Every call runs as a TestLookup user, so role and project checks apply and writes are audit-logged.

### Test management

- **Authored test cases** with a reviewed lifecycle (draft, in review, approved, active, deprecated, archived), kept apart from the observed tests and linked to the executions they describe. A project can require review before a case becomes active.
- **Plans and strategies:** test plans with Word and PDF export, and test strategies for a project.
- **A healthy library:** folders, your own fields and templates, shared steps, files on test cases, a library health score, duplicate detection, import from CSV, Excel, Gherkin feature files or an export of TestRail, Zephyr Scale, Xray or qTest, and requirements with the test cases that cover them and their last results.
- **Generation from your documents:** with knowledge sources and a model enabled, TestLookup drafts test cases from documents you provide. They are saved as drafts with citations, for a person to review.

### Reports and sharing

- **For a run:** a summary, per-test analysis, failure clusters, a decision report, a comparison with another run, a PDF report and a downloadable evidence bundle.
- **For a release:** a run's Release gate report as a PDF or a read-only share link (seven days by default, with every access audited), and the compliance pack.
- **Across runs:** summary reports as PDF or Excel, a trends report as PDF or by email, and notifications and digests by Slack, Microsoft Teams or email.
- **Value metrics:** an estimate of the engineer-hours saved, with the counts and the formula behind it. It appears only when a project has at least 14 days of runs to estimate from.
- **Computed and generated, kept apart:** counts, scores and verdicts are computed and prose is generated. An optional human-review gate can hold AI-generated reports back from distribution until a QA lead accepts them.

### Integrations

- **REST API** with an OpenAPI reference on every instance at `/api-docs`, and a `testlookup` **CLI** that the server itself serves for download.
- **SDKs and live reporters** for Python, Java, JavaScript/TypeScript and Go.
- **MCP server** over stdio, Streamable HTTP and SSE for AI assistants and agents, with a [plugin and configuration for Claude and Codex](user-guide/assistant-connectors.md).
- **Issue trackers and code hosts:** Jira defects, and for GitHub and GitLab a comment on the pull or merge request plus a check or commit status.
- **Notifications:** Slack, Microsoft Teams and email, and signed outbound webhooks.
- **Knowledge sources** for retrieval-backed test generation.

The outbound integrations (Jira, GitHub, GitLab, Slack, Microsoft Teams, webhooks and email to an outside relay) are opt-in, and they are blocked while offline mode is on, which is the default.

### Security and administration

- **Projects are the isolation boundary.** Access to runs, analyses and reports is scoped to project membership on the server.
- **Roles:** five ranked roles (`VIEWER`, `TESTER`, `QA_ENGINEER`, `QA_LEAD`, `ADMIN`), job roles for release teams (`RELEASE_MANAGER`, `PROJECT_MANAGER`, `PRODUCT_MANAGER`, `DEVELOPER`) and an `AGENT` role ([roles and permissions](user-guide/roles-and-permissions.md)) for AI agents, each a set of permissions.
- **Authentication:** API keys, MFA, SAML and OpenID Connect single sign-on, and SCIM provisioning.
- **Audit and data lifecycle:** an append-only audit log, retention periods per project, retention holds, and best-effort redaction of secrets in stored evidence.
- **Verifiable releases:** CI records a signed build attestation for each published image, and you can [verify a release](#verify-a-release) before you install it.

Some features are off by default and are turned on per installation or project with feature flags; the in-app guide (`/docs` on your instance) describes each one.

## Why TestLookup

### Benefits

- **Less repeated triage.** Failures that look alike are investigated once, as a cluster, and a correction is applied the next time the same test fails, so nobody reads a stack trace that a colleague already read last week.
- **Flaky tests stop being folklore.** They are named, scored and backed by their history. A quarantine has an approver and a due date, so a flaky test stops blocking pipelines without being forgotten.
- **Release decisions that hold up later.** The same evidence gives the same verdict, and a decision from last month can be read with the policy version, blockers and overrides that produced it.
- **One view across CI systems and frameworks.** A team with Jenkins, GitHub Actions and GitLab pipelines, and suites in several languages, reads one history instead of several dashboards.
- **Test data stays inside your network.** Logs, stack traces and captured requests are stored in databases and object storage that you run, and the default configuration blocks hosted AI providers and the outbound integrations.
- **Useful before any AI is configured.** Rules, the ML classifier, flakiness scores and the release gate work on their own. When you add a model, its output stays advisory and reviewable.
- **A return you can measure.** The Value metrics page estimates the engineer-hours saved from your own run data and shows how the number is calculated, instead of quoting a figure from somewhere else.

### Who it is for

| Role | What TestLookup gives them |
|---|---|
| Test and automation engineers | A failed run that arrives already grouped and categorised, with the evidence for each category; corrections that are remembered; live results while a suite is still running |
| QA leads and release managers | A readiness verdict under a policy they publish, the list of blockers, one inbox for quarantine, report and test-case approvals, and a decision and override history to show an auditor |
| Developers and service owners | Failures routed to the owner of the suite or code path, new regressions told apart from known problems, and optional status on the pull or merge request |
| Platform teams | One self-hosted place for results from Jenkins, GitHub Actions, GitLab and anything else that produces a report, with signed build attestations for the images, Kubernetes manifests and an offline bundle |
| Managers and product owners | Trends, release readiness and summary reports, and an estimate of the time saved with its method shown |
| AI assistants and CI agents | The same data over the REST API, CLI and MCP server, limited to the caller's role and projects, with writes audit-logged |

### How it differs from what you may already use

| | CI dashboards (Jenkins, GitHub Actions, GitLab CI) | Report generators (for example Allure Report) | TestLookup |
|---|---|---|---|
| Scope | One pipeline's runs | A report per test run (with trend history if you carry it between runs) | Every run from every CI, per project, over time |
| Test identity across runs | Per job | Per report | Canonical test identities across runs, suites and branches |
| Failure triage | Logs | Steps, attachments, categories you define | Classification (product, test data, automation, flaky, infrastructure, unknown), failure clusters, regression comparison |
| Release decisions | Pass/fail of a pipeline | Not in scope | A GO / CONDITIONAL_GO / NO_GO recommendation per run and a Go / No-Go gate per release, with configurable policies, overrides and a decision history |
| AI | Varies by vendor | Not in scope | Optional, local by default, with provenance and human review |

TestLookup ingests Allure results and JUnit-style output from those tools; it complements them rather than replacing the CI system. Self-hosted results servers such as ReportPortal also keep cross-run history; TestLookup's emphasis is release gating with an audit trail, offline-first AI with a hard egress switch, and an MCP server so AI assistants can query results with the caller's own permissions.

### Offline-first: your data stays local

- Results, logs, analyses and decisions are stored in PostgreSQL, MongoDB and an S3-compatible store that you run.
- `AI_OFFLINE_MODE=true` is the default. It blocks hosted model providers and the outbound integrations (Jira, Slack, Microsoft Teams, GitHub, GitLab, webhooks and email to outside relays), while local endpoints such as [Ollama](https://ollama.com) keep working. The default local model is `qwen2.5:7b-instruct` (Apache-2.0).
- Without any model, analysis still works through the built-in rules and ML classifiers; models add explanations and summaries on top.
- An [offline bundle](user-guide/air-gapped-install.md) installs TestLookup on networks with no internet access (MongoDB, licensed SSPL-1.0, is mirrored separately).
- TestLookup sends nothing to the project: no telemetry, analytics or update check. [Data and privacy](DATA_AND_PRIVACY.md) lists what is stored and what can leave your network.

## Deploy for a team

The quick start is a one-machine evaluation. For a shared installation, the [deployment guide](docs/operations/deployment.md) covers every mode with its required secrets, TLS, backups and upgrades.

| Target | Start here |
|---|---|
| One host with Docker Compose | [Compose guide](docs/operations/deploy-compose.md#release-images-without-a-clone): a release without demo data, a pinned version, local models (`TL_PROFILE=local-llm`) and the other installer settings (`TL_DIR`, `TL_NO_UP`) |
| Kubernetes and OpenShift | [Kubernetes guide](docs/operations/deploy-kubernetes.md) or the [single-node K3s guide](docs/operations/deploy-k3s.md) |
| A network with no internet access | [Offline bundle](user-guide/air-gapped-install.md) |

On Kubernetes, provide PostgreSQL, MongoDB, Valkey (or another Redis-compatible broker) and S3-compatible storage, create the `testlookup-secrets` Secret, then deploy an overlay; the script runs the database migration before the rollout:

```bash
scripts/deploy-k8s.sh --cloud=self-hosted --image-tag=<release tag or commit SHA>
```

The manifests pull the published images from `ghcr.io/test-intelligence/testlookup`; `--registry` points them at your own mirror. Overlays exist for generic clusters, EKS, GKE, AKS, OpenShift (including an air-gapped Artifactory variant) and single-node K3s.

### Verify a release

CI records a signed build attestation for each published image, and the release process does the same for the installer, digest manifest and offline bundle. The [release install](#install-an-authenticated-release) authenticates the installer before it runs, and the installer checks the remaining release inputs automatically. You can also use the GitHub CLI to check that an image or bundle came from this repository's own workflow on `main`:

```bash
# An image (the same for frontend and mcp)
gh attestation verify oci://ghcr.io/test-intelligence/testlookup/backend:vX.Y.Z \
  --repo test-intelligence/testlookup \
  --signer-workflow test-intelligence/testlookup/.github/workflows/ci.yml \
  --source-ref refs/heads/main

# The offline bundle from a release page
gh attestation verify testlookup-offline-X.Y.Z.tar.gz \
  --repo test-intelligence/testlookup \
  --signer-workflow test-intelligence/testlookup/.github/workflows/offline-bundle.yml \
  --source-ref refs/heads/main
```

Keep the last two flags: without them the command accepts a signature made by any workflow run in the repository, including one started from a branch.

## Architecture at a glance

![TestLookup architecture. The web app, CI jobs, SDKs and the testlookup CLI call the backend API on port 8000. AI assistants go through the MCP server on port 8002, which calls the same API. The API queues work in Valkey, and Celery workers do ingestion, analysis and reports. Both use the data stores: PostgreSQL, MongoDB, an S3-compatible store and optional ChromaDB. A model provider is optional and local by default.](docs/architecture/diagrams/system-architecture.webp)

Ingestion, analysis and reporting run in Celery workers; the API answers quickly and returns task IDs. Details: [ARCHITECTURE.md](ARCHITECTURE.md).

## Documentation

| You want to | Start here |
|---|---|
| Use TestLookup | The in-app guide at `/docs` on your instance, [product overview](docs/product/overview.md), [user journeys](docs/product/workflows.md) |
| Install and operate it | [Deployment guide](docs/operations/deployment.md), [operator guide](user-guide/README.md), [sizing](user-guide/sizing.md), [upgrading](UPGRADING.md) |
| Integrate CI, SDKs or AI assistants | [API guide](docs/api/README.md), [all endpoints](docs/reference/api-index.md), [CLI, SDKs and MCP](user-guide/cli-sdk-mcp.md) |
| Understand or change the code | [Architecture](ARCHITECTURE.md), [codebase map](docs/architecture/codebase-map.md), [contributing](CONTRIBUTING.md) |

The full index by audience is [docs/README.md](docs/README.md).

## Community

TestLookup is pre-1.0: a minor version may contain breaking changes, and [UPGRADING.md](UPGRADING.md) lists them.

- **Get help:** [SUPPORT.md](SUPPORT.md) says where to ask, and the [troubleshooting guide](user-guide/troubleshooting.md) lists the first checks for an installation that misbehaves. Bugs and feature requests go through the forms in [issues](https://github.com/test-intelligence/testlookup/issues/new/choose).
- **Contribute:** [CONTRIBUTING.md](CONTRIBUTING.md) covers the development setup, tests and the DCO sign-off (`git commit -s`). Issues labelled [good first issue](https://github.com/test-intelligence/testlookup/labels/good%20first%20issue) and [help wanted](https://github.com/test-intelligence/testlookup/labels/help%20wanted) are a good start, and the [Code of Conduct](CODE_OF_CONDUCT.md) applies everywhere.
- **Security:** report vulnerabilities privately, not in issues; see the [security policy](SECURITY.md).
- **Follow the project:** [governance](GOVERNANCE.md), [maintainers](MAINTAINERS.md), [changelog](CHANGELOG.md) and the [roadmap](https://testlookup.app/roadmap/). To hear about new versions, choose **Watch › Custom › Releases** on the repository page.

If TestLookup is useful to you, a star on the repository helps other teams find it.

## Built by

<!--
  MAINTAINER CARD: placeholder, for the project lead to fill in.
  Add your photo, name, a one-line role and your links (GitHub, LinkedIn,
  personal site), for example:
    <img src="https://github.com/<handle>.png" width="72" align="left" alt="">
    **<Your name>**, <role>. <one line on what you focus on>.
    then your links: GitHub, LinkedIn, website (as Markdown links).
  Nothing here is filled in on the maintainer's behalf.
-->
TestLookup is an independent open-source project led by [@anandtopu](https://github.com/anandtopu). See [MAINTAINERS.md](MAINTAINERS.md) for who reviews and merges changes, and [GOVERNANCE.md](GOVERNANCE.md) for how decisions are made.

## License

TestLookup is licensed under the [Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for attribution. Third-party services it runs alongside, such as MongoDB (SSPL-1.0), keep their own licenses. [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) lists the software TestLookup uses; every TestLookup image carries it with LICENSE and NOTICE under `/licenses`, and the web UI serves the license texts of its bundled JavaScript at `/THIRD_PARTY_LICENSES.txt`. The software is provided "AS IS", without warranties or conditions of any kind (Apache-2.0, sections 7 and 8).

## Disclaimer

TestLookup is free, open-source software, provided "as is", without warranties or conditions of any kind. The maintainer and contributors are not liable for damages from using it, such as failures, data loss, data leaks or misuse, unless required by applicable law. The binding terms are sections 7 and 8 of the [Apache License 2.0](LICENSE). The [legal notice](frontend/src/content/guide/legal.md), also at `/docs/legal` on every instance, quotes them. It is not legal advice.
