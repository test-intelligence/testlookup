# TestLookup for QA engineers

[Marketing material](README.md)

*Failures grouped by error, a stored analysis with its evidence for each failed test, and corrections that are applied the next time the same test fails.*

TestLookup is open-source, self-hosted software test intelligence. It collects test results from every pipeline, explains why tests failed, finds flaky tests and gives a Go or No-Go for each release, on your own servers.

## The problem

Forty red tests are rarely forty problems, but a CI log gives you no way to see that seven of them share one error. You work out again what you worked out last week, because the conclusion was never stored with the test. Whether a test is flaky or broken is argued from memory.

## What you get

- **Failures grouped by error.** The **Groups** tab on the **Failures** page groups failures by the first line of the error message, after numbers, ids and timestamps are replaced. It is text matching and needs no model.
- **Six failure categories with evidence.** Each analysed failure is stored as Product Bug, Infrastructure, Test Data, Automation Defect, Flaky or Unknown. The test panel names what produced the result: the rules engine, the ML classifier, a named model or human review.
- **Corrections that are reused.** Click **Correct**, choose the category and select **Record correction**. When that test fails again in the same project, your category is applied before any engine runs, with confidence 95.
- **Flaky evidence for each test.** A row on the **Flaky tests** page opens a four-signal flakiness score from 0 to 1, a confidence interval for the failure rate, a likely cause and suggested actions.
- **Test cases next to results.** The **Test cases** page lists observed tests from your runs beside authored cases with steps, an owner and nine lifecycle states. **Import** reads a CSV file or an Excel workbook of up to 2,000 rows.

![The test panel for test_payment_gateway_timeout: the error "Gateway timeout after 5000ms" with its stack trace, and a Triage result produced by the rules engine with the category Infrastructure, a Pending Human Review marker, an estimated confidence of 65%, a suggested root cause, three recommended actions, the evidence line that quotes the error, and the Confirm and Correct buttons](../getting-started/images/qa-engineer-test-analysis.png)

## How it fits your work

| When you | TestLookup |
|---|---|
| open a failed run | shows every result on the Tests tab with a Category column, and a panel with the error, stack trace and analysis for each test |
| see a result below the confidence threshold of 80 | marks it **Pending Human Review** until someone corrects it |
| compare two builds | **Compare** under Runs labels each test as a new failure, still failing or fixed |
| suspect a flaky test | lists it on **Detected**, after a **Refresh**, when it has at least three results in 30 days with both a pass and a failure |
| need a defect | **New defect** creates one in TestLookup with a severity from P0 to P3 and no integration |

## What it needs

- The QA Engineer role in the project. A Viewer or Tester can open runs, failures and flaky tests, but cannot read a test's stored analysis or correct it. Writing test cases needs the Tester role.
- A running instance with runs in at least one project.
- No language model for anything above. A model adds written explanations and Ask AI.
- Offline mode is on by default, so the **Jira** button is disabled until Jira is configured and `AI_OFFLINE_MODE=false`. Quarantine uses the `flaky_auto_quarantine` flag, on for a new install.

## What it does not do

- It publishes no accuracy figure for any engine. Confidence is the engine's own estimate, and the threshold of 80 is a setting.
- It does not let a QA Engineer start a quarantine. A QA Lead or the analysis pipeline proposes, and a QA Lead approves.
- It does not import or report code coverage, and it has no test cycles or results for each manual step. "Coverage" means which tests ran.

## Start here

- [Getting started for QA engineers](../getting-started/qa-engineer.md)
- [Find out why tests failed](../guides/failure-analysis.md)
- [Manage test cases](../guides/test-case-management.md)
- Blog: [How TestLookup scores flaky tests and runs a quarantine](../blog/how-flaky-tests-are-scored.md)
