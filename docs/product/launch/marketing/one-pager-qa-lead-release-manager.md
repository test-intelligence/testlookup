# TestLookup for QA leads and release managers

[Marketing material](README.md)

*A recorded Go or No-Go for each release, with the tests and defects that block it named, and the evidence to explain the decision afterwards.*

TestLookup is open-source, self-hosted software test intelligence. It collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release, on your own servers.

## The problem

The release call is made from a spreadsheet, a chat thread and whichever CI jobs someone remembered to check. When something breaks afterwards, nobody can show what was known on the day or who accepted the risk. Flaky tests make it worse: either they block every release, or people learn to ignore red.

## What you get

- **Releases that collect their runs.** An upload that names a release is linked to it: add `--release "v1.0.1 Card Controls"` to `testlookup upload file`. Attribution rules, a cut-off window and the active release catch the runs that do not name one.
- **A release gate with one fixed rule.** **Evaluate gate** on the **Releases** page records Go, No-Go or Not evaluated. A test whose latest result is failed or broken and not quarantined gives No-Go, with one line for each test. So does an open Critical or High defect that affects the release.
- **A recommendation for each run.** The **Release gate** page shows `GO`, `CONDITIONAL_GO` or `NO_GO` for one run, with a risk score from 0 to 100 built from seven dimensions. On a stored decision, **Override decision** takes a reason and the **History** tab keeps the original.
- **Quarantine that you approve.** Proposals wait in **Inbox**, **Approvals**. A quarantined test still runs and is recorded. Approval lasts 14 days by default and is then rechecked.
- **Reports and a signed evidence pack.** **Reports** exports the Summary Report as PDF or Excel. **Generate pack** on a release stores a ZIP of the evidence with a SHA-256 manifest and a signature.

![A release card for v1.0.1 Card Controls, in progress and active, evaluated as No-Go: pass rate 83.3% over 12 tests, evidence 12 of 12 in scope, 3 runs in the last verdict, and two failed tests listed as blockers with their suites](../getting-started/images/qa-lead-release-manager-release-no-go.png)

## How it fits your work

| When you | TestLookup |
|---|---|
| ask the team to name the release in each upload | links the run to that release, and creates the release if none has that name |
| press **Evaluate gate** | records a verdict with the pass rate, the evidence count and the blockers |
| approve a quarantine | leaves that test's later failures out of the release gate and out of `testlookup ci-verdict` |
| disagree with a run recommendation | stores your override and reason next to the computed value |
| add `testlookup release gate` to a deploy job | exits `0` for Go, `1` for No-Go and `3` when there is no verdict |

## What it needs

- The QA Lead role in the project. The Release Manager job role alone counts as a Viewer: it can read verdicts but cannot evaluate, override or approve.
- Runs linked to the release. The gate reads no other runs, and fewer than 5 tests with a result gives Not evaluated.
- No language model. Verdicts are computed from recorded results.
- Two flags, on for a new install: `flaky_auto_quarantine` and `release_compliance_pack`. Gate policies need the Admin role. Email needs SMTP, which is off by default.

## What it does not do

- It has no override for the release gate, and a release never reads Conditional Go. Fix or quarantine the test, or resolve the defect, then press **Re-evaluate**.
- It does not stop a release from being marked Released on a No-Go.
- A compliance pack records what was decided and on what evidence. It does not make a release compliant with any standard.

## Start here

- [Getting started for QA leads and release managers](../getting-started/qa-lead-release-manager.md)
- [Track testing progress for a release and decide Go or No-Go](../guides/release-go-no-go.md)
- [Report on testing and share the results](../guides/reports-and-sharing.md)
- Blog: [How TestLookup decides Go or No-Go for a release](../blog/how-the-release-gate-decides.md)
