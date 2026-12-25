# Launch email copy

Copy for the launch emails and the release note. Plain text style: no images, no buttons. Each email has one link. Word and character counts are stated with each piece and were counted by script.

## Announcement email

**Subject line options**

1. `TestLookup is out: test intelligence you run yourself` (53 characters)
2. `Open-source Go or No-Go for your test results` (45 characters)
3. `Why tests failed, which are flaky, and Go or No-Go` (50 characters)

**Preheader:** `Collects results from every pipeline. Open source, and runs on your own servers.` (80 characters)

**Body** (201 words, not counting the link line)

```text
Hello,

TestLookup is now available. It is open-source, self-hosted software test intelligence.

TestLookup collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release. It is open source and runs on your own servers.

What you get:

- One place for results. It accepts 11 report formats, from JUnit XML to Playwright JSON, and detects the format from the file.
- Failures grouped by error and sorted into six categories. A correction you make is reused the next time that test fails.
- A flakiness score built from four signals, and a quarantine that starts only when a QA lead approves it.
- A release gate that reads the latest result of each test and records Go, No-Go or Not evaluated.
- AI on your terms. No language model is needed, and hosted providers stay blocked until an administrator turns offline mode off.

What it does not do: it does not run your tests, and it does not measure code coverage.

It is free and open source under Apache-2.0. There is a guide for each role: developer or SDET, QA engineer, QA lead or release manager, and platform administrator.

Start with the getting started guides:
../getting-started/README.md
```

**Link target:** "the getting started guides", [../getting-started/README.md](../getting-started/README.md). Replace the relative link with the published address when the email is sent.

## Newsletter blurb

**Subject line options**

1. `New: TestLookup, open-source test intelligence` (46 characters)
2. `A self-hosted Go or No-Go for each release` (42 characters)
3. `Flaky tests, failure triage and release gates` (45 characters)

**Preheader:** `Free and open source under Apache-2.0. Works with no language model.` (68 characters)

**Body** (78 words, not counting the link line)

```text
TestLookup is open-source, self-hosted software test intelligence. It collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release. It accepts 11 report formats, sorts failures into six categories and scores flaky tests on four signals. No language model is needed. It does not run your tests or measure code coverage. Free and open source under Apache-2.0.

Read the code and the quick start in the repository:
https://github.com/test-intelligence/testlookup
```

**Link target:** "the repository", [https://github.com/test-intelligence/testlookup](https://github.com/test-intelligence/testlookup).

## GitHub release note intro

For the top of the release notes. It states no version number: the release page carries it. (40 words)

```text
TestLookup is open-source, self-hosted software test intelligence. It collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release. This release runs on Compose, Kubernetes and OpenShift, under Apache-2.0.
```
