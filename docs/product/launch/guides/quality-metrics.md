# See test quality over time: metrics and execution coverage

TestLookup is an open-source software test intelligence product. It stores every test run you send it and turns the results into pass rates, trends, suite health and a picture of which tests ran. Every figure on the Home, Runs, Suites, Trends, Coverage, Explorer and Value pages is explained below: what it counts, what it leaves out, and why two pages can show different numbers for the same project. None of it needs a language model.

![One window of results counted three ways: 3 runs, 120 executions and 40 unique tests. Of the 120 executions 105 passed, 6 failed, 3 are broken and 6 were skipped, so the pass rate is 105 divided by 114, or 92.1%, with skipped results left out. With no gate policy published, the Trends chart marks under 90% as No-Go, 90% to 95% as below the Go line and 95% or more as Go.](../diagrams/quality-metrics.webp)

*One window of results, counted as runs, executions and unique tests, and how a pass rate is judged.*

## What you need

| To do this | Role | Also needed |
|---|---|---|
| Read Home, Runs, Suites, Trends, Coverage, Explorer, Search and Value | Any project member | At least one uploaded run. Charts over time need runs on several days |
| Pin a note on the Trends cadence strip | QA Engineer or higher | One project selected |
| Email the Trends report | QA Lead or higher | A mail relay saved and enabled in **Admin → Integrations → Email (SMTP) & channels**, and outbound delivery allowed |
| Change the Value assumptions | QA Lead or higher | One project selected |
| Read the same figures from the API, the CLI or an agent | An API key with the `project:read` scope | The CLI or the MCP server, set up as in [Getting started for developers and SDETs](../getting-started/developer-sdet.md) |

- **No language model is needed.** Every figure on these pages is a count or a ratio. All of it works with `AI_OFFLINE_MODE=true`, which is the default.
- **No feature flag is needed** for any of these pages.
- **Data.** If the project has no runs yet, send some first: see [Getting started for developers and SDETs](../getting-started/developer-sdet.md). The steps below build on steps 2 and 3 of [Getting started for QA engineers](../getting-started/qa-engineer.md).

## How it works

### Runs, executions and tests

Three words are easy to mix up, and each page counts one of them.

- A **run** is one upload or one streamed build.
- An **execution** is one test result inside a run. A run of 40 tests adds 40 executions.
- A **unique test** is one test identity, however many times it ran. Three runs of the same 40 tests give 3 runs, 120 executions and 40 unique tests.

The Coverage page labels a suite's executions as "runs" in its breakdown ("143 runs" for CheckoutSuite in the screenshot in step 5). Read that figure as executions.

### The pass rate

A pass rate is passed divided by passed plus failed plus broken. Skipped results are left out of both sides. Results with an unknown status are left out the same way. A window with nothing but skipped results shows 0%.

The rate for a window is pooled: all passed executions in the window divided by all evaluated executions. It is not the mean of the runs' own rates, so a large run weighs more than a small one. Two places differ, and both are listed in [Reading the numbers](#reading-the-numbers): the **Suites** list and the **Avg pass rate** in the Runs banner.

### The time window and its two clocks

Most pages have window buttons: **24h**, **7d**, **14d**, **30d** and **90d**. The window you pick is stored in your browser and shared between pages. The default is 30 days. Two details matter:

- **Trends** opens on 14 days until you pick a window there.
- A page that does not offer your stored window shows its nearest option and leaves your choice unchanged. **Value** offers 7, 14, 30, 90 and 365 days. **Explorer** offers 7, 14, 30 and 90.

Every run has two times: when it executed and when TestLookup received it. They are the same unless an upload sets the execution time, for example `testlookup upload --executed-at` for results from an earlier day. The pages do not all use the same clock.

| Windowed on the execution time | Windowed on the received time |
|---|---|
| Home tiles and charts, the Runs list, the Trends headline and **Volume** tab, Explorer, the heatmaps and the scatter chart, the coverage map, **Run cadence** on Coverage | The other Coverage figures and the suite breakdown, **Top failing** and **Failure categories** on Home, the Trends **Execution time** tab, the suite detail tiles and its **Tests** and **Runs** tabs, **Median time to fix**, Value, and the run and execution counts under each chart |

Days on charts are UTC days. The Home **Total executions** tile counts a rolling window of 24-hour periods, while the charts and the Trends tiles count UTC calendar days ending today, so the two can differ by part of a day.

### "vs prev period"

A delta compares the selected window with the same number of days immediately before it. On Home every delta is the relative change in percent, the pass rate included: a pass rate that goes from 80% to 88% reads "Up 10%". On Trends the pass-rate delta is the difference in percentage points: the same move reads "Up 8 pp".

TestLookup shows a delta only when the comparison is fair: the project's first run must be no later than the start of the previous window, and the previous window must hold at least 3 runs. Otherwise the tile reads "no earlier period to compare". **New failures · 24h**, **Flaky tests** and **Active defects** are not compared with an earlier period. Their tiles always read "No change vs prev period": ignore that line.

## 1. Read the Home dashboard

1. Click **Home** and select one project in the top bar.
2. Pick a window. The five tiles follow it, except where the table in [Reading the numbers](#reading-the-numbers) says otherwise.
3. Read the two charts under the tiles. **Pass rate trend** draws the pass rate per day as a line and executions per day as bars. **Status breakdown** splits the window's executions into passed, failed, broken and skipped.

![The Home charts for one project over 30 days: a pass rate line between 85% and 100% above daily execution bars, and a status ring of 1,356 executions with 1,221 passed, 68 failed, 5 broken and 62 skipped](images/quality-metrics-home-charts.png)

*Pass rate trend and Status breakdown on Home, 30-day window.*

4. Open **How this verdict is decided** to see what set the readiness banner. With no published gate policy, the banner uses a built-in rule:

   | Banner | Rule |
   |---|---|
   | **Go** | Pass rate of 95% or more, no active defects, and at most 5 flaky tests |
   | **Conditional** | Pass rate of 85% or more and at most 5 active defects |
   | **No-Go** | Anything else |
   | **Pending** | No runs in the window |

   When a gate policy is published for the project or the deployment, the banner uses that policy's pass-rate bands and hard caps instead, and the panel names the policy. The default bands are 99, 95 and 90: Go from 95% (between 95% and 99% the banner adds that the pass rate is one band below the top), Conditional from 90%, No-Go below. A hard cap on open critical defects, flaky tests or new failures forces No-Go whatever the pass rate.

5. Under the charts, **Top failing** lists the tests with the most failed or broken results, with a **Failure categories** chart. Each chart has **View as table** and an **Export** menu with **PNG image**, **SVG image** and **CSV data**.

The banner is a signal for the project in the window. It is separate from the recommendation on a single run and from the recorded decision for a release. Those are covered in [Track testing progress for a release and decide Go or No-Go](release-go-no-go.md).

## 2. Follow the trend

1. Click **Trends**. The page has four tabs: **Volume**, **By suite**, **Execution time** and **Heatmap**.
2. Read the tiles: **Pass rate** with its delta, **Days with runs** ("30 / 30" in the screenshot below; a project younger than the window is counted against the days since its first run), **Executions** by status, **Suites** and **Last run**.
3. Read **Pass rate trend**. The dashed line is the Go line and the shaded area is the No-Go zone. With no published policy they sit at 95% and 90% ("default bands"). With a policy they follow its bands. With no policy, the shaded zone on Trends (under 90%) and the built-in Home rule (No-Go under 85%) do not match: a pass rate of 87% is shaded on Trends and can still read Conditional on Home. The sentence above the chart states the window's rate, its distance from the Go line, and the last 7 days against the 7 before.

![The Trends page for one project over 30 days: tiles for pass rate 94.4%, 30 of 30 days with runs, 1,356 executions, 4 suites and last run today, above a chart with a pass rate line near the dashed 95% Go line and one execution bar for every day](images/quality-metrics-trends.png)

*Trends at 30 days: the tiles, the Go line at 95% and the No-Go zone below 90%.*

4. Switch on **7-day moving average** or **Trend line** to smooth the line. Drag across the strip under the chart to zoom. Zooming does not change the page filters.
5. Open **How this score is computed**. The confidence score, from 0 to 100, says how far to trust the trend, not how good it is:

   | Part | Weight | Full marks when |
   |---|---|---|
   | Data coverage | 40% | Every day since the first run in the window has a run |
   | Sample size | 25% | The window holds 100 executions or more |
   | Variance stability | 20% | The daily pass rate barely moves. A standard deviation of 30 points scores zero |
   | Tag quality | 15% | Every execution belongs to a named suite |

   Under 33 is Low, 33 to 65 is Moderate, 66 or more is High. The verdict beside it is **Pending** (no executions), **Insufficient data** (Low, or fewer than 3 days with runs), **Trend declining** (the later half of the days with runs averages more than 10 points below the earlier half), **Trend healthy** (High) or **Trend mixed** (Moderate). The decline test comes first, so a High score can still read **Trend declining**.

6. Use the other tabs:
   - **Volume** also shows **Run cadence**, one dot per day, and **Daily breakdown**. A QA Engineer can **Pin a note** on a day or a gap, for example to explain a freeze.
   - **By suite** draws **Pass rate by suite** and a **Suite pass rates** table. **Compare** puts suites side by side.
   - **Execution time** shows **Wall clock**, **Test time (summed)**, **Parallelism** and **Runs**, then wall clock against test time per day, time by suite with p50 and p95, **Biggest regressions**, the **20 slowest tests (p95)**, a duration distribution and **Export CSV**. A suite is a regression when the median of its last 5 runs is at least 1.5 times the median of the 20 before, on the same branch.
   - **Heatmap** colours each suite's pass rate for each day. Sort the rows by **Worst first**, **Name** or **Most executions**.
7. Open the **⋯** menu for **Export PDF**, **Email report…** and **Compare runs**. **Export PDF** works for every role and uses the page's window, suite and release. **Email report…** is for QA leads. Project members you select receive the report. An address you type that is not a member receives only a notice that a report was sent. You can type up to 5 addresses and send to 10 recipients in all. It needs the mail relay in **Admin → Integrations → Email (SMTP) & channels**. Without one, the dialog reads "Email is not configured". While `AI_OFFLINE_MODE=true`, outbound mail is blocked unless your administrator has allowed the relay.

## 3. Compare builds on the Runs page

1. Click **Runs**. Each row is one build: **Build**, **Signature**, **Status**, **Verdict**, **Tests**, **Pass rate**, **Timing** and **Actions**.
2. Filter by window, status (**Failed**, **Passed**, **In progress**), test suite, branch, verdict (**Go**, **Conditional**, **No-Go**, **No verdict**) or a search term.
3. Read the banner: **Last green**, **Red streak** and **Avg pass rate**. This average is the mean of the listed builds' own pass rates, so it can differ from the pooled rate on Home.
4. Open **How this verdict is computed** for the pipeline health score: Build success 40%, Fix velocity 25%, Metadata coverage 20% and Signature diversity 15%. A score of 66 or more is Stable and 33 or more is At risk. Metadata coverage is the share of runs that carry a branch, a release name and a duration.
5. Open **Build history** for the last 14 builds. Open a run and its **Timing** tab for wall clock, summed test time and parallelism.

## 4. Check suite health and owners

1. Click **Suites**. The list has no window: each row describes the suite as it stands now.
2. Read **Pass rate** with care. Here it is the share of the suite's tests whose latest result is passed, out of all tests with a latest result. Skipped and broken tests stay in the count, so a suite with skipped tests reads lower here than on Trends. **Failing** counts tests whose latest result is failed. **Executions** is the lifetime total. The rate shows a dash when no test has a passed or failed latest result.
3. Read **Owner**. When a suite has no owner of its own, the project's default QA lead is shown, marked "(project default)".
4. Open a suite. The tiles are **Tests run**, **Executions**, **Pass rate**, **Failed** and **Avg duration**, and the tabs are **Tests**, **Runs** and **Charts**. The **Pass rate** tile here is per execution over the window, so it differs from the list.
   - **Tests** lists each test with its pass rate, executions, average duration, last result and status.
   - **Runs** lists each build with passed, failed, skipped, pass rate and wall clock.
   - **Charts** holds run history, the pass rate trend, a test-by-run heatmap, a scatter of test duration against failure rate, and suite execution time.

## 5. See what ran on the Coverage page

Coverage here means execution coverage: which tests and suites ran in the window. The page says so above its map: "Test execution coverage — not code coverage". TestLookup does not import or report code coverage.

1. Click **Trends**, then the **Coverage** tab at the top. Pick a window.
2. Read the tiles: **Unique tests**, **Test suites**, **Total executions** with the change between the earlier and the later half of the window, **Pass rate** and **Run cadence** (days with a run out of days in the window).
3. Read **Suite coverage breakdown**. Each row is a suite: its number of tests, when it last ran, a bar of passed, failed and skipped executions, its executions, and its pass rate. A suite with only skipped results shows a dash for the rate. A last-run badge turns amber when the suite's last run is older than the project's usual gap between days with runs (at least one day).

![The Suite coverage breakdown for one project over 30 days: 13 suites, each with its number of tests, time since the last run, a bar of passed, failed and skipped executions, an execution count and a pass rate from 58% to 98%, and one suite with only skipped results](images/quality-metrics-coverage.png)

*Suite coverage breakdown at 30 days. The count labelled "runs" is executions. Results with an unknown status count in the total but not in a suite's bar.*

4. Open **How this score is computed**. The health score weighs four parts:

   | Part | Weight | Measured as |
   |---|---|---|
   | Pass rate | 35% | The window's pass rate, per execution |
   | Tag quality | 25% | The share of executions that belong to a named suite |
   | Days with runs | 25% | Days with a run out of days in the window |
   | Suite breadth | 15% | The number of suites, with 5 or more scoring full marks |

   With an expected run cadence configured, the third part is **Run cadence**: runs that arrived out of runs expected.

   A score of 66 or more is **Healthy**, 33 or more is **At risk**, anything above zero is **Blocked**, and zero is **Pending**. The panel also lists coverage gaps and links to the expected run cadence at `/settings/expected-runs`.

5. Use the three tabs below:
   - **Coverage map** draws one tile per suite, sized by its tests. **Colour by** offers **Pass rate**, **Days since last run** and **Flaky share**.
   - **Env × release heatmap** shows which environment and release combinations have results.
   - **History** charts the nightly coverage snapshots. It is project-wide: the suite and release filters do not apply.
6. Open the **⋯** menu for **Compare to previous window**, **Export CSV**, **Open triage queue** and **View all suites**.

## 6. Pivot one metric in the Explorer

1. Click **Trends**, then the **Explorer** tab.
2. Pick a **Metric**. There are 16: executions, passed, failed, broken, skipped, unknown, failures, retried tests, pass rate, failure rate, flaky tests, unique tests, run count, and duration p50, p95 and total.
3. Pick the **X axis**: **Day** or **Week**. Weeks are UTC and start on Monday.
4. Split the metric. **Lines** draws one line per project, release, suite, status, failure category, branch, environment, ingestion source or test. **Panels** draws one small chart per suite, release, branch, environment, status, failure category or ingestion source. You can use both at once.
5. Set **Y-scale** to **Shared** to compare panels on one scale, or **Own** to see the shape of each. Pick a **Window**.

![The Explorer set to pass rate, X axis Week, one line per suite, one panel, last 30 days: a chart titled Pass rate by suite with four weekly lines for the smoke, checkout, accounts and catalog suites, all between 85% and 100%, over five weeks](images/quality-metrics-explorer.png)

*Explorer: pass rate per week, one line per suite, in one panel.*

The page shows at most 12 panels, the values with the most executions. Runs with no value for the panel dimension, such as no branch, are not drawn, and the page says so. The footer of each panel counts the runs and executions received in the window, so after an upload for earlier days it can be larger than the chart above it. The choices are kept in the page address, so you can bookmark or send a chart.

## 7. Find one test's history

1. Type part of a test name in the top-bar search box and press Enter. On the **Search** page, set **Scope** to **Tests**. **Keyword** mode is a case-insensitive substring match and always works. **Semantic** and **Hybrid** need the optional vector store and an embedding model.
2. Or open a run, click a test in the **Tests** tab, and open **History** in the side panel. It shows the pass and fail counts for the last 30 days, the recent runs from oldest to newest, **Duration across runs** with p50 and p95, and when the test was first and last seen.
3. Click **Open full page** for the test's own page. It shows **Outcomes**, **Flips** (changes between pass and fail), **Runs with retries**, **Environments**, and a run history table with status, run, duration, failure category, suite and time.

For slow tests across the project, use the **Execution time** tab on Trends (step 2).

## 8. Save a view and read the Value page

**Saved views.** On Home, Trends, Coverage, Explorer, Failures, Defects and the Summary report, click **Views**, then **Save current view**. A view stores the page's filters and window. Tick **Share with the project** to let other members use it, or **My default for this page** to open the page with it. Only the owner can edit or delete a view.

**Value.** Click **Reports**, then **Value**. The headline is an estimate of engineering hours, built from counts in your data multiplied by default minutes per task. It is not a measured saving, and the page shows no currency.

| Assumption | Default |
|---|---|
| Triage time per failure that was classified or grouped for you | 20 minutes |
| Wait caused by a blocked run | 30 minutes |
| Time to file one defect | 15 minutes |

The FTE figure is the hours divided by 173.2 hours per month, scaled to the window. The tiles beside it are plain counts: **Defects grouped**, **Duplicates avoided**, **Flaky tests found**, **Releases blocked** and **Run reports**. A QA Lead can change the three numbers for one project under **Model assumptions**. **How is this calculated?** shows the method. The headline stays hidden until the project has at least 14 days between its first and last received run and the window holds at least one counted item. **By team** splits the hours by the team that owns each test.

## Reading the numbers

| Figure | Where | What it counts | Follows the window? |
|---|---|---|---|
| **Total executions** | Home, Trends, Coverage | Test results. One test in three runs is three executions | Yes |
| **Avg pass rate**, **Pass rate** | Home, Trends, Explorer, Coverage | Passed ÷ (passed + failed + broken), pooled over the window. Skipped and unknown-status results left out | Yes |
| **Pass rate** | Suite detail | Passed ÷ (passed + failed + broken) over the suite's executions | Yes, by received time |
| **Pass rate** | Suites list | Tests whose latest result is passed ÷ all tests with a latest result. Skipped and broken stay in the count | No. Latest result only |
| **Avg pass rate** | Runs banner | The mean of the listed builds' own pass rates | Yes |
| **vs prev period** | Home, Trends | Change against the same number of days just before. Home: relative percent for every tile, the pass rate included. Trends: percentage points for the pass rate. Needs 3 runs in the earlier period | Yes |
| **New failures · 24h** | Home | Failed or broken results received in the last 24 hours | No. Always 24 hours, by received time. Results uploaded for an earlier day count too. The release filter does not apply |
| **Flaky tests** | Home | Tests with at least 5 results among their last 10, 10% to 90% of them failed, and at least 2 changes between pass and fail | No. Each test's last 10 results. The release filter does not apply |
| **Active defects** | Home | Defects whose status is Open or In progress | No. All open defects. The release filter does not apply |
| **Release readiness** | Home banner | The built-in rule, or the published policy's bands and hard caps | Yes, through the pass rate |
| **GO line**, **No-Go zone** | Trends chart | 95% and 90% by default, or the published policy's bands | No |
| **Days with runs**, **Run cadence** | Trends, Coverage | Days with at least one run ÷ days in the window | Yes, by execution time |
| **Total executions** change | Coverage | The later half of the window against the earlier half, in percent | Yes, by execution time |
| Runs and executions under a chart | Explorer and other charts | Runs and executions received in the window, and how many the filters match | Yes, by received time |
| **Confidence** | Trends | How far to trust the trend: coverage, sample, stability, tagging | Yes |
| **Health** | Coverage | Pass rate, tag quality, days with runs, suite breadth | Yes |
| **Unique tests** | Coverage, Explorer | Distinct tests with a result in the window | Yes |
| **Wall clock** | Runs, Trends, suite detail | Elapsed time of a run, start to end | Yes |
| **Test time (summed)** | Runs, Trends | The sum of every test's duration | Yes |
| **Parallelism** | Runs, Trends | Test time ÷ wall clock. Under 1 means idle time around the tests | Yes |
| **p50**, **p95** | Trends, Explorer, test history | The median duration, and the duration 95% of results stay under | Yes |
| **Median time to fix** | Failures | Median time from a test's first failure to its next pass. Tests with a quarantine request or a Flaky triage, and tests that started failing 3 times or more in the window, are left out. Shown from 5 fixes | Yes, by received time |
| **Hours saved**, **FTE** | Value | An estimate: counts × the assumed minutes above | Yes, by received time |

A failure is a failed or broken result on Home, Trends, Explorer, Top failing and the flaky counts. The Suites list is the exception: its **Failing** column counts failed only.

## Automate it

Every page reads from the REST API. Send an API key in the `X-API-Key` header.

```bash
# The Home tiles and the readiness banner for one project, last 30 days
curl -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  "https://testlookup.example.com/api/v1/metrics/summary?project_id=<project-id>&days=30"

# The Trends confidence score and verdict, last 14 days
curl -H "X-API-Key: $TESTLOOKUP_API_KEY" \
  "https://testlookup.example.com/api/v1/analytics/trend-summary?project_id=<project-id>&days=14"
```

| Endpoint | Returns |
|---|---|
| `GET /api/v1/metrics/summary` | The Home tiles, deltas and readiness. `days` from 1 to 90, default 7 |
| `GET /api/v1/metrics/trends` | Executions and pass rate per UTC day |
| `GET /api/v1/analytics/trend-summary` | Confidence, verdict and the longest gap |
| `GET /api/v1/analytics/chart-data` | The Explorer: one metric, grouped and split |
| `GET /api/v1/analytics/coverage`, `/coverage-map`, `/coverage/history` | The Coverage figures, map and snapshots |
| `GET /api/v1/analytics/top-failing`, `/failure-categories`, `/time-to-fix` | Failure rankings and median time to fix |
| `GET /api/v1/analytics/execution-metrics`, `/execution/suite-history` | The Execution time tab |
| `GET /api/v1/analytics/heatmap`, `/test-scatter`, `/suite-detail` | The heatmaps and suite charts |
| `GET /api/v1/runs/{id}/timing` | One run's wall clock, test time and parallelism |
| `GET /api/v1/runs/{run_id}/tests/{test_id}/history` | One test across runs |
| `GET /api/v1/value-metrics`, `/value-metrics/methodology`, `/value-metrics/by-team`, `/value-metrics/export` | The Value page |
| `GET` and `PUT /api/v1/projects/{project_id}/value-metrics/assumptions` | Read or change the three assumptions. `PUT` needs QA Lead |
| `GET /api/v1/reports/trends/pdf` | The Trends report as a PDF |
| `GET` and `POST /api/v1/saved-views` | Saved views |

The CLI has the read commands. Set `TESTLOOKUP_URL` and `TESTLOOKUP_API_KEY` first.

```bash
testlookup analytics trends -p <project-id> --days 7
testlookup analytics chart --metric pass_rate --group-by week --group-by suite -p <project-id> --days 30
testlookup analytics execution -p <project-id> --days 30
testlookup runs list -p <project-id> --size 10
testlookup runs timing <run-id>
testlookup tests list <run-id>
testlookup search "checkout"
```

An agent connected to the MCP server can read the same data with `get_dashboard_metrics`, `get_test_trends`, `get_coverage_report`, `get_chart_data`, `get_execution_metrics`, `get_run_timing`, `get_top_failing_tests`, `get_failure_categories`, `get_flaky_tests`, `list_test_runs`, `get_run_details`, `get_test_case`, `search_test_cases` and `global_search`. See [Automate analysis with agent workflows and AI assistants](agents-and-assistants.md).

## Good to know

- **Coverage is execution coverage.** It shows which tests and suites ran. TestLookup does not import or report code coverage.
- **Two pages can disagree and both be right.** Check three things first: the window, the clock (execution time or received time), and whether the figure counts executions or tests.
- **Results uploaded for an earlier day** appear on their execution day on Home, Trends and Explorer. Coverage, Top failing, the Execution time tab, Median time to fix and Value place them on the day they were received. **New failures · 24h** counts them for 24 hours after the upload. When a whole history is uploaded at once, **Median time to fix** reads close to zero, because every result was received in the same minute.
- **The Suites list uses its own pass rate.** Skipped and broken tests lower it. The suite's own page and Trends **By suite** show the per-execution rate over a window.
- **A delta needs history.** A project younger than two windows, or with fewer than 3 runs in the earlier window, shows "no earlier period to compare".
- **A test is marked deleted after 5 runs without it.** A test absent from the project's last 5 received runs, whatever suite they ran, gets the status **DELETED** in its suite's **Tests** tab. It stays on the coverage map while it still has a result in the window and drops off after that. It becomes active again the next time it runs. A project that sends many small runs between full runs can see this. An administrator can change the number with `CANONICAL_DELETION_WINDOW_RUNS`.
- **The Home banner is not a release decision.** It never blocks anything. A run's recommendation and a release's recorded decision are separate and have their own rules.
- **Value is an estimate.** It multiplies counts by assumed minutes. It does not measure time and shows no currency.
- **Operational metrics** of the service itself (Prometheus) have no page in the app. See [Operational metric dimensions](../../../operations/metric-cardinality.md).

## Related

- [Getting started for QA engineers](../getting-started/qa-engineer.md): the first look at Home and Runs.
- [Getting started for QA leads and release managers](../getting-started/qa-lead-release-manager.md): the release gate and the recorded decision.
- [Getting started for developers and SDETs](../getting-started/developer-sdet.md): uploads, API keys and the CLI.
- [Find out why tests failed](failure-analysis.md): Top failing tests, categories and Median time to fix.
- [Detect, score and quarantine flaky tests](flaky-tests.md): the three flaky counts and their rules.
- [Track testing progress for a release and decide Go or No-Go](release-go-no-go.md): gate policies, bands and hard caps.
- [Report on testing and share the results](reports-and-sharing.md): the Summary report and exports.
- [Dashboards](../../../../user-guide/dashboards.md), [Value metrics](../../../../user-guide/value-metrics.md) and [Working with runs](../../../../user-guide/working-with-runs.md) in the user guide.
- The in-app guide at `/docs/dashboards` on your instance.
