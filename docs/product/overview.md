# Product overview

[Documentation home](../README.md)

TestLookup turns test execution data into a project-scoped history of quality, evidence and decisions. Its central objects are projects, test runs, per-run executions, canonical test identities, analyses, releases and reviews. Teams can start with report files and deterministic analysis, then enable richer live events, model-assisted investigation and external integrations.

## People and jobs

| Persona | Main job | Primary surfaces | Success evidence |
|---|---|---|---|
| Test/automation engineer | Import results and distinguish product, test-data, automation, flaky and infrastructure failures | Runs, individual tests, My Failures, compare, live execution | Durable run, explainable classification, assigned action |
| QA engineer | Maintain coverage and authored test content | Suites, canonical tests, test management, plans, knowledge generation | Reviewed test lifecycle and traceable execution history |
| QA lead | Review AI conclusions and decide release readiness | Reviews, intelligence, release gate, releases, quarantine | Accepted/rejected report, auditable decision and reasons |
| Developer/service owner | Investigate failures in an owned area | Evidence, clusters, ownership, commit attribution, Jira defects | Reproducible evidence and a tracked correction |
| Platform administrator | Operate storage, identity, workers and policies | Settings, identity audit, integration health, retention, storage | Healthy queues, authorized access, recoverable data |
| Viewer/manager | Understand trends and delivery risk | Overview, summary reports, value metrics | Scoped, current information with clear denominators and review state |
| CI/agent client | Submit telemetry and retrieve policy results | API, CLI, SDK, MCP | Stable IDs, explicit terminal state, actionable errors |

Roles are `VIEWER < TESTER < QA_ENGINEER < QA_LEAD < ADMIN`. Project membership and API-key scope apply in addition to role. This table describes typical responsibilities, not a complete permission grant; handlers and dependency checks are authoritative. [Security](../architecture/security.md).

## Who can do what

TestLookup has ten roles: five ranks, four job roles and one role for AI agents. This section is a summary, checked against the code at `efda6699e` and not walked on a running instance. The [roles and permissions guide](../../user-guide/roles-and-permissions.md) has all 47 permissions, and each rank and job role has a [getting started guide](launch/getting-started/README.md).

### The five ranks

Each rank can do everything the ranks below it can.

| Rank | Adds, over the rank below | Cannot yet |
|---|---|---|
| Viewer | Reads every page in its projects except Releases and the Admin area. Exports the summary report and test cases. Sets its own notifications | Change project data, apart from refreshing a run's analysis and sharing a saved view |
| Tester | Records results in test plan runs. Creates and edits test cases and test plans. Starts and closes a test plan run. Raises a defect from a failed result; it waits for a QA lead | Upload results, read a test's full stored analysis, open Releases |
| QA Engineer | Uploads results and creates API keys. Reads, starts and corrects the analysis of a test. Creates defects. Reviews test cases. Opens the Releases page | Create or evaluate a release, approve a quarantine |
| QA Lead | Creates releases and evaluates the release gate. Proposes and decides quarantines. Accepts or rejects run reports. Approves defects and agent actions. Creates share links and compliance packs. Assigns test plan runs. Opens the Admin area | Change gate policies, users, feature flags or retention policies. A QA lead can place a retention hold and set a project's GitHub, GitLab and webhook integrations |
| Admin | Creates users and sets instance roles. Changes gate policies, feature flags, retention policies, SSO and instance integration settings. Deletes runs, releases and phases | |

### The four job roles

A job role is not a rank. Where an action asks for a rank, a job role counts as Viewer. A job role adds the actions below, which ask for a permission by name. It can be a person's main role, or an extra role on top of a rank.

| Job role | Adds, over a Viewer | Run report email sections |
|---|---|---|
| Release Manager | Assigns and reopens test plan runs and manages test environments (`testplan.schedule`). Generates a comparison report on Run compare (`analysis.trigger`) | Project, results, trends, release |
| Project Manager | Assigns and reopens test plan runs and manages test environments (`testplan.schedule`) | Project, results, trends, release |
| Product Manager | The same as a project manager, and records results in a test plan run (`testplan.execute`), raises a defect from a failed result, and adds and edits requirement records (`requirement.write`). Results can be recorded on cases that are unassigned or assigned to them | Project, results, trends, release |
| Developer | Generates a comparison report on Run compare (`analysis.trigger`) | Project, results, trends, run, suites, failures, AI analysis |

Two checks inside handlers also read a permission. A defect raised from a failed result by someone who holds `defect.create` (release manager, product manager, developer) is created without waiting for a QA lead. A QA engineer whose project role is Developer can still correct an analysis in that project.

The role descriptions in the app say more than this, for example that a release manager owns the Go or No-Go call. The routes for those actions still ask for a rank, so a release manager who must evaluate the gate needs the QA Lead rank with Release Manager as an extra role. [Issue 952](https://github.com/test-intelligence/testlookup/issues/952) tracks the difference.

### The AI agent role

`AGENT` is for a registered AI agent and is never given to a person. An agent reads what its grants and its sponsor allow. It can never hold a permission marked "never" or blank for agents in the permission table, such as deciding a quarantine or recording a release decision.

### How access is decided

- **Membership.** A person sees only the projects they belong to. An administrator sees all.
- **Two roles.** A person has roles on the instance and roles in each project. To change something in a project, both must allow it. An instance administrator is not lowered by a project role.
- **Who gives roles.** An administrator sets instance roles and gives the Release Manager, Project Manager and Product Manager roles. The API lets a QA lead add a project member and set a project role up to their own authority; the **Project access** page shows those controls to an administrator only ([issue 962](https://github.com/test-intelligence/testlookup/issues/962)).
- **API keys.** A key carries its owner's role, narrowed by the key's scopes. Creating one needs QA Engineer.

## Feature domains

**Collection and history.** Upload supported reports, post batches, receive object-storage sentinel events, or stream live SDK events. File parsing, persistence and AI work are asynchronous. Suite/canonical identities connect executions across runs; CI metadata, environment and execution timestamps improve comparison and release attribution.

**Failure intelligence.** Rules, trained classifiers and configured language models share analysis contracts. The offline graph produces anomalies, classifications and a summary; the deep graph adds clusters, child investigations, specialist evidence, risk and a decision report. Findings include provenance, confidence and missing-evidence signals rather than a guarantee of root cause.

**Human governance.** Per-project agent settings and versioned workflow definitions constrain execution. Reports have a human review lifecycle; external distribution is controlled separately. Release decisions, overrides, assignment, flaky quarantine and action proposals retain audit context. Review enforcement is an installation choice; its default observation mode must not be presented as enforced approval.

**Test management.** Authored test cases, plans and strategies are distinct from observed execution records. Knowledge retrieval and generated test content can support authoring, with feature gates, source provenance and review. Lifecycle version 2 is gated; callers should use returned allowed actions instead of inventing transitions.

**Communication and access.** In-app views, downloads, share links, notification subscriptions, Jira/GitHub/GitLab and MCP provide different access paths. A connector must be configured and allowed by policy. SSO/SCIM and project API keys are implemented; older “future enterprise” marketing labels do not describe the source snapshot.

## Scope, assumptions and expectations

TestLookup ingests evidence from an external test runner. Importing a file does not execute that test suite again. Investigation/Fixer automation has its own explicit policies and action records; it is not the normal test execution engine.

Correct comparisons assume stable test names/classes and meaningful project, environment, branch and CI identity. Missing history or evidence can produce neutral, unknown or degraded results. An empty or all-skipped finalized run is `STOPPED`, not a successful validation. Metrics may temporarily differ during live materialization; wait for finalization before making a release decision.

Availability depends on PostgreSQL, MongoDB, Redis, object storage and correctly subscribed workers. Local models are optional for core collection, but model-specific features need an available provider and installed weights. The repository supplies configurable budgets and tests; it does not establish a universal latency, availability or accuracy SLA. Offline deployments need pre-staged images, Python/JS dependencies and model weights.

Evidence: [router registration](../../backend/app/bootstrap.py), [UI routes](../../frontend/src/App.tsx), [roles/models](../../backend/app/models/postgres.py), [analysis router](../../backend/app/services/analysis_router.py), [run status](../../backend/app/services/run_status.py), [report policy](../../backend/app/services/report_distribution_policy.py).
