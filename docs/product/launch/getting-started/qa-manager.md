# Getting started for QA managers

This guide is for the person who answers for testing across several teams: who may decide what, which approvals wait for a lead, what state each release is in, what gets reported, and what record is left behind. TestLookup is open-source, self-hosted software test intelligence. It collects test results from your pipelines and records the decisions made on them. In about an hour you will know where each control is, who can change it, and what it is set to on a new install.

**How this guide was checked:** checked in code only, at commit `efda6699e`. The steps were not walked on a running instance, and it has no screenshots yet.

TestLookup has no "QA manager" role. This guide assumes you hold the **QA Lead** rank, which opens every page named here. Each step says where you need an **Admin** instead.

## Before you start

- **An instance with results and at least one release.** If nobody has installed TestLookup yet, start with the [platform administrator guide](platform-administrator.md). To create a release and record its first verdict, follow the [QA lead and release manager guide](qa-lead-release-manager.md). This guide does not repeat that walkthrough.
- **The QA Lead rank on the instance, and in each project you manage.** Section 1 explains why you need both.
- **A signed-in session.** Several decisions in this guide are refused to an API key: accepting or rejecting a run report, deciding an agent action, placing a retention hold. Others are not: by default an API key that carries the QA Lead rank can approve a quarantine, and it can always approve or reject a defect.
- **No language model is needed.** Roles, approvals, release verdicts, reports, audit records and retention all work without one. Where a step needs a mail server or another outside service, it says so. Offline mode (`AI_OFFLINE_MODE=true`) is the default.

What you can do yourself, and what you ask an administrator for:

| Task | Rank |
|---|---|
| Add a project member, change a member's project role | Admin on the page; a QA Lead through the API only |
| Approve or reject quarantines, run reports, defects and agent actions | QA Lead |
| Create releases and phases, evaluate the release gate, generate a compliance pack | QA Lead |
| Read gate policies, the Audit Dashboard and the Activity log | QA Lead |
| Place a retention hold | QA Lead |
| Change a person's instance role, invite a person, remove a project member | Admin |
| Create, publish or deactivate a gate policy | Admin |
| Set the review gate, feature flags, the retention policy; release a hold | Admin |
| Turn on database protection of audit records; export the audit CSV | Admin |

## 1. See who can do what

1. Open **Admin → Security & access → Users**. The page needs QA Lead. Its **Users** tab lists accounts and its **Members & access** tab lists the members of each project.
2. Read the roles. There are five ranks, lowest first: **Viewer**, **Tester**, **QA Engineer**, **QA Lead**, **Admin**. Each rank includes everything below it.
3. Note the four job roles: **Release Manager**, **Project Manager**, **Product Manager**, **Developer**. A job role is not a rank. On every page or action that asks for a rank, it counts as Viewer. A person can hold job roles as **Extra roles** on top of a rank, and they add permissions only.
4. Check both levels for each person. A person has a role on the instance and a role in each project. To change something in a project, both must allow it, so the lower of the two decides. A QA Lead on the instance who is a Viewer in one project can only read there. An instance Admin is not lowered.
5. To add someone to a project, open **Members & access**, choose the project and select **Add Member**. You cannot give the Admin, Release Manager, Project Manager or Product Manager role, change your own membership or remove a member: those need an Admin.

Limits on what a QA Lead can grant:

- You can give a project role only up to your own, and you cannot change your own project role.
- Only an Admin gives the Release Manager, Project Manager and Product Manager roles.
- Only an Admin changes an instance role, creates or invites an account, or removes a member from a project.

A person whose only role is Release Manager is treated as a Viewer on any action that asks for a rank, which includes **Evaluate gate**. The [release manager guide](release-manager.md) lists the few actions the role adds. If your release managers must press **Evaluate gate**, ask an Admin to give them the QA Lead rank and keep Release Manager as an extra role.

## 2. Work the approvals a QA Lead owns

Open **Inbox**, then the **Approvals** tab, with one project selected. The **Source** filter offers **All**, **Run reports**, **Quarantine proposals** and **Test cases**. A QA Lead in that project also sees **Defects** and **Agent actions**.

| Source | What you decide | Must the approver be someone else? |
|---|---|---|
| **Quarantine proposals** | **Approve** or **Reject** putting a flaky test in quarantine | Only when the server setting `QUARANTINE_APPROVER_MUST_DIFFER` is on. It is off by default |
| **Run reports** | **Accept** or **Reject** a generated run report. A rejection needs a reason code | Only when you requested the run and its report proposes agent actions that would run |
| **Defects** | **Approve** or **Reject** a defect that waits for review: one promoted from a failure cluster with a Jira project, High or Critical severity or low AI confidence, or one raised from a failed test plan result. A rejection needs a reason | Only when the server setting `QUARANTINE_APPROVER_MUST_DIFFER` is on. It covers defects too, and is off by default |
| **Agent actions** | **Approve** or **Reject** an action an agent proposed | Yes, for an action that changes something. The requester can still reject it, or acknowledge an action that changes nothing |

What to know about each:

- **Quarantine.** Proposing, approving, rejecting and releasing a quarantine all need QA Lead. A deep investigation can also file a proposal, which still waits for your decision. An agent can propose a quarantine as an **Agent action** too; approving that action quarantines the test at once, under the agent-action rules. The same queue is on **Flaky tests**, **Proposed**. Proposing needs the `flaky_auto_quarantine` flag, which is on by default. By default an API key that carries the QA Lead rank may approve. Whoever runs the server can require a signed-in person for approving with `GOVERNANCE_REQUIRES_INTERACTIVE_SESSION` (off by default). Rejecting and releasing still accept a key.
- **Run reports.** Accepting and rejecting need QA Lead and a signed-in session. An API key is refused. Each decision is written to the access audit log and the project activity ledger.
- **Agent actions.** A decision needs QA Lead and a signed-in session. An action cannot be approved until the run report that proposed it is accepted, so accept the run report first.
- **Defects.** Approving makes the defect count. A Jira issue is filed only when a Jira project was named at promotion, and outbound Jira calls are blocked while offline mode is on. Rejecting closes the defect as Invalid. With `GOVERNANCE_REQUIRES_INTERACTIVE_SESSION` on, an API key can do neither.

**Review does not block sharing unless an administrator says so.** By default the review gate is **Audit only**: an unreviewed run report can still be exported or shared, and each case that would have been held back is recorded in the access audit log. An Admin turns enforcement on in **Admin → AI → Review gate** by setting a date, or on the server with `REVIEW_GATE_ENFORCED=true`. The default is `false`. Once enforced, an unreviewed report is withheld from the channels that page lists, which include the run report PDF and shared report links. That page is for Admins only. It shows how many reports would have been withheld in the last 30 days, so ask for that number before you ask for enforcement.

## 3. Read the gate policies

1. Open **Releases**, then the **Gate policies** tab. A QA Lead can read this page. Creating, editing, publishing, deactivating and simulating a policy need Admin.
2. Check whether a policy is in force. A new install has none, and the page reads "No active policy: the built-in rule applies."

Keep two verdicts apart:

- **The run recommendation** covers one test run and is the verdict a gate policy drives. A QA Lead can override it with a reason. An administrator can require approval from other people first (`RELEASE_OVERRIDE_REQUIRED_APPROVALS` on the server, default 0, or the override rules of a gate policy, which win).
- **The release gate** covers every run linked to one release. It is one fixed rule, the same for every release, and it has no override. Two settings of the project's gate policy can make it stricter and nothing in a policy can loosen it: the rule **PR test review (release only)** and the option **Test plan runs block the release**.

Because only an Admin changes a policy, a change to how runs are judged is always an administrator's act. The QA lead guide lists the release rule line by line.

## 4. Follow release milestones

The **Releases** page opens for a QA Engineer and above, and you need QA Lead to change anything on it.

1. Open **Releases**. Each release has a status, a **Planned Release Date** and a gate verdict.
2. Open a release and read its phases. A phase has a type (**Planning**, **Development**, **Code Freeze**, **QA Testing**, **UAT**, **Staging** or **Production**) and a status (**Pending**, **In Progress**, **Completed**, **Skipped** or **Failed**). **Add Phase** adds one.
3. Read the release verdict. It is **Go**, **No-Go** or **Not evaluated**. A release that nobody has evaluated reads "Not evaluated yet". The verdict is recorded when a QA Lead presses **Evaluate gate**, and it comes with its evidence: the pass rate, the number of tests with a result, and one line for each blocking test or defect.
4. To record a verdict for one phase, use **Record gate verdict** on that phase.

Things to build into your own process:

- A verdict is a snapshot. Runs that arrive later do not change it until someone presses **Re-evaluate**.
- **Mark as Released** needs every phase completed or skipped. It does not check the release verdict.
- With the `release_phase_gate_enforcement` flag on, completing a phase whose gate is not Go, or skipping a phase, asks for a written reason. The flag is on for a new install. An install that already had users or projects when the flag arrived keeps its stored value.
- Deleting a release or a phase and unlinking a run need Admin.

## 5. Report

- **Summary report.** Open **Reports**. The summary report covers one project. Its **⋯** menu has **Export PDF** and **Export Excel**, and a background version of each for large reports. Any project member can open and export it.
- **Shared report links.** On the **Run gate** page for a run, **Share report** creates a link that opens that run's report without sign-in. Choose **Executive** or **Engineering** and an expiry of 1, 7, 14 or 30 days. Creating a link needs QA Lead, because the report leaves the product. A link can be revoked.
- **Digests.** Open **Admin → Integrations → Digests & views**. Every member can subscribe to an email digest of their own. A digest subscription has a schedule (**Weekly**, **Daily**, **Per Run**, **Per Release** or **Per Suite**, and **Weekly Retro** where that feature is on) and a channel (**Email**, or for a QA Lead also **Slack** or **Teams**). A digest for a release quotes the recorded verdict and reads "not evaluated yet" for a release nobody has evaluated. Email needs a mail server, and `SMTP_ENABLED` is off by default.
- **Compliance pack.** On a release, **Generate pack** (QA Lead) stores a ZIP of the evidence behind the decision on that one release: the release, the run, the run decision, the release verdict, the policy in force, the decision trail, failure clusters, defects, audit events, agent activity and analysis history. The ZIP holds a manifest with a SHA-256 digest of every other file, and a signature over that manifest made with your deployment's own key. **Verify** checks a stored pack, and **ZIP** downloads it. Generating needs the `release_compliance_pack` flag, which follows the same new-install rule as the phase flag above.

A compliance pack is a signed bundle of the evidence behind one release decision. It does not make you, or the release, compliant with any standard. The signing key is stored encrypted in the same database as the data, so the signature does not protect against someone who holds both the database and the application secret.

## 6. Check the audit trail

1. Open **Admin → Security & access → Audit dashboard**. The page needs QA Lead.
2. On the **Audit Events** tab, filter by category and by the last 7, 14, 30 or 90 days. The categories are access, settings, test management, identity, notification, release and report.
3. **Export CSV** needs Admin. One file holds up to 50,000 events.
4. Open **Admin → Security & access → Activity log**. This is the activity ledger of one project: the events in order. Any project member can read a project's activity through the API, the page is in the Admin area, and **Export CSV** there needs QA Lead in that project.
5. For changes to test cases, open **Test cases**, then **More**, then **Audit log**.

Three protections are optional, and all three are off until someone turns them on:

| Protection | What it does | Default | Who turns it on |
|---|---|---|---|
| **Protection in the database** | The database refuses changes to audit records, signatures and saved versions of test cases, test plans and test strategies. Records that reach their retention period are still removed | Off | Admin, on the Audit Dashboard (**Turn on**) |
| Signed checkpoints | Every hour TestLookup signs a checkpoint over the new audit records. **Check now** under **Check of the audit records** then shows each period in which a record was changed, removed or added | Off (`AUDIT_SEAL_ENABLED=false`) | Whoever runs the server. Set it for the API and the worker and restart both |
| Electronic signatures | A person enters their password or authenticator code to approve or reject a test case, approve a strategy, create a baseline or close a test plan run | Off for each project | QA Lead, in **Edit Project** on the **Projects** page: **Require an electronic signature on test management decisions** |

The first two cards are shown to an Admin only. Database protection stops mistakes and faulty tools. It does not stop a person who holds the database's own credentials.

## 7. Set retention and holds

Retention is set for each project in **Admin → Project → Retention & purge**. Only an Admin can open that page, change a policy or run a purge. Scheduled purging is off until an Admin enables it, so by default nothing is removed.

| Clock | Covers | Default |
|---|---|---|
| Raw events | Live event data and raw uploaded payloads | 90 days |
| Runs | Test runs and what belongs to them, including stored analysis versions | 365 days |
| Artifacts | Report, upload and pipeline files in object storage | 180 days |
| Audit | Access and test-management audit records, signatures, decision reports, the activity ledger and expired compliance packs | 2,555 days, about 7 years |

- The audit period cannot be shorter than the runs period, so the record of a run outlives the run.
- The scheduled purge keeps the newest 10 runs of a project by default.
- The log of settings changes, which also holds the record of each purge, is never purged.
- A compliance pack is kept for 2,557 days by default, on its own date.

**Holds.** A hold keeps records from the purge and from deletion. A QA Lead can place one, signed in, on a release (**Place legal hold** on the release) or on a compliance pack (**Legal hold**), with a reason of 3 to 500 characters and an optional expiry. An Admin can also hold a whole project under **Legal holds** on the retention page. The API takes a hold on a project or a run from a QA Lead too. Only an Admin releases a hold. An expired hold stops applying.

## What you have now

- A view of who holds which rank and job role, on the instance and in each project.
- One queue for the approvals that only a lead can give, and the settings that decide whether a second person is needed.
- The split between the run recommendation that a gate policy drives and the fixed release gate.
- Release phases and a recorded Go, No-Go or Not evaluated verdict with its evidence.
- A summary report, share links, digests and a signed evidence pack for a release.
- The audit pages, the three optional protections with their defaults, and the retention periods.

## What stays outside the product

- **No certification.** TestLookup holds no certification against any standard, and using it does not certify you. Whether your process meets a standard is your assessment.
- **No immutable audit log by default.** The application only adds audit records, but the database accepts changes to them until an Admin turns on **Protection in the database**. Even then, someone with the database's own credentials can switch it off. Signed checkpoints, which show such a change afterwards, are off by default.
- **Review is recorded, not required.** Not every generated result is approved by a person. Review blocks sharing only once an administrator enforces the review gate.
- **No override and no "Conditional Go" for a release.** A release reads Go, No-Go or Not evaluated. Only a run recommendation can read Conditional Go or be overridden.
- **No quarantine without a decision.** A test is quarantined only when an account with the QA Lead rank approves it.
- **No separate approver by default.** The person who proposed a quarantine or raised a defect can approve it until `QUARANTINE_APPROVER_MUST_DIFFER` is on.
- **The release verdict does not lock a release.** A release that reads No-Go can still be marked Released once its phases are done.

## Next

- [Getting started for QA leads and release managers](qa-lead-release-manager.md): create a release, link runs, evaluate the gate and block a pipeline.
- [Roles and permissions](../../../../user-guide/roles-and-permissions.md): ranks, job roles and project roles in full.
- [Release gates](../../../../user-guide/release-gates.md): gate policies, overrides and approvals.
- [Compliance and governance](../../../../user-guide/compliance.md): what a pack holds, how to verify one, and what the product does not provide.
- [Administration](../../../../user-guide/administration.md): retention, holds and the settings an administrator owns.
- [Audit protection](../../../operations/audit-protection.md) and [feature flags](../../../operations/feature-flags.md): how the optional protections work, and flag defaults.
- [Flaky tests](../guides/flaky-tests.md), [release tracking and Go or No-Go](../guides/release-go-no-go.md) and [reports and sharing](../guides/reports-and-sharing.md): the use-case guides.
- Other guides: [developer or SDET](developer-sdet.md), [QA engineer](qa-engineer.md), [platform administrator](platform-administrator.md), and the [guide index](./README.md).
