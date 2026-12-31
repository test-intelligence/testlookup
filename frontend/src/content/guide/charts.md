# Charts and visual analysis

How to read, explore and export the charts on every report page.

> **Important.** A chart never fills a gap with zero. A day or a test with nothing to measure shows **—** and "Not measured", with the reason. Read the footer's scope before reading the shape.

## Reading any chart

Every chart sits in the same frame, so these parts mean the same thing everywhere:

| Part | What it tells you |
|---|---|
| **Title** | What is measured, for example "Pass rate trend" |
| **Takeaway** | One sentence under the title, such as "Down 3.1 pts in 30 days", when the data supports one |
| **Badges** | A filter the server could not apply to this chart, for example "Not filtered by release" |
| **Footer** | "Showing top N of M" when lines were folded into **Other**, and the totals: "N of M runs · N of M executions" |
| **—** | Not measured: there was nothing to count. It is never drawn as 0 |

### Pass rate and skipped tests

A pass rate counts **passed, failed and broken** results. Skipped and unknown results are left out of both sides of the fraction. A day where every test was skipped has no pass rate: the line has a gap there, not a drop to 0%.

### When a chart has nothing to show

| Message | Meaning | What to do |
|---|---|---|
| "No runs have been ingested for this project yet" | The project has never received a run | **Ingest test results** |
| "No data matches the current filters" | Runs exist, but not in this scope | **Clear filters**, or widen the window |
| "No executions in this window" | Runs exist, but none in these days | Widen the window |

### When a chart cannot load

- **"Could not load this chart"** shows the error and a **Request ID**. Press **Retry**. If it keeps failing, include the request ID when you report it.
- **"Waiting to retry"** means you made too many requests in a short time. The chart says how long it will wait ("This chart will try again in N s") and retries by itself, up to three times. After that, press **Retry**.
- **"You do not have access to this project"**: ask a project admin for membership.
- **"Your session has expired"**: **Sign in** again.
- **"A new version is available"**: TestLookup was upgraded while the page was open. Press **Reload**.

While new data loads after a filter change, the previous chart stays on screen, dimmed, so the page does not jump.

## Interacting with a chart

- **Tooltip.** Hover a point or bar. The tooltip opens beside the mark, not over it, and stays long enough to move the pointer onto it.
- **Legend.** Select a series to hide or show it. **Shift**+select shows that series alone; **Show all series** brings the rest back.
- **Zoom.** Time charts have a range brush underneath. Drag across it, or click a first and a last day. The page filters do not change: the footer says "Zoomed to …", and the summary, the table and any export cover the zoomed days only. **Reset zoom** returns to the page window; **Apply as time filter** makes the zoom the page's window.
- **Table.** **View as table** shows the numbers behind the chart; **Hide table** closes it. When lines were folded into Other, **View the top N as a table** lists them.
- **Full screen.** The **Full screen** button enlarges the whole chart, with its title, legend and footer, in larger type. **Escape** or **Exit full screen** returns.
- **Presentation mode.** Turn it on from the account menu in the top bar. It uses larger type and stronger contrast across the whole app, for screen sharing and wall displays. It is remembered in this browser only.

## Filtering the page from a chart

Hold **Shift** (or **Ctrl**/**Cmd**) and click a suite or release in a chart, or use **Filter page by this** in the point's readout. A plain click drills down or opens rows instead.

- A **suite** sets the page's **Test suite** filter. This works on Trends, Coverage and Failures.
- A **release** sets the release in the top bar. This needs one project selected, not All Projects.
- The project is never changed from a chart: choose it in the top bar.

A message confirms the change, for example 'Page filtered by CheckoutSuite (clear: "All suites")'. Clicking another mark replaces the filter; it does not add to it.

## Exporting a chart

Every chart has an **Export** menu:

| Format | Contains |
|---|---|
| **PNG image** | The chart as drawn |
| **SVG image** | A scalable drawing, for documents and slides: its text stays text (selectable, searchable), never a picture of the chart |
| **CSV data** | The values behind the chart. Unmeasured points are empty cells, not zeros |

**Light background** (in the same menu) makes the PNG and the SVG come out on the white card and the text colours of the **Lab** theme, whatever theme you are using (**Paper** included) — for slides and print. It works for every 2D chart, the heatmaps, the coverage map, the scatter and the status flows included; the menu stays open while you switch it.

Each file records where it came from: the project, release, suite, window (in UTC), totals, when it was generated and the app version, plus the zoom when one is applied. File names follow `testlookup_<chart>_<project>_<date-time>Z`.

A 3D view exports its 2D chart: the image and the data are the same points. **Light background** is not offered there (`Light background (not for this chart)`).

For a whole report as a PDF or Excel file, see [Reports and exports](/docs/reports).

## What each page adds

| Page | Charts |
|---|---|
| **Home** | Pass rate trend, status breakdown, top failing tests, failure categories |
| **Trends** | Pass rate by suite (with a small line per suite in Suite pass rates), Compare, execution time (wall clock vs test time, by suite, regressions, the 20 slowest tests, the duration distribution), test duration (p50 / p95), and the suite-by-day heatmap; notes on the pass rate trend |
| **Coverage** | The test coverage map, heatmaps of suite pass rate by environment or by release, and the coverage history (**History** tab) |
| **Failures** | Failures grouped by error message, systemic flake clusters, the drill-down, and the duration-versus-failure-rate scatter |
| **Suite detail** | Test results by run (heatmap), the test scatter, and the suite's execution time per run |
| **Reports** | Status breakdown, results by suite, failures by test, pass rate trend |
| **Run gate** | Pass rate by release and failure cluster share, under **Context** |
| **Compare** (under Runs) | Status changes between two runs |

### Trends

- **Pass rate by suite** draws the 7 busiest suites and folds the rest into **Other**. **Customise** changes the metric, the line dimension (suite, environment, branch or release), day or week buckets, the number of lines, the chart type and the scale. Options that do not fit the data are shown with the reason. **Reset to default** restores the chart.
- **Suite pass rates** (beside it) draws each suite's daily pass rate as a small line under its name — the same line "Pass rate by suite" draws, so a day without runs is a break. A suite that is not among the 7 busiest shows `—`, and its tooltip says why. The compare icon after a suite's name opens [Run compare](/docs/runs#comparing-two-runs) for its latest two runs.
- **Overlays.** **7-day moving average** and **Trend line** draw over the pass rate. Days that are unusual for the series are marked "Flagged as unusual". The trend line needs at least 7 days with runs.
- **Execution time** (the tab's first section) is described in [Execution time](#execution-time) below.
- **Test duration (p50 / p95)** shows the typical and the slow end of test durations. A day without timings is a gap.
- **Compare** draws suites or releases you choose on one chart. It starts with the 3 busiest suites; pick others with **Suites** and **Releases** in the card (releases need one project selected). **Customise** on Compare holds its **Metric** (pass rate, failures or executions) and **Compare by** (one line per suite, per release, or per suite and release — colour is the suite, the dash is the release —, up to 8 lines), with the options it does not offer and why. Your suites and releases are in the page link, so sharing the link shares the comparison.
- **Suite pass rate by day** is a heatmap of the 40 suites with the most failures.

### Notes on the timeline

A **note** marks a UTC day or a range of days on a project's time charts — a release freeze, an outage, a runner change — so a dip is read with its reason beside it. "Pass rate trend" on **Trends** and **Coverage › History** draw every note of the window: a one-day note as a dashed line, a range as a shaded band, each labelled with the start of its text; **Notes (n)** in the chart's toolbar lists them with their dates and author.

- **Pin a note** (QA engineers and above) is in the **Run cadence** card: press on a day of the cadence strip and drag to choose a range (a click is one day), or use the button, or **Pin a note for these days** on a run-gap callout. A note is 1 to 280 characters, and may be for the selected suite only.
- A note for one suite shows only while the page is filtered to that suite; a project-wide note always shows.
- The author and QA leads can edit or delete a note. Everyone in the project can see every note.

### Where the trend score comes from

The trend [verdict](/docs/concepts#v), its confidence score, the variance and the run gap are computed by the server from the same data as the page's charts, so the score in the disclosure, the run-gap callout and an emailed or exported report always agree.

### Execution time

**Trends › Execution time** (`/trends?tab=durations`) shows how long your runs took, for the page's project, window, release and suite filter. A run has two durations, and the tab keeps them apart:

- **Wall clock** — how long the run took on the clock. When a report carries no timestamps (an older JUnit file, for example) the [wall clock](/docs/concepts#w) is **not reported**; the summed time never stands in for it.
- **Test time (summed)** — every test's duration added up. Tests that ran in parallel are each counted in full, so it can be far longer than the wall clock.
- **Parallelism** — test time (summed) divided by the wall clock, over the runs that have both. 1.0× means the tests ran one after another.

From top to bottom:

- **Execution time** — the window's totals: wall clock, test time (summed), parallelism, and how many runs reported a wall clock. **How to read these figures** opens this section.
- **Wall clock vs test time per day** — the two figures as two lines. A day with no run, or no run that reported a wall clock, is a gap with the reason in its tooltip, never 0 ms. A one-day window shows no trend.
- **Execution time by suite** — each suite's p50 and p95 of both figures, with the change against the previous window of the same length (**+12.5%** is slower, in red; **—** means there was nothing to compare with).
- **Biggest regressions** — **Suites** whose median over their last 5 runs is at least 1.5× the median of the 20 runs before them, on the same branch, and **Tests** whose median in the window is at least 1.5× their duration baseline (10 or more samples). When there is not enough history, the block says so instead of showing an empty list.
- **20 slowest tests (p95)** — the tests with the longest 95th-percentile duration and how many runs each p95 is over. When one test is far slower than the rest, the bars stop at the p90 of the twenty and the longer bars end in a hatched **off-scale** mark, with their real p95 printed beside them.
- **Duration distribution** — every test execution in the window by duration, on fixed buckets from 10 ms to 5 minutes (the last bucket counts everything longer), with the window's p50 and p95.

A suite's own page shows **Suite execution time** under **Charts**: its wall clock and test time for each of its last 30 runs, with the window's p50 / p95 of both. Its **Runs** tab has a **Wall clock** column. See [Runs and run detail](/docs/runs#timing) for one run's breakdown.

### Failures

- **Failures grouped by error message** groups failures with the same message. The **Systemic flake clusters** tab shows tests that fail together.
- **Drill-down.** **Results by suite** opens into statuses, then failing tests, then individual executions. Each level is in the URL, so **Back** returns one level.
- **Test duration vs failure rate** plots one point per test; slow and flaky tests sit at the top right. **Select slow and flaky** selects that corner, or use **Drag to select**. The scatter needs one project selected.
- **View in 3D** adds a third axis. Drag to rotate; **Reset view** straightens it; **Back to 2D** returns. 3D needs a browser with WebGL 2; without it the 2D chart stays, with a note.

### Run compare

**Status changes** shows how each test's result moved between the two runs, for example passed to failed. Click a flow to filter the per-test table below to those tests.

## Explorer and saved views

**Trends → Explorer** (`/explore`) draws one metric as small multiples: one panel per suite, release, branch, environment, status, failure category or ingestion source, up to 12. **Customise** gives the grid a title and sets the lines per panel (3, 5 or 7, the rest as **Other**). See [Dashboards and metrics](/docs/dashboards#explorer) for its options.

**Views** saves the current filters on Home, Trends, Coverage, Failures, Defects, the Summary report and the Explorer:

- A view keeps the top-bar release, the window, the page's suite filter, and page settings such as the Summary mode.
- A view also keeps every chart you customised on its page — on Trends, "Pass rate by suite" and Compare (its metric, its **Compare by**, and the suites and releases you chose); on the Explorer, its title and lines per panel. Only charts that differ from their default are saved, so a teammate who opens the view sees the same charts; a chart that is still at its default is not stored at all. A saved chart setting this version no longer offers falls back to the default, and the page says so once. An unsaved customisation stays in this browser only.
- Views belong to a project. The **Views** button appears once one project is selected.
- **Share with the project** makes a view visible to every member; shared views are marked "(shared)". Opening someone else's view never shows you data you could not already see.
- **My default for this page** opens that view when you first come to the page, unless the link you followed already names a release.

## Limits

| Limit | Value |
|---|---|
| Lines on one chart | 8 (7 plus Other) |
| Analytics window | 1 to 365 days; per-execution charts up to 90 days |
| Points on a scatter | 2,000 by default, up to 5,000 |
| Rows per drill-down page | 50 |
| Explorer panels | 12 |
| Chart requests per user | 120 a minute per chart route; 60 a minute for heatmaps, the coverage map, failure groups and the scatter |

## Related

- [Dashboards and metrics](/docs/dashboards)
- [Reports and exports](/docs/reports)
- [Integrations](/docs/integrations): the CLI `analytics` command and the MCP `get_chart_data` tool
- [Troubleshooting](/docs/troubleshooting)
