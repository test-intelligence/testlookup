# Test management

Working with tests as durable objects rather than rows in one run: suites, the [observed tests](/docs/concepts#o) your runs report, the test cases your team writes and reviews, and who owns what.

This page is the main source for using **Suites** and **Test cases**. The rules a QA lead or administrator sets, the import and export file formats and the API are in the operator guide in the repository ([user-guide/test-management.md](https://github.com/test-intelligence/testlookup/blob/main/user-guide/test-management.md)).

TestLookup keeps two related catalogues:

- **Observed tests** (on **Suites**): every test your runs have reported, identified by its [fingerprint](/docs/concepts) across runs. You do not create these; ingestion does.
- **Authored test cases** (on **Test cases**): test cases your team writes, reviews and plans, automated or manual. An observed test can be promoted into one.

> **Note.** Rename a test and its history stays with the old fingerprint. The new name starts fresh. If a test's history disappears after a refactor, this is usually why.

## Suites

**Suites** in the sidebar (`/suites`) lists the project's suites: name, description and number of test cases, and with one project selected, each suite's pass rate (the share of its tests whose latest result passed), last run, executions, failing tests and owner. A suite with no owner shows the project's default QA lead as **(project default)**. The **Default** suite catches tests ingested without a suite name.

- **New suite** (`QA_ENGINEER` or higher) creates an empty suite with a name and description.
- The star, **Make default**, makes a suite the project's default suite (`QA_LEAD` or higher).
- The bin deletes a suite once its tests have been moved out (`QA_LEAD` or higher).

A suite's name comes from your reports where present and is inferred otherwise; see [Getting results in](/docs/ingestion#suite-name-resolution).

When a suite's latest run no longer reports some of its tests, the suite sync moves them aside as **Deleted from Suite (N tests need review)** on the **Suites** tab of **Test cases**. The **Coverage map** shows the same count on the suite (`3 need review`, in its tooltip and its table), and its **Open the tests that need review** action opens that list (`/test-management?tab=suites&suite=<suite>`).

A suite you create is listed at once, before any run reports it: on the **Suites** tab of **Test cases** (one project selected, no release filter) its card carries an **Empty** badge and reads "Waiting for its first run: no result reports this suite yet.", with its owner and no counts. The **Default** suite is never shown as empty: it is the catch-all for tests ingested without a suite name.

### Editing a suite

**Edit** (the pencil on a suite's row on **Suites**, or **Edit suite** on the suite's own page; `QA_ENGINEER` or higher) opens the suite's form in the page: **Name**, **Description** and **Tags** (comma-separated). **Save** sends only what you changed. Renaming has two consequences the form states before you save:

- Past runs keep the name they reported: their results stay under the old name on the **Suites** tab of **Test cases**.
- A run that still sends the old name creates a suite of that name again for tests new to the project. Rename the suite in your reporter's configuration too.

An explicit owner moves with a rename (the new name gets the same owner when it has none; the old name keeps its owner for the runs that still report it). Every change is recorded in the project's activity log as `Suite <name> changed: <fields>`.

On a suite's **Tests** tab, the latest-run cell shows the run's id and, under it, when that run happened.

### A suite's page

Click a suite to open it (`/suites/<id>`). The KPIs for the window are **Tests run**, **Executions**, **Pass rate**, **Failed** and **Avg duration**. Three tabs:

- **Tests** — each test's pass rate, executions, average duration, last result and status. Click a test for its detail page. **Move** (`QA_ENGINEER` or higher) moves a test to another suite; tick several and use **Move** in the selection bar to move up to 200 at once.
- **Runs** — the suite's runs in the window, with passed, failed and skipped counts.
- **Charts** — run history, the pass-rate trend, test results by run, and test duration against failure rate. Old `/coverage/suite?name=<suite>` links open here.

### An observed test's page

From a suite, click a test to open `/canonical-test-cases/<id>`: its status, source, suite and fingerprint, a history timeline, and **Run history**. **Open latest run** goes to its most recent result.

**Promote** (`QA_ENGINEER` or higher) turns an observed test into an authored test case. If exactly one authored case in the project has the same fingerprint, the two are linked; otherwise a new draft is created. Promotion is refused when the test is already promoted, has no fingerprint, or matches several authored cases (resolve those first). **Unlink managed case** undoes a wrong link, with a reason; neither record is deleted.

Nothing here is hard-deleted. A test that stops being reported keeps its history and the run in which it disappeared, so "this test was removed" can be told apart from "this test stopped being reported".

## Test cases

**Test cases** in the sidebar (`/test-management`) is the authored catalogue. It is read-only in **All Projects**. The tabs are **Cases**, **Suites**, **Plans**, **Approvals**, and under **More**: **Strategy**, **Duplicates**, **Audit log** and **Knowledge**.

### Cases

The list of test cases, filtered and searched from the bar above it (see [Filters and views](#filters-and-views)). **Automation tests** shows the observed tests too. A **Library health** banner scores the whole catalogue (**HEALTHY**, **AT RISK** or **BLOCKED**); **Insights** explains it (see [Library health](#library-health)). Below the list, evidence gaps: authored cases that have never been executed, cases whose automation has vanished, and automation retirements waiting for a QA lead to confirm. Deprecated and archived cases are left out of the evidence gaps.

**Last run** is the newest result of an authored case, recorded in a test plan or reported by its linked automated test. A blocked result counts. A skipped one does not: a case with only skipped results shows "—" and stays among the cases that have never been executed.

- **New test case** writes one by hand (`TESTER` or higher). If the project has templates, choose one under **Template** to start from its type, priority, steps, tags and fields.
- **AI Generate** drafts test cases from a description (**Generate & Save**) or from your documents (see [Generating from documents](#generating-from-documents)); `TESTER` or higher, and **From documents** needs `QA_ENGINEER` or higher. The drafts are marked with the AI sparkle and land in **AI drafts**.
  - Choose **Find requirements** to check the proposed wording and source quotes. Edit or remove requirements before generating. A quote marked **Not found in your text** could not be verified against the redacted description.
  - Answer questions marked **Needs an answer**, or explicitly choose to continue without answering. The draft results show your decision. Finding requirements and generating cases each use one request from the hourly limit.
  - **Generate test cases** saves drafts and shows which ones relate to each requirement. Check **Must check** in the expected result. A draft link does not count as verified document coverage.
  - Testers can open drafts. A QA engineer or higher can accept or reject a generation. Accepted cases still follow the project’s review process.
- **Import** reads test cases from a CSV, Excel or Gherkin feature file, or from an export of TestRail, Zephyr Scale, Xray or qTest (`TESTER` or higher, one project; see [Importing cases](#importing-cases)).
- **Export** downloads the cases the list shows (its filters and search apply). It opens four formats: **Excel**, a workbook for reading and sharing; and **Excel, all fields**, **CSV, all fields** and **JSON**, which add the case's ID, each step's expected result and the parameters (see [Updating cases from a file](#updating-cases-from-a-file)). A QA lead of the selected project also sees **Version history** at the foot of the menu: **History, CSV** and **History, Excel** write every saved version of the same cases, one row per version with what changed, who changed it and when. A direct download holds at most 10,000 cases, or 50,000 versions. For more, the page prepares the file in the background: the **Export** button shows that an export is being prepared, you can keep working, and the file downloads when it is ready. Until then, and for 24 hours afterwards, the top of the **Export** menu shows it under **Background export** with a **Download** button, also after a reload. A large **Excel** export is written as **Excel, all fields**. One background export of a project runs at a time and it holds at most 100,000 rows; narrow the filters for more. With **All projects** selected, choose one project first.

Click a case to open it: **Details**, **Timeline** (see [A case's timeline](#a-cases-timeline)), **Lifecycle**, **History**, **Reviews**, **Comments** and **AI Review** (an advisory review by the AI, recorded separately; it never counts as a human review). A viewer reads all of it but changes nothing: there is no **New test case**, **AI Generate**, **Edit**, status move, selection box, comment box or **Run AI Review** below `TESTER`, and the API refuses those writes too.

**Comments** (`TESTER` or higher, one project selected): type `@` and the start of a name to pick a member of the case's project from the list under the box (it inserts `@username`). Posting notifies each mentioned member in the app — the bell, marked **IN APP**, never by e-mail — and the toast says who was notified (`Comment added · notified @alice`). A name that is not an active member of the project stays plain text, and you never mention yourself. The bell entry opens the case. Every comment also appears in the project's **Activity** log.

**Edit** (in the case's **Details**, `TESTER` or higher, one project selected) opens the case's form in place of its details: title, objective, description, preconditions, steps (add, move up or down, remove; a step with no action is dropped and the rest renumbered), [shared steps](#shared-steps), the overall expected result, test data, [files](#files-on-test-cases), parameters, type, priority, severity, feature area, suite, tags, owner, estimated duration, automation, and an optional change summary. **Save changes** sends only the fields you changed and saves a new version (`Test case saved (v2)`). Editing never changes the status. A masked parameter's value is never shown: leave it empty to keep it, or type a new value to replace it. A deprecated or archived case cannot be edited until it is reinstated, and a case from automation is promoted before it is edited.

If someone saved the case after you opened it, nothing is overwritten. The form says who changed it and what (for example "Changed by Priya Shah since you opened it (v1 → v3). Changed: Title"), and you choose **Reload theirs** (start again from their version; what you typed is dropped) or **Keep editing** (your changes on top of their version: the next **Save changes** keeps theirs for every field you did not touch and writes yours for the fields it lists under "You also changed").

The **Details** toolbar also offers the status moves you can make now, named by where they take the case: **Make active**, **Back to draft**, **Request review**, **Withdraw review**, **Approve my case…**, **Needs update…**, **Deprecate…**, **Archive…** and **Reinstate…**. A move ending in "…" asks for a reason first, recorded in the audit trail. A line under the toolbar says whether the project requires review before Active (see [Authored test cases and reviews](#authored-test-cases-and-reviews)). The **Lifecycle** tab keeps the full list of lifecycle actions and says why each unavailable one is unavailable.

**History** lists every version, newest first: who saved it (marked **AI** when an AI generation wrote it and **API** when an API key did), its summary, and what changed, field by field and step by step. **Compare with current** shows how a version differs from the case now. **Compare two versions**, above the list, compares any two of them. A version also records the requirements the case was linked to when it was saved, so the list shows which were linked or unlinked since the version before. **Add label** (`TESTER` or higher) gives a version a short name, such as "release 2.4"; a label is set once. **Restore this version** (`TESTER` or higher) saves that version's content as a new version; the status and the owner stay as they are, and nothing is removed from the history. Each version also lists the plan executions recorded against it. **Export history** at the top of the tab downloads every version of the case as **CSV**, **Excel** or **JSON** (the tab lists the newest 100; the file has them all).

**Clone** (beside **Edit**, `TESTER` or higher) makes a copy of the case as a new Draft named "Copy of …" and opens it. The copy has the same content, type, priority, tags, suite and folder. Its owner, status, requirement links, automation and results start empty. Its **Details** say which case and version it was cloned from.

**Bulk edit.** With one project selected (`TESTER` or higher), tick cases in the list (the box in the header ticks every case on the page) and the bulk bar opens above the list: **Change status**, **Owner**, **Priority**, **Add tags**, **Remove tags**, **Move to suite**, **Move to folder** or **Set a field**, then **Apply**. Every case is changed on its own, with its own version and audit entry (a move to a folder saves no version), and the bar reports the result (for example `2 changed · 1 skipped`) with each skipped case and why: it changed since you selected it, the move is not available from its status, or it is deprecated. **Deprecate**, **Archive** and **Reinstate** are offered only to QA leads and administrators. **Ctrl+E** (**⌘E** on a Mac) opens the bar, as the list's footer says. The selection is the cases you can see: changing the page, a filter, the search or the view clears it.

### Filters and views

The bar above the list holds the search (title, tags or ID; with requirement traceability on, requirement keys too), **Automation tests**, and five filters: **Status**, **Type** and **Priority** (pick several values each), **Suite** and **Owner** (one each). **Owner** offers **Me** and the project's members; it is absent in **All Projects**. A case's owner is its assignee, else its author.

Every filter is kept in the page's address (`?status=draft,review_requested&owner=me`), so a reload, a bookmark or a link you send someone opens the same list. Changing a filter goes back to the first page and clears the bulk selection. When a filter can only be answered from authored cases (an owner, an automation state, a requirement, or several values of one filter), the observed tests are left out and a line under the bar says so: "Authored cases only: automation-ingested tests are left out under these filters."

The **Views** row under the list's title applies a set of filters in one click, replacing the current ones:

- **My drafts** — my cases in Draft.
- **My P0/P1** — my critical and high priority cases.
- **Unautomated** — cases not marked automated.
- **AI drafts** — AI-generated cases still in Draft (accept them by making them Active, one at a time or in bulk).

**Save view** keeps the current filters under a name, for you or, with **Share with** the project ticked, for every member of it. **Manage** renames, shares, stops sharing or deletes your own views; a view another member shared can be applied but not changed. In a shared view, **Me** means whoever applies it: a shared "my drafts" shows each reader their own.

### Your project's own fields

A project can have fields of its own on its test cases, for example **Browser** or **Release date**. A QA lead adds them in **Admin → Project → Test case fields** (see [Administration](/docs/administration#test-case-fields)).

- **Fill them in** when you create or edit a test case. A field marked `*` needs a value in every new test case. The values are saved with each version, so **History** shows what they were and what changed.
- **Filter by them** with **Fields**, above the list. Choose a field, give a value and choose **Add filter**. For a number or a date you can give a range, and **No value** finds the test cases without one. Two values of the same field find test cases with either; different fields must all match. The filter is kept in the address and in [saved views](/docs/concepts#s), and exports use it. **New baseline** has the same filter.
- **Set one for many test cases** with **Set a field** in the bulk bar.
- **In files**, the exports with all fields have a column for each field, for example **Field: Browser**, and the import reads it back. Several choices are separated by semicolons, and a person is a username or an email address.

An option that was taken out of a field stays on the test cases that have it until you edit that field. If you do not see **Fields**, the project has none yet, or an administrator still has to turn on `test_case_custom_fields` in **Admin → System → Feature flags**.

### Shared steps

Steps that many test cases need, such as logging in, can be written once. **More › Shared steps** lists the project's shared steps with how many test cases have them.

- **New shared steps** (`QA_ENGINEER` or higher, one project selected) takes a name, an optional description and the steps, at most 50.
- **Use them** with **Add shared steps** under the steps of a test case or of a template. The steps stand there in full, with the name above them, and cannot be changed in one test case. **Unlink** turns them into the test case's own steps, which you can then edit. An export, a comparison and a test plan run show every step as usual.
- **Change them** on their page with **Edit**. Other steps are a new version. No test case changes by itself: the page lists the test cases that have an older version. Tick the ones to take the new steps and choose **Update** (`TESTER` or higher). Each gets a new version of its own, with an entry in its history. In a test case's form, **Update to version …** does the same for that one.
- **Delete** takes them off the list. The test cases that have them keep the steps.

If you do not see **Shared steps** under **More**, an administrator can turn on `test_case_shared_steps` in **Admin → System → Feature flags**.

### Files on test cases

A test case can hold up to **10** files: a screenshot of what to expect, a data file, a document. Choose **Attach files** in its form (`TESTER` or higher), or drop them there, and save. These files are taken: images, videos, PDF, ZIP and text files, up to 25 MB each unless your administrator set another limit.

Files belong to the version you save, so **History** says which were added or taken off, and an older version still opens the ones it had. Whoever runs the test case in a test plan sees them under its steps. Every download is recorded in the settings audit log. The exports of test cases (Excel, CSV, JSON) do not contain them. A project archive does when you tick **Include files attached to test cases and results** on [**Admin → Project → Project data**](/docs/administration). If the form has no **Files**, an administrator can turn on `test_case_files` in **Admin → System → Feature flags**.

### Folders

**Folders**, in the bar above the list (one project selected), shows the project's folders as a tree beside the test cases. A test case is in one folder or in none. Its suite is a separate thing and does not change when it moves.

- **Choose a folder** to list its test cases and those in the folders below it. Clear **Include subfolders** for that folder alone. **No folder** lists the test cases that are in none, and **All test cases** lists everything again. The folder is a filter like the others: it is kept in the address and in saved views, and exports use it. The numbers leave out deprecated and archived cases.
- **Add, rename and move folders** with the buttons above the tree (`TESTER` or higher). A new folder goes into the chosen one. Folders go at most six levels deep, and two folders in the same place cannot have the same name. Drag a folder onto another one to move it with everything in it.
- **Move test cases** by dragging them onto a folder. If the case you drag is ticked, all ticked cases move. You can also use **Move to folder** in the bulk bar, or the **Folder** field when you create or edit a case. Moving is recorded in the audit log; it does not save a new version or change the status.
- **Delete a folder** (`QA_ENGINEER` or higher) deletes the folders in it too. No test case is deleted: they move to the folder above, or to **No folder**.
- **Create from suites** (`QA_ENGINEER` or higher) makes the first folders for you, one for each suite or each feature area your test cases have. A name with slashes, such as `api/payments`, becomes a folder in a folder. The form shows every folder and how many test cases go into it before anything is saved. Only test cases that are in no folder are moved.

If you do not see **Folders**, an administrator can turn on `test_case_folders` in **Admin → System → Feature flags**. A viewer sees it once the project has folders.

### Library health

With one project selected, the **Library health** banner and the **Insights** cards are computed by the server over the project's whole authored catalogue (deprecated and archived cases aside), read once when the page opens. In **All Projects** the banner reads "Choose a project: library health is per project." A project with no authored case reads "No authored test cases yet" instead of a score: an empty library is not measured, never 0.

The score (0 to 100) weighs four components; each shows both of its numbers on the **Library health** card (for example `Automated 38 · 13 of 34 cases automated (target 60 %)`):

| Component | Weight | Score |
|---|---|---|
| **Automated** | 35 % | the share of cases marked automated |
| **Stale drafts** | 20 % | 100 − 400 × the share of drafts untouched for 30 days or more |
| **Review freshness** | 20 % | 100 − 100 × the oldest review's wait in days ÷ 14 (100 with nothing waiting) |
| **Retired cases in open plans** | 25 % | 100 − 400 × the share of deprecated or archived cases still in a plan that is not completed or archived |

The score is banded like every other health score, higher is better: **Healthy** is 66 or more, **At risk** 33 or more, **Blocked** below. The automation target is a project setting (60 % unless changed); a QA lead or administrator changes it with **Change target** in the **Library health** card.

**Insights** holds the **Library health** card, **Review queue · N** (the five cases waiting longest, oldest first; the **Approvals** tab has the rest), **Strategy gaps**, **Recent activity** and **Automation coverage**. The strategy gaps, each shown only when it has something in it:

- **Deprecated cases in active plans** — retired cases still items of an open test plan.
- **Aging reviews over SLA** — the oldest review has waited 7 days or more.
- **Automation below target** — the automated share is under the project's target.
- **Stale drafts ≥ 30d** — drafts untouched in the last month.
- **Flaky and active** — approved or active cases whose automated test is flaky: a flaky score of 0.5 or more with a confidence above low, the same bar as the [Flaky tests](/docs/flaky#the-flaky-tests-page) page. A case's automated test is the observed test promoted from it, else the one with its fingerprint, in the same project. When no score has been computed yet, or no approved or active case has an automated test, the row says which instead of a count.
- **No owner** — cases nobody active owns: no assignee and no author, or an owner whose account is deactivated.

**Show 5** opens the first five of a list in place; **Show all N** pages through the rest, 25 at a time.

### Importing cases

**Import** (beside **Export**; `TESTER` or higher, one project selected) reads a CSV file (UTF-8) or an Excel workbook (`.xlsx`, its first sheet), up to 50 MB and 50,000 rows. It also reads Gherkin `.feature` files, the XML exports of TestRail, Zephyr Scale and Xray, and the workbook that qTest exports; see [Gherkin feature files](#gherkin-feature-files), [TestRail exports](#testrail-exports), [Zephyr Scale exports](#zephyr-scale-exports), [Xray exports](#xray-exports) and [qTest exports](#qtest-exports). A file above 5 MB or 2,000 rows is imported in the background; see [large files](#large-files). **Download the CSV template** gives the columns it reads: **Title** (required, 3 to 500 characters), **Type**, **Priority**, **Severity**, **Feature Area**, **Objective**, **Preconditions**, **Steps**, **Expected Result**, **Automated**, **Automation Status**, **Tags**, **Suite**, **Description** and **Test Data**. It also reads **Owner** (a username or an email address) and **External Ref**, the case's ID in another system, such as `testrail:C1234`. A project with requirement links also has **Requirements**: `REQ-1; REQ-2 (partially verifies); REQ-3 (related)`. While the project has folders it also reads **Folder path** (`Checkout/Payments`) and adds the folders that are missing; the check lists them first. While the project has its own fields it reads a column for each of them, such as **Field: Browser**; a new test case needs a value for every required field. Headers are matched without regard to case. An **Export** file imports as it is: its other columns (**Status**, **AI Generated**, **AI Quality Score**, **Last Execution Status**, **Version**, **Created At**, **ID**) are listed as ignored, and any column the import does not know is listed as unknown and not imported, unless you [map it](#files-with-other-column-names).

Choosing a file runs a check first and writes nothing: a summary (`20 rows: 17 to create · 0 duplicates · 3 invalid`), then every row with what would happen to it. **Import 17 cases** then creates the valid rows, each as a **Draft** at version 1, owned by you, with its own version and audit entry; one entry in the project's activity log records the import (`Imported 17 test cases from cases.csv`). A row that fails while saving is reported and the others are still created.

- **Priority**: critical, high, medium or low, or P0 to P3 (P0 is critical). Blank is medium.
- **Severity**: blocker, critical, major, minor or trivial; any other value of up to 20 characters is stored in lowercase, with a warning showing the stored value. Blank is major.
- **Type**: up to 50 letters, digits, spaces, `-` or `_` (blank is functional). **Automated**: Yes or No. **Automation Status**: not_automated, in_progress, automated or broken.
- **Tags**: separated by commas or semicolons, at most 20, each up to 100 characters.
- **Steps**: the export's own form (`Step 1: open the basket; Step 2: pay`), or one step per line.
- **Status** is not applied: every case starts as a Draft, and a row that named another status says so. An administrator who moves a library from another tool can turn on **Set the status from the file**; see below.
- **Duplicates**: a row with the same title, objective, steps and expected result as a case already in the project, or as an earlier row of the file, is not imported; the preview names the case or the row. A row with the **External Ref** of another case is a duplicate too.

Imported text is kept as it was typed. A cell starting with `=`, `+`, `-` or `@` is stored as text, never as a formula, and every Excel export writes it back with a leading `'` so a spreadsheet does not evaluate it; the import removes that one `'` again, so an export imports unchanged.

### Files with other column names

A file from another tool may call the title **Case name** and write **Must have** for a priority. **Map columns and values** says what each of them is imported as. It opens by itself when the file has no title column, or has a priority or a type that TestLookup does not know. For any other file, open it with the button under the check.

1. For each **Column in the file**, choose what it is **Imported as**, or **Not imported**. Your project's own fields are in the list too.
2. For each **Value in the file**, choose the priority or the type it means here.
3. Choose **Check the file again**. The check shows what each row would become with the mapping, and the import uses the same one.

**Show all columns and values** also lists the ones that are read as they are, so you can change those too.

**Save this mapping** keeps it under a name for everyone in the project. Next time, choose it under **Saved mapping** before or after you choose the file. If you saved the mapping, you can also update or delete it.

### Gherkin feature files

**Import** reads the `.feature` files of Cucumber, Behave, SpecFlow, Reqnroll and other tools that use Gherkin, in any language that Gherkin has. A file must be UTF-8 text and can be at most 5 MB.

Each scenario becomes a test case:

| In the feature file | In the test case |
|---|---|
| The name of the scenario | **Title** |
| Its `Given`, `When`, `Then`, `And` and `But` lines | **Steps**, one for each line. A table or a doc string under a line stays in the step |
| The `Background` of the feature and of the rule | **Preconditions** |
| The tags of the feature, the rule, the scenario and its examples | **Tags**, without the `@` |
| The name of the feature | **Suite** |
| The `Rule`, with its description | **Objective** |
| The description of the scenario | **Description** |

A scenario outline is one test case, not one for each row. Its steps keep the names in angle brackets, such as `<card>`. Each column of the `Examples` becomes a **parameter** with all its values, such as `Visa | Amex`, and the tables themselves are the **Test Data**.

The description of the feature and the comments are not imported; the check says so. Priority and type get the usual values, medium and functional.

The check numbers the scenarios by the line they start on. If the file has a mistake, nothing is imported and the message names the lines. A scenario without a name cannot be imported.

**Several files.** To import many feature files in one go, choose them together, use **Choose a folder**, or choose a `.zip` of them. From a folder or a `.zip` the import takes every `.feature` file, also the ones in folders inside it. It leaves out other files, hidden folders and `node_modules`, and the check says how many files it left out. The files can be 20 MB together. The check then numbers its rows over all the files, in the order of their paths, and each row names its file and line. A file with a mistake is one invalid row with the lines that are wrong; the other files are still imported. The folders of the files do not become folders of the library: the **Suite** of a test case is the name of its feature.

**Importing again.** You can import the same files again after they changed. The import knows a scenario by three names: its feature, its rule and its own.

- With **Add new cases**, a scenario that was imported before is skipped. If it differs from its test case, the check says so.
- With **Update existing cases**, the scenario updates its test case. The title, suite, objective, preconditions, description, steps, parameters, test data and tags become what the file says, and the new version names the file and the line it came from. Everything else stays: priority, type, owner, status, folder, requirements, your own fields, and the expected result of every step whose text did not change. The check shows the old and the new value of each field first.

A deprecated or archived test case is not updated; reinstate it first. If you rename a scenario, its rule or its feature, the import takes it for a new scenario: it adds a test case and the earlier one stays. A scenario that you remove from the file keeps its test case. Two scenarios with the same name in one feature are told apart by their order, so give each a name of its own. After you [undo an import](#earlier-imports-and-undo), the same files are imported as new.

### TestRail exports

**Import** reads the `.xml` file that TestRail's **Export to XML** writes for a suite, up to 50 MB and 50,000 cases. TestRail's CSV and Excel exports are ordinary spreadsheets: import them as [files with other column names](#files-with-other-column-names).

Each case of the export is one row of the check, in the order of the file. The check says what TestRail's columns were read as:

| In the TestRail export | In the test case |
|---|---|
| The ID of the case, such as `C3863` | **External Ref**, as `testrail:C3863` |
| **Title** | **Title** |
| The sections the case is in | Its **folder**, such as `Administration / Users & Roles`. A folder that is not there yet is made. In a project without folders, the **Suite** |
| The name of the suite | **Suite** |
| **Type** and **Priority** | **Type** and **Priority** |
| **References** | **Requirements**, when the project has requirement links |
| **Preconditions** and **Expected Result** | **Preconditions** and **Expected Result** |
| **Steps** written as one text | **Steps**, one for each line |
| Separated steps | **Steps**, each with its own expected result |
| **Mission** and **Goals** of an exploratory session | **Objective** and **Description** |

The check also lists the columns it does not import: **Template**, **Assigned To**, **Estimate**, **Milestone**, and the fields your TestRail project added, each named like `Field: Automation Type`. A field with the name of one of [your project's own fields](#your-projects-own-fields) is imported into it. For any other column, open **Map columns and values** and choose what it is imported as. The descriptions of sections are not imported.

- **Priority.** Low, Medium, High and Critical are read as they are. For another name, or a number, the mapping step opens and asks which priority it means.
- **Type.** A type with a character that a type here cannot have is still imported: `Smoke & Sanity` is stored as `smoke and sanity`. To store it as another type, map the value.
- **Empty fields.** A column that every case leaves empty is left out, so an update does not clear what a test case holds.
- **Section names.** A `/` in the name of a section becomes `-`, because `/` separates the levels of a folder path.

**Importing again.** The import knows a case by its TestRail ID, so the file needs no **ID** or **Version** column.

- With **Add new cases**, a case that was imported before is skipped. If it differs from its test case, the check says so.
- With **Update existing cases**, the case updates its test case in the columns the file has, and the check shows the old and the new value of each field first. What the file has no column for stays, and so does the status. A case that moved to another section moves to that folder.

A deprecated or archived test case is not updated; reinstate it first. A case that you delete in TestRail keeps its test case. After you [undo an import](#earlier-imports-and-undo), the same file is imported as new.

An XML file that is not an export of test cases from TestRail, Zephyr Scale or Jira is refused, and so is one with a document type definition.

### Zephyr Scale exports

**Import** reads the `.xml` file that **Export to XML** writes on the list of test cases in Zephyr Scale, up to 50 MB and 50,000 cases. SmartBear now calls the product Zephyr. Zephyr Squad is another product: its tests are Jira issues, and they are imported like [Xray's](#xray-exports). Use the XML export: the Excel export has a row for each step of a case, so a case would be imported once for each of its steps.

Each case of the export is one row of the check, in the order of the file. The check says that the file is a Zephyr Scale export and what its columns were read as:

| In the Zephyr Scale export | In the test case |
|---|---|
| The key of the case, such as `SHOP-T12` | **External Ref**, as `zephyr-scale:SHOP-T12` |
| **Name** | **Title** |
| **Folder** | Its **folder**, such as `Checkout / Payments`. A folder that is not there yet is made. In a project without folders, the **Suite** |
| **Priority** | **Priority**. **Normal** is read as **Medium**, and the check says so |
| **Component** | **Feature Area** |
| **Labels** | **Tags** |
| **Coverage**, the issues the case covers | **Requirements**, when the project has requirement links |
| **Objective** and **Precondition** | **Objective** and **Preconditions** |
| The steps of the test script | **Steps**, each with its expected result |
| A script written as one text (plain text or BDD) | **Steps**, one for each line |
| The test data of the steps | **Test Data**, a line for each step, such as `Step 2: Card ending 4242` |

The check also lists the columns it does not import: **Owner (Zephyr Scale)**, **Created By**, **Created On**, **Estimated Time** and the like, and the fields your Zephyr Scale project added, each named like `Field: Automation`. A field with the name of one of [your project's own fields](#your-projects-own-fields) is imported into it. For any other column, open **Map columns and values** and choose what it is imported as.

- **Owner.** The owner of a case in Zephyr Scale is a Jira user, so it is not imported by itself. If the names are the usernames or e-mail addresses of people here, map **Owner (Zephyr Scale)** to **Owner**. A name that is nobody's here is a warning on its row, and the case is imported without an owner.
- **Formatted text.** Zephyr Scale keeps bold text, lists, tables and links in the objective, the precondition and the steps. They are imported as plain text: a list as lines that start with `-` or a number, a link as its text with its address in brackets.
- **Pictures and attachments.** The file holds only the address of a picture, so a picture in a text is left out, and its row says so. Attachments are not in the file. Attach them to the test case afterwards.
- **Priority.** High, Normal and Low are read as High, Medium and Low. To read Normal as another priority, or for a priority your project added, open **Map columns and values**.
- **Status.** Every case is imported as a Draft, and a row whose case has another status in Zephyr Scale says so. An administrator can turn on **Set the status from the file**, and each case then takes its status in Zephyr Scale, such as Approved or Deprecated; see **Moving from another tool** under [Updating cases from a file](#updating-cases-from-a-file).
- **A step that calls another test case** is imported as one step whose text names that case, such as `Test Case Key: SHOP-T1`.
- **Folders with no test case** are not made. The check names them under **Not imported**.

**Importing again.** The import knows a case by its Zephyr Scale key, so the file needs no **ID** or **Version** column. **Add new cases** skips a case that was imported before, and **Update existing cases** updates its test case in the columns the file has, as for a [TestRail export](#testrail-exports).

The reader follows SmartBear's documentation of the export and the files that SmartBear's own converter writes for Zephyr Scale. If a file from your Zephyr Scale is read differently from what this section says, the check shows it before anything is imported: every part of a case that the import has no rule for is listed as a column that was not imported.

### Xray exports

In Xray for Jira Server and Data Center a test is a Jira issue, so tests leave Jira the way issues do: search for the tests in Jira, then choose **Export** and **XML**. **Import** reads that `.xml` file, up to 50 MB and 50,000 cases. The tests of Zephyr Squad (Zephyr for Jira) are Jira issues too, and their export is read the same way.

Each test of the export is one row of the check, in the order of the file. The check says whose tests the file holds (Xray's, Zephyr Squad's, or Jira's when it has the fields of neither) and what Jira's columns were read as:

| In the Jira export | In the test case |
|---|---|
| The key of the issue, such as `SHOP-12` | **External Ref**, as `jira:SHOP-12` |
| **Summary** | **Title** |
| **Test Repository Path** | Its **folder**, such as `Orders / Returns`. A folder that is not there yet is made. In a project without folders, the **Suite** |
| **Priority** | **Priority**. **Highest** and **Blocker** are read as **Critical**, **Major** as **High**, and **Minor**, **Trivial** and **Lowest** as **Low**; the check says so |
| **Test Type**, such as Manual or Cucumber | **Type** |
| **Component** | **Feature Area** |
| **Labels** | **Tags** |
| The issues that the test is linked to as **tests** | **Requirements**, when the project has requirement links |
| **Description** | **Description** |
| The manual test steps | **Steps**, each with its expected result |
| A Cucumber scenario written as one text | **Steps**, one for each line |
| The data of the steps | **Test Data**, a line for each step, such as `Step 2: reason: too small` |

The check also lists the columns it does not import: **Issue Type**, **Assignee**, **Reporter**, **Environment**, **Affects Version**, **Fix Version**, **Links** (the issue's other links) and the like, and the fields of your Jira project, each named like `Field: Sprint`. A field with the name of one of [your project's own fields](#your-projects-own-fields) is imported into it. For any other column, open **Map columns and values** and choose what it is imported as.

- **Other issues.** A search often returns more than tests. An issue is a test when its type is Test, or when it has test steps or Xray's Test Type. Any other issue, such as a story, a precondition or a test set, is left out, and the check counts them under **Not imported**: `Issues that are not tests: 3 (Pre-Condition, Test Set, Story)`.
- **Xray for Jira Cloud** keeps the steps of a test outside the Jira issue, so Jira's export has none. The tests are imported without steps, and the check says `Test steps (the file has none)`.
- **Assignee.** Somebody in Jira is not imported as the owner by itself. The file of Jira Server or Data Center has each person's username: if the usernames are the usernames or e-mail addresses of people here, map **Assignee** to **Owner**. Jira Cloud writes only a person's name, which finds nobody here. A name that is nobody's here is a warning on its row, and the case is imported without an owner.
- **Formatted text.** Jira writes the description and the steps as formatted text. They are imported as plain text: a list as lines that start with `-` or a number, a link as its text with its address in brackets. A picture in a text is left out, and its row says so.
- **Status.** The status of a Jira issue, such as To Do or Done, is a step of its workflow and not the status of a test case. Every case is imported as a Draft, and its row says that the status was not applied. With **Set the status from the file**, which an administrator can turn on, only a status with the name of one here, such as Approved, is applied.
- **Comments, attachments, sub-tasks, votes and time tracking** are not imported. The check names the ones the file holds under **Not imported**.

**Importing again.** The import knows a case by its Jira key, so the file needs no **ID** or **Version** column. **Add new cases** skips a case that was imported before, and **Update existing cases** updates its test case in the columns the file has, as for a [TestRail export](#testrail-exports).

The reader follows Xray's documentation of its fields and the Jira files that SmartBear's converter reads. No export of a real Xray project was at hand to check it against. If a file from your Jira is read differently from what this section says, the check shows it before anything is imported: every part of an issue that the import has no rule for is listed as a column that was not imported.

### qTest exports

qTest Manager exports test cases as an Excel workbook: in **Test Design**, choose **Export Test Case Reports** and then **Test Case Detail**. **Import** reads the `.xlsx` workbook, up to 50 MB and 50,000 cases. qTest downloads the report as a `.zip` file: unzip it and upload the workbook that is in it. If the workbook is an `.xls` file, open it in a spreadsheet program and save it as an Excel workbook (`.xlsx`) first.

In the workbook a case takes several rows: its own fields are on the first, and each of its steps has a row. The import reads those rows as one case with its steps. Each case is one row of the check, in the order of the workbook, and the row names the sheet and the row where the case starts, such as `MD-2 Homepage, row 5`. The check says that the file is a qTest export and what its columns were read as:

| In the qTest workbook | In the test case |
|---|---|
| **Id**, such as `TC-7` | **External Ref**, as `qtest:TC-7` |
| **Name** | **Title** |
| The module of the sheet, such as `MD-2 Homepage` | Its **folder**, `Homepage`. A folder that is not there yet is made. In a project without folders, the **Suite** |
| **Type**, **Description** and **Precondition** | **Type**, **Description** and **Preconditions** |
| **Priority** | **Priority**. **Urgent** is read as **Critical** and **Undecided** as **Medium**; the check says so |
| **Requirements** | **Requirements**, when the project has requirement links |
| **Test Step Description** and **Test Step Expected Result**, a row for each step | **Steps**, each with its expected result |

The check also lists what it does not import: **Attachments**, **Version (qTest)**, **Assigned To**, **Test Step Attachment**, and the fields of your qTest project, each named like `Field: Browser`. A field with the name of one of [your project's own fields](#your-projects-own-fields) is imported into it. For any other column, open **Map columns and values** and choose what it is imported as.

- **Which workbook is read this way.** A workbook is a qTest export when its first row has a **Name** column and no **Title** column, and it has a step column, IDs like `TC-7`, or sheets named like `MD-2 Homepage`. Any other workbook is an ordinary spreadsheet, and only its first sheet is read.
- **Sheets.** Every sheet of a qTest export is read. Without **Merge test cases into one sheet**, each module has a sheet, and its name becomes the folder. The name of a sheet is the module's own name, so a module inside another becomes a folder of its own, not a folder inside the other. A sheet whose first row has no **Name** column is left out and named under **Not imported**.
- **Assigned To.** If the names are the usernames or e-mail addresses of people here, map **Assigned To** to **Owner**. A name that is nobody's here is a warning on its row, and the case is imported without an owner.
- **Formatted text.** qTest keeps formatted text in the description, the precondition and the steps. It is imported as plain text. A picture in a text is left out, and its row says so. Attachments are not in the workbook.
- **Status.** The statuses of qTest, such as New or Baselined, are not the statuses of a test case here. Every case is imported as a Draft, and its row says that the status was not applied. With **Set the status from the file**, which an administrator can turn on, only a status with the name of one here, such as Approved, is applied.
- **A step without a description** that has an expected result is left out, and its row says so.
- **Unused rows and columns.** Excel sometimes stores formatting a long way below or beside the cases. A workbook with far more cells than its cases fill is refused: delete the unused rows and columns, save the workbook and upload it again. This holds for every Excel workbook.

**Importing again.** The import knows a case by its qTest ID, so the file needs no **ID** or **Version** column. **Add new cases** skips a case that was imported before, and **Update existing cases** updates its test case in the columns the file has, as for a [TestRail export](#testrail-exports).

The reader follows Tricentis' documentation of the export. No workbook of a real qTest project was at hand to check it against. If a workbook from your qTest is read differently from what this section says, the check shows it before anything is imported: every column that the import has no rule for is listed as a column that was not imported.

### Large files

A file above 5 MB or 2,000 rows, or feature files above 1 MB together, is checked and imported in the background. The steps are the same: choose the file, read the check, then import. The section shows how far it is, and you can leave the page. A check waits for you for 24 hours; open **Import** again to go on with it, or choose **Discard**.

**Cancel the import** stops it. The cases that were already imported stay, and the result says how many rows were not imported. You can undo them, or import the same file again: the cases that are already there are skipped.

A project has one import at a time. While one is in progress, **Import** shows it to everybody in the project.

### Earlier imports, and undo

Under the form, **Earlier imports** lists the project's imports: the file, who imported it and when, and what came of it. **Report** downloads a CSV file with every row and what happened to it.

A QA lead can take an import back with **Undo**:

- The test cases it added are **deprecated**, not deleted. Their history stays, and **Reinstate** on a test case makes it a Draft again.
- The test cases it updated go back to the earlier version, as a new version.
- A test case that somebody changed after the import stays as it is. The list says how many, and the report names them.
- Folders and suites that the import added stay.

Only an administrator can undo an import that also set statuses. If two imports changed the same test case, undo the newest one first.

### Updating cases from a file

To change many cases at once, export them, edit the file and import it again:

1. **Export** the cases as **Excel, all fields** or **CSV, all fields**. These files hold each case's **ID** and **Version**, and columns the plain Excel workbook does not have: **Test Data**, **Steps JSON** (every step with its action and expected result), **Parameters JSON**, **Owner**, **External Ref** and, with requirement links, **Requirements**. A masked parameter is written without its value. The Excel file has a second sheet with one row for each step, to read; the import reads the first sheet.
2. Edit the file. Leave **ID** and **Version** as they are.
3. In **Import**, choose **Update existing cases**, then the file. The check writes nothing and shows each row's outcome:
   - **Update**: the row changes that case; **Changes** names the fields. Open it to see the old and the new values.
   - **Unchanged**: the row equals the case. Nothing is written and no version is added.
   - **Conflict**: the case changed after the export, and the row says who changed it. It is not overwritten: export it again and reapply the edit.
   - **Create**: a row with no ID is added as a new Draft.
   - **Invalid**: the reason is shown, for example an ID that is not a case of this project.
4. The button says what it will do (**Update 12 and add 3 cases**). Each updated case gets one new version, whose summary names the file and the row, and one audit entry.

What an update applies: only the columns the file has. An empty **Objective**, **Preconditions**, **Expected Result**, **Feature Area**, **Suite**, **Description**, **Test Data** or **Tags** cell clears the field; an empty **Type**, **Priority**, **Severity**, **Automated** or **Automation Status** cell keeps the stored value. Steps change only from **Steps JSON**, never from **Steps**, which holds no expected results. Shared steps in it stay shared while their text is the one the project has for that version; steps edited in the file become the test case's own, and the check says so. **Folder path** (there while the project has folders) moves the case: write the names from the top with slashes between them, for example `Checkout/Payments`; an empty cell takes the case out of its folder. An empty cell in a **Field:** column clears that field, unless the field is required. **Owner** changes the owner, and an empty cell makes the author the owner again. **Requirements** gives the case exactly the links in the cell. **Status** is not changed, and a deprecated or archived case is not edited.

**Moving from another tool.** An administrator sees **Set the status from the file** in **Import**. With it, each case takes the status in the **Status** column (for example Approved or Deprecated) without a review. Each change has its own version and audit entry, and nobody is recorded as the approver. A case that is in review keeps its status, and a project that asks for [electronic signatures](/docs/concepts#e) does not take Approved, Active or Rejected from a file. Use it once, for the move.

**External ref**, on a case and in its form, is the case's ID in that other tool: the tool, a colon and the ID, for example `testrail:C1234`. Only one case of a project can have a given one, so importing the same file twice does not add a case twice.

If one case's steps or parameters are longer than an Excel cell holds (32,767 characters), **Excel, all fields** is refused and says so: use **CSV, all fields** or **JSON**.

### A case's timeline

An authored case's **Timeline** tab lists everything that happened to it, newest first: every saved version (who saved it, and whether a person, an AI generation or an API key did), each review request and decision with its notes, comments, every plan execution (with the case version the latest one ran against; an older one says "version not recorded"), each run of its automated test with the build and branch, the defects raised on those runs, and each requirement linked or unlinked. The chips narrow it: **All**, **Changes**, **Reviews**, **Comments**, **Executions** and **Defects**. **Load more** reads further back; "Start of the timeline." marks the end.

The automated runs and defects are those of the case's automated test (the observed test promoted from it, else the one with its fingerprint) in the case's own project only. A case with no automated test says "No automated test is linked to this case; plan executions are shown." An entry with nobody recorded reads "by not recorded". **History**, **Reviews** and **Comments** stay as they are: **History** is where versions are compared and restored.

### Requirements

With the `test_case_requirement_traceability` feature flag on for the project, a case's **Details** end with **Requirements**: the requirement keys someone typed on it (for example `REQ-PAY-07`), each with an optional title, its link type (**verifies**, **partly verifies** or **related**) and who added it. **Add requirement** and **Remove** need `TESTER` or higher, one project selected and a case that is not deprecated or archived. Keys are compared after brackets around the key are dropped, spaces collapsed and letters upper-cased, so `[REQ-12]`, `(req-12)` and `REQ-12` are one key; a case links each key once. Clicking a key filters the list to the cases that link it (the **Requirement:** chip under the filter bar removes the filter); its title opens the requirement.

**More › Requirements** lists every requirement of the project with two answers. **Covered** is what the links say: a test case that is not deprecated or archived **verifies** the requirement (**Partly covered**: only **partly verifies** links; **Related only**; **No test case**). **Verified** is what the results say: the newest result of every test case that covers the requirement, from closed test plan runs.

| Result | When |
|---|---|
| **Verified** | A test case that verifies it passed, and none of its test cases failed or is blocked. |
| **Partly verified** | Only test cases that partly verify it passed, and none failed or is blocked. |
| **Failed** / **Blocked** | A test case that covers it failed, or is blocked. |
| **Not run** | It has test cases, and none has a result in a closed run. |
| **Not covered** | No test case covers it. |

Automated results do not count, and neither does a run that is still open. Click a number above the list to see only those requirements. **Release** counts only the runs of that release; with a release or a baseline chosen, a test case that ran in several environments counts with its worst result. **Test cases of** takes a baseline: the links as they were frozen, and only results recorded on the frozen versions. With test plan runs off for the project, only the coverage is shown.

**Grid** shows the same page as a matrix: one row per requirement, one column per test case, a mark where they are linked.

Click a key to open the requirement with its description, its link, where its key is known from, and its test cases with their last results. A QA lead, a product manager or an administrator can:

- **Add requirement**: a key, and if you like a title, a description and a web address. The key cannot be changed later.
- **Edit** the title, the description and the link. A key that nobody added (it was typed on a test case, or named by an AI generation or a knowledge source) gets the same with **Add details**.
- **Retire** a requirement that no longer applies. It keeps its test cases and is no longer counted or offered. **Retired** lists those, with **Restore**, and with **Delete** for one that no test case links.

**Look up in a tracker** fills in titles and status from Jira, GitHub or GitLab, over the connection the project already has. It is off until someone chooses a tracker. Keys that name an issue are looked up: `PAY-12` in the Jira project of the TestLookup project, `#12` or `GH-12` in its GitHub repository, `#12` or `GL-12` in its GitLab project. They are looked up when you turn it on, then hourly, each key at most once a day; **Look up now** asks again. A title that someone typed stays. Nothing is written to the tracker, and nothing is looked up in [offline mode](/docs/concepts#o).

The **Requirement coverage** card in **Insights** counts the links: **Requirements covered** `12 of 15` (always both numbers). A project's known requirements are the ones someone added, the keys typed on its cases, the requirement ids of its generation batches and the requirement ids found in its active knowledge sources, without the retired ones. The gaps say why: "No case links it.", "Only "related" links: no case verifies it." or "Only partly covered.", and where the key is known from (a generation batch's claim that cases cover it is shown, but only a link counts). **Show all gaps** pages through them; the card also counts the approved or active cases that link no requirement. With no key known yet the card says "No requirement keys are known to this project yet: add one to a test case."

**Export links**, on the card and in **More › Requirements**, downloads every link as **CSV**, **Excel** or **JSON**: one row per link with the requirement's title and state, the case and its status, the link type, who linked it and when, and the case's last result with its run. A requirement that no case links has a row with no case. In **More › Requirements** the file is for the release and the baseline you chose.

The flag is on for a new installation and off for an upgraded one; an administrator turns it on under [Feature flags](/docs/administration#feature-flags). With it off, none of this is shown and the search placeholder does not mention requirements.

### Authored test cases and reviews

Authored cases follow a lifecycle: **draft → review requested → under review → approved → active**, with **needs update**, **rejected**, **deprecated** and **archived** along the way. The **Details** toolbar offers the moves you can make now; the **Lifecycle** tab shows every action, and a disabled one says why.

Each project decides whether a case needs an approved review before it becomes Active: **Require review before a test case becomes Active**, in the project's **Edit** on **Projects** (`QA_LEAD` or higher). It is **off** by default, for every project.

- **Review off**: a case moves straight between Draft and Active (**Make active**, **Back to draft**), and a Needs update case can be made Active again. **Request review** stays available for a team that wants a second pair of eyes on one case.
- **Review on**: a Draft reaches Active only through a review. Request it, a reviewer claims and approves it, then make it Active. A QA lead or administrator who wrote the case may approve it themselves, with a reason (**Approve my case…**); a QA engineer cannot approve their own case.

| Action | From (review on) | Also, with review off | Who |
|---|---|---|---|
| **Request review** | draft, rejected; approved or active once edited after approval | — | `TESTER` or higher |
| **Withdraw review** | review requested | — | The author, or a QA lead |
| **Claim review** | review requested | — | `QA_ENGINEER` or higher |
| **Unclaim review** | under review | — | The reviewer who claimed it, or a QA lead |
| **Approve** | under review | — | The reviewer who claimed it, never the case's author. Needs review notes. A QA lead or administrator approving a case they wrote: from review requested (or under review, claimed by them), with a reason |
| **Reject**, **Request changes** | under review | — | The reviewer who claimed it. Needs review notes |
| **Activate** (**Make active**) | approved | draft, needs update | `TESTER` or higher |
| **Flag stale** (**Needs update…**) | approved, active | — | `TESTER` or higher, with a reason |
| **Revise** (**Back to draft**) | rejected, needs update | active | `TESTER` or higher |
| **Deprecate** | draft, rejected, approved, active, needs update | — | `QA_LEAD` or higher, with a reason |
| **Archive** | deprecated | — | `QA_LEAD` or higher, with a reason |
| **Reinstate** | deprecated, archived | — | `QA_LEAD` or higher, with a reason |

A viewer can take none of these actions.

Editing never changes the status: an Active case stays Active when you edit it. With review on, editing the steps, the overall expected result or the preconditions of an approved or active case marks it **Edited after approval**: the **Details** toolbar says since which version, and **Request review** moves it to review requested until a reviewer approves the new definition (plans that already hold it keep it). Editing only the title, tags, priority, owner, suite or other details marks nothing. Every save and status change keeps a full version and an audit entry.

Cases waiting for review are on the **Approvals** tab here and in your [Inbox → Approvals](/docs/inbox#test-cases).

The lifecycle is controlled by the `test_case_lifecycle_v2` feature flag, which is on by default. With it off, the **Lifecycle** tab disappears, the **Details** toolbar offers no status moves (only **Edit**) and **Details** offers **Request Review**, the bulk bar has no **Change status**, and the row action is **Delete** (which deprecates the case) instead of **Deprecate**.

### Plans, strategy and duplicates

- **Plans** — group cases into a test plan for a release or initiative (**New Plan**, or **AI Create Plan**), and export a plan to Word or PDF. **Results** beside them downloads the plan as data, **Excel** or **CSV**: one row per case with the version it is pinned to, the version it was run against, the result, the tester, the date, the notes and the duration. **Link Suite** adds the suite's Approved and Active manual cases; tick **Also add cases that are not Approved or Active** to add its Draft and In review cases too. Each suite in the list shows how many authored cases it has. Deprecated and archived cases are never linked, and the toast says how many were left out. **AI Create Plan** picks approved and active cases only. Recording a result remembers the version of the case it ran against: the **Ran against** column shows it (`v3 · case now v5` once the case has changed since), and the version opens the steps as they were when it ran. A result recorded before this was tracked says "not recorded". A case added to a plan is pinned to the version it has at that moment: the **Pinned to** column shows it (`v3 · case now v5` once the case has changed), the pinned version opens the steps to run, and **Update to latest** moves the item to the case's current version. An item added before pinning existed reads **follows the case** and offers **Pin to v5**. **History**, beside **Test cases** on an open plan, lists every version of the plan: who changed it, which fields, and which cases were added, removed or moved to another version. **Restore this version** says what will come back and which results will be deleted before it changes anything, and writes the old plan as a new version; the plan's status is not restored. Recording a result is not a change to the plan and writes no version.
- **Clone** on a plan's card makes a new draft plan with the same test cases, order, priorities and pinned versions. The dates, the person and the results are not copied. The card says which plan it was cloned from.
- **Delete** on a plan (a QA lead) removes a plan nobody has recorded a result in, with its runs and its history. Its test cases stay. A plan with a result, also in an earlier run, cannot be deleted; the page offers **Archive plan** instead.
- **Test plan runs** — run a plan as often as you need and keep every result. **Runs**, beside **Test cases** on an open plan, lists its runs with the state, the environment, the release, the build and the counts. **Start a run** copies the plan's test cases with their pinned versions into a new run; the plan then shows that run, and the earlier ones keep their results. In a run, click a test case to open it beside the list with its steps. Give each step a result and, if you like, a note; the result of the test case follows from the steps. If you choose another result although a step failed, say why in the notes. **Save and next** goes to the next test case without a result. Recording again adds a result: the earlier ones stay listed under it. **Close run** makes the results read-only, and says first how many test cases have none. A QA lead can **Reopen** a closed run with a reason. Test cases added to the plan later are offered as **Add to this run**. **Results** on the plan then downloads one row per result of every run. To copy the runs to another project or install, tick **Include test plan runs and their results** when you export the project on [**Admin → Project → Project data**](/docs/administration); tick **Include files attached to test cases and results** as well to take the files attached to results along.
- **Environments of a run** — tick where you test when you start a run: one run is started for each environment. **Environments**, above the list of plans, opens the project's list, which a QA lead edits.
- **Assigning test cases** — in an open run, a QA lead chooses **Assign**, ticks some test cases or takes a suite or the whole run, and picks a person. The person gets a notification and finds the test cases under [**Inbox › My executions**](/docs/inbox#my-executions). A tester cannot record the result of a test case that is assigned to someone else; a QA engineer or a QA lead can.
- **Run report** — **Report**, beside **Test cases** on a run: how many test cases were left to run over time, the failed and blocked ones with their notes, and the results by suite, by tester and by environment. **Export results** downloads the run as Excel or CSV. A run that names a release also shows on that release's [gate](/docs/releases#evaluating-the-release-gate).
- **Turning runs on** — if an open plan has no **Runs**, an administrator can turn on `test_plan_runs` in **Admin → System → Feature flags**.
- **Strategy** — **Generate Strategy** drafts a test strategy with AI: objective, scope, test types, risk assessment, entry and exit criteria, environments and automation approach. The header shows its version, its label, and who approved which version and when; it says so when the text has changed since the approval. **History** lists every version: who saved it, what changed (for a list such as the exit criteria, the entries added and removed) and, with **Show the text**, the whole document as it was. **Restore this version** brings an old text back as a new version; the status, the label and the approval stay as they are. Export to Word or PDF; both print the version and the approval.
- **Baselines** — a named set of test cases kept exactly as they are now, for example the ones a release is tested with. Editing a case later does not change the baseline. **New baseline** (`QA_ENGINEER` or higher, one project selected) asks for a name and, if you like, a release, and what to freeze: the test cases some filters select, one suite, or a test plan. The filters include a folder and the project's own fields. It starts with Approved and Active cases and says how many test cases will be frozen before you create it. A plan is frozen at the versions it is pinned to. Open a baseline to see each test case with its frozen version and what happened to it since: unchanged, changed (**Show changes** lists the difference), deprecated or archived, or no longer in the project. **Compare** shows which test cases were added, removed or changed between two baselines. A baseline cannot be edited. To correct one, choose **Replace**: it makes a new baseline and marks the old one as replaced. A QA lead can **Delete** one with a reason. **Export** downloads the test cases as **Excel**, **CSV** or **JSON**. A baseline that came with an imported project also shows **Digest in the source project**, the digest it had there. If the section is not under **More**, an administrator can turn on `test_baselines` in **Admin → System → Feature flags**.
- **Electronic signatures** — a project can ask people to sign their decisions with their password or authenticator code and to say what the signature means: Reviewed, Approved or Verified. A QA lead turns it on with **Require an electronic signature on test management decisions**, in the project's **Edit** on **Projects**; it is off by default. Then approving or rejecting a test case, approving a strategy, creating a baseline and closing a test plan run each ask for a signature. If what you are signing changed since you opened the form, nothing is saved and you sign again. The signatures are listed in the **History** tab of a test case, on the strategy, the baseline and the run, and in their exports, with a warning if the signed content was changed afterwards. Turn on **Require review before a test case becomes Active** too, or a Draft can still be made Active without an approval.
- **Duplicates** — likely duplicate test cases, banded **Exact**, **Strong** or **Possible**, which you merge or dismiss. Needs one project. A pair whose case was deprecated or archived leaves the list and its count, and comes back if the case is reinstated.
- **Suites** — the case count of a suite leaves out its deprecated and archived manual cases; the suite's own list still shows them.
- **Audit log** — every change to the catalogue: when, what, who. Click an entry to see the old and the new values, and the name in it to open the test case, plan or run. Besides cases, plans and strategies it records folders and moves between them, the project's own fields and templates, shared steps, requirement links, suite edits, suite owners, review [verdicts](/docs/concepts#v) on a suite's run, merged and dismissed duplicates, and moves of automated tests between suites. Filter it by **Entity type**, **Action** (several at once), **Actor** (a member of the selected project) and **From** / **To**; both are whole days and the **To** day is included. A QA lead of the selected project, or an administrator, can **Export** what the filters show as **CSV** or **JSON**. More than 50,000 entries are written in the background, up to 100,000 in one file, and download when they are ready. The JSON file is signed, and `testlookup audit verify-export` checks it without a server. After the download the tab shows the number of entries, the file's SHA-256 digest and the newest signed checkpoint of the audit table. The digest is computed over the entries as JSON, so check it against the JSON file. Each download is recorded in the settings audit log.

### Generating from documents

Choose a project and open **Knowledge** or **AI Generate → From documents**. A QA engineer can select registered project sources, add a prompt and choose **Preview Evidence**. The form shows when no source excerpts can be used. If a selected source was withdrawn or belongs to another project, reselect the sources before trying again. Grounded generation requires **Knowledge RAG** for the project and a reachable language model. An administrator can pause it for one project under **Admin → System → Feature flags** (`knowledge_rag`). The tab then shows "Knowledge RAG is not enabled" and a new request is refused. A request that was already running still saves its drafts, and saved drafts stay reviewable. If document retrieval is disabled, **AI Generate → From a description** remains available for drafting from pasted requirements when its model is available.

**Generate Test Cases** saves generated cases as Draft. Expand **Steps and expected results** and check **Citations** before choosing **Accept draft** or **Reject draft**. A case with no verified citations needs a manual evidence check. **Reject draft** moves the case to the rejected status. Accepting a generation result leaves the case in Draft. Open it through **Open draft** and use the existing review and activation actions. **Saved citations** in the case details reloads excerpts saved at generation time and flags citations the service has marked stale. Check the current source before relying on a saved excerpt. Use the operator guide in the repository (`user-guide/knowledge-base.md`) to register and refresh sources.

## Ownership and assignment

- **Suite owners** are set per suite on the **Suites** tab of **Test cases** (**Add test suite** or **change** next to the owner; `QA_LEAD` or higher).
- **Ownership rules** (**Admin → Project → Ownership**) map tests to teams by suite name, component or class, package, path or feature label, with glob patterns and priorities, and can be imported from a CODEOWNERS file.
- **Assignment** puts a specific failure in someone's [Inbox](/docs/inbox). New failures are assigned automatically to the suite owner, else a path or CODEOWNERS owner, else one of the project's QA leads; see [How failures get assigned](/docs/inbox#how-failures-get-assigned).
- **Team channels** (**Admin → Project → Team channels**) send each owning team's alerts to that team's own Slack, Teams or email channel.

Failures that fall through to the project's synthetic default QA-lead account are why a QA lead's **Inbox** opens on the team view.

## Project scope

Everything here is project-scoped. Suites, ownership and assignments never cross a project boundary.

## Related

- [Your inbox and approvals](/docs/inbox)
- [Investigating failures](/docs/failure-analysis)
- [Concepts and terminology](/docs/concepts)
