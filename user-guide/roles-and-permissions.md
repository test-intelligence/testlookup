# Roles and permissions

## Pull request draft reviews

Project members can inspect pull requests and evidence. Human QA engineers, QA leads and administrators can make decisions and subscribe to alerts. QA leads and administrators can sponsor drafting, change project limits and see review measures. The project role and instance role must both allow the action, with an instance administrator exempt from project membership. A draft author cannot accept or approve cases. See [Draft tests from GitHub](pull-request-drafts.md).

## Role overview

Main source for what each role can do: the in-app guide's **Roles and permissions** page (`/docs/roles` on
your instance, source [roles.md](../frontend/src/content/guide/roles.md)). It has the ten roles, how a person's access is worked out, what each
role can do today and the full permission reference. Read it when you decide what role someone needs, or when
someone asks why a button is missing for them.

This page is the main source for an administrator's side of roles: [giving roles](#giving-roles),
[AI agent identities](#ai-agents), [checking what someone can do](#checking-what-someone-can-do) and
[upgrading](#upgrading-and-rolling-back). Which settings page each role may open, field by field, is in
[Administration & settings](administration.md#roles-and-access).

## The ten roles

Main source: [The ten roles](../frontend/src/content/guide/roles.md#the-ten-roles). In short: five **ranks**, each including everything the ranks
below it can do (`VIEWER`, `TESTER`, `QA_ENGINEER`, `QA_LEAD`, `ADMIN`); four **job roles** for the rest of a
release team (`RELEASE_MANAGER`, `PROJECT_MANAGER`, `PRODUCT_MANAGER`, `DEVELOPER`); and `AGENT` for a registered
AI agent. A job role is not a rank: on any page or action that asks for a rank, it counts as `VIEWER`.

## How access is decided

Main source: [How your access is worked out](../frontend/src/content/guide/roles.md#how-your-access-is-worked-out). In short: membership decides
which projects a person sees, and in a project the lower of their instance role and their project role decides
what they may change.

## What each role can do today

Main source: [What each role can do today](../frontend/src/content/guide/roles.md#what-each-role-can-do-today). The pages each rank may open are
in [Administration & settings](administration.md#roles-and-access).

## Permission reference

Main source: [Permission reference](../frontend/src/content/guide/roles.md#permission-reference): every permission, what it allows, which of the
ten roles hold it and how far an AI agent may ever hold it. The table is generated from
`backend/app/core/permissions.py`, and a test fails when the two differ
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
`AGENT` role, instead of a borrowed person's account. An administrator registers it under
**Admin → AI → AI agents → Agent identities**, for a **sponsor** (the person accountable for it), in named projects, with chosen
permissions and an expiry.

- It never holds more than its sponsor: in each project its permissions are its grants, limited to what the
  sponsor holds there, checked on every request. When the sponsor loses access to the project, the agent's key
  stops working.
- It never holds a **never** permission of the [permission reference](../frontend/src/content/guide/roles.md#permission-reference): signing, deciding, approving, overriding, administering,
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
policies on **Admin → AI → AI agents → Policies**, not principals with a role.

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
