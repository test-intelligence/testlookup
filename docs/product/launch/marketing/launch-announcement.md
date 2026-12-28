# TestLookup: open-source, self-hosted software test intelligence

*TestLookup collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release. It is open source and runs on your own servers.*

A test team's results are usually scattered. Someone triages the same failures again each morning. Flaky tests turn builds red, and the team learns to rerun and stop reading. Then the release decision is made from a spreadsheet.
![What TestLookup does. You send results from CI pipelines, report files in 11 formats, reporter SDKs or the CLI. TestLookup collects the results, finds out why tests failed, deals with flaky tests, decides Go or No-Go and uses AI on your terms. You get a verdict for CI, Go or No-Go for each release, reports, notifications and an AI assistant through the MCP server.](graphics/product-overview.webp)

## What TestLookup does

### 1. Collect results from every pipeline

Upload a report file from the web app, from CI with `curl`, or with the `testlookup` CLI. You can also post a JSON batch, or stream results live with the reporters for Python, Java, JavaScript and Go. TestLookup accepts 11 report formats and detects the format from the file: JUnit XML, TestNG, NUnit, xUnit, TRX, pytest, Robot Framework, Cucumber, Allure, Cypress and Playwright. A test keeps one identity across runs from build to build: a fingerprint of its class name and test name.

### 2. Find out why tests failed

The Failures page groups failures by the first line of the error message after numbers, ids and timestamps are replaced. Each analysed failure gets one of six categories: Product Bug, Infrastructure, Test Data, Automation Defect, Flaky or Unknown. The category comes from built-in rules, a classifier trained on your own instance's results, or a language model if you set one up. When you correct a category, the correction is applied the next time that test fails in the same project, before any engine runs.

![The Failure groups table on the Failures page: ten groups ranked by failure count, each with the first line of its error message, failures, share, tests, runs, first seen, last seen, category and a trend line](../getting-started/images/qa-engineer-failure-groups.png)

### 3. Deal with flaky tests

A test with five or more results in the last 30 days gets a flakiness score from four signals: pass and fail flips (weight 0.45), retries (0.25), differences between environments (0.20) and spread in duration (0.10). The retry signal is fed by Playwright JSON and Allure reports only. A test with fewer results gets no score, so a short history is not shown as a clean one. A quarantine starts only when a QA lead approves it. The test still runs and is still recorded, and `testlookup ci-verdict` exits 0 when every failure in a run is quarantined.

### 4. Track a release and decide Go or No-Go

Runs are linked to a release, and the release gate reads the latest result of each test in it, plus the open defects that affect it. The verdict is Go, No-Go or Not evaluated, from a fixed rule with no model involved. Fewer than five tests with a passed, failed or broken result gives Not evaluated. Above that, a failed or broken test that is not quarantined gives No-Go. An open Critical or High defect that affects the release gives No-Go at any test count. `testlookup release gate` turns the stored verdict into an exit code for your pipeline.

![A release card and its detail. The card shows verdict Go, pass rate 100.0% over 16 tests, evidence 16 of 16 in scope, 4 runs. Below are the tiles Runs 4, Tests 40, Passed 37, Failed 3, Pass rate 93.8%, then the Release gate panel with Passed 16, Failed 0, Broken 0, Skipped 0, Unknown 0, and the Against the baseline block.](../guides/images/release-go-no-go-release-detail.png)

*A release evaluated as Go over the latest result of 16 tests. The tiles above the gate panel add up all 40 results from its four runs, which is why they show three earlier failures.*

### 5. Use AI on your terms

No language model is needed. Failure classification by rules and the classifier, flaky scores and the release gate all work without one. A model adds Ask AI and written explanations. The default provider is a local one, Ollama. Hosted providers (OpenAI, Gemini, Anthropic or OpenRouter) can be used only after an administrator turns offline mode off.

TestLookup also manages test cases, shows quality metrics and execution coverage, exports reports, and has an MCP server for AI assistants. Thirteen of its tools make sensitive changes, and each waits for a person's approval in a browser.

## How it runs

TestLookup is self-hosted. Docker Compose runs it on one machine. Kubernetes and OpenShift overlays cover team installs, and an offline bundle installs it on a network with no internet access.

A default install runs a web frontend, a backend API, background workers, a scheduler and the MCP server. Data lives in PostgreSQL, MongoDB, Valkey and an S3-compatible object store. Ollama and ChromaDB are optional.

Offline mode is on by default. While it is on, TestLookup refuses hosted model providers and outbound integrations such as Jira, GitHub, GitLab and webhooks. TestLookup sends nothing to the project: no telemetry, analytics or update check.

## What it does not do

- It does not run, skip, retry or disable tests, and it changes nothing in your pipeline.
- It does not measure code coverage. "Coverage" in TestLookup means which tests and suites ran.
- The release gate records a verdict that you and your pipeline can act on. It does not release anything: marking a release Released is still a person's step, and the gate does not stop it. Go means nothing blocking was found in the runs the gate read, not that every suite ran. The gate cannot be overridden.
- The CLI, the reporter SDKs and the MCP server are not on PyPI, npm or Maven Central. You install them from your own instance or from a clone. There is no GitHub Action and no Jenkins plugin: pipelines upload with the CLI or `curl`.
- Offline mode is a policy in the application, not a firewall. Single sign-on, Vault, trace export, the object store, ChromaDB and the database connections do not read the setting, so add network controls if the host must be isolated.
- The published images are built for linux/amd64, and the product holds no compliance certification.

## Try it

You need Docker with Compose v2, Git, GNU Make and Bash (Git Bash or WSL on Windows), plus `curl` and `python3` for the sample upload. Allow about 8 GB of free memory, free ports 3000, 8000, 8002, 5433, 6379, 9000 and 27017, and 10 minutes or more for the first build.

```bash
git clone https://github.com/test-intelligence/testlookup.git
cd testlookup
make quickstart
```

Then open `http://localhost:3000`. A clone runs in development mode, so the sign-in page offers quick login buttons: choose **Admin**. To install from published images with no build, follow [GETTING_STARTED.md](../../../../GETTING_STARTED.md).

Pick the guide for your job:

- [Developers and SDETs](../getting-started/developer-sdet.md)
- [QA engineers](../getting-started/qa-engineer.md)
- [QA leads and release managers](../getting-started/qa-lead-release-manager.md)
- [Platform administrators](../getting-started/platform-administrator.md)

## Read more

- [How TestLookup decides Go or No-Go for a release](../blog/how-the-release-gate-decides.md)
- [How TestLookup scores flaky tests and runs a quarantine](../blog/how-flaky-tests-are-scored.md)
- [From upload to root cause: what happens to one failed test](../blog/from-upload-to-root-cause.md)
- [Running TestLookup with a local model: what offline mode blocks, and what it does not](../blog/local-model-and-offline-mode.md)
- [Connecting an AI assistant to TestLookup through MCP, with writes under a person's control](../blog/connecting-an-ai-assistant-with-mcp.md)
- [The use-case guides](../guides/README.md)

TestLookup is free and open source under the [Apache-2.0 licence](../../../../LICENSE). The code is at [github.com/test-intelligence/testlookup](https://github.com/test-intelligence/testlookup). To take part, read [CONTRIBUTING.md](../../../../CONTRIBUTING.md) and use the repository's [issues](https://github.com/test-intelligence/testlookup/issues).
