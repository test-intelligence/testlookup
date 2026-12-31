# Getting started for release managers

[Getting started guides](README.md)

This guide is for the person who holds the **Release Manager** job role and follows a release to its Go or No-Go decision, but does not run the QA team. TestLookup is open-source, self-hosted software test intelligence: it collects test results from your pipelines and records a Go or No-Go verdict for a release with the evidence behind it. In about half an hour you will know what your role lets you read, where to read a release verdict, which actions are yours, and what to ask a QA lead or an administrator for.

**How this guide was checked:** checked in code only, at commit `efda6699e`. The steps were not walked on a running instance, and it has no screenshots yet.

If you create releases and press **Evaluate gate** yourself, you need the QA Lead rank and the [guide for QA leads and release managers](qa-lead-release-manager.md). That guide explains the gate rule in full. This guide does not repeat it.

## What the Release Manager role gives you today

TestLookup has five ranks: Viewer, Tester, QA Engineer, QA Lead and Admin. Release Manager is one of four job roles beside them (Developer, Release Manager, Project Manager, Product Manager). A job role is not a rank.

- **For pages and buttons that ask for a rank, Release Manager counts as Viewer.** Most of the product still asks for a rank, and that includes every action on a release.
- **The role also carries a set of named permissions.** A permission only helps where an action asks for it by name. At this commit two of the role's permissions are asked for on routes you can reach: `testplan.schedule` (step 4) and `analysis.trigger` (step 5).

| What you want to do | With Release Manager as your only role |
|---|---|
| Read runs, failures, flaky tests, trends and reports in your projects | Yes, like a Viewer |
| Read the run recommendation on the **Release gate** page | Yes |
| Read a release verdict | Yes, on the **Release gate** page, with the CLI or through the API |
| Open the **Releases** page or a release | No. It needs the QA Engineer rank |
| Create or edit a release, add phases, link runs | No. QA Lead |
| Press **Evaluate gate** or **Record gate verdict** | No. QA Lead |
| Override a run recommendation, create a share link | No. QA Lead |
| Create your own API key | No. QA Engineer |
| Assign the test cases of a test plan run, reopen a closed run, manage test environments | Yes (step 4) |
| Press **Generate comparison report** | Yes (step 5) |

The role's permission list in the code is longer than this table. It names permissions for writing releases, evaluating the gate, signing off and recording the decision. No action asks for those permissions yet. The release actions ask for the QA Lead rank, so the role does not open them.

## Before you start

- **An instance with results and at least one release.** If nobody has installed TestLookup, start with the [platform administrator guide](platform-administrator.md). A QA lead creates the release; see the [QA lead guide](qa-lead-release-manager.md).
- **Membership of the project.** You see only the projects you are a member of.
- **The role in both places.** Only an administrator can give the Release Manager role by hand. An SSO or SCIM group that is mapped to the role also adds it. For steps 4 and 5 you must hold it on your account and in the project. A change in a project needs the permission from both your instance roles and your project roles.
- **A rank, if you need the Releases page.** Ask an administrator to make QA Engineer your role and keep Release Manager as an extra role. You then open **Releases** read-only. With QA Lead as your role you can also create releases and evaluate the gate.
- **No language model is needed.** Release verdicts are computed from recorded results. Offline mode (`AI_OFFLINE_MODE=true`) is on by default. Step 5 says what changes without a model.

## 1. Sign in and find your way around

1. Sign in and choose your project in the top bar.
2. Look at the sidebar. With Release Manager as your only role you see **Home**, **Inbox**, **Runs**, **Failures**, **Flaky tests**, **Trends**, **Suites**, **Test cases**, **Reports** and **Release gate**. **Ask AI** appears only when it is turned on.
3. You do not see **Releases** or **Admin**. If you type the address of the Releases page, TestLookup sends you to **Home**.

Role needed: any project member.

## 2. Read the verdict for a release

A release reads **Go**, **No-Go** or **Not evaluated**. There is no Conditional Go for a release. The verdict is recorded when a QA lead presses **Evaluate gate**, and it does not change by itself when new runs arrive.

**In the app**

1. Choose the release in the release picker in the top bar. It reads **All releases** until you choose one.
2. Open **Release gate** in the sidebar.
3. Read the line under the page header. It names the release and its recorded verdict, for example "release gate: No-Go · 2 blockers · decided 2 h ago". A release that nobody has evaluated reads "not evaluated yet".

The large card below that line is a different reading. It is the recommendation for one test run, and it can read Go, Conditional or No-Go. Keep the two apart. The **Open release →** link next to the release line is shown only from the QA Engineer rank.

**With the CLI**

You cannot create an API key at the Viewer rank, so sign in with your username and password:

```bash
testlookup auth login --url https://testlookup.example.com -u <username>
testlookup release list --project "<project name>"
testlookup release gate "<release name>" --project "<project name>"
```

`release gate` prints the stored verdict, the time it was decided, the pass rate, the evidence count, the number of runs and the blockers. Its exit code is `0` for `GO`, `1` for `NO_GO`, `3` when there is no verdict (`NOT_EVALUATED` or never evaluated) and `2` for an error. Do not add `--evaluate`. It records a new verdict and needs QA Lead rights.

The CLI is installed from your own instance or from a clone of the repository. See the [CLI, SDK and MCP guide](../../../../user-guide/cli-sdk-mcp.md).

Role needed: any project member. No model or outside service.

## 3. Read the evidence behind the verdict

The API answers these reads for any member of the release's project. The Releases page shows the same data from the QA Engineer rank.

| What | Where a project member reads it | On the Releases page (QA Engineer and above) |
|---|---|---|
| The release, its phases and its linked runs | `GET /api/v1/releases/<release-id>` | **Release Phases** and **Linked Test Runs** |
| The stored verdict, its scorecard and blockers | `GET /api/v1/releases/<release-id>/gate`, or `testlookup release gate` | The **Release gate** panel: **Pass rate**, **Evidence**, **In scope**, **Runs**, and **Blocking** |
| Test plan runs that name the release | `GET /api/v1/releases/<release-id>/manual-runs` | **Test plan runs** in the same panel |
| A verdict for each phase | `GET /api/v1/releases/<release-id>/phases/gate` | The gate chip on each phase |
| The comparison with the previous release | `GET /api/v1/releases/<release-id>/gate/baseline` | **Against the baseline** |
| Whether the stored verdict covers one build | `testlookup release evidence` | Not shown |

Things to know when you read them:

- **Never evaluated is not the same as Not evaluated.** The gate read answers 404 with "This release has not been evaluated yet" when nobody has evaluated the release. **Not evaluated** means it was evaluated and there was not enough evidence to decide.
- **The test plan runs block says whether it counts.** It reads "For information: the gate policy does not count them." unless the project's gate policy has **Test plan runs block the release** turned on. When it counts, a failed or blocked test case blocks the release, and a run that is open or not finished leaves the release not evaluated. It reads "No test plan run names this release." when there are none, and it is not shown when the `test_plan_runs` flag is off.
- **A run closed after the verdict is not in it.** Ask a QA lead to evaluate again.
- **`testlookup release evidence` is advisory.** It takes a project, a full commit hash, an environment, the suites you expect and an age limit in hours. It compares them with the runs behind the stored verdict and prints JSON. It does not evaluate the gate and records nothing.

Role needed: any project member for the API and the CLI. QA Engineer for the Releases page.

## 4. Schedule test plan runs

This is the first place where the Release Manager role does more than a Viewer. The actions ask for the `testplan.schedule` permission, which QA leads and the three manager job roles hold.

Test plan runs need the `test_plan_runs` flag. It is on for a new install and off on an upgraded install until an administrator turns it on.

1. Open **Test cases**, then the **Plans** tab, open a plan and open one of its runs.
2. On an open run, press **Assign**. Choose what to assign (the whole run, one suite, or the test cases you ticked) and the person under **To**, or **Nobody** to clear the assignment. The person gets one notification in the app. They must be an active member who may record results.
3. On a closed run, press **Reopen** and type a reason. The audit log keeps the reason.
4. To manage where plans are run, press **Environments** on the **Plans** tab. In **Test environments** you can add, rename and delete environments.

You cannot start a run, edit it, close it or delete it. Those need the Tester rank or higher. You cannot record results either.

Role needed: Release Manager on your account and in the project, or QA Lead. No model or outside service.

## 5. Generate a comparison report

1. Open **Runs**, then **Compare**, and pick two runs.
2. If no report exists for the pair yet, the page says "No comparison report exists for these runs yet." Press **Generate comparison report**.

The button asks for the `analysis.trigger` permission, which Release Manager holds. Without it the page says a user with analysis permission in the project can request one.

The report is written by a language model when one is configured and reachable. When the model call fails, or the project has reached its model cost cap, TestLookup builds the report from the comparison figures alone. The report needs complete per-test detail for both runs. A report that already exists for the pair is returned and not generated again.

Role needed: Release Manager on your account and in the project, or QA Engineer and above. A model is optional.

## 6. Choose what your email reports contain

Run report emails are built for each recipient's roles. They need an SMTP server (`SMTP_ENABLED` is off by default) and an email notification preference on your account.

1. Open **My notifications** from the account menu in the top bar and open **My email report sections**. Select a project in the top bar first.
2. Read the first line. It names your roles and says "Using role defaults" or "Using your selection".
3. Tick the sections you want and press **Save sections**. **Use role defaults** goes back to the defaults.

For the Release Manager role the sections on offer are:

| Section | Offered to Release Manager |
|---|---|
| **Project details** | Yes |
| **Test result totals** | Yes |
| **Release and quality gate** | Yes |
| **Trends and comparisons** | Yes |
| **Run and build details** | No |
| **Suite breakdown** | No |
| **Failing tests and diagnostics** | No |
| **AI analysis** | No |

A QA lead of the project can remove sections from a role under **Email report sections by role** in the notification settings. You can only turn off sections that are still on offer. If you hold a rank as well, you get the sections of both roles: QA Engineer plus Release Manager is offered all eight.

A sample of the email for this role is in the repository: [release-manager.txt](../../../../samples/email-reports/roles/release-manager.txt) and [release-manager.html](../../../../samples/email-reports/roles/release-manager.html). The sample ends with a link to the release. At the Viewer rank that link sends you to **Home**, because the Releases page needs QA Engineer.

Role needed: any project member with an active account.

## 7. Read shared links and the Summary Report

- **Share links.** A QA lead can create a link to one run's report on the **Release gate** page. The link opens without sign-in, so you can read one that is sent to you. You see **Share report** in the **⋯** menu too, but creating a link is refused below QA Lead. There is no share link for a release.
- **Summary Report.** Open **Reports**, then **Summary**. With a release chosen in the top bar, the report covers that release. Use **⋯** for **Export PDF** and **Export Excel**. The exported file carries the same release scope as the page.

Role needed: any project member for the Summary Report. Nobody needs an account to open a share link.

## What you cannot do, and who can

| Action | Who can |
|---|---|
| Open **Releases** and a release, read only | QA Engineer and above |
| Create or edit a release, add or change phases, link a run, set the active release | QA Lead and above |
| Press **Evaluate gate**, **Re-evaluate** or **Record gate verdict** | QA Lead and above |
| Override the recommendation for a run | QA Lead and above |
| Delete a release or a phase, unlink a run | Admin |
| Give or remove the Release Manager role | Admin |

Nobody can override a release verdict. The release gate has no override. To change a No-Go, the failing tests are fixed and rerun, or the blocking defect is resolved, and a QA lead evaluates again.

## Good to know

- **Multi-factor sign-in can apply to you as it does to a QA lead.** When an administrator requires MFA from a rank upwards, the Release Manager role counts as QA Lead for that rule.
- **The role does not raise your rank in a project.** If your project role is Viewer and Release Manager is only on your account, steps 4 and 5 are refused in that project. The refusal names the missing permission and the roles that hold it.
- **Go means nothing blocking was found in what was assessed.** It does not say every suite ran. `testlookup release evidence` helps you check one build.
- **The verdict is a snapshot.** The gate read marks a verdict as stale when runs were linked or removed after it was recorded.
- **The verdict does not lock the release.** The [QA lead guide](qa-lead-release-manager.md#good-to-know) explains what marking a release Released checks.

## Next

- [Getting started for QA leads and release managers](qa-lead-release-manager.md): creating a release, the gate rule, and acting on a No-Go.
- [Release gates](../../../../user-guide/release-gates.md): gate policies and the release gate in full.
- [Roles and permissions](../../../../user-guide/roles-and-permissions.md): ranks, job roles and the permission table.
- [Reports and sharing](../guides/reports-and-sharing.md) and [test case management](../guides/test-case-management.md): the Summary Report, email reports and test plans.
- [Release tracking and Go or No-Go](../guides/release-go-no-go.md): the use-case guide for releases.
- [Feature flags](../../../operations/feature-flags.md): defaults for new and upgraded installs.
- Other guides: [developer or SDET](developer-sdet.md), [QA engineer](qa-engineer.md), [platform administrator](platform-administrator.md).
