# Roles and permissions

## Pull request draft reviews

Project members can inspect pull requests and evidence. Human QA engineers, QA leads and administrators can make decisions and subscribe to alerts. QA leads and administrators can sponsor drafting, change project limits and see review measures. The project role and instance role must both allow the action, with an instance administrator exempt from project membership. A draft author cannot accept or approve cases. See [Draft tests from GitHub](pull-request-drafts.md).

## Role overview

Who can do what in TestLookup: the ten roles, how a person's access is worked out, what each role can do today,
the full permission reference, and how roles are given. Read it when you decide what role someone needs, or when
someone asks why a button is missing for them.

The settings pages themselves (which page each role may open, field by field) are in
[Administration & settings](administration.md#roles-and-access) and in the in-app guide's **Roles and
permissions** page (`/docs/roles` on your instance, source
[roles.md](../frontend/src/content/guide/roles.md)).

## The ten roles

Five **ranks**. Each includes everything the ranks below it can do:

| Role | For |
|---|---|
| `VIEWER` | Reads everything in their projects; changes nothing |
| `TESTER` | Runs manual and acceptance tests assigned to them |
| `QA_ENGINEER` | Writes, runs and triages tests; sends results; files defects |
| `QA_LEAD` | Owns quality for a project: releases, quarantine, test-case approval, most settings |
| `ADMIN` | Runs the instance: users, SSO, feature flags, retention, integrations |

Four **job roles** for the rest of a release team, and one for AI agents:

| Role | For |
|---|---|
| `RELEASE_MANAGER` | Owns each release end to end: readiness, sign-offs, the go / no-go call |
| `PROJECT_MANAGER` | Owns the schedule: phase dates, plan assignees, risks, status reports |
| `PRODUCT_MANAGER` | Owns requirements and acceptance: acceptance criteria, UAT, acceptance sign-off |
| `DEVELOPER` | Fixes what breaks: triages their own failures, proposes quarantine, links fixes |
| `AGENT` | A registered AI agent acting for a person (its sponsor). Never given to a person |

A job role is not a rank: on any page or action that asks for a rank, a job role counts as `VIEWER`. That keeps
a new role from gaining a change it was never meant to have.

## How access is decided

1. **Membership decides what you see.** You see only the projects you belong to (an administrator sees all).
2. **You have roles on the instance and in each project.** Your instance role is set under **Users**; in each
   project you also have a project role, set under **Members & access**.
3. **Extra roles add a job on top.** A person can hold job roles besides their role: a QA engineer who is also
   the release manager, a developer who is also a product manager. Only the role gives the rank; extra roles only
   add what those jobs may do.
4. **The lower of the two decides changes.** In a project, what you may *change* is what both your instance roles
   and your project roles allow. A QA lead who is a viewer in one project only reads there, and a viewer made QA
   lead in a project still cannot change anything there. What you may *read* follows your project role: a page or
   list kept for QA leads or QA engineers asks for that role in the project too.
5. **Pages and actions ask for a rank or a permission.** Most still ask for a rank (for example, sending results
   needs `QA_ENGINEER`). An action that names a **permission** admits every role that holds it, ranks included:
   the five ranks hold exactly the permissions their rank always gave them, so nothing changed for them. The
   reference table below lists all 47 permissions.

When the server refuses, it says what was missing: the rank (`Requires at least QA_LEAD role`), or the permission
and which roles hold it (`Requires the 'analysis.trigger' permission in this project (held by: …)`).

## What each role can do today

**The five ranks** can do what they always could; [Administration & settings](administration.md#roles-and-access)
lists the pages by rank.

**Job roles** carry the permissions in the reference table, but a permission only counts where an action asks
for it. Today that is:

- **Reading.** Everything a viewer reads in their projects, with the viewer's sidebar.
- **Generate comparison report** on **Run compare**: the release manager and the developer hold
  `analysis.trigger`, so they see the button and the server accepts the request.
- **Test plan runs.** The three manager roles hold `testplan.schedule`, so they can assign test cases in a run,
  reopen a closed run and add or edit test environments. The product manager also holds `testplan.execute`, so
  they can record results on cases that are unassigned or assigned to them, and raise a defect from a failed result. That defect does not wait for a QA lead, because they also hold `defect.create`. Starting, editing and closing a run
  need `testplan.write`, which no job role holds.
- **Requirement records.** The product manager holds `requirement.write`, so they can add, edit, retire and
  restore requirement records and change the tracker look-up setting.
- **Email reports by role.** A project's QA lead decides which report sections each role receives, job roles
  included (a developer gets AI analysis, the managers get the release and quality gate sections by default), and
  each person can narrow their own choice. See [Email report sections](administration.md#email-report-sections)
  and the [email report guide](../docs/product/email-report-content.md).
- **Your own pages.** **Profile** and **My notifications**, like every role.

Everything else a job role is meant for (the release cockpit, the delivery plan, feature readiness, the developer
inbox) asks for a rank until its page is built. **My API keys**, sending results and the **Releases** page, for
example, still need `QA_ENGINEER`. Someone who needs to do those today should hold a rank as their role and the
job role as an extra role: a QA engineer who is also the release manager reaches the Releases page as a QA
engineer, and gets the release manager's sections in their report emails.

**Conditional permissions** (marked ◐ in the table) hold only for some things: a developer triages failures in
tests they own, a project manager signs a release only where they are a required signer. The check that decides
each condition arrives with the page that uses it; until then a conditional permission counts as not held.

**AI agents** read what their grants and their sponsor allow; see [AI agents](#ai-agents) below.

## Permission reference

What each role holds. ✓ held; ◐ held under a condition (footnotes); blank not held. The AI agent column says how
far an agent may ever hold it: **✓** comes with the agent role (reads), **if granted** an administrator may grant it
at registration (a **proposal** or **draft** permission is one whose changes are meant to wait for a person or stay
a draft), **never** whatever its grants say.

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

The table is generated from `backend/app/core/permissions.py`, and a test fails when the two differ
(`backend/tests/regression/test_roles_guide_matches_the_catalogue.py`).

## Giving roles

- **Instance role and extra roles**: **Users** (administrators): **Edit**, **Add User** and **Invite User** each
  have the role and an **Extra roles** picker. An invitation's extra roles, for the instance and per project,
  apply when it is accepted.
- **Project role and extra roles**: **Members & access** (`/users?tab=project-members`): a member's role, and
  **Extra roles** under the member.
- **Who may give what.** Only administrators change instance roles and instance extra roles. Only administrators
  give the release manager, project manager and product manager roles, in any project: those people own
  sign-offs, schedules and acceptance. A QA lead may give any other project role or extra role when they hold
  every permission it carries in that project (a developer, tester, QA engineer or viewer, but not an
  administrator); **Members & access** offers a QA lead only those. Nobody changes their own role, and these
  pages never give `AGENT`.
- **Single sign-on and SCIM.** An identity-provider group mapped to a job role adds it as an extra role; the
  highest mapped rank still sets the role. The SSO role-mapping preview lists both. A project granted only through
  job-role groups gives the person `VIEWER` there plus the job role. See
  [Single sign-on](administration.md#single-sign-on-saml-openid-connect-and-scim).
- **MFA.** A policy that applies from `QA_LEAD` up also covers release and product managers, who sign releases.
  **Also require it from** names job roles that need MFA whatever their rank. See
  [Workspace policy](administration.md#workspace-policy-admin).
- **Feature flags.** A flag limited to roles matches extra roles too.

Every role and extra-role change is recorded in the access audit, with who made it and the value before and after.

## AI agents

An AI agent that calls TestLookup (a CI bot, a scheduled triage job, an assistant) gets its own identity with the
`AGENT` role, instead of a borrowed person's account. An administrator registers it under **Settings › AI agents ›
Agent identities**, for a **sponsor** (the person accountable for it), in named projects, with chosen
permissions and an expiry.

- It never holds more than its sponsor: in each project its permissions are its grants, limited to what the
  sponsor holds there, checked on every request. When the sponsor loses access to the project, the agent's key
  stops working.
- It never holds a **never** permission in the table: signing, deciding, approving, overriding, administering,
  deleting and creating keys stay with people.
- It never signs in. It uses keys bound to one of its projects, with scopes (`project:read`, `project:write`,
  `stream:write`, never `project:admin`) and an expiry of at most 30 days. `stream:write` also needs the
  `run.ingest` grant.
- Its rank is `VIEWER`, so it changes only what an action naming one of its permissions allows.
- Deactivating or erasing the sponsor revokes the agent and its keys. **Revoke all agents** and the
  `agent_principals` feature flag stop every agent at once.

An agent's key works with the MCP server: as `TESTLOOKUP_API_KEY` on stdio, and as the client's bearer
credential on the network once `TESTLOOKUP_MCP_API_KEY_AUTH=true` is set (see
[Connecting AI assistants](assistant-connectors.md)). The full procedure is in
[Agent identities](administration.md#agent-identities--an-ai-agent-as-an-accountable-principal-settingsai-agentstabidentities).

An assistant that a **person** connects by [signing in](assistant-connectors.md#sign-in-with-oauth) is not an agent
identity. It acts as that person, whatever their role, in the one project they chose and with the permissions they
ticked (`project:read`, and `project:write` or `ai` where the operator offers them, never `project:admin`). Its writes
are recorded under the person's name with the connection's id.

The **Investigator** and **Fixer** are a different thing: built-in agents that work inside TestLookup under the
policies on **Settings › AI agents › Policies**, not principals with a role.

## Checking what someone can do

- **Ask the server.** `GET /api/v1/me/permissions?project_id=<project>` answers the caller's roles and the
  permissions they hold for reading and for changing, in that project. The web app uses it to decide which
  buttons to show; the server still checks every request.
- **For reviewers.** `backend/tests/security_role_access_matrix.json` lists every role-gated API route and the roles
  it admits; a change to any role's access shows up as a difference in that file.

## Upgrading and rolling back

The roles arrived with migrations `0266` (extra roles) and `0267` (agent identities). Rolling back past them turns
every new role into `VIEWER` and drops extra roles and agent identities; see [UPGRADING.md](../UPGRADING.md).

## Questions

**A release manager cannot open Releases.** The Releases page asks for `QA_ENGINEER` until the release cockpit is
built. Give the person `QA_ENGINEER` as their role and `RELEASE_MANAGER` as an extra role.

**Why can a developer generate a comparison report but not send results?** Generating the report asks for the
`analysis.trigger` permission, which developers hold. Sending results still asks for the `QA_ENGINEER` rank.

**A QA lead cannot make someone a product manager.** Only administrators give the three manager roles.

**Can an agent approve its own proposal?** No. `agent.proposal.approve` is never an agent's.
