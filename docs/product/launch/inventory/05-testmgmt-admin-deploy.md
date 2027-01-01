# Feature inventory 05: test case management, defects, integrations, roles, security/admin, deployment

Scope: the TestLookup repository, `main` at `efda6699e`, re-checked end to end on 30 December 2026. `VERSION` = `0.1.1` plus the `[Unreleased]` CHANGELOG section (`CHANGELOG.md:8`). First written against `ff9f251`.
Method: narrative docs were used as maps; each claim below was then checked against source, migrations, Compose files, manifests or scripts. Evidence is repo-relative `path:line`. Where a claim was read only in a doc and not re-checked line by line in code, the evidence says "(doc)". In the 30 December re-check every statement was read against the code again, but a line number was re-pinned only where its statement was edited or its file had moved a long way (`postgres.py`, `config.py`, `App.tsx`, the test-management routers); other line numbers can be off by some lines.

Conventions used below:
- "Rank" = one of the five ladder roles. "`X` or higher" means that rank or any above it.
- "New install" for a feature flag means: the database had no user and no project when the migration ran (`backend/migrations/versions/0229_test_case_requirement_links.py:68-70`). An upgraded install keeps its stored value.
- `AI_OFFLINE_MODE` defaults to `true` (`backend/app/core/config.py:584`). Anything marked "needs offline mode off" does nothing in a default install.

---

## 1. Test case management

### 1.1 Two catalogues: observed tests and authored test cases

- **What it does.** TestLookup keeps (a) **observed tests**: every test your runs reported, de-duplicated across runs by a fingerprint, created by ingestion and never by hand; and (b) **authored test cases**: cases a person (or an AI draft) writes, versions, reviews and plans. An observed test can be promoted into an authored case.
- **Where.** Observed tests: sidebar **Suites** (`/suites`, page title "Test Suites"), a suite page `/suites/<id>`, an observed test page `/canonical-test-cases/<id>`. Authored cases: sidebar **Test cases** (`/test-management`, page title "Test Case Management"), tabs **Cases**, **Suites**, **Plans**, **Approvals**, and under **More**: **Requirements**, **Strategy**, **Shared steps**, **Baselines**, **Duplicates**, **Audit log**, **Knowledge**, **Pull requests**. **Requirements**, **Shared steps** and **Baselines** show only while their flag is on for the project (1.8, 1.16).
- **Who.** Every project member reads. Writes to authored cases need `TESTER` or higher; creating a suite, moving tests, promoting an observed test need `QA_ENGINEER`; make-default / delete suite need `QA_LEAD`. The Test cases page is read-only in **All Projects**.
- **Limits.** Renaming a test changes its fingerprint, so its history stays with the old identity. Nothing in the observed catalogue is hard-deleted.
- **Evidence.** `frontend/src/App.tsx:171-173,200`; `frontend/src/pages/test-management/tabs.ts:5-22`; `frontend/src/pages/TestManagementPage.tsx:4206-4208` (tabs hidden with their flag); `backend/app/routers/suites.py:195-732`; `backend/app/routers/test_management.py:31`; `backend/app/models/postgres.py:3438-3439` (`ManagedTestCase`: "Manually authored or AI-generated test case with full lifecycle management"); `frontend/src/content/guide/test-management.md:1-55` (doc).

### 1.2 Authored test-case lifecycle (states, actions, who)

- **What it does.** Every authored case is in exactly one of nine states, moved only by named actions that the server checks. Each save and each move writes an immutable version snapshot and an audit entry.
- **The nine states (exact stored values).** `draft`, `review_requested`, `under_review`, `approved`, `active`, `rejected`, `needs_update`, `deprecated`, `archived`.
- **The thirteen actions (exact values).** `request_review`, `claim_review`, `withdraw_review`, `unclaim`, `approve`, `reject`, `request_changes`, `activate`, `flag_stale`, `revise`, `deprecate`, `reinstate`, `archive`.
- **Transition table (project requires review).**
  - `request_review`: draft, rejected -> review_requested
  - `claim_review`: review_requested -> under_review
  - `withdraw_review`: review_requested -> draft
  - `unclaim`: under_review -> review_requested
  - `approve`: under_review -> approved
  - `reject`: under_review -> rejected
  - `request_changes`: under_review -> draft
  - `activate`: approved -> active
  - `flag_stale`: approved, active -> needs_update
  - `revise`: rejected, needs_update -> draft
  - `deprecate`: draft, rejected, approved, active, needs_update -> deprecated
  - `reinstate`: deprecated, archived -> draft
  - `archive`: deprecated -> archived
- **Extra moves when the project does NOT require review** (the default): `activate` from draft and needs_update; `revise` from active. So a case goes straight Draft <-> Active.
- **Extra move when review is required and an approved/active case was edited** (steps, expected result or preconditions): `request_review` from approved and active ("Edited after approval").
- **The per-project switch.** "Require review before a test case becomes Active" in **Projects -> Edit** (`projects.require_case_review`), `QA_LEAD` or higher, **off by default for every project**.
- **Who can do what.**
  - Any write (create, edit, comment, request review, transition, AI generate, AI review): `TESTER` or higher. A `VIEWER` changes nothing.
  - Claim and decide a review (approve / reject / request changes): `QA_ENGINEER`, `QA_LEAD` or `ADMIN`, and only the reviewer who claimed it decides. An author cannot approve their own case, except a `QA_LEAD` / `ADMIN` self-approval with a reason when review is required.
  - Deprecate, Reinstate, Archive: `QA_LEAD` or `ADMIN`, with a reason.
  - The role used is the lower of the person's instance role and their role in the case's project (an instance administrator is not lowered).
- **UI names for the moves** (Details toolbar): **Make active**, **Back to draft**, **Request review**, **Withdraw review**, **Approve my case…**, **Needs update…**, **Deprecate…**, **Archive…**, **Reinstate…**. The **Lifecycle** tab lists every action and why a disabled one is disabled.
- **Flag.** `test_case_lifecycle_v2`, seeded **on** (migration 0144 inserts `enabled_global = true`, rollout 100). With it off, `POST /cases/{id}/transition` is not exposed (404), the Lifecycle tab and status moves disappear, and the older request-review / review-action / Delete (= deprecate) routes remain.
- **Electronic signatures (per project, off by default).** With `projects.require_electronic_signatures` on, approving or rejecting a case asks the person for their password or authenticator code and what the signature means (`reviewed`, `approved`, `verified`). The same setting covers approving a strategy, creating a baseline and closing a test plan run. An API key or a connected assistant cannot sign.
- **Limits.** Editing never changes the status. Deprecated and archived cases cannot be edited until reinstated.
- **Evidence.** `backend/app/models/postgres.py:114-125` (states); `backend/app/services/test_case_lifecycle_service.py:59-72` (actions), `:76-124` (table), `:127-135` (review-off moves), `:139-144` (edited-after-approval), `:146-147` (`REVIEWER_ROLES`, `LEAD_ROLES`), `:175` (`SIGNED_ACTIONS`), `:1-22` (lower-of-two rule); `backend/app/models/postgres.py:405` (`require_case_review`, default false); `backend/migrations/versions/0144_test_case_lifecycle_governance.py:300-310`; `backend/migrations/versions/0309_electronic_signatures.py:31,40`; `backend/app/services/test_signature_vocab.py:6-12,33`; `backend/app/routers/test_management_cases.py:500,588,610,673,688,741`; `user-guide/test-management.md:5-40` (doc).

### 1.3 Versions, history, restore, comments and mentions

- **What it does.** Every save bumps the version and stores a snapshot. **History** compares any two versions, a version can carry a label, and **Restore this version** writes an older version's content as a new version (status and owner are not restored). **Clone** makes a new draft from an existing case. Comments support `@username` mentions that notify the mentioned project member in the app only (bell), never by e-mail, Slack or Teams.
- **Where.** A case's tabs: **Details**, **Timeline**, **Lifecycle**, **History**, **Reviews**, **Comments**, **AI Review**.
- **Who.** `TESTER` or higher for edit / restore / comment.
- **Limits.** Optimistic locking: a save with a stale `expected_version` answers 409 and nothing is overwritten. At most 10 mentions per comment.
- **Evidence.** `backend/app/routers/test_management_cases.py:521` (clone), `:588` (save), `:625` (history), `:642` (diff), `:658` (version label), `:770,781` (comments); `backend/app/routers/test_management_editing.py:79` (`/cases/{case_id}/restore`); `backend/app/routers/test_management_library.py:97` (timeline); `backend/app/services/activity/live_vocab.py:81` (`MAX_MENTIONS_PER_COMMENT`); `frontend/src/pages/TestManagementPage.tsx:351-360` (tabs); `user-guide/test-management.md:23-38` (doc).

### 1.4 Bulk edit

- **What it does.** One action applied to up to 200 selected cases of one project, each case in its own savepoint with its own version and audit row; the answer reports per case `changed`, `unchanged`, `skipped` or `not_found`.
- **Exact action names (nine).** `transition`, `set_owner`, `set_priority`, `add_tags`, `remove_tags`, `move_to_suite`, `move_to_folder`, `set_field`, `update_shared_steps`. The last three belong to folders, custom fields and shared steps (1.16).
- **Where.** Tick cases on **Test cases -> Cases**; the bulk bar offers **Change status**, **Owner**, **Priority**, **Add tags**, **Remove tags**, **Move to suite**, **Apply**, and **Move to folder** / **Set a field** when those features are on. Shortcut Ctrl+E / Cmd+E (doc).
- **Who.** `TESTER` or higher; retire moves (`deprecate`, `archive`, `reinstate`) need `QA_LEAD`.
- **Evidence.** `backend/app/services/test_case_editing_service.py:79-85,95-98`; `backend/app/routers/test_management_editing.py:47`.

### 1.5 Import and export of test cases

- **What it does.** Import reads a CSV (UTF-8; comma, semicolon or tab) or the first sheet of an `.xlsx`, previews every row first (dry run is the default), then creates the valid rows as Drafts at version 1. With `mode=upsert` a row whose **ID** names a case of the project updates that case, when the row's **Version** is the case's current version. **Map columns and values** reads a file that uses its own column names. Export downloads the filtered list as Excel, or in three lossless formats (**Excel, all fields**, **CSV, all fields**, JSON) that the import reads back.
- **Large files and undo.** A file over the direct limits is imported in the background: the file is checked first, then applied, and can be cancelled. A finished import that changed a case can be undone: a case it created is deprecated (not deleted), a case it changed gets its earlier version back, and a case changed since is left alone and reported. A check that nobody applied is removed after 24 hours.
- **Where.** **Import** and **Export** buttons on **Test cases -> Cases**; API `POST /api/v1/test-management/cases/import?project_id=&dry_run=&mode=`, `/api/v1/test-management/case-imports` (background: `POST`, then `/{id}/apply`, `/cancel`, `/undo`), `GET /api/v1/test-management/cases/export/excel`, `GET …/cases/export/v2?format=xlsx-v2|csv|json`, and `/api/v1/test-management/case-exports` (background exports). CLI: `testlookup cases list|get|history|export|create|update|import`. MCP: `list_managed_test_cases`, `get_managed_test_case`, and the write tools `create_draft_test_case` and `propose_test_case_edit`.
- **Who.** Import: `TESTER` or higher, one project selected. Undo an import: `QA_LEAD`, or `ADMIN` when the import also set statuses. Applying the `Status` column (`apply_status=true`): `ADMIN`. Export of the case list: every member. Export of the version history of many cases, or of the audit trail: `QA_LEAD`. One case's own history exports for every member of its project.
- **Limits (exact).** Imported at once: 5 MB file, 2,000 rows, a workbook that expands past 50 MB is refused. A larger file is imported in the background, up to 50 MB and 50,000 rows (a workbook that expands past 200 MB is refused), one import per project at a time. The `Status` column is not applied unless an administrator asks for it (`apply_status=true`); without it every new case is a Draft and an updated case keeps its status. Duplicates (same title, objective, steps, expected result) are skipped. Formula-like cells are stored as text. A direct export holds at most 10,000 cases; above that the API answers `422 export_too_large` and the page starts the same export in the background, up to 100,000 rows, and the file stays downloadable for 24 hours. Test plans export to **Word** and **PDF**, and their results to Excel and CSV; strategies export to Word and PDF. Requirement links export as CSV, Excel or JSON (`GET …/traceability/export`, 1.8). There is no import of plans and no reader for other test-management tools' native formats: a file from another tool must be CSV or `.xlsx`, with column mapping and an **External Ref** column (for example `testrail:C1234`) to keep its ID.
- **Evidence.** `backend/app/core/test_library_vocab.py:152-162,185,214-229`; `backend/app/services/test_case_import_job_vocab.py:49-52,72,101`; `backend/app/services/test_case_export_job_vocab.py:32-37`; `backend/app/routers/test_management_library.py:131-141`; `backend/app/routers/test_case_imports.py:165,303,322,343-346`; `backend/app/routers/test_case_export_jobs.py:196-235`; `backend/app/routers/test_management_exports.py:101,277,446,541,666,783`; `backend/app/routers/test_management_data_exports.py:71-88,176-204`; `backend/app/services/test_case_import_undo_service.py:1-12`; `cli/testlookup_cli/commands/case_writes.py:155,203,319`; `mcp/tools/test_management_writes.py:44,118`.

### 1.6 Filters and saved views

- **What it does.** The case list filters by Status, Type, Priority (several values each), Suite and Owner (one each), automation state and (with traceability on) requirement key, plus folder and custom-field values when those features are on (1.16); filters live in the URL. Built-in views: **My drafts**, **My P0/P1**, **Unautomated**, **AI drafts**. **Save view** stores a named filter set for you or shared with the project.
- **Evidence.** `backend/app/routers/test_management_cases.py:309`; `backend/app/core/test_library_vocab.py:55-78` (view keys, built-in views); `frontend/src/content/guide/test-management.md:80-94` (doc); `backend/app/routers/saved_views.py` (router exists).

### 1.7 Test library health and Insights

- **What it does.** A server-computed score (0-100) over a project's whole authored catalogue (deprecated and archived cases excluded), shown as a banner (**HEALTHY** from 66, **AT RISK** from 33, **BLOCKED** below, or **Getting started** below 10 non-retired cases) and explained on **Insights**.
- **Exact weights.** `automation` 0.35, `stale_drafts` 0.20, `review_freshness` 0.20, `retired_in_open_plans` 0.25. Tags: >= 85 healthy, >= 70 needs attention, else at risk. Review freshness uses a 14-day scale. Automation target default **60 %** per project (`projects.automation_target_pct`), changed with **Change target** (`QA_LEAD`).
- **Insights cards.** **Library health**, **Review queue · N**, **Strategy gaps** (Deprecated cases in active plans; Aging reviews over SLA; Automation below target; Stale drafts >= 30d; Flaky and active; No owner), **Recent activity**, **Automation coverage**, and (with the traceability flag) **Requirement coverage**.
- **Where.** **Test cases -> Cases** banner and **Insights**; API `GET /api/v1/test-management/health?project_id=` (a project is required), `GET /api/v1/test-management/cases/evidence-gaps`.
- **Who.** Every project member reads.
- **Limits.** Per project only (no cross-project score). A project with no authored case is "not measured", never 0.
- **Evidence.** `backend/app/core/test_library_vocab.py:113-130,140-144`; `backend/app/services/test_library_health_service.py:393-445`; `backend/app/routers/test_management_library.py:78`; `backend/app/routers/test_management_cases.py:545`.

### 1.8 Requirements and traceability

- **What it does.** A person types requirement keys (for example `REQ-PAY-07`) on an authored case, with a link type. A project also keeps **requirement records**: a key, a title, a description, a link and a status (`active` or `retired`). The **Requirements** tab lists each requirement with the test cases linked to it, what the links say (`verified`, `partly_verified`, `related_only`, `no_link`) and what closed test plan runs say (`verified`, `partly_verified`, `failed`, `blocked`, `not_run`, `not_covered`). It filters by release, baseline, coverage or result, and can show a grid of requirements against test cases. The Insights card reads "Requirements covered 12 of 15".
- **Exact link types.** `verifies`, `partially_verifies`, `related` (UI labels: verifies, partly verifies, related). Gap reasons: `no_link`, `related_only`, `partly_verified`.
- **Look-up in a tracker (optional).** A project can choose Jira, GitHub or GitLab as the place where its requirement keys are looked up for a title and status, over the connection the project already has. It is off until someone chooses a tracker (`projects.requirement_tracker` is NULL), refused in offline mode, runs hourly, and asks for each key at most once in 24 hours. It reads; it does not create or sync requirements.
- **Where.** A case's **Details -> Requirements** (**Add requirement**, **Remove**); **Test cases -> More -> Requirements**; **Insights -> Requirement coverage**; API `GET/POST /api/v1/test-management/cases/{id}/requirements`, `DELETE …/requirements/{requirement_link_id}`, `GET /api/v1/test-management/traceability/gaps?project_id=`, `GET …/traceability/matrix`, `GET …/traceability/export?format=csv|xlsx|json`, `GET/PUT/POST …/traceability/look-up`, and `/api/v1/test-management/requirements` (list, create, read, change, delete).
- **Who.** `TESTER` or higher to add or remove a link. Requirement records and the look-up setting need the permission `requirement.write`: `QA_LEAD` or higher, or the job role `PRODUCT_MANAGER`. Every member reads.
- **Flag.** `test_case_requirement_traceability`: **on for a new install, off for an upgraded install** (migration 0229; migration 0310 changed only its description). Off: the routes answer 404 and the page shows nothing of it. The result columns need the `test_plan_runs` flag too (1.9); without it only the links are counted.
- **Limits / not there.** Keys are free text; a key is 1-200 characters. A requirement with a linked case cannot be deleted, only retired. A key that only an AI generation batch or a knowledge source names is in the matrix but has no record. Links made before migration 0310 have no record until an administrator runs `POST /api/v1/admin/maintenance/backfill-requirements`, or until somebody adds the requirement or links the key again. There is **no import of a requirement list from a file and no two-way sync with Jira** (the look-up only reads title and status). "Known" keys come from records, typed links, AI generation batches and requirement ids extracted from knowledge sources.
- **Evidence.** `backend/app/core/test_library_vocab.py:393-398`; `backend/app/services/requirement_vocab.py:8-9,20-26,36-46`; `backend/app/services/requirement_traceability_service.py:64-68,262,374`; `backend/app/routers/test_management_library.py:205-256`; `backend/app/routers/test_management_requirements.py:62,99-143,165-234`; `backend/app/routers/test_management_data_exports.py:204`; `backend/app/core/permissions.py:219,269-273`; `backend/app/models/postgres.py:3961` (`Requirement`), `:449` (`requirement_tracker`); `backend/migrations/versions/0229_test_case_requirement_links.py:66-84`; `backend/migrations/versions/0310_requirements.py:49-59`; `backend/app/routers/admin_maintenance.py:308`; `backend/app/worker/celery_app.py:695`; `frontend/src/pages/test-management/requirementsModel.ts:58`.

### 1.9 Test plans, test plan runs and recording manual results

- **What it does.** A plan is a named set of authored cases for a release or initiative. A plan has a version history: every change is kept, an older version can be restored, each plan item is pinned to a case version (`POST …/plans/{plan_id}/items/pin-latest` moves the pins to the current versions), and a plan can be cloned. With the `test_plan_runs` flag on, a plan is **run** many times and every result is kept: **Start a run** copies the plan's cases at their pinned versions and takes a name, a release, a build and up to 10 environments (one run each). In a run, each step of a case can take a result and a note, and the case's result follows from the steps. **Close run** makes the results read-only; reopening needs a reason.
- **Exact values.** Plan status: `draft`, `active`, `in_progress`, `completed`, `archived`. Run state: `open`, `closed`. Result: `passed`, `failed`, `blocked`, `skipped` (an item starts as `not_run`).
- **Assignment, files, defects, report.** Cases of an open run can be assigned to a person, by ticking them, by suite or for the whole run; the person gets one notification in the app and sees them under **Inbox -> My executions**. A result can hold up to 10 files (screenshots, video, PDF, ZIP, text; 25 MiB each by default, `EVIDENCE_MAX_FILE_BYTES`). A failed result has **Create defect** and **Link a defect**; a severe defect, one for Jira, and every defect raised by a tester wait for a QA lead in the Inbox. **Report** shows the cases left to run and the results by suite, person and environment. A release's gate lists the runs that name the release; they change no verdict unless the gate policy sets `manual_runs.blocking`.
- **Where.** **Test cases -> Plans**: **New Plan**, **AI Create Plan**, **Link Suite**, **Start a run**, export to Word / PDF and results to Excel / CSV. API `/api/v1/test-management/plans/{plan_id}/runs`, `/api/v1/test-management/plan-runs/{plan_run_id}` (+ `/close`, `/reopen`, `/items`, `/items/{run_item_id}/results`, `/assign`, `/report`), `/api/v1/test-management/my-executions`, `/api/v1/test-management/environments`, `GET /api/v1/releases/{release_id}/manual-runs`. The older `PATCH /api/v1/test-management/plans/{plan_id}/items/{item_id}/execute` is marked deprecated; it still works and also adds the result to the plan's newest run. CLI: `testlookup plans list|export`, `testlookup plans run create`, `testlookup results record`. MCP: `list_test_plans`, `get_test_plan_run`, `record_test_result`.
- **Who.** Create / edit plans, start, edit, close or delete a run (`testplan.write`) and record results (`testplan.execute`): `TESTER` or higher; the job role `PRODUCT_MANAGER` also holds `testplan.execute`. A case assigned to somebody else takes a result only from that person or from a `QA_ENGINEER` or higher. Assign cases, reopen a closed run and manage environments (`testplan.schedule`): `QA_LEAD` or higher, or the job roles `RELEASE_MANAGER`, `PROJECT_MANAGER`, `PRODUCT_MANAGER`. Delete a plan: `QA_LEAD`. **AI Create Plan**: `QA_ENGINEER`; it picks `approved` and `active` cases only and needs a reachable model.
- **Flag.** `test_plan_runs`: **on for a new install, off for an upgraded install** (migration 0287). Off: the run screens are hidden and every run route answers 404. Results recorded before the upgrade are brought into a run named `Imported results` by `POST /api/v1/admin/maintenance/backfill-test-plan-runs` (administrator), or at the plan's next result.
- **Limits / not there.** A run holds at most 20,000 cases; a result carries at most 500 steps; a run with results cannot be deleted, only closed. With the flag off, the plan screen shows one current result per plan item. There is no scheduling of manual runs (no calendar, no recurring run). There are **no UAT cycles** as a feature (the names appear only in the permission vocabulary, section 4.3).
- **Evidence.** `backend/app/models/postgres.py:4141-4157` (`TestPlan`, status comment at `:4157`), `:4254-4271` (`TestPlanItem`, `execution_status` default `not_run`), `:4500` (`TestPlanRun`); `backend/app/services/test_plan_run_vocab.py:6-34,60,73`; `backend/app/routers/test_management_plans.py:146-352` (clone `:159`, delete `:202-206`, pin latest `:275`, history `:289-313`, deprecated execute `:345`), `:376-381` (AI create); `backend/app/routers/test_management_plan_runs.py:1-13,66-325`; `backend/app/routers/test_management_run_results.py:1-10,48-207`; `backend/app/routers/test_management_environments.py:49-96`; `backend/app/services/test_environment_vocab.py:10`; `backend/app/services/test_evidence_vocab.py:14,46-62`; `backend/app/core/config.py:398`; `backend/app/services/test_run_defect_service.py:1-11`; `backend/app/services/test_plan_run_assignment_service.py:5`; `backend/app/services/test_plan_run_report_service.py:65-121`; `backend/app/core/permissions.py:214-216,257-273`; `backend/app/routers/releases.py:436`; `backend/app/services/release_manual_run_service.py:5`; `backend/migrations/versions/0287_test_plan_runs.py:45-62`; `backend/app/routers/admin_maintenance.py:361`; `backend/app/routers/test_management_data_exports.py:176-189`; `cli/testlookup_cli/commands/plan_runs.py:56,162`; `mcp/tools/test_plan_runs.py:69,109`; `mcp/tools/test_management_writes.py:184`.

### 1.10 AI-generated drafts, AI review, strategy (test-management side only)

- **What it does.** **AI Generate** drafts test cases from a typed description, or from registered documents (RAG). Drafts are saved as `draft` with `ai_generated` set and appear in the **AI drafts** view; a person accepts or rejects them and they follow the normal lifecycle. **AI Review** writes an advisory review record that never counts as a human review. **Generate Strategy** drafts a test strategy document; a strategy has a version history, an older version can be restored, and an approval names the version it approved. After a batch generated from reviewed requirements, the person who generated it can run **Check for missing cases**, which adds drafts and keeps the original ones.
- **Where.** **Test cases -> Cases -> AI Generate**; **Knowledge** tab (**Preview Evidence**, **Generate Test Cases**, **Accept draft**, **Reject draft**); **Strategy -> Generate Strategy**. API `POST /api/v1/test-management/cases/ai-generate` (+ `/async`), `/cases/ai-requirements/async`, `/cases/ai-missing/async`, `/cases/{id}/ai-review`, `/cases/ai-coverage`, `/cases/rag-retrieve`, `/cases/rag-generate`, `/strategies/ai-generate`, `/strategies/{id}/history`, `/strategies/{id}/restore`.
- **Who.** From a description and AI review: `TESTER`. From documents (RAG), AI coverage analysis, strategy generation, AI Create Plan: `QA_ENGINEER`.
- **Flags and limits.** Document-grounded generation needs flag `knowledge_rag` (seeded from `KNOWLEDGE_RAG_ENABLED`, which defaults to false) and a reachable model. A per-user cap applies: `AI_GENERATIONS_PER_USER_PER_HOUR` default 60. Accepting a generated draft leaves it in Draft; it is not auto-activated. **Check for missing cases** needs the flag `case_gap_review`, which no migration seeds, so it is off until an administrator creates it.
- **Evidence.** `backend/app/routers/test_management_ai.py:41-129`; `backend/app/routers/rag_generation.py:58-62,110-114`; `backend/app/routers/test_management_strategies.py:93-115,139-158`; `backend/app/core/config.py:684` (`AI_GENERATIONS_PER_USER_PER_HOUR`), `:1013` (`KNOWLEDGE_RAG_ENABLED`); `backend/app/services/feature_flags.py:45-46`; `backend/app/services/case_gap_review.py:32`.

### 1.11 Duplicate detection (authored cases)

- **What it does.** Flags likely duplicate authored cases for a person to merge or dismiss.
- **Exact bands.** `exact` (equal non-empty fingerprint, score 1.0), `strong` (score >= 0.90 plus a title-similarity floor), `possible` (score >= 0.78).
- **Where.** **Test cases -> More -> Duplicates** (one project). **Who:** merge / dismiss need `QA_ENGINEER`.
- **Evidence.** `backend/app/services/duplicate_detection_service.py:19-25,100-103,480-493`; `backend/app/routers/duplicates.py:202,234,276`.

### 1.12 Suites: create, edit, owners, default suite

- **What it does.** Suites group observed tests. A suite can be created before any run reports it (shown as **Empty**), renamed, tagged, made the project default, deleted once empty, and given an owner.
- **Who.** **New suite**, **Edit**, **Move** tests (up to 200 at once): `QA_ENGINEER`. Make default, delete, set suite owner: `QA_LEAD`.
- **Limits.** A rename does not rewrite past runs; a run that still reports the old name creates that suite again.
- **Evidence.** `backend/app/routers/suites.py:195-688`; `backend/app/routers/test_management_suite_reviews.py:65,132-135` (suite owner `PUT` needs `QA_LEAD`).

### 1.13 Ownership rules and CODEOWNERS import

- **What it does.** Pattern rules map tests to a service and team. A rule matches by one of five kinds with a glob pattern and a priority (higher first). A CODEOWNERS file can be pasted or fetched from the project's GitHub integration to create path rules.
- **Exact match types (stored).** `suite_name`, `component`, `package`, `path`, `label` (UI labels: Suite Name, Component / Class, Package, Full Path, Feature / Epic Label).
- **Where.** `/ownership` (**Ownership**); API `/api/v1/projects/{project_id}/ownership/rules`, `/rules/bulk-import`, `/rules/export`, `/codeowners/import`, `/codeowners/coverage`, `/source-roots`, `/team-channels`.
- **Who.** `QA_LEAD` for rule writes, CODEOWNERS import, source roots and team channels; `rules/bulk-import` needs `ADMIN`.
- **Evidence.** `backend/app/models/postgres.py:6844-6856` (`ServiceOwnershipRule`); `backend/app/routers/ownership.py:42-546` (roles at `:70,105,142,171,235,357,461,523`); `frontend/src/App.tsx:270`.

### 1.14 Auto-assignment of failures and the default QA lead

- **What it does.** When a run is finalised, every failed or broken result that has no assignee gets one, so it lands in someone's Inbox. It never overwrites an existing assignee, and it skips anyone whose account is deactivated.
- **The chain (first match wins, from code).** explicit suite owner -> owner from a path / CODEOWNERS rule (only a project member) -> one of the project's QA leads, spread by a stable hash (the default QA lead is in this pool) -> the project's manager (legacy field) -> one of the administrators, spread by a stable hash -> unassigned.
- **Default QA lead.** Each project gets a synthetic account `qalead-<project slug>` with role `QA_LEAD` and an unguessable password, created with the project, so the chain always has a destination.
- **Manual reassign.** **Reassign** in the Inbox needs `QA_LEAD` or `ADMIN` on the failure's project; the target must be the suite owner or a `QA_ENGINEER` member of the project. Recorded as `failure.reassigned`.
- **Who.** Choosing a different default QA lead: `QA_LEAD` (project update). Resetting the synthetic account's password: **`ADMIN` only**.
- **Evidence.** `backend/app/services/failed_test_assignment_service.py:65-200` (pools; active accounts only), `:202-430` (the chain); `backend/app/services/default_qa_lead_service.py:7-9,40,65-81,88-200`; `backend/app/routers/my_failures.py:547-570`; `backend/app/routers/projects.py:586-597` (reset password guard `require_role(UserRole.ADMIN)` at `:597`).

### 1.15 What is NOT there compared with a classic test management tool

Verified by reading the models and routers:

- No timer-driven execution screen and no scheduling of manual runs. Manual test runs, per-step results and files on a result exist as test plan runs (1.9), behind the flag `test_plan_runs`, which is off on an upgraded install.
- No import of a requirement list from a file (a case import can link cases to keys through its **Requirements** column) and no two-way sync of requirements with Jira. Requirement records, the coverage matrix, the export and the read-only look-up exist (1.8), behind the flag `test_case_requirement_traceability`, which is off on an upgraded install.
- No UAT cycle or acceptance sign-off feature (permission names exist, no route uses them; see 4.3). The electronic signature on closing a test plan run (1.2) is a signature on the run's results, not an acceptance workflow.
- Shared steps, folders and custom fields exist (1.16), each behind a flag that is off on an upgraded install.
- No reader for other tools' native formats; CSV / `.xlsx` only, with column mapping (1.5).
- Job-role pages (release cockpit, delivery plan, feature readiness, developer inbox) are not built: `frontend/src/App.tsx` has no route for them, and `user-guide/roles-and-permissions.md:80` says so (doc).

### 1.16 Folders, custom fields and templates, shared steps, files on cases, baselines

Each is behind its own feature flag, **on for a new install and off for an upgraded install**. Off: the routes answer 404 and the page shows nothing of it.

- **Folders** (flag `test_case_folders`, migration 0311). A folder tree beside the case list, up to six levels deep and 2,000 folders per project. A case keeps its suite. Create, rename and move a folder: `TESTER`. **Create from suites** (first folders from suites or feature areas) and delete a folder: `QA_ENGINEER`. API `/api/v1/test-management/folders`. Evidence: `backend/app/routers/test_management_folders.py:43-117`; `backend/app/services/test_case_folder_vocab.py:7,13,17`.
- **Custom fields and templates** (flag `test_case_custom_fields`, migration 0312). A project's own fields on its test cases: `text`, `number`, `date`, `single_choice`, `multi_choice`, `user`; optional or required; at most 30 in use. Templates give a new test case its starting content; at most 50. Manage fields: `QA_LEAD`, on **Admin → Project → Test case fields** (`/settings/test-case-fields`). Manage templates: `QA_ENGINEER`. API `/api/v1/test-management/case-fields`, `/case-templates`. Evidence: `backend/app/routers/test_management_fields.py:53-193`; `backend/app/services/test_case_field_vocab.py:24,31,35,48`; `frontend/src/App.tsx:217`.
- **Shared steps** (flag `test_case_shared_steps`, migration 0313). Steps written once and used in many cases, with versions; at most 50 steps in a block and 500 blocks per project. Changing a block makes a new version; the cases that use an older one are updated by choice, each with a new version of its own (bulk action `update_shared_steps`). Create, change, delete: `QA_ENGINEER`. **Test cases -> More -> Shared steps**; API `/api/v1/test-management/shared-steps`. Evidence: `backend/app/routers/test_management_shared_steps.py:46-121`; `backend/app/services/shared_step_vocab.py:18,26,28`.
- **Files on test cases** (flag `test_case_files`, migration 0313). Up to 10 files on a case, kept with each saved version; the same types and size limit as files on a result (1.9). Upload: `TESTER`. API `/api/v1/test-management/case-files`. Evidence: `backend/app/routers/test_management_case_files.py:50-90`; `backend/app/services/test_case_file_vocab.py:12,15`.
- **Baselines** (flag `test_baselines`, migration 0286). A named set of test cases frozen at the version each has now, taken from the case list's filters, one suite or a test plan; at most 20,000 cases. A baseline cannot be edited. It shows which cases changed or were retired since, two baselines can be compared, and it exports as CSV, Excel or JSON with a SHA-256 digest of the frozen versions. Create: `QA_ENGINEER`. Delete, with a reason: `QA_LEAD`. **Test cases -> More -> Baselines**; API `/api/v1/test-management/baselines`. Evidence: `backend/app/routers/test_management_baselines.py:59-177`; `backend/app/services/test_baseline_vocab.py:4,7-8,20`; `backend/app/services/test_baseline_service.py:69-72`; `backend/app/routers/test_management_data_exports.py:250`.
- **Flag seeding.** `backend/migrations/versions/0286_test_baselines.py:36-55`, `0311_test_case_folders.py:51-70`, `0312_test_case_custom_fields.py:40-59`, `0313_shared_steps_case_files.py:45-68`: each inserts its flag with `enabled_global` true only when no user and no project exists.

---

## 2. Defects

### 2.1 One-click Jira issue

- **What it does.** From a failing test, a quarantined test or an Ask AI suggestion, a form opens with a server-prefilled ticket (summary `[TestLookup] <test or cluster>`, failure text, occurrence history, branch/build, link back, and an AI root-cause block when one exists). The person picks the Jira project and issue type and confirms; nothing is filed without that click.
- **Where.** **Failures** (**Jira**), **Flaky tests** (**File Jira**), Ask AI; API under `/api/v1/projects/{project_id}/defects/jira/…` (metadata, preview, create).
- **Who.** `QA_ENGINEER` or higher with access to the project.
- **Needs.** Jira configured and enabled (`JIRA_ENABLED` default `false`; or the Jira card at `/settings/integrations`) and `AI_OFFLINE_MODE=false`. Jira Cloud REST v3 with e-mail + API token (doc).
- **Evidence.** `backend/app/routers/defect_jira.py:75-153`; `backend/app/services/defect_jira_service.py:143-168`; `backend/app/core/config.py:718-727`.

### 2.2 De-duplication and recurrence

- **What it does.** If an open defect with the same failure signature is already linked to a Jira issue, no second issue is filed: the recurrence count goes up and the existing issue gets a comment "TestLookup: this failure recurred in build X (recurrence #N)".
- **Evidence.** `backend/app/services/defect_jira_service.py:767-781,997-1005,1182-1185`.

### 2.3 Status sync from Jira, and the "still failing" flag

- **What it does.** A scheduled task mirrors the Jira status onto linked, still-open defects every 15 minutes (at minutes 5, 20, 35, 50), about 50 issues per cycle. If Jira says the issue is done but the same signature failed within the last 7 days, the defect is flagged as closed in Jira but still failing.
- **Also.** An optional inbound Jira webhook (`POST /api/v1/feedback/jira-webhook`, needs `JIRA_WEBHOOK_SECRET`; refused with 403 while unset) marks a defect resolved or invalid when Jira resolves the issue. On the **Defects** page, a status change on a linked defect is written back to Jira when Jira is reachable (doc).
- **Evidence.** `backend/app/worker/celery_app.py:272-274`; `backend/app/services/defect_jira_service.py:89,92,1860-1891`; `backend/app/routers/feedback.py:272`; `backend/app/core/config.py:727`.

### 2.4 Promote a failure cluster to a defect, with approval

- **What it does.** On a run's analysis, **File defect** / **Promote to Defect** turns a failure cluster into a defect. Severity is pre-filled from the composite risk score: `CRITICAL` >= 70, `HIGH` >= 50, `MEDIUM` >= 30, else `LOW`. A promotion that names a Jira project key, is CRITICAL/HIGH, or is below the AI confidence threshold waits for a QA lead in **Inbox -> Approvals** (`/my-failures?tab=approvals&source=defects`). Approving files the Jira ticket if one was requested and Jira is reachable. A defect can also be raised from a failed result of a test plan run (**Create defect**, 1.9) under the same approval rules; one raised by a tester always waits for a QA lead.
- **Who.** Promote: `QA_ENGINEER`. Approve / reject: `QA_LEAD`.
- **Evidence.** `backend/app/services/defect_promotion_service.py:490,524-528`; `backend/app/services/test_run_defect_service.py:1-11`; `user-guide/defects.md:69-82` (doc).

### 2.5 Automatic defect promotion (`defect_commander`)

- **What it does.** A deep-pipeline stage that can create defects from high-confidence clusters. Its defects always wait for QA-lead approval.
- **Flag.** `defect_commander`: **off on every install**; it additionally needs the agent enabled in Act mode under **Admin → AI → AI agents** (it starts disabled, in Shadow mode), Jira configured and offline mode off for any ticket.
- **Do not describe as on by default.**
- **Evidence.** `backend/app/agents/defect_commander.py` (file exists); `backend/migrations/versions/0208_seed_agent_stage_flags.py:82-87` (seeded off); `user-guide/defects.md:129-131` (doc).

### 2.6 Webhook fallback when there is no Jira

- **What it does.** The create form offers **Webhook event** as the target. Instead of calling Jira, TestLookup emits the outbound webhook event `defect.create_requested` with the full prefilled ticket, so the team's own receiver can open a ticket in any tracker.
- **Needs.** An outbound webhook subscription to that event, flag `outbound_webhooks` on, offline mode off.
- **Evidence.** `backend/app/services/defect_jira_service.py:21-22,1133,1153,1321-1338`; `backend/app/services/webhook_service.py:93`.

### 2.7 Defects page triage and Jira epics for recurring clusters

- **Defects page** (`/defects`): **Change status…** (Open, In progress, Resolved, Invalid), **Assign…**, **Link Jira issue…**; `QA_ENGINEER` or higher; works offline (a key is saved locally without a check). API `PATCH /api/v1/projects/{project_id}/defects/{defect_id}`. Evidence: `backend/app/routers/defect_jira.py:153`; `frontend/src/App.tsx:179`.
- **Jira epic for a systemic flake cluster**: opt-in per project (`projects.cluster_epic_suggestions`, off by default), a person's click only, cluster must have failed together in >= 3 runs. Evidence: `backend/app/services/cluster_epic_service.py` (exists); `user-guide/defects.md:84-98` (doc).
- **Not there.** Jira is the only issue tracker with a native connector. Jira Cloud only is documented (REST v3, basic auth). No native connector for GitHub Issues, Azure Boards, Linear or ServiceNow (use the webhook fallback).

---

## 3. Integrations

Common rule: with `AI_OFFLINE_MODE=true` (default) outbound integrations are refused whatever their own switches say. Values saved in the UI win over environment variables. Master switches `JIRA_ENABLED`, `SLACK_ENABLED`, `TEAMS_ENABLED`, `SMTP_ENABLED`, `SPLUNK_ENABLED`, `OCP_ENABLED` all default to `false` (`backend/app/core/config.py:718,736,742,748,754,758`).

| Integration | What it does | Where configured | Who | Flag / default | Under `AI_OFFLINE_MODE=true` |
|---|---|---|---|---|---|
| **Slack** | Posts notifications and digests to a Slack **incoming webhook**. Deployment-wide channel, per-team channel, per-user webhook | `/settings/integrations` (Slack card), `/settings/notifications`, `/settings/team-channels`, **My notifications** | QA lead reads, admin saves deployment-wide; `QA_LEAD` for team channels; each user for their own | `SLACK_ENABLED=false` | Deployment-wide webhook only to hosts in `OFFLINE_NOTIFICATION_ALLOWED_HOSTS` (or on-box); team and personal webhooks only on-box |
| **Microsoft Teams** | Posts an Adaptive Card to a Teams webhook; same three levels as Slack | same pages | same | `TEAMS_ENABLED=false` | same as Slack |
| **Email / SMTP** | Notifications, scheduled digests, report attachments, invitations and password-reset mail | `/settings/notifications` or `SMTP_*` env | admin saves | `SMTP_ENABLED=false`. TLS always; `SMTP_TLS=true` = implicit TLS (465), `false` = STARTTLS (587). Env defaults `SMTP_TLS=true` + `SMTP_PORT=587` do not match each other | On-box relay may deliver; off-box relay needs `OFFLINE_NOTIFICATION_ALLOWED_HOSTS` and `OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS` |
| **Outbound webhooks** | Per-project subscriptions POST signed JSON events to your endpoint | `/settings/webhooks`; API `/api/v1/webhooks` | `QA_LEAD` | flag `outbound_webhooks`: on for a new install (migration 0224), off on an upgraded install until turned on | Off: nothing queued |
| **GitHub** | A check run per ingested run and one sticky PR comment | `/settings/github` (per project) | QA lead / admin | flag `github_checks`: on for a new install (0234), else stored value | Off |
| **GitLab** | One sticky merge-request note and a commit status | `/settings/gitlab` (per project) | QA lead / admin | flag `gitlab`: on for a new install (0234), else stored value | Off |
| **Jira** | Section 2 | `/settings/integrations` (Jira card) or `JIRA_*` | admin saves | `JIRA_ENABLED=false` | Off (one-click answers 503; links saved locally) |
| **Jenkins** | **No plugin and no Jenkins API client.** Jenkins is supported as a source of results: upload from a pipeline step, CI-context detection, a `jenkins_job` field on runs, and a documented `testlookup ci-verdict` recipe | n/a | n/a | n/a | Uploads are inbound, not affected |

Evidence for the table: `backend/app/core/config.py:584,609-615,718-764`; `backend/app/services/notification/slack_service.py`, `teams_service.py`, `email_service.py`, `egress.py` (exist); `backend/app/services/webhook_service.py:245-264`; `backend/app/services/github_checks_service.py:104-115`; `backend/app/services/gitlab_integration_service.py:147-149`; `backend/migrations/versions/0224_webhook_circuit_breaker.py:45-58`; `backend/migrations/versions/0234_github_app_auth.py:32-39`; `frontend/src/App.tsx:232-252`; `backend/app/models/postgres.py:679,695` (`jenkins_job`, `ci_provider` comment `github_actions|jenkins|gitlab_ci|azure_devops|circleci|other`); `user-guide/flaky-tests.md:84` (Jenkins recipe).

### 3.1 Outbound webhooks in detail

- **Exact event names (thirteen).** `run.completed`, `defect.promoted`, `defect.create_requested`, `release.decided`, `flaky.quarantined`, `quota.exceeded`, and seven for test management: `test_case.approved`, `test_case.status_changed`, `test_case.imported`, `test_case.import_undone`, `test_plan.completed`, `test_plan_run.closed`, `baseline.created`. An existing subscription keeps the events it has.
- **Headers.** `X-TestLookup-Event`, `X-TestLookup-Delivery`, and, when the subscription has a secret, `X-TestLookup-Signature` = lowercase hex HMAC-SHA256 of the raw body (no `sha256=` prefix). `User-Agent: TestLookup-Webhook/1.0` (doc).
- **Delivery.** Retries on 408, 425, 429, 500, 502, 503, 504 and network errors with backoff; `max_retries` 0-10, default 5; exhausted deliveries are marked `DLQ`; failed ones can be replayed. A circuit breaker pauses a subscription after `breaker_threshold` consecutive terminal failures (1-100, default 10). Targets must be public addresses unless listed in `OUTBOUND_WEBHOOK_PRIVATE_ALLOWED_HOSTS`.
- **Evidence.** `backend/app/services/webhook_service.py:15-33,85-151` (events), `:1319-1324` (headers), `:1447` (retried statuses); `backend/app/routers/webhooks_outbound.py:99,133-300`; `backend/app/models/schemas.py:12485-12512` (`max_retries`, `breaker_threshold`); `backend/app/services/webhook_breaker.py` (exists); `backend/app/core/config.py:633`; `docs/operations/integrations.md` "Outbound webhooks" (doc).

### 3.2 GitHub in detail

- **Check runs.** Every ingested run with a full 40-character commit SHA posts a check run with pass/fail counts and a link to the run. Up to **50** per-test annotations. If every failure is known-flaky or quarantined the conclusion is `neutral`, not `failure`.
- **PR comment.** One sticky comment per PR (newly failed, known flaky, fixed). Mode: `off`, `failures_only` (default) or `always`.
- **Auth.** A personal access token per project, **or a GitHub App installation** (`auth_kind` `pat` / `app`; App settings at `/api/v1/github/app`, `GITHUB_APP_API_BASE_URL` default `https://api.github.com`). GitHub Enterprise via the API base URL.
- **Also.** The same integration supplies the commit list on a run's **Changes** tab and the CODEOWNERS fetch.
- **Evidence.** `backend/app/services/github_checks_service.py:36,85,207,419,757,842-862`; `backend/app/services/github_pr_comment_service.py:566`; `backend/app/services/github_auth.py:1-22,45`; `backend/app/routers/github_app.py:42-43,130,171`; `backend/app/core/config.py:1103`.

### 3.3 GitLab in detail

- MR note (sticky, modes `off` / `failures_only` default / `always`) and pipeline commit status (`success` / `failed`); base URL defaults to `https://gitlab.com`; PAT with `api` scope; self-managed supported. CI template `user-guide/reference/testlookup-gitlab-ci.yml`.
- **Evidence.** `backend/app/services/gitlab_integration_service.py:110,147-149,607,963`; `backend/app/routers/gitlab_integration.py` (exists); `user-guide/administration.md:313-320` (doc).

### 3.4 Other connectors in this domain

- **Splunk** and **OpenShift / Kubernetes events** (evidence for AI analysis), **Prometheus** (metrics for deep investigation), **Confluence / Jira / URL / document** knowledge connectors, **HashiCorp Vault** as a secret reference provider (`vault:<path>#<key>`, administrator settings pages only). All off or unconfigured by default; Splunk and OpenShift calls are refused in offline mode.
- **Integration health** (`/settings/integration-health`): probes every 15 minutes; Jira, Splunk, GitHub, OpenShift, Slack, Teams, SMTP, Ollama, ChromaDB (+ Prometheus and per-project GitHub / GitLab / Bitbucket rows).
- **Bitbucket** (Data Center and Cloud, providers `bitbucket_dc` and `bitbucket_cloud`): per-project credentials at `/api/v1/projects/{project_id}/bitbucket/{provider}`, `QA_LEAD`. It serves the pull-request test drafts feature (**Test cases -> More -> Pull requests**), which is off per project by default. That feature is outside this inventory.
- **Digests** (`/settings/digests`): Daily (07:00 UTC), Weekly, Per Run, Per Release, Per Suite, Weekly Retro (flag `weekly_retro_digest`, off by default) to email, Slack or Teams.
- **Evidence.** `backend/app/core/config.py:736-745,1096`; `backend/app/services/integration_probe_service.py:200-495`; `backend/app/routers/bitbucket.py:46-95`; `backend/app/services/bitbucket_source.py:45`; `backend/migrations/versions/0289_change_snapshots.py:15-18` (drafting `enabled` default false); `backend/app/services/connectors/` (`confluence_connector.py`, `jira_connector.py`, `url_connector.py`, `document_connector.py`); `backend/app/services/secret_providers/vault.py`; `backend/app/worker/celery_app.py:259-266`; `backend/app/routers/digests.py:25`; `backend/app/models/postgres.py:7166-7173`; `backend/migrations/versions/0069_rag_faithfulness_perf_baseline_retro.py:117-127` (`weekly_retro_digest` seeded off).

---

## 4. Roles and permissions

### 4.1 The role model: ten roles

- **Five ranks, lowest first (exact names).** `VIEWER`, `TESTER`, `QA_ENGINEER`, `QA_LEAD`, `ADMIN`. Each rank includes everything below it.
- **Four job roles.** `RELEASE_MANAGER`, `PROJECT_MANAGER`, `PRODUCT_MANAGER`, `DEVELOPER`. A job role is not a rank: wherever a page or action asks for a rank, a job role counts as `VIEWER`; it adds a fixed set of named permissions. A person can hold job roles as **extra roles** on top of their rank (instance-wide and per project).
- **One AI agent role.** `AGENT`: a registered AI agent with a human sponsor; never given to a person; base permissions are read-only (`project.read`, `requirement.read`).
- **Evidence.** `backend/app/models/postgres.py:97-111`; `backend/app/core/permissions.py:43-69` (ladder, job roles, base rank), `:257-283` (explicit permission sets).

### 4.2 Instance role vs project role: "the lower of the two decides"

- **What it does.** A person has a role on the instance and a role in each project they belong to. Membership decides which projects they see. For a change in a project, both the instance roles and the project roles must allow it (the permission sets intersect). An instance `ADMIN` is not lowered. Reads follow the project role.
- **Example to quote.** A QA lead on the instance who is a viewer in one project only reads there; a viewer made QA lead in one project still cannot change anything there.
- **Projects and membership.** Create a project: `QA_LEAD`. Edit: `QA_LEAD`. Archive (soft delete, revokes the project's credentials): `QA_LEAD`; restore: `ADMIN`. Add / change a member: `QA_LEAD` within what they may grant; remove a member: `ADMIN`. Only administrators give the three manager roles. A new member's default project role is `QA_ENGINEER`.
- **Check your own access.** `GET /api/v1/me/permissions?project_id=<project>`.
- **Evidence.** `backend/app/core/permissions.py:21-25`; `backend/app/core/deps.py:627,741,782,1855`; `backend/app/models/postgres.py:5861-5875` (`ProjectMember`, default role at `:5870`); `backend/app/routers/projects.py:208-212,268-272,370-374,423-431`; `backend/app/routers/users.py:1074,1138,1208`; `backend/app/routers/me_permissions.py:51`.

### 4.3 Permissions

- **Count.** 47 named permissions (counted from `PERMISSION_SPECS`). Each has a minimum rank and an "agent ceiling" (`yes`, `propose`, `draft`, `no`, `never`).
- **Important caveat.** Most routes still ask for a rank. Six permissions are checked by routes, and so admit a job role that holds them: `analysis.trigger` (**Generate comparison report** on Run compare: release manager and developer), `testplan.write`, `testplan.schedule` and `testplan.execute` (test plan runs, results and environments, 1.9: the three manager roles hold `testplan.schedule`, the product manager also `testplan.execute`), `requirement.write` (requirement records, 1.8: product manager), and `testcase.request_drafts` (test drafts from a pull request; no job role holds it). `defect.create` is also checked, inside the handler, when a defect is raised from a test plan run (`backend/app/services/test_run_defect_service.py:98-102`). The user guide also names the e-mail report sections per role (doc). On every other route someone whose only role is a job role sees what a viewer sees. The permission vocabulary includes names for features that are not built (for example `uat.manage`, `acceptance.signoff`, `risk.write`: no route checks them).
- **Evidence.** `backend/app/core/permissions.py:127-175,198-246` (47 entries), `:301-307` (conditional grants); `backend/app/routers/run_compare.py:221`; `backend/app/routers/change_requests.py:409`; `backend/app/routers/test_management_plan_runs.py:86`; `backend/app/routers/test_management_requirements.py:117-234`; `user-guide/roles-and-permissions.md:56-80` (doc).

### 4.4 AI agent identities

- **What it does.** An administrator registers an agent for a sponsor, in named projects, with chosen permissions and an expiry. The agent uses project-bound scoped keys; it never holds more than its sponsor and never a "never" permission (sign, decide, approve, administer, delete, create keys).
- **Where.** **Admin → AI → AI agents → Agent identities** (`/settings/ai-agents?tab=identities`); API `/api/v1/agent-principals`.
- **Flag.** `agent_principals`, on for every install (migration 0267); turning it off makes every agent key answer 401.
- **MCP.** An agent's key works with the MCP server on stdio, and over the network when `TESTLOOKUP_MCP_API_KEY_AUTH=true` (doc: `user-guide/roles-and-permissions.md`, "AI agents").
- **Evidence.** `backend/app/core/agent_principals.py:13,47`; `backend/app/routers/agent_principals.py:54,139-215`; `backend/migrations/versions/0267_agent_principals.py:67-73`; `mcp/token_verifier.py:8-10`; `backend/app/core/permissions.py:249,417-430`.

---

## 5. Security and administration

### 5.1 Single sign-on: SAML 2.0 and OpenID Connect

- **What it does.** Users sign in through an identity provider. Group-to-role mapping, a default role, just-in-time user creation, and an enforcement mode (`OPTIONAL` or `SSO_REQUIRED`, with an admin password fallback while `SSO_ADMIN_FALLBACK_ENABLED=true`).
- **Where.** **Admin → Security & access → SSO & identity** (`/settings/sso`), administrators; API `/api/v1/sso/…` (`/metadata`, `/login-url`, `/acs`, `/slo`, `/oidc/login`, `/oidc/callback`, `/exchange`, `/configs`).
- **Defaults.** `SSO_ENABLED=false` (both SAML and OIDC routes answer 404 until it is true). `SAML_ALLOW_IDP_INITIATED=false`. `SSO_MAX_PROVISIONED_ROLE=ADMIN`.
- **Limits.** SP-initiated sign-in; AuthnRequests are not signed; single logout is IdP-initiated only; no LDAP. OIDC uses state, nonce and PKCE S256 (code comment).
- **Evidence.** `backend/app/routers/sso.py:102,172-1040` (OIDC at `:365-386`, `SSO_ENABLED` check at `:368`); `backend/app/core/config.py:906-945`; `frontend/src/pages/settings/SSOSettingsPage.tsx:2-6,84-101`; `frontend/src/App.tsx:241`.

### 5.2 SCIM 2.0 provisioning

- **What it does.** The identity provider creates, updates and deactivates users, and pushes groups that an administrator maps to project grants. A setting decides whether a SCIM delete deactivates (default) or erases the person.
- **Where.** Base URL `/api/v1/scim/v2`; tokens under **Admin → Security & access → SSO & identity → SCIM Tokens** (shown once).
- **Default.** `SCIM_ENABLED=false`.
- **Evidence.** `backend/app/routers/scim.py:84-92,287,336-1201`; `backend/app/core/config.py:907`; `backend/app/services/scim_delete_setting.py`, `scim_group_service.py` (exist).

### 5.3 MFA (TOTP) and account lockout

- **MFA.** Any user can enrol a TOTP authenticator (six digits, 30-second period) under their profile; 10 single-use recovery codes are shown once. Workspace policy (**Admin → Security & access → MFA & lockout**, `/settings/mfa-policy`, administrators) can require MFA for a rank and above or everyone, plus named job roles. **Requirement is off by default.** SSO sign-ins are exempt; API keys are never challenged. Lost-device recovery is a deployment-level script (`mfa_breakglass.py`, gated by `MFA_BREAKGLASS_ENABLED=false`), not an admin button.
- **Lockout.** **On by default**: 10 consecutive failures lock the account for 15 minutes (threshold 3-100, configurable duration).
- **Evidence.** `backend/app/routers/mfa.py:64`; `backend/app/services/mfa_service.py:164,202,230,407-409,457-459`; `backend/app/core/config.py:889-903`; `frontend/src/App.tsx:256`.

### 5.4 Passwords, sessions, registration, invitations

- New passwords: 8 to 128 characters (`PASSWORD_MIN_LENGTH` can raise the minimum), not a common password, not one repeated character; no composition rule. New and rotated passwords are hashed with **Argon2id**; older bcrypt hashes are still read.
- Access token 30 minutes, refresh token 7 days (defaults).
- Self-registration off by default (`REGISTRATION_ENABLED=false`).
- **Invite User** creates an invitation link (e-mailed when SMTP is set, always copyable, resendable, revocable); the invitee accepts it at `/accept-invite`. **Add User** creates an account with a temporary password shown once. Both are `ADMIN` only.
- **Evidence.** `backend/app/core/password_policy.py:1-19`; `backend/app/core/security.py:10-47`; `backend/app/core/config.py:805-806,835,1220`; `backend/app/routers/users.py:648-652,706-710,883-906`; `backend/app/routers/auth.py:136-162`; `frontend/src/App.tsx:45,364`.

### 5.5 API keys

- **What it does.** Keys for CI and scripts, sent in the `X-API-Key` header, shown once. A key is user-scoped or bound to one project, may carry scopes and an expiry.
- **Exact scopes (seven).** `project:read`, `stream:write`, `project:write`, `project:admin`, `ai`, and two narrow ones: `testcase:write` (create, import and edit test cases, and no other write) and `testplan:execute` (start test plan runs and record results, and no other write).
- **Where.** **My API keys** (`/settings/my-api-keys`), **Streaming API keys** (`/settings/api-keys`, project-bound); API `/api/v1/keys`.
- **Who.** `QA_ENGINEER` or higher creates their own keys.
- **Operator options (defaults).** `API_KEY_MAX_LIFETIME_DAYS=0` (no cap), `API_KEY_REQUIRE_SCOPES=false`, `API_KEY_AI_SCOPE_REQUIRED=false`.
- **Evidence.** `backend/app/routers/api_keys.py:32,66-71,339-380`; `backend/app/core/deps.py:238-246,1077,1224`; `backend/app/core/config.py:1195-1204`; `backend/app/models/postgres.py:5879-5897`; `frontend/src/App.tsx:212,253`.

### 5.6 Audit log, activity log, sealed audit checkpoints

- **Audit dashboard** (`/settings/audit`): gate overrides, quarantine decisions, settings and identity changes, report exports; filter by category and 7/14/30/90 days. Read: `QA_LEAD`; **Export CSV**: `ADMIN`.
- **Activity log** (`/activity`): per-project event ledger with before/after diffs, optional live tail.
- **Test-management audit log**: **Test cases -> More -> Audit log** (`GET /api/v1/test-management/audit`).
- **Sealed checkpoints (optional).** With `AUDIT_SEAL_ENABLED=true` (default `false`) the hourly maintenance task writes signed, chained checkpoints over audit rows so a change made directly in the database shows on verification. `AUDIT_STREAM_URL` (default empty) can copy audit rows out.
- **Protection in the database (optional).** Migration 0314 adds triggers on the audit tables and the saved versions (`settings_audit_log`, `access_audit_logs`, `test_case_audit_logs`, `identity_events`, `test_signatures`, `audit_checkpoints`, `audit_prunings`, and the test case, plan and strategy versions). **They are created switched off.** An administrator switches them on under **Admin → Security & access → Audit dashboard** (`GET/PUT /api/v1/settings/audit-protection`). Switched on, a table refuses TRUNCATE, UPDATE and DELETE, except the application's own removals (retention purge, project reset). It stops mistakes and faults, not a person who holds the database's own credentials.
- **Limit.** Audit tables are append-only in the application; the database enforces it only when the protection above is switched on (off by default); no SIEM forwarder beyond the optional stream; no alerting on audit events.
- **Evidence.** `backend/app/routers/audit_dashboard.py:20,31-102`; `backend/app/routers/activity.py` (exists); `backend/app/routers/test_management_audit.py:54,124`; `backend/app/services/audit_seal.py:1-25`; `backend/app/worker/tasks.py:8272-8283`; `backend/app/core/config.py:1281-1290`; `backend/migrations/versions/0314_audit_protection.py:1-26,47`; `backend/app/routers/app_settings.py:2024-2036`; `frontend/src/pages/settings/AuditDashboardPage.tsx:110`; `frontend/src/App.tsx:229,244`.

### 5.7 Retention and purge

- **What it does.** Per-project retention with four clocks. **Off by default**: nothing is purged until a policy is enabled.
- **Exact defaults (days) and bounds.** Raw events 90 (7-3650); Runs 365 (30-3650); Artifacts 180 (7-3650); Audit 2557 (365-3650).
- **Also.** Keep-last floor: the newest `keep_last_runs` runs are kept (default 10, 0-1000). Purge window default 02:00 UTC, checked hourly. Pause 1-90 days (default 7). **Retention holds** on a project, release, run or compliance pack stop every purge and deletion until an administrator releases them. **Export before delete**: tiers `summary`, `evidence`, `full`; targets `collect`, `retain`; 512 MiB cap; 72-hour collection window. Preview before purge.
- **Where.** **Admin → Project → Retention & purge** (`/settings/retention`); API `/api/v1/projects/{id}/retention-policy` (+ `/preview`, `/purge`), `/retention-holds`, `/api/v1/settings/retention-defaults`.
- **Who.** Policy changes and purge: `ADMIN`. Place a hold: `QA_LEAD`; release a hold: `ADMIN`.
- **Evidence.** `backend/app/services/retention_service.py:175-188`, `:35` (the audit clock covers `access_audit_logs`, `test_case_audit_logs`, `test_signatures`); `backend/app/services/retention_vocab.py:19-20,39,59-64,105-106`; `backend/app/routers/retention.py:79,130-947` (hold place `:880` `QA_LEAD`, release `:947` `ADMIN`); `backend/app/worker/celery_app.py:196`; `frontend/src/App.tsx:255`.

### 5.8 Backup, restore, upgrade

- **Compose.** `make backup` writes one `backups/testlookup-backup-<UTC>.tar.gz` with a PostgreSQL dump, a MongoDB dump, the object-store volume and a manifest; `QUIESCE=1` and `BACKUP_DIR=` options. `make restore FILE=…` (refuses a migration-head mismatch unless `FORCE=1`). `make preflight TAG=…`, `make upgrade TAG=…`, and `make rehearse-upgrade FILE=…`, which rehearses an upgrade on a copy restored from a backup. No automatic rollback; nothing schedules backups.
- **Not in the backup, by design.** Valkey/Redis and ChromaDB. The search index is rebuilt from PostgreSQL after a restore; knowledge chunks and agent memory exist only in ChromaDB.
- **Kubernetes.** Optional backup component: a daily CronJob `testlookup-backup` (02:17) to a PVC plus a restore Job; enabled in the K3s and OpenShift + Artifactory overlays, opt-in elsewhere (doc).
- **Evidence.** `Makefile:124-136`; `scripts/ops/backup.sh`, `restore.sh`, `preflight.sh`, `upgrade.sh`; `k8s/components/backup/README.md:14,37`; `k8s/components/backup/cronjob-backup.yaml:20`; `user-guide/administration.md:574-625` (doc).

### 5.9 Project data: export, import, reset

- **Export** a project (settings and catalogue; optionally run history, members, reviews) as a signed ZIP offered for 72 hours: `QA_LEAD` or higher on the instance and in the project. **Import** always creates a NEW project (never a merge): `ADMIN`. **Reset** (delete runs, or wipe project data): `ADMIN`, typed project name. CLI `testlookup projects export|import`.
- **Limits.** 50 MB per archive without run history, 2 GB with it; 2,000 runs with history; archive format version 4 (versions 1 to 4 are read); an export is not a backup (raw uploads, defects and instance settings are not included); no secret is exported (doc).
- **Evidence.** `backend/app/routers/project_data.py:120,198-640` (export `QA_LEAD` at `:198-252`, import/reset `ADMIN` at `:423-640`); `backend/app/services/project_export_vocab.py:29-33,56,79,82,88`; `frontend/src/App.tsx:254`; `user-guide/administration.md:365-372` (doc).

### 5.10 Personal data: export, erasure, erasure requests

- **What it does.** Every signed-in person can download a signed archive of their own data (**Profile -> Your data -> Download my data**), available 72 hours. An administrator can export or erase any person (**Users -> Personal data**): the account is disabled at once, then pseudonymised (`erased-<8 hex>`, "Erased user"); audit records are kept. A person can ask for erasure from their profile; an administrator decides. API keys cannot export or erase.
- **Evidence.** `backend/app/routers/subject_rights.py:129-211`; `backend/app/routers/subject_erasure.py:79-96`; `backend/app/routers/subject_erasure_requests.py:58-115`; `user-guide/compliance.md:148-187` (doc).

### 5.11 Feature-flag page

- **What it does.** Lists every flag row with a global switch, rollout percentage and optional project and role allow-lists. Changes are audited and cached for 30 seconds.
- **Where.** **Admin → System → Feature flags** (`/settings/feature-flags`); API `/api/v1/feature-flags` (list, create, get, patch, delete) and `GET /api/v1/feature-flags/{key}/status` (any signed-in user).
- **Who.** `ADMIN` only.
- **Rules worth quoting.** `enabled_global` false = off whatever else is set; an allow-list only narrows a flag that is on; a flag with no row is off (except five keys with an environment fallback: `knowledge_rag`, `contract_validation`, `change_ownership`, `async_decision_report_supersession`, `aiq_gap_refinement`).
- **Flags in this domain and their defaults.** `test_case_lifecycle_v2` on; `test_case_rich_detail` on; `test_case_requirement_traceability`, `test_plan_runs`, `test_baselines`, `test_case_folders`, `test_case_custom_fields`, `test_case_shared_steps`, `test_case_files` on for new installs only; `case_gap_review` has no seeded row, so it is off; `outbound_webhooks`, `github_checks`, `gitlab` on for new installs only; `knowledge_rag` off unless `KNOWLEDGE_RAG_ENABLED` was true at migration time; `weekly_retro_digest` off; `defect_commander` off; `agent_principals` on; `drop_folder_watcher` off.
- **Evidence.** `backend/app/services/feature_flags.py:1-23,45-56,144-190`; `backend/app/routers/feature_flags.py:35`; `frontend/src/App.tsx:248`; migrations `0144:300-310`, `0229:66-84`, `0224:45-58`, `0234:32-39`, `0286:36-55`, `0287:45-62`, `0311:51-70`, `0312:40-59`, `0313:45-68`, `0208:82-87`, `0267:67-80`, `0254` and `0269` (`drop_folder_watcher`); `docs/operations/feature-flags.md:59-126` (doc for the rest).

### 5.12 What is stored where

| Store | Holds | Evidence |
|---|---|---|
| **PostgreSQL 16** | System of record: users, projects, runs, test results, authored cases and versions, defects, releases, policies, feature flags, audit rows, upload receipts | `docker-compose.yml:29-30`; `backend/app/models/postgres.py`; `backend/app/core/config.py:240` |
| **MongoDB 7** | Evidence and documents: raw results, execution logs, run summaries, AI run versions and payloads, decision evidence and reports, pipeline event log (default database `testlookup_logs`) | `docker-compose.yml:85-86`; `backend/app/core/config.py:245` |
| **Valkey 8 (Redis protocol)** | Celery broker and result backend, live-event streams, caches (feature flags 30 s, sessions revocation list, recent searches), rate limits and locks. Settings keep `REDIS_*` names | `docker-compose.yml:119-120`; `backend/app/core/config.py:278`; `backend/app/services/feature_flags.py:55-56` |
| **S3-compatible object store** (bundled: versitygw) | Report uploads, attachments, exports, compliance packs, knowledge documents. Settings keep `MINIO_*` names; default bucket `test-telemetry` | `docker-compose.yml:168-169`; `backend/app/core/config.py:253-256` |
| **ChromaDB** (optional, `local-llm` profile) | Vector index for semantic search, the semantic analysis cache, knowledge chunks and agent memory | `docker-compose.yml:259-262`; `backend/app/core/config.py:558-572` |
| **Ollama** (optional, `local-llm` profile) | Local models | `docker-compose.yml:228-231` |

- Secrets (integration tokens, TOTP seeds) are encrypted by the application with a key derived from `APP_SECRET_KEY`; other data at rest is **not** encrypted by the application (`user-guide/compliance.md:257`, doc).
- MongoDB is SSPL-1.0 and is not included in the offline bundle (`deploy/images.manifest.txt` marks `mongo:7` as `external`).

---

## 6. Deployment

### 6.1 Supported modes

| Mode | Command / files | Notes | Evidence |
|---|---|---|---|
| Compose demo / dev from a clone | `make quickstart` (= `make demo`), `make dev`, `make dev-llm`; `docker-compose.yml` | Builds from source; development mode with passwordless **Quick Login**; loads demo projects and uploads `samples/junit/*.xml` | `Makefile:50,64,436-448` |
| Compose dev-lite | `make dev-lite`; `docker-compose.dev-lite.yml` | Smaller stack; has no beat scheduler and no MCP service | `Makefile:83`; `docker-compose.dev-lite.yml` (services) |
| Compose, published images, no clone | `install.sh` + `docker-compose.release.yml` | Production mode; admin password in `.env` as `INITIAL_ADMIN_PASSWORD`. Options `TL_DIR` (default `./testlookup`), `TL_PROFILE` (`demo`, `local-llm`; several separated by commas), `TL_NO_UP=1`, `TL_REF`, `TESTLOOKUP_VERSION`, `TL_GCP_VM=1`. `TL_INSTALLER_VERSION` is read by the release bootstrap script, not by `install.sh` | `install.sh:14-37,576-581`; `scripts/release/install-bootstrap.sh:95`; `docker-compose.release.yml` |
| Compose air-gapped | `docker-compose.release.yml` + `docker-compose.airgap.yml` | Re-points every image at your registry | `docker-compose.airgap.yml` |
| Single VM (GCP) | `install.sh` with `TL_GCP_VM=1`; `docker-compose.gcp-vm.yml` | Needs a tagged release; images pinned by digest | `install.sh:33-36,468-475` |
| Public read-only demo | `docker-compose.release.yml` + `docker-compose.demo.yml` (Cloudflare tunnel) | For hosting a demo, not a team install | `docker-compose.demo.yml` (service `cloudflared`); `backend/app/core/config.py:844` (`DEMO_MODE=false`) |
| Cloud Run templates | `infra/cloudrun/*` | Templates only; you supply managed data services | `infra/cloudrun/` |
| Kubernetes generic | `k8s/base` + overlay; `scripts/deploy-k8s.sh --cloud=<aws|gcp|azure|self-hosted>`; `make k8s-deploy-dev|staging|prod` | You provide PostgreSQL, MongoDB, Valkey/Redis and S3 storage and the `testlookup-secrets` Secret | `scripts/deploy-k8s.sh:6-9`; `Makefile:326-332` |
| Single-node K3s | `k8s/overlays/k3s`, `k3ssetup/bootstrap-k3s.sh`, `k3ssetup/deploy-k3s.sh`; `make k8s-oneclick-k3s`, `make k8s-deploy-k3s` | In-cluster data stores; Traefik; `local-path` storage is node-local | `k8s/overlays/k3s/`; `Makefile:352-358` |
| OpenShift | `k8s/overlays/openshift` (`make k8s-deploy-openshift`) | Routes with edge TLS | `k8s/overlays/openshift/route.yaml`; `Makefile:335` |
| OpenShift + Artifactory (air-gapped) | `k8s/overlays/openshift-artifactory`, `openshiftsetup/` (`make k8s-deploy-openshift-artifactory`, `make k8s-mirror-images-openshift`) | In-cluster data stores, one registry | `Makefile:364-370` |
| Managed clouds | AWS EKS (`infra/aws/terraform` + `k8s/overlays/aws-eks`), Google GKE (`k8s/overlays/gcp-gke`), Azure AKS (`k8s/overlays/azure-aks`) | Terraform is provided for AWS only | `infra/aws/`; `k8s/overlays/` |
| Offline bundle | `make offline-bundle` (`make offline-bundle-plan`), `scripts/release/import-bundle.sh` | One tarball with images, manifests, Compose files, licence texts, checksums; MongoDB excluded; Ollama and ChromaDB only with `--with-llm` | `Makefile:308-311`; `user-guide/air-gapped-install.md:61-113` (doc) |
| Offline model pack | Model weights built on a connected host and side-loaded | Weights are not in the release artifacts; defaults `qwen2.5:7b-instruct` and `nomic-embed-text:v1.5` | `user-guide/offline-model-pack.md:1-30` (doc) |

**Kubernetes overlays present (13):** `aws-eks`, `azure-aks`, `dev`, `gcp-gke`, `k3s`, `k3s-telemetry`, `openshift`, `openshift-artifactory`, `openshift-telemetry`, `prod`, `prod-telemetry`, `self-hosted`, `staging` (`k8s/overlays/`). Components (5): `backup`, `colocated-data-stores`, `metrics-auth`, `pytest-sandbox`, `telemetry-client` (`k8s/components/`). The base includes HPAs, PDBs, network policies and per-queue worker deployments (`k8s/base/hpa.yaml`, `pdb.yaml`, `networkpolicy.yaml`, `worker-deployments.yaml`).

**Compose files present (12):** `docker-compose.yml`, `.dev-lite.yml`, `.release.yml`, `.airgap.yml`, `.gcp-vm.yml`, `.demo.yml`, `.monitoring.yml`, `.monitoring-auth.yml`, `.telemetry.yml`, `.alerting.yml`, `.objectives.yml`, `.infrastructure-metrics.yml`.

- **TLS.** Compose has none built in (put a reverse proxy in front). Default ports: frontend 3000, backend 8000, MCP 8002, published on `127.0.0.1` unless `FRONTEND_PUBLISH_ADDR` / `BACKEND_PUBLISH_ADDR` are set (`docker-compose.yml:330,556,614`; the MCP port is always bound to `127.0.0.1`).
- **First admin.** `make create-admin` / `make create-admin-k8s`; a release install creates user `admin` from `INITIAL_ADMIN_PASSWORD`.
- **Start-up guard.** The backend refuses to start in `production` / `staging` with placeholder `APP_SECRET_KEY`, `JWT_SECRET_KEY` or `WEBHOOK_SECRET` (doc: `docs/operations/deployment.md` "Required secrets"). Compose defaults `APP_ENV` to `production` when no `.env` sets it (`docker-compose.yml:364`).

### 6.2 Images and release verification

- **Images.** `ghcr.io/test-intelligence/testlookup/{backend,frontend,mcp}` (`RELEASING.md:14`). One backend image runs the API, Celery workers, beat, seed job and bucket setup.
- **Architectures.** The CI build steps set no `platforms:` and no QEMU step, so the published images are built for the runner's architecture (linux/amd64). The README quotes a size only for linux/amd64 ("0.95 GB for linux/amd64"). **No arm64 / multi-arch image is evidenced.** (`.github/workflows/ci.yml:2610-2643`; `README.md:85`.)
- **Exact wording the repo supports.**
  - "CI records a signed build attestation for each published image, and the release process does the same for the installer, digest manifest and offline bundle." (`README.md:296`)
  - The release install "pulls the published `ghcr.io/test-intelligence/testlookup` images by the digests of a signed release, and it checks the installer against that release before running it." (`README.md:75`)
  - "This needs release 0.1.1 or later. Release 0.1.0 was published without the signed installer" (`README.md:77`)
  - Mechanism: GitHub artifact attestations / signed build provenance (`actions/attest-build-provenance`), verified with `gh attestation verify … --repo test-intelligence/testlookup --signer-workflow test-intelligence/testlookup/.github/workflows/ci.yml --source-ref refs/heads/main`; the offline bundle is verified against `offline-bundle.yml`; a `.intoto.jsonl` SLSA provenance asset is attached to a release. (`README.md:298-310`; `.github/workflows/ci.yml:2470-2476,2700-2714`; `RELEASING.md:63-116`; `install.sh:223-230,271-272`.)
  - Requirement: a current GitHub CLI with attestation verification (Ubuntu 24.04's stock `gh` 2.45 is too old) (`README.md:79`; `install.sh:111-112`).
- **Do not say "cosign"**: the repo uses `gh attestation verify` (Sigstore is mentioned only as the trust material `gh` uses, `user-guide/air-gapped-install.md:51,285`).

### 6.3 Sizing profiles

| Profile | Results/day | Topology | CPU | RAM | Disk (1-year retention, no LLM) |
|---|---|---|---|---|---|
| Small | <= 50k | single host, Compose | 4 vCPU | 8 GB | 100 GB SSD |
| Medium | <= 500k | one larger host or small Kubernetes | 8 vCPU | 16 GB | 500 GB SSD |
| Large | 1M+ | Kubernetes | 16+ vCPU (estimate) | 32+ GB (estimate) | 1+ TB NVMe (estimate) |

- Local-LLM add-on: +4 vCPU / +8 GB RAM / +10 GB disk; a GPU with 8 GB+ VRAM recommended.
- The guide itself labels the large profile and all growth figures as **estimates**, not measurements. Planning number: about 3 KB per result per day across PostgreSQL + MongoDB (estimate).
- Configured guardrails (verified in code): 200 ingest batches/minute/project, 20,000 single live events/minute/project, 50,000 results per upload, 50,000 live-buffer events per run, backpressure at 75 % of cache memory, `CELERY_CONCURRENCY` default 4.
- Compose resource limits (verified): postgres 2 CPU / 4 G, mongo 2 CPU / 4 G, valkey 1 CPU / 768 M, backend 2 CPU / 2 G, worker 2 CPU / 3 G.
- **Evidence.** `user-guide/sizing.md:9-22` (doc); `backend/app/core/config.py:349,354,390,417,425,436`; `docker-compose.yml:56-57,108-109,150-151,388-389,444-445,74`.

### 6.4 Observability options

- Health endpoints: `/health/live`, `/health/ready`, `/health/version`, `/health/details`. Prometheus metrics at `/metrics` (`METRICS_ENABLED=true` by default; not routed through the bundled ingress). OpenTelemetry tracing setting `OTEL_ENABLED=true` by default (an endpoint must be configured for traces to go anywhere).
- Compose add-ons: `docker-compose.monitoring.yml` (Prometheus, Grafana, Jaeger), `docker-compose.telemetry.yml` (OpenTelemetry Collector, persistent Jaeger, Loki, Prometheus, Grafana), `docker-compose.alerting.yml` (Alertmanager), `docker-compose.monitoring-auth.yml`, `docker-compose.objectives.yml`, `docker-compose.infrastructure-metrics.yml`. Flower (Celery) is in the source-built stack only, bound to loopback.
- Kubernetes: `k8s/monitoring` (PodMonitors, PrometheusRule), `k8s/monitoring-authenticated`, `k8s/monitoring-objectives`, and the three `*-telemetry` overlays. Alert rules in `infra/monitoring/prometheus-rules/`.
- **Evidence.** `backend/app/routers/health.py` (exists); `backend/app/core/config.py:1178,1251`; compose service lists (section 6.1); `k8s/monitoring/`; `infra/monitoring/`.

### 6.5 License, telemetry, known limitations

- **License.** Apache License 2.0 (`LICENSE:1,178-184`; `README.md:357`). Bundled third-party services keep their own licences (MongoDB SSPL-1.0, Valkey BSD-3-Clause, versitygw Apache-2.0, busybox GPL-2.0; `user-guide/air-gapped-install.md:83-113`).
- **No-telemetry statement (exact).** "There is no telemetry, analytics or update check." (`README.md:43`); "TestLookup sends nothing to the project: no telemetry, analytics or update check." (`README.md:274`); "TestLookup's own code has no telemetry, analytics, crash reporting or update check. The web UI reports browser errors and page-timing metrics to your own backend" (`DATA_AND_PRIVACY.md:10-12`). The bundled Ollama runs with `OLLAMA_NO_CLOUD=1` (`DATA_AND_PRIVACY.md:14`).
- **Known limitations (from `docs/maintainers/limitations.md:9-22`, 12 bullets):**
  1. Summary report: `flaky_test_count` stays project-wide; `pass_rate_basis` differs by mode.
  2. Some API endpoints have no typed response contract.
  3. Manifests and schema generation do not prove a given installation is healthy.
  4. Report review enforcement is off by default (`REVIEW_GATE_ENFORCED=false`).
  5. Asynchronous paths are eventually consistent (an accepted upload is not yet a stored run).
  6. AI depth depends on configured resources; confidence is not a calibrated probability.
  7. Offline AI policy is not a network firewall; models and images must be downloaded before sealing.
  8. Unknown feature flags default to off; the legacy flag facade behaves differently.
  9. Admission / backpressure probes can fail open on Redis errors.
  10. No distributed transaction across the stores; no global exactly-once guarantee.
  11. K3s `local-path` storage is node-local; replicas do not protect a failed disk.
  12. Several very large modules (maintainability note).
- **Other stated limits.** No SOC 2 / ISO certification; no application-level encryption of bulk data at rest; no in-cluster mTLS; MFA off by default; tenancy isolation is logical (one database) (`user-guide/compliance.md:251-268`).

---

## 7. Doc/code disagreements and things not to claim

### Doc vs code (code wins)

Still open at `efda6699e`:

1. **Job roles and permissions.** `user-guide/roles-and-permissions.md:66-80` says a job role's permission counts only for **Generate comparison report** and the e-mail report sections. Code also checks `testplan.schedule`, `testplan.execute` and `requirement.write`, which job roles hold (`backend/app/routers/test_management_plan_runs.py:86`; `backend/app/routers/test_management_requirements.py:117-234`; `backend/app/core/permissions.py:257-273`). See 4.3.
2. **Webhook event list.** `frontend/src/content/guide/integrations.md:99` lists six events. Code has thirteen (`backend/app/services/webhook_service.py:85-151`). See 3.1.
3. **Permission count.** `user-guide/roles-and-permissions.md:58` says 46 permissions. Code has 47 (`backend/app/core/permissions.py:127-246`).
4. **Link type spelling.** The UI says "partly verifies"; the stored/API value is `partially_verifies` (`backend/app/core/test_library_vocab.py:394`; `frontend/src/pages/test-management/requirementsModel.ts:21-25`). Use the API value in API examples.

Corrected in the guides since `ff9f251` (listed so that older copy is not reused):

- **Invitations.** Invitations by link work, and `user-guide/administration.md:51` now says so (`frontend/src/App.tsx:45,364`; `backend/app/routers/auth.py:136-162`).
- **Who resets the default QA lead's password.** `ADMIN` only (`backend/app/routers/projects.py:586-597`).
- **Who manages project members.** Add and change need `QA_LEAD` (limited to roles they may grant); only remove needs `ADMIN` (`backend/app/routers/users.py:1074,1138,1208`). `user-guide/administration.md:49` now matches.
- **Outbound webhooks default.** On for a new install, off on an upgraded install (`backend/migrations/versions/0224_webhook_circuit_breaker.py:45-58`), and inert anyway while `AI_OFFLINE_MODE=true`.
- **Password hashing.** New and rotated passwords use Argon2id; legacy bcrypt hashes are only read (`backend/app/core/security.py:10-47`). `DATA_AND_PRIVACY.md:21-22` now says so.
- **Password rule.** Code refuses common passwords and a single repeated character besides the length rule (`backend/app/core/password_policy.py:9-12`).
- **Audit tamper evidence.** Optional signed, chained checkpoints (`AUDIT_SEAL_ENABLED`, default `false`; `backend/app/services/audit_seal.py:1-25`) and optional protection in the database (5.6). Say "optional, off by default", not "none" and not "always".
- **GitHub authentication.** A PAT or a GitHub App installation (`backend/app/services/github_auth.py:1-22,45`).
- **SSO setting.** `SSO_ENABLED` gates SAML and OIDC (`backend/app/routers/sso.py:368`).
- **Compose file count.** The repository has twelve `docker-compose*.yml` files; `docs/operations/deploy-compose.md:5` describes three to start from and four overrides, and says there are more.
- **Ingestion shards on Compose.** `LIVE_INGEST_SHARD_COUNT=8` is the config default, the release Compose file and Kubernetes (`backend/app/core/config.py:436`; `docker-compose.release.yml:358`; `k8s/base/configmap.yaml:79`); the source-built `docker-compose.yml` sets `LIVE_INGEST_SHARD_COUNT=0` (`docker-compose.yml:367`).
- **Make target help text.** `make demo` now prints "Default login: choose Admin under quick login on the sign-in page." (`Makefile:448`).

### Things not to claim

- Do not claim scheduling of manual runs or UAT cycles. Test plan runs with a result for each step, files on a result, assignment and a run report exist (1.9), but the `test_plan_runs` flag is off on upgraded installs.
- Do not claim import of a requirement list from a file or two-way Jira requirement sync. Requirement records, the matrix, the export and a read-only look-up in Jira, GitHub or GitLab exist (1.8); the flag is off on upgraded installs and the look-up is off until a tracker is chosen.
- Do not claim UAT cycles, acceptance sign-off, a risk register, a release cockpit, a delivery plan or a developer inbox as features; only permission names exist for them (4.3).
- Do not say job roles (release / project / product manager, developer) unlock their own pages today; they read as a viewer except for the permissions listed in 4.3.
- Do not claim a Jenkins plugin, or native connectors for trackers other than Jira. Jira is documented for Jira Cloud (REST v3) only.
- Do not say automatic defect creation is on; `defect_commander` is off on every install and its defects still need QA-lead approval (2.5).
- Do not say integrations work out of the box: `AI_OFFLINE_MODE=true` is the default and blocks Jira, Slack/Teams to outside hosts, outside SMTP relays, webhooks, GitHub and GitLab.
- Do not claim arm64 or multi-architecture images, and do not say "cosign-signed". Supported wording is in 6.2.
- Do not claim the no-clone installer works for 0.1.0; it needs 0.1.1 or later.
- Do not claim SOC 2 / ISO / HIPAA certification, encryption at rest by the application, mTLS between services, audit immutability that is on by default or that stops a database owner (the database protection is optional and off by default, 5.6), scheduled backups on Compose, or automatic rollback on upgrade.
- Do not claim MFA is on by default (lockout is; MFA requirement is not), or that SSO / SCIM are on by default (`SSO_ENABLED=false`, `SCIM_ENABLED=false`).
- Do not claim LDAP sign-in, SP-initiated single logout, or signed SAML AuthnRequests.
- Do not claim retention is active by default; nothing is purged until an administrator enables a policy.
- Do not quote the Large sizing profile or disk-growth numbers as measured; the guide labels them estimates.
- Do not say the offline bundle contains MongoDB or model weights; both are separate steps.
- Do not say an AI agent's key works with the MCP server over the network by default; it does on stdio, and over the network only when `TESTLOOKUP_MCP_API_KEY_AUTH` is on (4.4).
- Do not say an AI review counts as a human review, or that AI drafts become Active automatically.

### Items read in docs but not re-verified line by line in code

Digest schedule times other than the daily 07:00 UTC, webhook retry backoff timings, GitHub PR-comment baseline rules, Jira write-back category mapping, project export table counts (29 / 27), SCIM token binding rules. (Verified in code on 30 December 2026 and no longer in this list: 10 mentions per comment, `backend/app/services/activity/live_vocab.py:81`; requirement key length 1-200, `backend/app/core/test_library_vocab.py:398`. The Kubernetes backup keep count of 14 is stated in `k8s/components/backup/README.md:37`.) Treat these as "per the guides" and re-check before quoting numbers in marketing copy.
