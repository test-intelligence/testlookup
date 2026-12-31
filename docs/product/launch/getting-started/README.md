# Getting started with TestLookup

[Launch content](../README.md)

TestLookup is open-source, self-hosted software test intelligence. It collects test results from every pipeline, shows why tests failed, tracks flaky tests, and gives a Go or No-Go answer for a release with the evidence behind it.

Pick the guide that matches your job. Each one takes an hour or less.

![Four getting started guides by role: developer or SDET, QA engineer, QA lead or release manager, and platform administrator, each with its first four steps and what the reader ends with.](../diagrams/choose-your-path.webp)

| If you are a | Start here | You will |
|---|---|---|
| Developer or SDET | [Getting started for developers and SDETs](developer-sdet.md) | Send results from a test run and from CI, read the run, and fail a pipeline only on real failures |
| QA engineer | [Getting started for QA engineers](qa-engineer.md) | Triage a failed run, read and correct the analysis, and review flaky tests |
| QA lead or release manager | [Getting started for QA leads and release managers](qa-lead-release-manager.md) | Create a release, follow its test evidence and record a Go or No-Go decision |
| Platform administrator | [Getting started for platform administrators](platform-administrator.md) | Install TestLookup, add projects and people, choose how AI runs, and plan backup and retention |

These four were walked on a running instance and have screenshots. The seven below were checked against the code only. Each says so at its top, and has no screenshots yet.

| If you are a | Start here | You will |
|---|---|---|
| Tester | [Getting started for testers](tester.md) | Find the test cases assigned to you, record a result for each step, attach a file and raise a defect from a failed result |
| Developer whose change failed tests | [Getting started for developers](developer.md) | Read the run, its changes and its failures, compare two runs, and read the pull request check and comment |
| Release manager | [Getting started for release managers](release-manager.md) | Learn what the Release Manager role can and cannot open, read a release's verdict, and assign test plan runs |
| Project or product manager | [Getting started for project and product managers](project-product-manager.md) | Read status on Home and the Summary report, set up your email report, and follow requirements |
| QA manager | [Getting started for QA managers](qa-manager.md) | Tour roles, approvals, gate policies, release milestones, reporting, audit records and retention |
| Security reviewer | [Getting started for security reviewers](security-reviewer.md) | Read the security documents in order, see what is on and off by default, and check a test instance in a day |
| Viewer | [Getting started for viewers](viewer.md) | Tour every page you can read, and see what needs a higher role |

Nobody has installed TestLookup yet? Start with the administrator guide, or follow [GETTING_STARTED.md](../../../../GETTING_STARTED.md) to run it on one machine with demo projects.

## What every guide assumes

- You can open your TestLookup URL in a browser. The examples use `http://localhost:3000` for the app and `http://localhost:8000` for the API, which are the defaults of a one-machine install.
- You have an account with the role the guide names. Roles, from least to most: Viewer, Tester, QA Engineer, QA Lead, Admin.
- No language model is needed. Failure analysis by rules and the built-in classifier, flaky test scores and the release gate all work without one. Where a step needs a model or an outside service such as Jira, the guide says so.

## Where the rest of the documentation lives

- The guide inside the app, at `/docs` on your instance, explains every page.
- The [operator and administrator guide](../../../../user-guide/README.md) covers configuration in depth.
- The [documentation index](../../../README.md) lists everything else.
