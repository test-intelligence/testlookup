# Social posts

Ready-to-post copy for the launch. Each piece is in a text block under a heading that names the channel and states its length. Lengths were counted by script, as written, with `<link to repository>` counted as the 20 characters shown. Replace `<link to repository>` with `https://github.com/test-intelligence/testlookup` when you post.

No emoji, no exclamation marks, and no hashtags except the three plain ones that end each LinkedIn post.

## LinkedIn

Image: `graphics/social-card-launch.png` with either post.

### LinkedIn post for QA leads and release managers (1209 characters)

```text
A release decision often comes down to a spreadsheet, the last pipeline run and whoever remembers which failures are already known.

TestLookup is open-source, self-hosted software test intelligence. It collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release.

What a QA lead or release manager gets:

- A release gate with a fixed rule. It reads the latest result of each test in the release and the open defects that affect it, then records Go, No-Go or Not evaluated. Fewer than five tests with a passed, failed or broken result is never Go.
- A flakiness score built from four signals, and a quarantine that starts only when a QA lead approves it. A quarantined test still runs and is still recorded.
- Failures grouped by error and sorted into six categories. A correction is reused the next time the same test fails.

What it does not do: it does not run your tests or measure code coverage. Go means nothing blocking was found in the runs the gate read, not that every suite ran.

No language model is needed. Free and open source under Apache-2.0, and it runs on your own servers.

<link to repository>

#testing #opensource #qa
```

### LinkedIn post for developers and SDETs (1259 characters)

```text
A red build tells you that something failed. It does not tell you whether the test is flaky, or whether it failed the same way yesterday.

TestLookup is open-source, self-hosted software test intelligence. It collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release.

For a developer or SDET:

- Send the report your framework already writes. 11 formats are detected from the file, including JUnit XML, pytest, Allure, Cypress and Playwright. Upload with curl or the testlookup CLI, or stream results live from a reporter for Python, Java, JavaScript or Go.
- Each failed test gets one of six categories. Rules and a classifier do this with no language model.
- testlookup ci-verdict exits 0 when every failure in a run is quarantined as flaky, 1 when at least one is not, and 2 when it cannot tell. A QA lead approves each quarantine, and the test still runs.

Limits: the CLI and reporters are not on PyPI, npm or Maven Central, so you install them from your instance or a clone. There is no GitHub Action and no Jenkins plugin. It does not run or retry your tests.

Apache-2.0. Quick start: clone the repository and run make quickstart.

<link to repository>

#testing #opensource #qa
```

## Short-post thread for X, Bluesky and Mastodon

Seven posts. The first stands alone.

Images: `graphics/social-card-launch.png` on post 1. Optional on posts 3 to 6, in order: `social-card-failures.png`, `social-card-flaky.png`, `social-card-release.png`, `social-card-ai.png`.

### Thread post 1 of 7 (254 characters)

```text
TestLookup is open-source, self-hosted software test intelligence. It collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release. Apache-2.0, on your own servers.

<link to repository>
```

### Thread post 2 of 7 (229 characters)

```text
Collect: upload a report from CI with curl or the CLI, post a JSON batch, or stream results live from a reporter. 11 report formats are detected from the file, among them JUnit XML, TestNG, pytest, Allure, Cypress and Playwright.
```

### Thread post 3 of 7 (225 characters)

```text
Why tests failed: failures are grouped by the first line of the error and sorted into six categories, from Product Bug to Infrastructure. Correct a category once and it is applied the next time that test fails in the project.
```

### Thread post 4 of 7 (242 characters)

```text
Flaky tests: a score from four signals (flips, retries, environments, duration), and no score at all under five results. A quarantine needs a QA lead's approval. The test still runs. CI can then fail only on failures that are not quarantined.
```

### Thread post 5 of 7 (230 characters)

```text
Releases: the gate reads the latest result of each test in a release, plus open defects, and records Go, No-Go or Not evaluated. It is a fixed rule with no model. One CLI command turns the stored verdict into a pipeline exit code.
```

### Thread post 6 of 7 (218 characters)

```text
AI on your terms: classification, flaky scores and the release gate work with no language model. The default provider is a local one, Ollama. Hosted providers stay blocked until an administrator turns offline mode off.
```

### Thread post 7 of 7 (263 characters)

```text
What it does not do: run your tests or measure code coverage. The gate records a verdict, and marking a release Released stays a person's step. The CLI and SDKs are not on PyPI, npm or Maven Central. Try it from a clone with make quickstart.

<link to repository>
```

## Hacker News

Image: none, the site is text only. `graphics/social-card-launch.png` is the link preview of the repository page.

### Show HN title (73 characters)

```text
Show HN: TestLookup, self-hosted test failure triage and release Go/No-Go
```

### Show HN first comment by the maker (210 words)

```text
I maintain TestLookup. It is open-source, self-hosted software test intelligence, under Apache-2.0.

What it does: it takes test reports from CI (11 formats, detected from the file, or a live stream from a reporter), keeps one identity for each test across runs, groups failures by the first line of the error and puts each failure in one of six categories. It scores flaky tests as a weighted mean of four signals and runs a quarantine that a QA lead has to approve. For a release it reads the latest result of each test plus open defects and records Go, No-Go or Not evaluated. That rule is fixed code, with no model in it.

How it runs: Docker Compose on one machine, or Kubernetes or OpenShift, with PostgreSQL, MongoDB, Valkey and an S3-compatible store. No language model is needed. Offline mode is on by default and refuses hosted model providers and outbound integrations.

What it does not do: it does not run or retry tests, it has no code coverage, and the CLI and SDKs are not on package registries, so you install them from your instance or a clone. Images are linux/amd64.

I would like feedback on the gate rule and the flaky score. Both are described in the repository.

<link to repository>
```

## Reddit

Image: `graphics/social-card-launch.png`, only where the community allows an image with a text post.

### Reddit post for a QA and testing community (title 91 characters, body 170 words)

**Title:** `TestLookup: open-source, self-hosted failure triage, flaky test scores and release Go/No-Go`

```text
TestLookup is open-source, self-hosted software test intelligence, under Apache-2.0. Posting it here for feedback from people who do triage every day.

What it does:

- Takes results from your pipelines: 11 report formats, detected from the file.
- Groups failures by the first line of the error message and gives each one of six categories: Product Bug, Infrastructure, Test Data, Automation Defect, Flaky or Unknown. If you correct a category, the correction is applied the next time that test fails in the project.
- Scores flaky tests from four signals. A quarantine needs a QA lead's approval, and the test keeps running.
- Records Go, No-Go or Not evaluated for a release from the latest result of each test and the open defects.

Limits you should know: it does not run tests. It has no code coverage, test cycles or per-step manual results. The category from the rules engine is a suggestion with a confidence, and low-confidence results are marked for review. No language model is needed. Written explanations and Ask AI need one.

<link to repository>
```

### Reddit post for a self-hosting community (title 97 characters, body 165 words)

**Title:** `TestLookup: self-hosted test results analysis for CI (Compose, Kubernetes, OpenShift), Apache-2.0`

```text
TestLookup is open-source, self-hosted software test intelligence. It collects test results from CI pipelines, groups and classifies failures, scores flaky tests and records a Go or No-Go for a release.

What running it looks like:

- One machine: Docker Compose. From a clone, make quickstart builds and starts the stack with demo projects. Plan for about 8 GB of free memory.
- Services: frontend, backend API, workers, a scheduler and an MCP server, with PostgreSQL, MongoDB, Valkey and an S3-compatible object store. Ollama and ChromaDB are optional.
- The ports bind to 127.0.0.1 by default.
- Kubernetes and OpenShift overlays exist, and an offline bundle for networks with no internet access.
- No telemetry, analytics or update check.
- Offline mode is on by default. It refuses hosted model providers and outbound integrations. It is an application policy, not a firewall.

Limits: images are linux/amd64 only. Compose has no TLS built in, and nothing schedules backups for you there. The offline bundle does not include the MongoDB image or model weights.

<link to repository>
```

## Five single posts, one for each thing it does

Images, all in `graphics/`: post 1 `social-card-launch.png`, post 2 `social-card-failures.png`, post 3 `social-card-flaky.png`, post 4 `social-card-release.png`, post 5 `social-card-ai.png`.

### Single post 1: collect results (255 characters)

```text
TestLookup reads the test reports your pipelines already write. 11 formats are detected from the file: JUnit XML, TestNG, NUnit, xUnit, TRX, pytest, Robot Framework, Cucumber, Allure, Cypress and Playwright. Open source, self-hosted.

<link to repository>
```

### Single post 2: why tests failed (257 characters)

```text
In TestLookup a failed test gets one of six categories: Product Bug, Infrastructure, Test Data, Automation Defect, Flaky or Unknown. Correct it once and the correction is applied the next time that test fails. No language model needed.

<link to repository>
```

### Single post 3: flaky tests (249 characters)

```text
A TestLookup flakiness score is a weighted mean of four signals: flips 0.45, retries 0.25, environments 0.20, duration 0.10. Under five results there is no score. The weights are stored with each score, so you can recompute it.

<link to repository>
```

### Single post 4: release Go or No-Go (267 characters)

```text
TestLookup's release gate is a fixed rule. Under five tests that passed, failed or broke: Not evaluated. Otherwise a failed or broken test not in quarantine: No-Go. An open Critical or High defect: No-Go at any test count. No model, no override.

<link to repository>
```

### Single post 5: AI on your terms (244 characters)

```text
TestLookup works with no language model: rules and a classifier sort failures. Add a local model through Ollama if you want written explanations. Hosted providers stay blocked until an administrator turns offline mode off.

<link to repository>
```

## Demo video script

Length: 60 to 90 seconds. The voice text is 167 words, about 75 seconds at a steady pace. Every page and label below exists in the product. Record on an instance with data on every day of its charts.

Thumbnail and link preview: `graphics/social-card-launch.png`.

Sound: background music stays well under the voice, barely audible. Keep any sound effects low.

| On screen | Voice |
|---|---|
| Title card: "TestLookup. Open-source, self-hosted software test intelligence." | TestLookup is open-source, self-hosted software test intelligence. Here is one failed run, from upload to release decision. |
| The **Runs** page. Select **Upload report**. The **Upload test report** form with a JUnit file dropped on it and **Format** on **Auto-detect**. Select **Upload**. The form shows "Processed 8 tests". Select **View run**. | Upload the report your pipeline already writes. TestLookup accepts eleven formats and detects which one it is. |
| The run page on the **Tests** tab. The failed and broken tests show a value in the **Category** column. | A short time later, each failed test has a category. Rules and a classifier do this with no language model. |
| The **Failures** page, **Groups** tab: the Failure groups table, largest group first. | The Failures page groups failures by the first line of the error, so one cause shows up as one group. |
| A failed test's panel with the **Triage result** card. Select **Correct**, choose **Product Bug**, select **Record correction**. The card reads "Produced by human review". | If a category is wrong, correct it. The correction is applied the next time that test fails. |
| The **Flaky tests** page, **Detected** tab. Click a row to open its evidence with the four signals. Then the **Proposed** tab with **Approve**. | Flaky tests get a score from four signals. A quarantine starts only when a QA lead approves it, and the test still runs. |
| The **Releases** page. Open a release that has no verdict yet and select **Evaluate gate**. The **Release gate** panel shows No-Go with its blocking tests. Upload a run in which those tests pass, select **Re-evaluate**, and the panel shows Go. | For a release, the gate reads the latest result of each test and the open defects, and records Go, No-Go or Not evaluated. |
| **Admin**, then **AI configuration**: the **Offline** switch marked **Pinned by environment**. | Offline mode is on by default. Hosted model providers stay blocked until an administrator turns it off. |
| End card: "TestLookup. Free and open source under Apache-2.0. github.com/test-intelligence/testlookup" | TestLookup is free and open source, and it runs on your own servers. |
