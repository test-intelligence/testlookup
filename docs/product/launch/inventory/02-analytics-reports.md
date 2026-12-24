# TestLookup feature inventory 02: day-to-day analytics, failures, coverage, reports

Scope: navigation map, Overview, Runs, Run detail, Run compare, Suites, Live (viewing side), Trends, Explorer, Coverage, Search, global filters, Failures, Inbox, test metrics, Reports, Value metrics, notifications and report email, charts.

Basis: repository `/home/user/testlookup`, branch `main`, HEAD `ff9f251`, VERSION `0.1.1` plus the Unreleased CHANGELOG section. Read-only source inspection (no build, no tests, no running app). The website was not used. Paths are repo-relative. Line numbers were read at this commit; a few marked `~` are approximate to within a few lines.

Roles used below (5-rank ladder): VIEWER < TESTER < QA_ENGINEER < QA_LEAD < ADMIN (`frontend/src/hooks/usePermissions.ts:3-5`, `backend/app/models/postgres.py:94-99`). "QA_ENGINEER+" means that rank or higher. Job roles RELEASE_MANAGER, PROJECT_MANAGER, PRODUCT_MANAGER, DEVELOPER also exist and appear in email-content ceilings (section 13.6); the navigation guide says they see what a viewer sees.

Pass-rate rule used everywhere: passed / (passed + failed + broken); skipped is excluded (`backend/app/core/pass_rate.py:38-43`).

Test statuses: PASSED, FAILED, SKIPPED, BROKEN, UNKNOWN (`backend/app/models/postgres.py:46-51`). Run statuses: IN_PROGRESS, PASSED, FAILED, STOPPED (`:54-58`).

---

## 1. Navigation map

### 1.1 Sidebar
Source of truth: `frontend/src/components/layout/navConfig.ts` (items `:~60-150`, filter `:166-168`).

| # | Label | Route | Section | Tabs on the page | Visible to |
|---|---|---|---|---|---|
| 1 | Home | `/overview` | (none) | | all roles |
| 2 | Inbox | `/my-failures` | (none) | Assigned to me, Approvals, Activity, Insights | all roles |
| 3 | Runs | `/runs` | INVESTIGATE | History `/runs`, Live `/live`, Compare `/runs/compare` | all roles |
| 4 | Failures | `/failures` | INVESTIGATE | Failures, Defects `/defects`, Root cause `/deep-investigate` | all roles |
| 5 | Flaky tests | `/flaky` | INVESTIGATE | (own tabs; other inventory) | all roles |
| 6 | Trends | `/trends` | QUALITY | Trends, Coverage `/coverage`, Explorer `/explore` | all roles |
| 7 | Suites | `/suites` | QUALITY | | all roles |
| 8 | Test cases | `/test-management` | QUALITY | | all roles |
| 9 | Reports | `/reports/summary` | QUALITY | Summary, Value `/value-metrics` | all roles |
| 10 | Release gate | `/release-gate` | RELEASE | | all roles |
| 11 | Releases | `/releases` | RELEASE | Releases, Gate policies `/policies` | QA_ENGINEER+ (`navConfig.ts:134`, `:167`) |
| 12 | Ask AI | `/chat` | ASSIST | | all roles, only when flag `ask_ai_chat` is on AND an LLM is available (`Sidebar.tsx:126-134`) |
| 13 | Admin (footer) | `/settings` | | settings index | QA_LEAD+ (`navConfig.ts:150`) |

Counts: 10 items are always visible. Viewer/tester: 10 (11 with Ask AI). QA engineer: 11 (12 with Ask AI). QA lead/admin: 12 (13 with Ask AI).

Other sidebar facts: Inbox badge = failures assigned to you, all projects, last 30 days, shown as "99+" above 99 (`Sidebar.tsx:55-77`); Runs shows a pulsing dot when runs are live (`:80-92`); the sidebar collapses (localStorage `tl.sidebar.collapsed`) and becomes a drawer below 1024 px.

Not in the sidebar: Search (top bar), Docs and Getting started (Help menu), Upload (a button on Runs).

### 1.2 Routes
- Routes open to every signed-in role (`frontend/src/App.tsx:150-213`): overview, getting-started, docs, docs/:docId, value-metrics, runs, runs/compare, runs/:runId, runs/:runId/tests/:testId, coverage, suites, suites/:suiteId, canonical-test-cases/:canonicalId, failures, trends, explore, defects, search, chat, agents, agents/workflows, deep-investigate, release-gate, release-gate/:runId, releases/attribution-rules, flaky, test-management, live, my-failures, reports/summary, mcp-approvals/:approvalId, settings/profile, settings/my-notifications, settings/my-api-keys, settings/expected-runs.
- Redirects kept for old links: `/intelligence` -> Runs; `/runs/:id/intelligence` and `/deep-investigate/:runId` -> the run's Analysis tab; `/agents/run/:runId` -> the run's Evidence tab; `/flaky-coach`, `/quarantine` -> Flaky tests; `/reviews` -> Inbox Approvals; `/coverage/suite?name=` -> the suite page.
- Management routes (`App.tsx:220-265`, guard `:332-335`): QA_LEAD+ for projects, activity, users, settings and its sub-pages (notifications, team-channels, ai, review-gate, integrations, storage, sso, digests, integration-health, audit, ai-eval, performance, seed-data, feature-flags, billing, github, gitlab, webhooks, api-keys, project-data, retention, mfa-policy, ai-agents, agent-activity), policies, policies/:policyId, ownership. `releases` and `releases/:releaseId` need QA_ENGINEER+. A user without the role is redirected to `/overview`.
- The settings index additionally hides some pages from QA leads (admin only): Retention & purge, Review gate, SSO & identity, MFA & lockout, Feature flags (`frontend/src/components/layout/settingsNav.ts:67,100,113,114,125`).
- Unknown path: "Page not found" inside the app shell (`App.tsx:392`).
- Dev-build-only pages `/__charts`, `/__primitives`, `/__ux-primitives` (`App.tsx:128-141`, `:362-370`). Not in a production build; do not document.

### 1.3 Top bar and global filters
Evidence: `frontend/src/components/layout/TopBar.tsx`.
- Search box, placeholder "Search tests, runs, defects… (Enter)" (`:293`).
- Project selector (`:328-341`): "— Select project —", and "All Projects" offered to an admin or to a member of two or more projects (`:~199-202`).
- Release picker (`:350`; `frontend/src/components/layout/ReleasePicker.tsx:9-60`): All releases, one release, or an "unattributed" entry; stored in the URL as `?release=`; disabled in All Projects.
- Notification bell with unread count and "Mark all read" (`:370`, `:397`).
- Help menu; account menu with My profile, My notifications, theme picker, presentation mode (`:136-139`).
- Time window: NOT a top-bar control. Each page has its own window picker bound to one shared, browser-persisted setting. Default 30 days (`frontend/src/store/timeWindowStore.ts:43`, localStorage key `testlookup-time-window`); a page that does not offer the stored value snaps to the nearest one (`:109`). Default options 24h, 7d, 14d, 30d, 90d (`frontend/src/components/ui/WindowPicker.tsx:4`). Per page: Overview, Summary, Trends, Activity = 1/7/14/30/90; Inbox = 1/7/14/30 (`MyFailuresPage.tsx:70`); Live = 24h/7d/14d/30d; Value metrics = 7/14/30/90/365 (`ValueMetricsPage.tsx:361`); Explorer and Audit dashboard = 7/14/30/90 (`exploreModel.ts:213`). Trends has its own 14-day default (`TrendsPage.tsx:190,193`).

Gap: several pages need one project and stay empty or ask for one in All Projects (Summary report, coverage map, Approvals, Insights, By-team value, scatter, some heatmaps).

---

## 2. Overview (sidebar "Home", page title "Dashboard", `/overview`)

What it does: one screen for the current state of a project: a release-readiness banner, five KPI tiles, a pass-rate trend, a status donut, top failing tests, and recent activity.

Who: all roles. No flag for the page. The Insights card depends on flag `cross_run_insights` (documented default on; see section 2.2).

Contents (`frontend/src/pages/OverviewPage.tsx`):
- Header controls: suite filter, window picker, Saved views (`:671-694`).
- First-run guide when the project has no runs (`:546`, `:628-642`); empty-window banner (`:701-736`).
- Release-readiness banner. Verdict wording: GO "release cleared", WATCH "go with watch", CONDITIONAL "review before release", NO_GO "release blocked by unresolved failures", PENDING "awaiting evidence" (`:75-88`; bands green/yellow/orange/red mapped at `:90-106`). Facts: Pass rate, New failures · 24h, Sample (`:751-771`).
- Five KPI tiles (`:780-825`): **Total executions** (opens Runs), **Avg pass rate**, **New failures · 24h** (opens Failures), **Flaky tests** (opens Flaky tests), **Active defects** (opens Defects). Sparklines on Total executions, Avg pass rate and New failures (`:788,795,806`).
- Charts: pass-rate trend and status donut (`:831-840`).
- Tabs "Top failing" (top failing tests + failure categories) and "Activity" (`:63-67`, `:846-866`).
- Disclosure "How this verdict is decided" (`:875-892`).

How the numbers are computed (`backend/app/services/metrics_service.py`, endpoint `GET /api/v1/metrics/summary` at `backend/app/routers/metrics.py:72-103`):
- New failures · 24h = FAILED or BROKEN results created in the last 24 hours; a fixed window that ignores the page window (`:538-552`).
- Active defects = defects in status OPEN or IN_PROGRESS (`:480-499`).
- Flaky tests (dashboard count) = tests whose last 10 runs (`:1024`) include at least 5 runs (`:1025`), a failure ratio between 10% and 90% (`:1033-1034`) and at least 2 pass/fail flips (`backend/app/services/flaky_signals.py:44`).
- Readiness without a published policy: GREEN when pass rate >= 95, 0 active defects, flaky <= 5; AMBER when pass rate >= 85 and active defects <= 5; otherwise RED (`:1206-1224`).
- Readiness with a policy: band defaults green_min 99 / yellow_min 95 / orange_min 90; hard caps max_p0_defects, max_flaky_count, max_new_failures_24h force NO_GO (`:1231-1296`).

Limits and gaps:
- Active defects, Flaky tests and New failures · 24h honour the suite filter but NOT the release filter (`backend/app/routers/metrics.py:68-70`).
- The payload has `avg_duration_ms` (`metrics_service.py:637-640`) but there is no duration tile on the dashboard.
- Pass rate here is per execution; the Summary report in "All runs in window" mode is per unique test (section 12.1). The two can differ legitimately.

### 2.2 Insights card (Overview and Inbox > Insights)
What: hourly rule-based checks across runs, no AI call. Listed on Overview (one project only, `OverviewPage.tsx:871-873`) and in the Inbox Insights tab.
Evidence that the feature exists in code: `backend/app/services/insights_service.py`, `insight_detectors.py`, `insight_vocab.py`, `backend/app/routers/insights.py`, beat entry in `backend/app/worker/celery_app.py` (flag key `cross_run_insights` appears in all of them).
NOT verified line-by-line by me: the thresholds in the guide (perf drift 1.5x, flake rising, coverage drop 10%/5 tests, AI budget). They are documented in `user-guide/dashboards.md` and `frontend/src/content/guide/dashboards.md`; note the guide heading says "four checks" but the table lists five rows (Perf drift suites, Perf drift tests, Flake rising, Coverage drop, AI budget). Confirm in `insight_detectors.py` before quoting numbers.

---

## 3. Runs list (`/runs`, title "Test Runs")

What it does: lists every run (build) of the project with status, AI verdict, test counts, pass rate and timing, plus a pipeline-health banner.

Who: all roles read. Upload, Trigger, Deep, Compare and bulk actions: QA_ENGINEER+ (`frontend/src/pages/RunsPage.tsx:1085-1115`, `:1449`).

Contents (`RunsPage.tsx:1-48` header comment and lines below):
- "Upload report" button: QA_ENGINEER+ and flag `manual_upload` (`:1449`, `:1936-1949`). Flag default: ON for a new install (migration 0201), stays OFF on an install upgraded from before it.
- Toolbar: window picker, status filter All / Failed / Passed / In progress (`:123-130`), suite filter, search box "Build, branch, job or commit…" (`:2021`), branch select, AI-verdict filter Any / GO / CONDITIONAL_GO / NO_GO / No verdict (`:134-142`).
- Pipeline verdict banner: Last green, Red streak, Avg pass rate (`:601-603`); "Bisect from last green".
- Table columns (8): Build, Signature, Status, Verdict, Tests, Pass rate, Timing, Actions (`:1149-1163`).
- Failure signatures section (from `/runs/failure-signatures`, up to 50 failed builds).
- Disclosure "How this verdict is computed": pipeline-health gauge weights Build success 40% / Signature diversity 15% / Fix velocity 25% / Metadata coverage 20%; marks Blocked 0 / At risk 33 / Stable 66 (`:632-634`). Disclosure "Build history": last 14 builds.

API limits (`backend/app/routers/runs.py:85-135`): `days` default 30, range 0-365 (0 = all time); page size up to 500; `q` up to 100 characters; `branch` repeatable; `recommendation`; `order` = build or newest.

---

## 4. Run detail (`/runs/:runId`)

What it does: everything about one run in five tabs.

Tabs (5): Tests (default), Analysis, Changes, Evidence, Timing (`frontend/src/pages/RunDetailPage.tsx:1-30`).

"⋯" menu (`RunDetailPage.tsx:330-383`): Trigger pipeline and Deep investigation (QA_ENGINEER+), Refresh analysis, Export PDF, Download evidence bundle, Export analysis history, Compare to previous run, Release gate, Ask AI about this run (flag + LLM). The release chip is editable by QA_LEAD+ (`:~433`).

- **Tests tab** (`frontend/src/pages/run/RunTestsTab.tsx`): status chips failed / broken / passed / skipped filter the table (`:98-105`); suite filter; columns Test Name, Suite, Status, Duration, Category (`:426-430`).
- **Changes tab**: regression diff since the last good run (`GET /runs/{id}/regression-diff`, `backend/app/routers/runs.py:654-701`). The baseline is the last passing run, or a "threshold" fallback at 0.85 x RELEASE_PASS_RATE_THRESHOLD (76.5 with defaults). Lists at most 50 commits, and only when the project has a GitHub integration (`backend/app/services/regression_diff_service.py:32-57`). Duration regressions card (`runs.py:707-745`) needs flag `perf_regression_detection` (seeded off in migration 0069; on for new installs from 0204).
- **Timing tab** (`frontend/src/pages/run/RunTimingTab.tsx:1-35`): wall clock, summed test time, parallelism, setup/teardown share, phases, a waterfall timeline (one row per worker, one bar per test), workers table, per-suite wall clock vs summed, 20 slowest tests, duration regressions, observability evidence card. Backed by `GET /runs/{id}/timing` (`backend/app/services/execution_metrics.py:56-80`); CSV at `GET /runs/{id}/timing.csv`. Limit: when the report had no timestamps (for example an older JUnit file) the wall clock is "not reported" with a reason; the summed time never stands in for it.
- **Analysis and Evidence tabs**: AI analysis and pipeline evidence; details belong to the AI inventory. Not verified here.
- **Test result page** `/runs/:runId/tests/:testId`: steps, HTTP exchanges, history, step flips (`runs.py:473-650`).

---

## 5. Run compare (`/runs/compare`)

What it does: compares two runs test by test and classifies every difference; an AI narrative can be generated on request.

Who: all roles read. Generating the AI comparison report needs the `analysis.trigger` permission (`backend/app/routers/run_compare.py:215-221`); the GET never starts generation.

Endpoints: `GET /runs/compare?left&right` (`:95`), `GET /runs/compare/latest?suite_name` = latest vs previous run of the same suite and branch (`:142`), `/compare/advisory` (`:41`), `POST /compare/report`.

Classifications (10) (`frontend/src/services/runCompareService.ts:58-68`): new_failure, fixed, still_failing, regressed, improved, new_test, removed_test, duration_spike, renamed, coverage_change. Filter chips at `frontend/src/pages/RunComparePage.tsx:682-694`. Tests are paired by fingerprint, then by fuzzy name match.

Do not misread: `coverage_change` means a test moved between executed and skipped/not-run (`backend/app/services/run_compare_service.py:103-107`). It is not code coverage.

---

## 6. Suites

- **Suites list** `/suites` (`frontend/src/pages/SuitesPage.tsx`): columns (8) Name, Description, Test cases, Pass rate (share of the suite's tests whose latest result passed), Last run, Executions, Failing, Owner (falls back to "(project default)") (`:398-407`). Create/edit: QA_ENGINEER+ (`:271`). Set default and delete: QA_LEAD+ (`:275-276`).
- **Suite page** `/suites/:suiteId` (`frontend/src/pages/SuiteCasesPage.tsx:1-24`): tabs Tests · Runs · Charts. KPI strip (5): Tests run, Executions, Pass rate, Failed, Avg duration (`:496-523`). Charts: run history, per-day pass rate, test x run heatmap, test scatter, suite execution time.

Who: all roles read.

---

## 7. Live (`/live`, title "Live Execution") — viewing side

What it does: shows runs that are streaming results now, plus recently completed streamed sessions and a feed of pipeline events.

Who: all roles.

Contents (`frontend/src/pages/LiveExecutionPage.tsx:1-31`): status strip; sessions table (sortable, filterable, paginated; columns include Build, Suite, Tests, Failed, Timing; `:842-851`); pipeline events feed (last 200 live events); a collapsed "Connect a test runner" block with SDK downloads: Python .zip, Java .jar, JavaScript/TypeScript .zip, Go .zip (`:276-279`).

Data: polls `GET /api/v1/stream/active` every 5 s (every 10 s while the WebSocket is open) and listens on WebSocket `/ws/live/{projectId}`; socket states shown as Live / Connecting… / Error / Reconnecting… (`:159-162`). The window picker (24h/7d/14d/30d) applies to completed sessions only; active runs always show (`:690`).

Limit: only runs sent through the streaming reporters/API appear as live; an uploaded file is not "live".

---

## 8. Trends (`/trends`)

What it does: pass rate and volume over time, by suite, with execution-time analysis and a heatmap.

Who: all roles read. Export PDF: every role. Email report: QA_LEAD+. Pin a timeline note: QA_ENGINEER+ (`backend/app/routers/timeline_notes.py:96,116,136`; read is any project member `:78`).

Contents (`frontend/src/pages/TrendsPage.tsx:1-90`):
- KPIs (5): Pass rate · Days with runs · Executions · Suites · Last run.
- Hero chart: pass-rate trend with the policy GO line and No-Go zone, overlays (7-day moving average, trend line), range brush, release markers, timeline notes.
- "How this score is computed": verdicts HEALTHY / MIXED / INSUFFICIENT / DECLINING / PENDING and a 0-100 trend-confidence score, weights Data coverage 40% / Sample size 25% / Variance stability 20% / Tag quality 15%; thresholds 33 and 66. Computed on the server (`backend/app/services/trend_summary_service.py:41,63-64`; `GET /analytics/trend-summary`, default 14 days, max 90).
- Tabs (4): Volume (run cadence day strip, run-gap callout, daily stacked columns), By suite (pass rate by suite, Compare, suite sparklines), Execution time (`?tab=durations`: wall clock vs summed, per-suite table, biggest regressions, 20 slowest tests by p95, duration distribution, p50/p95 band), Heatmap (suite pass rate by day).
- "⋯" menu: Export PDF (`GET /reports/trends/pdf`, 1-90 days, default 14), Email report…, Compare runs.

Related: Expected run cadence at `/settings/expected-runs` (route open to all roles in `App.tsx`; the settings index lists it for QA_LEAD+ only, `settingsNav.ts:70`; editing is QA lead per the guide). Event `run.missed`.

---

## 9. Explorer (`/explore`, Trends > Explorer)

What it does: draws one metric over time as up to 12 small panels, optionally with several lines per panel; the configuration lives in the URL and can be saved as a view.

Who: all roles. No flag (all six `viz_*` flags are retired; `backend/app/core/viz_flags.py`).

Facts (`frontend/src/pages/ExplorePage.tsx:1-29`, `frontend/src/components/explore/exploreModel.ts`):
- Metrics offered in the UI (16) (`exploreModel.ts:48-64`, `:154-171`): executions, passed, failed, broken, skipped, unknown, failures, retried_tests, pass_rate, failure_rate, flaky_tests, unique_tests, run_count, duration_p50, duration_p95, duration_total.
- The backend chart API also knows wall_clock_total, wall_clock_p50, wall_clock_p95 (`backend/app/services/chart_data_service.py:286-365`); these three are not in the Explorer picker.
- X axis: day or week. Panels by: suite, release, branch, environment, status, failure category, ingestion source. Line dimensions also include project and test.
- At most 12 panels. Windows 7/14/30/90.

---

## 10. Coverage (`/coverage`, title "Test Coverage") — test-EXECUTION coverage only

What it does: shows which tests and suites actually ran in the window, how well suites are tagged, and how regularly runs arrive. It answers "what is being exercised by the reports we received", not "which lines of code are covered".

Who: all roles read. "Fix tagging" (move untagged tests to a suite): QA_ENGINEER+ on one project (`frontend/src/pages/CoveragePage.tsx:1651`).

Contents (`CoveragePage.tsx:1-60`):
- KPIs (5): Unique tests · Test suites (+untagged) · Total executions · Pass rate · Run cadence (`:1569-1603`).
- Suite coverage table with last-run chips and gap labels "No passing run" / "Too few runs" (`:700-703`).
- Untagged-executions callout with Fix tagging.
- Health score, computed in the browser: Pass rate 35% / Tag quality 25% / Run cadence 25% / Suite breadth 15% (`:216-221`); suite breadth = min(suites, 5) / 5; verdict HEALTHY >= 66, AT_RISK >= 33, BLOCKED > 0, else PENDING (`:205-210`).
- Tabs (3): Coverage map (treemap) · Env x release heatmap · History (`:140-143`).
- "⋯": Compare to previous window, Export CSV (built in the browser, `:382`, `:1498`), Open triage queue, View all suites.

Backend (`backend/app/routers/analytics.py:573-596`, `backend/app/routers/analytics_coverage_map.py:58-165`, `backend/app/services/coverage_map_service.py`):
- `GET /analytics/coverage`: per-suite table capped at 50 suites.
- `GET /analytics/coverage-map`: depth 1 suites -> 2 classes/files -> 3 tests; at most 499 children plus an "Other (n)" tile per level; project required; includes catalogue tests that never ran in scope. The service states "Test-execution coverage, not code coverage" (`coverage_map_service.py:10-12`, `:664`).
- `GET /analytics/coverage/history`: daily snapshots of catalogue size and the share exercised in the 30 days ending each day; project-wide, ignores release and suite filters.
- `GET /analytics/coverage/untagged-tests`.

### What kinds of "coverage" exist
1. Test-execution coverage (this page): which catalogue tests/suites ran. EXISTS.
2. Suite x environment and suite x release heatmaps of pass rate. EXIST.
3. Coverage history snapshot and the "Coverage drop" insight. EXIST.
4. Requirement traceability "lite" in Test cases (other inventory): manual requirement keys on authored test cases, uncovered-requirement gaps, a "Requirements verified N of M" figure. The service header says "No matrix, no export, no Jira, no automatic backfill" (`backend/app/services/requirement_traceability_service.py:1-10`). Flag `test_case_requirement_traceability`: ON for a new install, OFF for an upgraded one (migration `0229_test_case_requirement_links.py:25-33`); off = routes return 404.
5. "Automation coverage" appears in the Test library insights screenshot caption in README; it is a Test cases feature (other inventory), not verified here.

### What does NOT exist
- **No code coverage of any kind**: no line, branch, statement or function coverage; no JaCoCo, LCOV, Cobertura or Istanbul import. A search of `backend/app` and `frontend/src` for those terms found only the two "not code coverage" disclaimers. README (`README.md:122`, `:153`) and the in-app guide say the same.
- No requirements traceability matrix and no automatic requirement-to-test mapping.

---

## 11. Search (`/search` and the top-bar box)

What it does: one search across six kinds of record, with keyword search always available and optional semantic/hybrid search over test results.

Who: all roles. Usage statistics view (`/search/usage`): QA lead/admin.

Facts (`backend/app/core/search_vocab.py`, `backend/app/routers/search.py:229-964`, `frontend/src/pages/SearchPage.tsx:1-37`):
- Scopes (7): all, tests, runs, suites, defects, flaky, releases (`search_vocab.py:23`). Six entity types.
- Modes (3): keyword, semantic, hybrid (`:41`). Keyword = case-insensitive substring match. Semantic and hybrid cover test results only, need the optional ChromaDB store and an embedder, and fall back to keyword with a banner such as "Semantic index unavailable — showing keyword results." (`:48-52`).
- Filter keys (8): status, suite, branch, env, type, since, release, owner (`:~99`); at most 10 filter tokens; 200 characters per value.
- Endpoints: `/search`, `/search/global`, `/search/similar/{test_case_id}`, `/search/recent`, `/search/suggested`, `/search/usage`, `/search/index-status`, `POST /search/reindex`, `/search/entity-counts`. Hourly reindex task at minute 30 (`backend/app/worker/celery_app.py:~230`). Saved searches are stored as saved views.

Do not claim: full-text ranking or fuzzy matching for keyword mode; semantic search over runs, suites, defects or releases.

---

## 12. Failures (`/failures`, title "Failure Analysis")

What it does: shows what is failing in the window, how often, in which suites, grouped by error text, with a stability score and a comparison against the previous window.

Who: all roles read. Notify suite owner and Classify uncategorised failures: QA_ENGINEER+ (`frontend/src/pages/FailureAnalysisPage.tsx:2553-2568`). Mute (propose quarantine): QA_LEAD+ per the page comment.

Contents (`FailureAnalysisPage.tsx:1-63`):
- Header: window picker, suite filter, Views, "Open triage queue". "⋯": Export CSV, Notify suite owner, Classify uncategorised failures (offered only when at least 50% are uncategorised).
- Verdict banner. Verdicts (6): REPEAT_FAILURE / FLAKY / FIRST_TIME / RECOVERING / STABLE / PENDING (`:297`, `pickVerdict` `:532-540`). Facts: Stability /100, Pass rate, Latest failing suite, Updated.
- "Compare to previous window" panel (`:1786`): the last N days against the N days before.
- KPIs (5): Repeat failures · Flaky tests · Uncategorized · Total executions · Median time to fix.
- Main table: top failing tests merged with the flaky list; expandable rows (first error line, stack head, owner, "Open in run"); row actions Mute, Jira (create/link a defect, checks for duplicates first), Suspects (ranked suspect commits since the last green run).
- Tabs (4): Groups · By suite · Scatter · Categories (`:2080-2083`).
- Stability score weights: Pass rate 35% / Categorization 20% / Flake-free 20% / Time to fix 25% (`:375-380`), re-normalised when time to fix is not measured; marks Block 0 / At risk 33 / Stable 66.

### 12.1 Category names (exact)
- Stored enum (6) (`backend/app/models/postgres.py:77-83`): PRODUCT_BUG, INFRASTRUCTURE, TEST_DATA, AUTOMATION_DEFECT, FLAKY, UNKNOWN.
- Correction dialog offers 5 (`frontend/src/components/ai/CorrectClassificationModal.tsx:26-32`): Flaky, Product Bug, Infrastructure, Test Data, Automation Defect.
- Categories tab display buckets (6) (`FailureAnalysisPage.tsx:1537-1542`): Unknown, Assertion / product, Test code / data, Timeout, Network / 5xx, Infra / runner. These are chart buckets, not the stored enum.
- Chart taxonomy has 7 keys including `other` (`frontend/src/components/charts/failureTaxonomy.ts:31-39`); failure "kind": product / test_code / infrastructure / unknown (`:77-82`).
- Severity enum (5): BLOCKER, CRITICAL, MAJOR, MINOR, TRIVIAL.

### 12.2 Grouping by error signature
`GET /analytics/failure-groups` (`backend/app/routers/analytics_failure_groups.py:34-80`; default 30 days, max 365). FAILED/BROKEN executions are grouped by a **signature**: the first line of the error message, with hex addresses, long hex ids, timestamps and bare numbers replaced by `#`, lower-cased, cut to 80 characters (`backend/app/services/failure_signature.py:1-8`). Top 200 groups (`backend/app/services/failure_groups_service.py:82`); signatures seen fewer than 2 times go to a "singletons" bucket (`:84`); failures without a message go to "no_message"; 5 top tests per group; optional graph edges = Jaccard overlap of affected tests >= 0.2, top 60 groups, max 300 edges (`:86-90`).

This is deterministic text normalisation. It is not machine-learning clustering. (AI "failure clusters" from the analysis pipeline are a separate feature; other inventory.)

### 12.3 Systemic clusters
`GET /analytics/systemic-clusters` (`backend/app/routers/analytics.py:289-318`): tests that fail together across runs, with a `cause_family` that may be `unknown`. Project required; no time window; an empty list is a normal answer.

### 12.4 Regression vs known
What the code has:
- Failures page verdicts FIRST_TIME vs REPEAT_FAILURE and the KPI "Repeat failures".
- Run compare classes new_failure / still_failing / regressed / fixed (section 5).
- Run page Changes tab: regression diff since the last good run (section 4).
- Run report email: marks whether failures are new against the previous run (section 13.5).
- Overview "New failures · 24h".
I did not find a column on the Failures page literally labelled "Regression" or "Known". Describe it as "first-time vs repeat failure" and "new failure vs still failing" unless another inventory confirms a label.

### 12.5 Other analytics endpoints behind this page
`/analytics/failure-categories`, `/analytics/top-failing` (limit default 15, max 50), `/analytics/kind-evidence`, `POST /analytics/notify-owner`, `POST /analytics/classify-uncategorized`, `/analytics/flaky-tests` (limit default 20, max 100, `analytics.py:108-116`), `/analytics/flake-load`, `/analytics/flaky-scores`, `/analytics/defects`, `/analytics/defects/trend`, `/analytics/defects/escape-rate`, `/analytics/time-to-fix`, `/analytics/ai-summary`.

---

## 13. Inbox (`/my-failures`)

What it does: a personal queue of failed tests assigned to you, plus approvals waiting for a decision, an activity feed and cross-run insights.

Who: all roles. Team scope, reassign: QA_LEAD/ADMIN.

Tabs (4) (`frontend/src/pages/MyFailuresPage.tsx:73`, `:214-225`): Assigned to me (label becomes "Team failures" in team scope), Approvals, Activity, Insights.

- **Assigned to me**: failed/broken tests assigned to you that are still Pending review; refreshes every 30 s; columns: test name with error, failing step and assignment reason; suite; run; repeat count; age; actions Update status / Reassign.
- **Mine / Team** scope switch (`:251-252`): shown to QA_LEAD/ADMIN only; for them **team is the default** (`:146`). The API silently falls back to "mine" for lower roles (`backend/app/routers/my_failures.py:181-185`).
- API (`my_failures.py`): `GET /api/v1/me/assigned-failures` (days 1-365 default 30; page size default 25, max 100; `scope=mine|team`), `/count`, reassign options and PUT (QA_LEAD/ADMIN; targets = suite owner + QA_ENGINEER project members), triage PUT (the assignee, or QA_LEAD/ADMIN).
- Triage statuses (6) (`backend/app/models/postgres.py:125-138`): PENDING_REVIEW, REVIEWED_APPROVED, DEFECT_CREATED, WONT_FIX, AUTOMATION_SCRIPT_ISSUE, FLAKY_TEST.
- Automatic assignment when a run finishes (`backend/app/services/failed_test_assignment_service.py:197-225`): (1) explicit suite owner; (1b) owner from a path rule / CODEOWNERS match on the failure's file path; (2) one of the project's QA leads, spread by a deterministic hash of the test fingerprint so a repeat failure lands with the same person (the default QA lead is part of that pool); (3) the project manager field, then the project's admins by the same hash; (4) left unassigned. Only rows with no assignee are written, so a manual reassignment is kept.
- **Approvals** (`frontend/src/pages/inbox/ApprovalsTab.tsx:38-41,71,127`): source filter all | reports | quarantine | cases | defects | actions. Sources: AI run reports awaiting review, Quarantine proposals, Test cases awaiting review, Defects awaiting approval (QA lead only), Agent actions (QA lead only). One project required.

---

## 14. Test metrics: exactly which exist and where

| Metric | Definition (as coded) | Where shown | Evidence |
|---|---|---|---|
| Pass rate | passed / (passed + failed + broken); skipped excluded | Overview, Runs, Trends, Coverage, Suites, Failures, Summary, Explorer | `backend/app/core/pass_rate.py:38-43` |
| Total executions | count of test results in scope | Overview, Coverage, Failures, Trends | `OverviewPage.tsx:783` |
| Unique tests | distinct tests in scope | Coverage, Explorer, Summary ("All runs" mode) | `CoveragePage.tsx:1569-1603` |
| New failures · 24h | FAILED/BROKEN created in the last 24 h | Overview | `metrics_service.py:538-552` |
| Flaky tests (count) | last 10 runs, >= 5 runs, failure ratio 10-90%, >= 2 flips | Overview tile | `metrics_service.py:1024-1034`, `flaky_signals.py:44` |
| Flakiness score (0-1) | weighted mean: result volatility 0.45, retry rate 0.25, environment instability 0.20, duration variance 0.10; no score under 5 observations; confidence band reported separately | Flaky tests page (other inventory), `GET /analytics/flaky-scores` (project required) | `backend/app/services/flaky_score_service.py:67-81`, `analytics.py:~178-195` |
| Active defects | defects OPEN or IN_PROGRESS | Overview | `metrics_service.py:480-499` |
| Median time to fix | median time from a test's first failure to its next pass; flaky-flagged tests and tests that recovered 3+ times excluded; not measured below 5 fixes; max 90 days | Failures KPI and stability score | `analytics.py:462-476`, `analytics_service.py:604` |
| Defect escape rate | share of the window's defects filed after a release they affect had shipped; null (not 0) below a minimum sample | `/analytics/defects/escape-rate` (Defects page; other inventory) | `analytics.py:~711-733` |
| Mean time to resolve defects | per team | Value metrics > By team | `frontend/src/content/guide/dashboards.md` (Value by team); column not re-verified in code |
| Durations | avg duration; p50/p95 test duration; wall clock; summed test time; parallelism | Suites, Trends > Execution time, Run > Timing, Explorer | `execution_metrics.py:56-80` |
| Run cadence / days with runs / expected runs met | share of days with a run, or met / expected when a cadence is configured | Trends, Coverage | `CoveragePage.tsx:216-221` |
| Stability score (Failures) | 35/20/20/25 weights | Failures banner | `FailureAnalysisPage.tsx:375-380` |
| Coverage health score | 35/25/25/15 weights | Coverage | `CoveragePage.tsx:216-221` |
| Trend confidence score | 40/25/20/15 weights | Trends | `trend_summary_service.py:41,63-64` |
| Pipeline health gauge | 40/15/25/20 weights | Runs | `RunsPage.tsx:632-634` |
| Hours saved / FTE | section 16 | Value metrics | `value_metrics_service.py:416-464` |

Additional metric endpoints that exist but that I did not trace to a UI surface: `/metrics/tia-readiness`, `/metrics/flaky-readiness`, `/metrics/detection-timing` (`backend/app/routers/metrics.py:105-260`). Do not describe them as UI features without checking.

Two deliberate inconsistencies to explain, not hide:
- Two flaky rules: the Overview count (10 runs / 5 minimum / 10-90% / 2 flips) and the Flaky tests page score (weighted, 5 observations). `user-guide/dashboards.md` describes a third wording for the Flake-rising insight ("at least 3 results, fails 5-95% of the time, changes status at least twice"); not verified in code by me.
- Two pass-rate populations: per execution (Overview, Runs, Trends) and per unique test (Coverage; Summary in "All runs in window" mode).

---

## 15. Reports and exports

### 15.1 Summary Report (`/reports/summary`, Reports > Summary)
What: a roll-up of one project over a window. Asks for a single project.
Who: any project member.
Facts (`frontend/src/pages/SummaryReportPage.tsx`):
- Aggregation modes (2): "Latest run per suite" (the default, `:84`) and "All runs in window" (`:96-102`).
- KPI row (5): Total tests, Pass %, Fail %, Broken %, Flaky (`:613-642`). Run facts: Runs in window, Avg / day, Avg duration, Latest run (`:660-667`).
- "Results by suite" bars; per-suite table (Total, Pass, Fail, Skip, Broken, Pass %, step pass share, last run); collapsed Trend; Top failing tests; Background exports panel.
- "⋯" exports (6) (`:316-345`): Export PDF, Export Excel, Export PDF in background, Export Excel in background, Analysis report (1d), Analysis report (7d).
Backend (`backend/app/routers/summary_report.py`): `GET /api/v1/reports/summary` (days 1-365, default 7; `mode=window|latest`), `/pdf` (charts included), `/xlsx` (context sheet plus one sheet per part with native charts), `POST /exports` for a background job (automatic above `REPORT_EXPORT_SYNC_MAX_TESTS` = 200,000, `backend/app/core/config.py:284`, or on request), list / status / download / retry. Finished files are kept 7 days (`backend/app/services/report_export_service.py:90`), then the download returns 410. Exports are audited.

### 15.2 HTML analysis report
One self-contained HTML file for the last day or last 7 days. `GET /api/v1/projects/{id}/reports/analysis?window=1d|7d`, QA_ENGINEER+ (`backend/app/routers/analysis_report.py:37-47`). The same document can be attached to a daily or weekly email digest.
Note: the menu items sit on the Summary page, which every member can open; the endpoint needs QA_ENGINEER+. I did not check whether the menu items are hidden for lower roles.

### 15.3 Run report PDF and evidence bundle
- Run page "⋯ > Export PDF": `GET /api/v1/reports/runs/{run_id}/pdf?layout=executive|engineering` (`backend/app/routers/reports.py:319-336`). `include_unreviewed` (QA_LEAD/ADMIN) exports an unreviewed AI report watermarked DRAFT.
- "Download evidence bundle": ZIP from `GET /reports/runs/{id}/evidence-bundle` (`reports.py:405-411`).
- "Export analysis history": `GET /runs/{id}/export`, a structured JSON payload with `mode` = executive | developer | manager, default manager (`backend/app/routers/run_intelligence.py:430-441`).
- Audiences that exist in code: PDF layouts executive / engineering; summary modes executive / developer / manager.

### 15.4 Share links (read-only, no sign-in)
`POST /api/v1/reports/runs/{run_id}/share` (`reports.py:441-545`): QA_LEAD+ (or a project-bound API key); layout executive | engineering; `expiry_days` default 7, range 1-30; the token is shown once and stored hashed; a warning is returned when the run has no intelligence snapshot yet. List: `GET …/share-links`. Revoke: `DELETE /reports/share-links/{id}`. Public view: `GET /api/v1/shared/reports/{token}` (HTML) and `/pdf` (`backend/app/routers/shared_reports.py:60-132`); each access is audited as `anonymous_share`.
UI: the Share dialog is on the **Release gate page only** ("⋯ > Share report"). There is no share button on the Run page, Summary report, Trends or any dashboard. The UI uses the default 7 days; 30 days is reachable through the API.
Do not claim: shareable links for dashboards or charts (a saved view or a URL with filters is shareable only between signed-in members).

### 15.5 Report approval / review gate
AI-generated run reports carry a review state and enter Inbox > Approvals > "AI reports" as awaiting review; QA_LEAD/ADMIN accept or reject (reject reasons per guide: Wrong category, Unsupported claim, Missing evidence, Contradiction, Stale data, Other).
Distribution policy (`backend/app/services/report_distribution_policy.py:1-31`): when the gate is enforced, an unreviewed report leaving the system (PDF, share link, CI gate value, email) is refused or watermarked "DRAFT - AI-generated, not human-reviewed"; rejected or superseded reports are never distributed as drafts.
Default: `REVIEW_GATE_ENFORCED = False` (`backend/app/core/config.py:577`), i.e. audit-only: it records `ai_report.distribution_would_refuse` and lets the report through. An admin sets an enforcement date at Admin > AI > Review gate (`/settings/review-gate`, admin only). A project can set `allow_unreviewed_distribution`.
Do not claim: "reports cannot leave without human approval" as default behaviour. It is opt-in.

### 15.6 Trends PDF and Trends email
- Export PDF: every role; `GET /reports/trends/pdf`; one project.
- Email report… (Trends "⋯"): `POST /api/v1/reports/email-trends`, QA_LEAD+; recipients = ticked project members plus up to 5 typed addresses, at most 10 distinct recipients; needs SMTP configured; 20 s relay timeout (`reports.py:36-41`, `:174-188`). The code sends **one message per recipient** in a loop, each with the sections that recipient's role allows (`reports.py:~229-234`). UI: `frontend/src/components/trends/EmailReportDialog.tsx` (toast "Sent to N recipients", `:173-174`). Logged in the activity log with the recipient count, not the addresses (`reports.py:~246-256`).

### 15.7 Consolidated multi-project email
`POST /api/v1/reports/email-consolidated` (`backend/app/routers/consolidated_reports.py`): any role; 2 to 10 projects; days 1-90, default 7; sent only to the caller's own account mailbox; rate limit 5 per minute; project-bound API keys refused. UI: `ConsolidatedEmailCard` on **My notifications** (`frontend/src/pages/settings/MyNotificationsPage.tsx`). A screenshot exists at `docs/product/screenshots/consolidated-report.png`.

### 15.8 Scheduled reports: Digests (`/settings/digests`, "Digests & views")
What: scheduled summaries by email, Slack or Teams.
Who: the page route is QA_LEAD+ (management route). The API itself is per user, so lower roles have no UI for it.
Facts: schedule types (6) (`backend/app/models/postgres.py:5869-5877`): WEEKLY, DAILY, PER_RUN, PER_RELEASE, PER_SUITE, WEEKLY_RETRO. Weekly Retro is offered only when flag `weekly_retro_digest` is on (seeded OFF, migration 0069). Channels: email / slack / teams. PER_RUN trigger filter: all / failed_only / degraded_only. `send_when_unchanged` default true. Optional HTML analysis-report attachment (email only, daily/weekly only, default off). A digest can be bound to a saved view. Page tabs: Digest Subscriptions / Saved Views / Preview Digest (preview periods daily | weekly).
Timing (`backend/app/worker/celery_app.py:233-236`, `:419-431`): digest dispatch daily at 07:00 UTC; weekly retro Mondays 07:05 UTC; weekly flaky-debt review Mondays 07:10 UTC. An unfiltered weekly project digest includes the flaky-debt review by team and the 30-day hours-saved line (`backend/app/services/digest_content_service.py:578-621`).
Limit: the send time is fixed at 07:00 UTC; I found no per-subscription time-of-day or time-zone setting (not exhaustively checked). There is no scheduled PDF or Excel delivery; the only attachment is the HTML analysis report.

### 15.9 Export formats (complete list found)
| What | Formats | Where |
|---|---|---|
| Any chart | PNG, SVG, CSV (scope stamped; "Light background" option) | chart "Export" menu (`frontend/src/components/charts/ChartExportMenu.tsx:1-33,60`) |
| Summary report | PDF, Excel (.xlsx); foreground or background job | Summary "⋯" |
| Analysis report | one HTML file (1d or 7d) | Summary "⋯"; digest attachment |
| Run report | PDF (executive or engineering layout) | Run "⋯" |
| Run evidence bundle | ZIP | Run "⋯" |
| Run analysis history | JSON | Run "⋯" |
| Release gate decision report | PDF; share link (HTML/PDF) | Release gate "⋯" |
| Trends | PDF; email | Trends "⋯" |
| Coverage | CSV (built in the browser) | Coverage "⋯" |
| Failures | CSV | Failures "⋯" |
| Run timing, Trends execution time | CSV | `backend/app/routers/execution_metrics_export.py` |
| Value metrics | JSON only | Value "Export" (`backend/app/routers/value_metrics.py:174-180`) |

Not found: PowerPoint, Word, or scheduled PDF export.

### 15.10 Saved views
Named filter sets per page. Pages (9) (`backend/app/models/schemas.py:8344-8347`): dashboard, trends, coverage, defects, failures, summary_report, explore, search, test_management. Personal, or shared with the project (`is_shared`); `is_default`; filters up to 32 KB. The "Views" menu is on Overview, Trends, Coverage, Defects, Failures, Summary and Explorer.

---

## 16. Value metrics (`/value-metrics`, Reports > Value, title "Value Metrics")

What it does: estimates engineer-hours saved in the window from three counted effects, shows the counters behind the estimate, and lets a QA lead change the minutes assumed.

Who: all roles read. "Model assumptions" editor: QA_LEAD+ with one project selected (`frontend/src/pages/ValueMetricsPage.tsx:555`, `:693-697`; PUT needs QA_LEAD, `backend/app/routers/value_metric_assumptions.py:~71`).

Method (`backend/app/services/value_metrics_service.py`):
- hours_triage = clustered_failures x triage_minutes_per_failure / 60
- hours_quarantine = runs_unblocked_proxy x blocked_run_wait_minutes / 60
- hours_dedup = duplicates_absorbed x defect_filing_minutes / 60 (`:416-435`)
- Defaults: 20 / 30 / 15 minutes (`:67-69`). Editable range per guide: above 0, at most 480.
- FTE = hours / 173.2 hours per month, pro-rated to the window (`:60`, `:459-464`).
- Headline hidden until there are at least 14 days between the first and last run and a non-zero total (`:75`, `:438-456`); reasons shown: "no runs ingested yet", "fewer than 14 days of ingested runs", "no automation signal in the last N days".
- Methodology version 1. Stated caveats: sums are cluster instances, not distinct defects; "runs unblocked" is a proxy.

UI (`ValueMetricsPage.tsx`): views Overview / By team (`:388-389`); tiles (5): Defects grouped, Duplicates avoided, Flaky tests found, Releases blocked, Run reports (`:630-652`); chart "Hours saved per month" with legs Triage / Quarantine / Duplicate absorption (`:303-305`); model breakdown counters (Auto-triaged failures, Clustered failures, Duplicate failures absorbed, Quarantine-suppressed failures, Runs unblocked (estimate)); "How is this calculated?" panel; Export button (JSON). Windows 7/14/30/90/365. By team needs one project and ownership rules or a component map (`backend/app/routers/value_metrics.py:137-170`).

Limits: release and suite filters are ignored here and reported in `meta.ignored_filters`. It is a model with assumed minutes, not measured time. It reports hours and FTE only; there is no currency/ROI figure.

---

## 17. Notifications and report email

- Channels (3): email, slack, teams (`backend/app/models/postgres.py:141-144`).
- Event enum (`:147-181`): run_failed, run_passed, high_failure_rate, ai_analysis_complete, quality_gate_failed, flaky_test_detected, test.newly_failing, test.recovered, test.newly_flaky, test.quarantined, test.unquarantined, test.quarantine_stale, test.ready_to_unquarantine, test.newly_slow, suite.newly_slow, webhook.circuit_opened, run.missed. UI labels: `frontend/src/components/notifications/notificationEventsModel.ts:31-52`. `flaky_test_detected` is hidden/aliased to `test.newly_flaky` because it had no producer; `test.newly_slow` and `suite.newly_slow` share one checkbox ("A test or suite became slower").
- Pages: **My notifications** `/settings/my-notifications` (every role: own channels, events, history, consolidated email card); **Email (SMTP) & channels** `/settings/notifications` (QA_LEAD+); **Team channels** `/settings/team-channels` (QA_LEAD+). Bell in the top bar.
- Email needs an SMTP server: `SMTP_ENABLED` default False (`backend/app/core/config.py:738`). Recipients are checked for project membership at send time (`backend/app/services/notification/manager.py:~46-58`). API: `backend/app/routers/notifications.py:82-469`.
- **Run report email content** (`backend/app/services/notification/run_report.py:1-45`): counts; suites (max 15); failing tests with error text (max 25 tests, 400 characters each); whether failures are new against the previous run; AI root causes and summary (subject to the review gate, otherwise a "withheld" notice); release impact (max 8 blocking reasons); links.
- **Email content sections (8)** (`backend/app/models/email_report_content.py:8`): project, run, results, suites, failures, release, ai, trends.
- **Role ceilings** (`backend/app/services/notification/report_content.py:26-39`): VIEWER = project, results, trends. TESTER = those plus run, suites, failures. QA_ENGINEER / QA_LEAD / ADMIN = all 8. RELEASE_MANAGER / PROJECT_MANAGER / PRODUCT_MANAGER = project, results, trends, release. DEVELOPER = the tester set plus ai. A project can narrow sections per role; a user can only remove sections from their own mail.
- Offline mode (guide: on by default) refuses a mail relay outside the network and recipients outside allowed domains (`reports.py:~222-225`). Default value not re-verified by me.

---

## 18. Charts and visuals worth a screenshot

Chart kit in `frontend/src/components/charts/`: time series (overlays, brush, release markers, notes), multi-series, stacked columns, bar, donut (max 5 slices, then a ranked bar; `chartCatalog.ts:36`), heatmap, coverage treemap, coverage history, test scatter and a 3D scatter (WebGL), status Sankey, failure-groups graph, duration histogram, duration trend, execution-time trend, execution timeline (waterfall), slowest tests, test duration history, day strip, gauge bar, ring gauge, sparkline, evidence lanes, table view, customise panel, full screen, zoom.

Heatmap kinds (4): suite_day, test_run, suite_environment, suite_release; test_run and suite_release need one project; default 40 rows, max 60 (`backend/app/services/heatmap_service.py:97-114`).

Suggested screenshots (each exists in code as described above):
1. Overview: readiness banner + five KPI tiles + pass-rate trend.
2. Runs table with the Verdict column and the pipeline verdict banner.
3. Run > Timing waterfall (needs a report with timestamps).
4. Run compare with classification chips.
5. Trends hero chart with GO line, No-Go zone and release markers.
6. Trends > Execution time (wall clock vs summed; 20 slowest tests).
7. Coverage map treemap and the Env x release heatmap.
8. Failures > Groups (signature groups) and the Scatter (duration vs failure rate, optional 3D).
9. Explorer small multiples (12 panels).
10. Inbox: Assigned to me / Team failures and the Approvals tab.
11. Summary report with Results by suite and the export menu.
12. Value metrics: headline, hours-saved chart and "How is this calculated?".
13. Live page with an active streamed run.
Existing screenshots in the repo (`docs/product/screenshots/`, captured 11 November 2026 at commit 347f5abd per README): consolidated-report.png, failures-top-failing.png, overview-kpis.png, overview-pass-rate-trend.png, readme-hero.png, run-report.png, suite-run-history.png, test-library-health.png, trends-pass-rate.png. They predate HEAD; re-capture before launch.

---

## 19. Feature flags touching this domain (defaults)

| Flag | Effect | Default |
|---|---|---|
| `ask_ai_chat` | Ask AI nav item and "Ask AI about this run" (also needs an LLM) | ON (migration 0100) |
| `manual_upload` | "Upload report" button on Runs | ON for new installs (0201); OFF stays on upgraded installs |
| `perf_regression_detection` | Duration regressions on run Changes/Timing; per-test perf drift insight | seeded OFF (0069); ON for new installs (0204) |
| `cross_run_insights` | Insights card and tab | ON per user guide; seed migration 0243 seen, key not read in the migration |
| `weekly_retro_digest` | Weekly Retro digest type | OFF (0069) |
| `test_case_requirement_traceability` | Requirement keys on test cases | ON new installs / OFF upgraded (0229) |
| `viz_*` (six flags) | none | retired (0196/0197) |

Flags are database rows with a 30 s cache and global / project / role / percentage rollout (`backend/app/services/feature_flags.py`); admin page `/settings/feature-flags` (admin only). The frontend reads four flags: ask_ai_chat, manual_upload, test_case_requirement_traceability, weekly_retro_digest.

---

## Doc/code disagreements and things not to claim

### A. Where a doc or code comment disagrees with the code
1. **Releases nav item role.** `frontend/src/content/guide/navigation.md` says a viewer, tester or QA engineer sees eleven items and "Releases" is for QA lead and administrator. Code: Releases requires QA_ENGINEER+ (`navConfig.ts:134,167`; route guard `App.tsx:332-335`). A QA engineer sees Releases.
2. **Item counts.** The guide's "eleven items" and the `navConfig.ts` comment "11 / 12 / 13" both count Ask AI, which is conditional. Without Ask AI: 10 / 11 / 12 (viewer-tester / QA engineer / QA lead-admin).
3. **Inbox tabs in the navigation guide.** The table lists two tabs ("Assigned to me, Approvals"); the code and the Inbox guide have four (plus Activity, Insights) (`MyFailuresPage.tsx:73`).
4. **Approvals sources.** `frontend/src/content/guide/inbox.md` lists four sources; code has a fifth, "Agent actions" (QA lead only) (`ApprovalsTab.tsx:38-41,71`).
5. **Trends email delivery.** `frontend/src/content/guide/reports.md` says Send "sends one message to all of them". Code sends an individual message to each recipient, with role-dependent sections (`reports.py:~229-234`).
6. **Explorer flag comment.** `App.tsx:173-174` says the Explorer sidebar entry is gated on an advanced-charts rollout. The `viz_*` flags are retired and the entry is unconditional.
7. **README category list.** README "A category for every failure: Product Bug, Test Data, Automation Defect, Flaky or Infrastructure" lists five; the stored enum has a sixth, UNKNOWN, and the Failures page has an "Uncategorized" KPI. Do not say every failure gets one of five categories.
8. **Insights "four checks".** `user-guide/dashboards.md` heading says four; its table has five rows (AI budget is the fifth).
9. **Expected runs access.** `App.tsx` opens `/settings/expected-runs` to every role (read), but the settings index lists it for QA_LEAD+ only (`settingsNav.ts:70`), so lower roles reach it only by link (for example from the Trends callout).
10. **My API keys.** Route `/settings/my-api-keys` is open to all roles; the settings index shows it to QA_ENGINEER+ only (`settingsNav.ts:55`).
11. **Page names.** Sidebar "Home" opens a page titled "Dashboard"; README and older docs say "Overview". Sidebar "Inbox" is route `/my-failures`. Use the sidebar labels in user-facing copy.
12. **`flaky_test_detected`** is in the notification enum but is never produced or offered.
13. **Digests.** The API is per user; the only UI is a QA_LEAD+ page. Do not say "every user can subscribe to digests in the app".

### B. Things not to claim
- **Code coverage.** There is none: no line/branch/statement coverage, no JaCoCo/LCOV/Cobertura/Istanbul import. "Coverage" = which tests ran. `coverage_change` in Run compare = executed vs skipped.
- **Requirements traceability matrix.** Only a flag-gated "lite" feature with manually entered keys; no matrix, no export, no Jira sync, off on upgraded installs.
- **ML failure clustering on the Failures page.** Signature groups are text normalisation of the first error line. Systemic clusters are co-failure groups. (AI pipeline clusters are separate; see the AI inventory.)
- **A global time-window control in the top bar.** It is per page with one shared setting.
- **Share links for dashboards, runs page or Summary report.** The only share-link UI is on the Release gate page; expiry default 7 days, max 30 via API.
- **Mandatory human approval of AI reports by default.** The review gate is audit-only until an admin enforces it.
- **Value metrics as measured savings or money.** It is a three-part estimate with default minutes 20/30/15; hidden under 14 days of data; export is JSON only; no currency.
- **Scheduled PDF/Excel reports.** Scheduled delivery is the digest (email/Slack/Teams) with an optional HTML attachment, dispatched at 07:00 UTC.
- **Email out of the box.** SMTP is disabled by default and must be configured.
- **Semantic search by default or across all record types.** It needs ChromaDB + an embedder and covers test results only; keyword search is substring matching.
- **Live view for uploaded files.** Live shows streamed runs only.
- **Wall-clock timing for every run.** Not reported when the file has no timestamps.
- **Commit lists in regression diff without GitHub.** Needs the project's GitHub integration; max 50 commits.
- **Release filter on every number.** Overview's Active defects, Flaky tests and New failures ignore the release filter; Value metrics ignores release and suite; coverage history ignores both.
- **One flaky definition / one pass-rate definition.** There are two of each (section 14).
- **Dev galleries (`/__charts` etc.)** are not in production builds.

### C. Not verified by me (check before quoting)
- Insight thresholds and the default of `cross_run_insights` (read from docs, not from `insight_detectors.py` or the migration body).
- Whether "Analysis report (1d/7d)" menu items are hidden for roles below QA_ENGINEER (endpoint needs QA_ENGINEER+).
- Mean time to resolve column on Value > By team (from the guide).
- Summary report "Flaky" criteria (`summaryFlakyCriteria.ts` not read).
- Run Analysis and Evidence tab contents; Flaky tests page; Defects page; Release gate; Test cases (other inventories).
- UI surfaces for `/metrics/tia-readiness`, `/metrics/flaky-readiness`, `/metrics/detection-timing`.
- Offline-mode default and exact digest scheduling options beyond the 07:00 UTC beat.
- The Activity tab/page contents.
- Line numbers marked `~`.
- Nothing was run: no UI was opened, so labels come from source strings, not from a rendered screen.
- No fact in this file comes from memory notes; all from the repository.
