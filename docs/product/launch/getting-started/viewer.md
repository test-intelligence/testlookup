# Getting started for viewers

This guide is for a person with the Viewer rank who wants to read test results without changing anything. TestLookup is open-source, self-hosted software test intelligence: it stores test runs, groups and classifies the failures, and tracks flaky tests and release readiness. Viewer is the lowest of five ranks. This is a short tour of the pages you can open, the few things you can do besides read, and what needs a higher rank.

**How this guide was checked:** checked in code only, at commit `efda6699e`. The steps were not walked on a running instance, and it has no screenshots yet.

## Before you start

You need:

- A running TestLookup instance with at least one project that has runs. If nobody has installed TestLookup yet, see the [platform administrator guide](platform-administrator.md).
- An account, and membership of the project you want to read. Unless you are an administrator, the project selector lists only projects you are a member of.
- No language model. Every page in the tour opens without one. Only **Ask AI** needs a model.

The ranks, from lowest to highest, are Viewer, Tester, QA Engineer, QA Lead and Admin.

## 1. Sign in and choose a project

1. Open your instance and sign in on the **Sign in to TestLookup** page. Fill in **Email or Username** and **Password**.
2. In the top bar, open the project selector and choose your project.
3. Leave the release picker beside it on **All releases**.

The sidebar shows **Home** and **Inbox**, then the groups **INVESTIGATE**, **QUALITY** and **RELEASE**, and **ASSIST** when **Ask AI** is shown. As a Viewer you do not see **Releases** or **Admin**.

## 2. The pages you can open

The pages are listed in the order of the sidebar. Several sidebar items open a page with a row of section tabs at the top. Those tabs are listed with the item.

| Sidebar item | Section tabs | What it answers |
|---|---|---|
| **Home** | | The **Dashboard**: how the project is doing in the selected window. Its tiles are **Total executions**, **Avg pass rate**, **New failures · 24h**, **Flaky tests** and **Active defects**. **How this verdict is decided** shows what the readiness banner is based on. |
| **Inbox** | | What waits for you. Its tabs are **Assigned to me**, **Approvals**, **Activity** and **Insights**. |
| **Runs** | **History**, **Live**, **Compare** | **History** is the **Test Runs** list. Open a run to see its tabs: **Tests**, **Analysis**, **Changes**, **Evidence** and **Timing**. **Live** (**Live Execution**) shows runs that are streaming now. **Compare** (**Run Compare**) is a side-by-side diff of suite or run results. |
| **Failures** | **Failures**, **Defects**, **Root cause** | **Failures** (**Failure Analysis**) shows what is failing, with the tabs **Groups**, **By suite**, **Scatter** and **Categories**. **Defects** lists the project's defects by status. **Root cause** (**Deep Investigation**) shows the findings of deep investigations. Starting one needs the QA Engineer rank. |
| **Flaky tests** | | Which tests are flaky in one project. Its tabs are **Detected**, **Proposed**, **Quarantined**, **History** and **Policy**. |
| **Trends** | **Trends**, **Coverage**, **Explorer** | **Trends** shows results over time, with the tabs **Volume**, **By suite**, **Execution time** and **Heatmap**. **Coverage** (**Test Coverage**) shows which tests and suites ran. It is execution coverage, not code coverage. **Explorer** shows one metric over time, split by suite, release, branch, environment, status, failure category or ingestion source. |
| **Suites** | | The **Test Suites** list, with a pass rate and an owner for each suite. Open a suite to see its test cases. |
| **Test cases** | | **Test Case Management**: the project's test cases, with their details, history, reviews and comments. |
| **Reports** | **Summary**, **Value** | **Summary** (**Summary Report**) is one report of pass, fail, skip and flaky counts across every suite of the project. Choose a single project first. **Value** (**Value Metrics**) is an estimate, not a measured saving. Open **How is this calculated?** to see what it assumes. |
| **Release gate** | | The gate decision for one run. Choose a run, then read the **Why**, **Context** and **History** tabs. |
| **Ask AI** | | Questions about one project in plain language. The item is shown only when the `ask_ai_chat` flag is on and the analysis mode is Auto or LLM. Choose a project first. An answer needs a language model that the instance can reach. |

The top bar has three more things for every rank:

- **Search.** Type in the search box and press Enter to open the **Search** page.
- **Help.** The **Help** menu has **Getting started**, **Documentation**, **Chart guide** and **Troubleshooting**.
- **Your account.** The account menu has **My profile**, **My notifications** and **Sign out**.

### What you see on a run

On a run, the **Analysis** tab shows the analysis of the run as a whole, and you can read it. The full stored analysis of one test, with its evidence and recommended actions, is different: it needs the QA Engineer rank. When you open a failed test you see this note in its place: "Root cause analysis is available to QA engineers and above." You still see a short version. On the test's **History** tab, **Analysis across runs** shows each run's category, confidence and the first 300 characters of the root cause.

## 3. What you can do besides read

Each of these is open to every signed-in member of a project.

- **Export test cases.** On **Test cases**, **Export** offers **Excel**, **Excel, all fields**, **CSV, all fields** and **JSON**. The file holds what the list's filters show.
- **Export the summary report.** On **Reports**, **Summary**, use **Export PDF** or **Export Excel**. The menu also has **Export PDF in background** and **Export Excel in background**.
- **Export a run.** A run's menu has **Export PDF**, **Download evidence bundle**, **Export analysis history** and **Compare to previous run**.
- **Refresh a run's analysis.** A run's menu has **Refresh analysis**. It discards the run's stored analysis summary and builds it again from stored data.
- **Set your own notifications.** Open **My notifications** from the account menu. The page sets where TestLookup alerts you about test results, and about what.
- **Edit your profile.** **My profile** lets you change your display name, avatar and password.
- **Turn on two-factor authentication.** On **My profile**, under **Two-Factor Authentication**, select **Enable two-factor authentication**. You are asked for your password.
- **Close an Inbox item that is yours.** If a failure is assigned to you, **Update status** on its row moves it out of your Inbox.
- **Ask AI**, when the item is shown.

## What you cannot do

| You cannot | Rank it needs | What you see as a Viewer |
|---|---|---|
| Create or edit a test case, or comment on one | Tester | |
| Read the full stored analysis of one test, or start an analysis | QA Engineer | The note quoted above |
| Upload a report on **Runs** | QA Engineer | **Upload report** is disabled; its tooltip reads "QA Engineer role required". The button is absent when the `manual_upload` flag is off |
| Start **Trigger pipeline** or **Deep investigation** on a run | QA Engineer | The two items are not in the run's menu |
| Create an API key | QA Engineer | **My API keys** says "Your role cannot own API keys" |
| Open **Releases** | QA Engineer | The item is hidden. The address `/releases` sends you to **Home** |
| Create a defect | QA Engineer | |
| Use **Refresh** on **Flaky tests** | QA Engineer | |
| Propose, approve or reject a quarantine | QA Lead | |
| Accept or reject a run report in **Inbox**, **Approvals** | QA Lead | |
| **Reassign** a failure | QA Lead | |
| Create a share link for a run | QA Lead | **Share report** is in the **Release gate** menu, but creating a link is refused |
| Open **Gate policies** or **Admin** | QA Lead | The items are hidden. Their addresses send you to **Home** |

If you need one of these, ask a QA Lead or an administrator of your project to raise your role.

## How your role is worked out

You have two roles: one on the instance, and one in each project you are a member of. The lower of the two decides what you can do in that project.

- An instance Viewer who is a QA Lead in one project is still a Viewer there.
- An instance QA Engineer who is a Viewer in one project is a Viewer in that project.
- An instance Admin is not held to a project role.

When a page keeps something for a higher rank and your role in that project is the lower one, the note says so, for example: "Your role in this project is lower."

## Next

- The in-app guide is at `/docs` on your instance, or **Help**, **Documentation**. Start with `/docs/navigation` and `/docs/roles`. Each page's topic is also at its own address, for example `/docs/runs`, `/docs/failure-analysis`, `/docs/flaky` and `/docs/reports`.
- [Roles and permissions](../../../../user-guide/roles-and-permissions.md): what each rank can do.
- [Working with runs](../../../../user-guide/working-with-runs.md): run tabs, compare and exports.
- [Reports and sharing](../guides/reports-and-sharing.md): the summary report and its exports.
- When your role is raised, continue with [getting started for QA engineers](qa-engineer.md).
- Other getting-started guides: [developer and SDET](developer-sdet.md), [QA lead and release manager](qa-lead-release-manager.md), [platform administrator](platform-administrator.md), and the [index](./README.md).
