# Find out why tests failed

TestLookup is an open-source software test intelligence product. This guide covers everything it does with a failed test: how failures are grouped by error text, how each one gets a category, which engine chose that category, how you confirm or correct it, and how a failure reaches the person who will fix it. It is written for QA engineers and QA leads who look at failed runs every day. Most of it works with no language model, and the guide says exactly which parts need one.

![Failed and broken results are read two ways. By error text, the first line of the error message becomes a signature with numbers replaced by a hash sign, and results with the same signature form a failure group. By category, the six stored categories roll up into four kinds: Product Bug to Product; Test Data, Automation Defect and Flaky to Test code; Infrastructure to Infrastructure; Unknown to Unknown.](../diagrams/failure-analysis.webp)

*The Failures page reads the same failed results two ways: by error text (groups) and by stored category (kinds).*

## What you need

- A TestLookup instance with at least one uploaded run that has failures. See [Getting started for QA engineers](../getting-started/qa-engineer.md).
- A role. Every role can open the **Failures** page. Reading a stored analysis, **Confirm**, **Correct**, **Analyse again** and **Deep analyse** need **QA Engineer** or higher. Classification hints, **Mute** and **Reassign** need **QA Lead** or higher. Choosing the analysis engine and training the ML classifier need **Admin**.
- No language model is needed for the task sections below, including the Investigator on the Root cause page (section 6): its verdict comes from fixed rules, and a model, when one is available, only re-weighs each explanation once and writes the narrative. The **Similar failures** tab of a result (section 3) and Semantic and Hybrid search (section 8) need the semantic index, which uses an embedding model and the vector store, not a language model.
- No feature flag is needed, with one exception: the **Mute** row action needs the `flaky_auto_quarantine` flag.

## How it works

Three terms come up all the time, and they are different things:

- A **failure group** is a set of failed results with the same error signature. It is text matching. Nothing is stored, and no model is involved.
- A **category** is the stored answer to "why did this test fail". There are six: Product Bug, Infrastructure, Test Data, Automation Defect, Flaky and Unknown.
- A **kind** is a roll-up of the category, shown on the Failures page: Product, Test code, Infrastructure or Unknown. It is derived each time it is shown and never stored.

When a run finishes uploading, a pipeline runs in the background. Its `root_cause_analysis` stage gives each failed or broken test one category. For each test it checks, in this order:

1. **A saved correction.** If a person corrected this test before in the same project, that category is reused with confidence 95.
2. **A classification hint.** If a hint written by a QA lead matches, its category is used with confidence 90.
3. **One engine.** The engine depends on the analysis mode set under **Admin → AI → AI configuration**, in the **Analysis Engine** card (Admin role):

| Mode | What answers | Needs a language model |
|---|---|---|
| **Auto** (default) | The ML classifier if one has been trained on this instance. If not, the language model if a provider is configured and not known to be unreachable. If not, the rules engine. | Only when it resolves to the language model |
| **Rules-Based** | The rules engine | No |
| **Machine Learning** | The ML classifier, or the rules engine if no classifier is loaded | No |
| **LLM (AI Agent)** | The language model | Yes |

In Auto mode the engine is chosen once, when the analysis of a run starts, and used for the whole run. If the ML classifier or the language model fails on a test, the rules engine answers for that test and the result says so.

**The rules engine** looks at two things. First, the test's own history in the project (the last 30 days, up to 60 results). Then, keywords in the error message. It does not read the stack trace. The rules are tried in the order below and the first one that matches wins:

| Order | Rule | Category | Confidence |
|---|---|---|---|
| 1 | History: passed at least 3 times in a row, then failed every run since with the same error | Product Bug | 70 |
| 2 | History: at least 5 results, a mix of passes and failures with a failure rate between 10% and 90% | Flaky | 50 plus 2 per result, at most 85 |
| 3 | History: passed at least 3 times in a row, with at most 1 failure in the 30-day history (this one included) | Product Bug | 70 |
| 4 | Out of memory | Infrastructure | 75 |
| 5 | Connection refused or reset | Infrastructure | 70 |
| 6 | Timeout | Infrastructure | 65 |
| 7 | HTTP 5xx | Infrastructure | 70 |
| 8 | DNS failure | Infrastructure | 75 |
| 9 | Disk full | Infrastructure | 75 |
| 10 | Network unreachable | Infrastructure | 75 |
| 11 | Resource exhaustion, such as too many open files | Infrastructure | 70 |
| 12 | TLS or certificate error | Infrastructure | 70 |
| 13 | Not found | Test Data | 65 |
| 14 | Setup or fixture failure | Test Data | 60 |
| 15 | Null reference | Automation Defect | 65 |
| 16 | UI locator not found | Automation Defect | 65 |
| 17 | Missing class or module | Automation Defect | 70 |
| 18 | Flaky keywords, such as "intermittent" or "race condition" | Flaky | 55 |
| 19 | Assertion failure | Product Bug | 55 |
| 20 | Authentication or permission failure | Test Data | 60 |
| 21 | Nothing matched | Unknown | 30 |

The order decides close calls. A message that reads "504 gateway timeout" matches Timeout (row 6) before HTTP 5xx. A message that reads "expected 200 but was 403" matches Assertion failure (row 19) before the authentication rule.

**The ML classifier** is a gradient-boosting model trained on this instance's own data. Its labels are your confirmations and corrections, plus stored results with confidence 80 or more that nobody reviewed. Those unreviewed results count for less (weight 0.3) and are capped at 30% of the training set, except while there are fewer than 200 human labels: until then they fill the set up to 200. Training needs at least 200 samples, and a category needs at least 10 labels to be learned. Training runs each night at 03:10 UTC, or when an Admin clicks **Train now** under **Admin → AI → AI configuration**. A new model goes into service only if it scores at least 0.80 on held-out data. If it does not, the previous model stays.

**The confidence gate** compares each result's confidence with a threshold. The default is 80, and an Admin changes it under **Admin → AI → AI configuration**, in the **Pipeline Settings** card (**Confidence Threshold**). A result below the threshold is marked **Pending Human Review**. The highest keyword rule scores 75, so with the default threshold every keyword result is marked for review. That is by design: a rule match is a suggestion. An install with no reachable model and no trained classifier answers with the rules engine, so expect most results to carry the marker at first.

## 1. Read the Failures page

Open **Failures** in the sidebar (`/failures`). Pick a project, then a window: **24h**, **7d**, **14d**, **30d** or **90d**. The **Test suite** filter narrows the page to one suite.

![The top of the Failures page for the last 30 days: a banner reading Warning, Flaky, 40 tests intermittent, Stability 84/100, Pass rate 87.0%, Latest failing suite CheckoutSuite, and five tiles: Repeat failures 45, Flaky tests 40, Uncategorized 2%, Total executions 1774 and Median time to fix 24.9 h with 34 fixed.](images/failure-analysis-verdict-tiles.png)

*The banner and the five tiles for a 30-day window.*

The banner gives one verdict for the window. The page picks the first of these that applies:

| Verdict | When |
|---|---|
| Pending | No test passed, failed or broke in the window: there are no results, or only skipped ones |
| Stable | No failures and no flaky tests |
| Repeat failure | At least one test failed twice or more, and no test is flaky |
| Flaky | At least one test is flaky |
| First-time failure | There are failures, none repeated |

So one flaky test is enough to make the banner read **Flaky**. **Compare to previous window** opens a panel that sets failures, executions and pass rate beside the window before. Its pass rate for the current window is the banner's.

Under the tiles, **Top failing tests** lists the tests that failed most. Above the table, one **Last 14 days** strip shows which days had failures. Each row has a **Kind** badge, the failure count and a **Signal**: **Repeat failure**, **Flaky** with its flake rate, or **Flagged** when a person triaged the test as flaky. Click a row to see its latest error, the first 20 lines of the stack trace, its owner and a link to the run.

Each row has up to three actions:

- **Suspects** lists commits made since the test last passed, ranked with a score from 0 to 100. It has something to show only when your runs carry commit data.
- **Jira** files the failure as a Jira issue (QA Engineer). It is disabled until Jira is connected, and it does nothing while `AI_OFFLINE_MODE=true`.
- **Mute** proposes a quarantine for the test (QA Lead, one project selected, flag `flaky_auto_quarantine`). A reason is required. The proposal then waits for a QA lead under **Flaky tests › Proposed**. See [flaky-tests.md](flaky-tests.md).

The **⋯** menu has **Export CSV**, **Notify suite owner** (QA Engineer) and, only when at least half the failures are uncategorized, **Classify uncategorised failures** (QA Engineer). That last action sets one category on every uncategorized failure in the window: of the whole project, or of one suite if exactly one suite is selected. These count as human labels, and later analyses do not replace them. Use it only when you know the whole batch has one cause. For an hour afterwards, while you stay on the page, a notice offers **Undo**: it returns to uncategorized the failures that click tagged, and leaves alone any whose category was changed again since.

## 2. Work through the four tabs

Below the table are four tabs.

**Groups** shows "Failures grouped by error message". TestLookup takes the first line of each error message, replaces hex ids, timestamps and every run of digits with `#`, lower-cases it and keeps the first 80 characters. Results with the same signature are one group. For example, `Connection refused: orders-db:5432 (attempt 3)` and `Connection refused: orders-db:5432 (attempt 12)` both become `connection refused: orders-db:# (attempt #)`.

The table lists rank, failures, share, tests, runs, first seen, last seen, the group's main category and a trend. A signature that appears once is counted under **Seen once**. Results with no message are counted under **No error message**. The page returns up to 200 groups. **Bubbles** draws the groups by size, and **Related groups** links groups that fail in the same tests. The sub-tab **Systemic flake clusters** belongs to flaky analysis.

**By suite** shows "Results by suite": one stacked bar per suite with Passed, Failed, Broken, Skipped and Unknown. **Show 100%** turns counts into shares.

**Scatter** plots "Test duration vs failure rate". The medians split it into four quadrants: Slow and flaky, Fast and flaky, Slow and stable, Fast and stable. **Select slow and flaky** picks the quadrant that costs the most pipeline time.

**Categories** shows the kind chips and the "Failure category distribution" chart. The chart has six display buckets, which are not the six stored categories: Unknown, Assertion / product (Product Bug), Test code / data (Test Data, Automation Defect and Flaky together), Timeout, Network / 5xx and Infra / runner (the stored Infrastructure category).

![The Categories tab: kind chips All 161, Product 79, Test code 23, Infrastructure 55, Unknown 4, above a bar chart with six buckets: Unknown 4, Assertion / product 79, Test code / data 23, Timeout 0, Network / 5xx 0 and Infra / runner 55, and a Classification hints button at the top right.](images/failure-analysis-categories.png)

*Kind chips and the category chart for a 30-day window. Empty buckets stay visible.*

A result whose status is Broken and that has no category is counted as Infrastructure, because a test that could not run to its assertion is usually an environment problem.

## 3. Review one failure: confirm, correct, re-analyse

1. Open a run from **Runs**, open the **Tests** tab and click a failed test.
2. Read the **Triage result** card. The first line says who answered: "Produced by rules engine", "Produced by project hint" or "Produced by human review". The card shows the category, the confidence, a suggested root cause, the evidence and recommended actions.
3. If the category is right, click **Confirm**. The card shows "Confirmed — recorded for the training loop". Confirm stores a training label. It does not change the category or the confidence, and the review marker stays.
4. If it is wrong, click **Correct**. Pick one of the five categories, add an optional comment and click **Record correction**. The card then reads "Produced by human review" and "Corrected by a person", with confidence 95 and no review marker.
5. To run the analysis again for this one test, click **Analyse again**. The same order applies: correction, hint, then engine. In Auto mode, Analyse again does not re-check that the model is reachable. With a provider configured but unreachable, it tries the model, the call fails, and the rules engine answers. The card then names the fallback. The category and confidence are the same as the pipeline's rules answer.

A correction is matched to the test, in the same project, and the most recent one wins. For example, a test corrected to Product Bug in one build comes back as Product Bug at 95 in the next, with the card reading "Produced by human review". No engine is called for it.

Two more controls sit on the card. The **Pending Human Review** marker is a menu: you can set **Reviewed**, **Defect filed** (a tracker link is required), **False positive** or **Reproducible**. **Create Jira Defect** is disabled while a result is Pending Human Review, and it also needs a Jira project key.

The tabs under the card add context: **History** (results and categories across runs), **Similar failures** (needs the semantic index) and **Triage evidence**.

## 4. Add classification hints for known errors (QA leads)

A hint is a project rule: "when this field contains this text, use this category". Use it for errors your team already understands, such as a known unstable test database.

1. On **Failures**, select one project, open the **Categories** tab and click **Classification hints**.
2. Choose the **Field**: Error message, Test name, Suite or Class.
3. Choose the **Category**: Product bug, Infrastructure, Test data, Automation defect or Flaky.
4. Type the text in **Contains** (3 to 200 characters). Matching ignores case.
5. Click **Add hint**.

![A Triage result card that reads Produced by project hint, with the category Infrastructure, the label From a project hint, confidence 90%, and the suggested root cause: Classified by a project hint: error message contains "orders-db".](images/failure-analysis-hint-result.png)

*A failure classified by a hint. The card names the hint that matched.*

Hints apply to new analyses only. Existing results are not changed. When several hints match, the oldest enabled one wins. A project can have up to 50 hints. A hint result carries confidence 90, so with the default threshold it is not marked for review.

## 5. Compare two runs to find new failures

Open **Runs › Compare** (`/runs/compare`). **Compare latest** picks the two most recent completed runs of one suite and branch. Under **Manual historical comparison**, pick any **Left run (baseline)** and **Right run (target)** and click **Compare**.

![The Status changes panel of Run Compare: a flow chart from earlier-run statuses to later-run statuses, filter chips including All 7, New failures 1, Regressed 0, Still failing 4 and Fixed 2, and a table listing test_partial_refund as new failure, four tests as still failing and two as fixed.](images/failure-analysis-compare.png)

*Two builds of one suite compared: one new failure, four still failing, two fixed.*

Tests are paired by fingerprint. The chips filter the table:

- **New failures**: passed on the left and failed or broken on the right, or absent on the left and failing on the right.
- **Regressed**: not used yet. It stays at 0.
- **Still failing**: failing on both sides.
- **Fixed**: failing on the left, passing on the right.
- **Duration spikes**: passed on both sides and at least 3 times slower.
- **New tests**, **Removed**, **Renamed** and **Coverage changes** (a test that moved between executed and skipped).

The **Analysis** panel on the same page sets the two runs' stored analyses side by side: categories, new and resolved root causes, and tests whose category changed. It is built from stored results and needs no model. **Generate comparison report** asks for a written comparison report and needs the permission to trigger analysis.

## 6. Analyse a whole run and find shared causes

On a run, the **Analysis** tab shows the run-level result: a verdict line, a summary and **What failed**. With no model, the summary ends with "This summary was built from the stored results; no language model is in use."

To group the run's failures and look for shared causes, click **Deep analyse** (QA Engineer). This queues a deep analysis. Every stage of it has a rule-based fallback, so it also completes with no model.

![Two proposed clusters from a deep analysis of one run. The first groups 3 failures in 3 tests under the error "Connection refused: billing-api:8443", with the root cause "Network connectivity issue: connection refused or reset" and an estimated confidence of 70%. The second groups 2 failures in 2 tests under one assertion error, at 55%.](images/failure-analysis-run-clusters.png)

*Proposed clusters for a run with five failures and two shared causes. Each is labelled as a suggestion.*

After it finishes, **What failed** lists each cluster with the number of tests in it and the buttons **Open test case**, **Decision trail** and **File defect**. **Proposed clusters** shows up to three clusters with a suggested root cause and a confidence. The tab also shows a composite risk score with its weights, and an **Analysis history** list where each run of the analysis is a version you can compare. With no model, the reasoning line says the recommendation was derived deterministically. The verdict on this tab describes one run. It is not the release decision; that is the release gate, covered in [release-go-no-go.md](release-go-no-go.md).

The **Root cause** page (`/deep-investigate`, linked from the Failures sub-navigation) does the same per run with more control. Pick a run, check the **Pre-scan** (failures grouped by signature) and the cost estimate, optionally limit the run to some groups under **Run configuration**, then click **Deep analyse**. The **Agent Investigation** section on that page (labelled *hypothesis loop*) also runs with no language model: it tests five explanations with fixed rules. With a model it adds one re-weighing call per explanation and a written narrative.

Deep analysis is on by default. An Admin can turn it off under **Admin → AI → AI configuration**. A request is then refused with a message that says so.

## 7. Assign failures and track them in the Inbox

When a run finishes, each failed or broken test is assigned to one person: the suite owner if there is one, then an owner from a path rule, then one of the project's QA leads. A repeat failure of the same test lands with the same person.

Open **Inbox** in the sidebar, or click **Open triage queue** on the Failures page.

- A QA engineer sees **Assigned to me**: their own failures that are still pending review.
- A QA lead or Admin opens on **Team failures**, every unresolved failure in the project, and can switch to **Mine**.

Each row shows the test, its error, the suite, the run, how many times it failed and its age. There are two actions:

- **Update status** resolves the row. Choose **Reviewed & approved**, **Defect created**, **Automation script issue**, **Flaky test** or **Won't fix**, and add a note. The assignee, a QA lead or an Admin can do this. The row then leaves the list.
- **Reassign** moves the failure to someone else (QA Lead or Admin). The only valid targets are the suite owner and the project's QA engineers.

The list covers 24 hours, 7, 14 or 30 days and refreshes every 30 seconds.

## 8. Search across failures

Press `/` or click the search box in the top bar, type part of an error message and press Enter. The **Search** page opens in **Keyword** mode, which is a case-insensitive substring match on test names, suite names, error messages and tags. Use the **Tests** scope to keep only test results. For example, searching for a host name returns the tests whose error message names that host.

Keyword mode needs no model. **Semantic** and **Hybrid** modes rely on a semantic index of tests. The page shows how many documents that index holds. While it holds none, use Keyword mode.

## Reading the numbers

| Number | Where | What it means |
|---|---|---|
| Stability N/100 | Failures banner | A weighted score: pass rate 35, categorization 20, flake-free 20, time to fix 25. When time to fix is not measured, the other three are re-weighted. Open **How this score is computed** for the parts. |
| Pass rate | Failures banner | Passed results divided by passed, failed and broken results in the window. Skipped results are left out. Shows "—" when nothing passed, failed or broke. |
| Repeat failures | Tile | Tests that failed 2 or more times in the window. |
| Flaky tests | Tile | Tests with at least 3 results, a failure share between 5% and 95% and at least 2 changes between pass and fail, plus tests a person flagged as flaky. |
| Uncategorized | Tile | Share of failed and broken results whose category is Unknown or missing. |
| Median time to fix | Tile | Median time from a test's first failure to its next pass. Shown in hours under 36 hours, otherwise in days. "Not measured" below 5 fixes. |
| Share | Groups tab | The group's failures divided by all failures in the window. |
| Confidence | Triage result card | The score the engine claimed: a rule band, the classifier's own score, 90 for a hint, 95 for a correction. It is not a measured success rate. |
| Pending Human Review | Triage result card | The confidence is below the threshold (default 80). |
| Risk N/100 | Run Analysis tab | A composite score for one run after deep analysis. The tab lists its weights. |

## Automate it

**API.** Send an API key in the `X-API-Key` header. All paths start with `/api/v1`.

```bash
export TESTLOOKUP_URL="https://testlookup.example.com"
export TESTLOOKUP_API_KEY="qai_your_api_key_here"

# Failure groups, categories with kinds, and top failing tests for 30 days
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" "$TESTLOOKUP_URL/api/v1/analytics/failure-groups?project_id=<project-id>&days=30"
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" "$TESTLOOKUP_URL/api/v1/analytics/failure-categories?project_id=<project-id>&days=30"
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" "$TESTLOOKUP_URL/api/v1/analytics/top-failing?project_id=<project-id>&days=30&limit=15"

# The stored analysis of one failed test, then a fresh analysis of it
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" "$TESTLOOKUP_URL/api/v1/analyze/<test-case-id>"
curl -s -X POST -H "X-API-Key: $TESTLOOKUP_API_KEY" -H "Content-Type: application/json" \
  -d '{"test_case_id": "<test-case-id>"}' "$TESTLOOKUP_URL/api/v1/analyze"

# Compare two runs, start a deep analysis (QA Engineer; the JSON body is required), read its clusters and findings
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" "$TESTLOOKUP_URL/api/v1/runs/compare?left=<run-id>&right=<run-id>"
curl -s -X POST -H "X-API-Key: $TESTLOOKUP_API_KEY" -H "Content-Type: application/json" \
  -d '{"mode": "deep"}' "$TESTLOOKUP_URL/api/v1/deep-investigate/<run-id>"
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" "$TESTLOOKUP_URL/api/v1/deep-investigate/<run-id>/clusters"
curl -s -H "X-API-Key: $TESTLOOKUP_API_KEY" "$TESTLOOKUP_URL/api/v1/deep-investigate/<run-id>/findings"
```

Other endpoints in this area:

| Endpoint | Use | Role |
|---|---|---|
| `GET /analytics/flaky-tests` | The flaky list behind the tile | Any |
| `GET /analyze/<test-case-id>/triage-evidence` | The evidence behind one result | QA Engineer |
| `POST /feedback/<analysis-id>` | Confirm or correct (`rating`, `corrected_category`, `comment`) | Rating: any member. Correction: QA Engineer |
| `GET`, `POST /projects/<project-id>/classification-hints` | List and add hints | Write: QA Lead |
| `GET /me/assigned-failures?scope=mine` or `team` | The Inbox list | `team`: QA Lead |
| `PUT /me/assigned-failures/<test-case-id>/triage` | Update status | Assignee or QA Lead |
| `PUT /me/assigned-failures/<test-case-id>/reassign` | Reassign | QA Lead |
| `GET /search?q=<text>&project_id=<project-id>` | Keyword search | Any |
| `GET /deep-investigate/<run-id>/pre-scan` | Signature groups before a deep run | Any, with access to the run |
| `GET /runs/<run-id>/decision-trail` | The stages and evidence of the last analysis | Any, with access to the run |

**CLI.** The CLI reads `TESTLOOKUP_URL` and `TESTLOOKUP_API_KEY`. A profile saved with `testlookup auth login` takes precedence over these variables. The same guide shows how to create an API key. Install the CLI from your instance or from the repository, as described in [Getting started for developers and SDETs](../getting-started/developer-sdet.md).

```bash
testlookup tests list <run-id> --status FAILED     # failed tests of a run
testlookup tests get <run-id> <test-id>            # one test with its error
testlookup search --types test_case "orders-db"    # search test results
testlookup intelligence show <run-id>              # run-level analysis summary
testlookup deep start <run-id>                     # queue a deep analysis
testlookup deep status <run-id>
testlookup deep clusters <run-id>
testlookup deep findings <run-id>
testlookup ai-history <run-id> --diff 1..latest    # what changed between versions
testlookup compare-ai <run-id>                     # analysis vs the previous run
```

`compare-ai --fail-on-verdict-regression` exits with code 8 when the run's analysis verdict got worse than the baseline's, which lets a CI job stop on it.

**MCP.** The MCP server signs in with a username and password or a token, not an API key. Read tools for this area: `get_failure_categories`, `get_top_failing_tests`, `get_flaky_tests`, `get_ai_analysis_summary`, `search_tests`, `global_search`, `get_run_intelligence`, `get_failure_clusters`, `get_deep_findings`, `get_decision_trail`, `get_ai_history`, `diff_ai_versions` and `compare_ai_with_previous`. `trigger_ai_analysis` and `trigger_deep_analysis` start work. `correct_classification`, `record_fix_outcome` and `assign_failure` are write tools: each call waits until a person approves it in the browser. There is also a resource, `testlookup://runs/{run_id}/failures`, and a prompt, `investigate_failure`. See [CLI, SDK and MCP](../../../../user-guide/cli-sdk-mcp.md).

## Good to know

- **What needs a language model or the semantic index.** The LLM analysis mode, the **Similar failures** tab, and Semantic and Hybrid search. The Investigator does not: a model only refines its rule-based verdict. Everything else in this guide runs on rules, stored data and, once trained, the ML classifier.
- **An unreachable model falls back.** If a provider is configured but does not answer, the rules engine answers and the card says why, for example that the model could not be reached or returned an error, and that the result came from the rules engine.
- **Groups use the first line only.** Two failures with the same first line and different stack traces are one group. Only the first 80 characters of the normalised line count.
- **The rules engine reads the message, not the stack trace.** An error whose message is empty or generic comes back as Unknown at 30. A hint on the test name, suite or class is the way to classify those.
- **Confirm and Correct do different things.** Confirm stores a training label and leaves the category, the confidence and the review marker as they are. Correct also changes the stored category, sets confidence 95 and is reused the next time the same test fails in that project.
- **Review is rarely a blocking step.** "Pending Human Review" is a marker. Two things wait on it by default: **Create Jira Defect** on the card is disabled while the marker is set, and promoting a low-confidence cluster to a defect waits for a QA Lead.
- **The ML classifier is shared.** One model serves the whole instance. A project can be excluded from training (`exclude_from_model_training`). Until a model is trained, Auto mode never uses the classifier.
- **Outbound actions are off in offline mode.** With `AI_OFFLINE_MODE=true`, Jira filing and suite-owner notifications do nothing.
- **Windows have limits.** The Failures page offers up to 90 days. The failure-groups endpoint accepts up to 365.
- **The same engine answers a whole run.** A change of analysis mode applies to the next analysis that starts, not to one already running.

## Related

- [Getting started for QA engineers](../getting-started/qa-engineer.md): the first review of a failed test, step by step.
- [Getting started for QA leads and release managers](../getting-started/qa-lead-release-manager.md)
- [flaky-tests.md](flaky-tests.md): detection, quarantine and the Proposed queue.
- [release-go-no-go.md](release-go-no-go.md): how failures feed the release decision.
- [ai-and-llm-setup.md](ai-and-llm-setup.md): choosing the analysis engine and connecting a model.
- [agents-and-assistants.md](agents-and-assistants.md): the agents behind deep analysis.
- [quality-metrics.md](quality-metrics.md) and [reports-and-sharing.md](reports-and-sharing.md)
- [AI features](../../../../user-guide/ai-features.md), [Issue trackers and defect automation](../../../../user-guide/defects.md) and [Working with runs](../../../../user-guide/working-with-runs.md)
- [Feature flags](../../../operations/feature-flags.md) and [Configuration](../../../operations/configuration.md)
- The in-app guide at `/docs/failure-analysis` and `/docs/inbox` on your instance.
