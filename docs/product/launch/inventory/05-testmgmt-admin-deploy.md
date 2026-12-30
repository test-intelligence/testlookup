# Feature inventory 05: test case management, defects, integrations, roles, security/admin, deployment

Scope: repository `/home/user/testlookup`, `main` at `ff9f251`, `VERSION` = `0.1.1` plus the `[Unreleased]` CHANGELOG section (`CHANGELOG.md:8`, `:66`).
Method: narrative docs were used as maps; each claim below was then checked against source, migrations, Compose files, manifests or scripts. Evidence is repo-relative `path:line`. Where a claim was read only in a doc and not re-checked line by line in code, the evidence says "(doc)".

Conventions used below:
- "Rank" = one of the five ladder roles. "`X` or higher" means that rank or any above it.
- "New install" for a feature flag means: the database had no user and no project when the migration ran (`backend/migrations/versions/0229_test_case_requirement_links.py:68-70`). An upgraded install keeps its stored value.
- `AI_OFFLINE_MODE` defaults to `true` (`backend/app/core/config.py:568`). Anything marked "needs offline mode off" does nothing in a default install.

---

## 1. Test case management

### 1.1 Two catalogues: observed tests and authored test cases

- **What it does.** TestLookup keeps (a) **observed tests**: every test your runs reported, de-duplicated across runs by a fingerprint, created by ingestion and never by hand; and (b) **authored test cases**: cases a person (or an AI draft) writes, versions, reviews and plans. An observed test can be promoted into an authored case.
- **Where.** Observed tests: sidebar **Suites** (`/suites`, page title "Test Suites"), a suite page `/suites/<id>`, an observed test page `/canonical-test-cases/<id>`. Authored cases: sidebar **Test cases** (`/test-management`, page title "Test Case Management"), tabs **Cases**, **Suites**, **Plans**, **Approvals**, and under **More**: **Strategy**, **Duplicates**, **Audit log**, **Knowledge**.
- **Who.** Every project member reads. Writes to authored cases need `TESTER` or higher; creating a suite, moving tests, promoting an observed test need `QA_ENGINEER`; make-default / delete suite need `QA_LEAD`. The Test cases page is read-only in **All Projects**.
- **Limits.** Renaming a test changes its fingerprint, so its history stays with the old identity. Nothing in the observed catalogue is hard-deleted.
- **Evidence.** `frontend/src/App.tsx:168-169,197`; `backend/app/routers/suites.py:193-698`; `backend/app/routers/test_management.py:17`; `backend/app/models/postgres.py:3257-3259` (`ManagedTestCase`: "Manually authored or AI-generated test case with full lifecycle management"); `frontend/src/content/guide/test-management.md:1-55` (doc).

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
- **Limits.** Editing never changes the status. Deprecated and archived cases cannot be edited until reinstated.
- **Evidence.** `backend/app/models/postgres.py:111-122` (states); `backend/app/services/test_case_lifecycle_service.py:52-65` (actions), `:69-115` (table), `:118-126` (review-off moves), `:130-135` (edited-after-approval), `:137-138` (`REVIEWER_ROLES`, `LEAD_ROLES`), `:1-22` (lower-of-two rule); `backend/app/models/postgres.py:389-391` (`require_case_review` default false); `backend/migrations/versions/0144_test_case_lifecycle_governance.py:300-310`; `backend/app/routers/test_management_cases.py:397,455,470,500,514,561`; `user-guide/test-management.md:5-40` (doc).

### 1.3 Versions, history, restore, comments and mentions

- **What it does.** Every save bumps the version and stores a snapshot. **History** compares versions and **Restore this version** writes an older version's content as a new version (status and owner are not restored). Comments support `@username` mentions that notify the mentioned project member in the app only (bell), never by e-mail, Slack or Teams.
- **Where.** A case's tabs: **Details**, **Timeline**, **Lifecycle**, **History**, **Reviews**, **Comments**, **AI Review**.
- **Who.** `TESTER` or higher for edit / restore / comment.
- **Limits.** Optimistic locking: a save with a stale `expected_version` answers 409 and nothing is overwritten. At most 10 mentions per comment (doc).
- **Evidence.** `backend/app/routers/test_management_cases.py:455,485,587,598`; `backend/app/routers/test_management_editing.py:72` (`/cases/{case_id}/restore`); `backend/app/routers/test_management_library.py:83` (timeline); `user-guide/test-management.md:23-38` (doc).

### 1.4 Bulk edit

- **What it does.** One action applied to up to 200 selected cases of one project, each case in its own savepoint with its own version and audit row; the answer reports per case `changed`, `unchanged`, `skipped` or `not_found`.
- **Exact action names.** `transition`, `set_owner`, `set_priority`, `add_tags`, `remove_tags`, `move_to_suite`.
- **Where.** Tick cases on **Test cases -> Cases**; the bulk bar offers **Change status**, **Owner**, **Priority**, **Add tags**, **Remove tags**, **Move to suite**, **Apply**. Shortcut Ctrl+E / Cmd+E (doc).
- **Who.** `TESTER` or higher; retire moves (`deprecate`, `archive`, `reinstate`) need `QA_LEAD`.
- **Evidence.** `backend/app/services/test_case_editing_service.py:70-75,83-87`; `backend/app/routers/test_management_editing.py:41`.

### 1.5 Import and export of test cases

- **What it does.** Import reads a CSV (UTF-8; comma, semicolon or tab) or the first sheet of an `.xlsx`, previews every row first (dry run is the default), then creates the valid rows as Drafts at version 1. Export downloads the filtered list as Excel. An exported file can be imported again.
- **Where.** **Import** and **Export** buttons on **Test cases -> Cases**; API `POST /api/v1/test-management/cases/import?project_id=&dry_run=` and `GET /api/v1/test-management/cases/export/excel`. Read-only from the CLI (`testlookup cases list|get|history|export`) and MCP (`list_managed_test_cases`, `get_managed_test_case`) (doc).
- **Who.** Import: `TESTER` or higher, one project selected.
- **Limits (exact).** Imported at once: 5 MB file, 2,000 rows, a workbook that expands past 50 MB is refused. A larger file is imported in the background, up to 50 MB and 50,000 rows. The `Status` column is never applied (every imported case is a Draft). Duplicates (same title, objective, steps, expected result) are skipped. Formula-like cells are stored as text. Test plans export to **Word** and **PDF**; strategies export to Word and PDF. There is no import of plans, no import from other test-management tools' native formats, and no requirement export.
- **Evidence.** `backend/app/core/test_library_vocab.py:147-150`; `backend/app/routers/test_management_library.py:103`; `backend/app/routers/test_management_exports.py:84,328,423,542,654`; `backend/app/services/test_case_import_service.py:33-35,65,127,193-209`.

### 1.6 Filters and saved views

- **What it does.** The case list filters by Status, Type, Priority (several values each), Suite and Owner (one each), automation state and (with traceability on) requirement key; filters live in the URL. Built-in views: **My drafts**, **My P0/P1**, **Unautomated**, **AI drafts**. **Save view** stores a named filter set for you or shared with the project.
- **Evidence.** `backend/app/routers/test_management_cases.py:230`; `frontend/src/content/guide/test-management.md:80-94` (doc); `backend/app/routers/saved_views.py` (router exists).

### 1.7 Test library health and Insights

- **What it does.** A server-computed score (0-100) over a project's whole authored catalogue (deprecated and archived cases excluded), shown as a banner (**HEALTHY**, **NEEDS ATTENTION**, **AT RISK**) and explained on **Insights**.
- **Exact weights.** `automation` 0.35, `stale_drafts` 0.20, `review_freshness` 0.20, `retired_in_open_plans` 0.25. Tags: >= 85 healthy, >= 70 needs attention, else at risk. Review freshness uses a 14-day scale. Automation target default **60 %** per project (`projects.automation_target_pct`), changed with **Change target** (`QA_LEAD`).
- **Insights cards.** **Library health**, **Review queue · N**, **Strategy gaps** (Deprecated cases in active plans; Aging reviews over SLA; Automation below target; Stale drafts >= 30d; Flaky and active; No owner), **Recent activity**, **Automation coverage**, and (with the traceability flag) **Requirement coverage**.
- **Where.** **Test cases -> Cases** banner and **Insights**; API `GET /api/v1/test-management/health?project_id=` (a project is required), `GET /api/v1/test-management/cases/evidence-gaps`.
- **Who.** Every project member reads.
- **Limits.** Per project only (no cross-project score). A project with no authored case is "not measured", never 0.
- **Evidence.** `backend/app/core/test_library_vocab.py:107-124`; `backend/app/services/test_library_health_service.py:107,164`; `backend/app/routers/test_management_library.py:64`; `backend/app/routers/test_management_cases.py:410`.

### 1.8 Requirement keys and traceability ("lite")

- **What it does.** A person types requirement keys (for example `REQ-PAY-07`) on an authored case, with a link type. The project then shows which known requirement keys are verified by at least one live case and which are gaps ("Requirements verified 12 of 15").
- **Exact link types.** `verifies`, `partially_verifies`, `related` (UI labels: verifies, partly verifies, related). Gap reasons: `no_link`, `related_only`, `partly_verified`.
- **Where.** A case's **Details -> Requirements** (**Add requirement**, **Remove**); **Insights -> Requirement coverage**; API `GET/POST /api/v1/test-management/cases/{id}/requirements`, `DELETE …/requirements/{requirement_link_id}`, `GET /api/v1/test-management/traceability/gaps?project_id=`.
- **Who.** `TESTER` or higher to add or remove.
- **Flag.** `test_case_requirement_traceability`: **on for a new install, off for an upgraded install** (migration 0229). Off: the routes answer 404 and the page shows nothing of it.
- **Limits / not there.** Keys are free text; a key is 1-200 characters (doc). There is **no requirements table or requirement object** in the schema, **no traceability matrix, no export, no Jira look-up, no automatic back-fill**. "Known" keys come only from typed links, AI generation batches and requirement ids extracted from knowledge sources (doc).
- **Evidence.** `backend/app/core/test_library_vocab.py:305`; `backend/app/services/requirement_traceability_service.py:124-125,187-188,254`; `backend/app/routers/test_management_library.py:130-179`; `backend/migrations/versions/0229_test_case_requirement_links.py:66-84`; no `Requirement` model in `backend/app/models/postgres.py` (grep for `class Requirement` / `uat_cycle` returns nothing).

### 1.9 Test plans and recording manual results

- **What it does.** A plan is a named set of authored cases for a release or initiative. A tester records a result on each plan item; the plan keeps counts (total, executed, passed, failed, blocked). The item records which case version the latest execution ran against.
- **Exact values.** Plan status: `draft`, `active`, `in_progress`, `completed`, `archived`. Item result: `passed`, `failed`, `blocked`, `skipped` (default `not_run`).
- **Where.** **Test cases -> Plans**: **New Plan**, **AI Create Plan**, **Link Suite**, export to Word / PDF. API `PATCH /api/v1/test-management/plans/{plan_id}/items/{item_id}/execute`.
- **Who.** Create / edit plans and record results: `TESTER` or higher. **AI Create Plan**: `QA_ENGINEER`; it picks `approved` and `active` cases only and needs a reachable model.
- **Limits / not there.** *This paragraph describes plans with the `test_plan_runs` flag off, which is how an upgraded install starts. With the flag on (a new install), a plan has runs, and each step of a case gets a result and a note.* This is the only manual-execution feature. There is **no separate test cycle / test run entity for manual execution**, no step-by-step execution screen with per-step results, no attachment of evidence to a manual result, and no scheduling of manual runs. A plan item holds one current result (earlier results are kept only in the audit trail / timeline). There are **no UAT cycles** as a feature (the names appear only in the permission vocabulary, section 4.3).
- **Evidence.** `backend/app/models/postgres.py:3613-3653` (`TestPlan`, status comment at `:3628`), `:3656-3680` (`TestPlanItem`, `execution_status` default `not_run`); `backend/app/models/schemas.py:4999-5000`; `backend/app/routers/test_management_plans.py:94-299` (execute at `:214-232`, AI create at `:237-241`); `frontend/src/pages/TestManagementPage.tsx:2892`.

### 1.10 AI-generated drafts, AI review, strategy (test-management side only)

- **What it does.** **AI Generate** drafts test cases from a typed description, or from registered documents (RAG). Drafts are saved as `draft` with `ai_generated` set and appear in the **AI drafts** view; a person accepts or rejects them and they follow the normal lifecycle. **AI Review** writes an advisory review record that never counts as a human review. **Generate Strategy** drafts a test strategy document.
- **Where.** **Test cases -> Cases -> AI Generate**; **Knowledge** tab (**Preview Evidence**, **Generate Test Cases**, **Accept draft**, **Reject draft**); **Strategy -> Generate Strategy**. API `POST /api/v1/test-management/cases/ai-generate` (+ `/async`), `/cases/{id}/ai-review`, `/cases/ai-coverage`, `/cases/rag-retrieve`, `/cases/rag-generate`, `/strategies/ai-generate`.
- **Who.** From a description and AI review: `TESTER`. From documents (RAG), AI coverage analysis, strategy generation, AI Create Plan: `QA_ENGINEER`.
- **Flags and limits.** Document-grounded generation needs flag `knowledge_rag` (seeded from `KNOWLEDGE_RAG_ENABLED`, which defaults to false) and a reachable model. A per-user cap applies: `AI_GENERATIONS_PER_USER_PER_HOUR` default 60. Accepting a generated draft leaves it in Draft; it is not auto-activated.
- **Evidence.** `backend/app/routers/test_management_ai.py:38-98`; `backend/app/routers/rag_generation.py:55-59,107-111`; `backend/app/routers/test_management_strategies.py:71-93`; `backend/app/core/config.py:664` (`AI_GENERATIONS_PER_USER_PER_HOUR`); `backend/app/services/feature_flags.py:45-46`.

### 1.11 Duplicate detection (authored cases)

- **What it does.** Flags likely duplicate authored cases for a person to merge or dismiss.
- **Exact bands.** `exact` (equal non-empty fingerprint, score 1.0), `strong` (score >= 0.90 plus a title-similarity floor), `possible` (score >= 0.78).
- **Where.** **Test cases -> More -> Duplicates** (one project). **Who:** merge / dismiss need `QA_ENGINEER`.
- **Evidence.** `backend/app/services/duplicate_detection_service.py:19-25,100-102`; `backend/app/routers/duplicates.py:201,233,269`.

### 1.12 Suites: create, edit, owners, default suite

- **What it does.** Suites group observed tests. A suite can be created before any run reports it (shown as **Empty**), renamed, tagged, made the project default, deleted once empty, and given an owner.
- **Who.** **New suite**, **Edit**, **Move** tests (up to 200 at once): `QA_ENGINEER`. Make default, delete, set suite owner: `QA_LEAD`.
- **Limits.** A rename does not rewrite past runs; a run that still reports the old name creates that suite again.
- **Evidence.** `backend/app/routers/suites.py:193-651`; `backend/app/routers/test_management_suite_reviews.py:63,131-134` (suite owner `PUT` needs `QA_LEAD`).

### 1.13 Ownership rules and CODEOWNERS import

- **What it does.** Pattern rules map tests to a service and team. A rule matches by one of five kinds with a glob pattern and a priority (higher first). A CODEOWNERS file can be pasted or fetched from the project's GitHub integration to create path rules.
- **Exact match types (stored).** `suite_name`, `component`, `package`, `path`, `label` (UI labels: Suite Name, Component / Class, Package, Full Path, Feature / Epic Label).
- **Where.** `/ownership` (**Ownership**); API `/api/v1/projects/{project_id}/ownership/rules`, `/rules/bulk-import`, `/rules/export`, `/codeowners/import`, `/codeowners/coverage`, `/source-roots`, `/team-channels`.
- **Who.** `QA_LEAD` for rule writes, CODEOWNERS import, source roots and team channels; `rules/bulk-import` needs `ADMIN`.
- **Evidence.** `backend/app/models/postgres.py:5548-5567`; `backend/app/routers/ownership.py:42-544` (roles at `:69,104,140,169,233,355,459,521`); `frontend/src/App.tsx:264`.

### 1.14 Auto-assignment of failures and the default QA lead

- **What it does.** When a run is finalised, every failed or broken result that has no assignee gets one, so it lands in someone's Inbox. It never overwrites an existing assignee.
- **The chain (first match wins, from code).** explicit suite owner -> owner from a path / CODEOWNERS rule (only a project member) -> one of the project's QA leads, spread by a stable hash (the default QA lead is in this pool) -> the project's manager (legacy field) -> one of the administrators, spread by a stable hash -> unassigned.
- **Default QA lead.** Each project gets a synthetic account `qalead-<project slug>` with role `QA_LEAD` and an unguessable password, created with the project, so the chain always has a destination.
- **Manual reassign.** **Reassign** in the Inbox needs `QA_LEAD` or `ADMIN` on the failure's project; the target must be the suite owner or a `QA_ENGINEER` member of the project. Recorded as `failure.reassigned`.
- **Who.** Choosing a different default QA lead: `QA_LEAD` (project update). Resetting the synthetic account's password: **`ADMIN` only**.
- **Evidence.** `backend/app/services/failed_test_assignment_service.py:330-382`; `backend/app/services/default_qa_lead_service.py:7-9,61-80,87-167`; `backend/app/routers/my_failures.py:528-545`; `backend/app/routers/projects.py:550-565` (reset password guard `require_role(UserRole.ADMIN)` at `:561`).

### 1.15 What is NOT there compared with a classic test management tool

Verified by reading the models and routers:

- No dedicated manual **test run / test cycle** object; manual results exist only as the latest result on a test-plan item (1.9).
- No timer-driven execution screen. Per-step manual results exist only in test plan runs (flag `test_plan_runs`). Evidence attachments on manual results were not rechecked.
- No requirement objects, no requirements matrix, no requirement import/export, no sync of requirements from Jira (1.8).
- No UAT cycle or acceptance sign-off feature (permission names exist, no routes use a feature for them; see 4.3).
- No shared/reusable step library, no folders tree for cases beyond suites, no custom-field designer (not found in `backend/app/models/postgres.py`).
- No import from other tools' native formats; CSV / `.xlsx` only (1.5).
- Job-role pages (release cockpit, delivery plan, feature readiness, developer inbox) are not built; `user-guide/roles-and-permissions.md:66-70` says so.

---

## 2. Defects

### 2.1 One-click Jira issue

- **What it does.** From a failing test, a quarantined test or an Ask AI suggestion, a form opens with a server-prefilled ticket (summary `[TestLookup] <test or cluster>`, failure text, occurrence history, branch/build, link back, and an AI root-cause block when one exists). The person picks the Jira project and issue type and confirms; nothing is filed without that click.
- **Where.** **Failures** (**Jira**), **Flaky tests** (**File Jira**), Ask AI; API under `/api/v1/projects/{project_id}/defects/jira/…` (metadata, preview, create).
- **Who.** `QA_ENGINEER` or higher with access to the project.
- **Needs.** Jira configured and enabled (`JIRA_ENABLED` default `false`; or the Jira card at `/settings/integrations`) and `AI_OFFLINE_MODE=false`. Jira Cloud REST v3 with e-mail + API token (doc).
- **Evidence.** `backend/app/routers/defect_jira.py:75-153`; `backend/app/services/defect_jira_service.py:143-168`; `backend/app/core/config.py:698-707`.

### 2.2 De-duplication and recurrence

- **What it does.** If an open defect with the same failure signature is already linked to a Jira issue, no second issue is filed: the recurrence count goes up and the existing issue gets a comment "TestLookup: this failure recurred in build X (recurrence #N)".
- **Evidence.** `backend/app/services/defect_jira_service.py:744-758,974-986,1159-1162`.

### 2.3 Status sync from Jira, and the "still failing" flag

- **What it does.** A scheduled task mirrors the Jira status onto linked, still-open defects every 15 minutes (at minutes 5, 20, 35, 50), about 50 issues per cycle. If Jira says the issue is done but the same signature failed within the last 7 days, the defect is flagged as closed in Jira but still failing.
- **Also.** An optional inbound Jira webhook (`POST /api/v1/feedback/jira-webhook`, needs `JIRA_WEBHOOK_SECRET`; refused with 403 while unset) marks a defect resolved or invalid when Jira resolves the issue. On the **Defects** page, a status change on a linked defect is written back to Jira when Jira is reachable (doc).
- **Evidence.** `backend/app/worker/celery_app.py:243-250`; `backend/app/services/defect_jira_service.py:89,1781-1795,1895`; `backend/app/core/config.py:703-707`.

### 2.4 Promote a failure cluster to a defect, with approval

- **What it does.** On a run's analysis, **File defect** / **Promote to Defect** turns a failure cluster into a defect. Severity is pre-filled from the composite risk score: `CRITICAL` >= 70, `HIGH` >= 50, `MEDIUM` >= 30, else `LOW`. A promotion that names a Jira project key, is CRITICAL/HIGH, or is below the AI confidence threshold waits for a QA lead in **Inbox -> Approvals** (`/my-failures?tab=approvals&source=defects`). Approving files the Jira ticket if one was requested and Jira is reachable.
- **Who.** Promote: `QA_ENGINEER`. Approve / reject: `QA_LEAD`.
- **Evidence.** `backend/app/services/defect_promotion_service.py:466,500-504`; `user-guide/defects.md:69-82` (doc).

### 2.5 Automatic defect promotion (`defect_commander`)

- **What it does.** A deep-pipeline stage that can create defects from high-confidence clusters. Its defects always wait for QA-lead approval.
- **Flag.** `defect_commander`: **off on every install**; it additionally needs the agent enabled in Act mode under **Settings -> AI agents** (it starts disabled, in Shadow mode), Jira configured and offline mode off for any ticket.
- **Do not describe as on by default.**
- **Evidence.** `backend/app/agents/defect_commander.py` (file exists); `docs/operations/feature-flags.md:105` (doc); `user-guide/defects.md:129-131` (doc).

### 2.6 Webhook fallback when there is no Jira

- **What it does.** The create form offers **Webhook event** as the target. Instead of calling Jira, TestLookup emits the outbound webhook event `defect.create_requested` with the full prefilled ticket, so the team's own receiver can open a ticket in any tracker.
- **Needs.** An outbound webhook subscription to that event, flag `outbound_webhooks` on, offline mode off.
- **Evidence.** `backend/app/services/defect_jira_service.py:21-22,1130,1298-1311`; `backend/app/services/webhook_service.py:88`.

### 2.7 Defects page triage and Jira epics for recurring clusters

- **Defects page** (`/defects`): **Change status…** (Open, In progress, Resolved, Invalid), **Assign…**, **Link Jira issue…**; `QA_ENGINEER` or higher; works offline (a key is saved locally without a check). API `PATCH /api/v1/projects/{project_id}/defects/{defect_id}`. Evidence: `backend/app/routers/defect_jira.py:153`; `frontend/src/App.tsx:176`.
- **Jira epic for a systemic flake cluster**: opt-in per project (`projects.cluster_epic_suggestions`, off by default), a person's click only, cluster must have failed together in >= 3 runs. Evidence: `backend/app/services/cluster_epic_service.py` (exists); `user-guide/defects.md:84-98` (doc).
- **Not there.** Jira is the only issue tracker with a native connector. Jira Cloud only is documented (REST v3, basic auth). No native connector for GitHub Issues, Azure Boards, Linear or ServiceNow (use the webhook fallback).

---

## 3. Integrations

Common rule: with `AI_OFFLINE_MODE=true` (default) outbound integrations are refused whatever their own switches say. Values saved in the UI win over environment variables. Master switches `JIRA_ENABLED`, `SLACK_ENABLED`, `TEAMS_ENABLED`, `SMTP_ENABLED`, `SPLUNK_ENABLED`, `OCP_ENABLED` all default to `false` (`backend/app/core/config.py:698,716,722,728,734,738`).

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

Evidence for the table: `backend/app/core/config.py:568,590-602,698-745`; `backend/app/services/notification/slack_service.py`, `teams_service.py`, `email_service.py`, `egress.py` (exist); `backend/app/services/webhook_service.py:202-213`; `backend/app/services/github_checks_service.py:104-115`; `backend/app/services/gitlab_integration_service.py:133-144`; `backend/migrations/versions/0224_webhook_circuit_breaker.py:45-58`; `backend/migrations/versions/0234_github_app_auth.py:32-39`; `frontend/src/App.tsx:227-247`; `backend/app/models/postgres.py:500,516` (`jenkins_job`, `ci_provider` comment `github_actions|jenkins|gitlab_ci|azure_devops|circleci|other`); `user-guide/flaky-tests.md:84` (Jenkins recipe).

### 3.1 Outbound webhooks in detail

- **Exact event names (six).** `run.completed`, `defect.promoted`, `defect.create_requested`, `release.decided`, `flaky.quarantined`, `quota.exceeded`.
- **Headers.** `X-TestLookup-Event`, `X-TestLookup-Delivery`, and, when the subscription has a secret, `X-TestLookup-Signature` = lowercase hex HMAC-SHA256 of the raw body (no `sha256=` prefix). `User-Agent: TestLookup-Webhook/1.0` (doc).
- **Delivery.** Retries on 408, 425, 429, 5xx and network errors with backoff; `max_retries` 0-10, default 5; exhausted deliveries are marked `DLQ`; failed ones can be replayed. A circuit breaker pauses a subscription after `breaker_threshold` consecutive terminal failures (1-100, default 10). Targets must be public addresses unless listed in `OUTBOUND_WEBHOOK_PRIVATE_ALLOWED_HOSTS`.
- **Evidence.** `backend/app/services/webhook_service.py:19-28,81-110`; `backend/app/routers/webhooks_outbound.py:55,142-300`; `backend/app/services/webhook_breaker.py` (exists); `backend/app/core/config.py:603-614`; `docs/operations/integrations.md` "Outbound webhooks" (doc).

### 3.2 GitHub in detail

- **Check runs.** Every ingested run with a full 40-character commit SHA posts a check run with pass/fail counts and a link to the run. Up to **50** per-test annotations. If every failure is known-flaky or quarantined the conclusion is `neutral`, not `failure`.
- **PR comment.** One sticky comment per PR (newly failed, known flaky, fixed). Mode: `off`, `failures_only` (default) or `always`.
- **Auth.** A personal access token per project, **or a GitHub App installation** (`auth_kind` `pat` / `app`; App settings at `/api/v1/github/app`, `GITHUB_APP_API_BASE_URL` default `https://api.github.com`). GitHub Enterprise via the API base URL.
- **Also.** The same integration supplies the commit list on a run's **Changes** tab and the CODEOWNERS fetch.
- **Evidence.** `backend/app/services/github_checks_service.py:36,162-163,371,709,794-814`; `backend/app/services/github_pr_comment_service.py:564`; `backend/app/services/github_auth.py:1-22`; `backend/app/routers/github_app.py:42-43,130,171`; `backend/app/core/config.py:1045`; `CHANGELOG.md:544`.

### 3.3 GitLab in detail

- MR note (sticky, modes `off` / `failures_only` default / `always`) and pipeline commit status (`success` / `failed`); base URL defaults to `https://gitlab.com`; PAT with `api` scope; self-managed supported. CI template `user-guide/reference/testlookup-gitlab-ci.yml`.
- **Evidence.** `backend/app/services/gitlab_integration_service.py:27,133-144,338-390`; `backend/app/routers/gitlab_integration.py` (exists); `user-guide/administration.md:313-320` (doc).

### 3.4 Other connectors in this domain

- **Splunk** and **OpenShift / Kubernetes events** (evidence for AI analysis), **Prometheus** (metrics for deep investigation), **Confluence / Jira / URL / document** knowledge connectors, **HashiCorp Vault** as a secret reference provider (`vault:<path>#<key>`, administrator settings pages only). All off or unconfigured by default; Splunk and OpenShift calls are refused in offline mode.
- **Integration health** (`/settings/integration-health`): probes every 15 minutes; Jira, Splunk, GitHub, OpenShift, Slack, Teams, SMTP, Ollama, ChromaDB (+ Prometheus and per-project GitHub/GitLab rows).
- **Digests** (`/settings/digests`): Daily (07:00 UTC), Weekly, Per Run, Per Release, Per Suite, Weekly Retro (flag `weekly_retro_digest`, off by default) to email, Slack or Teams.
- **Evidence.** `backend/app/core/config.py:709-726,892-900`; `backend/app/services/connectors/` (`confluence_connector.py`, `jira_connector.py`, `url_connector.py`, `document_connector.py`); `backend/app/services/secret_providers/vault.py`; `backend/app/worker/celery_app.py:239-242`; `backend/app/routers/digests.py:24`; `CHANGELOG.md:430`.

---

## 4. Roles and permissions

### 4.1 The role model: ten roles

- **Five ranks, lowest first (exact names).** `VIEWER`, `TESTER`, `QA_ENGINEER`, `QA_LEAD`, `ADMIN`. Each rank includes everything below it.
- **Four job roles.** `RELEASE_MANAGER`, `PROJECT_MANAGER`, `PRODUCT_MANAGER`, `DEVELOPER`. A job role is not a rank: wherever a page or action asks for a rank, a job role counts as `VIEWER`; it adds a fixed set of named permissions. A person can hold job roles as **extra roles** on top of their rank (instance-wide and per project).
- **One AI agent role.** `AGENT`: a registered AI agent with a human sponsor; never given to a person; base permissions are read-only (`project.read`, `requirement.read`).
- **Evidence.** `backend/app/models/postgres.py:94-108`; `backend/app/core/permissions.py:42-69` (ladder, job roles, base rank), `:269-292` (explicit permission sets).

### 4.2 Instance role vs project role: "the lower of the two decides"

- **What it does.** A person has a role on the instance and a role in each project they belong to. Membership decides which projects they see. For a change in a project, both the instance roles and the project roles must allow it (the permission sets intersect). An instance `ADMIN` is not lowered. Reads follow the project role.
- **Example to quote.** A QA lead on the instance who is a viewer in one project only reads there; a viewer made QA lead in one project still cannot change anything there.
- **Projects and membership.** Create a project: `QA_LEAD`. Edit: `QA_LEAD`. Archive (soft delete, revokes the project's credentials): `QA_LEAD`; restore: `ADMIN`. Add / change a member: `QA_LEAD` within what they may grant; remove a member: `ADMIN`. Only administrators give the three manager roles. A new member's default project role is `QA_ENGINEER`.
- **Check your own access.** `GET /api/v1/me/permissions?project_id=<project>`.
- **Evidence.** `backend/app/core/permissions.py:22-25`; `backend/app/core/deps.py:644,674,719-736,1651-1718`; `backend/app/models/postgres.py:4691-4707`; `backend/app/routers/projects.py:192-196,252-256,339-343,392-400`; `backend/app/routers/users.py:1057-1062,1120-1126,1190-1196`; `backend/app/routers/me_permissions.py` (exists).

### 4.3 Permissions

- **Count.** 46 named permissions (counted from `PERMISSION_SPECS`). Each has a minimum rank and an "agent ceiling" (`yes`, `propose`, `draft`, `no`, `never`).
- **Important caveat.** Most routes still ask for a rank. Per the user guide, today the only actions that admit a job role by permission are **Generate comparison report** on Run compare (`analysis.trigger`: release manager and developer) and the e-mail report sections per role. So someone whose only role is a job role otherwise sees what a viewer sees. The permission vocabulary includes names for features that are not built (for example `uat.manage`, `acceptance.signoff`, `requirement.write`, `risk.write`).
- **Evidence.** `backend/app/core/permissions.py:128-175,195-245` (46 entries), `:299-305` (conditional grants); `user-guide/roles-and-permissions.md:56-78` (doc).

### 4.4 AI agent identities

- **What it does.** An administrator registers an agent for a sponsor, in named projects, with chosen permissions and an expiry. The agent uses project-bound scoped keys; it never holds more than its sponsor and never a "never" permission (sign, decide, approve, administer, delete, create keys).
- **Where.** **Settings -> AI agents -> Agent identities** (`/settings/ai-agents?tab=identities`); API `/api/v1/agent-principals`.
- **Flag.** `agent_principals`, on for every install (migration 0267); turning it off makes every agent key answer 401.
- **MCP.** An agent's key works with the MCP server on stdio, and over the network when `TESTLOOKUP_MCP_API_KEY_AUTH=true` (doc: `user-guide/roles-and-permissions.md`, "AI agents").
- **Evidence.** `backend/app/core/agent_principals.py` (exists); `backend/app/routers/agent_principals.py` (exists); `backend/app/core/permissions.py:247-250,416-421`.

---

## 5. Security and administration

### 5.1 Single sign-on: SAML 2.0 and OpenID Connect

- **What it does.** Users sign in through an identity provider. Group-to-role mapping, a default role, just-in-time user creation, and an enforcement mode (`OPTIONAL` or `SSO_REQUIRED`, with an admin password fallback while `SSO_ADMIN_FALLBACK_ENABLED=true`).
- **Where.** **Settings -> SSO & identity** (`/settings/sso`), administrators; API `/api/v1/sso/…` (`/metadata`, `/login-url`, `/acs`, `/slo`, `/oidc/login`, `/oidc/callback`, `/exchange`, `/configs`).
- **Defaults.** `SSO_ENABLED=false` (both SAML and OIDC routes answer 404 until it is true). `SAML_ALLOW_IDP_INITIATED=false`. `SSO_MAX_PROVISIONED_ROLE=ADMIN`.
- **Limits.** SP-initiated sign-in; AuthnRequests are not signed; single logout is IdP-initiated only; no LDAP. OIDC uses state, nonce and PKCE S256 (code comment).
- **Evidence.** `backend/app/routers/sso.py:94,164-1030` (OIDC at `:357-378`, `SSO_ENABLED` check at `:360`); `backend/app/core/config.py:848-887`; `frontend/src/pages/settings/SSOSettingsPage.tsx:2-6,84-101`; `frontend/src/App.tsx:236`.

### 5.2 SCIM 2.0 provisioning

- **What it does.** The identity provider creates, updates and deactivates users, and pushes groups that an administrator maps to project grants. A setting decides whether a SCIM delete deactivates (default) or erases the person.
- **Where.** Base URL `/api/v1/scim/v2`; tokens under **Settings -> SSO -> SCIM Tokens** (shown once).
- **Default.** `SCIM_ENABLED=false`.
- **Evidence.** `backend/app/routers/scim.py:84-92,1131-1190`; `backend/app/core/config.py:849`; `backend/app/services/scim_delete_setting.py`, `scim_group_service.py` (exist).

### 5.3 MFA (TOTP) and account lockout

- **MFA.** Any user can enrol a TOTP authenticator (six digits, 30-second period) under their profile; 10 single-use recovery codes are shown once. Workspace policy (**Settings -> MFA & lockout**, `/settings/mfa-policy`, administrators) can require MFA for a rank and above or everyone, plus named job roles. **Requirement is off by default.** SSO sign-ins are exempt; API keys are never challenged. Lost-device recovery is a deployment-level script (`mfa_breakglass.py`, gated by `MFA_BREAKGLASS_ENABLED=false`), not an admin button.
- **Lockout.** **On by default**: 10 consecutive failures lock the account for 15 minutes (threshold 3-100, configurable duration).
- **Evidence.** `backend/app/routers/mfa.py:64`; `backend/app/services/mfa_service.py:164,202,230,407-409,457-459`; `backend/app/core/config.py:831-845`; `frontend/src/App.tsx:251`.

### 5.4 Passwords, sessions, registration, invitations

- New passwords: 8 to 128 characters (`PASSWORD_MIN_LENGTH` can raise the minimum), not a common password, not one repeated character; no composition rule. New and rotated passwords are hashed with **Argon2id**; older bcrypt hashes are still read.
- Access token 30 minutes, refresh token 7 days (defaults).
- Self-registration off by default (`REGISTRATION_ENABLED=false`).
- **Invite User** creates an invitation link (e-mailed when SMTP is set, always copyable, resendable, revocable); the invitee accepts it at `/accept-invite`. **Add User** creates an account with a temporary password shown once. Both are `ADMIN` only.
- **Evidence.** `backend/app/core/password_policy.py:1-19`; `backend/app/core/security.py:10-47`; `backend/app/core/config.py:785-786,815,1161`; `backend/app/routers/users.py:644-648,702-706,879-902`; `backend/app/routers/auth.py:161-187`; `frontend/src/App.tsx:45,358-359`; `CHANGELOG.md:628`.

### 5.5 API keys

- **What it does.** Keys for CI and scripts, sent in the `X-API-Key` header, shown once. A key is user-scoped or bound to one project, may carry scopes and an expiry.
- **Exact scopes (five).** `project:read`, `stream:write`, `project:write`, `project:admin`, `ai`.
- **Where.** **My API keys** (`/settings/my-api-keys`), **Streaming API keys** (`/settings/api-keys`, project-bound); API `/api/v1/keys`.
- **Who.** `QA_ENGINEER` or higher creates their own keys.
- **Operator options (defaults).** `API_KEY_MAX_LIFETIME_DAYS=0` (no cap), `API_KEY_REQUIRE_SCOPES=false`, `API_KEY_AI_SCOPE_REQUIRED=false`.
- **Evidence.** `backend/app/routers/api_keys.py:32,66-71,335-380`; `backend/app/core/deps.py:151-190,224-230`; `backend/app/core/config.py:1136-1145`; `backend/app/models/postgres.py:4710-4716`; `frontend/src/App.tsx:209,248`.

### 5.6 Audit log, activity log, sealed audit checkpoints

- **Audit dashboard** (`/settings/audit`): gate overrides, quarantine decisions, settings and identity changes, report exports; filter by category and 7/14/30/90 days. Read: `QA_LEAD`; **Export CSV**: `ADMIN`.
- **Activity log** (`/activity`): per-project event ledger with before/after diffs, optional live tail.
- **Test-management audit log**: **Test cases -> More -> Audit log** (`GET /api/v1/test-management/audit`).
- **Sealed checkpoints (optional).** With `AUDIT_SEAL_ENABLED=true` (default `false`) the hourly maintenance task writes signed, chained checkpoints over audit rows so a change made directly in the database shows on verification. `AUDIT_STREAM_URL` (default empty) can copy audit rows out.
- **Limit.** Audit tables are append-only in the application, not enforced by the database; no SIEM forwarder beyond the optional stream; no alerting on audit events.
- **Evidence.** `backend/app/routers/audit_dashboard.py:20,31-102`; `backend/app/routers/activity.py` (exists); `backend/app/routers/test_management_audit.py:19`; `backend/app/services/audit_seal.py:1-25`; `backend/app/worker/tasks.py:8086-8098`; `backend/app/core/config.py:1222-1232`; `frontend/src/App.tsx:239`.

### 5.7 Retention and purge

- **What it does.** Per-project retention with four clocks. **Off by default**: nothing is purged until a policy is enabled.
- **Exact defaults (days) and bounds.** Raw events 90 (7-3650); Runs 365 (30-3650); Artifacts 180 (7-3650); Audit 2555 (365-3650).
- **Also.** Keep-last floor: the newest `keep_last_runs` runs are kept (default 10, 0-1000). Purge window default 02:00 UTC, checked hourly. Pause 1-90 days (default 7). **Retention holds** on a project, release, run or compliance pack stop every purge and deletion until an administrator releases them. **Export before delete**: tiers `summary`, `evidence`, `full`; targets `collect`, `retain`; 512 MiB cap; 72-hour collection window. Preview before purge.
- **Where.** **Settings -> Retention & purge** (`/settings/retention`); API `/api/v1/projects/{id}/retention-policy` (+ `/preview`, `/purge`), `/retention-holds`, `/api/v1/settings/retention-defaults`.
- **Who.** Policy changes and purge: `ADMIN`. Place a hold: `QA_LEAD`; release a hold: `ADMIN`.
- **Evidence.** `backend/app/services/retention_service.py:173-200`; `backend/app/services/retention_vocab.py:19-20,39,59-64,105-106`; `backend/app/routers/retention.py:79,130-947` (hold place `:880` `QA_LEAD`, release `:947` `ADMIN`); `backend/app/worker/celery_app.py:171`; `frontend/src/App.tsx:250`.

### 5.8 Backup, restore, upgrade

- **Compose.** `make backup` writes one `backups/testlookup-backup-<UTC>.tar.gz` with a PostgreSQL dump, a MongoDB dump, the object-store volume and a manifest; `QUIESCE=1` and `BACKUP_DIR=` options. `make restore FILE=…` (refuses a migration-head mismatch unless `FORCE=1`). `make preflight TAG=…`, `make upgrade TAG=…`. No automatic rollback; nothing schedules backups.
- **Not in the backup, by design.** Valkey/Redis and ChromaDB. The search index is rebuilt from PostgreSQL after a restore; knowledge chunks and agent memory exist only in ChromaDB.
- **Kubernetes.** Optional backup component: a daily CronJob `testlookup-backup` (02:17) to a PVC plus a restore Job; enabled in the K3s and OpenShift + Artifactory overlays, opt-in elsewhere (doc).
- **Evidence.** `Makefile:124-136`; `scripts/ops/backup.sh`, `restore.sh`, `preflight.sh`, `upgrade.sh`; `k8s/components/backup/README.md:14,61-62`; `user-guide/administration.md:533-585` (doc).

### 5.9 Project data: export, import, reset

- **Export** a project (settings and catalogue; optionally run history, members, reviews) as a signed ZIP offered for 72 hours: `QA_LEAD` or `ADMIN` with the project. **Import** always creates a NEW project (never a merge): `ADMIN`. **Reset** (delete runs, or wipe project data): `ADMIN`, typed project name. CLI `testlookup projects export|import`.
- **Limits.** 2 GB per archive, 2,000 runs with history; an export is not a backup (raw uploads, defects and instance settings are not included); no secret is exported (doc).
- **Evidence.** `backend/app/routers/project_data.py:119,201-630` (export `QA_LEAD` at `:201-316`, import/reset `ADMIN` at `:426-630`); `frontend/src/App.tsx:249`; `user-guide/administration.md:329-336` (doc).

### 5.10 Personal data: export, erasure, erasure requests

- **What it does.** Every signed-in person can download a signed archive of their own data (**Profile -> Your data -> Download my data**), available 72 hours. An administrator can export or erase any person (**Users -> Personal data**): the account is disabled at once, then pseudonymised (`erased-<8 hex>`, "Erased user"); audit records are kept. A person can ask for erasure from their profile; an administrator decides. API keys cannot export or erase.
- **Evidence.** `backend/app/routers/subject_rights.py:129-211`; `backend/app/routers/subject_erasure.py:79-96`; `backend/app/routers/subject_erasure_requests.py:58-115`; `user-guide/compliance.md:146-186` (doc).

### 5.11 Feature-flag page

- **What it does.** Lists every flag row with a global switch, rollout percentage and optional project and role allow-lists. Changes are audited and cached for 30 seconds.
- **Where.** **Settings -> Feature flags** (`/settings/feature-flags`); API `/api/v1/feature-flags` (list, create, get, patch, delete) and `GET /api/v1/feature-flags/{key}/status` (any signed-in user).
- **Who.** `ADMIN` only.
- **Rules worth quoting.** `enabled_global` false = off whatever else is set; an allow-list only narrows a flag that is on; a flag with no row is off (except five keys with an environment fallback: `knowledge_rag`, `contract_validation`, `change_ownership`, `async_decision_report_supersession`, `aiq_gap_refinement`).
- **Flags in this domain and their defaults.** `test_case_lifecycle_v2` on; `test_case_rich_detail` on; `test_case_requirement_traceability` on for new installs only; `outbound_webhooks`, `github_checks`, `gitlab` on for new installs only; `knowledge_rag` off unless `KNOWLEDGE_RAG_ENABLED` was true at migration time; `weekly_retro_digest` off; `defect_commander` off; `agent_principals` on; `drop_folder_watcher` off.
- **Evidence.** `backend/app/services/feature_flags.py:1-23,45-56,144-190`; `backend/app/routers/feature_flags.py:35`; `frontend/src/App.tsx:243`; migrations `0144:300-310`, `0229:66-84`, `0224:45-58`, `0234:32-39`; `docs/operations/feature-flags.md:59-126` (doc for the rest).

### 5.12 What is stored where

| Store | Holds | Evidence |
|---|---|---|
| **PostgreSQL 16** | System of record: users, projects, runs, test results, authored cases and versions, defects, releases, policies, feature flags, audit rows, upload receipts | `docker-compose.yml:29-30`; `backend/app/models/postgres.py`; `backend/app/core/config.py:240` |
| **MongoDB 7** | Evidence and documents: raw results, execution logs, run summaries, AI run versions and payloads, decision evidence and reports, pipeline event log (default database `testlookup_logs`) | `docker-compose.yml:85-86`; `backend/app/core/config.py:243-246`; `user-guide/administration.md:434-435` (doc) |
| **Valkey 8 (Redis protocol)** | Celery broker and result backend, live-event streams, caches (feature flags 30 s, sessions revocation list, recent searches), rate limits and locks. Settings keep `REDIS_*` names | `docker-compose.yml:119-120`; `backend/app/core/config.py:278`; `backend/app/services/feature_flags.py:55-56` |
| **S3-compatible object store** (bundled: versitygw) | Report uploads, attachments, exports, compliance packs, knowledge documents. Settings keep `MINIO_*` names; default bucket `test-telemetry` | `docker-compose.yml:168-169`; `backend/app/core/config.py:253-257` |
| **ChromaDB** (optional, `local-llm` profile) | Vector index for semantic search, the semantic analysis cache, knowledge chunks and agent memory | `docker-compose.yml:259-262`; `backend/app/core/config.py:542-565` |
| **Ollama** (optional, `local-llm` profile) | Local models | `docker-compose.yml:228-231` |

- Secrets (integration tokens, TOTP seeds) are encrypted by the application with a key derived from `APP_SECRET_KEY`; other data at rest is **not** encrypted by the application (`user-guide/compliance.md:255`, doc).
- MongoDB is SSPL-1.0 and is not included in the offline bundle (`deploy/images.manifest.txt` marks `mongo:7` as `external`).

---

## 6. Deployment

### 6.1 Supported modes

| Mode | Command / files | Notes | Evidence |
|---|---|---|---|
| Compose demo / dev from a clone | `make quickstart` (= `make demo`), `make dev`, `make dev-llm`; `docker-compose.yml` | Builds from source; development mode with passwordless **Quick Login**; loads demo projects and uploads `samples/junit/*.xml` | `Makefile:50,64,437-461` |
| Compose dev-lite | `make dev-lite`; `docker-compose.dev-lite.yml` | Smaller stack; has no beat scheduler and no MCP service | `Makefile:83`; `docker-compose.dev-lite.yml` (services) |
| Compose, published images, no clone | `install.sh` + `docker-compose.release.yml` | Production mode; admin password in `.env` as `INITIAL_ADMIN_PASSWORD`. Options `TL_DIR` (default `./testlookup`), `TL_PROFILE` (`demo`, `local-llm`), `TL_NO_UP=1`, `TL_REF`, `TL_INSTALLER_VERSION`, `TL_GCP_VM=1` | `install.sh:14,30-37,56`; `docker-compose.release.yml` |
| Compose air-gapped | `docker-compose.release.yml` + `docker-compose.airgap.yml` | Re-points every image at your registry | `docker-compose.airgap.yml` |
| Single VM (GCP) | `install.sh` with `TL_GCP_VM=1`; `docker-compose.gcp-vm.yml` | Needs a tagged release; images pinned by digest | `install.sh:33-36,465-472` |
| Public read-only demo | `docker-compose.release.yml` + `docker-compose.demo.yml` (Cloudflare tunnel) | For hosting a demo, not a team install | `docker-compose.demo.yml` (service `cloudflared`); `backend/app/core/config.py:824` (`DEMO_MODE=false`) |
| Cloud Run templates | `infra/cloudrun/*` | Templates only; you supply managed data services | `infra/cloudrun/` |
| Kubernetes generic | `k8s/base` + overlay; `scripts/deploy-k8s.sh --cloud=<aws|gcp|azure|self-hosted>`; `make k8s-deploy-dev|staging|prod` | You provide PostgreSQL, MongoDB, Valkey/Redis and S3 storage and the `testlookup-secrets` Secret | `scripts/deploy-k8s.sh:6-9`; `Makefile:317-329` |
| Single-node K3s | `k8s/overlays/k3s`, `k3ssetup/bootstrap-k3s.sh`, `k3ssetup/deploy-k3s.sh`; `make k8s-oneclick-k3s`, `make k8s-deploy-k3s` | In-cluster data stores; Traefik; `local-path` storage is node-local | `k8s/overlays/k3s/`; `Makefile:352-364` |
| OpenShift | `k8s/overlays/openshift` (`make k8s-deploy-openshift`) | Routes with edge TLS | `k8s/overlays/openshift/route.yaml`; `Makefile:335` |
| OpenShift + Artifactory (air-gapped) | `k8s/overlays/openshift-artifactory`, `openshiftsetup/` (`make k8s-deploy-openshift-artifactory`, `make k8s-mirror-images-openshift`) | In-cluster data stores, one registry | `Makefile:367-373` |
| Managed clouds | AWS EKS (`infra/aws/terraform` + `k8s/overlays/aws-eks`), Google GKE (`k8s/overlays/gcp-gke`), Azure AKS (`k8s/overlays/azure-aks`) | Terraform is provided for AWS only | `infra/aws/`; `k8s/overlays/` |
| Offline bundle | `make offline-bundle` (`make offline-bundle-plan`), `scripts/release/import-bundle.sh` | One tarball with images, manifests, Compose files, licence texts, checksums; MongoDB excluded; Ollama and ChromaDB only with `--with-llm` | `Makefile:303-306`; `user-guide/air-gapped-install.md:61-98` (doc) |
| Offline model pack | Model weights built on a connected host and side-loaded | Weights are not in the release artifacts; defaults `qwen2.5:7b-instruct` and `nomic-embed-text:v1.5` | `user-guide/offline-model-pack.md:1-30` (doc) |

**Kubernetes overlays present (13):** `aws-eks`, `azure-aks`, `dev`, `gcp-gke`, `k3s`, `k3s-telemetry`, `openshift`, `openshift-artifactory`, `openshift-telemetry`, `prod`, `prod-telemetry`, `self-hosted`, `staging` (`k8s/overlays/`). Components (4): `backup`, `colocated-data-stores`, `metrics-auth`, `telemetry-client` (`k8s/components/`). The base includes HPAs, PDBs, network policies and per-queue worker deployments (`k8s/base/hpa.yaml`, `pdb.yaml`, `networkpolicy.yaml`, `worker-deployments.yaml`).

**Compose files present (12):** `docker-compose.yml`, `.dev-lite.yml`, `.release.yml`, `.airgap.yml`, `.gcp-vm.yml`, `.demo.yml`, `.monitoring.yml`, `.monitoring-auth.yml`, `.telemetry.yml`, `.alerting.yml`, `.objectives.yml`, `.infrastructure-metrics.yml`.

- **TLS.** Compose has none built in (put a reverse proxy in front). Default ports: frontend 3000, backend 8000, MCP 8002, published on `127.0.0.1` unless `FRONTEND_PUBLISH_ADDR` / `BACKEND_PUBLISH_ADDR` are set (`docker-compose.yml:330,556,613`).
- **First admin.** `make create-admin` / `make create-admin-k8s`; a release install creates user `admin` from `INITIAL_ADMIN_PASSWORD`.
- **Start-up guard.** The backend refuses to start in `production` / `staging` with placeholder `APP_SECRET_KEY`, `JWT_SECRET_KEY` or `WEBHOOK_SECRET` (doc: `docs/operations/deployment.md` "Required secrets"). Compose defaults `APP_ENV` to `production` when no `.env` sets it (`docker-compose.yml:361-365`).

### 6.2 Images and release verification

- **Images.** `ghcr.io/test-intelligence/testlookup/{backend,frontend,mcp}` (`RELEASING.md:14`). One backend image runs the API, Celery workers, beat, seed job and bucket setup.
- **Architectures.** The CI build steps set no `platforms:` and no QEMU step, so the published images are built for the runner's architecture (linux/amd64). The README quotes a size only for linux/amd64 ("0.95 GB for linux/amd64"). **No arm64 / multi-arch image is evidenced.** (`.github/workflows/ci.yml:2447-2486`; `README.md:85`.)
- **Exact wording the repo supports.**
  - "CI signs every published image, and the release process signs the installer, digest manifest and offline bundle." (`README.md:296`)
  - The release install "pulls the published `ghcr.io/test-intelligence/testlookup` images by the digests of a signed release, and it checks the installer against that release before running it." (`README.md:75`)
  - "This needs release 0.1.1 or later. Release 0.1.0 was published without the signed installer" (`README.md:77`)
  - Mechanism: GitHub artifact attestations / signed build provenance (`actions/attest-build-provenance`), verified with `gh attestation verify … --repo test-intelligence/testlookup --signer-workflow test-intelligence/testlookup/.github/workflows/ci.yml --source-ref refs/heads/main`; the offline bundle is verified against `offline-bundle.yml`; a `.intoto.jsonl` SLSA provenance asset is attached to a release. (`README.md:298-312`; `.github/workflows/ci.yml:2307-2313,2537-2551`; `RELEASING.md:63-109`; `install.sh:223-230,271-272`.)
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
- **Evidence.** `user-guide/sizing.md:9-22` (doc); `backend/app/core/config.py:349,354,390,399,407,418`; `docker-compose.yml:56-57,108-109,150-151,388-389,444-445,74`.

### 6.4 Observability options

- Health endpoints: `/health/live`, `/health/ready`, `/health/version`, `/health/details`. Prometheus metrics at `/metrics` (`METRICS_ENABLED=true` by default; not routed through the bundled ingress). OpenTelemetry tracing setting `OTEL_ENABLED=true` by default (an endpoint must be configured for traces to go anywhere).
- Compose add-ons: `docker-compose.monitoring.yml` (Prometheus, Grafana, Jaeger), `docker-compose.telemetry.yml` (OpenTelemetry Collector, persistent Jaeger, Loki, Prometheus, Grafana), `docker-compose.alerting.yml` (Alertmanager), `docker-compose.monitoring-auth.yml`, `docker-compose.objectives.yml`, `docker-compose.infrastructure-metrics.yml`. Flower (Celery) is in the source-built stack only, bound to loopback.
- Kubernetes: `k8s/monitoring` (PodMonitors, PrometheusRule), `k8s/monitoring-authenticated`, `k8s/monitoring-objectives`, and the three `*-telemetry` overlays. Alert rules in `infra/monitoring/prometheus-rules/`.
- **Evidence.** `backend/app/routers/health.py` (exists); `backend/app/core/config.py:1119,1192`; compose service lists (section 6.1); `k8s/monitoring/`; `infra/monitoring/`.

### 6.5 License, telemetry, known limitations

- **License.** Apache License 2.0 (`LICENSE:1,180-184`; `README.md:371`). Bundled third-party services keep their own licences (MongoDB SSPL-1.0, Valkey BSD-3-Clause, versitygw Apache-2.0, busybox GPL-2.0; `user-guide/air-gapped-install.md:83-93`).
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
- **Other stated limits.** No SOC 2 / ISO certification; no application-level encryption of bulk data at rest; no in-cluster mTLS; MFA off by default; tenancy isolation is logical (one database) (`user-guide/compliance.md:249-264`).

---

## 7. Doc/code disagreements and things not to claim

### Doc vs code (code wins)

1. **Invitations.** `user-guide/administration.md:51` says "Invite User records an invitation, but there is not yet a page that accepts it". Code has the accept page and endpoints (`frontend/src/App.tsx:45,358`; `backend/app/routers/auth.py:161-187`; `CHANGELOG.md:628`). Invitations by link work.
2. **Who resets the default QA lead's password.** `user-guide/administration.md:49` says "QA leads can reset the default QA lead's password"; `user-guide/test-management.md` says only an administrator. Code: `ADMIN` only (`backend/app/routers/projects.py:550-561`).
3. **Who manages project members.** `user-guide/administration.md:49` says "Administrators add, change and remove members". Code: add and change need `QA_LEAD` (limited to roles they may grant); only remove needs `ADMIN` (`backend/app/routers/users.py:1062,1126,1196`). `user-guide/roles-and-permissions.md` matches the code.
4. **Outbound webhooks default.** `frontend/src/content/guide/integrations.md:88` says "Off by default (`outbound_webhooks` feature flag)". Migration 0224 turns it on for a new install (`backend/migrations/versions/0224_webhook_circuit_breaker.py:45-58`). Correct statement: on for a new install, off on an upgraded install; and inert anyway while `AI_OFFLINE_MODE=true`.
5. **Admin checklist wording.** `user-guide/administration.md:596` calls quarantine, webhooks, budgets and GitHub/GitLab "off-by-default workflows"; on a new install those flags are on (`docs/operations/feature-flags.md:71-78`).
6. **Password hashing.** `DATA_AND_PRIVACY.md:21` says "bcrypt password hash". Code hashes new and rotated passwords with Argon2id and only reads legacy bcrypt (`backend/app/core/security.py:10-47`).
7. **Password rule.** `user-guide/compliance.md:257` says length is the only password rule. Code also refuses common passwords and a single repeated character (`backend/app/core/password_policy.py:9-12`).
8. **Audit tamper evidence.** `user-guide/compliance.md:259` says no hash-chaining protects the audit tables. Code has optional signed, chained checkpoints (`AUDIT_SEAL_ENABLED`, default `false`; `backend/app/services/audit_seal.py:1-25`). Say "optional, off by default", not "none" and not "always".
9. **GitHub authentication.** `user-guide/administration.md:304` describes only a PAT. Code also supports a GitHub App installation (`backend/app/services/github_auth.py:1-22`; `CHANGELOG.md:544`).
10. **SSO heading and setting.** `user-guide/administration.md:54,60` title the section "(SAML)" and describe `SSO_ENABLED` as "Turns SAML sign-in on". `SSO_ENABLED` also gates OIDC (`backend/app/routers/sso.py:360`).
11. **Compose file count.** `docs/operations/deploy-compose.md:5` says "four Compose files you can start from and two overrides" and then lists seven; the repository has twelve `docker-compose*.yml` files.
12. **Ingestion shards on Compose.** `user-guide/sizing.md:22` says the ingestion path is sharded into 8 queues (`LIVE_INGEST_SHARD_COUNT=8`). True for the config default, the release Compose file and Kubernetes (`backend/app/core/config.py:418`; `docker-compose.release.yml:358`; `k8s/base/configmap.yaml:78`), but the source-built `docker-compose.yml` sets `LIVE_INGEST_SHARD_COUNT=0` and runs one ingestion worker (`docker-compose.yml:366-367,404`).
13. **Link type spelling.** The UI says "partly verifies"; the stored/API value is `partially_verifies` (`backend/app/core/test_library_vocab.py:305`). Use the API value in API examples.
14. **Make target help text.** `make demo` prints "Default login: use the dev-login endpoint or register via the API" (`Makefile:460`), while registration is off by default (`backend/app/core/config.py:815`); the README's "Quick Login -> Admin" is the accurate instruction for a clone.

### Things not to claim

- Do not claim a full manual test-execution module (scheduling, UAT cycles). Plan-item results exist (1.9), and with the `test_plan_runs` flag on, test plan runs with a result for each step.
- Do not claim a requirements matrix, requirement export, or Jira requirement sync. Traceability is typed keys only, and the flag is off on upgraded installs (1.8).
- Do not claim UAT cycles, acceptance sign-off, a risk register, a release cockpit, a delivery plan or a developer inbox as features; only permission names exist for them (4.3).
- Do not say job roles (release / project / product manager, developer) unlock their own pages today; they read as a viewer except for the two cases in 4.3.
- Do not claim a Jenkins plugin, or native connectors for trackers other than Jira. Jira is documented for Jira Cloud (REST v3) only.
- Do not say automatic defect creation is on; `defect_commander` is off on every install and its defects still need QA-lead approval (2.5).
- Do not say integrations work out of the box: `AI_OFFLINE_MODE=true` is the default and blocks Jira, Slack/Teams to outside hosts, outside SMTP relays, webhooks, GitHub and GitLab.
- Do not claim arm64 or multi-architecture images, and do not say "cosign-signed". Supported wording is in 6.2.
- Do not claim the no-clone installer works for 0.1.0; it needs 0.1.1 or later.
- Do not claim SOC 2 / ISO / HIPAA certification, encryption at rest by the application, mTLS between services, database-enforced audit immutability, scheduled backups on Compose, or automatic rollback on upgrade.
- Do not claim MFA is on by default (lockout is; MFA requirement is not), or that SSO / SCIM are on by default (`SSO_ENABLED=false`, `SCIM_ENABLED=false`).
- Do not claim LDAP sign-in, SP-initiated single logout, or signed SAML AuthnRequests.
- Do not claim retention is active by default; nothing is purged until an administrator enables a policy.
- Do not quote the Large sizing profile or disk-growth numbers as measured; the guide labels them estimates.
- Do not say the offline bundle contains MongoDB or model weights; both are separate steps.
- Do not say the MCP server accepts AI-agent (`AGENT`) keys; the guide says it does not yet.
- Do not say an AI review counts as a human review, or that AI drafts become Active automatically.

### Items read in docs but not re-verified line by line in code

Mention limits per comment (10), requirement key length (1-200), digest schedule times, webhook retry backoff timings, GitHub PR-comment baseline rules, Jira write-back category mapping, project export table counts (29 / 27), SCIM token binding rules, K8s backup retention count (14). Treat these as "per the guides" and re-check before quoting numbers in marketing copy.
