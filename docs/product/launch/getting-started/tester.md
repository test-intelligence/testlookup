# Getting started for testers

This guide is for the person who runs manual tests that someone else has planned. TestLookup is open-source software test intelligence: it stores automated test runs, and it also holds test plans that people run by hand. As a tester you find the test cases assigned to you, open the test plan run they belong to, record a result and a note for each step, attach files, and raise a defect when a test fails. No step in this guide needs a language model.

**How this guide was checked:** checked in code only, at commit `efda6699e`. The steps were not walked on a running instance, and it has no screenshots yet.

## Before you start

You need:

- A running TestLookup instance. If nobody has installed TestLookup yet, start with the [platform administrator guide](platform-administrator.md).
- An account with the **Tester** role in the project. Roles are ranked Viewer, Tester, QA Engineer, QA Lead, Admin. For anything you change, the lower of your instance role and your project role applies.
- The feature flag `test_plan_runs` turned on for the project. It is on for a new install and off for an install that was upgraded. See [If test plan runs are off](#if-test-plan-runs-are-off).
- A test plan with test cases in it, and an open run of that plan. A QA Lead usually starts the run and assigns its test cases. A Tester can also start a run (step 2).

Nothing here needs a language model or an outside service. The one exception is the optional Jira box on the defect form in step 6, which needs Jira set up and offline mode off. Offline mode is on by default.

## 1. Find your assigned work

1. Sign in and click **Inbox** in the sidebar.
2. Open the **My executions** tab. The number on the tab counts your assigned test cases that have no result yet.

The tab lists the test cases of open test plan runs that are assigned to you, the longest assigned first. Each row shows **Test case**, **Test plan run**, **Environment**, **Status** and **Assigned** (when, and by whom).

- **To run** shows only the cases with no result. **All in open runs** also shows the ones you have already recorded.
- The project chosen in the top bar narrows the list. With all projects chosen, the list covers every project you can open and names the project on each row.
- When nothing is waiting, the tab reads "No test cases are waiting for you to run."
- A closed run is not listed.

When a QA Lead assigns test cases to you, you also get one notification in the app for that assignment, however many cases it covers. No email is sent for it. The notification opens the run.

Assigning needs the QA Lead role. A case can be assigned to any active project member with the Tester role or above.

## 2. Open the test plan run

Click a row in **My executions**. The run opens on the **Plans** tab of **Test cases**, with your test case open beside the list. If the run belongs to another project, TestLookup switches to that project first.

You can also reach a run without the Inbox: **Test cases**, **Plans**, click a plan, then **Runs**, then the run. If the plan has no run yet, **Start a run** is there, and a Tester can use it.

The top of the run shows its name, **Open** or **Closed**, a progress line such as "10 of 20 run: 7 passed, 2 failed, 1 blocked", and **Environment**, **Release**, **Build**, **Plan version**, **Started** and **Closed**.

Below it are two views: **Test cases** and **Report**.

In **Test cases**:

- The buttons above the list filter by result: **All**, **Not run**, **Passed**, **Failed**, **Blocked**, **Skipped**. A status with no cases is left out.
- The **Assigned to** list has **Assigned to anyone**, **Assigned to me** and **Assigned to nobody**.
- **Search title or suite** finds a case by its title or suite.
- The table shows **Test case**, **Suite**, **Version**, **Assigned to**, **Result**, **Tester** and **Recorded**. With a test case open beside the list, only **Test case** and **Result** are shown.

A run holds each test case at the version it had when the run was started. If the case was edited later, the version reads, for example, "v3, case now v5", and you run the steps of v3.

## 3. Record a result for each step

Click a test case. A pane opens beside the list with the case's **Objective**, **Preconditions** and **Test data** when it has them, then its **Steps**. Each step shows what to do and, when the case has one, an **Expected:** line.

1. Do step 1 in the system you are testing.
2. Under the step, choose **Passed**, **Failed**, **Blocked** or **Skipped**. Click the chosen button again to clear it.
3. Once a step has a result, a **Note (optional)** box appears under it. Write what you saw. A step note holds up to 5,000 characters.
4. Repeat for each step. **Pass all steps** (shown when the case has more than one step) marks every step as passed. After you have marked some, it reads **Pass the other steps** and passes the rest.

You do not have to mark every step. A result can be saved with only some steps marked, or with none, if you choose the **Result** yourself (step 4).

If the test case has no steps, the pane says "This test case has no steps. Record a result for it as a whole."

## 4. Save the result

Under the steps is the **Result** box.

- **Result** has the same four buttons: **Passed**, **Failed**, **Blocked**, **Skipped**. If you leave them alone, the result follows from the steps and is marked "from the steps": failed if any step failed, otherwise blocked if any step is blocked, otherwise passed if any step passed, otherwise skipped.
- **Notes** is a note for the whole result, up to 20,000 characters.
- **Minutes** is optional: how long the test took, as a whole number.

If a step failed and you choose a result other than Failed, you must write a note. The form says "A step failed. Record the result as failed, or say in the notes why it is not."

Click **Save** to stay on this test case, or **Save and next** to save and open the next test case with no result. You see "Recorded as passed" (or the status you recorded). When no case is left, you see "Every test case in this run has a result."

Things to know:

- **Every result is kept.** Saving again adds a new result. It does not replace the earlier one. The newest 100 are listed under **Results**, newest first, with who recorded each one and when.
- **A case assigned to someone else.** A Tester cannot record a result on it. The pane shows who it is assigned to and that only that person, a QA engineer or a QA lead can record its result. A case assigned to nobody takes a result from any Tester.
- **A closed run.** It takes no more results and no more files. Only a QA Lead can reopen it, and must give a reason.
- If you have typed something and move to another test case, TestLookup asks "Discard the result you have not saved?".

## 5. Attach a file to a result

You can add files in two places:

- **In the Result box, before you save.** Click **Attach files**, drop files on the box, or paste a screenshot. The files are attached when the result is saved.
- **On a saved result, under Results.** Click **Attach files** on that result, or drop files on it.

Limits:

| Limit | Value |
|---|---|
| File types | `png`, `jpg`, `jpeg`, `gif`, `webp`, `pdf`, `txt`, `log`, `csv`, `json`, `xml`, `har`, `zip`, `mp4`, `webm` |
| Size of one file | 25 MB by default. An administrator can change it with the `EVIDENCE_MAX_FILE_BYTES` setting, up to 50 MB |
| Files on one result | 10 |
| When | Only while the run is open, and only on a case you may record a result for |

A file is recognised by its extension and its content is checked against it, so a renamed file of another type is refused. An empty file is refused. HTML and SVG files are not accepted.

You can remove a file you attached while the run is open, as long as the case is not assigned to someone else. Removing a file that someone else attached needs a QA engineer or a QA lead. Every project member can download the files of a result.

## 6. Raise a defect from a failed result

A defect can be raised only from a result that is **Failed**. The buttons stay available after the run is closed.

1. Under **Results**, find the failed result and click **Create defect**. The **New defect** form opens.
2. The form is filled in for you. **Title** is the test case title, with the failed step numbers added. **Description** lists the test case and version, the run and plan, the steps with their results and notes, your notes, and the names of the attached files. **Severity** is suggested from the test case's severity. **Component** comes from the case's feature area.
3. Check the title and description. Pick the **Severity**: **P0 — Blocker**, **P1 — High**, **P2 — Medium** or **P3 — Low**.
4. Click **Create defect**.

**What happens to a defect a Tester raises.** It always waits for a QA lead. The form says "A QA lead approves it in Inbox › Approvals first." and after you create it you see "Defect created. It waits for a QA lead to approve it." On the result, the defect is listed with **Waiting for approval** next to it. This is true at every severity, because the Tester role cannot create a defect on its own. A QA engineer's P2 or P3 defect with no Jira issue is created without approval.

**Jira.** If Jira is set up for the project and offline mode is off, the form has a box **File it in Jira too (project KEY)**, where KEY is the Jira project of your TestLookup project. The Jira issue is filed only when the QA lead approves the defect. With offline mode on, which is the default, the form reads "Offline mode is on, so no Jira issue can be created." and the defect stays in TestLookup.

**Link a defect.** If the failure is already known, click **Link a defect** instead. Search by title or Jira key and click **Link** next to an open defect of the project. Defects linked to another result of the same test case are listed first. A closed defect cannot be linked.

One result can have several defects, and one defect can be on several results. You can take a defect off a result if you linked it. The defect itself stays.

## What a Tester can and cannot do elsewhere

**You can open** every sidebar page a Viewer can: **Home**, **Inbox**, **Runs**, **Failures**, **Flaky tests**, **Trends**, **Suites**, **Test cases**, **Reports** and **Run gate**. **Ask AI** appears only when its flag is on and the analysis mode uses a language model.

**You can also**, in test plans:

- Create and clone a test plan, change its status, add test cases to it (**New Plan**, **Link Suite**), and restore an earlier version in **History**. **Remove** on a test case's row takes it out of the plan.
- Create, clone and edit test cases (**New test case**).
- Start a run, edit an open run, close it, and delete a run that has no results.
- Record results, attach files, and raise or link defects, as described above.

**You cannot**:

| Action | Role it needs |
|---|---|
| See **Releases** in the sidebar | QA Engineer |
| See **Admin** in the sidebar | QA Lead |
| Upload or send test results | QA Engineer |
| Create a suite, or delete a test case | QA Engineer |
| Correct a failure's category, or start an analysis | QA Engineer |
| Create a defect without approval | QA Engineer |
| Create your own API keys | QA Engineer |
| Record a result on a case assigned to someone else | QA Engineer |
| Use **AI Create Plan** | QA Engineer |
| Assign test cases in a run (**Assign**) | QA Lead |
| Reopen a closed run (**Reopen**) | QA Lead |
| Delete a test plan | QA Lead |
| Propose or approve a quarantine | QA Lead |
| Turn a feature flag on or off | Admin |

In **Inbox**, **Approvals**, you do not see the defect you raised. The **Defects** list there is shown to QA leads only. Your defect is listed on **Failures**, **Defects** as an open defect while it waits. Its row says **Waiting for approval**, and a tab of that name lists only such defects.

## If test plan runs are off

The flag `test_plan_runs` controls everything in steps 1 to 6.

| Install | Default |
|---|---|
| New install (the database had no user and no project when it was set up) | On |
| Upgraded install | Off, until an administrator turns it on |

With the flag off:

- **Inbox** has no **My executions** tab.
- An open plan on **Test cases**, **Plans** has two views, **Test cases** and **History**. There is no **Runs** view and no **Start a run**.
- Opening a link to a run shows "Test plan runs are off for this project" and `An admin can turn them on in Settings › Feature flags.` (that is **Admin → System → Feature flags**)
- In the plan's **Test cases** list, each row still has three buttons for a Tester: **passed**, **failed** and **blocked**. One click records a result for the whole case. There are no steps, no note, no skipped status, no files and no defect form there. The plan shows one result for each case, the latest.

Only an Admin can change a feature flag. Ask yours to turn on `test_plan_runs`. The [feature flags reference](../../../operations/feature-flags.md) has the details.

## What this guide did not cover, and limits

- **Not walked.** This guide was written from the code. The labels are the ones in the code, but nobody has followed the steps on a running instance yet.
- **Planning.** Writing test cases, building a plan, choosing environments and assigning work are covered in the [test case management guide](../guides/test-case-management.md).
- **The Report view** of a run was not covered.
- **Closing a run.** **Close run** is offered to a Tester. It asks you to confirm and asks for no reason. If the project requires electronic signatures (off by default), you also choose a **Meaning** and enter your password or authenticator code, then press **Sign and close run**. A closed run takes no more results, and reopening it needs a QA lead, so leave closing to whoever owns the run unless you were asked to do it.
- **No scheduling.** A manual run cannot be scheduled. Someone starts it.
- **One run, at most 20,000 test cases.** One result can carry results for at most 500 steps.
- **Malware scanning** of attached files depends on whether your administrator has set up a scanner. This guide did not check how.
- **Email.** An assignment gives a notification in the app only.

## Next

- [Test management](../../../../user-guide/test-management.md): the reference for test cases, plans and runs.
- [Roles and permissions](../../../../user-guide/roles-and-permissions.md): what each role can do.
- [Defects](../../../../user-guide/defects.md): the Defects page and the Jira connection.
- [Feature flags](../../../operations/feature-flags.md): defaults for a new install and an upgraded one.
- [Test case management guide](../guides/test-case-management.md): authored cases, plans and test plan runs from the planner's side.
- The in-app guide at `/docs/inbox` and `/docs/test-management` on your instance.
- Other getting-started guides: [QA engineer](qa-engineer.md), [QA lead and release manager](qa-lead-release-manager.md), [developer and SDET](developer-sdet.md), [platform administrator](platform-administrator.md), and the [index](./README.md).
