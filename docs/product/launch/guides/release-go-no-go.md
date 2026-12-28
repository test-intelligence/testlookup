# Track testing progress for a release and decide Go or No-Go

TestLookup is an open-source software test intelligence product. Its release workflow has five parts: a test run reaches a release, phases and their gates track the plan, the Releases page counts progress, the release gate records Go or No-Go, and a pipeline or an AI assistant reads the same verdict. If you have not created a release yet, start with [Getting started for QA leads and release managers](../getting-started/qa-lead-release-manager.md).

![In two parts. When a run arrives, the first match decides its release: the release the run names, a GitHub milestone, an attribution rule, a cut-off window, or the active release. A release then moves from Planning to In Progress to Released, with phase gates, the Evaluate gate action that records Go, No-Go or Not evaluated, and a signed compliance pack. Marking a release Released checks its phases, not the gate verdict.](../diagrams/release-tracking.webp)

*How a run is attributed to a release, and what happens to the release between Planning and Released.*

## What you need

| Task | Role | Works with a project API key |
|---|---|---|
| Read releases, gates, linked runs, attribution rules | Any project member | Yes, with the `project:read` scope |
| Create or edit a release, add phases, link a run, make a release active, evaluate the gate, write attribution rules, generate a compliance pack | QA lead | Yes, if the key's owner is a QA lead and the key has the `project:admin` scope |
| **Copy phases from…** and **Draft from a PRD…** | QA lead | Not with a project key |
| Override a run recommendation | QA lead | Yes, unless `GOVERNANCE_REQUIRES_INTERACTIVE_SESSION=true` (default `false`) |
| Unlink a run, remove a phase, delete a release, write or publish a gate policy | Administrator | Yes, if the key belongs to an administrator and has the `project:admin` scope. Publishing or deactivating a policy is refused for a key when `GOVERNANCE_REQUIRES_INTERACTIVE_SESSION=true` (default `false`) |

**Feature flags.** `release_phase_gate_enforcement` and `release_compliance_pack` are on for a new install. An upgraded install keeps its stored value, which is off unless an administrator changed it. See [Feature flags](../../../operations/feature-flags.md).

**Model.** None of these rules need an AI model. The release gate, the phase gates, attribution and the run risk score are all computed by fixed rules. A model only adds a written explanation to a run recommendation, and can draft phases from a requirements document.

**Outside services.** GitHub, GitLab or Jira are needed only for **Sync releases** and the GitHub milestone check. An SMTP server is needed only for email. GitHub, GitLab and Jira do nothing while `AI_OFFLINE_MODE=true`, which is the default. In that mode a mail relay outside your network is refused unless an administrator has allow-listed it.

## How it works

### The release

A release has a name (unique in the project, compared without regard to case), an optional version, a description, an owner, a planned date and a status. The statuses are **Planning**, **In Progress**, **Released** and **Cancelled**. The API also accepts `archived`, which the page shows as Cancelled. It does not check the word, so a typo is stored as it is. A signed-in person who creates a release becomes its owner. A release created with an API key has no owner. The release time is stored when the status becomes Released.

The API holds more fields than the form shows: `release_type` (`major`, `minor`, `patch`, `hotfix` or `rc`), `target_environment`, `cutoff_start_at` and `cutoff_end_at`, and `baseline_release_id`. Set them with `POST` or `PUT /api/v1/releases`.

**Active release.** Each project has at most one active release, marked **ACTIVE**. It is where a run lands when nothing else matches. A new project gets a placeholder named `Unreleased`, so there is somewhere for new runs to go. A release you create becomes active only if the project has no active release, or the active one was created automatically: the placeholder, even after you rename it, or a release created from a run's release name. To keep working in a renamed placeholder, do not create another release until you are ready to move on, or make the one you want active again. Making a Planning release active moves it to In Progress. When the active release is marked Released, Cancelled or `archived`, or is deleted, the oldest Planning release that a person created or that came from a sync becomes active. If there is none, a new placeholder is created.

**Baseline.** Each release is compared with a baseline: the one you set through the API, or else the release with the next lower version in the project. The **Against the baseline** block shows three deltas: pass rate in percentage points, tests in scope, and evidence. They are computed from the current runs of both releases each time you open the page. The block says why when it cannot compare, for example when either release has fewer than 5 tests with a result.

### Phases

A phase has a name (unique in the release), a type, planned start and end dates, and a status. The types are Planning, Development, Code Freeze, QA Testing, UAT, Staging and Production. The statuses are Pending, In Progress, Completed, Skipped and Failed. The actual start is stored when a phase goes to In Progress and the actual end when it goes to Completed.

Each phase shows a **phase gate** chip: **Gate: Go**, **Gate: No-Go** or **Gate: Not evaluated**. It uses the same test rule as the release gate, applied only to runs linked to that phase, and it needs 5 tests with a result. Open defects do not count toward a phase gate. A run joins a phase when you pick the phase in **Link Run**, or automatically when the time the tests ran falls inside the phase's planned dates.

A phase can store exit criteria through the API. They are kept as notes. The phase gate does not check them, and there are no entry criteria.

With `release_phase_gate_enforcement` on:

- Setting a phase to **Completed** while its gate is not Go opens a form under the phase row that asks for a reason of at least 3 characters.
- Setting a phase to **Skipped** always asks for a reason, also of at least 3 characters.
- Starting a phase is never checked.

Both reasons are written to the audit log and shown in **Recent activity**.

### How a run is attributed

When a run arrives, TestLookup links it to the first of these that applies:

1. **The release the run names.** `--release` on the CLI, `TESTLOOKUP_RELEASE` in a reporter, or **Release** on the upload form. A name that does not exist yet creates a release in Planning.
2. **A GitHub milestone** on the run's pull request, when it matches a synced release. This needs a GitHub integration and is skipped while offline mode is on.
3. **An attribution rule.** The first enabled rule that matches, lowest priority number first.
4. **A cut-off window.** A release whose `cutoff_start_at` to `cutoff_end_at` window holds the time the tests ran. Both dates must be set. The narrowest window wins, then the lower version. The release's status is not checked, so a Released or Cancelled release whose window holds that time still takes the run. The step is skipped for a run with no execution time.
5. **The active release** at the time the tests ran.

Each link records which step made it. A run can be linked to more than one release, but exactly one link is its primary release. The release gate, the phase gates and the baseline read primary runs only.

### Two verdicts, two rule sets

**The run recommendation** is computed for one run. Its risk score is a weighted sum of seven dimensions:

| Dimension | Weight |
|---|---|
| User impact | 0.25 |
| Regression likelihood | 0.20 |
| Reproducibility | 0.15 |
| Blast radius | 0.15 |
| Environment sensitivity | 0.10 |
| Historical recurrence | 0.10 |
| Diagnosis confidence | 0.05 |

These weights and the 90% pass-rate bar are defaults. An administrator can change them with the `RISK_WEIGHT_*` and `RELEASE_PASS_RATE_THRESHOLD` settings.

The built-in rule, in order: pass rate under 63% (0.7 × 90) is No-Go. Risk 55 or more is No-Go. Risk 20 or more is Conditional. Pass rate under 90% is Conditional. Otherwise Go. Two floors then apply. An open Critical or High defect anywhere in the project makes it No-Go. A failed test that is not quarantined and not classed as flaky or infrastructure makes it Conditional at best.

A **gate policy** replaces these numbers for a project. Only an administrator can write one. A policy is a draft until it is published. A project uses its own published policy, or else the instance-wide default policy if one is published. A policy can change the thresholds and the dimension weights, set budgets for kinds of failure, and add rules for repeated flaky failures, open defect counts, performance regressions and a ceiling on one risk dimension. It can also require approvals for overrides. The policy editor has a simulator that runs a draft against one run that you choose and that has a stored decision. With no policy at all, the Release gate page says "Evaluated with system defaults".

**The release gate** is computed for all primary runs of a release, and only when someone evaluates it. It takes the latest result of each test. It does not use the thresholds, weights or bands of the gate policy. Two settings of the project's gate policy can make it stricter: **PR test review (release only)** and **Test plan runs block the release**. The rule, in order, before those two:

1. Fewer than 5 tests with a result: **Not evaluated**.
2. Any test whose latest result is failed or broken and is not marked quarantined: **No-Go**, with one blocking reason for each test.
3. More than 2,000 runs or 500,000 results, or a run that rejected results at ingest: **Not evaluated**.
4. Otherwise **Go**.
5. Defects are then applied and the worse result wins. An open Critical or High defect that affects the release gives No-Go. An open defect with no severity gives Not evaluated.

A defect affects a release when its affected-releases list names the release. If that list is empty, it affects the release it was found in. A defect that is Open or In progress counts as open.

**Why they disagree.** A run can be No-Go because of defects elsewhere in the project while the release is Go, because none of those defects affect it. A release can be No-Go from one test that failed last week and has not run since, while today's run is Go. Read the run recommendation as "how risky is this build" and the release gate as "is every test in scope passing now".

## 1. Send runs to the right release

Name the release when you upload. This is the most reliable step, because it is checked first.

```bash
testlookup upload file results.xml \
  --project <project-id> --build rg-2.4.0-b101 \
  --release "rg-2.4.0 Payee Management" --environment ci
```

For runs that cannot name a release, add a rule:

1. Open **Releases**, then **More actions**, then **Attribution rules**. The page is at `/releases/attribution-rules`.
2. Press **New rule**. Give it a **Name**, choose the **Field** (Branch, Build number, Environment or Tag), type a **Pattern** and type the **Release**. The box suggests existing releases. A name that does not exist is accepted, and the release is created when a run first matches.
3. Branch, build number and tag patterns accept `*` and `?`. Environment must match the whole value. No field is case-sensitive.
4. Set **Priority** from 0 to 10000. The default is 100 and lower runs first.
5. Press **Preview** to see which of the project's most recent runs the rule matches, up to 200, and where each would land. Then press **Save**.

![The Attribution rules page with a rule being edited. The rule maps branch pattern release/rg-2.4* to release rg-2.4.0 Payee Management at priority 10. The preview says it matches 1 of the last 81 runs and lists build rg-2.4.0-b102.](images/release-go-no-go-attribution-rules.png)

*A branch rule and its preview. The text above the form is the five-step order.*

A rule applies to runs that arrive after you save it. It never moves a run that is already linked.

To move one run by hand, open the run and press the pencil next to its release name (**Change release**), type the release name and save. Or open the release and press **Link Run**. Both need a QA lead. The new link becomes the run's primary link. The old link is kept as a non-primary link. From then on:

- The old release's gate, phase gates, baseline and `stale` check stop reading the run, because they read primary links only.
- The old release's **Linked Test Runs** list and its five tiles still count the run, because they read every link. An administrator removes the old link with the bin icon in that list.
- **Change release** with a name that does not exist creates a release in Planning.
- **Link Run** does nothing when the run already has a non-primary link to that release. Use **Change release** to make that release the primary one.
- When an administrator unlinks a run's primary link, another link of that run becomes primary.

## 2. Plan phases

Open the release. Under **Release Phases** you have three ways to add phases.

- **Add Phase** adds one phase with a name, type and dates.
- **Copy phases from…** copies the phases of another release in the project. Choose the release under **From release**, and a date under **First phase starts** when the source phases have planned dates. Names, types and descriptions are copied, every status is reset to Pending, and the dates are shifted to keep the same spacing.
- **Draft from a PRD…** reads requirements text that you paste or upload (`.md`, `.txt` or `.docx`, up to 200 KB) and proposes up to 30 phases. You edit the rows, then press **Create N phases**. The text itself is not stored.

**Copy phases from…** and **Draft from a PRD…** are offered only while the release has no phases and is in Planning or In Progress.

The PRD draft always works without a model. A heading parser turns each heading into a phase, picks the type from keywords, and reads durations such as "(5 days)" or "2 weeks". Headings such as Overview, Goals and Scope are ignored. With no model, the draft carries the badge "Drafted by rules" and the reason. A model is asked only when the analysis mode allows it and offline mode is off.

![The Release Phases list with five phases. Development is completed, Code freeze is skipped, Regression testing is in progress with a green Gate: Go chip, UAT and Production launch are pending with Gate: Not evaluated. Below it, Linked Test Runs lists four builds with passed, failed and pass rate columns.](images/release-go-no-go-phases.png)

*Phases with their gate chips, and the runs linked to the release. UAT reads Not evaluated because its one run holds 4 tests, under the floor of 5.*

Change a phase with the status list on its row. **Record gate verdict** stores the phase gate's current reading. To give runs a phase automatically, set planned dates that cover the days the tests run. This applies to runs that arrive afterwards. A run that is already linked keeps the phase it has, and **Change release** never sets a phase.

## 3. Follow progress

The **Releases** list shows one card for each release. Use the status filters, the search box, and the **List** and **Calendar** views. **More actions** exports the schedule as `.ics` or `.csv`.

Open a release for the detail.

![A release card and its detail. The card shows rg-2.4.0 Payee Management, In Progress and Active, verdict Go, pass rate 100.0% over 16 tests, evidence 16 of 16 in scope, 4 runs. Below are the tiles Runs 4, Tests 40, Passed 37, Failed 3, Pass rate 93.8%, then the Release gate panel and the Against the baseline block.](images/release-go-no-go-release-detail.png)

*One release, two sets of figures. The card and the Release gate panel count each test once. The five tiles add up every linked run.*

The two sets of figures answer different questions, and they often differ. The table in [Reading the numbers](#reading-the-numbers) defines each one.

To see which defects hold a release back, read the blocking list in the **Release gate** panel after you evaluate. To make a defect count against a release, set its affected release when you file it.

## 4. Evaluate the gate and keep it current

Press **Evaluate gate** on the release, or **Re-evaluate** if it has a verdict. **Evaluate all in progress** on the list does every In Progress release.

The verdict is a stored snapshot. It records the verdict, the tests in scope, the evidence count, the runs it read and the blocking reasons. A run that arrives later does not change it.

The API reports whether the snapshot is out of date. `GET /api/v1/releases/{id}/gate` returns `stale` (`true`, `false`, or `null` when it cannot tell), `runs_added_since` and `runs_removed_since`. `testlookup release gate --json`, without `--evaluate`, prints the same fields. They compare primary runs only. The web page does not show a stale marker. Comparing **RUNS … in this verdict** with **Linked Test Runs (N)** is only a hint, because the list also holds runs whose primary release is another one. Use `stale` from the API or the CLI, or re-evaluate before you decide. A result that changes inside a run that was already counted is not detected.

Every evaluation is kept. A notification is sent when a release moves into No-Go.

## 5. Override a run recommendation

Only a run recommendation can be overridden. There is no override for the release gate. To change a release verdict, fix the failing tests, or quarantine them and send a new run, close or re-scope the defects, and re-evaluate. A result is marked quarantined when it is ingested, so a failure already stored keeps blocking until the test runs again.

1. Open **Release gate** in the sidebar and choose the run. A run that shows a quick-look decision needs **Run deep investigation** first, because an override needs a stored decision.
2. Press **Override decision**, choose **Go**, **Conditional** or **No-Go**, type a reason and press **Apply Override**.

![The Release gate page for build rg-2.4.0-b102. The recommendation reads Conditional with risk score 35. Below it: Original recommendation NO_GO (score 35) and the override reason. The History tab lists one override, No-Go to Conditional, by QA Lead.](images/release-go-no-go-run-override.png)

*An overridden run. The original recommendation stays on the page, and the History tab keeps every override with its author and reason.*

**Approvals.** By default an override applies at once. Set `RELEASE_OVERRIDE_REQUIRED_APPROVALS` from 1 to 5 (default 0) to require that many other QA leads to approve first. You cannot approve your own request. A published gate policy can set its own number, which wins. With approvals required, your override becomes a request that expires after `RELEASE_OVERRIDE_REQUEST_TTL_HOURS` (default 72). Approvers must be signed in. One rejection closes the request, and you can withdraw your own.

**Share it.** The **⋯** menu on the Release gate page has **Export PDF** and **Share report**. Share report creates a read-only link to this run's report with an **Executive** or **Engineering** layout and an expiry that you choose. The default is 7 days.

## 6. Mark the release Released and keep the evidence

When every phase is Completed or Skipped, the release page offers **Mark as Released**. A release with no phases has no such banner. Use **Edit** and set **Status** to **Released**.

Marking a release Released checks the phases only. If a phase is Pending, In Progress or Failed, the change is refused and names the phases. It does not check the release gate. A release that reads No-Go or was never evaluated can be marked Released, so make the gate part of your own procedure or of your pipeline (see [Automate it](#automate-it)).

**Compliance pack.** In the **Compliance Pack** section, type an optional note and press **Generate pack**. The release needs at least one linked run, and either an evaluated release gate or a run with a stored run decision. So an install with no model can generate a pack from the release gate alone. The pack is built around the most recent run that has a run decision. If no run has one, it uses the most recent linked run and `decision.json` says the run decision is not available. The ZIP holds:

- `README.md`, `manifest.json` (a SHA-256 for each file) and `signature.json` (Ed25519, made with your deployment's own key).
- `release.json`, `release_gate_decision.json`, `run.json`, `decision.json`, `decision_trail.json` and `policy_snapshot.json`.
- `clusters.json`, `defects.json`, `audit_events.json`, `ai_history.json` and `agent_activity.json`.

Each pack row has **Verify**, **ZIP** and **Hold**, and **Public key** when the pack is signed. Administrators also get **Retire** and **Delete**. A pack is kept for seven years by default. It records what was decided and on what evidence. It does not make a release compliant with any standard. See [Compliance](../../../../user-guide/compliance.md).

**After release.** Under **Production outcome**, **Mark incident** or **Record rollback** stores what happened in production, with a reason of at least 3 characters.

## Reading the numbers

| Figure | Where | What it counts | Window |
|---|---|---|---|
| N active · N in progress · N blocked | Releases, under the title | Releases in Planning or In Progress; releases In Progress; releases whose last verdict lists a blocking reason, or that have a Failed phase | Now |
| Pass rate, Open blockers, Ready to release, Blocked, Released · 30d | Releases, health strip (up to four are shown) | Pass rate of the release named in the strip; blocking reasons; In Progress releases with a Go verdict; with a No-Go verdict; releases marked Released | Last stored verdicts; 30 days for Released |
| Release health · this week | Releases, foot of the list | The same counts, plus Go verdicts among evaluated releases and released releases that have a pack | 12 weeks for the two ratios |
| PASS RATE … over N tests | Release card and gate panel | Passed tests ÷ tests with a result, each test counted once by its latest result | Primary runs in the last verdict |
| EVIDENCE … of N in scope | Release card and gate panel | Tests with a result, of all distinct tests seen | Primary runs in the last verdict |
| RUNS … in the last verdict (card), in this verdict (panel) | Release card and gate panel | Runs the stored verdict read | At evaluation time |
| Passed · Failed · Broken · Skipped · Unknown | Gate panel | Distinct tests by latest result | Primary runs in the last verdict |
| RUNS, TESTS, PASSED, FAILED | Release detail tiles | Linked runs, and their test results added up. A test that ran in three runs counts three times. FAILED includes broken | All linked runs, live |
| PASS RATE (tile) | Release detail tiles | The average of the pass rates of the linked runs | All linked runs, live |
| Against the baseline | Gate panel | Pass rate, tests in scope and evidence, minus the baseline's | Current runs of both releases |
| Gate: Go / No-Go / Not evaluated | Phase row | The release test rule on that phase's runs | Live |
| DATE | Linked Test Runs | The day the run was uploaded, not the day the tests ran | n/a |
| Risk Score | Release gate page | Weighted sum of the seven dimensions, 0 to 100 | One run |

## Automate it

**CLI.** `testlookup release gate` turns the stored verdict into an exit code.

```bash
export TESTLOOKUP_URL=https://testlookup.example.com
export TESTLOOKUP_API_KEY=qai_your_api_key_here
testlookup release gate "rg-2.4.0 Payee Management" --project "Mobile Banking App"
```

```text
Release gate: GO
  release   rg-2.4.0 Payee Management (173ddd5f-848e-4ab9-8d05-5a2019f2225e)
  decided   2026-12-24T06:52:03.262237+00:00
  pass rate 100.0%  (evidence 16, runs 4)
  blockers  0
```

With `--evaluate` there is no `decided` line and a `recorded  yes` line is added. Each blocker is printed on its own line under `blockers`, up to 20.

| Flag | Effect |
|---|---|
| `<release>` | Release id, name or version |
| `--project`, `-p` | Project id or name. Narrows a name |
| `--evaluate` | Record a new verdict first. Needs QA lead rights, so an API key needs the `project:admin` scope |
| `--fail-on NO_GO\|CONDITIONAL_GO` | Which verdicts fail the step. A release is never Conditional, so the default is enough |
| `--fail-open` | Exit 0 with a warning when the command fails with an error: the server cannot be reached, the key is refused, or the release is not found. A release with no verdict still exits 3. With `--evaluate`, a key without `project:admin` is refused, so the step passes |
| `--json` | Print the gate as JSON. Without `--evaluate` it includes `stale` and `runs_added_since` |
| `--profile` | Use a saved connection profile |

Exit codes: `0` Go, `1` No-Go, `3` no verdict (never evaluated, or Not evaluated), `2` for an unknown release, a bad flag, a refused key or a server error.

`testlookup release evidence` answers a narrower question: does the stored verdict cover this commit, this environment and these suites?

```bash
testlookup release evidence "rg-2.4.0 Payee Management" --project "Mobile Banking App" \
  --commit <commit-sha> --environment ci \
  --suite PayeeCreateSuite --suite PayeeRefundSuite --max-age-hours 24
```

All five options are required, and `--suite` repeats. `--commit` must be the full hash, 40 or 64 hexadecimal characters. `--environment` is compared exactly, case included. It prints JSON and exits 0 whenever the read succeeds, so parse `status`: `never_evaluated`, `insufficient`, `review_required` or `observed_match`. `issues` lists what did not match, such as `commit_mismatch`, `stale_run`, `mixed_scope`, `runs_added_after_decision` or `required_suites_unproven`. Each suite is `observed`, `missing`, `unknown`, `skipped_or_quarantined` or `unmeasured`.

`testlookup release list --project <name> [--status in_progress] [--format table|json|yaml]` lists releases with their gate. `testlookup compliance-pack generate|list|download|verify` works with packs. `verify` checks a downloaded ZIP offline, and checks the signature when you pass `--public-key`.

**API.** All paths are under `/api/v1`.

| Call | Purpose |
|---|---|
| `GET /releases?project_id=`, `GET /releases/{id}` | List, and detail with phases, linked runs and tiles |
| `POST /releases`, `PUT /releases/{id}`, `POST /releases/{id}/activate` | Create, edit, make active |
| `GET /releases/{id}/gate`, `POST /releases/{id}/gate/evaluate` | Read the stored verdict; record a new one |
| `GET /releases/{id}/gate/baseline`, `GET /releases/{id}/gate/evidence` | Baseline deltas; evidence check |
| `POST /releases/{id}/phases`, `PUT /releases/{id}/phases/{phase_id}`, `GET /releases/{id}/phases/gate` | Phases and their gates. Send `gate_override_reason` or `skip_reason` when enforcement asks. With `GOVERNANCE_REQUIRES_INTERACTIVE_SESSION=true` an API key cannot send `gate_override_reason` |
| `POST /releases/{id}/test-runs`, `DELETE /releases/{id}/test-runs/{run_id}` | Link (QA lead), unlink (administrator) |
| `POST /runs/{run_id}/release` | Change a run's primary release by name |
| `GET`, `POST /projects/{project_id}/attribution-rules` | Attribution rules |
| `GET /release-readiness/{run_id}`, `POST /release-readiness/{run_id}/override` | Run recommendation; override it |
| `POST /releases/{id}/compliance-pack` | Generate a pack |
| `POST /releases/sync` | Import releases from GitHub or GitLab milestones, or Jira fix versions |

`GET /releases/{id}/gate` answers 404 with "This release has not been evaluated yet" until the first evaluation. That is different from a stored Not evaluated verdict.

**MCP tools.** `get_release_gate` reads the stored verdict of one release. With `evaluate=True` it records a new one after you approve the action in the browser. `check_release_readiness` reads the stored gate of each In Progress release in a project, with an optional `max_age_hours`. `list_release_gate_policies`, `get_decision_trail`, `list_compliance_packs`, `generate_compliance_pack` and `verify_compliance_pack` cover the rest. `generate_compliance_pack` also needs your approval in the browser. See [CLI, SDK and MCP](../../../../user-guide/cli-sdk-mcp.md).

**Email.** In **Digests & views** (`/settings/digests`), a QA lead can subscribe to a **Per Release** digest: choose the release and the **Email**, Slack or Teams channel. It is sent when a run linked to that release finishes analysis, and it carries the release's stored verdict. Email needs `SMTP_ENABLED=true` (default `false`) with your SMTP settings. While `AI_OFFLINE_MODE=true`, a mail relay outside your network is refused unless an administrator has allow-listed it (`OFFLINE_NOTIFICATION_ALLOWED_HOSTS`).

## Good to know

- A release reads Go, No-Go or Not evaluated. There is no in-between verdict for a release, and no override.
- The release gate does not use the thresholds, weights or bands of the gate policy; those change run recommendations only. Two settings of the project's gate policy can make it stricter: **PR test review (release only)** and **Test plan runs block the release**.
- The gate does not block the Released status. Only phases that are not Completed or Skipped do.
- TestLookup does not hold a list of required suites for a release. `testlookup release evidence` is the way to ask whether named suites were seen.
- The evidence floor is 5 tests with a result, for a release and for each phase. The numbers are fixed in code.
- A later skipped result does not clear an earlier failure of the same test. A result ingested while its test is quarantined does not block.
- The cut-off window, release type, target environment and baseline have no field on the release form. Set them through the API.
- A release that came from **Sync releases** cannot be renamed in TestLookup.
- Sync is manual. Nothing is imported on a schedule.
- Phase exit criteria are stored but not evaluated.
- A release with a recorded gate verdict or production outcome cannot be deleted. Set its status to `archived` through the API instead.

## Related

- [Getting started for QA leads and release managers](../getting-started/qa-lead-release-manager.md)
- [Release gates](../../../../user-guide/release-gates.md) and [Compliance](../../../../user-guide/compliance.md) in the user guide
- [Defects](../../../../user-guide/defects.md), for severity and affected releases
- [Feature flags](../../../operations/feature-flags.md) and [Configuration](../../../operations/configuration.md)
- [Find and manage flaky tests](flaky-tests.md), for quarantine
- [Reports and sharing](reports-and-sharing.md) and [Quality metrics](quality-metrics.md)
- The in-app guide at `/docs/releases` on your instance
