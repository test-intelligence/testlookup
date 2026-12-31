# Your inbox and approvals

**Inbox** (`/my-failures`) is your personal queue: the failures assigned to you, and the decisions waiting for you. It has four tabs: **Assigned to me**, **Approvals**, **Activity** and **Insights**. In a project with test plan runs there is a fifth, **My executions**. The badge on **Inbox** in the sidebar counts the failures assigned to you across all projects in the last 30 days, so it can be larger than the list for one project; the list then says how many more are in other projects. The old `/reviews` address opens the **Approvals** tab.

## How failures get assigned

When a run finishes, every failed or broken test that nobody owns yet is assigned automatically, to the first of:

1. the **suite owner** set for its suite;
2. the owner from a **path rule or CODEOWNERS** match (a Java, Kotlin or Groovy trace counts once the project lists its Java source roots on [Ownership](/docs/administration#ownership));
3. one of the project's **QA leads**, spread evenly (this includes the project's default QA-lead account);
4. the **project manager**;
5. one of the **administrators**, spread evenly.

If none exists, the failure stays unassigned. A failure you reassigned by hand is never taken back by a later run. Suite owners and ownership rules are set by QA leads; see [Test management](/docs/test-management#ownership-and-assignment).

## Assigned to me

The list shows the failed and broken tests assigned to you that are still **Pending review**, within the window you pick (24h, 7d, 14d or 30d). It refreshes every 30 seconds.

Each row shows the test (with its error, the step it failed at, and why it was assigned to you when a CODEOWNERS or path rule did it), the suite, the run, how many times it failed, and how long it has waited. Click a row to open the test result. Empty, the tab says **You're caught up**.

The **search** box keeps the failures whose test, suite or error contains what you type. Click the **Test Suite** or **Age** header to sort by it; a third click returns to the list's own order. **Show** switches between **Pending review** and **Triaged**, the failures that already have a status (most recently triaged first, each with its status, its notes and when it was set). The number on the tab always counts what is still pending.

**QA leads and administrators** also get a **Scope** filter: **mine** (assigned to you) or **team** (every unresolved failure of the projects they lead). A QA lead needs that role in the project too: in a project where they are, say, a viewer, they see their own failures only. For them **team** is the default and the tab reads **Team failures**, because most automatic assignments land on QA-lead accounts and an individual "mine" list can look empty.

### Resolving a failure

**Update status** sets what you found. Anything other than pending review removes the row from the pending list:

| Status | Use it when |
|---|---|
| **No action needed** | You looked; the failure is understood or expected. No further action |
| **Defect created** | It is a real product bug. **Open defect form** opens the New defect form under the row with the test, the suite and the error filled in; creating the defect sets the status, and the note names the defect. **Set status only** is for a defect already logged elsewhere: put its link in the notes (see [Investigating failures](/docs/failure-analysis#promoting-to-a-defect)) |
| **Automation script issue** | The test is broken, not the product |
| **Flaky test** | It flips without a code change. It shows as **Flagged** on the Failures page; see [Flaky tests](/docs/flaky) |
| **Won't fix** | Real, but deliberately not being fixed |

Notes are optional (up to 2,000 characters). The assignee, or a QA lead or administrator in the project, can update a failure's status.

After a change, a line above the table says what was set and offers **Undo**, which puts each failure back to the status and notes it had (a defect created on the way stays on the Defects page). **Show triaged** opens the Triaged list, where **Update status** changes a failure's status again or puts it back to **Pending review**.

To set one status on several failures, tick their rows (the box in the header ticks the whole page), choose the status next to **Set status to** and press **Apply**. The page asks first with the number of failures, then reports how many were changed and how many were refused; the refused ones stay ticked. **Defect created** is not offered there, because it opens the defect form for one failure.

**Reassign** (QA leads and administrators) moves a failure to the suite owner or to a QA engineer in the project. If neither exists, add a QA engineer to the project first (**Admin → Project → Members & access**). Each reassignment is recorded in the project's [Activity log](/docs/administration#activity-log) (`Failure <test> reassigned from <A> to <B>`); choosing the person it is already assigned to changes nothing and records nothing.

## My executions

The test cases of open test plan runs that a QA lead assigned to you, first the ones without a result. The tab is there when the project has test plan runs on; its number is how many are still to run. Each row shows the test case, its plan and run, the environment, its result, and who assigned it. Click a test case to open its run at that test case and record the result. Choose **All in open runs** to see the ones you already ran. When a run is closed, its test cases leave the list. See [Plans, strategy and duplicates](/docs/test-management#plans-strategy-and-duplicates).

## Approvals

**Approvals** collects the decisions waiting on someone in the selected project. It needs one project selected. The **source** filter shows **All**, or one kind:

- **Run reports** — reports produced by the [analysis pipeline](/docs/concepts#a), waiting for a human review.
- **Quarantine proposals** — tests proposed for [quarantine](/docs/concepts#q), the same list as **Flaky tests → Proposed**.
- **Test cases** — authored test cases waiting for review.
- **Defects** — promoted defects waiting for a QA lead's approval. Shown to the **project's QA leads and administrators only**.
- **Agent actions** — actions an AI agent proposed, waiting for a decision, and the ones recently decided. Shown to the **project's QA leads and administrators only**.

Anyone in the project can see the first three queues; the decision buttons depend on your role. The **Defects** and **Agent actions** sources, and their counts in the tab badge, are there only for the project's QA leads and administrators.

### Run reports

Every report the analysis pipeline produces enters this queue as **Awaiting review**. A state filter shows **Pending** (the default), **Accepted**, **Rejected**, **Superseded** or **All**. Each row says what the report is about: the run's **suite**, its **build**, its **verdict** (Go, Conditional or No-Go; a dash while the run has none), how many tests **failed** in it, and how long the report has waited. **Open report** opens the run's **Analysis** tab so you can read the report and its evidence first.

To decide (QA leads and administrators):

1. **Accept**, or **Reject**.
2. For a rejection, choose the **Reason**: **Wrong category**, **Unsupported claim**, **Missing evidence**, **Contradiction**, **Stale data** or **Other**. **Notes** are optional.
3. **Confirm accept** or **Confirm reject**.

The report then carries a banner wherever it is shown: **Draft: awaiting human review** (with **Open review queue**), **Reviewed and accepted**, **Rejected by a reviewer**, or **Superseded by a newer report** when a later analysis of the same run replaced it. Reviews are refused to API keys; and when a run proposes actions for an agent to take, the person who requested that run cannot review its report.

Reviewing is how a team keeps the pipeline's reports honest. By default an unreviewed report can still be exported and shared, marked as a draft. An administrator can make review mandatory, so that unreviewed reports are not exported, shared, sent in notifications or used for a release [verdict](/docs/concepts#v) until someone accepts them. If your exports are refused with "pending review", that setting is on: accept the report here first.

### Quarantine proposals

QA leads and administrators **Approve** or **Reject** a proposal, then confirm. **Open in Flaky tests** shows it with its history. An approved quarantine lasts 14 days by default. A proposal nobody decides expires after 7 days. See [Flaky tests](/docs/flaky#quarantine-on-the-flaky-tests-page).

### Test cases

Each row shows the test case, its priority, its review state (**Requested** or **Claimed**) and when review was requested. The actions are **Claim review**, **Unclaim**, **Approve**, **Request changes** and **Reject**; approving, requesting changes and rejecting need **Review notes**. QA engineers, QA leads and administrators can review, but never their own test case. Only the reviewer who claimed a review can decide it. See [Test management](/docs/test-management#authored-test-cases-and-reviews).

### Defects

A defect promoted from a failure [cluster](/docs/concepts#c) waits here when it needs approval: it names a Jira project key, its severity is **CRITICAL** or **HIGH**, or the analysis confidence is below the configured threshold. Each row shows the title, the severity, the component and owner team, **Waiting because:** with the policy's reasons, the Jira project it would be filed in (or **No Jira project: approving keeps it in TestLookup**), its age, and **Open run** for the run it came from. **Open Defects** opens the defect queue.

- **Approve** makes the defect effective. When it names a Jira project and Jira is reachable, the ticket is filed on that defect (or the defect is linked to the open issue already filed for the same failure). While [offline mode](/docs/concepts#o) is on (the default) the approval still counts and the message says **Approved — Jira not filed (offline mode)**; the defect then reads **not filed (offline)** on the Defects page.
- **Reject** asks for a reason (recorded in the activity log) and closes the defect as **Invalid**, so it stops counting toward the [release gate](/docs/concepts#r).

The queue reads one project at a time and only QA leads and administrators see it. See [Promoting to a defect](/docs/failure-analysis#promoting-to-a-defect).

## Activity

**Activity** (`/my-failures?tab=activity`) is what happened in your projects that has to do with you, newest first, for the window you pick (24h, 7d, 14d or 30d; 7 days to start with), with the number of events above the list. **Show** picks which:

- **Mine** — what you did while signed in. Runs sent by your API keys stay in each project's [Activity log](/docs/administration#activity-log).
- **Involving me** — what other people did that concerns you: a test-case comment that mentions you (`@your-username`), changes to test cases you are assigned to or wrote, and changes to defects assigned to you.
- **All** — both (the default).

Each row says why it is there — **You**, **Mentioned you**, **Assigned to you** or **Your test case** — and, while **All Projects** is selected in the top bar, which project it belongs to. With one project selected, the tab shows that project only. A row's link opens the thing it is about, switching to its project first. Every role has this tab, and it only ever lists projects you are a member of. **Load older** goes further back within the window.

## Insights

**Insights** (`/my-failures?tab=insights`, the fourth tab) lists patterns across runs that no single run shows, for the selected project. The tab is loaded only when you open it, and it shows no count. Every member of the project sees the same list, and the Overview card shows its first five. Each insight comes from one of four checks that run every hour:

- **Perf drift**: a suite or a test is getting slower, from the duration findings each run already stores.
- **Flake rising**: a suite has more flaky tests this week than the week before.
- **Coverage drop**: fewer tests were exercised than a week earlier.
- **AI budget**: this month's AI spend reached its soft warning or its cap.

Each row shows a severity (**High**, **Medium** or **Low**), the sentence that states the pattern, and the page to look at: **Trends › Execution time**, **Flaky tests**, **Coverage › History** or **LLM cost budget**. A slower suite or test also links to **Latest run**. The line below the sentence says when the insight was first seen and last confirmed. A resolved insight says **Cleared** (a later check found the suite or test quiet) or **Not seen for 3 days**. **24 h** and **7 d** pick the window, and **Showing n of total** says how many there are.

A check that could not measure says why below the list, for example "Coverage drop — not measured: No coverage snapshot yet: the first is taken when a run of this project finishes, or at 00:05 UTC." It never reads as "no insights". If the check last ran more than 3 hours ago, the line says when.

**Dismiss** (QA engineers and above) asks `Dismiss for everyone in <project>?` and then hides the insight for the whole project until that episode ends. A new episode of the same suite or test shows again. There is no undo. **Show dismissed (n)** lists the dismissed insights with who dismissed them, and the project's [Activity log](/docs/administration#activity-log) records each dismissal. Insights notify nobody and never call an AI model. While the project's `cross_run_insights` flag is off, the tab says so. For the thresholds of each check, see [Insights on the dashboards](/docs/dashboards#insights).

## Related

- [Investigating failures](/docs/failure-analysis)
- [Flaky tests](/docs/flaky)
- [AI agents and the pipeline](/docs/ai-agents)
