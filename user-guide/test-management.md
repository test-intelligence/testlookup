# Test catalog governance and ownership

Main source for using the **Suites** and **Test cases** pages: the in-app guide, [Test management](../frontend/src/content/guide/test-management.md). This page is the main source for what a QA lead or administrator decides and for the rules behind those pages: the lifecycle, the feature flags, the import and export formats, the API routes and ownership.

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

- Every write to a test case, its comments, its review or its AI notes needs `TESTER` or higher, checked by the server before any work: create, edit, comment, request review, the transition route, the legacy review action, AI generation and AI review. A `VIEWER` gets `403 This needs the Tester role or higher.` and reads everything. The legacy `DELETE` (deprecate) needs `QA_ENGINEER` at the route and the lifecycle's own rule below.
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
- New test plans pick Active cases: **AI Create Plan** takes `approved` and `active` cases, and **Link Suite** links those by default (the others only when asked, deprecated and archived never). A plan item records the case version its latest execution ran against (`executed_case_version`; `null` for executions recorded before the upgrade), and the plan's items answer the case's current `case_version`. An item also records the version it is pinned to: see [Test plans: history and pinned versions](#test-plans-history-and-pinned-versions).
- Deprecated and archived cases leave the duplicate review queue and its `open_count` (read-time: reinstating brings a pair back), both evidence-gap lists, and the **Suites** tab's manual counts. Listings (a suite's cases) keep them.
- AI review is advisory evidence: it creates its own completed AI-review record and never counts as a human review. AI-generated cases arrive as `draft` with `ai_generated` set; the **AI drafts** view lists them.

The lifecycle is controlled by the **`test_case_lifecycle_v2`** feature flag, which is **on** by default. With it off for a project, the direct transition API is not exposed (it answers `404`, and so does a bulk `transition`), the **Lifecycle** tab and the status moves disappear, and the older request-review / review-action / **Delete** paths remain (Delete deprecates the case). Those older paths enforce the same row-locked policy with review required.

## Tracking pull requests

See [Draft tests from GitHub](pull-request-drafts.md) for setup, review decisions, updates to cited lines and project measures.

Choose a project and open **Test Management → More → Pull requests**. A QA lead or
administrator can connect GitHub and enable PR drafting in **Admin → Integrations → GitHub**.
After the first successful refresh, search by PR number, title, author or
repository. Filter by PR state or drafting status. **First seen** measures time
since TestLookup first recorded the PR. An unavailable author appears as a dash.

Select a title to see the head commit, previous snapshots and test runs in the
same project that reported both the repository and PR number. Runs that omit
either field are excluded. The list explains skipped and failed snapshots.
The draft count remains zero and **Generate again** stays disabled while the
PR generation service is unavailable.

## Generating drafts from a description

For paid generation, choose a model with its own listed price or have an administrator configure verified positive input and output rates in `LLM_PRICE_OVERRIDES`. Use an anchored pattern for the exact model ID, such as `^vendor/model-1$`, before any broader rules. If you supply cache read or write rates, they must also be positive and finite. Omitted cache rates use the input price. A family estimate or fallback rate cannot authorize a call. This applies to requirements, quick generation and drafts from documents. Local models remain available without a price.

In **Test Management → Cases → AI Generate → From a description**, describe the action and expected outcome. **Generate & Save** creates drafts directly. To check the model’s interpretation first, choose **Find requirements**. This step previews requirements without saving cases. Both actions require at least the Tester role. The two-step flow uses two requests from the hourly allowance.

Edit or remove requirements and check their source quotes. **Not found in your text** means the quote could not be verified against the redacted description. Resolve each question marked **Needs an answer**, or explicitly choose to continue without answering. Select **Generate test cases** and keep the form open to follow progress.

The results show your answers, any choice to skip answers, and draft links for each requirement. Check the **Must check** lines in the expected result. Review requirements with **No draft case** and drafts marked **Not linked to a requirement**. These draft links are separate from manually entered requirement keys and verified document coverage.

Testers can open the drafts. A QA engineer or higher can accept or reject the generation. Accepted cases remain in Draft until they go through the project’s lifecycle.

### Checking for missing cases

Projects with the experimental `case_gap_review` flag enabled can try **Check for missing cases** after reviewing requirements and generating drafts from a description. The flag is off by default while model quality is being evaluated. Only the person who generated the batch can start the check. Quick generation and document batches do not offer it.

The check uses one request from the hourly allowance and up to two model calls. The first looks for omissions using your confirmed requirements, answers, current drafts and up to 40 recent project case titles. If it suggests gaps, a second call reviews each one. The server checks for exact duplicates across the project before adding drafts.

- **No missing cases found** means the model completed the check and proposed no gaps. A person still needs to verify the result.
- **No drafts added** shows why proposed cases were skipped. If you skipped a required question, the check reminds you to review it even when the model reports no gaps.
- **Added by review** identifies each new Draft and explains why it was added. Existing drafts and their review decisions stay intact.
- **Not checked** means the check failed. For a pending job, use **Check status**. If the page cannot confirm whether a request reached the worker, inspect the case list before trying again.

Keep the form open to read the reasons. The worker checks access and the saved cases again before adding drafts. Editing a case during the check can stop it. A batch can have one completed check.

## Reviewing a generated draft

The knowledge-generation route scopes explicit source selections to the selected project and current source availability. A missing, archived or out-of-project selection returns a generic `404` before vector retrieval or a model request. A valid selection with no usable evidence returns `409` for generation. The browser shows the result beside the form. Grounded generation needs the `knowledge_rag` flag on for the project and a reachable model. When an administrator has paused generation for the project, a new request is refused with `503` ("Knowledge RAG feature is not enabled…"); a request the server had already accepted still saves its Drafts, and saved Drafts stay reviewable ([Pausing generation for a project](knowledge-base.md#pausing-generation-for-a-project)). An unreachable model or knowledge index is also `503`, and nothing is saved.

A RAG accept/reject records the generation disposition. Accept leaves the case in Draft. Reject moves the case to `rejected`. Follow **Open draft** to inspect **Saved citations** and the current case version, then use **Request review** and the project's existing lifecycle settings. When **Require review before Active** is enabled, the reviewer and approval must meet the project's current policy. Saved excerpts reflect the document at generation time. Check the current requirements before relying on them or requesting review.

## Library health and the automation target

`GET /api/v1/test-management/health?project_id=` (every member; a project is required: `422 Choose a project: library health is per project.`) computes the **Test cases** banner and the **Insights** cards on the server over the project's whole authored catalogue, deprecated and archived cases aside; it replaced a client-side sample of 200 cases, so **the numbers change for any project with more than 200 authored cases**, and "retired cases in open plans" now measures plans (it read 0 before). It writes nothing and reads about eight bounded statements. Each component (`automation` 35 %, `stale_drafts` 20 %, `review_freshness` 20 %, `retired_in_open_plans` 25 %) answers its value with its numerator and denominator; a project with no authored case is `measured: false` with no score (never 0). The answer also carries the review queue's first five (with its total), the strategy gaps, and the **Flaky and active** and **No owner** lists' first five with their totals; their full lists page through `GET /api/v1/test-management/cases/evidence-gaps?kind=flaky_active|no_owner`.

- **Flaky and active** uses the product's one flaky bar (`flaky_score.score >= 0.5`, confidence not `none` / `low`) on the case's automation identity: the promoted canonical's fingerprint, else the case's own, matched in the case's project only (fingerprints are not project-salted). No score row for the project, or no approved / active case with an identity, is reported as not measured with the reason.
- **No owner**: neither an assignee nor an author, or an owner whose account is deactivated.
- The automation target is `projects.automation_target_pct` (0-100, default 60; migration `0228`), written through the existing `PUT /api/v1/projects/{id}` (`QA_LEAD`); its `project.updated` activity entry names the field.

## Case-list filters and saved case views

`GET /api/v1/test-management/cases` and the Excel export take `status`, `test_type` and `priority` repeatedly (at most 20 values each), `owner` (`me`, or a member's user id with a project: someone outside the project is a `422`), `automation` (`automated` / `not_automated`) and, with traceability on, `requirement` (a normalised key). Any of the new filters answers authored cases only and says so (`automation_rows_excluded: true`). The export honours the same filters and appends the columns `ID`, `Suite` and `Description` (19-21; columns 1-18 are unchanged, so sheets built on them keep working). The list and every case export, direct or in the background, also take `suite_name` (compared without regard to capitals or surrounding spaces) and `ai_generated` (`true` / `false`). Without `status` an export holds every status, deprecated and archived cases included. Saved case views are `saved_views` rows with `page: test_management` and `filters.kind: test_case_view` (their keys are validated: statuses, priorities, types, owner, automation, suite, q, ai_generated, requirement); a shared one belongs to one project, and its `owner: me` means the reader.

The same list, cases, history and exports are readable from a terminal and from an AI assistant: `testlookup cases list|get|history|export` and `testlookup plans list|export` ([CLI](../cli/README.md#test-cases)) and the MCP tools `list_managed_test_cases` / `get_managed_test_case` ([MCP server](../mcp/README.md#test-management)). Both can write too; see [Writing from a pipeline or an assistant](#writing-from-a-pipeline-or-an-assistant).

## Folders

Folders organise a project's test cases in a tree beside their suites (migration `0311`, flag `test_case_folders`, per project). What a tester does with them is in the in-app guide; this section is for administrators and API users.

- A case is in one folder (`folder_id`) or in none. The tree has at most six levels and 2,000 folders per project; a folder's name has at most 100 characters and no slash, and names are compared without regard to capitals.
- `GET /api/v1/test-management/folders?project_id=` (any member) answers the whole tree, a parent before what is in it, with each folder's `path`, its own `cases` and the `cases_below`, and `without_folder`. The counts leave out deprecated and archived cases, as the list does.
- `POST /folders` and `PATCH /folders/{id}` (`TESTER`) add, rename and move a folder. `DELETE /folders/{id}` (`QA_ENGINEER`) deletes it with the folders below it and moves their cases to the folder above; no case is deleted.
- A case moves with `POST /cases/bulk` (`action: move_to_folder`, at most 200 cases) or `PATCH /cases/{id}` with `folder_id`. A move is not an edit: it saves no version, keeps the status and `updated_at`, and does not mark the case "Edited after approval". Deprecated and archived cases can be moved too. Each version records the folder the case was in when it was saved.
- `GET /cases`, every case export and a baseline's filter take `folder` (a folder's id, or `none`) and `subfolders` (`true` by default).
- `POST /folders/set-up` (`QA_ENGINEER`) makes folders from the suites (`source: suite`) or the feature areas (`source: feature_area`) of the cases that are in no folder. `dry_run` is `true` by default and writes nothing; the answer lists every folder with its number of cases, and the values it leaves out with the reason. At most 20,000 cases per request.
- Agents and draft jobs cannot change folders.

With the flag off every folder route answers `404`, files have no **Folder path** column and nothing can be put in a folder; folders that exist stay stored.

## Custom fields and templates

A project can define its own test case fields and templates for new test cases (migration `0312`, one flag for both: `test_case_custom_fields`, per project). The page is **Admin → Project → Test case fields**; what a tester does with the fields is in the in-app guide.

- A field has a `name`, a `type` (`text`, `number`, `date`, `single_choice`, `multi_choice` or `user`), `options` for the two choice types, `required`, `help_text` and a `position`. A project has at most 30 in use. Its `key` is made from the name when the field is added and never changes, so a renamed field keeps its values. The type cannot be changed.
- `GET /api/v1/test-management/case-fields?project_id=` (any member) lists them, removed ones too (`removed: true`); `usage=true` adds how many cases have a value. `POST /case-fields`, `PATCH /case-fields/{id}`, `DELETE /case-fields/{id}` and `PUT /case-fields/order` need `QA_LEAD`.
- `DELETE` removes a field for good when no case and no saved version has a value of it. Any other field is kept as removed: it leaves the forms, filters and files, its values stay, and `PATCH` with `removed: false` brings it back.
- A case takes `custom_fields`, an object of `key: value`, on `POST /cases` and `PATCH /cases/{id}`. On `PATCH` what is left out stays and `null` empties a field. A number is a JSON number, a date is `YYYY-MM-DD`, a multiple choice is a list, and a person is the id of an active member of the project. `POST /cases/bulk` sets one field for up to 200 cases (`action: set_field`, `field`, `value`).
- The values belong to the version, so an edit of one is a new version, shown in the history, the comparison of two versions and the audit log. When a version with values is signed, the signature covers them.
- **Required** is checked when a case is created on the page, through the API or by an import (`422` with the field's name), and a required value cannot be emptied. It is not checked for the cases there were before, for generated drafts, or for a clone or a restored version.
- An option that was taken out of the list stays on the cases that have it until their field is edited.
- `GET /cases`, every case export, a saved view and a baseline's filter take `custom_field=<key>:<value>`, up to 20 times, with a project selected: `browser:Chrome`, `risk:1..5`, `review_by:2026-01-01..`, `ticket:PAY` (contains), and `browser:` for no value. Values of one field are alternatives; different fields all have to match.
- `GET /case-templates?project_id=` lists the templates. `POST /case-templates`, `PATCH /case-templates/{id}` and `DELETE /case-templates/{id}` need `QA_ENGINEER`; a project has at most 50. A template prefills the form and nothing else: a case keeps no link to it, and a later change of the template changes no case.
- Agents and draft jobs cannot change fields or templates.

With the flag off the field and template routes answer `404`, a case cannot be given a value, no field is required, and forms and files show none. What there is stays stored.

## Shared steps

Steps that many test cases have in common can be kept once per project, with versions (migration `0313`, flag `test_case_shared_steps`, per project). The page is **Test Management › More › Shared steps**; how to use it is in the in-app guide.

- A test case keeps the text of every step. A step that comes from shared steps also has `shared_block_id` and `shared_block_version`. So the list, the exports, a test plan run, a comparison and duplicate detection read the steps as before, and an older version of a case never changes.
- `GET /api/v1/test-management/shared-steps?project_id=` (any member) lists them with `used_by` and `outdated`: how many test cases have them, and how many of those an older version. Deprecated and archived cases do not count as outdated. `GET /shared-steps/{id}` adds the steps and the test cases, `GET /shared-steps/{id}/versions` the versions.
- `POST /shared-steps`, `PATCH /shared-steps/{id}` (with `expected_version`; `409` when somebody else saved in between) and `DELETE /shared-steps/{id}` need `QA_ENGINEER`. At most 500 per project, with at most 50 steps each. Only other steps make a new version; a name or a description does not.
- On `POST /cases`, `PATCH /cases/{id}` and in a template, the steps of one use have to stand together, in order and with the text of that version; otherwise the answer is `422`. Leave the two keys out to make the steps the case's own.
- `POST /cases/bulk` with `action: update_shared_steps`, `shared_block_id` and `expected_versions` (`TESTER`, at most 200 cases) takes the current version to the cases. Each is an edit of its own: a new version, an audit entry, and **Edited after approval** where the project requires reviews.
- `DELETE` removes them for good when no test case, saved version or template has them. Otherwise they are kept as removed: they cannot be added any more, and what has them keeps its steps.
- Agents and draft jobs cannot change shared steps.

With the flag off the shared steps routes answer `404` and a test case cannot start to use any. The test cases that have some keep them.

## Files on test cases

A test case holds at most 10 files (migration `0313`, flag `test_case_files`, per project). The types, the size limit (`EVIDENCE_MAX_FILE_BYTES`) and the malware check are those of [files on results](#attaching-files-to-a-result).

- `POST /api/v1/test-management/case-files` (`TESTER`; multipart `project_id` and `file`) stores a file and answers its `id`. It belongs to a test case once that is saved with the id in `file_ids`, on `POST /cases` or `PATCH /cases/{id}`; `file_ids` is the whole list, so leaving an id out takes the file off. A file that no test case and no saved version has is removed by the nightly task, a day after it was sent.
- `GET /case-files/{id}` (any member) sends the file as a download and records it in the settings audit log. `GET /case-files/rules?project_id=` says which types and sizes are taken.
- The files belong to the version: a change of them is a new version, shown in the history and in the comparison. When a version with files is signed, the signature covers which files it has.
- The bytes are in the object store under `test-case-files/<project id>/`. Test case exports and project archives do not contain them.

With the flag off no file can be added. The files that test cases have can still be opened and taken off.

## Cloning a test case or a test plan

`POST /api/v1/test-management/cases/{id}/clone` (`TESTER`; optional `title`) makes a new Draft with the case's content, tags, parameters, suite and folder. Its owner, status, requirement links, automation and results are not copied. `POST /plans/{id}/clone` (`TESTER`; optional `name`) makes a new draft plan with the same cases, order, priorities and pinned versions, without the dates, the person or the results. Both record where the copy came from (`cloned_from_id`, and `cloned_from_version` for a case) and write an audit entry. They need no flag.

## Deleting a test plan

A QA lead can delete a plan nobody has recorded a result in: **Delete** on the plan's card, or `DELETE /api/v1/test-management/plans/{id}` (`QA_LEAD`, `204`). Its runs, its pinned versions and its history go with it. Its test cases stay, and so do baselines made from it and plans cloned from it. A plan with a result, also in an earlier run, answers `409` and changes nothing; the page then offers **Archive plan**. The deletion is kept in the audit trail and in the project's activity.

## Importing test cases

`POST /api/v1/test-management/cases/import?project_id=&dry_run=` (`TESTER`; multipart `file`) reads CSV (UTF-8, `,` `;` or tab) or `.xlsx` (the first sheet; formulas are read as their cached values, external links are not followed). It also reads a [TestRail XML export](#a-testrail-xml-export), a [Zephyr Scale XML export](#a-zephyr-scale-xml-export), [Jira's XML export of Xray's tests](#jiras-xml-export-of-xrays-tests) and a [qTest workbook](#a-qtest-workbook). An `.xls` workbook answers `400` "An .xls workbook is not read. Open it in a spreadsheet program, save it as an Excel workbook (.xlsx) and upload that file." A workbook is read by the cells it holds, not by the size it states: one whose cells lie far below or beside its rows (more than 65,536,000 cells to pass over on this route) answers `422` "The workbook has far more cells than its test cases fill…". `dry_run` defaults to `true` and writes nothing. The caps are checked before parsing goes further: 5 MB while reading (`413`), a workbook expanding past 50 MB (`422`, checked before the workbook is opened), 2,000 rows (`422`). Every case is created as a Draft through the normal create path (membership, suite resolution, version 1, audit entry), one savepoint per row, and the request commits once; the `Status` column is not applied unless an administrator asks for it ([below](#moving-from-another-tool-with-the-status-of-each-case)). Duplicates (the same title, objective, steps and expected result as an eligible case of the project, or an earlier row) are not created. One `test_case.imported` activity entry records the file name and the counts.

Imported text is untrusted and stored as typed: a cell starting `=`, `+`, `-`, `@`, tab or CR stays text; the Excel export escapes it with a leading `'` and the import removes exactly that one `'`, so export → import round-trips. A 2,000-row apply takes about 12 seconds on a local PostgreSQL (about 8 statements per row). A larger file is imported [in the background](#large-imports-in-the-background): above the size or the row limit the route answers `413` or `422` with `{"code": "import_too_large", "message"}`. An import that changed a case answers its `import_id`, where it can be [undone](#undoing-an-import).

### Lossless export and import (v2 columns)

`GET /api/v1/test-management/cases/export/v2?format=` (any member; the list's filters, as on the Excel export) writes the same cases as `xlsx-v2`, `csv` or `json`. The Excel export's **Steps** column holds each step's action only, so a step's expected result does not survive it. The v2 formats keep columns 1-21 as they are and append five:

- **Test Data**: the case's test data.
- **Steps JSON**: a JSON list, one object per step with `step_number`, `action` and `expected_result`, and `shared_block_id` and `shared_block_version` where the step comes from [shared steps](#shared-steps).
- **Parameters JSON**: a JSON list of `name`, `value`, `mode`, `masked`. A masked parameter is written with `value: null`; its value never leaves the product.
- **Owner**: the username of the person who owns the case: its assignee, else its author.
- **External Ref**: what the case is called in another system, as `<system>:<id>`, for example `testrail:C1234`. See [A case's ID in another system](#a-cases-id-in-another-system).

`xlsx-v2` has a second sheet, **Steps (to read)**, with one row for each step: case ID, title, step number, action and expected result. It is for reading. The import reads the first sheet, and there **Steps JSON**.

The `json` format is one document (`kind: testlookup.test_cases`, `schema_version: 1`, `cases`) described by [`contracts/test-management/test-cases-export.v1.schema.json`](../contracts/test-management/test-cases-export.v1.schema.json); it carries text as stored. The spreadsheet formats write a text cell that starts like a formula with a leading `'`, as the Excel export does, and leave the two JSON cells as they are. `xlsx-v2` answers `422` when a text of one case is longer than an Excel cell holds (32,767 characters): use `csv` or `json` for that list.

While requirement links are on for the project, **Requirements** comes next (`requirements` in `json`): `REQ-1; REQ-2 (partially verifies); REQ-3 (related)`. A key without a word in brackets is a **verifies** link, and a `;` inside a key is written `\;`. While the project has folders on, the case's folder follows: the column **Folder path** (`Checkout/Payments`), or `folder_path` in `json`. While it has custom fields, one column for each is last, `Field: <name>`, or `custom_fields` by key in `json`. A person is written as a username, and several choices are separated by `; `.

Requirement cells containing literal backslashes use the prefix `testlookup-requirements-v2:`. In that marked cell, `\\` means one literal backslash and `\;` means a semicolon within a key; unescaped semicolons separate links. Keep the prefix when editing. Invalid or incomplete escapes are refused in preview. Unmarked cells retain the older syntax, including literal backslashes. Older exports that already merged a trailing backslash with a separator cannot be recovered unambiguously: re-export from the stored cases with this version. Marked cells require this version or newer to import.

The import reads these columns back. **Steps JSON** wins over **Steps** when a row has both; each step needs a text `action`. A **Steps JSON** or **Parameters JSON** cell that is not a readable list makes that row invalid with the reason, and no step is dropped silently. An imported masked parameter has no value until someone types one. **Owner** takes a username or an email address. Somebody who cannot own a case of the project is not set as the owner, and the row says so. By default the import only creates cases (an `ID` is ignored) and starts every case as a Draft. A row whose **External Ref** is already on a case of the project, or on an earlier row, is a duplicate and is not created. On the page, **Export** opens the formats: **Excel** is the workbook as before, and **Excel, all fields**, **CSV, all fields** and **JSON** are these three.

### Updating cases from a file

`POST /api/v1/test-management/cases/import?project_id=&mode=upsert` (`TESTER`; `dry_run` defaults to `true`) also updates existing cases. Export the cases (a v2 format keeps the step detail), edit the file, and import it:

- A row whose **ID** is filled updates that case. The ID must name a case of this project; another project's ID and an unknown ID are refused with the same reason. A row with no ID is created as a new Draft, as in the default mode.
- **Version** is required and must be the case's current version. A case that changed after the export is reported as `conflict`, with who changed it, and is not overwritten: export again and reapply the edit.
- A cell that reads as the export would write it now changes nothing. A file that nobody edited reports every row as `unchanged`.
- Only columns the file has are applied. An empty text cell (objective, preconditions, expected result, feature area, suite, description, test data, tags) clears the field; an empty **Type**, **Priority**, **Severity**, **Automated** or **Automation Status** cell keeps the stored value.
- **Folder path** (while the project has folders on) moves the case. A folder that does not exist is added, and the check lists it in `new_folders`; an empty cell takes the case out of its folder. A row that changes only the folder saves no version.
- **Field: …** (while the project has custom fields) sets that field; an empty cell clears it, and is refused for a required field that has a value. A person is a username or an email address of a member. A cell that is as it was exported changes nothing.
- Steps change only from **Steps JSON**. The **Steps** column is not applied to an existing case, because it holds no expected results. A masked parameter written without its value keeps the stored value.
- **Owner** changes the owner. An empty cell makes the author the owner again.
- **External Ref** sets the ID in the other system, and an empty cell clears it. An ID that another case has is refused: to move one from a case to another, clear it in one import and set it in the next.
- **Requirements** (while requirement links are on) gives the case exactly the links in the cell; an empty cell removes them all. A retired requirement takes no new link. A row that changes only the links saves no version, as on the page.
- **Status** is not applied unless an administrator asks for it (below), and a retired (deprecated or archived) case is not edited.

Each row answers an outcome: `update` (dry run) or `updated`, with `changed_fields` and `changes`, the old and the new value of each field; `unchanged` when the row equals the stored case (no new version); `conflict`; `invalid` with the reason; and the create outcomes for rows without an ID. Every updated case gets one new version (its summary names the file and the row) and one audit entry, through the same path as an edit in the product; one `test_case.imported` activity entry records the counts. On the page, choose **Update existing cases** in **Import**: the check then names the fields each row changes and opens their old and new values, and the button says how many cases it updates and adds.

`changes` leaves a value out when it is masked, and lists the fields without their values once the answer holds 2 million characters of them. A long text is cut around the first difference.

### Moving from another tool, with the status of each case

An import starts new cases as Drafts and never changes the status of a case, because in TestLookup a person decides it. When you move a library from another tool, that decision was made there. An administrator can then take it over: **Set the status from the file** in **Import**, `apply_status=true` on the API (`ADMIN`, else `403`; it works in both modes), or `testlookup cases import … --apply-status`.

- The **Status** column takes `draft`, `approved`, `active`, `rejected`, `needs_update`, `deprecated` and `archived` (also written `Needs Update`). An empty cell leaves the status alone. Another word is not applied, and the row says so.
- Each status that is set is a version of its own (change type `status_imported`) and an audit entry of its own, with the file and the row. **Nobody is recorded as the approver**, because nobody approved the case here.
- A review stays people's work: `review_requested` and `under_review` cannot come from a file, and a case that is in review keeps its status.
- A project that asks for [electronic signatures](#electronic-signatures) does not take `approved`, `active` or `rejected` from a file, because a file cannot sign.

Use it once, for the move, and leave it off afterwards.

### A file with its own columns and words

A file from another tool has its own column names (`Case name`) and its own words for a priority or a type (`Must have`). A **mapping** says what they are imported as. Both import routes take it as the form field `mapping`, a JSON object, beside `file`:

```json
{
  "columns": {"Case name": "Title", "Importance": "Priority", "Reviewer": null},
  "values": {"Priority": {"Must have": "high"}, "Type": {"Automated check": "regression"}}
}
```

- **`columns`**: a column of the file, and the TestLookup column it is imported as, one of the project's own fields (`Field: Browser`) included. `null` leaves the column out. A column that is not named is read by its own name, as without a mapping. Two columns cannot be imported as the same one. A mapped column wins over a column of the file that has that name.
- **`values`**: a priority or a type of the file, and what it means here. Only **Priority** and **Type** have values to map; a value that is not named is read as it is written.
- Names are compared without regard to capitals and repeated spaces. A name that the file does not have does nothing, so one mapping fits files that differ a little.
- A mapping that cannot be used is refused with `422` and `{"code": "import_mapping_invalid", "message"}`. So is an unknown TestLookup column or priority.

Every answer has a `mapping_report`: each column of the file with its `state` (`read` by its own name, `mapped`, `left_out`, `ignored` or `unknown`) and what it was read as, the columns a file can be mapped to (`targets`), and the different priorities and types with their number of rows. A file without a title column answers `422` with `{"code": "import_no_title_column", "message", "mapping_report"}`, so the caller can map one and send the file again. A background check that ends for that reason has the same `error_code` and report.

On the page, **Import** opens **Map columns and values** by itself when the file has no title column or has a priority or a type TestLookup does not know. **Map columns and values** under the check opens it for any other file. After a change, check the file again: the import uses the mapping the check was made with. **Save this mapping** keeps it for the project under a name, and every member can choose it under **Saved mapping** for the next file. The person who saved it can update or delete it.

A saved mapping is a saved view of the project: `POST /api/v1/saved-views` with `page` `test_management`, a `project_id` and `filters` of `{"kind": "case_import_mapping", "columns": …, "values": …}`. It is checked like the mapping of an import. `testlookup cases import` takes `--map`, `--map-value` and `--mapping` ([CLI](../cli/README.md#writing-test-cases)).

### A TestRail XML export

Both import routes also take the `.xml` file that TestRail's **Export to XML** writes for a suite, and the file that TestRail's own XML import reads (the same without the `<suite>` around its sections). The answer has `format` `xml`. The file is read as a sheet with one row for each `<case>`, numbered from 1 in the order of the file, so every rule of a spreadsheet import holds: the limits, the check before the import, the mapping, the background job and the undo.

| Column of the sheet | From | Read as, when no mapping says otherwise |
|---|---|---|
| `TestRail ID` | `<id>`, as `testrail:C3863` | **External Ref** |
| `Title` | `<title>` | **Title** |
| `Section` | The names of the sections around the case, with `/` between them | **Folder path**; **Suite** in a project without folders |
| `Suite` | The `<name>` of the suite | **Suite**. Not read in a project without folders, where `Section` is the suite |
| `Type`, `Priority` | `<type>`, `<priority>` | **Type**, **Priority** |
| `References` | `<references>`, as a list | **Requirements**, in a project with requirement links |
| `Preconditions`, `Expected Result` | `<preconds>`, `<expected>` under `<custom>` | The columns of those names |
| `Steps` | `<steps>` as text (a step for each line), or the `<step>` elements of a separated-steps field with their `<content>` and `<expected>` | **Steps JSON** |
| `Mission`, `Goals` | `<mission>`, `<goals>` | **Objective**, **Description** |
| `Template`, `Assigned To`, `Estimate`, `Milestone` | The elements of those names | Not read: `unknown` in the `mapping_report` until a mapping names them |
| `Field: <Name>` | Every other element under `<custom>`: a choice by its `<value>`, several choices with `; ` between them | The project's own field of that name, if it has one |

- A column is in the sheet only when some case has something in it. An update therefore never clears a field because TestRail wrote the element empty.
- `mapping_report.columns` gives each column with `state` `read` and what it was read as (`reads_as`), so a caller sees `TestRail ID` → `External Ref` without knowing this table. `headers.ignored` names what the file holds beside its columns, such as `Section descriptions`.
- A priority that is not critical, high, medium, low or P0 to P3 (TestRail's import format writes a number) makes its rows invalid until `values` maps it. A type with a character a type cannot have is stored in a form it can: `Smoke & Sanity` as `smoke and sanity`; `mapping_report.values` shows it, and `values` can map it to another type.
- With `mode=upsert` a case is found by its `TestRail ID`, without an **ID** or **Version** column, and updates its test case in the columns the sheet has. A deprecated or archived test case is not updated. Without `mode=upsert` a case that was imported before is a `duplicate`; when it differs from its test case the reason says so.
- The file can be UTF-8, UTF-16 with a byte order mark, or ISO-8859-1 when its XML declaration says so. A document type definition or an entity declaration is refused. An `.xml` file with another outermost element (a JUnit report, for example) answers `422` "This XML file is not an export of test cases that the import reads…", one that cannot be read as XML `422` "The file could not be read as XML.", and one without a case `422` "The file has no test case." The background route gives the first two answers before it stores the file, when the start of the file already shows them; a file that cannot be read further on ends its check as `failed` with that sentence.

`testlookup cases import export.xml --update` does the same from a terminal ([CLI](../cli/README.md#writing-test-cases)).

### A Zephyr Scale XML export

Both import routes take the `.xml` file that **Export to XML** writes on the list of test cases in Zephyr Scale (SmartBear now calls the product Zephyr; it was Test Management for Jira before). Zephyr Squad is another product: its tests are Jira issues, read as [Xray's](#jiras-xml-export-of-xrays-tests). The answer has `format` `xml`, and `mapping_report.tool` is `Zephyr Scale` (`TestRail` for a TestRail export, `Xray`, `Zephyr Squad` or `Jira` for Jira's export, `qTest` for a qTest workbook; the key is absent for any other file). The file is read as a sheet with one row for each `<testCase>` under `<testCases>`, numbered from 1 in the order of the file, and every rule of a spreadsheet import holds, as for a TestRail export.

| Column of the sheet | From | Read as, when no mapping says otherwise |
|---|---|---|
| `Key` | The `key` of the case, as `zephyr-scale:SHOP-T12` | **External Ref** |
| `Name` | `<name>` | **Title** |
| `Folder` | `<folder>`, without its leading `/` | **Folder path**; **Suite** in a project without folders |
| `Status` | `<status>` | **Status**, which is applied only with `apply_status=true` |
| `Priority` | `<priority>` | **Priority**. `Normal` is read as `medium` |
| `Component` | `<component>` | **Feature Area** |
| `Labels` | The `<label>` elements, with `; ` between them | **Tags** |
| `Coverage` | The `<key>` of each `<issue>`, with `; ` between them | **Requirements**, in a project with requirement links |
| `Objective`, `Precondition` | `<objective>`, `<precondition>` | **Objective**, **Preconditions** |
| `Steps` | The `<step>` elements of `<testScript>` in the order of their `index`, each with its `<description>` and `<expectedResult>`; or the text of a script written as one text (plain text or BDD), a step for each line | **Steps JSON** |
| `Test Data` | The `<testData>` of the steps, a line for each: `Step 2: Card ending 4242` | **Test Data** |
| `Owner (Zephyr Scale)` | `<owner>` | Not read: it names a Jira user. Map it to **Owner** when the names are the ones of TestLookup users |
| `Field: <Name>` | Each `<customField>`, several values with `; ` between them | The project's own field of that name, if it has one |
| Any other element of a case, such as `Created By`, `Created On`, `Estimated Time` | The element, with `(Zephyr Scale)` after a name that is an import column's | Not read: `unknown` in the `mapping_report` until a mapping names it |

- **Formatted text becomes plain text.** Zephyr Scale writes the objective, the precondition and the parts of a step as HTML. Paragraphs and line breaks become lines, a list becomes lines that start with `- ` or a number, the row of a table its cells with ` | ` between them, and a link its text followed by its address in brackets. A picture is left out, because the file holds only its address; the row then has the warning "A picture in the text of the case was left out: the file has only its address." Attachments are not in the file.
- **`Normal` is Zephyr Scale's word for a medium priority.** `mapping_report.values` shows it with `reads_as` `medium`, and `values` can map it to another priority. Any other word that is not critical, high, medium, low or P0 to P3 makes its rows invalid until `values` maps it.
- **A step that calls another test case** has no text of its own: its text is what it holds, such as `Test Case Key: SHOP-T1`, so the order of the steps stays. A step with an expected result and no text is left out, and the row says so.
- **Status.** A case that is not a draft in Zephyr Scale gets the warning "Status 'Approved' is ignored: imported cases start as Draft." unless an administrator imports with `apply_status=true` ([below](#moving-from-another-tool-with-the-status-of-each-case)).
- `headers.ignored` names what the file holds and no case was given: `Folders with no test case`, and any other list beside the test cases.
- With `mode=upsert` a case is found by its `Key`, without an **ID** or **Version** column, as a TestRail case by its ID. A file whose cases have no key (as the example in SmartBear's documentation) is imported, and its cases are then told apart by their content, like the rows of a spreadsheet.
- An `.xml` file whose outermost element is `<project>` and that has no `<testCases>` (a Maven project, for example) answers `422` "This XML file is not an export of test cases that the import reads…". Its first element alone does not tell, so the background route stores such a file and its check ends as `failed` with that sentence.
- The **Excel** export of Zephyr Scale has one row for each step of a case, which the spreadsheet import would read as one case a row. Use **Export to XML**.
- The reader was written from SmartBear's documentation of the export and its example file, and checked against the files that SmartBear's own converter (`zephyr-scale-file-converter`) writes for Zephyr Scale to import: `<modelVersion>` and `<exportDate>` at the start, `<component>`, `<customFields>`, steps counted from 0, and a script written as one text in `<details>`. A file of that converter can hold one `<testCases>` list for each case; every list is read. What neither shows (the project's key and folders at the start of the file, the `key` of a case, `<folder>`, a script of type `bdd`) is read as Zephyr Scale is known to write it and was not checked against a file from a Zephyr Scale installation. An element the reader has no rule for is never dropped: it is a column of its own in the `mapping_report`.

### Jira's XML export of Xray's tests

Xray for Jira Server and Data Center keeps a test as a Jira issue, so its tests leave Jira as issues do: **Export**, **XML** on a list of issues. Both import routes take that `.xml` file: an `<rss>` with a `<channel>` and an `<item>` for each issue. The tests of Zephyr Squad (Zephyr for Jira) are issues too and are read the same way. The answer has `format` `xml`, and `mapping_report.tool` says whose fields the file has: `Xray`, `Zephyr Squad`, or `Jira` when it has the fields of neither. The file is read as a sheet with one row for each item that is a test, numbered from 1 in the order of the file.

An item is a test when its `<type>` is `Test`, or when it has test steps or Xray's Test Type. Every other item is left out, and `headers.ignored` counts them: `Issues that are not tests: 3 (Pre-Condition, Test Set, Story)`.

| Column of the sheet | From | Read as, when no mapping says otherwise |
|---|---|---|
| `Key` | `<key>`, as `jira:SHOP-12` | **External Ref** |
| `Summary` | `<summary>` | **Title** |
| `Test Repository Path` | Xray's custom field of that name, without its leading `/` | **Folder path**; **Suite** in a project without folders |
| `Status` | `<status>` | Not applied: a Jira workflow's statuses are not TestLookup's. With `apply_status=true` only a status with the name of one of TestLookup's is applied |
| `Priority` | `<priority>` | **Priority**. `Highest` and `Blocker` are read as `critical`, `Major` as `high`, `Minor`, `Trivial` and `Lowest` as `low` |
| `Test Type` | Xray's custom field: `Manual`, `Cucumber`, `Generic` | **Type** |
| `Component` | The `<component>` elements, with `, ` between them | **Feature Area** |
| `Labels` | The `<label>` elements, with `; ` between them | **Tags** |
| `Coverage` | The `<issuekey>` of each link whose description is `tests`, with `; ` between them | **Requirements**, in a project with requirement links |
| `Description` | `<description>` | **Description** |
| `Steps` | Xray's manual test steps (the custom field `com.xpandit.plugins.xray:manual-test-steps-custom-field`) in the order of their `<index>`, each with its action and expected result; Zephyr Squad's steps (`com.thed.zephyr.je:zephyr-je-customfield-teststep`) in the order of their `<orderId>`; or a Cucumber scenario, a step for each line | **Steps JSON** |
| `Test Data` | The data of the steps, a line for each: `Step 2: reason: too small` | **Test Data** |
| `Issue Type`, `Links`, `Environment`, `Affects Version`, `Fix Version`, `Assignee`, `Reporter`, `Resolution`, `Parent`, `Security Level`, `Created`, `Updated`, `Resolved`, `Due`, `Link` | The element of that name; `Links` is every link that is not a `tests` link, as `relates to SHOP-9` | Not read: `unknown` in the `mapping_report` until a mapping names it |
| `Field: <Name>` | Every other `<customfield>`, several values with `; ` between them | The project's own field of that name, if it has one |

- **A person is read by the username.** Jira Server and Data Center write `<assignee username="mira">Mira Chen</assignee>`: the column holds `mira`, which is what **Owner** is matched by (a username or an e-mail address), so `{"columns": {"Assignee": "Owner"}}` works when the usernames are the same. Jira Cloud writes an `accountid` in place of the username; the column then holds the display name, which matches nobody. An issue that is not assigned (`-1`) has an empty cell.
- **Formatted text becomes plain text**, as for a Zephyr Scale export. A picture is left out with the warning "A picture in the text of the case was left out: the file has only its address."
- **The text of a step is not always XML.** Xray writes it as it is kept: a `<br>` that is never closed, or an `&` alone. A file that cannot be read for that is read once more with the texts of Xray's steps taken as they are written.
- **Xray for Jira Cloud** keeps the steps outside Jira's issues. Its file has none: the tests are imported without steps, and `headers.ignored` has `Test steps (the file has none)`.
- `headers.ignored` also names what the items hold and no column shows: `Comments`, `Attachments`, `Sub-tasks`, `Votes and watchers`, `Time tracking`, `Attachments of a step`.
- With `mode=upsert` a test is found by its `Key`, without an **ID** or **Version** column.
- An `<rss>` that is no export of issues (a news feed, for example) answers `422` "This XML file is not an export of test cases that the import reads…", and an export without a test `422` "The file has no test case." The first element alone does not tell a feed from an export, so the background route stores such a file and its check ends as `failed` with that sentence; a feed that names a namespace of its own is refused before it is stored.
- The reader follows the elements that SmartBear's converter of these files reads (`zephyr-scale-file-converter`, `app/testCaseXMLParser.js`) and Xray's documentation of its custom fields. It was not checked against a file from a Jira installation. An element the reader has no rule for is never dropped: it is a column of its own in the `mapping_report`.

### A qTest workbook

qTest Manager exports test cases as an Excel workbook (**Test Design**, **Export Test Case Reports**, **Test Case Detail**), downloaded as a `.zip`. Both import routes take the `.xlsx` workbook from it. The answer has `format` `xlsx`, and `mapping_report.tool` is `qTest`. A `.zip` with a workbook in it answers `422` "The .zip file has no .feature file. To import the spreadsheet or the export that is in it, unzip it and upload that file."

A workbook is read as qTest's when the first row of its first sheet has a `Name` column and no `Title` column, and it has one of qTest's marks: a `Test Step` column, every sheet named `MD-<number> <name>`, or an `Id` column whose first value is like `TC-7`. Any other workbook is an ordinary spreadsheet: its first sheet, a row for each case.

In a qTest workbook a case is several rows: its own fields are on the first, and every step has a row (`Test Step #`, `Test Step Description`, `Test Step Expected Result`). The import reads every sheet and gives one row for each case, numbered from 1 through the whole workbook. A row with an `Id` starts a case when the `Id` is another one than the case's above it; a row without an `Id` starts one when its `Name` is another one, or the same one without a step number that goes on. Each row of the answer has `source_file` with the sheet and the row where its case starts, such as `MD-2 Homepage, row 5`, and no `source_line`.

| Column of the sheet | From | Read as, when no mapping says otherwise |
|---|---|---|
| `Name` | The `Name` column | **Title** |
| `Id` | The `Id` column, as `qtest:TC-7` | **External Ref** |
| `Module` | The name of the case's sheet without `MD-<number>`: `Homepage` for `MD-2 Homepage`. Empty in a workbook whose sheets are not modules | **Folder path**; **Suite** in a project without folders |
| `Type`, `Description`, `Priority` | The columns of those names. `Urgent` is read as `critical`, `Undecided` as `medium` | **Type**, **Description**, **Priority** |
| `Precondition` | The `Precondition` column | **Preconditions** |
| `Requirements` (or `Requirement Ids`) | The column; `RQ-7, RQ-8` is read as two | **Requirements**, in a project with requirement links |
| `Test Steps` | The step rows of the case in the order of the sheet, each with its description and expected result | **Steps JSON** |
| `Status` | The `Status` column | Not applied: qTest's statuses (`New`, `Baselined`) are not TestLookup's. With `apply_status=true` only a status with the name of one of TestLookup's is applied |
| `Attachments`, `Version (qTest)`, `Assigned To` | The columns `Attachments`, `Version` and `Assigned To` | Not read: `unknown` in the `mapping_report` until a mapping names it |
| `Field: <Name>` | Every other column of a case | The project's own field of that name, if it has one |

- `headers.ignored` names what the workbook holds and no column shows: `Test Step Attachment`, and a sheet that is not read, as `Sheet Notes (its first row has no Name column)`.
- **Formatted text becomes plain text** in the description, the precondition and the steps, as for a Zephyr Scale export. A step with an expected result and no description is left out, and its row has the warning "A step with an expected result and no text of its own was left out."
- A further row of a case that says something else than its first row in a column that is not a step's is a warning on the row; the first row is kept. A case can have at most 5,000 steps.
- The name of a sheet is the module's own name, not its path, so a module inside another becomes a folder of its own. A `/` in the name becomes `-`.
- With `mode=upsert` a case is found by its `Id`, without an **ID** or **Version** column of TestLookup. A case that is on another sheet than before moves to that folder.
- The limits count cases, not rows of the workbook: 2,000 cases on the direct route and 50,000 in the background.
- The reader follows Tricentis' documentation of the export ("Export test cases", "Import test cases from Excel"). It was not checked against a workbook from a qTest project. A column the reader has no rule for is never dropped: it is a column of its own in the `mapping_report`.

### Large imports in the background

A file above 5 MB or 2,000 rows is imported by a job on a worker, up to 50 MB and 50,000 rows (and 200 MB for the contents of a workbook). The two steps are the same as for a small file. First the check, which writes no test case. Then the import, once somebody has read the check and applied it. The page and `testlookup cases import` change to it by themselves.

| Call | Who | What it does |
| --- | --- | --- |
| `POST /api/v1/test-management/case-imports?project_id=&mode=&apply_status=` | `TESTER` (`ADMIN` for `apply_status=true`) | Multipart `file`, and a [`mapping`](#a-file-with-its-own-columns-and-words) if it needs one. Stores the file and starts its check; answers `202` with the import. The import that follows uses the same mapping. A check of yours that was waiting in the project is replaced. |
| `GET /api/v1/test-management/case-imports?project_id=&limit=&offset=` | any member | The project's imports, newest first, small ones included, and in `check` your own check that is in progress or waits. |
| `GET /api/v1/test-management/case-imports/{id}` | any member; a check only for the person who started it | How far it is: `status` (`queued`, `running`, `checked`, `succeeded`, `cancelled`, `failed`), `done_rows` of `total_rows`, the counts in `summary`, `error`, and the latest `undo`. |
| `GET /api/v1/test-management/case-imports/{id}/rows?outcome=&after=&limit=` | the same | What became of each row, up to 500 at a time; `next_after` is the `after` of the next page. |
| `GET /api/v1/test-management/case-imports/{id}/report` | the same | The same for every row, as a CSV file. The download is recorded in the settings audit log. |
| `POST /api/v1/test-management/case-imports/{id}/apply` | the person who checked it | Imports what was checked (`202`). |
| `POST /api/v1/test-management/case-imports/{id}/cancel` | the person who started it, or a QA lead | Stops it. |
| `POST /api/v1/test-management/case-imports/{id}/undo` | `QA_LEAD` (`ADMIN` when the import set statuses) | [Undoes it](#undoing-an-import) (`202`). |

What to expect:

- **One at a time.** A project has one import, check or undo in progress. A second one answers `409 import_running`.
- **200 rows at a time.** Each 200 rows are saved together, so other work in the project is not held up, and a row that fails does not stop the others. If the worker is stopped, another one goes on after the last saved row. No row is imported twice.
- **Cancelling keeps what is there.** The cases that were already imported stay, the import says how many, and the other rows are listed as not imported. An import that stops because of an error does the same. You can undo it, or import the same file again: cases that are already there are duplicates.
- **Checked again.** The project can change between the check and the import, so each row is judged again when it is imported.
- **As the person who started it.** The import runs with their role. If they lose access to the project, it stops.
- **How long it takes.** 50,000 new cases took about 4 minutes with their check on a small server, on one database connection.
- **What is kept.** The uploaded file is in the object store's compliance bucket under `test-case-imports/` and is removed when the import is over. A check that nobody applied is removed after 24 hours. The import and its rows stay with the project, for the report and for undo.

### Undoing an import

**Import** lists the project's earlier imports with the file, the person, the time, the counts and a report. A QA lead can undo one with **Undo**, or with `POST /api/v1/test-management/case-imports/{id}/undo`:

- A case the import **added** becomes deprecated. It is not deleted: its history stays, and **Reinstate** makes it a Draft again. Its **External Ref** is removed, so that the same file can be imported again.
- A case the import **updated** gets a new version with the content it had before, and its folder, owner, external ref, requirements and, for an import that set statuses, its status.
- A case that somebody **changed after the import** is left as it is, and the report says so. The same goes for a case that was deleted or is already deprecated.
- Folders and suites that the import added stay.

Each case has its own version and audit entry, with the reason `Undo of the import of <file>`. The project's activity and the webhook event `test_case.import_undone` have the counts. An undo that was cancelled or stopped can be started again and does the rest.

If two imports changed the same case, undo the newest one first. The older one then finds that case changed by the first undo and leaves it as it is; put it back with **Restore** on the case's **History** tab.

Imports made before the upgrade to this version are not in the list.

### A case's ID in another system

**External ref** on a case holds its ID in another system, written `<system>:<id>`: `testrail:C1234`, `xray:PROJ-7`. The system is stored in lower case and the ID as you typed it; together at most 255 characters. In one project only one case can have a given reference; a second one is refused (`409`) with the title of the case that has it.

Set it in the case's form, with `external_ref` on `POST` / `PUT /api/v1/test-management/cases`, or in a file. It is part of each saved version, so the history shows when it changed, and an electronic signature covers it. A clone does not take it over, and restoring an older version leaves it as it is.

### History, plan results and requirement links as files

Three more reads write what the page shows as data. Each takes `format=` and writes a CSV file (UTF-8 with a byte-order mark; a cell that starts like a formula is written inert), a workbook or one JSON document (`kind`, `schema_version: 1`, `exported_at`, `count`, `rows`); an unknown format is `422` with the list.

- **Version history.** `GET /api/v1/test-management/cases/{id}/history/export?format=csv|xlsx|json` (any member of the case's project) writes every saved version of one case, oldest first: version, when it was saved, the change type, the fields that changed, who changed it, where the change came from (`person`, `api`, `ai`, `import`), its summary, its status, its label and the requirements the case was linked to (empty when the version was saved before links were recorded). The page's **History** tab lists the newest 100 versions; the file has them all. `GET /api/v1/test-management/cases/history/export?project_id=&format=` (`QA_LEAD` or higher; a project is required) writes the same rows for every case the list's filters select (`status`, `test_type`, `priority`, `search`, `owner`, `automation`, `requirement`, `folder`, `suite_name`, `ai_generated`). A selection of more than 50,000 versions is refused (`422 export_too_large`, with the count): export it in the background (below) or narrow the filters.
- **Plan results.** `GET /api/v1/test-management/plans/{id}/export/xlsx` and `…/export/csv` (any member of the plan's project) write one row per plan item in plan order: the case's id and title, its current version, the version the item is pinned to (empty for an item that follows the case) and the version the result was recorded against, the result, the tester, the date, the notes, the duration in minutes and the priority. With test plan runs on and at least one run, the file has one row per result of every run, and one for each test case of a run that has no result; the run's name, number and state, its release, build and environment, who the test case is assigned to, the number of the result, and what was recorded for its steps follow the other columns. `?run_id=` limits the file to one run. The Word and PDF exports are the plan as a document; these are the plan as data.
- **Requirement links.** With the traceability flag on, `GET /api/v1/test-management/traceability/export?project_id=&format=csv|xlsx|json` (any member of the project) writes one row per link: the requirement's key and title (its own title, else the tracker's, else the one typed on the link), its state (`verified`, `partly_verified`, `related_only`, `no_link`), where the key is known from, the linked case with its status, the link type, who linked it and when, and the case's last result with its run, release, environment and date. A known requirement that no case links has one row with no case. `release_id=` and `baseline_id=` limit the results and the links as in [the matrix](#the-matrix). The JSON document also carries the count of requirements in each state. While the flag is off the route answers `404`.

Every one of these downloads is recorded in the settings audit log (who, which project, the format and the row count) before the first byte is sent. None of them writes to the test-management audit trail, so exporting never changes what an export of that trail holds.

On the page: **Export history** on a case's **History** tab; **Version history** at the foot of the Cases **Export** menu (a QA lead of the selected project); **Results** beside **Word** and **PDF** on an open plan; and **Export links** on the **Requirement coverage** card. From a terminal: `testlookup cases export --history` and `testlookup plans export`.

### Large exports in the background

A direct export answers in one request, so it has a size limit: 10,000 cases for the Excel and the lossless exports, 50,000 versions for the history of a selection, 50,000 entries of the audit trail. Above it the route answers `422` with `{"code": "export_too_large", "message", "limit"}` (and `rows` where the export counted them) and writes nothing. The same selection is then exported by a job on a worker:

| Call | Who | What it does |
| --- | --- | --- |
| `POST /api/v1/test-management/case-exports/cases?project_id=` | any member | Starts an export of the cases. The body is `{"format": "xlsx-v2" \| "csv" \| "json"}` plus the list's filters (`status`, `test_type`, `priority` as lists; `search`, `owner`, `automation`, `requirement`, `folder`, `suite_name`; `ai_generated` as `true` or `false`). Answers `202` with the job. |
| `POST /api/v1/test-management/case-exports/history?project_id=` | `QA_LEAD` or higher | The same for the version history: `format` is `csv`, `xlsx` or `json`. |
| `POST /api/v1/test-management/case-exports/audit?project_id=` | `QA_LEAD` or higher | The same for the [audit trail](#reading-and-exporting-the-audit-trail): `format` is `csv` or `json`, with that export's filters (`entity_type`, `action` as a list, `actor_id`, `entity_id`, `from`, `to`). |
| `GET /api/v1/test-management/case-exports/{job_id}` | the person who started it | The job: `status` (`queued`, `running`, `succeeded`, `failed`, `expired`), `row_count`, `file_name`, `bytes`, `expires_at`, and `error_code` with `error` when it failed. `409` from the download while it is not ready or after it failed, `410` once it has expired. |
| `GET /api/v1/test-management/case-exports?project_id=` | the person who started them | Their ten newest exports of the project. |
| `GET /api/v1/test-management/case-exports/{job_id}/download` | the person who started it | The file, with the caller's own credentials (the CLI uses this). |
| `POST /api/v1/test-management/case-exports/{job_id}/download-ticket` | the person who started it | A link the browser can open without a header: `GET /api/v1/test-management-downloads/{job_id}?ticket=`. The ticket works once, for 60 seconds, for that export only; a wrong, used or late ticket and an unknown export all answer the same `404`. |

What to expect:

- **One at a time.** A person has one export of a project in progress; a second start answers `409 export_running` with the `job_id` of the one that is running.
- **The file is the same file.** The job writes exactly what the direct export of the same format writes, read as the person who started it on one snapshot of the database, and holds at most 100,000 rows (`422 job_too_large` with the count; narrow the filters and export each part). The plain **Excel** workbook is not written in the background: the page writes **Excel, all fields** instead and says so.
- **Kept for 24 hours.** The file is stored in the object store's compliance bucket under `test-management-exports/` and removed by an hourly janitor once `expires_at` has passed; the job then reads `expired`. A job whose worker stopped is marked `failed` ("The export was interrupted before it finished. Start it again.") after an hour.
- **Only the person who started it reads it.** Anyone else, a lead or an administrator included, gets `404`. A person who loses access to the project loses the export too: a job that has not run yet fails ("The account that started this export no longer has access to the project."), and a finished one answers `404`.
- **API keys.** Starting a background export is a `POST`, so a scoped key needs `project:write` (a `project:read` key can use the direct exports only). The history export is a QA-lead route: a scoped key needs `project:admin`. A key bound to one project exports the history of that project, directly or in the background, and is refused any other project (`403`); its owner needs the QA lead role, as the role of the account and in that project. The audit trail's export still refuses a key bound to one project, as every QA-lead route that does not opt in does.
- **Recorded like a direct export.** Each download of the file, by credentials or by ticket, adds a row to the settings audit log with the format, the row count and how it was fetched. Starting a job writes nothing to the test-management audit trail.

On the page, choose a format in **Export** as before. When the selection is too large for a direct export, the page starts the background export, the **Export** button shows that one is being prepared, and the file downloads when it is ready. The menu's **Background export** section shows the newest one with a **Download** button for as long as its file is kept, so the file can be fetched again or after a reload. With **All projects** selected the page asks for one project first. From a terminal: `testlookup cases export --background` ([CLI](../cli/README.md#test-cases)); without the flag the command switches to the background export by itself when the server says the selection is too large.

### What the audit trail records

Every write to the catalogue stages a row in the test-management audit trail (`test_case_audit_logs`) in the same transaction as the change: who, when, which entity, the action, and the values before and after. Since TM-4 that includes the writes that used to leave only an activity entry or nothing:

| Change | Entity type | Action |
| --- | --- | --- |
| A requirement linked to or removed from a case | `test_case` | `requirement_linked`, `requirement_unlinked` |
| A generated case's stale mark cleared | `test_case` | `dismiss_stale` |
| A saved version given its label | `test_case` | `version_labelled` (with the version and the label) |
| A folder added, renamed, moved or deleted | `test_case_folder` | `created`, `renamed`, `moved`, `deleted` (with the path before and after; a deletion also says where its cases went) |
| A case put in another folder, or in none | `test_case` | `moved` (with the folder before and after) |
| A custom field added, changed, removed, brought back or put in another order | `test_case_field` | `created`, `updated`, `removed` (with how many cases keep a value) or `deleted`, `restored`, `reordered` |
| A test case template added, changed or deleted | `test_case_template` | `created`, `updated`, `deleted` |
| Shared steps added, changed or deleted | `shared_steps` | `created`, `updated`, `deleted` (with how many test cases keep the steps) |
| A suite created, edited, deleted or made the default | `test_suite` | `created`, `updated`, `deleted`, `set_default` |
| Automated tests moved to another suite | `suite_membership` | `moved` |
| A suite's owner assigned or cleared | `suite_owner` | `assigned`, `cleared` |
| A person's review verdict on a suite's run | `suite_review` | `reviewed` (with the state before and after, and the note) |
| A duplicate pair merged or dismissed | `duplicate_candidate` | `merged`, `dismissed` |
| A test plan deleted | `test_plan` | `deleted` (with its name, its status, and how many test cases and runs it had) |
| A plan or strategy built by AI in the background | `test_plan`, `test_strategy` | `ai_generated` |
| A baseline made; replaced by a newer one; deleted | `test_baseline` | `created`, `superseded`, `deleted` (with the reason, and what it held) |
| A test plan run started; its name, release, build or environment changed; test cases added; assigned; closed; reopened; deleted | `test_plan_run` | `created`, `updated`, `cases_added`, `assigned` (with the test cases, the person, and who had them before), `closed` (with the counts), `reopened` (with the reason), `deleted` |
| An environment added, changed or deleted | `test_environment` | `created`, `updated`, `deleted` |
| A result recorded, on a plan or in a run | `test_plan_item`; `test_plan_run_item` when the test case was taken out of the plan since | `executed` (with the result, the run and who recorded it) |
| A file attached to a result or removed from it | `test_plan_item` or `test_plan_run_item`, as above | `file_attached`, `file_removed` (with the name, the size and the SHA-256) |
| A defect created from a failed result, linked to it, or taken off it | `test_plan_item` or `test_plan_run_item`, as above | `defect_created`, `defect_linked`, `defect_unlinked` |
| A decision signed (see [Electronic signatures](#electronic-signatures)) | `test_case`, `test_strategy`, `test_baseline`, `test_plan_run` | `signed` (with the action, the meaning, the method and the digest of what was signed) |
| Electronic signatures switched on or off for the project | `project` | `signatures_required`, `signatures_not_required` |
| A strategy approved; its status or text changed; an older version restored | `test_strategy` | `approve` (with the version approved), `updated`, `restored` |

A request that changes nothing records nothing: an identical suite edit, a suite that is already the default, an owner that is already set, a case that carries no stale mark. Two writes are deliberately not in the trail: a comment (discussion about a case, append-only, recorded in the activity feed) and a duplicate detection run (it fills the review queue and changes no case). A regression test reads the application's route table and fails when a new catalogue write route reaches no audit row and states no reason (`backend/tests/regression/test_test_management_writes_are_audited.py`); the same file fails when the product writes an entity type or action the **Audit log** tab's filters do not offer.

### Reading and exporting the audit trail

`GET /api/v1/test-management/audit?project_id=` (any member of the project) lists the audit entries newest first, each with the old and new values of the change (`old_values`, `new_values`), paged with `page` and `size` (at most 200). An answer with more rows after it also has a `next_cursor`: send it back as `cursor` to read on. Read that way, no entry is repeated or skipped while new ones are written. `subject_name` is what the entry is about today, and `link_kind` with `link_id` say where the page opens it; they are empty for something that no longer exists. Filters: `entity_type`, `action` (may repeat, at most 20 values), `actor_id`, `entity_id`, and `from` / `to` (ISO date-times; `from` is inclusive, `to` exclusive, and `from` must be earlier).

`GET /api/v1/test-management/audit/export?project_id=&format=csv|json` (`QA_LEAD` or higher; a project is required) writes the entries those filters select as one file. It carries a manifest: `row_count`, `sha256` (SHA-256 over each entry's canonical JSON, sorted keys and no spaces, followed by a newline, in file order) and `seal`, the newest signed checkpoint of the audit table at export time (`null` before the first checkpoint; an entry newer than `sealed_through` is not yet covered by one). The JSON format holds `manifest` and `entries`; either format repeats the count, the digest and the checkpoint in the `X-Audit-Export-Rows`, `X-Audit-Export-SHA256`, `X-Audit-Export-Seal-Seq` and `X-Audit-Export-Seal-Hash` response headers. The CSV writes a cell that starts like a formula inert, so check a digest against the JSON format. The JSON file also has a `signature`: the deployment's signing key, the one that signs compliance packs, over the manifest. It is `null` until the deployment has that key. More than 50,000 matching entries is refused (`422 export_too_large`, with the count). `POST /api/v1/test-management/case-exports/audit?project_id=` (`QA_LEAD` or higher) writes the same file in the background, up to 100,000 entries; see [Large exports in the background](#large-exports-in-the-background). Each download adds a `test_audit_export_downloaded` entry to the settings audit log with the project, the format, the row count and the digest.

On the page, **Audit log** (under **More**) shows the entries, each with the name and the ID of its record; click one to see its old and new values, and the name in it to open the test case, plan or run. It has these filters as **Entity type**, **Action** (several), **Actor** (a member of the selected project) and **From** / **To**. Both days are whole days in your time zone, and the **To** day is included. A QA lead or an administrator with one project selected also gets **Export** as **CSV** or **JSON**; after the download the tab shows the entry count, the digest and the newest signed checkpoint, read from the response headers. Above 50,000 entries the tab starts the background export by itself and downloads the file when it is ready. Those four headers are exposed to a browser on another origin (`expose_headers`), so a deployment that serves the UI and the API from different hosts shows them too.

### Checking an exported file, and the records themselves

**A file you received.** `testlookup audit verify-export audit.json --public-key key.pem` checks a JSON export on your own computer; it needs no server. It counts the entries, computes their digest again and checks the signature with the deployment's public key, the one that verifies a compliance pack (**Public key** on a pack, or `GET /api/v1/compliance-packs/signing-keys`). Without `--public-key` it says whether the file is complete, not who wrote it. Exit `0`: it matches; `1`: something was changed, removed or added; `2`: the file cannot be read.

**The records in the database.** With `AUDIT_SEAL_ENABLED=true` on the API and the worker, TestLookup signs a checkpoint over the new audit records every hour ([Configuration](../docs/operations/configuration.md)). It is off by default. An administrator can compare all records with their checkpoints under **Admin → Security & access → Audit dashboard → Check of the audit records**, or with `testlookup audit verify`. The check runs on a worker and names each period in which a record was changed, removed or added since. It also covers settings, access, sign-in records and signatures. The API is `GET /api/v1/admin/maintenance/audit-integrity` and `POST …/audit-integrity/check` (`ADMIN`).

## Test case versions: requirement links, labels and comparing two of them

Every save of a case writes an immutable version. Since migration `0285` a version also holds the requirement links the case had at that moment (`requirement_links`: key, title and link type). Linking or unlinking a requirement does not write a version; the next save records the links as they are then, and the **History** tab shows what changed: `Requirement PAY-12 linked: verifies`. A version saved before that migration answers `null`, which means "not recorded", and is not compared; `[]` means that the case had no links.

**Labels.** A version can have one short name (at most 60 characters), for example `release 2.4`. **Add label** on a version of the **History** tab, or `PUT /api/v1/test-management/cases/{id}/history/{version}/label` with `{"label": "release 2.4"}` (`TESTER` or above). A label is set once: the same label again answers the same, another one is `409`, and an unknown version is `404`. The audit trail records it as `version_labelled` and the activity feed as `test_case.version_labelled`.

**Comparing.** **Compare two versions** on the **History** tab compares any two of the versions listed. `GET /api/v1/test-management/cases/{id}/diff?from=2&to=5` (any member of the case's project) answers the same comparison: `changes` holds one entry per field, with the steps by position (`added`, `removed`, or `changed` with the part that changed), the parameters by name and the requirement links by key. `from` may be the newer one. A change that touches a masked parameter reads `masked` and carries no value.

## Test plans: history and pinned versions

A plan answers two questions that its current state alone cannot: which definition of each case was the plan built on, and how did the plan change.

### Pinned versions

A test case added to a plan is pinned to the version the case has at that moment (`pinned_case_version` on the plan item). That holds for a case added by hand, by **Link Suite** and by **AI Create Plan**. Editing the case later does not move the pin.

The plan's table shows it in the **Pinned to** column:

| The cell reads | It means |
| --- | --- |
| `v3` | The item is pinned to v3, which is the case's current version. |
| `v3 · case now v5` | The case was edited twice since. **Update to latest** pins the item to v5. |
| `follows the case` | The item was added before pinning existed. **Pin to v5** pins it to the case's current version. |

Click the pinned version to open the steps that version had, under the row: **Steps to run (pinned v3)**. Those are the steps a tester follows, even when the case reads differently today. A result is recorded against the pinned version (`executed_case_version`); for an item that follows the case, against the case's version at that moment.

**Update all to latest (n)** appears above the table when two or more pinned items are behind their case. It asks first, and moves only pinned items: an item that follows the case is never pinned by it.

`POST /api/v1/test-management/plans/{id}/items/pin-latest` (`TESTER` or above) with `{"item_ids": [...]}` moves those items; with an empty body it moves every item of the plan, the unpinned ones included. It answers `{updated, already_current, plan_version}`. Each item that moved gets an audit entry (`test_plan_item`, `repinned`, with the version before and after), and the plan one new version. An id that is not an item of the plan refuses the whole request (`404`).

### History

Each change to what a plan is writes one immutable version: the plan's name, description, objective, status, dates, owner and tags, and its test cases in order with the version each is pinned to.

| Change | Version type |
| --- | --- |
| The plan is created (by hand or by AI) | `created` |
| A field is edited | `updated` |
| Test cases are added (one case, a suite, or several) | `items_added` |
| A test case is removed | `items_removed` |
| Items are moved to another case version | `repinned` |
| An older version is restored | `restored` |
| The plan as it stood when its history began (plans from before the upgrade) | `baseline` |

One request is one version: linking a suite of 40 cases writes one. A request that changes nothing writes none, and recording a result never does, because a result is not part of the plan's definition.

On an open plan, **History** (beside **Test cases**, with the plan's current version) lists the versions newest first: what changed in words, who changed it, an `AI` or `API` chip where the change did not come from a person, the summary, each edited field before and after, and the cases a change added, removed or moved. **Show test cases** lists the cases that version held. The list holds the newest 100 versions and, when the plan has more, a line under it says which older ones are not listed.

- `GET /api/v1/test-management/plans/{id}/history?limit=` (any member of the plan's project; `limit` 1-100, default 100): the newest versions, without their case lists.
- `GET /api/v1/test-management/plans/{id}/history/{version}`: one version with its cases, each with its title and the case's current version. A case that was deleted since has no title.

### Restoring a version

**Restore this version** on an older version first reads that version and the plan as it is, and says what will happen: which fields go back, how many test cases are added and removed, and that the results of removed cases are deleted with them. Nothing changes until **Restore**.

`POST /api/v1/test-management/plans/{id}/restore` (`TESTER` or above) with `{"version": 2, "expected_version": 6}`:

- The name, description, objective, planned dates, owner and tags go back to that version. The status and the actual dates stay as they are.
- An owner who can no longer be assigned the plan (they left the project, or their account was deactivated) is not put back. The plan keeps the owner it has, the answer carries `owner_kept: true` and the page says so.
- The test cases become that version's: cases it held are added back with the pin they had, cases added since are removed (and their results with them), and a case that stays keeps its result and returns to the pin it had in that version. A case the project no longer has is skipped and counted (`items_skipped`).
- The result is a new version (`restored`, summary `Restored from v2`), so nothing is lost: the versions in between stay in the history, and restoring one of them undoes the restore.
- A plan that already reads as that version answers `restored: false` and writes nothing. An unknown version is `404`. A stale `expected_version` is `409` with `{current_version, expected_version, message}`; the page says the plan changed and offers **Reload**.

It records `test_plan.restored` in the activity log and a `restored` entry in the audit trail.

### Editing a plan that someone else changed

`PATCH /api/v1/test-management/plans/{id}` takes an optional `expected_version`. When it is sent and the plan has changed since, the answer is `409` with the current version and nothing is written. The page sends it with a status change and, on `409`, re-reads the list and says so. A client that sends no `expected_version` is served as before.

### Adding several cases at once

`POST /api/v1/test-management/plans/{id}/items/bulk` (`TESTER` or above) with `{"test_case_ids": [...]}` (1 to 500) adds them in the order given, after the plan's last case, as one version. It answers `{added, already_in_plan, not_found, plan_version}`. An id that is not a case of the plan's project is counted in `not_found` and never named. **Link Suite** uses this route.

## Writing from a pipeline or an assistant

**From a pipeline.** `testlookup cases create`, `cases update` and `cases import` write test cases, `testlookup plans run create` starts a run of a plan, and `testlookup results record` records a result in it ([CLI](../cli/README.md#writing-test-cases)). They use the routes of the page, so the same rules hold, and a refusal ends the command with the server's reason and a code other than 0.

Give the pipeline's key only what it needs, under **Admin → Account → My API keys**:

| Scopes | What the key can do |
| --- | --- |
| `testcase:write`, `project:read` | Create, import, clone, restore and edit test cases, attach files to them, comment, link requirements and ask for a review |
| `testplan:execute`, `project:read` | Start test plan runs, record results and attach files to them |

Neither key can approve a test case, change its status, delete anything, change many cases at once, close or reopen a run, or change a plan. `project:read` is there because the commands look the project, the case and the run up first. The person who owns the key still needs the role each action asks for.

**From an AI assistant.** The MCP tools `create_draft_test_case`, `propose_test_case_edit` and `record_test_result` ask first. The assistant gets a link; a QA engineer or a role above opens it in their own browser session, sees the proposed values, and for an edit the current ones, and approves with a fresh authenticator code. Only then does the assistant's second call save it. The version is marked **AI** in **History**. If the test case or the run changed after the approval, nothing is saved ([MCP server](../mcp/README.md#test-management)).

## Test plan runs

A plan says what to test. A run is one time that it was tested: against this build, for that release. Before runs, a plan held one result per test case, and running the plan again wrote over it. Now a plan has any number of runs, and every result is kept.

The feature flag `test_plan_runs` turns runs on per project: on for a new install, off for an upgraded one ([UPGRADING.md](../UPGRADING.md)). While it is off, every route below answers `404 Test plan runs are off for this project.` and an open plan does not offer **Runs**.

### Starting a run

**Runs**, beside **Test cases** on an open plan, lists the plan's runs, newest first, with the state, the environment, the release, the build and the counts of each. **Start a run** takes a name, a release, a build and environments, all optional; without a name it is `Run 1`, `Run 2` and so on.

The run gets every test case of the plan, at the version the plan pins, or at the case's current version for an item that is not pinned. Editing the plan or a test case later does not change the run. When test cases were added to the plan since, the run says how many and offers **Add to this run**. One removed from the plan stays in the run, marked **Taken out of the plan since**.

The plan always shows its newest run. The plan's table, its counts and its **Record result** button are those of that run, so starting a run sets the plan back to "not run". The earlier runs keep their results.

### Environments

An environment is where a run is tested: `Staging`, `Chrome on Windows`, a device. A project has one list of them, each with a name and a type (development, test, staging, production, browser, device or other). **Environments**, above the list of plans, opens it (one project selected). Every member reads it; a QA lead adds, renames and deletes. A name is used once per project, whatever its capitals, and a project keeps at most 200.

Tick several environments, at most 10, and **Start a run** starts one run for each. The plan shows the last of them. A run's **Edit** can give it another environment, or none, while it is open. A renamed environment is renamed on its runs, closed ones too. After a delete, the runs that named it keep the name.

### Assigning test cases

A QA lead assigns the test cases of an open run with **Assign**: the ticked ones, one suite, or the whole run, to one person or to nobody. A person can be chosen when they are an active member of the project who may record results. The person gets one notification in the app for each assignment, however many test cases it covers. Assigning something to yourself sends none.

- **Inbox › My executions** lists the test cases of open runs that are assigned to you, first the ones without a result. Its count is how many are still to run.
- The run's list can be narrowed to the test cases assigned to you, to nobody or to one person.
- When a test case is assigned to someone else, a tester cannot record its result, and the page says whose it is. A QA engineer or a QA lead can. A test case assigned to nobody is open to every tester, as before. This holds on the plan's own **Record result** button too.
- When a member is removed from the project, their test cases in open runs are assigned to nobody.

### Recording results

Open a run and choose a test case. It opens beside the list with its objective, its preconditions and the steps of its version.

- Each step can be given **Passed**, **Failed**, **Blocked** or **Skipped**, and a note.
- The result of the test case follows from the steps: failed when a step failed, else blocked, else passed, else skipped. Choose another result to overrule it. When a step failed and the result is not **Failed**, the notes have to say why.
- **Save** records the result. **Save and next** also opens the next test case that has no result.
- A second result does not replace the first. **Results** under the form lists them all, newest first, with who recorded each one and when. The list, the counts and the plan show the newest.

When the steps of a version were not saved (a version from before version history), the test case takes a result as a whole.

### Attaching files to a result

A screenshot or a log says more than a note. While you record a result, choose **Attach files**, drop the files on the form, or paste a screenshot: they are attached when you save. For a result that is already saved, choose **Attach files** on it or drop the files there. These files are taken: images (PNG, JPG, GIF, WebP), videos (MP4, WebM), PDF, ZIP and text files (TXT, LOG, CSV, JSON, XML, HAR). One file may be 25 MB unless your administrator set another limit, and a result holds 10.

- Whoever may record the result can attach files to it, while the run is open. The person who attached a file, a QA engineer or a QA lead can remove it. A closed run keeps its files as they are.
- Every member of the project can open an image in the page and download any file. Each download is written to the settings audit log, with who and when.
- When a malware scanner is set up, a file is checked before it is stored, and one it refuses is not attached. Without a scanner the file is marked **Not scanned**.
- The files stay as long as the result does. The test case's **Timeline** lists them with the result, and you can download them there too.

### Defects from a failed result

A failed result has **Create defect**. The form starts with the test case, the run, the release, the build and the environment, the steps with their results, the notes and the names of the attached files. Change what you like, and choose a severity.

- A P2 or P3 defect from a QA engineer or a role above is created at once. A P0 or P1 defect, one that goes to Jira, and every defect from a tester waits for a QA lead under **Inbox › Approvals**.
- **File it in Jira too** creates the Jira issue when the QA lead approves. It goes to the project's own Jira project. Without Jira, or when the project has no Jira project, the form says so and the box is not there.
- **Link a defect** puts a defect that is already open on the result, for example when the same test case fails again in the next run. Defects of the same test case come first. The person who linked a defect, a QA engineer or a QA lead can take it off again; the defect itself stays.
- The defect is shown on the result and in the test case's **Timeline**. On the **Defects** page it shows the suite of the test case and a link to the test plan run, and it counts for the run's release.

A defect can be created and linked after the run is closed.

### Closing and reopening

**Close run** makes the results read-only. It says first how many test cases have no result. A closed run takes no result, no edit and no new test case; to go on, start a new run. A QA lead can **Reopen** it with a reason of at least 3 characters, which the audit trail keeps. A run without any result can be deleted; one with results can only be closed.

### The run report

**Report**, beside **Test cases** on a run, shows how the run went, while it is open and after it is closed:

- **Test cases left to run**, a chart from the start of the run to now, or to its closing. A test case leaves the line with its first result; recording it again does not bring it back.
- **Failed and blocked**: those test cases with their notes, who recorded them and when. A click opens the test case. At most 200 are listed, and the section says how many there are.
- **By suite**, **By tester** and **By environment**: the same counts, split. A tester's row has the test cases assigned to them, how many of those are still to run, and what they recorded. **By environment** lists the runs that were started together.

**Export results** downloads this run as Excel or CSV, one row per result.

### Test plan runs and the release gate

A run that names a release is shown on that release's gate, under **Test plan runs**. Only the newest run of each plan and environment is shown there: a second round answers for the first. By default the runs are information and change no verdict. An administrator can make them count in the gate policy; see [Release gates](release-gates.md#test-plan-runs-in-a-releases-verdict).

| Call | Who | What it does |
| --- | --- | --- |
| `GET /api/v1/test-management/plans/{id}/runs` | any member | The plan's runs, newest first, with their counts. |
| `POST /api/v1/test-management/plans/{id}/runs` | `TESTER` or above | Starts one: optionally `name`, `release_id`, `build`. With `environment_ids` (at most 10) it starts one for each. The answer is the last run started; `started` lists the ids of all of them. |
| `GET /api/v1/test-management/plan-runs/{id}` | any member | One run. `new_cases` is how many test cases the plan has that the run does not. |
| `PATCH /api/v1/test-management/plan-runs/{id}` | `TESTER` or above | Changes the name, the release, the build or the environment (`environment_id`) of an open run. |
| `POST /api/v1/test-management/plan-runs/{id}/add-new-cases` | `TESTER` or above | Adds the test cases the plan gained since. |
| `POST /api/v1/test-management/plan-runs/{id}/close` | `TESTER` or above | Closes it. |
| `POST /api/v1/test-management/plan-runs/{id}/reopen` | `QA_LEAD` or above, or a release, project or product manager | Opens it again; the body is `{"reason": "…"}`. |
| `DELETE /api/v1/test-management/plan-runs/{id}` | `TESTER` or above | Deletes a run that has no result. |
| `GET /api/v1/test-management/plan-runs/{id}/assign-options` | `QA_LEAD` or above | The people who can be assigned, and the run's suites. |
| `POST /api/v1/test-management/plan-runs/{id}/assign` | `QA_LEAD` or above | Assigns test cases: `assignee_id` (`null` for nobody) and `scope`, which is `run`, `suite` with `suite_name`, or `cases` with at most 1,000 `run_item_ids`. |
| `GET /api/v1/test-management/plan-runs/{id}/report` | any member | The run report. |
| `POST /api/v1/test-management/plan-runs/{id}/results/{result}/files` | `TESTER` or above | Attaches one file (multipart, field `file`) to a result. |
| `GET /api/v1/test-management/plan-runs/{id}/files/{file}` | any member | Downloads it. |
| `DELETE /api/v1/test-management/plan-runs/{id}/files/{file}` | whoever attached it, or `QA_ENGINEER` or above | Removes it. |
| `GET /api/v1/test-management/plan-runs/{id}/results/{result}/defect-draft` | `TESTER` or above | What **Create defect** starts with. |
| `POST /api/v1/test-management/plan-runs/{id}/results/{result}/defects` | `TESTER` or above | Creates a defect: `title`, `severity` (`P0` to `P3`), and optionally `description`, `component` and `file_in_jira`. |
| `GET /api/v1/test-management/plan-runs/{id}/results/{result}/linkable-defects` | any member | Open defects to link, by `search` in the title or the Jira key; at most 20. |
| `POST /api/v1/test-management/plan-runs/{id}/results/{result}/defects/link` | `TESTER` or above | Links one: `{"defect_id": "…"}`. |
| `DELETE /api/v1/test-management/plan-runs/{id}/results/{result}/defects/{defect}` | whoever linked it, or `QA_ENGINEER` or above | Takes it off the result. |
| `GET /api/v1/test-management/my-executions` | any member | The test cases of open runs assigned to the caller, paged; `project_id` and `to_do` narrow them. |
| `GET /api/v1/test-management/environments?project_id=` | any member | The project's environments, each with how many runs name it. |
| `POST /api/v1/test-management/environments`, `PATCH` and `DELETE …/environments/{id}` | `QA_LEAD` or above | Adds one, changes its name or type, deletes it. |
| `GET /api/v1/test-management/plan-runs/{id}/items` | any member | Its test cases, paged; `status`, `search` and `assigned_to` (`me`, `none` or a user id) narrow them. |
| `GET /api/v1/test-management/plan-runs/{id}/items/{item}` | any member | One test case with its steps and its newest 100 results. |
| `POST /api/v1/test-management/plan-runs/{id}/items/{item}/results` | `TESTER` or above, or a product manager | Records a result: `status`, `notes`, `duration_minutes`, and `steps`, a list of `{"step_number": 1, "status": "passed", "note": "…"}`. With steps, `status` can be left out. |

`PATCH /api/v1/test-management/plans/{id}/items/{item}/execute` still records a result for a whole test case, and adds it to the plan's newest run. When that run is closed, it answers `409`.

The activity feed shows `test_plan_run.created`, `test_plan_run.assigned`, `test_plan_run.closed`, `test_plan_run.reopened` and `test_plan_run.result_recorded`. A case's **Timeline** opens the run that a result belongs to.

## Test strategies: versions and approval

A strategy has a version number that goes up by one with each change, and a **label** (`version_label`), a free-text display name.

Each change writes one immutable version holding the whole document, the label and the status: `created` (generated by AI), `updated`, `status_changed`, `approved`, `restored`, and `baseline` for a strategy from before the upgrade as it stood when its history began. An edit that changes nothing writes none.

**Approval.** Setting the status to `approved` needs a QA lead of the project and records who approved, when, and which version (`approved_version`, `approved_by_id`, `approved_at`; the read adds `approved_by_name`). The record stays when the strategy is edited later or its status moves on. `changed_since_approval` then reads `true` if the text differs from the approved version's; a new label or status alone does not count. The header on the **Strategy** tab and the Word and PDF exports print the approval and say when the text has changed since. Approvals given before the upgrade were not recorded, and the page and the exports say so.

- `GET /api/v1/test-management/strategies/{id}/history?limit=` (any member of the strategy's project; `limit` 1-100, default 100): the newest versions, newest first.
- `POST /api/v1/test-management/strategies/{id}/restore` (`TESTER` or above) with `{"version": 2, "expected_version": 6}`: the text of that version as a new version (`restored`). The status, the label and the approval record stay. A strategy that already reads as that version answers `restored: false` and writes nothing; an unknown version is `404`.
- `PUT /api/v1/test-management/strategies/{id}` takes an optional `expected_version`. When it is sent and the strategy has changed since, the answer is `409` with the current version and nothing is written, so an approval is never given to a text the approver has not seen. The page sends it with a status change.

The activity feed shows `test_strategy.versioned` for each version. To write the first version of every existing strategy at once, see the backfill in [UPGRADING.md](../UPGRADING.md).

## Baselines: freezing the test cases of a release

A baseline is a named set of test cases, each at the version it had when the baseline was made. Editing a case later writes a new version of the case and does not touch the baseline. The feature flag `test_baselines` turns baselines on per project: on for a new install, off for an upgraded one ([UPGRADING.md](../UPGRADING.md)). While it is off, every route below answers `404 Baselines are off for this project.`

**Making one** needs `QA_ENGINEER` or above. The source is one of:

- `filter`: the test cases the case list's filters select (`status`, `test_type`, `priority` as lists; `search`, `automation`, `requirement`), each at its current version. Without a `status`, deprecated and archived cases are left out, as on the list. The page starts with Approved and Active.
- `suite`: the same, for one suite (`suite_name`).
- `plan`: every test case of a test plan (`plan_id`), at the version the plan pins, or at the current version for an item that is not pinned. No filter goes with a plan.

A name is unique in its project, whatever its letter case (`409`). A selection with no test case and one with more than 20,000 are refused (`422`). A case from before version history gets its first version at that moment (`change_type: baseline`), so its text can be read later.

**It cannot be edited.** To correct a baseline, make a new one with `supersedes_id` (**Replace**): the old one stays readable and is shown as replaced. A baseline is replaced once; a second replacement is `409`. Deleting one needs a QA lead and a reason of at least 3 characters.

**Content digest.** Each baseline stores the SHA-256 of its sorted `case id:version` lines, joined by newlines. Every read of a baseline computes it again from the stored rows (`digest_matches`), and the page shows a warning when they differ.

| Call | Who | What it does |
| --- | --- | --- |
| `GET /api/v1/test-management/baselines?project_id=` | any member | The project's baselines, newest first. |
| `POST /api/v1/test-management/baselines/preview` | `QA_ENGINEER` or above | How many test cases a source selects now, by status. Writes nothing. |
| `POST /api/v1/test-management/baselines` | `QA_ENGINEER` or above | Makes one: `project_id`, `name`, `source`, and optionally `description`, `release_id`, `supersedes_id`. |
| `GET /api/v1/test-management/baselines/{id}` | any member | One baseline, with how many of its test cases are `unchanged`, `changed`, `retired` (deprecated or archived) or `missing` (no longer in the project). |
| `GET /api/v1/test-management/baselines/{id}/items` | any member | Its test cases, paged; `search` and `state` narrow them. |
| `GET /api/v1/test-management/baselines/compare?from=&to=` | any member | What was `added`, `removed` or `changed` from one to the other, with the counts; `change` picks one kind. Both must be in the same project. |
| `GET /api/v1/test-management/baselines/{id}/export?format=csv\|xlsx\|json` | any member | Its test cases as a file. The download is recorded in the settings audit log. |
| `DELETE /api/v1/test-management/baselines/{id}` | `QA_LEAD` or above | Deletes it; the body is `{"reason": "…"}`. |

`GET /api/v1/test-management/cases/{id}/diff?from=&to=` gives the difference of one changed case; the page shows it under **Show changes**. The activity feed shows `baseline.created`, `baseline.superseded` and `baseline.deleted`.

## Electronic signatures

A project can require a person to sign its test management decisions. A signature is the person's password or authenticator code, entered again at that moment, with what the signature means: **Reviewed**, **Approved** or **Verified**. Turn it on in the project's **Edit** on **Projects** with **Require an electronic signature on test management decisions** (`QA_LEAD` or higher; `require_electronic_signatures` in `PUT /api/v1/projects/{id}`). It is **off** by default for every project. An API key or a connected assistant cannot change it.

| Decision | Signed on |
| --- | --- |
| A test case approved or rejected, from **Approvals**, the **Lifecycle** tab, the **Details** toolbar or **Inbox › Approvals** | The version shown, as the decision saved it |
| A generated draft or a pull request draft rejected | The draft as it was generated |
| A strategy approved | The version shown, as the approval saved it |
| A baseline created | Its test cases and their versions, as they were counted in the form |
| A test plan run closed | Every result recorded in the run, with its steps and notes |

Other changes are not signed: editing, requesting changes, making a case Active, reopening a run. **Turn on "Require review before a test case becomes Active" as well** when a test case must not become Active without a signed approval. With review off, a Draft can be made Active without any approval.

- **Who can sign.** The person who makes the decision, with the role the decision needs anyway. Someone who signs in through an identity provider needs a password in TestLookup, or an authenticator app set up on their TestLookup account; otherwise the request is refused with `409` and says so. An API key and a connected assistant cannot sign, so they cannot make these decisions in a project that requires signatures (`403`).
- **A wrong password or code** is refused with `400` and changes nothing. It counts toward the same lockout as a failed sign-in: a locked account gets `429` until the lock ends.
- **The content changed since the form was opened.** The request is refused with `409`, the page reads it again, and the person signs what is there now. This holds for a new version of a case or a strategy, for test cases that joined or left a baseline's selection, and for results recorded in a run.
- **The setting is off.** Nothing asks for a signature. A request that carries one is still checked and recorded.

**Where signatures are shown.** In the case's **History** tab, on the strategy, on the baseline and on the run: who signed, the meaning, the version, when, and with what. Exports have them too: the Word and PDF files of a strategy, the version history of a case (column **Signatures**), and the Excel (sheet **Signatures**) and JSON files of a baseline and of a plan's results.

**Content digest.** A signature stores a SHA-256 of what was signed, read back from the database. Every read of the signatures computes it again (`content_matches`). When the two differ, the page shows a warning under the signature. For a run, only the newest signature of a closed run is compared: a run that was reopened is expected to change.

Signatures are never edited or deleted by the application, except when the project's data retention policy deletes audit records of that age. They stay when the item they are on is deleted. With `AUDIT_SEAL_ENABLED` the table `test_signatures` is sealed like the audit tables, and `python scripts/verify_audit_seal.py` reports a signature that was changed or removed in the database ([configuration](../docs/operations/configuration.md)). An administrator can also have the database refuse such changes to signatures, audit records and saved versions ([protection](../docs/operations/audit-protection.md)). A project archive does not carry signatures.

| Request | Who | What it does |
| --- | --- | --- |
| `GET /api/v1/test-management/{cases, strategies, baselines, plan-runs}/{id}/signatures` | any member | The item's signatures, newest first (`limit`, at most 200). |
| `GET /api/v1/test-management/plan-runs/{id}/sign-off` | any member | What closing the run now would sign: its counts and `content_digest`. |

To sign with the API, a person's own session sends `signature: {"meaning", "method": "password" or "totp", "proof"}` with the decision, and what they read: `expected_version` for a case or a strategy, `expected_digest` for a baseline (from the preview) or a run (from `sign-off`). Without a signature a project that requires one answers `403` with `{"code": "signature_required", "message": …}`.

## When a test case last ran

A test case's last run is its newest result, whether someone recorded it in a test plan or an automated run reported it. The same answer is shown everywhere: **Last run** in the **Cases** list and in a suite's test cases, **Last Executed** in the open test case, **Last Execution Status** in the exports, and **Authored cases never executed** under the list.

- **Test plans.** Every result recorded in a run of a plan counts, and so does a result recorded on a plan before plans had runs. Taking the test case out of the plan later does not remove its last run.
- **Automation.** The results of the automated test the case is linked to count. When an automated run is deleted, for example because it is older than the retention period, the test case shows its next newest result.
- **Skipped is not a run**, in a plan or in automation, because nobody learned whether the test case passes. A test case with only skipped results shows "—" and stays under **Authored cases never executed**. A skipped result after a failed one leaves the last run at failed. **Blocked** is a run: someone started the test case and could not finish it.
- **Authored cases never executed** lists the test cases that have no result and are not linked to an observed test. Deprecated and archived ones are left out.

When an authored test case is also automated, **Open latest automated result** opens the newest result of its automated test, a skipped one included, even when the last run is a newer result from a test plan. An observed test that nobody has promoted has automated results only, and its row shows the newest one, skipped or not.

Recording a result does not change the test case: its version and its "updated" time stay as they are, and someone who is editing it can still save. In the API the two fields are `last_executed_at` and `last_execution_status` (`PASSED`, `FAILED`, `BLOCKED`, `BROKEN` or `UNKNOWN`); both are `null` for a test case that never ran.

## The case timeline

`GET /api/v1/test-management/cases/{id}/timeline?kinds=&cursor=&limit=` (any member of the case's project; `limit` 1-100, default 50) merges eight kinds: `version`, `review_requested`, `review_decided`, `comment`, `plan_execution` (every execution from the audit trail, not just the latest), `automated_execution` and `defect` (through the case's automation identity, in its project only; never `test_case_history`, which has no project column), and `requirement` (the link / unlink activity entries). It is keyset-paged newest first: `next_cursor` continues it and is valid for that case only (`422` otherwise); one bounded statement per kind.

## Requirements

A requirement has a key, and if somebody gave it one a title, a description and a link. Test cases link to it, and the results of closed test plan runs say whether it is verified. All of it is behind the **`test_case_requirement_traceability`** flag (migrations `0229` and `0310`): **on for a new installation, off for an upgraded one**. Turn it on with `PATCH /api/v1/feature-flags/test_case_requirement_traceability` or in **Admin → System → Feature flags**; while it is off every route below answers `404 Requirement traceability is off for this project.` and the page shows nothing of it. The page is described in the in-app guide under **Test management › Requirements**.

### Links

- `GET` / `POST /api/v1/test-management/cases/{id}/requirements` and `DELETE …/requirements/{requirement_link_id}` (writes `TESTER`; a deprecated or archived case is `409 Reinstate it to edit it`, a retired requirement `409` with its key). A key is 1-200 characters without control characters, stored as typed beside its normalised form (one pair of surrounding brackets dropped, whitespace collapsed, upper-cased; unique per case). Each link and unlink records `test_case.requirement_linked` / `_unlinked` in the activity feed and a `requirement_linked` / `requirement_unlinked` row in the audit trail. Links do not bump the case version; each saved version records the links of that moment.
- The first link of a key makes its record. The last one removed takes the record away again, unless somebody edited it or added it by hand.

### Records

- `GET /api/v1/test-management/requirements?project_id=&status=active|retired&q=&page=&size=` lists the records by key, `GET …/requirements/{id}` reads one (every member of the project).
- `POST …/requirements` (`project_id`, `key`, and optionally `title`, `description`, `external_url`), `PATCH …/requirements/{id}` (`title`, `description`, `external_url`, `status`) and `DELETE …/requirements/{id}` need the permission `requirement.write`: `QA_LEAD`, `PRODUCT_MANAGER` or `ADMIN`. A key the project has already is `409`, except one that only a test case's link brought in: adding it gives that record your title, description and link; so is deleting a requirement that a test case links. `external_url` must be an `http` or `https` address. Each write leaves an audit row with the old and the new values.
- `status: retired` keeps the links and leaves the requirement out of every count, and no test case can link it until it is restored.

### The matrix

`GET /api/v1/test-management/traceability/matrix?project_id=` (every member) pages the requirements with their test cases (at most 100 requirements a page, 50 test cases each; the counts are of all of them). Filters: `release_id`, `baseline_id`, `coverage`, `result`, `q`, and `key` for one requirement. `summary` counts every requirement, whatever the filters.

- `coverage` is what the links say: `verified` (a `verifies` link from a case that is not deprecated or archived), `partly_verified`, `related_only`, `no_link`.
- `result` is what closed test plan runs say about the cases that cover the requirement: `failed`, `blocked`, `verified` (a case that verifies it passed, and none failed or is blocked), `partly_verified`, `not_run`, `not_covered`. Each case counts with its newest passed, failed or blocked result. A skipped case, an open run and an automated result say nothing here.
- `release_id` counts only the runs of that release. With a release or a baseline a case counts once per environment, and the worst environment decides.
- `baseline_id` takes the links that were frozen with the baseline and only results recorded on the frozen versions. For a baseline from before migration `0310` the links are those of the frozen case versions; `cases_without_recorded_links` counts the versions that recorded none.
- With test plan runs off for the project, `results.measured` is `false`, `result` is `null`, and the coverage is as before.

### Looking keys up in a tracker

`GET` / `PUT /api/v1/test-management/traceability/look-up` reads and sets where a project's keys are looked up (`jira`, `github`, `gitlab` or `null`), and `POST` looks them up again now (`202`). Changing it needs `requirement.write`. It uses the connection the project already has: Jira with the project's Jira project key, GitHub or GitLab with the project's own integration. A tracker that is not connected is `409` with the reason.

A key that names an issue there gets the issue's title, status and address: `PAY-12` in the bound Jira project; `#12`, `GH-12` or `owner/repo#12` in the repository; `#12`, `GL-12` or `group/project#12` in the GitLab project. Any other key is left alone. The keys are looked up when the setting changes and then hourly, each at most once in 24 hours, 200 a run with a pause between two requests. When the tracker asks for fewer requests or refuses the sign-in, the run stops and the page says why. A title somebody typed is shown instead of the tracker's. Nothing is sent to the tracker but the request for the issue, and nothing at all in offline mode.

### Known keys and gaps

The known keys of a project are its records, its links' keys, its generation batches' `requirement_coverage` ids and its active knowledge chunks' extracted `requirement_id`s, without the retired ones (each source capped at 5,000 distinct keys; beyond that the counts are lower bounds and say so). `GET /api/v1/test-management/traceability/gaps?project_id=` pages the gaps (`no_link`, `related_only`, `partly_verified`) and lists the approved / active cases that link nothing; the health answer carries the same summary, which the **Requirement coverage** card shows as **Requirements covered**. Links and results can be exported as a file (see [History, plan results and requirement links as files](#history-plan-results-and-requirement-links-as-files)).

## Editing a suite

`PATCH /api/v1/suites/{id}` (`QA_ENGINEER`, unchanged) is now reachable from the UI (**Suites** row **Edit**, and **Edit suite** on the suite page). A change records `suite.updated` with the fields that changed. A rename copies an explicit suite owner to the new name when it has none (owners are keyed by suite name, and the old name keeps its row), and a run that still reports the old name creates a suite of that name again for tests new to the project: rename the suite in the reporters' configuration as well. A first-class suite no run has reported yet is listed on **Test cases → Suites** as **Empty** (one project, no release filter; never the default suite).

## Ownership: who gets the failure?

Two layers decide the owner of anything that fails:

1. **Suite owners** — set per suite on **Test cases → Suites** (`QA_LEAD`). A suite with no owner falls back to the project's default QA lead.
2. **Ownership rules** (**Admin → Project → Ownership**, `/ownership`, `QA_LEAD`) — pattern rules mapping tests to a service and team by **Suite Name**, **Component / Class**, **Package**, **Full Path** or **Feature / Epic Label**, with glob patterns and a priority (higher first). **Import CODEOWNERS** (paste it, or fetch it from GitHub) creates path rules and replaces the previously imported ones.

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
