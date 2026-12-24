# Getting started with TestLookup

[Launch content](../README.md)

TestLookup is open-source, self-hosted software test intelligence. It collects test results from every pipeline, shows why tests failed, tracks flaky tests, and gives a Go or No-Go answer for a release with the evidence behind it.

Pick the guide that matches your job. Each one takes about an hour and ends with something working on your own instance.

![Four getting started guides by role: developer or SDET, QA engineer, QA lead or release manager, and platform administrator, each with its first four steps and what the reader has at the end](../diagrams/choose-your-path.svg)

| If you are a | Start here | You will |
|---|---|---|
| Developer or SDET | [Getting started for developers and SDETs](developer-sdet.md) | Send results from a test run and from CI, read the run, and fail a pipeline only on real failures |
| QA engineer | [Getting started for QA engineers](qa-engineer.md) | Triage a failed run, read and correct the analysis, and review flaky tests |
| QA lead or release manager | [Getting started for QA leads and release managers](qa-lead-release-manager.md) | Create a release, follow its test evidence and record a Go or No-Go decision |
| Platform administrator | [Getting started for platform administrators](platform-administrator.md) | Install TestLookup, add projects and people, choose how AI runs, and plan backup and retention |

Nobody has installed TestLookup yet? Start with the administrator guide, or follow [GETTING_STARTED.md](../../../../GETTING_STARTED.md) to run it on one machine with demo projects.

## What every guide assumes

- You can open your TestLookup URL in a browser. The examples use `http://localhost:3000` for the app and `http://localhost:8000` for the API, which are the defaults of a one-machine install.
- You have an account with the role the guide names. Roles, from least to most: Viewer, Tester, QA Engineer, QA Lead, Admin.
- No language model is needed. Failure analysis by rules and the built-in classifier, flaky test scores and the release gate all work without one. Where a step needs a model or an outside service such as Jira, the guide says so.

## Where the rest of the documentation lives

- The guide inside the app, at `/docs` on your instance, explains every page.
- The [operator and administrator guide](../../../../user-guide/README.md) covers configuration in depth.
- The [documentation index](../../../README.md) lists everything else.
