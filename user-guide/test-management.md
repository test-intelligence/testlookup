# Test catalog governance and ownership

The decisions a QA lead or administrator makes about the test catalogue: the authored test-case lifecycle and its flag, ownership rules, the automatic assignment of failures, and the default QA lead. Day-to-day use of **Suites** and **Test cases** (moving tests, promoting an observed test, reviewing a case, plans, strategy, duplicates) is in the in-app guide: **Test management** (`/docs/test-management`, source [test-management.md](../frontend/src/content/guide/test-management.md)).

## Authored test-case lifecycle

Authored cases follow one server-enforced state machine. The governed table (a project that requires review):

```text
draft → review_requested → under_review → approved → active
  ↑             ↕              │            │         │
  └── revise/rework ← rejected ─┘            └─────────┴→ needs_update → draft

draft | rejected | approved | active | needs_update → deprecated → archived
deprecated | archived → draft (reinstate)
```

**Require review before Active** is a per-project setting (`projects.require_case_review`; **Projects → Edit**, `QA_LEAD` or higher; the `PUT /api/v1/projects/{id}` field `require_case_review`, and its `project.updated` activity entry names it). It is **off** for every project by default, existing projects included, so an upgrade changes how existing projects behave until a QA lead turns it on:

- **Off**: the table above plus `activate` from `draft` and `needs_update`, and `revise` from `active`. A case moves straight between Draft and Active; `request_review` stays available and optional.
- **On**: the table above exactly. In addition, a `QA_LEAD` or `ADMIN` who wrote the case may approve it themselves with a reason (`approve` from `review_requested`, the claim folded into the same version, or from `under_review` when they hold the claim; the reason, or the review notes, is required). A `QA_ENGINEER` never approves their own case. The audit row's policy snapshot records `review_required` and `self_approval`.

The API reports the actions available to the signed-in user (`allowed_actions` on each case, and the subset that needs a reason for that user in `reason_required_actions`; each `…/allowed-transitions` item carries `requires_reason`), the project's setting (`review_required` on each case), and the **Details** toolbar and the **Lifecycle** tab show only those. The rules:

- Every write to a test case, its comments, its review or its AI notes needs `TESTER` or higher, checked by the server before any work: create, edit, comment, request review, the transition route, the legacy review action, AI generation and AI review. A `VIEWER` gets `403 Requires at least TESTER role` and reads everything. The legacy `DELETE` (deprecate) needs `QA_ENGINEER` at the route and the lifecycle's own rule below.
- **Comments and mentions.** Every comment (`POST /api/v1/test-management/cases/{id}/comments`) records a `test_case.commented` activity entry. A reply's `parent_id` must name a comment of the same case, else `404 Parent comment not found on this test case.` An `@username` in the text notifies that person **in the app only** (the bell; never by e-mail, Slack or Teams): an active member of the case's project, not a synthetic or service account and not the author, at most 10 per comment. Any other `@name` stays plain text. The answer lists who was notified (`mentions`: `user_id`, `username`, `display_name`; `[]` on every list read), the activity entry stores their user ids (`context.mentions`), and the bell entry links to the case (`/test-management?case=<id>`) and reads `IN APP`.
- Claiming a review and deciding it (approve, reject, request changes) need `QA_ENGINEER` or higher, and only the reviewer who claimed it can decide. An author cannot approve their own case, except a lead's self-approval above.
- **Deprecate**, **Reinstate** and **Archive** need `QA_LEAD` or higher and a recorded reason, as before; **Flag stale** needs a reason too. Decisions need review notes.
- **The role is the one you hold in the case's project.** Where your role on the instance and your role in the project differ, the lower of the two decides each rule above ([Roles and permissions](roles-and-permissions.md)): a QA lead on the instance who is a tester in a project cannot claim a review, withdraw another person's request, release another person's claim, retire a case or approve their own case there, and is not offered those actions. In a project where they are a lead, they can. An administrator of the instance is not lowered.
- **Editing never changes the status.** A save (`PATCH /api/v1/test-management/cases/{id}` with the `expected_version` the editor read, and only the changed fields) bumps the version and snapshots it in every state except deprecated and archived (`409`). A stale `expected_version` answers `409` with `{current_version, expected_version, message}`; the page re-reads the case and its history and shows the reader who changed what, and never retries by itself.
- With review on, an edit that changes `steps`, `expected_result` or `preconditions` of an `approved` or `active` case sets `edited_since_approval_version` (the case answers `edited_after_approval: true`) and adds `request_review` from `approved` and `active`. Approving the case, or moving it out of approved / active, clears the marker; metadata edits never set it; with review off it is never set.
- Masked parameter values (`masked: true`, or mode `masked` / `hidden`) read `null` in every `/cases` and `/history` answer. A `PATCH` that sends a masked row with `value: null` keeps the stored value; a typed value replaces it.
- Every save and transition creates an immutable version snapshot and an audit entry with the transition, reason, actor and effective policy. Versions written from this release on record their `source` (`person`, `ai` or `api`, from the credential that made the change; `null` = not recorded before the upgrade, except an AI-generated case's first version) and the owner (`assignee_id`); the history answers each version's `changed_by_name` and the plan executions recorded against it (`executions`).
- `POST /api/v1/test-management/cases/{id}/restore` `{ version, expected_version }` (`TESTER`) saves an older version's content and classification as a new version (`change_type: restored`); status, owner and fingerprint are never restored. Restoring the current version is `422`; identical content writes nothing; a stale `expected_version` is the same `409` as an edit. It records `test_case.restored` in the activity log.
- `POST /api/v1/test-management/cases/bulk` (`TESTER`; the body's `project_id` is checked first) applies one action (`transition`, `set_owner`, `set_priority`, `add_tags`, `remove_tags`, `move_to_suite`) to up to 200 case ids of that project, each in its own savepoint with its own version and audit row. It answers `200` with a result per id (`changed`, `unchanged`, `skipped` with a reason, `not_found`, the last also for another project's id) and records one `test_case.bulk_changed` activity entry when anything changed. A retire move (`deprecate`, `archive`, `reinstate`) below `QA_LEAD` refuses the whole request (`403`); a stale `expected_versions` entry skips that case, never overwrites it.
- New test plans pick Active cases: **AI Create Plan** takes `approved` and `active` cases, and **Link Suite** links those by default (the others only when asked, deprecated and archived never). A plan item records the case version its latest execution ran against (`executed_case_version`; `null` for executions recorded before the upgrade), and the plan's items answer the case's current `case_version`.
- Deprecated and archived cases leave the duplicate review queue and its `open_count` (read-time: reinstating brings a pair back), both evidence-gap lists, and the **Suites** tab's manual counts. Listings (a suite's cases) keep them.
- AI review is advisory evidence: it creates its own completed AI-review record and never counts as a human review. AI-generated cases arrive as `draft` with `ai_generated` set; the **AI drafts** view lists them.

The lifecycle is controlled by the **`test_case_lifecycle_v2`** feature flag, which is **on** by default. With it off for a project, the direct transition API is not exposed (it answers `404`, and so does a bulk `transition`), the **Lifecycle** tab and the status moves disappear, and the older request-review / review-action / **Delete** paths remain (Delete deprecates the case). Those older paths enforce the same row-locked policy with review required.

## Generating drafts from a description

In **Test Management → Cases → AI Generate → From a description**, describe the action and expected outcome. **Generate & Save** creates drafts directly. To check the model’s interpretation first, choose **Find requirements**. This step previews requirements without saving cases. Both actions require at least the Tester role. The two-step flow uses two requests from the hourly allowance.

Edit or remove requirements and check their source quotes. **Not found in your text** means the quote could not be verified against the redacted description. Resolve each question marked **Needs an answer**, or explicitly choose to continue without answering. Select **Generate test cases** and keep the form open to follow progress.

The results show your answers, any choice to skip answers, and draft links for each requirement. Check the **Must check** lines in the expected result. Review requirements with **No draft case** and drafts marked **Not linked to a requirement**. These draft links are separate from manually entered requirement keys and verified document coverage.

Testers can open the drafts. A QA engineer or higher can accept or reject the generation. Accepted cases remain in Draft until they go through the project’s lifecycle.

## Reviewing a generated draft

The knowledge-generation route scopes explicit source selections to the selected project and current source availability. A missing, archived or out-of-project selection returns a generic `404` before vector retrieval or a model request. A valid selection with no usable evidence returns `409` for generation. The browser shows the result beside the form. Grounded generation needs the `knowledge_rag` flag on for the project and a reachable model. When an administrator has paused generation for the project, a new request is refused with `503` ("Knowledge RAG feature is not enabled…"); a request the server had already accepted still saves its Drafts, and saved Drafts stay reviewable ([Pausing generation for a project](knowledge-base.md#pausing-generation-for-a-project)). An unreachable model or knowledge index is also `503`, and nothing is saved.

A RAG accept/reject records the generation disposition. Accept leaves the case in Draft. Reject moves the case to `rejected`. Follow **Open draft** to inspect **Saved citations** and the current case version, then use **Request review** and the project's existing lifecycle settings. When **Require review before Active** is enabled, the reviewer and approval must meet the project's current policy. Saved excerpts reflect the document at generation time. Check the current requirements before relying on them or requesting review.

## Library health and the automation target

`GET /api/v1/test-management/health?project_id=` (every member; a project is required: `422 Choose a project: library health is per project.`) computes the **Test cases** banner and the **Insights** cards on the server over the project's whole authored catalogue, deprecated and archived cases aside; it replaced a client-side sample of 200 cases, so **the numbers change for any project with more than 200 authored cases**, and "retired cases in open plans" now measures plans (it read 0 before). It writes nothing and reads about eight bounded statements. Each component (`automation` 35 %, `stale_drafts` 20 %, `review_freshness` 20 %, `retired_in_open_plans` 25 %) answers its value with its numerator and denominator; a project with no authored case is `measured: false` with no score (never 0). The answer also carries the review queue's first five (with its total), the strategy gaps, and the **Flaky and active** and **No owner** lists' first five with their totals; their full lists page through `GET /api/v1/test-management/cases/evidence-gaps?kind=flaky_active|no_owner`.

- **Flaky and active** uses the product's one flaky bar (`flaky_score.score >= 0.5`, confidence not `none` / `low`) on the case's automation identity: the promoted canonical's fingerprint, else the case's own, matched in the case's project only (fingerprints are not project-salted). No score row for the project, or no approved / active case with an identity, is reported as not measured with the reason.
- **No owner**: neither an assignee nor an author, or an owner whose account is deactivated.
- The automation target is `projects.automation_target_pct` (0-100, default 60; migration `0228`), written through the existing `PUT /api/v1/projects/{id}` (`QA_LEAD`); its `project.updated` activity entry names the field.

## Case-list filters and saved case views

`GET /api/v1/test-management/cases` and the Excel export take `status`, `test_type` and `priority` repeatedly (at most 20 values each), `owner` (`me`, or a member's user id with a project: someone outside the project is a `422`), `automation` (`automated` / `not_automated`) and, with traceability on, `requirement` (a normalised key). Any of the new filters answers authored cases only and says so (`automation_rows_excluded: true`). The export honours the same filters and appends the columns `ID`, `Suite` and `Description` (19-21; columns 1-18 are unchanged, so sheets built on them keep working). Saved case views are `saved_views` rows with `page: test_management` and `filters.kind: test_case_view` (their keys are validated: statuses, priorities, types, owner, automation, suite, q, ai_generated, requirement); a shared one belongs to one project, and its `owner: me` means the reader.

The same list, cases, history and Excel export are readable from a terminal and from an AI assistant, read-only: `testlookup cases list|get|history|export` ([CLI](../cli/README.md#test-cases)) and the MCP tools `list_managed_test_cases` / `get_managed_test_case` ([MCP server](../mcp/README.md#test-management-read-only)).

## Importing test cases

`POST /api/v1/test-management/cases/import?project_id=&dry_run=` (`TESTER`; multipart `file`) reads CSV (UTF-8, `,` `;` or tab) or `.xlsx` (the first sheet; formulas are read as their cached values, external links are not followed). `dry_run` defaults to `true` and writes nothing. The caps are checked before parsing goes further: 5 MB while reading (`413`), a workbook expanding past 50 MB (`422`, checked before the workbook is opened), 2,000 rows (`422`). Every case is created as a Draft through the normal create path (membership, suite resolution, version 1, audit entry), one savepoint per row, and the request commits once; the `Status` column is never applied (an audit entry records the override). Duplicates (the same title, objective, steps and expected result as an eligible case of the project, or an earlier row) are not created. One `test_case.imported` activity entry records the file name and the counts.

Imported text is untrusted and stored as typed: a cell starting `=`, `+`, `-`, `@`, tab or CR stays text; the Excel export escapes it with a leading `'` and the import removes exactly that one `'`, so export → import round-trips. A 2,000-row apply takes about 12 seconds on a local PostgreSQL (about 8 statements per row); if it ever exceeds 30 seconds on your hardware, split the file.

### Lossless export and import (v2 columns)

`GET /api/v1/test-management/cases/export/v2?format=` (any member; the list's filters, as on the Excel export) writes the same cases as `xlsx-v2`, `csv` or `json`. The Excel export's **Steps** column holds each step's action only, so a step's expected result does not survive it. The v2 formats keep columns 1-21 as they are and append three:

- **Test Data**: the case's test data.
- **Steps JSON**: a JSON list, one object per step with `step_number`, `action` and `expected_result`.
- **Parameters JSON**: a JSON list of `name`, `value`, `mode`, `masked`. A masked parameter is written with `value: null`; its value never leaves the product.

The `json` format is one document (`kind: testlookup.test_cases`, `schema_version: 1`, `cases`) described by [`contracts/test-management/test-cases-export.v1.schema.json`](../contracts/test-management/test-cases-export.v1.schema.json); it carries text as stored. The spreadsheet formats write a text cell that starts like a formula with a leading `'`, as the Excel export does, and leave the two JSON cells as they are. `xlsx-v2` answers `422` when one case's steps or parameters are longer than an Excel cell holds (32,767 characters): use `csv` or `json` for that list.

The import reads all three columns back. **Steps JSON** wins over **Steps** when a row has both; each step needs a text `action`. A **Steps JSON** or **Parameters JSON** cell that is not a readable list makes that row invalid with the reason, and no step is dropped silently. An imported masked parameter has no value until someone types one. By default the import only creates cases (an `ID` is ignored) and starts every case as a Draft. On the page, **Export** opens the formats: **Excel** is the workbook as before, and **Excel, all fields**, **CSV, all fields** and **JSON** are these three.

### Updating cases from a file

`POST /api/v1/test-management/cases/import?project_id=&mode=upsert` (`TESTER`; `dry_run` defaults to `true`) also updates existing cases. Export the cases (a v2 format keeps the step detail), edit the file, and import it:

- A row whose **ID** is filled updates that case. The ID must name a case of this project; another project's ID and an unknown ID are refused with the same reason. A row with no ID is created as a new Draft, as in the default mode.
- **Version** is required and must be the case's current version. A case that changed after the export is reported as `conflict` and is not overwritten: export again and reapply the edit.
- Only columns the file has are applied. An empty text cell (objective, preconditions, expected result, feature area, suite, description, test data, tags) clears the field; an empty **Type**, **Priority**, **Severity**, **Automated** or **Automation Status** cell keeps the stored value.
- Steps change only from **Steps JSON**. The **Steps** column is not applied to an existing case, because it holds no expected results. A masked parameter written without its value keeps the stored value.
- **Status** is never applied, and a retired (deprecated or archived) case is not edited.

Each row answers an outcome: `update` (dry run) or `updated`, with `changed_fields`; `unchanged` when the row equals the stored case (no new version); `conflict`; `invalid` with the reason; and the create outcomes for rows without an ID. Every updated case gets one new version (its summary names the file and the row) and one audit entry, through the same path as an edit in the product; one `test_case.imported` activity entry records the counts. On the page, choose **Update existing cases** in **Import**: the check then names the fields each row changes, and the button says how many cases it updates and adds.

### Reading and exporting the audit trail

`GET /api/v1/test-management/audit?project_id=` (any member of the project) lists the audit entries newest first, paged with `page` and `size` (at most 200). Filters: `entity_type`, `action` (may repeat, at most 20 values), `actor_id`, `entity_id`, and `from` / `to` (ISO date-times; `from` is inclusive, `to` exclusive, and `from` must be earlier).

`GET /api/v1/test-management/audit/export?project_id=&format=csv|json` (`QA_LEAD` or higher; a project is required) writes the entries those filters select as one file. It carries a manifest: `row_count`, `sha256` (SHA-256 over each entry's canonical JSON, sorted keys and no spaces, followed by a newline, in file order) and `seal`, the newest signed checkpoint of the audit table at export time (`null` before the first checkpoint; an entry newer than `sealed_through` is not yet covered by one). The JSON format holds `manifest` and `entries`; either format repeats the count, the digest and the checkpoint in the `X-Audit-Export-Rows`, `X-Audit-Export-SHA256`, `X-Audit-Export-Seal-Seq` and `X-Audit-Export-Seal-Hash` response headers. The CSV writes a cell that starts like a formula inert, so check a digest against the JSON format. More than 50,000 matching entries is refused (`422`, with the count): narrow the dates and export each part. Each download adds a `test_audit_export_downloaded` entry to the settings audit log with the project, the format, the row count and the digest.

On the page, **Audit log** (under **More**) has these filters as **Entity type**, **Action** (several), **Actor** (a member of the selected project) and **From** / **To**. Both days are whole days in your time zone, and the **To** day is included. A QA lead or an administrator with one project selected also gets **Export** as **CSV** or **JSON**; after the download the tab shows the entry count, the digest and the newest signed checkpoint, read from the response headers. Those four headers are exposed to a browser on another origin (`expose_headers`), so a deployment that serves the UI and the API from different hosts shows them too.

## The case timeline

`GET /api/v1/test-management/cases/{id}/timeline?kinds=&cursor=&limit=` (any member of the case's project; `limit` 1-100, default 50) merges eight kinds: `version`, `review_requested`, `review_decided`, `comment`, `plan_execution` (every execution from the audit trail, not just the latest), `automated_execution` and `defect` (through the case's automation identity, in its project only; never `test_case_history`, which has no project column), and `requirement` (the link / unlink activity entries). It is keyset-paged newest first: `next_cursor` continues it and is valid for that case only (`422` otherwise); one bounded statement per kind.

## Requirement traceability (lite)

Owner decision D10: manual requirement keys on authored cases, the uncovered-requirement gaps and the "Requirements verified N of M" stat; no matrix, no export, no Jira, no automatic backfill. Behind the **`test_case_requirement_traceability`** flag (migration `0229`): **on for a new installation, off for an upgraded one** — turn it on with `PATCH /api/v1/feature-flags/test_case_requirement_traceability` (or **Settings → Feature flags**); while it is off every route below answers `404 Requirement traceability is off for this project.` and the page shows nothing of it.

- `GET` / `POST /api/v1/test-management/cases/{id}/requirements` and `DELETE …/requirements/{requirement_link_id}` (writes `TESTER`; a deprecated or archived case is `409 Reinstate it to edit it`). A key is 1-200 characters without control characters, stored as typed beside its normalised form (one pair of surrounding brackets dropped, whitespace collapsed, upper-cased; unique per case). Each link and unlink records `test_case.requirement_linked` / `_unlinked`. Links do not bump the case version.
- The known keys of a project are its links' keys, its generation batches' `requirement_coverage` ids and its active knowledge chunks' extracted `requirement_id`s (each source capped at 5,000 distinct keys; beyond that the counts are lower bounds and say so). A key is verified by a `verifies` link from a case that is not deprecated or archived. `GET /api/v1/test-management/traceability/gaps?project_id=` pages the gaps (`no_link`, `related_only`, `partly_verified`) and lists the approved / active cases that link nothing; the health answer carries the same summary.

## Editing a suite

`PATCH /api/v1/suites/{id}` (`QA_ENGINEER`, unchanged) is now reachable from the UI (**Suites** row **Edit**, and **Edit suite** on the suite page). A change records `suite.updated` with the fields that changed. A rename copies an explicit suite owner to the new name when it has none (owners are keyed by suite name, and the old name keeps its row), and a run that still reports the old name creates a suite of that name again for tests new to the project: rename the suite in the reporters' configuration as well. A first-class suite no run has reported yet is listed on **Test cases → Suites** as **Empty** (one project, no release filter; never the default suite).

## Ownership: who gets the failure?

Two layers decide the owner of anything that fails:

1. **Suite owners** — set per suite on **Test cases → Suites** (`QA_LEAD`). A suite with no owner falls back to the project's default QA lead.
2. **Ownership rules** (**Settings → Project → Ownership**, `/ownership`, `QA_LEAD`) — pattern rules mapping tests to a service and team by **Suite Name**, **Component / Class**, **Package**, **Full Path** or **Feature / Epic Label**, with glob patterns and a priority (higher first). **Import CODEOWNERS** (paste it, or fetch it from GitHub) creates path rules and replaces the previously imported ones.

Team names on ownership rules are also what **Team channels** route alerts by.

### Auto-assignment (what happens on every run)

When a run is finalised, every `FAILED`/`BROKEN` test result that is still unassigned gets an assignee from this chain, first match wins:

```text
the suite's owner
  → the owner from a path or CODEOWNERS rule
  → one of the project's QA leads (spread by a stable hash; includes the default QA lead)
  → the project's manager (legacy fallback)
  → one of the administrators (spread by a stable hash)
  → unassigned
```

Assignment lands the failure in the assignee's **Inbox**. Two guarantees:

- **It never overwrites a human decision.** Auto-assignment only fills rows that are currently unassigned — a failure you reassigned by hand is not taken back by a re-run or recovery pass.
- **It cannot break ingestion.** Assignment runs as an isolated finalisation step; if it fails, the run still lands.

Reassigning by hand (**Reassign** in the Inbox) needs `QA_LEAD` and can only target the suite owner or a `QA_ENGINEER` member of the project. Each reassignment is recorded in the project's Activity log as `failure.reassigned`.

### The default QA lead

Every project gets a **default QA-lead** account automatically when it is created (`qalead-<project slug>`, role `QA_LEAD`, with a random password that is never shown), so auto-assignment always has a destination. Practical consequences:

- Many unrouted failures sit on that synthetic account. QA leads' Inbox opens on the **team** scope for this reason.
- Configure real suite owners and ownership rules to route future failures to people.
- An administrator can choose a different default QA lead under **Members & access**; only an administrator can reset the synthetic account's password there (**Reset QA Lead password**), if someone needs to sign in as it. It is a shared login: what that person does is recorded under the shared account, not their own name.

## Recommended setup order

1. Set suite owners for your top suites.
2. Add ownership rules for families of suites, or import CODEOWNERS.
3. Add team channels for the teams those rules name.
4. Verify with the next run: failures should appear in the right Inboxes (the team scope shows anything that fell through to the QA-lead pool).

## Observed tests and promotion

An **observed** (canonical) test is the deduplicated cross-run identity of a test your runs reported; an **authored** test case is one someone wrote. Promoting an observed test (`QA_ENGINEER`) links it to an existing authored case with the same fingerprint when there is exactly one, and otherwise creates a draft and copies the fingerprint. Multiple matches are a conflict to resolve, never a guess. A wrong link can be removed with a reason; neither record is deleted.

When automation disappears across the configured observation window, the observed test enters the orphan queue; a QA lead can confirm the retirement with a reason, and a reappearing test leaves the queue automatically. Nothing is hard-deleted: rows keep their status and the run in which they disappeared, so "this test was removed" can be told apart from "this test stopped being reported".

## Related

- [Issue trackers and defect automation](defects.md)
- [Gate policies and CI gating](release-gates.md)
- [Administration & settings](administration.md)
