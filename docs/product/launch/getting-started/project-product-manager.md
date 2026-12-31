# Getting started for project and product managers

This guide is for a project manager or a product manager who wants to read testing status without learning the whole tool. TestLookup is open-source, self-hosted software test intelligence: it stores every test run, groups the failures and tracks release readiness. In about half an hour you will know what your role lets you do, read the Home dashboard and the Summary report, export a report, set up email for yourself, read the Value metrics estimate, and open the requirements list. No step in this guide needs a language model.

**How this guide was checked:** checked in code only, at commit `efda6699e`. The steps were not walked on a running instance, and it has no screenshots yet.

## Before you start

You need:

- A running TestLookup instance with at least one project that has runs. If nobody has installed TestLookup yet, start with the [platform administrator guide](platform-administrator.md).
- An account that is a member of that project. Any rank can do steps 1 to 5.
- The **Project Manager** or **Product Manager** role if you want the extra actions in the next section. Only an Admin can give these two roles.
- Any rank can do every step in this guide. Step 5 also needs an Admin to have set up mail, and step 7 needs a feature flag.

Email is an outside service and is off until an Admin sets it up. Offline mode is on by default (`AI_OFFLINE_MODE=true`) and limits where mail can go. Step 5 explains both.

## What your role lets you do

TestLookup has five ranks, from least to most: Viewer, Tester, QA Engineer, QA Lead, Admin. It also has four job roles: Developer, Release Manager, Project Manager and Product Manager.

A job role is not a rank. Wherever a page or an action asks for a rank, a Project Manager or a Product Manager counts as a **Viewer**. That is true whether the job role is your main role or an extra role. An Admin can also give you a job role as an extra role beside a rank, under **Extra roles (optional)**. Then the rank decides what you can open and the job role adds its own permissions.

At this commit, these are the extra actions that a page or an API route checks:

| Action | Project Manager | Product Manager | Flag |
|---|---|---|---|
| Add, edit, retire, restore or delete a requirement record, and choose where requirement keys are looked up | No | Yes | `test_case_requirement_traceability` |
| Record a result in a test plan run | No | Yes | `test_plan_runs` |
| Raise a defect from a failed result of a test plan run | No | Yes | `test_plan_runs` |
| Assign the cases of a test plan run, reopen a closed run, manage test environments | Yes | Yes | `test_plan_runs` |

Both flags are on for a new install and off for an upgraded install. "New" means the database had no user and no project when the migration ran. An upgraded install keeps the flag off until an Admin turns it on under **Admin → System → Feature flags**.

Four limits to know:

- **Both sides must agree.** For a change in a project, your account roles and your roles in that project must both hold the permission. A Product Manager on the account who is a plain Viewer in one project cannot add a requirement there.
- **Starting and closing a run is not included.** Starting, editing, closing or deleting a test plan run needs the Tester rank. A Product Manager with the Viewer rank records results in a run that someone else started.
- **Cases assigned to someone else.** You can record a result on a case that is unassigned or assigned to you. A case assigned to another person needs the QA Engineer rank.
- **The rest of the role is not wired in yet.** The two roles also list permissions for release dates, sign-off, risks and status reports. No page and no API route checks those at this commit. Changing a release, evaluating its gate or recording a decision needs the QA Lead rank.

Linking a requirement to a test case needs the Tester rank, even for a Product Manager.

To see exactly what your account holds, open `/api/v1/me/permissions?project_id=<project id>` on your instance while signed in.

## 1. Sign in and pick a project

Needs: any rank. No model, no outside service.

1. Open your instance and sign in.
2. Open the project selector in the top bar and choose your project.

With the Viewer rank the sidebar shows **Home** and **Inbox**, then **Runs**, **Failures**, **Flaky tests**, **Trends**, **Suites**, **Test cases**, **Reports** and **Release gate**. **Ask AI** is also shown when the chat feature is on and a language model is configured. **Releases** and **Admin** are not shown. Most pages have their own time-window buttons. The window you pick is remembered in your browser and shared between pages. The default is 30 days.

## 2. Read the Home dashboard

Needs: any rank. No model.

Click **Home**. The page title is **Dashboard**.

The banner at the top is a readiness signal for the project in the selected window. It shows one of four words: **Go**, **Conditional**, **No-Go** or **Pending**. Next to it are **Pass rate**, **New failures · 24h** and **Sample**. Without a published gate policy the rule is fixed:

- **Go**: pass rate of 95% or more, no active defects, and 5 flaky tests or fewer.
- **Conditional**: pass rate of 85% or more and 5 active defects or fewer.
- **No-Go**: anything else.
- **Pending**: no test results in the window.

When a gate policy is published, the banner uses the policy's pass-rate bands and limits instead. Open **How this verdict is decided** at the bottom of the page to see the inputs.

This banner is not the decision for a release. **Conditional** can also appear on the **Release gate** page, as the recommendation for one run. A release is Go, No-Go or Not evaluated, and a QA Lead records that on the **Releases** page.

The five tiles:

| Tile | What it counts |
|---|---|
| **Total executions** | Test results in the window |
| **Avg pass rate** | Passed results divided by passed, failed and broken results, added up over every run in the window. Skipped results are left out. The tile shows no figure when the window has no results |
| **New failures · 24h** | Failed or broken results received in the last 24 hours, whatever window is selected |
| **Flaky tests** | Tests that alternate. The count looks at each test's last 10 runs and needs at least 5 of them, a failure share between 10% and 90%, and at least 2 changes between pass and fail |
| **Active defects** | Defects that are Open or In progress |

The pass rate is weighted by test count. A small run with a low rate does not pull the figure down the way an average of run percentages would.

Below the tiles are the pass-rate and status charts, then two tabs: **Top failing** and **Activity**.

## 3. Read the Summary report

Needs: any rank, and one project selected. No model.

Click **Reports**. The page title is **Summary Report**. With **All Projects** selected the page asks you to pick a single project.

Choose how runs are counted:

- **Latest run per suite** is the default. Only each suite's most recent run in the window counts. Use it for "where do we stand now".
- **All runs in window** counts unique tests across every run in the window.

The five tiles are **Total tests**, **Pass % · all tests**, **Fail %**, **Broken %** and **Flaky**. **Pass % · all tests** is passed tests divided by all tests, skipped tests included. The same tile also shows the "evaluated" rate, which leaves skipped tests out. This is why the figure here can be lower than **Avg pass rate** on Home.

Below the tiles are **Per-suite breakdown**, **Trend** (closed until you open it) and **Top failing tests**.

## 4. Export the report

Needs: any rank. No model, no outside service.

Open the **⋯** menu on the Summary report:

| Menu item | What you get |
|---|---|
| **Export PDF** | A PDF of the report with its charts |
| **Export Excel** | An Excel workbook |
| **Export PDF in background**, **Export Excel in background** | The file is made on the server. Finished files are kept for 7 days |

The items are disabled while the window has no tests. Two more items, **Analysis report (1d)** and **Analysis report (7d)**, are shown only to the QA Engineer rank and above.

Every member of a project can export its Summary report. There is no separate export permission.

## 5. Get status by email

Needs: an Admin to configure a mail server first. Email is an outside service.

**Who sets up delivery.** Mail is off by default (`SMTP_ENABLED=false`). An Admin saves the mail server under **Admin → Integrations → Email (SMTP) & channels**. A QA Lead can open that page but cannot save it.

**What offline mode changes.** While `AI_OFFLINE_MODE=true`, which is the default:

- TestLookup sends mail only through a relay on a loopback or private address, or through a relay host the operator listed in `OFFLINE_NOTIFICATION_ALLOWED_HOSTS`.
- For a listed relay outside your network, each recipient's domain must be in `OFFLINE_EMAIL_ALLOWED_RECIPIENT_DOMAINS`. When that list is set, every recipient must match it, whatever the relay.

A refused send is recorded as failed, not dropped silently.

**What you can set up yourself.** Open the account menu in the top bar and choose **My notifications**. Every rank can use this page.

- On the **Email** card, turn on **Enable Email notifications** and choose events under **Notify me when**, for example **Run failed**. Detailed reports go to your account email.
- **Consolidated email report** sends one email that covers 2 to 10 of your projects to your account email. Click **Send consolidated report**.
- **My email report sections** shows which sections reach you for the selected project, and lets you turn sections off.

**What a QA Lead sets up.**

- On **Trends**, the **⋯** menu has **Email report…**. A QA Lead ticks project members and can add up to 5 typed addresses, with 10 recipients at most. Ask your QA Lead to tick you.
- Scheduled digests are under **Admin → Integrations → Digests & views**. The schedules are **Weekly**, **Daily**, **Per Run**, **Per Release** and **Per Suite**, and the channels are **Email**, **Slack** and **Teams**. The Weekly and Daily digests are sent by a job that runs once a day at 07:00 UTC. Per Run, Per Release and Per Suite digests are sent when a run arrives.

An email digest goes to the account email of the person who created it. The digest page needs the QA Lead rank, so with the Viewer rank you have no page for a digest of your own. The digest API is per user (`/api/v1/digests/subscriptions`). In practice, ask a QA Lead to send a digest to a Slack or Teams channel you read, or use the options on **My notifications**.

**Sections by role.** A project email has up to eight sections. Each role has a fixed set it may receive:

| Role | Sections |
|---|---|
| Viewer | Project details, Test result totals, Trends and comparisons |
| Project Manager, Product Manager, Release Manager | The Viewer set plus **Release and quality gate** |
| Tester | The Viewer set plus Run and build details, Suite breakdown, Failing tests and diagnostics |
| Developer | The Tester set plus AI analysis |
| QA Engineer, QA Lead, Admin | All eight |

Sections are added up across the roles you hold. Both your account roles and your project roles must allow a section. A QA Lead can narrow the set for a role in one project, and you can only remove sections from your own mail. The same rule applies to run emails, the Trends email and email digests.

The repository has one sample of a run email for each role in `samples/email-reports/roles/`, for example `project-manager.html` and `product-manager.html`.

## 6. Read Value metrics

Needs: any rank. No model.

Click **Reports**, then the **Value** tab. The page title is **Value Metrics**.

The page shows an estimate of engineering hours, in hours and as full-time engineers (FTE). It is an estimate, not a measured saving, and it shows no currency figure. It multiplies three counts by an assumed number of minutes each:

| Part | Count | Default minutes |
|---|---|---|
| **Triage** | Failures grouped into clusters | 20 |
| **Quarantine** | Runs counted as unblocked by a quarantine. This count is itself an estimate | 30 |
| **Duplicate absorption** | Duplicate failures absorbed | 15 |

FTE is the hours divided by 173.2 hours a month, scaled to the window.

The headline stays hidden until the project has at least 14 days between its first and last run and the total is above zero. Until then the page reads "Not enough data yet to estimate engineering hours saved." and gives the reason.

Click **How is this calculated?** to read the method. **Export** downloads the figures as a JSON file. A QA Lead can change the three minute values under **Model assumptions** when one project is selected. If you quote the figure, quote the assumptions with it.

## 7. Open the requirements list

Needs: any rank to read. The `test_case_requirement_traceability` flag must be on. No model.

Click **Test cases**, then **More**, then **Requirements**. When the flag is off, **Requirements** is not in the **More** menu.

The list shows each requirement with two separate measures:

- **Coverage** is what the links say: **Covered**, **Partly covered**, **Related only** or **No test case**.
- **Result** is what closed test plan runs say: **Verified**, **Partly verified**, **Failed**, **Blocked**, **Not run** or **Not covered**.

Results come from closed test plan runs only. Results of automated runs are not counted. A requirement is **Verified** when a test case that verifies it passed in a closed run and none failed or is blocked. One failed or blocked case makes the requirement **Failed** or **Blocked**, whatever else passed. A skipped result says nothing.

The **Result** columns need the `test_plan_runs` flag too. With it off, the page says "Test plan runs are off for this project, so only the links are counted."

Use the filters for one release, for coverage or for a result. **Grid** shows requirements against test cases, and **List** returns to the table. **Export** offers CSV, Excel and JSON. Every member can read and export.

As a Product Manager you also see **Add requirement**. The form has **Key**, **Title**, **Description** and **Link**. Open a requirement to edit it, **Retire** it or **Delete** it. A requirement that a test case links cannot be deleted, only retired. **Retired** lists retired requirements with **Restore**.

A project can look up requirement keys in Jira, GitHub or GitLab for a title and a status. This is refused while offline mode is on.

## What you cannot open

With the Viewer rank, which is what a Project Manager or Product Manager counts as:

| Page or action | Rank it needs |
|---|---|
| **Releases** | QA Engineer to read, QA Lead to change, Admin to delete |
| **Admin**, which holds Projects, Users, **Digests & views**, **Email (SMTP) & channels** and Gate policies | QA Lead |
| Saving the mail server, and **Feature flags** | Admin |
| **Email report…** on Trends | QA Lead |
| **Analysis report (1d)** and **(7d)** on the Summary report | QA Engineer |
| **Model assumptions** on Value metrics | QA Lead |
| Starting, editing, closing or deleting a test plan run | Tester |
| Linking a requirement to a test case | Tester |

If you open one of the first two by its address, you are sent back to Home.

## What you have now

- You know that your job role counts as the Viewer rank, and which extra actions it adds.
- You can read the Home banner and its five tiles, and you know how the pass rate is worked out.
- You exported the Summary report as PDF or Excel.
- You know who configures email, what offline mode allows, and which sections your role receives.
- You can read the Value metrics estimate and name its assumptions.
- You can read the requirements list and tell coverage from results.

## Good to know

- **Two pass rates.** Home leaves skipped tests out. The Summary report's **Pass % · all tests** includes them.
- **Requirements and automated runs.** The requirements list does not show that a requirement is verified by automated tests. It reads links typed on test cases and results of closed test plan runs.
- **"Coverage" means test execution.** The Coverage page under **Trends** shows which tests and suites ran. TestLookup does not import or report code coverage.
- **No acceptance or UAT feature.** The role description in the app mentions acceptance and UAT. At this commit UAT exists only as a release phase type. There are no UAT cycles and no acceptance sign-off.
- **Share links.** The Summary report and the dashboards have no share link. Send the exported file.
- **Offline mode is a rule in the application.** It decides where TestLookup sends mail and notifications. It is not a firewall.

## Next

- [Getting started for QA leads and release managers](qa-lead-release-manager.md): releases, the release gate and the Go or No-Go decision.
- [Reports and sharing](../guides/reports-and-sharing.md): every report and export.
- [Quality metrics and execution coverage](../guides/quality-metrics.md): how the numbers on each page are counted.
- [Test case management](../guides/test-case-management.md): test plans, test plan runs and requirements.
- [Roles and permissions](../../../../user-guide/roles-and-permissions.md): what each rank and job role can do.
- [Value metrics](../../../../user-guide/value-metrics.md): the method behind the estimate.
- [Feature flags](../../../operations/feature-flags.md): defaults for a new install and an upgraded one.
- Other getting-started guides: [developer and SDET](developer-sdet.md), [QA engineer](qa-engineer.md), [platform administrator](platform-administrator.md), and the [index](./README.md).
