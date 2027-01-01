# Roles and permissions

Who can do what: the ten roles, how your access in a project is worked out, what each role can do today, and the
full list of permissions. This page is the main source for those four. Giving roles and registering AI agent
identities are an administrator's work: their main source is the operator guide in the repository
([user-guide/roles-and-permissions.md](https://github.com/test-intelligence/testlookup/blob/main/user-guide/roles-and-permissions.md)),
and this page only sums them up. Which settings page each role may open is in
[Settings and administration](/docs/administration#who-can-open-what).

## The ten roles

Five **ranks**, each including everything the ranks below it can do:

| Role | For |
|---|---|
| **Viewer** (`VIEWER`) | Reads everything in their projects; changes nothing |
| **Tester** (`TESTER`) | Runs manual and acceptance tests assigned to them |
| **QA Engineer** (`QA_ENGINEER`) | Writes, runs and triages tests; sends results; files defects |
| **QA Lead** (`QA_LEAD`) | Owns quality for a project: releases, quarantine, test-case approval, most settings |
| **Admin** (`ADMIN`) | Runs the instance: users, SSO, feature flags, retention, integrations |

Four **job roles** for the rest of a release team, and one for AI agents:

| Role | For |
|---|---|
| **Release Manager** (`RELEASE_MANAGER`) | Assigns test plan runs, manages test environments and generates run comparison reports. Otherwise a Viewer; release changes need QA Lead |
| **Project Manager** (`PROJECT_MANAGER`) | Assigns and reopens test plan runs and manages test environments. Otherwise a Viewer |
| **Product Manager** (`PRODUCT_MANAGER`) | Writes requirements, assigns and runs test plan runs, and raises defects from failed results. Otherwise a Viewer |
| **Developer** (`DEVELOPER`) | Generates run comparison reports. Otherwise a Viewer; sending results and triage need QA Engineer |
| **AI Agent** (`AGENT`) | A registered AI agent acting for a person, its sponsor. Never given to a person |

A job role is not a rank: wherever a page or action asks for a rank, a job role counts as a viewer.

## How your access is worked out

- **Membership decides what you see.** You see only the projects you belong to; an administrator sees all.
- **You have a role for the instance and one in each project.** Administrators set the first under **Users** and
  the second under **Members & access**.
- **Extra roles add a job on top of your role.** A QA engineer can also be the release manager, a developer can
  also be a product manager. Only your role gives your rank; extra roles only add what those jobs may do. The
  account menu and **Users** show both, for example "QA Engineer + Release Manager".
- **The lower of the two decides changes.** In a project you may change only what both your instance roles and your
  project roles allow. A QA lead who is a viewer in one project only reads there. What you may read follows your
  project role: a part kept for QA leads or QA engineers asks for that role in the project too.
- **Pages and actions ask for a rank or a permission.** Most ask for a rank, as they always did (for example,
  sending results needs `QA_ENGINEER`). One that names a **permission** admits every role holding it; the five
  ranks hold exactly what their rank always gave them. The [permission reference](#permission-reference) lists
  every permission.

When something is refused, the message names what was missing: a rank (`This needs the QA Lead role or higher.`),
or a permission, what it allows and the roles that include it (`This needs the 'analysis.trigger' permission in this
project (trigger AI analysis, investigations and pipelines), which your role does not include. Roles that include
it: …`).
A viewer made QA lead in one project still cannot change anything there, because the instance role is the lower
of the two.

## What each role can do today

**The five ranks** do what they always did; [Who can open what](/docs/administration#who-can-open-what) lists the
pages.

**Job roles** read what a viewer reads, with a viewer's sidebar. A permission only counts where an action asks for
it. Today that is:

- **Run compare › Generate comparison report**: release managers and developers hold `analysis.trigger`, so they
  see the button and the server accepts the request.
- **Test plan runs**: the three manager roles hold `testplan.schedule`, so they can assign test cases in a run,
  reopen a closed run and add or edit test environments. The product manager also holds `testplan.execute`, so
  they can record results on cases that are unassigned or assigned to them, and raise a defect from a failed
  result. That defect does not wait for a QA lead, because they also hold `defect.create`. Starting, editing and
  closing a run need `testplan.write`, which no job role holds.
- **Requirement records**: the product manager holds `requirement.write`, so they can add, edit, retire and
  restore requirement records and change the tracker look-up setting.
- **Report emails by role**: a project's QA lead chooses which sections each role receives (a developer gets AI
  analysis; the three managers get the release and quality gate sections by default), and each person can narrow
  their own under **My notifications** (see [Email (SMTP) and channels](/docs/administration#email-smtp-and-channels)).
- **Your own pages**: **Profile** and **My notifications**, like every role.

The pages built for each job (a release cockpit, a delivery plan, feature readiness, a developer inbox) are not
there yet, so **Releases**, **My API keys** and sending results still need **QA Engineer**. Someone who needs those
now should have a rank as their role and the job role as an extra role: a QA engineer who is also the release
manager reaches the Releases page as a QA engineer, and gets the release manager's sections in their report emails.

**Conditional permissions** (◐ below) hold only for some things: a developer triages failures in tests they own,
a project manager signs a release only where they are a required signer. Each condition is checked by the page
that uses it; until that page exists, the permission counts as not held.

**AI agents** read what their grants and their sponsor allow; see [AI agents](#ai-agents) below.

## Permission reference

✓ held; ◐ held under a condition (see the notes under the table); blank not held. The **AI agent** column says how
far an agent may ever hold it: ✓ comes with the agent role, **if granted** an administrator may grant it (a
**proposal** or **draft** permission is one whose changes are meant to wait for a person or stay a draft),
**never** whatever it was granted.

<!-- permission-table:start -->
| Permission | Allows | Viewer | Tester | QA eng. | QA lead | Admin | Release mgr | Project mgr | Product mgr | Developer | AI agent |
|---|---|---|---|---|---|---|---|---|---|---|---|
| **Reading and AI** | | | | | | | | | | | |
| `project.read` | Read a project's runs, results, clusters, releases and reports | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `requirement.read` | Read requirements and the coverage matrix | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ |
| `ai.chat` | Ask AI (feature flags still apply) | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | if granted |
| **Results, triage and quarantine** | | | | | | | | | | | |
| `run.ingest` | Ingest, upload or stream test results |  |  | ✓ | ✓ | ✓ |  |  |  | ✓ | if granted |
| `run.delete` | Delete runs |  |  |  |  | ✓ |  |  |  |  | never |
| `analysis.trigger` | Trigger AI analysis, investigations and pipelines |  |  | ✓ | ✓ | ✓ | ✓ |  |  | ✓ | if granted |
| `failure.triage.assigned` | Triage failures assigned to me or in code I own |  |  | ✓ | ✓ | ✓ |  |  |  | ◐ ¹ | if granted (proposal) |
| `failure.triage.any` | Assign, reassign or resolve any failure in the project |  |  |  | ✓ | ✓ |  |  |  |  | never |
| `classification.correct` | Correct an AI root-cause classification |  |  | ✓ | ✓ | ✓ |  |  |  | ✓ | if granted (proposal) |
| `defect.create` | Promote a cluster to a defect or file an issue |  |  | ✓ | ✓ | ✓ | ✓ |  | ✓ | ✓ | if granted (draft) |
| `quarantine.propose` | Propose quarantining a flaky test |  |  |  | ✓ | ✓ |  |  |  | ◐ ¹ | if granted |
| `quarantine.decide` | Approve, reject or release a quarantine |  |  |  | ✓ | ✓ |  |  |  |  | never |
| **Tests and plans** | | | | | | | | | | | |
| `testcase.request_drafts` | Request draft tests for tracked pull requests |  |  | ✓ | ✓ | ✓ |  |  |  |  | if granted (draft) |
| `testcase.write` | Create and edit managed test cases and suites |  |  | ✓ | ✓ | ✓ |  |  |  | ✓ | if granted (draft) |
| `testcase.review` | Review managed test cases |  |  | ✓ | ✓ | ✓ |  |  |  | ✓ | never |
| `testcase.approve` | Approve managed test cases |  |  |  | ✓ | ✓ |  |  |  |  | never |
| `testplan.write` | Create and edit test plans and their items |  | ✓ | ✓ | ✓ | ✓ |  |  |  |  | if granted (draft) |
| `testplan.schedule` | Set dates, owners and assignees on plans, phases and UAT cycles |  |  |  | ✓ | ✓ | ✓ | ✓ | ✓ |  | never |
| `testplan.execute` | Record manual results on assigned items |  | ✓ | ✓ | ✓ | ✓ |  |  | ✓ |  | never |
| `ownership.manage` | Manage suite owners, ownership rules and the default QA lead |  |  |  | ✓ | ✓ |  |  |  |  | never |
| `taxonomy.manage` | Manage test level and type classification rules |  |  |  | ✓ | ✓ |  |  |  |  | never |
| **Requirements and acceptance** | | | | | | | | | | | |
| `requirement.write` | Create and edit requirements and acceptance criteria |  |  |  | ✓ | ✓ |  |  | ✓ |  | if granted (draft) |
| `requirement.link` | Link tests to requirements |  |  | ✓ | ✓ | ✓ |  |  | ✓ | ✓ | if granted (proposal) |
| `uat.manage` | Create UAT cycles and assign testers |  |  |  | ✓ | ✓ |  |  | ✓ |  | never |
| `acceptance.signoff` | Accept or reject a requirement or UAT cycle |  |  |  | ✓ | ✓ |  |  | ✓ |  | never |
| **Risks** | | | | | | | | | | | |
| `risk.write` | Write the risks and blockers register |  |  | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | ✓ | if granted |
| `risk.accept` | Accept a known issue as a release exception |  |  |  | ✓ | ✓ | ✓ |  | ✓ |  | never |
| **Releases and reports** | | | | | | | | | | | |
| `release.write` | Create, edit and activate releases, phases and run links |  |  |  | ✓ | ✓ | ✓ |  |  |  | never |
| `release.schedule` | Change release and phase dates and milestones |  |  |  | ✓ | ✓ | ✓ | ✓ |  |  | never |
| `release.gate.evaluate` | Evaluate a release or phase gate |  |  |  | ✓ | ✓ | ✓ |  |  |  | if granted |
| `release.checklist.manage` | Manage readiness checklist items and evidence |  |  |  | ✓ | ✓ | ✓ |  |  |  | if granted (proposal) |
| `release.signoff` | Sign a release as a required signer |  |  |  | ✓ | ✓ | ✓ | ◐ ³ | ✓ |  | never |
| `release.decide` | Record the go / no-go decision |  |  |  | ✓ | ✓ | ✓ |  |  |  | never |
| `release.override.request` | Request a gate override |  |  |  | ✓ | ✓ | ✓ |  |  |  | never |
| `release.override.approve` | Approve someone else's gate override |  |  |  | ✓ | ✓ | ✓ |  |  |  | never |
| `release.calendar.manage` | Manage the release calendar and freeze windows |  |  |  | ✓ | ✓ | ✓ | ✓ |  |  | never |
| `release.delete` | Delete releases, phases and run links |  |  |  |  | ✓ |  |  |  |  | never |
| `gate_policy.write` | Draft release gate policies |  |  |  |  | ✓ | ✓ |  |  |  | never |
| `gate_policy.publish` | Publish or deactivate release gate policies |  |  |  |  | ✓ |  |  |  |  | never |
| `report.publish` | Publish status and completion reports and compliance packs |  |  |  | ✓ | ✓ | ✓ | ✓ |  |  | if granted (draft) |
| **Administration** | | | | | | | | | | | |
| `audit.read.project` | Read one project's audit trail |  |  |  | ✓ | ✓ | ✓ |  |  |  | never |
| `project.settings` | Change one project's settings and integrations |  |  |  | ✓ | ✓ |  |  |  |  | never |
| `member.manage` | Add and remove project members and set their roles |  |  |  | ✓ | ✓ |  |  |  |  | never |
| `apikey.create.own` | Mint my own API keys |  |  | ✓ | ✓ | ✓ | ✓ |  |  | ✓ | never |
| `agent.proposal.approve` | Approve or reject an agent's proposal |  |  |  | ✓ | ✓ | ◐ ² |  |  | ◐ ² | never |
| `agent.manage` | Register agents, grant their permissions, revoke them |  |  |  |  | ✓ |  |  |  |  | never |
| `instance.admin` | Users, SSO/SCIM, flags, retention, storage, maintenance |  |  |  |  | ✓ |  |  |  |  | never |

¹ only for failures in tests they own. ² only for proposals in their own area. ³ only where they are a required signer.
<!-- permission-table:end -->

The table is generated from the code (`backend/app/core/permissions.py`), and a test fails when the two differ.

## Giving roles

Main source: the operator guide,
[Giving roles](https://github.com/test-intelligence/testlookup/blob/main/user-guide/roles-and-permissions.md#giving-roles).
In short:

- **Users** (administrators) sets a person's role and **Extra roles**; **Members & access** sets a member's
  project role and extra roles.
- Only administrators change instance roles, and only administrators give the release manager, project manager and
  product manager roles. A QA lead may give a project role only when they hold every permission it carries in that
  project. Nobody changes their own role.
- Single sign-on groups and the MFA policy can name job roles too (see
  [SSO and identity](/docs/administration#sso-and-identity) and [MFA and lockout](/docs/administration#mfa-and-lockout)).

## AI agents

Main source: the operator guide,
[AI agents](https://github.com/test-intelligence/testlookup/blob/main/user-guide/roles-and-permissions.md#ai-agents).
In short: an AI agent that calls TestLookup gets its own identity instead of a borrowed person's account. An
administrator registers it under **Admin → AI → AI agents → Agent identities**, with a **sponsor** (the person
accountable for it), its projects, its permissions and an expiry. It never holds more than its sponsor and never a
**never** permission above, it never signs in, and its keys are bound to one project and expire within 30 days.

More in [AI agents and agent activity](/docs/administration#ai-agents-and-agent-activity). The Investigator and the
Fixer are built-in agents governed by the **Policies** tab; see [AI agents](/docs/ai-agents).

## Checking what you can do

`GET /api/v1/me/permissions?project_id=<project>` answers your roles and the permissions you hold in a project,
for reading and for changing. The web app uses the same answer to decide which buttons to show; the server still
checks every request.
