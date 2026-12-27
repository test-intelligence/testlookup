# TestLookup for developers and SDETs

[Marketing material](README.md)

*Every test run from every pipeline in one place, and a CI step that fails only on failures nobody has quarantined.*

TestLookup is open-source, self-hosted software test intelligence. It collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release, on your own servers.

## The problem

Your test results live in CI job logs, one job at a time. A red build does not say whether the product broke or a known flaky test failed again, so people re-run the job and move on. Each framework writes its own report format, and nothing keeps one test's history across builds.

## What you get

- **Eleven report formats, auto-detected.** Send JUnit, TestNG, Allure, Cypress, Playwright, pytest, Robot, Cucumber, NUnit, TRX or xUnit files with **Upload report** on the Runs page, `POST /api/v1/ingest/file` or the CLI. One upload holds up to 50 MB and 50,000 results.
- **A CLI built for pipelines.** `testlookup upload file results.xml --project <project-id> --build <build> --wait` follows the upload receipt and exits non-zero if the server refuses the report. It detects the CI context on GitHub Actions, GitLab CI, Jenkins, Azure DevOps and CircleCI.
- **Live results from reporter SDKs.** Reporters for pytest, Robot Framework, TestNG, JUnit 5, Jest, Mocha, Playwright Test, Vitest, Cypress, Cucumber JS and Go `testing` send results while the suite runs, so a long suite shows on the **Live** tab before it ends.
- **A verdict your pipeline can act on.** `testlookup ci-verdict` exits `0` when no failure is left after quarantined tests are set aside, `1` when at least one is, and `2` when the verdict cannot be computed. It fails closed, so an outage does not turn a build green.
- **API keys with scopes.** Create a personal key under **My API keys** with the `project:read` and `project:write` scopes. An administrator can create a streaming key bound to one project.

![Three ways to send results to TestLookup. A report file or a JSON batch gets a 202 answer with a run_id and a task_id and is parsed by a worker; a live stream shows on the Live page. Each ends as a run on the run page, and testlookup ci-verdict turns that run into exit code 0 for no real failures, 1 for a failure that is not quarantined, or 2 for a run that is not ready or an error.](../diagrams/developer-sdet-results-flow.webp)

## How it fits your work

| When you | TestLookup |
|---|---|
| finish a test job in CI | takes the report from the CLI or `curl`, answers `202 Accepted`, and a worker turns it into a run |
| re-run a job with the same report | returns the first run when you send the same `Idempotency-Key`, so no second run is created |
| open the run | shows five tabs: Tests, Analysis, Changes, Evidence and Timing, with a failure category on each failed test |
| add `testlookup ci-verdict` after the upload | exits `1` when a failed or broken test is not on the project's quarantine list, and `0` when every failure is quarantined |
| gate a deploy job on a release | `testlookup release gate` exits `0` for Go, `1` for No-Go and `3` when there is no verdict |

## What it needs

- The QA Engineer role or above, and membership of the project you send results to. Viewer, Tester and the Developer job role can read runs but cannot upload or own a key.
- A running instance, Python 3.11 or later, and the CLI installed from your instance or from a clone.
- No language model. Categories come from the rules engine or the ML classifier. Written explanations need a model.
- Two flags, both on for a new install: `manual_upload` for the upload button and `flaky_auto_quarantine` for the quarantine list that `ci-verdict` reads.

## What it does not do

- There is no general-purpose GitHub Action or Jenkins plugin, and the CLI and SDKs are not on PyPI, npm or Maven Central.
- The CLI does not read the branch or commit from the environment. Pass `--branch` and `--commit` yourself.
- It posts no GitHub checks, pull request comments or GitLab notes by default. Those need a project integration and `AI_OFFLINE_MODE=false`.

## Start here

- [Getting started for developers and SDETs](../getting-started/developer-sdet.md)
- [Detect, score and quarantine flaky tests](../guides/flaky-tests.md)
- [Automate analysis with agent workflows and AI assistants](../guides/agents-and-assistants.md)
- Blog: [From upload to root cause: what happens to one failed test](../blog/from-upload-to-root-cause.md)
