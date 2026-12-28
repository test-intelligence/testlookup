# How TestLookup fits with the tools you already have

[Marketing material](README.md)

*Where TestLookup overlaps with eight kinds of tool, where it does not, and when to keep what you have.*

TestLookup is open-source, self-hosted software test intelligence. TestLookup collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release. It is open source and runs on your own servers.

This page compares TestLookup with categories of tool, not with named products, because we cannot check what another product does today.

## Where it sits

TestLookup does not run tests. Your CI system and test frameworks stay as they are. TestLookup reads the reports they produce through the API, the CLI or a live reporter. It sits beside your issue tracker and chat tools. On a default install offline mode is on: calls to Jira, GitHub and GitLab are refused, and chat notifications go only to private or allow-listed hosts.

![What a default TestLookup install runs. A browser reaches the frontend on port 3000 and an MCP client reaches the mcp service on port 8002; both call the backend API on port 8000, which hands background jobs and schedules to the workers. Data lives in PostgreSQL, MongoDB, Valkey and an S3-compatible store. Ollama and ChromaDB are optional. Hosted models, Jira, GitHub, GitLab, outbound webhooks, and chat and mail outside your network are refused in offline mode, the default.](../diagrams/deployment-overview.webp)

*The red box is what TestLookup refuses while offline mode is on.*

## 1. The test summary built into a CI system

**Purpose.** It shows test results inside the CI system, next to the job that ran them.

**TestLookup does.** It keeps every run per project, with one identity for each test across runs, and gives each failed test one of six stored categories. `testlookup ci-verdict` fails a job only on failures that are not quarantined. See the [developer and SDET guide](../getting-started/developer-sdet.md).

**Limits.** It does not run, retry or skip tests. There is no general GitHub Action and no Jenkins plugin: a pipeline uploads with the CLI or `curl`.

- **Use both when** results come from more than one CI system or pipeline, or you want failure categories and a release gate.
- **Stay with what you have when** your CI system's own test view answers your questions.

## 2. A test report viewer

**Purpose.** A report viewer turns result files into a report people can read. Allure Report is one example.

**TestLookup does.** It reads 11 report formats and detects the format from the file. A run page has five tabs. A share link opens one run's report without sign-in for at most 30 days. See [reports and sharing](../guides/reports-and-sharing.md).

**Limits.** It is a service with databases, not a file attached to a build.

- **Use both when** people like the report they have and you also want every pipeline's results in one service.
- **Use TestLookup alone when** its run page gives your team what it needs.
- **Stay with what you have when** you want a report with nothing to operate.

## 3. A test case management tool

**Purpose.** It holds written test cases and the plans and cycles in which they are run.

**TestLookup does.** It lists the tests seen in your runs beside authored cases with steps, versions and nine lifecycle states. A test plan can be run again and again, with a result and a note for each step. See [test case management](../guides/test-case-management.md).

**Limits.** There are no UAT features and no scheduling of manual runs. Manual results do not reach pass rates, and they count in a release's gate only when the gate policy says so. Test plan runs and requirements are off after an upgrade until an administrator turns them on. The requirements matrix counts results of test plan runs, not of automated runs.

- **Use both when** manual testing is a large part of your process.
- **Use TestLookup alone when** most tests are automated and you need a light catalogue of cases.
- **Stay with what you have when** you depend on scheduled test cycles or UAT sign-off.

## 4. A hosted flaky-test or test-analytics service

**Purpose.** It takes your test results over the internet and shows trends and flaky tests. Someone else runs it.

**TestLookup does.** It scores a test on four signals: result volatility (0.45), retries (0.25), environment instability (0.20) and duration variance (0.10). A quarantine needs a QA lead's approval and lasts 14 days by default. See [flaky tests](../guides/flaky-tests.md).

**Limits.** There is no hosted edition. Scores are computed nightly or on **Refresh**, not at upload. A quarantine does not skip or rerun a test.

- **Use TestLookup alone when** results must stay on your own servers.
- **Stay with what you have when** you do not want to operate servers.

## 5. Dashboards you build yourself

**Purpose.** A team loads results into a database or a metrics stack and draws its own charts.

**TestLookup does.** Home, Trends and the Explorer come with the product. The Explorer charts one of 16 metrics split by suite, release, branch or environment. Your own dashboards can read the same REST API. See [quality metrics](../guides/quality-metrics.md).

**Limits.** Pages do not share one clock: some count by execution time, others by received time.

- **Use both when** you want TestLookup's numbers on an existing board.
- **Use TestLookup alone when** nobody has time to maintain queries.
- **Stay with what you have when** your charts answer your questions and someone owns them.

## 6. An issue tracker

**Purpose.** An issue tracker records work and who does it. Jira is one example.

**TestLookup does.** It keeps its own defect record with no integration needed. With Jira Cloud configured and offline mode off, a failure opens a prefilled issue for you to confirm. An open Critical or High defect that affects a release makes its gate No-Go. See [release tracking and Go or No-Go](../guides/release-go-no-go.md).

**Limits.** Jira is the only tracker with a connector. Automatic promotion of failure clusters to defects is off on every install.

- **Use both when** defects are planned with other work.
- **Use TestLookup alone when** you only need defects linked to the tests that found them.
- **Stay with what you have when** your tracker holds every defect and a pasted link in TestLookup is enough.

## 7. Code coverage and code quality tools

**Purpose.** They measure which lines of code your tests execute and inspect the source for problems.

**TestLookup does.** Its Coverage page shows which tests and suites ran. That is execution coverage.

**Limits.** It does not import or report code coverage.

- **Use both when** you need both answers. Nothing overlaps.

## 8. A general AI assistant pointed at your logs

**Purpose.** It reads the logs you give it and writes an explanation.

**TestLookup does.** It classifies failures with rules and a machine-learning classifier, with no language model. A correction is reused the next time the same test fails. Ask AI reads a project through ten read-only tools, and the MCP server lets your own assistant read the same data as a signed-in user. See [agents and assistants](../guides/agents-and-assistants.md).

**Limits.** It does not guarantee a root cause. Ask AI and written explanations need a language model.

- **Use both when** you already have an assistant: connect it through the MCP server.
- **Use TestLookup alone when** you want failure categories with no model.
- **Stay with what you have when** you only read an occasional log.

## What TestLookup reads and connects to

| Area | What the code supports | Condition |
|---|---|---|
| Report formats | `junit`, `testng`, `allure`, `cypress`, `playwright`, `pytest`, `robot`, `cucumber`, `nunit`, `trx`, `xunit` | `auto` detects the format |
| Reporter SDKs | Python (pytest, Robot Framework), Java (TestNG, JUnit 5), JavaScript and TypeScript (Jest, Mocha, Playwright Test, Vitest, Cypress, Cucumber JS), Go (`testing`) | Not on a package registry. Install from a clone, or download from your instance |
| CI context | GitHub Actions, GitLab CI, Jenkins, Azure DevOps, CircleCI | From environment variables |
| Jira Cloud | Issues, comments, release sync | Off by default. Needs offline mode off |
| GitHub, GitLab | Check runs, pull request comments, merge request notes, commit statuses | Need a project integration and offline mode off |
| Outbound webhooks | Event deliveries, signed when the subscription has a secret | Need the `outbound_webhooks` flag (on for a new install) and offline mode off |
| Slack, Teams | Notifications | Offline: private or allow-listed hosts only |
| Email | Notifications, digests | SMTP is off by default. Offline: private or allow-listed relays only |
| Model providers | `ollama`, `lmstudio`, `localai`, `vllm`, `openai`, `gemini`, `anthropic`, `openrouter` | Default `ollama`. The last four need offline mode off |
| Sign-in and provisioning | OpenID Connect, SAML 2.0, SCIM, a multi-factor requirement | All off until an administrator turns them on |
| Deployment | Docker Compose, Kubernetes, single-node K3s, OpenShift, managed clouds, an air-gapped bundle | Images are built for linux/amd64 |

See [integrations](../../../operations/integrations.md) and [deployment](../../../operations/deployment.md).

## When TestLookup is not the right choice

- You want a hosted service and do not want to run servers.
- You need code coverage.
- You need scheduled test cycles or UAT features.
- You need a requirements matrix that counts automated results.
- You need arm64 images.
- You want the CLI, SDKs or MCP server from a package registry, or a marketplace CI action.
- You need a native connector to an issue tracker other than Jira.

## Questions to ask of any tool in this space

1. **Where does the data live?** On servers you run, with no telemetry, analytics or update check ([administrator guide](../getting-started/platform-administrator.md)).
2. **What can still leave the network?** Offline mode, on by default, blocks hosted models and calls to Jira, GitHub and GitLab, and limits notifications to private or allow-listed hosts. Single sign-on and some infrastructure addresses never read it ([offline mode](../blog/local-model-and-offline-mode.md)).
3. **What works with no model?** Classification, flaky scores, the release gate, dashboards and reports ([AI and LLM setup](../guides/ai-and-llm-setup.md)).
4. **How is a flaky score computed, and can you see the evidence?** It is a weighted mean of four rates, shown with each signal ([how flaky tests are scored](../blog/how-flaky-tests-are-scored.md)).
5. **How is a release decision made?** By a fixed rule over each test's latest result and open defects ([how the release gate decides](../blog/how-the-release-gate-decides.md)).
6. **Who can override a decision, and is it recorded?** A QA lead can override a run recommendation with a reason, and the history keeps it. A release gate verdict cannot be overridden ([release guide](../guides/release-go-no-go.md)).
7. **Must people approve AI output?** Not by default. Reviews block only after an administrator enforces the review gate ([agents and assistants](../guides/agents-and-assistants.md)).
8. **What is the licence?** Free and open source under [Apache-2.0](../../../../LICENSE).
