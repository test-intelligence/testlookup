# Manage test cases

Main source: for what each control on **Test cases** does, the in-app guide's [Test management](../../../../frontend/src/content/guide/test-management.md) page (`/docs/test-management` on your instance); for the rules, file formats and API, the operator guide's [test-management.md](../../../../user-guide/test-management.md). This guide is the tutorial: one pass through the job, with screenshots.

This guide is for the people who keep a team's test cases: testers who write and run them, QA engineers who review them, and QA leads who decide the rules. TestLookup is an open-source software test intelligence product. It collects the results of your automated tests, and it also holds the test cases your team writes by hand. This guide covers both kinds of test case and how they relate, the **Test cases** page, writing and editing a case, the review lifecycle, versions, import and export, test plans with manual results, requirement keys, ownership, and what each role can do.

![The review lifecycle of a test case when a project requires review: Draft, Review requested, Under review, Approved and Active, with the role that makes each move, and Rejected and Needs update on the side. Request changes sends a case under review back to Draft. A QA lead or administrator can deprecate or archive a case with a reason, and either one can return to Draft.](../diagrams/test-case-management.webp)

*The nine states of an authored test case and who moves a case between them.*

## What you need

| Part | Role | Flag or setting | Model or outside service |
|---|---|---|---|
| Read every page and tab named here, export cases | Any project member, `VIEWER` included | None | None |
| Write, edit, comment, import, request review, make active, bulk edit | `TESTER` | `test_case_lifecycle_v2`, on for every install | None |
| Create a plan, link a suite to it, record a manual result | `TESTER` | None | None |
| Claim and decide a review, promote an observed test, mark duplicates | `QA_ENGINEER` | None | None |
| Deprecate, archive, reinstate, set a suite owner, turn review on for a project | `QA_LEAD` | **Require review before a test case becomes Active**, off for every project | None |
| Requirement keys on a case | `TESTER` to add or remove | `test_case_requirement_traceability`: on for a new install, off for an upgraded install | None |
| Add, edit, retire and restore requirements, choose the tracker to look them up in | `QA_LEAD` or `PRODUCT_MANAGER` | The same flag. Results also need `test_plan_runs` | Jira, GitHub or GitLab, only for the look-up |
| Folders: add, rename, move and fill them | `TESTER`. Deleting a folder and making folders from the suites: `QA_ENGINEER` | `test_case_folders`: on for a new install, off for an upgraded install | None |
| The project's own fields, and templates for new test cases | Fields: `QA_LEAD`. Templates: `QA_ENGINEER`. Filling in a field: `TESTER` | `test_case_custom_fields`: on for a new install, off for an upgraded install | None |
| Shared steps | Adding, changing and deleting them: `QA_ENGINEER`. Using them in a test case: `TESTER` | `test_case_shared_steps`: on for a new install, off for an upgraded install | None |
| Files on test cases | `TESTER` | `test_case_files`: on for a new install, off for an upgraded install | Object storage, as for test results |
| **AI Generate**, **Run AI Review** | `TESTER` | None | A language model your instance can reach |
| Generate from documents, **AI Create Plan**, **Generate Strategy** | `QA_ENGINEER` | Documents need `knowledge_rag`, off by default | A language model |

- **The role in force is the lower of two.** Where your role on the instance and your role in the case's project differ, the lower one decides. An instance administrator is not lowered. The job roles (Release Manager, Project Manager, Product Manager, Developer) count as `VIEWER` here.
- **One project must be selected** for every write. In **All Projects** the page is read-only.
- **No model is needed** for anything except the AI actions in the table. A default install has no model for them to call until an administrator configures one. See the [AI and LLM setup guide](ai-and-llm-setup.md).

## How it works

### Two kinds of test case

| | Observed test | Authored test case |
|---|---|---|
| Comes from | Your runs. Ingestion creates it. You cannot create one by hand | A person, an import, an AI draft, or a promoted observed test |
| Identity | A fingerprint of its class name and test name | Its own id. Both rows show a `TC-` id in the list; the **AUTO** badge marks the observed one |
| Has | Run history, pass rate, flaky score, a suite | Steps, expected results, an owner, a status, versions, reviews, plan results |
| Where | **Suites** (`/suites`) and an observed test's page | **Test cases** (`/test-management`) |
| Status | Always shown as Active, with an **AUTO** badge | One of nine lifecycle states |

The **Cases** list shows both when **Automation tests** is ticked, which is the default.

**How the two are linked.** An authored case gets a fingerprint from its title alone. It is set when the case is created and does not change when you rename the case. An observed test gets one from its class name and its test name. So the two match by themselves only when the automated test reports no class name and its name is exactly the case's title. When they match, the case's **Last run** column shows the automated result, and the list shows one row, not two. In every other case you link them with **Promote** on the observed test (`QA_ENGINEER`):

- If exactly one authored case in the project has the same fingerprint, the two are linked and nothing else changes.
- Otherwise a new Draft is created with the test's name as its title, type `automation`, marked automated, and the test's fingerprint.
- Promotion is refused when the test is already promoted, when several authored cases share the fingerprint, when the one matching case is deprecated or archived, or when it is already linked to another observed test.

There is no screen that links an observed test to an authored case with a different title. Promote first, then edit the new Draft: its fingerprint, and so its link, stays.

### The lifecycle

An authored case is in one of nine states: `draft`, `review_requested`, `under_review`, `approved`, `active`, `rejected`, `needs_update`, `deprecated`, `archived`. Thirteen actions move it, and the server checks each one.

| Action (button) | From | Who |
|---|---|---|
| **Request review** | Draft, Rejected. Also Approved or Active once edited after approval | `TESTER` |
| **Withdraw review** | Review requested | The author, or a QA lead |
| **Claim review** | Review requested | `QA_ENGINEER` |
| **Unclaim** | Under review | The reviewer who claimed it, or a QA lead |
| **Approve** | Under review | The reviewer who claimed it. Not the author, unless the author is a QA lead or administrator (**Approve my case…**, with a reason). The page asks for review notes. The API does not require them |
| **Reject**, **Request changes** | Under review | The reviewer who claimed it. The page asks for review notes. The API does not require them |
| **Make active** | Approved. With review off: also Draft and Needs update | `TESTER` |
| **Needs update…** | Approved, Active | `TESTER`, with a reason |
| **Back to draft** | Rejected, Needs update. With review off: also Active | `TESTER` |
| **Deprecate…** | Draft, Rejected, Approved, Active, Needs update | `QA_LEAD`, with a reason |
| **Archive…** | Deprecated | `QA_LEAD`, with a reason |
| **Reinstate…** | Deprecated, Archived. The case returns to Draft | `QA_LEAD`, with a reason |

Each project decides whether a case needs an approved review before it becomes Active. The setting is **Require review before a test case becomes Active** in **Projects**, **Edit** (`QA_LEAD`). It is off for every project until someone turns it on.

- **Off:** a case moves straight between Draft and Active. **Request review** is still there for a team that wants a second reader on one case.
- **On:** a Draft reaches Active only through a review.

With either setting, a QA engineer cannot approve a case they wrote. A QA lead or administrator who wrote the case can approve it themselves with a reason (**Approve my case…**), from Review requested or from a review they claimed.

Three more rules:

- **Editing never changes the status.** An Active case stays Active when you edit it.
- **With review on, editing the steps, the overall expected result or the preconditions of an Approved or Active case marks it "edited after approval".** The case keeps its status, and **Request review** sends the new definition to a reviewer. Editing only the title, tags, priority, owner or suite marks nothing.
- **Every save and every move writes a new version.** A case that was created, sent to review, claimed, approved and made active is at version 5.

## 1. Read the Test cases page

Open **Test cases** in the sidebar. It has four tabs and a **More** menu.

| Tab | What it holds |
|---|---|
| **Cases** | The list, the health banner, filters, views, **Export**, **Import**, **AI Generate**, **New test case** |
| **Suites** | A card for each suite: executions, authored cases, passed, failed, pass rate, runs, the suite owner, and a review chip for its latest run |
| **Plans** | Test plans and their results |
| **Approvals** | Authored cases waiting for review |
| **More** | **Strategy**, **Duplicates**, **Audit log**, **Knowledge** |

![The Cases tab filtered to one suite: the Library health banner, the filter bar, the views row, three authored cases in Under review, Review and Active, and one observed test with the AUTO badge and a Promote button](images/test-case-management-cases-list.png)

*The Cases tab for one suite, as a QA engineer. The last row is an observed test.*

**Columns.** **Test case** shows the title, the `TC-` id, the priority as P0 to P3 (P0 is critical), **Manual** or **Automated**, the type, the suite and the tags. **Status** shows the lifecycle state. A case in Review requested reads **Review**. **Owner** is the assignee, or the author when nobody is assigned. **Last run** is the newest result of the case, recorded in a test plan or reported by its linked automated test. A skipped result is not a run.

**Filters.** The bar holds the search (title, description, tags, id, and requirement key when the flag is on), **Automation tests**, and **Status**, **Type** and **Priority** (several values each), **Suite** and **Owner** (one each). Filters are kept in the page address, for example `?status=active&priority=critical,high`, so a bookmark or a link opens the same list. When a filter can only be answered from authored cases, the observed tests are left out and a line under the bar says so. Deprecated and archived cases are hidden until you pick those statuses.

**Views.** **My drafts**, **My P0/P1**, **Unautomated** and **AI drafts** apply a set of filters in one click. **Save view** stores the current filters under a name, for you or for every member of the project.

**Your own fields.** A QA lead adds fields in **Admin → Project → Test case fields**: text, number, date, single choice, multiple choice or person, optional or required, up to 30 per project. They appear in the forms, on the test case and in its history. **Fields** above the list filters by them, and the exports with all fields and the import have a column for each one. On the same page a QA engineer adds templates. **New test case** then has a **Template** list, and choosing one fills in the type, priority, steps, tags and fields.

**Shared steps.** Steps that many test cases need, such as logging in, are kept once in **More**, **Shared steps**. **Add shared steps** in the form of a test case puts them among its steps. When the shared steps change, their page lists the test cases that have an older version, and you choose which ones to update. Each update is a new version of that test case.

**Files.** A test case can hold up to 10 files, such as a screenshot or a data file. They are kept with each saved version and shown to the person who runs the test case. Exports do not contain them.

**Folders.** The **Folders** button opens the project's folder tree beside the list. Choose a folder to list the cases in it and below it, and drag cases onto a folder to move them. A case is in one folder at most, folders go six levels deep, and suites stay as they are. **Create from suites** makes the first folders from the suites or feature areas you already have, and shows the result before it saves. Moving a case is audited and saves no new version.

**Insights.** The **Insights** link at the right end of the health banner opens a section under it with the health score and its parts, the review queue, strategy gaps, recent activity, automation coverage and requirement coverage.

**Under the list.** Three counters: **Authored cases never executed**, **Authored cases whose automation vanished**, and **Unconfirmed automation retirements**. The first counts cases that have no result yet, from a test plan or from automation, and no promoted observed test.

**Bulk edit.** Tick cases (the header box ticks the page) and a bar opens above the list. Choose **Change status**, **Owner**, **Priority**, **Add tags**, **Remove tags**, **Move to suite**, **Move to folder** or **Set a field**, then **Apply**. **Ctrl+E** (**⌘E** on a Mac) opens the bar. Each case is changed on its own, with its own version and audit entry, and the bar reports the result, for example `7 changed` or `2 changed · 1 skipped` with the reason for each skipped case. One request takes up to 200 cases. **Deprecate**, **Archive** and **Reinstate** are offered only to QA leads and administrators. Changing the page, a filter or the view clears the selection.

## 2. Write and edit a case

Press **New test case** (`TESTER`). The form opens in the page.

| Field | Notes |
|---|---|
| **Title** | Required, 3 to 500 characters |
| **Test Type** | Functional, Integration, E2e, Regression, Smoke, Performance, Security, Usability, Accessibility, Api |
| **Priority** | Critical, High, Medium, Low |
| **Assignee (optional)** | A member of the project. This is the case's owner |
| **Feature Area**, **Suite Name** | Free text. A new suite name creates the suite |
| **Objective**, **Preconditions** | Free text |
| **Test Steps** | **Add Step** adds a row with **Action** and **Expected result**. The expected result of a step is optional |
| **Overall Expected Result**, **Test Data** | Free text |
| **Estimated Duration (min)** | A number |

**Create Test Case** saves the case as a Draft at version 1 and shows "Test case created". The short form has no severity field and saves the severity as Medium. Choose one of the five severities in **Edit**.

Click a case to open it beside the list. It has seven tabs: **Details**, **Timeline**, **Lifecycle**, **History**, **Reviews**, **Comments** and **AI Review**.

![The Details tab of an active case: the Request review and Needs update buttons, the Edited after approval note, objective, preconditions, four steps with expected results, test data, and one requirement key](images/test-case-management-case-details.png)

*A case that was edited after it was approved, in a project that requires review.*

**Edit** in **Details** opens the full form. It adds the fields the short form does not have: **Description**, **Parameters** (a value can be masked, and a masked value is never shown again), **Severity** (Blocker, Critical, Major, Minor, Trivial), **Tags**, **Owner**, **Automated**, **Automation status** (Not automated, In progress, Automated, Broken) and **Change summary (optional)**. **Save changes** sends only what you changed and saves a new version. A step with no action is dropped.

**Clone** beside **Edit** copies the case into a new Draft, which says what it was cloned from. The owner, the requirement links and the results are not copied. A test plan has **Clone** too.

If someone else saved the case after you opened it, nothing is overwritten. The form says who changed what, and you choose **Reload theirs** or **Keep editing**. Deprecated and archived cases cannot be edited until a QA lead reinstates them.

The other tabs:

- **Timeline** lists everything that happened to the case, newest first: versions, review requests and decisions, comments, plan results, runs of the linked automated test, defects raised on those runs, and requirement links. The chips **All**, **Changes**, **Reviews**, **Comments**, **Executions** and **Defects** narrow it.
- **History** lists the newest 100 versions with who saved it and what changed, field by field. **Compare with current** shows the difference. **Restore this version** (`TESTER`) saves that version's content as a new version. The status and the owner are not restored, and no version is removed.
- **Lifecycle** shows the current state and all thirteen actions. A disabled action says why. Some labels differ from the buttons: **Activate** is Make active, **Revise** is Back to draft, **Flag stale** is Needs update. Claim, Unclaim, Approve, Reject and Request changes are here, on **Approvals** and in **Inbox**, not on the **Details** toolbar.
- **Comments** takes `@username` mentions of project members. A mention sends a notification in the app only, never by email.
- **AI Review** asks a model to score the case. Its result is stored as advice and never counts as a human review.

## 3. Review a case

This section applies when the project requires review, or when someone asks for a review anyway.

1. **Ask for the review.** As a tester, open the case and press **Request review**, or select several cases and use **Change status**, **Request review**. The status becomes Review requested.
2. **Find the queue.** Reviewers see the case in two places: the **Approvals** tab of **Test cases**, and **Inbox**, **Approvals**, **Test cases**. Each row shows the priority, the review state (**Requested** or **Claimed**) and the date.
3. **Claim it.** As a QA engineer or higher, press **Claim review**. The status becomes Under review and the row now offers **Unclaim**, **Approve**, **Reject** and **Request changes**.
4. **Decide.** Each decision opens a form that asks for **Review notes**. **Approve** moves the case to Approved. **Reject** moves it to Rejected. **Request changes** sends it back to Draft.
5. **Make it active.** A tester opens the approved case and presses **Make active**.

![The Test cases section of Inbox, Approvals: two cases with Claim review, one claimed case with Unclaim, Approve, Reject and Request changes, and the Approve form with its required review notes](images/test-case-management-inbox-review.png)

*Inbox, Approvals, as a QA engineer who has claimed one review.*

The notes are stored with the version and shown in **History**, **Reviews**, **Timeline** and the **Audit log** tab. Only the reviewer who claimed a review can decide it. The author of a case is the person who created it, whoever the owner is. An author can approve their own case only as a QA lead or administrator, with a reason.

To retire a case, a QA lead presses **Deprecate…** and gives a reason. A deprecated case leaves the list, the duplicate queue and the health score, and **Archive…** is the step after it. **Reinstate…** brings either back as a Draft. Nothing is deleted.

## 4. Import and export cases

**Import** (`TESTER`, one project selected) reads a CSV file or the first sheet of an Excel workbook (`.xlsx`). On `main` after `810f6a0a3` it also reads Gherkin `.feature` files, one at a time, several together, from a folder or from a `.zip`, each at most 5 MB. After release 0.2.0 was prepared, `main` also reads the `.xml` files that **Export to XML** writes in TestRail and in Zephyr Scale, Jira's XML export of Xray's tests, and the Excel workbook that qTest exports. The steps and limits below describe a CSV or Excel file; the in-app guide's **Importing cases** section covers feature files and the exports of those four tools.

| Limit | Value |
|---|---|
| File size, imported at once | 5 MB |
| Rows, imported at once | 2,000 |
| File size and rows, imported in the background | 50 MB and 50,000 |
| Workbook size once unpacked | 50 MB |
| CSV encoding and separators | UTF-8. Comma, semicolon or tab |

A file above 5 MB or 2,000 rows is imported in the background, up to 50 MB and 50,000 rows. The page changes to it by itself, and the two steps stay the same: the check first, then the import. A project runs one import, check or undo at a time.

**Download the CSV template** gives the fifteen columns the import reads. Headers are matched without regard to case.

| Column | Rule |
|---|---|
| **Title** | Required, 3 to 500 characters |
| **Type** | Up to 50 letters, digits, spaces, `-` or `_`. Blank is functional |
| **Priority** | critical, high, medium or low, or P0 to P3. Blank is medium |
| **Severity** | blocker, critical, major, minor or trivial. Blank is major. Another value of up to 20 characters is stored in lowercase, with a warning showing the stored value |
| **Feature Area**, **Objective**, **Preconditions**, **Expected Result**, **Description**, **Test Data** | Text |
| **Steps** | `Step 1: open the basket; Step 2: pay`, or one step per line. Steps are imported as actions, without an expected result for each step |
| **Automated** | Yes or No |
| **Automation Status** | not_automated, in_progress, automated or broken |
| **Tags** | Separated by commas or semicolons. At most 20 |
| **Suite** | A suite name. A new name creates the suite |

Choosing a file runs a check and writes nothing. You see a summary and every row with what would happen to it.

![The import check for a CSV file: 14 rows, 12 to create, 1 duplicate, 1 invalid, the Status column listed as ignored, and a table of rows with their outcome](images/test-case-management-import-preview.png)

*The check before an import. Nothing is saved until you press **Import 12 cases**.*

- **Every imported case is a Draft at version 1.** A **Status** column is listed as ignored, and a row that named another status says so.
- **Duplicates are skipped.** A row with the same title, objective, steps and expected result as a case in the project, or as an earlier row, is not created.
- **Invalid rows are reported and the rest are still created.**
- **Formulas stay text.** A cell that starts with `=`, `+`, `-` or `@` is stored as typed.
- **An import can be undone.** **Import** lists the project's earlier imports. A QA lead can undo one with **Undo**; an import that set statuses needs an administrator. A case the import added becomes deprecated, not deleted. A case it updated gets a new version with the content it had before. A case somebody changed after the import is left as it is.

**Export** downloads the project's authored cases as an Excel workbook with 21 columns. It applies the search and the list's filters, the **Suite** filter and the **AI drafts** view included. It leaves out observed tests, and with no **Status** filter it includes deprecated and archived cases. Every project member sees the button and can export, a Viewer included.

An exported file can be imported: the columns the import does not read (**Status**, **AI Generated**, **AI Quality Score**, **Last Execution Status**, **Version**, **Created At**, **ID**) are ignored. Test data and the expected result of each step are not in the export. In the same project the rows are skipped as duplicates.

There is no import of test plans and no import from another test management tool's own format.

## 5. Plan a round of testing and record manual results

A test plan is a named set of authored cases with one current result for each. It is the only place where a manual result is recorded.

The steps below describe a plan with **test plan runs** off, which is how an upgraded install starts. On a new install they are on. An open plan then has **Runs** beside **Test cases**: **Start a run** copies the plan's cases into a new run, you give each step a result and a note, and earlier runs keep their results. An administrator turns this on or off with the `test_plan_runs` flag in **Admin → System → Feature flags**.

1. Open the **Plans** tab and press **New Plan** (`TESTER`). Fill in **Plan Name** (required), **Description**, **Objective**, **Planned Start** and **Planned End**, then press **Create Plan**.
2. Click the plan to open it and press **Link Suite**. Pick a suite. This adds the suite's Approved and Active authored cases. Tick **Also add cases that are not Approved or Active** to add its Draft and in-review cases too. Deprecated and archived cases are never added. The message says how many were linked and how many were left out. One link reads at most 500 cases of a suite and warns when the suite has more.
3. On each row press **passed**, **failed** or **blocked**. The row's **Status** changes, and **Ran against** shows the version of the case the result was recorded against, for example `v2`. When the case has changed since, it reads `v3 · case now v5`.
4. Set the plan's status with the list beside its name: draft, active, in progress, completed or archived. The status does not change by itself.
5. **Word** and **PDF** export the plan.

![A test plan in progress: three passed, one failed, one blocked and three not run out of eight cases, with the version each result ran against and the passed, failed and blocked buttons](images/test-case-management-plan.png)

*A plan with five of eight results recorded.*

**AI Create Plan** (`QA_ENGINEER`) asks a model to order the project's Approved and Active cases into a new plan. It needs a model and saves nothing when the model does not answer.

What a manual result does and does not do:

- It updates the plan's counts and the row. It appears in the case's **Timeline** and under the version in **History**, and in the **Audit log** tab.
- It does not create a run. It does not appear on **Runs**, **Trends** or **Failures**, and it does not change a pass rate or a flaky score. It counts in a release's gate only when test plan runs are on, the run names that release and the project's gate policy says test plan runs block. It is the case's **Last run** when it is the newest result.
- With test plan runs off, a plan item holds one current result. Recording again replaces it. Earlier results stay in the timeline and the audit log.

## 6. Link requirements

With the `test_case_requirement_traceability` flag on, the **Details** tab of a case ends with **Requirements**.

1. Press **Add requirement**. Type a key such as `REQ-PAY-07`, an optional title, and choose the link type: **Verifies**, **Partly verifies** or **Related**.
2. To remove a link, press the cross on its row.

Keys are free text, 1 to 200 characters. They are compared after one pair of surrounding brackets is dropped, spaces are collapsed and letters are upper-cased, so `[req-12]` and `REQ-12` are the same key. A case links each key once. Adding a link does not create a new version of the case.

**More**, **Requirements** lists the requirements of the project with two answers for each:

- **Coverage** is what the links say. A requirement is covered when at least one case that is not deprecated or archived has a **Verifies** link to it. The status of that case does not matter: a Draft counts.
- **Result** is what closed test plan runs say about the cases that cover it. It is **Verified** when a case with a **Verifies** link passed and none of its cases failed or is blocked. Results of automated runs do not count. With test plan runs off, only the coverage is shown.

Choose a release to count only the runs of that release, or a baseline to read the links and results of the frozen cases. **Grid** shows requirements against test cases. **Export** downloads one row per link as CSV, Excel or JSON.

A QA lead, a product manager or an administrator can add a requirement, give a typed key a title, a description and a web address, and retire or restore one. A project's requirements are the ones someone added, the keys typed on its cases, the requirement ids of its AI generation batches, and the ids found in its knowledge sources.

**Titles from a tracker.** The same people can choose Jira, GitHub or GitLab as the place to look up titles and status, over a connection the project already has. It is off until someone chooses one, it only reads, and nothing is looked up in offline mode, which is the default.

On **Insights** the **Requirement coverage** card reads, for example, **Requirements covered 7 of 9**, and lists the gaps with the reason: "No case links it.", "Only "related" links: no case verifies it." or "Only partly covered.".

**The flag.** It is on for a new install and off for an install that was upgraded from a version without it. An administrator turns it on under **Admin → System → Feature flags**. While it is off the page shows none of this and the API routes answer 404.

## 7. Set owners

- **Case owner.** The **Assignee** or **Owner** field. The list falls back to the author when it is empty. **Insights** lists cases with **No owner**.
- **Suite owner.** On the **Suites** tab press **change** beside the owner (`QA_LEAD`). The owner must be a QA lead of the project or an administrator. A suite with no owner shows the project's default QA lead, an account that is created with every project so that failures always have somewhere to go.
- **Why it matters.** When a run finishes, each failed test with no assignee goes to the suite's owner, else to the owner from an ownership rule, else to one of the project's QA leads. It then appears in that person's **Inbox**. Ownership rules are on the **Ownership** page (`/ownership`, `QA_LEAD`). See [test catalog governance and ownership](../../../../user-guide/test-management.md).

## 8. Generate cases with a model

This part needs a language model. A default install has none until an administrator configures one.

- **AI Generate**, **From a description** (`TESTER`): type a requirement, a module or a defect and press **Generate & Save**. The work runs in the background.
- **AI Generate**, **From documents**, and the **Knowledge** tab (`QA_ENGINEER`): choose registered knowledge sources, press **Preview Evidence**, then **Generate Test Cases**. This needs the `knowledge_rag` flag, which is off unless your administrator turned it on. Knowledge sources are registered through the API. See the [knowledge base guide](../../../../user-guide/knowledge-base.md).
- **Every generated case is a Draft**, marked as AI-generated and listed under the **AI drafts** view. For cases generated from documents, a QA engineer sees **Accept draft** (the case stays a Draft) and **Reject draft** (it moves to Rejected). From there a case follows the same lifecycle as any other, review included.
- Each user can start 60 AI generations an hour by default (`AI_GENERATIONS_PER_USER_PER_HOUR`).

## Reading the numbers

The **Library health** banner on **Cases** and the cards on **Insights** are computed on the server for one project, over every authored case that is not deprecated or archived. There is no time window.

| Figure | What it counts |
|---|---|
| **Cases** | Authored cases in the project that are not deprecated or archived |
| **Awaiting review** | Cases in Review requested or Under review |
| **Automated** | Share of non-retired cases whose **Automated** field is Yes. A person, an import or a promotion sets the field. It is not measured from runs |
| **Stale drafts** | Drafts not changed for 30 days or more |
| **Library health** | A score from 0 to 100, from the four parts below |
| **Requirements covered** | Requirements with a **verifies** link from a non-retired case, out of all requirements that are not retired |

| Part of the score | Weight | Value |
|---|---|---|
| **Automated** | 35% | The automated share divided by the project's target, at most 100. The target is 60% unless a QA lead changes it with **Change target** |
| **Stale drafts** | 20% | 100 minus 400 times the share of stale drafts |
| **Review freshness** | 20% | 100 minus 100 times the oldest review's wait in days, divided by 14 |
| **Retired cases in open plans** | 25% | 100 minus 400 times the share of deprecated or archived cases still in a plan that is not completed or archived |

No part goes below 0. A score of 66 or more reads **HEALTHY**, 33 or more **AT RISK**, and below that **BLOCKED**: the bands of every health score. A project with fewer than 10 non-retired cases reads **GETTING STARTED** instead. A project with no authored case has no score.

**The Coverage page is a different measure.** **Coverage** (under **Trends**, `/coverage`) shows which observed tests and suites ran in a time window, how many executions each suite had, its pass rate, and on how many days runs arrived. It reads runs only. Authored cases and plan results are not in it. TestLookup has no code coverage of any kind.

## Automate it

Every route below is under `/api/v1/test-management` and takes an `X-API-Key` header or a signed-in session.

| Job | Route |
|---|---|
| List, with filters | `GET /cases?project_id=&status=&priority=&owner=&include_automation=` |
| Create, read, edit | `POST /cases`, `GET /cases/{id}`, `PATCH /cases/{id}` with `expected_version` |
| Move a case | `POST /cases/{id}/transition` with `action`, `expected_version`, and `reason` or `notes` |
| Actions open to you | `GET /cases/{id}/allowed-transitions` |
| Versions, restore, timeline | `GET /cases/{id}/history`, `POST /cases/{id}/restore`, `GET /cases/{id}/timeline` |
| Bulk edit | `POST /cases/bulk`, up to 200 ids |
| Import, export | `POST /cases/import?project_id=&dry_run=`, `GET /cases/export/excel` |
| Requirement keys on a case | `GET`, `POST /cases/{id}/requirements` |
| Requirements | `GET`, `POST /requirements`, `PATCH /requirements/{id}`, `GET /traceability/matrix?project_id=`, `GET /traceability/gaps?project_id=` |
| Plans | `POST /plans`, `POST /plans/{id}/items`, `PATCH /plans/{id}/items/{item_id}/execute` |
| Health | `GET /health?project_id=` |
| Promote an observed test | `POST /api/v1/canonical-test-cases/{id}/promote` |

Record a manual result from a script:

```bash
curl -s -X PATCH "$TESTLOOKUP_URL/api/v1/test-management/plans/<plan-id>/items/<item-id>/execute" \
  -H "X-API-Key: $TESTLOOKUP_API_KEY" -H "Content-Type: application/json" \
  -d '{"execution_status": "passed", "execution_notes": "Checked on staging", "actual_duration_minutes": 6}'
```

A key with scopes needs `testplan:execute` or `project:write` for this call. A personal key needs the QA Engineer role or higher, so a Tester records results on the page.

The API accepts more than the page offers: `skipped` as a result, notes and a duration on a result, and adding one case to a plan. An import through the API is a check only unless you send `dry_run=false`. A save or a move with an old `expected_version` answers 409 and changes nothing. The API does not require notes on `approve`, `reject` or `request_changes`. The link type **Partly verifies** is `partially_verifies` in the API.

**CLI.** Read test cases:

```bash
testlookup cases list --project "Checkout Service" --status review_requested --status under_review
testlookup cases get TC-1A2B3C --project "Checkout Service"
testlookup cases history TC-1A2B3C --project "Checkout Service"
testlookup cases export --project "Checkout Service" --priority P0 --out-file p0-cases.xlsx
```

Write them, start a run of a plan and record a result:

```bash
testlookup cases import cases.csv --project "Checkout Service" --dry-run
testlookup cases create --project "Checkout Service" --title "Refund a card payment" --step "Choose Refund => The money goes back"
testlookup cases update TC-1A2B3C --project "Checkout Service" --priority P2 --summary "Rarely used"
testlookup plans run create "Sprint 42" --project "Checkout Service" --build 1.4.0
testlookup results record --plan "Sprint 42" --project "Checkout Service" --case TC-1A2B3C --status passed
```

A refusal prints the server's reason and exits with a code other than 0. A key with the scopes `testcase:write` and `project:read` writes test cases and nothing else. A key with `testplan:execute` and `project:read` starts runs and records results and nothing else.

**MCP.** An AI assistant reads test cases and test plan runs with `list_managed_test_cases`, `get_managed_test_case`, `list_test_plans` and `get_test_plan_run`. It proposes a draft, an edit or a result with `create_draft_test_case`, `propose_test_case_edit` and `record_test_result`. Nothing is saved until a person approves that exact change in the browser. No CLI command and no MCP tool approves a test case, changes its status or deletes it.

## Good to know

- **Manual results stay in plans.** With test plan runs on, a plan can be run many times and each step has a result. There is no scheduling.
- **A plan is filled a suite at a time.** The page has no button to add one case to a plan. The API has.
- **With test plan runs off, the page records passed, failed or blocked only**, with no notes.
- **Linking is by fingerprint.** An automated test and an authored case with different names are linked only through **Promote**, which creates a new Draft.
- **Renaming an automated test breaks its link.** The renamed test is a new observed test with a new fingerprint.
- **Review is off by default.** Until a QA lead turns the project setting on, any tester can make a Draft active.
- **An AI review is advice.** It does not approve anything, and an AI draft never becomes Active by itself.
- **Nothing is deleted.** Retired cases are deprecated or archived (the API's `DELETE /cases/{id}` deprecates too), and observed tests that stop running keep their history.
- **Requirements are verified by test plan runs only.** The result of an automated run does not make a requirement verified.
- **Coverage means tests that ran.** There is no code coverage.

## Related

- [Getting started for QA engineers](../getting-started/qa-engineer.md) and [for QA leads and release managers](../getting-started/qa-lead-release-manager.md), which covers the other Inbox approvals.
- [Test catalog governance and ownership](../../../../user-guide/test-management.md): ownership rules, automatic assignment, the default QA lead.
- [Roles and permissions](../../../../user-guide/roles-and-permissions.md) and [feature flags](../../../operations/feature-flags.md).
- [Knowledge base](../../../../user-guide/knowledge-base.md): registering sources for generated cases.
- [CLI, SDK and MCP](../../../../user-guide/cli-sdk-mcp.md).
- Other guides: [find out why tests failed](failure-analysis.md), [flaky tests](flaky-tests.md), [release Go or No-Go](release-go-no-go.md), [quality metrics](quality-metrics.md), [reports and sharing](reports-and-sharing.md), [agents and assistants](agents-and-assistants.md).
- The in-app guide at `/docs/test-management` and `/docs/inbox` on your instance.
