# Use-case guides

[Launch content](../README.md)

TestLookup is open-source, self-hosted software test intelligence. Each guide here covers one job from start to finish: how the feature works, the steps, how to read every number on the page, which role, feature flag or model each part needs, and what the product does not do.

New to TestLookup? Start with the [getting started guides by role](../getting-started/README.md). They take about an hour each. Come back here when you want one subject in depth.

| If you want to | Read | It covers |
|---|---|---|
| Find out why tests failed | [Find out why tests failed](failure-analysis.md) | The Failures page, error groups, the six categories, how the analysis engine is chosen, corrections that are reused, run-level analysis, comparing runs |
| Deal with flaky tests | [Detect, score and quarantine flaky tests](flaky-tests.md) | The three flaky counts, the four-signal score, recommendations, the quarantine life cycle, CI that fails only on real failures |
| Track a release and decide | [Track testing progress for a release and decide Go or No-Go](release-go-no-go.md) | Releases and phases, how runs reach a release, the run recommendation, the release gate, overrides, the compliance pack |
| Manage test cases | [Manage test cases](test-case-management.md) | Observed and authored cases, the review life cycle, import and export, test plans and manual results, requirement keys |
| See quality over time | [See test quality over time: metrics and execution coverage](quality-metrics.md) | Every figure on Home, Runs, Suites, Trends, Explorer and Coverage, and what each one counts |
| Report and share | [Report on testing and share the results](reports-and-sharing.md) | The Summary report, run PDF, evidence bundle, share links, compliance pack, digests and notifications |
| Choose how AI runs | [Set up AI analysis: no model, a local model, or a hosted provider](ai-and-llm-setup.md) | What works with no model, local and hosted providers, offline mode, the ML classifier, what leaves your network |
| Automate with agents | [Automate analysis with agent workflows and AI assistants](agents-and-assistants.md) | The analysis pipeline, workflows you can start, review of AI output, the MCP server, the CLI and REST API for scripts |

## What every guide assumes

- You have a running instance and an account. Each guide names the role every step needs. Roles, from least to most: Viewer, Tester, QA Engineer, QA Lead, Admin.
- Examples use `http://localhost:3000` for the app and `http://localhost:8000` for the API, the defaults of a one-machine install.
- Offline mode is on by default. It blocks hosted language models and outbound integrations such as Jira, Slack and webhooks. A guide says so wherever a step depends on one.
- "Coverage" in TestLookup means which tests and suites ran. The product does not measure code coverage.

## How these guides were checked

Each guide was written from the code and the [feature inventory](../inventory/README.md), walked on a running instance of the same commit, and then checked line by line against the code by a reviewer who did not write it. Steps that need something the test instance did not have, such as a language model, Jira or the MCP server, were checked in code and are not described as seen.
