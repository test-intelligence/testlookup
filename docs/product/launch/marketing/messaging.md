# Messaging guide

[Marketing material](README.md)

## What TestLookup is

**Category:** open-source, self-hosted software test intelligence. Write it in full once in every piece.

**One line:** TestLookup collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release. It is open source and runs on your own servers.

**10 words:** Open-source, self-hosted software test intelligence for every pipeline's test results.

**25 words:** TestLookup is open-source, self-hosted software test intelligence. It collects pipeline test results, explains failures, finds flaky tests and gives each release a Go or No-Go.

**50 words:** TestLookup is open-source, self-hosted software test intelligence. It reads the reports your pipelines already produce, in 11 formats. It groups and classifies failures, scores flaky tests on four signals, and records a Go or No-Go for each release. It works with no language model and runs on your own servers.

**100 words:** TestLookup is open-source, self-hosted software test intelligence. It does not run your tests. It reads the reports your pipelines already produce, in 11 formats, and keeps their history. Failures are grouped by error text and classified into six categories by rules, a classifier trained on your own instance, or a language model. Flaky tests each get a four-signal score, and a QA lead approves each quarantine. Each release gets a recorded verdict: Go, No-Go or Not evaluated. No language model is needed. Offline mode is on by default and blocks hosted models and outbound integrations. It is free under Apache-2.0.

## Who it is for

### Developer or SDET

The problem: a red build does not say whether a failure is real, and results sit in a different CI job for each suite.

- Upload reports in 11 formats with the CLI or `curl`. You need the QA Engineer role and an API key.
- `testlookup ci-verdict` exits 0 when every failure is quarantined. A QA lead approves each quarantine.
- Reporter SDKs for Python, Java, JavaScript and Go stream results live. Install them from a clone.

Start: [Getting started for developers and SDETs](../getting-started/developer-sdet.md).

### QA engineer

The problem: the same errors turn up every morning, and a cause worked out once is worked out again next week.

- The Failures page groups failures by the first line of the error text and shows six categories.
- A correction is reused when the same test fails again in that project. It needs the QA Engineer role.
- A flakiness score shows its four signals. A test needs 5 results in the last 30 days to get one.

Start: [Getting started for QA engineers](../getting-started/qa-engineer.md).

### QA lead or release manager

The problem: the release decision lives in a spreadsheet, and a No-Go is hard to back with tests and defects.

- The release gate records Go, No-Go or Not evaluated. A QA lead evaluates it, and nobody can override it.
- The Summary Report exports as PDF or Excel. A share link covers one run's report and needs a QA lead.
- `testlookup release gate` turns the stored verdict into an exit code.

Start: [Getting started for QA leads and release managers](../getting-started/qa-lead-release-manager.md).

### Platform administrator

The problem: test output carries host names and tokens, so it cannot go to a service the team does not run.

- Install on Docker Compose, Kubernetes or OpenShift, or from an offline bundle. Published images are linux/amd64.
- Offline mode is on by default and refuses hosted models and outbound integrations.
- Five ranked roles, Viewer to Admin. Single sign-on and SCIM are off until you turn them on.

Start: [Getting started for platform administrators](../getting-started/platform-administrator.md).

## What it does

### 1. Collect results from every pipeline

Send a report file, a JSON batch or a live stream. TestLookup reads what your framework already writes.

- **Proof:** 11 formats, auto-detected: JUnit, TestNG, Allure, Cypress, Playwright, pytest, Robot Framework, Cucumber, NUnit, TRX, xUnit. Up to 50 MB and 50,000 results per upload. [Developer guide](../getting-started/developer-sdet.md), [upload post](../blog/from-upload-to-root-cause.md).
- **Say it with care:** There is no GitHub Action or Jenkins plugin, and nothing installs from a package registry.

### 2. Find out why tests failed

Each failed test gets a category, a confidence and the evidence behind it. A correction is applied the next time that test fails.

- **Proof:** Six categories: Product Bug, Infrastructure, Test Data, Automation Defect, Flaky, Unknown. Three engines: rules, an ML classifier, a language model. [Failure analysis guide](../guides/failure-analysis.md), [upload post](../blog/from-upload-to-root-cause.md).
- **Say it with care:** Quote no accuracy figure: confidence is the engine's own estimate. On a default install, keyword-rule answers are marked for review.

### 3. Deal with flaky tests

A score says how unstable a test is. After a QA lead approves a quarantine, CI can fail only on the failures that are left.

- **Proof:** Four signals, weighted 0.45 result volatility, 0.25 retry rate, 0.20 environment instability, 0.10 duration variance. A quarantine lasts 14 days by default, then is rechecked. [Flaky tests guide](../guides/flaky-tests.md), [scoring post](../blog/how-flaky-tests-are-scored.md).
- **Say it with care:** A quarantine needs a QA lead's approval and does not skip, retry or disable a test. The score cannot tell a flaky test from an intermittent product defect.

### 4. Track a release and decide Go or No-Go

The gate reads the latest result of each test in a release. The verdict is a stored record that names the blocking tests.

- **Proof:** Three verdicts: Go, No-Go, Not evaluated. A fixed rule with no model. Test checks in order: a floor of 5 tests with a passed, failed or broken result, then unquarantined failures. A separate defect verdict counts open Critical or High defects, and the worse verdict is kept. [Go or No-Go guide](../guides/release-go-no-go.md), [gate post](../blog/how-the-release-gate-decides.md).
- **Say it with care:** A release has no Conditional Go, no pass-rate threshold and no override. The gate runs when a QA lead evaluates it, not when a run arrives.

### 5. Use AI on your terms

Failure classification, flaky scores and the release gate work with no language model. Add a local model for written explanations and Ask AI, or a hosted provider once you turn offline mode off.

- **Proof:** Eight provider values: `ollama` (the default), `lmstudio`, `localai`, `vllm`, `openai`, `gemini`, `anthropic`, `openrouter`. `AI_OFFLINE_MODE` is `true` by default. [AI setup guide](../guides/ai-and-llm-setup.md), [offline mode post](../blog/local-model-and-offline-mode.md).
- **Say it with care:** Never write "data never leaves your network". Single sign-on, Vault, trace export, the object store, ChromaDB and the database URLs do not read the offline setting.

### Manage test cases

Tests seen in runs and cases written by hand share one page. Authored cases have versions, reviews and test plans.

- **Proof:** Nine lifecycle states, Draft to Archived. [Test case guide](../guides/test-case-management.md).
- **Say it with care:** Test plan runs, with a result for each step, are on for a new install and off after an upgrade. So are requirements. A requirement is verified by results of test plan runs, not of automated runs.

### Quality metrics and execution coverage

Pass rates, trends and suite health come from counts of stored results. The Coverage page shows which tests and suites ran.

- **Proof:** Home, Runs, Suites, Trends, Explorer and Coverage pages. [Quality metrics guide](../guides/quality-metrics.md).
- **Say it with care:** Always "execution coverage". TestLookup does not import or report code coverage.

### Reports and sharing

Export what a manager or an auditor asks for, or send one link to someone with no account.

- **Proof:** Summary Report as PDF or Excel, run PDF, evidence bundle as ZIP, share links of 1, 7, 14 or 30 days, a signed compliance pack. [Reports guide](../guides/reports-and-sharing.md).
- **Say it with care:** A share link covers one run's report only. Email needs an SMTP server, which is off by default.

### Agents and the MCP server

An analysis pipeline runs after every upload. An AI assistant reads the same data through the MCP server, with its account's role.

- **Proof:** 92 MCP tools (69 read-only, 23 that write); 24 read-only tools are loaded by default. Of the 23, 6 are direct writes, 16 wait for a person to approve in a browser with a fresh MFA code, and one signs in. [Agents guide](../guides/agents-and-assistants.md), [MCP post](../blog/connecting-an-ai-assistant-with-mcp.md).
- **Say it with care:** The MCP server acts as a user. Over the network it accepts an API key only when the operator allows it. Its `preview_defect` tool only previews; a signed-in person files the defect in TestLookup.

### Run it yourself

Use one machine or a cluster. TestLookup sends no telemetry to the project.

- **Proof:** Compose, Kubernetes, OpenShift, managed clouds and an air-gapped offline bundle. Signed build attestations for the backend, frontend and mcp images. [Administrator guide](../getting-started/platform-administrator.md).
- **Say it with care:** Images are linux/amd64. Compose has no TLS built in.

## What we do not say

| Tempting claim | True wording |
|---|---|
| "Code coverage" | Execution coverage: which tests and suites ran |
| "Requirements verified by your automated tests" | A requirements matrix with the results of test plan runs. Automated results do not count |
| "AI finds the root cause" | A category, a confidence and evidence, from rules, an ML classifier or a language model |
| Any accuracy figure | Confidence is the engine's own estimate |
| "A person approves every AI result" | Review is recorded. It blocks only when an administrator enforces it |
| "Your data never leaves your network" | Offline mode is on by default and blocks hosted models and outbound integrations. It is a rule in the application, not a firewall |
| "Any OpenAI-compatible or Azure endpoint" | Eight provider values, with no Azure or generic value |
| "Conditional Go for a release" | A release is Go, No-Go or Not evaluated |
| "Override or tune the release gate" | The release gate is a fixed rule with no override. Two settings of a project's gate policy can make it stricter. Thresholds, bands, weights and overrides apply to a run recommendation |
| "A council of agents votes" | A fixed service assembles a run's decision inputs |
| "Quarantines flaky tests automatically" | A QA lead approves every quarantine |
| "Install it from PyPI or npm", "GitHub Action", "Jenkins plugin" | Install the CLI from a clone or from your instance. Pipelines upload with it or with `curl` |
| "The assistant files Jira tickets" | The MCP server previews a defect. A signed-in person files it |
| "SOC 2, GDPR or HIPAA compliant" | A compliance pack is a signed bundle of the evidence behind one release decision. It does not make a release compliant with any standard |
| "Saves hours each week" | Value metrics is an estimate, not a measured saving |
| "Works only with a language model", "LLM-first" | It works without a language model. Offline mode is on by default, and the rules engine, or the ML classifier once it has trained, analyses each run. A model adds written explanations |
| "The Investigator uses your model in offline mode" | In offline mode the Investigator weighs the evidence with fixed rules and makes no model call |
| "AI fixes your flaky tests", "merges the fix" | The Fixer is off by default. A QA lead can turn it on and set it to Suggest. With GitHub connected and offline mode off, it opens a draft pull request for a patch to test code that passed its reruns in a sandbox. A person merges |
| "Skips or retries flaky tests" | A quarantine tags the test's later results. TestLookup changes nothing in your pipeline or test code |
| "Writes tests for every pull request" | Draft tests from pull requests are off by default, and a QA lead turns them on for a project |
| "Finds every missing test case" | **Check for missing cases** is off by default. A person still checks the result |
| "Signed images", "Cosign-signed" | CI records a signed build provenance attestation for each published image. Images are not signed with Cosign |
| "Penetration tested", "independently audited", any certification | No penetration test, audit or certification exists. The security pages describe what the code does |
| "Tested on AWS, Azure and Google Cloud" | Kubernetes overlays for EKS, AKS and GKE are rendered in CI. No install on a cloud provider has been run |
| "SSO, SCIM and MFA out of the box" | SSO and SCIM are built and off until the operator turns them on. Any user can enrol in MFA; requiring it is off by default |
| "Enterprise support", "SLA" | A community project maintained by volunteers, with no paid support and no service-level agreement |
| "Cloud edition", "paid tier", "coming soon" | Free and open source under Apache-2.0 |

## Words

| Use | Avoid |
|---|---|
| release | ship |
| execution coverage | code coverage |
| software test intelligence | AI testing platform |
| self-hosted | SaaS, cloud edition, hosted version |
| language model | "the AI" |
| quarantine | mute, disable, skip |
| category and confidence | root cause, accuracy |

These rules cover descriptions of what TestLookup does. Write a product label as the page shows it, and say what it does: **Mute** on the Failures page proposes a quarantine, and **Root cause** is a page in the sidebar.

## Boilerplate

**About TestLookup (50 words).** TestLookup is open-source, self-hosted software test intelligence. It collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release. It works with no language model, and its offline mode is on by default. The source code is at https://github.com/test-intelligence/testlookup.

**About TestLookup (100 words).** TestLookup is open-source, self-hosted software test intelligence. It collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release. It reads 11 report formats, classifies failures into six categories, scores flaky tests on four signals and records each release verdict with the tests and defects behind it. Rules and a built-in classifier work with no language model. The default provider is a local model, and hosted providers stay blocked until an administrator turns offline mode off. It runs on Docker Compose, Kubernetes and OpenShift. The code is at https://github.com/test-intelligence/testlookup.

**Licence line.** TestLookup is free and open source under the Apache License 2.0.
