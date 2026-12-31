# Getting started for QA leads and release managers

This guide is for the person who tracks testing for a release and makes the Go / No-Go call. TestLookup is an open-source software test intelligence product: it collects test results from your pipelines and turns them into a release decision you can explain. In about an hour you will have a release in TestLookup with its test runs linked, a recorded Go or No-Go verdict with the evidence behind it, a way to share that verdict, and one command that blocks a pipeline when the verdict is No-Go.

![Two levels of Go or No-Go: a recommendation for each run (GO, CONDITIONAL_GO or NO_GO) that a QA lead can override with a reason, and a gate for each release (GO, NO_GO or NOT_EVALUATED) that has no override and that two gate policy settings can make stricter. Both can be read on the Release gate page, on the Releases page, with testlookup release gate and through the MCP tools.](../diagrams/release-go-no-go.webp)

TestLookup records two different verdicts. Keep them apart from the start:

| | Run recommendation | Release gate |
|---|---|---|
| Covers | One test run | Every run linked to one release |
| Values | `GO`, `CONDITIONAL_GO`, `NO_GO` | `GO`, `NO_GO`, `NOT_EVALUATED` |
| Rule | Gate policy, or built-in defaults | One fixed rule; two gate policy settings can make it stricter |
| When | Computed for each run | Recorded when someone presses **Evaluate gate** |
| Override | Yes, by a QA lead, with a reason | No. Evaluate again |
| Page | **Release gate** | **Releases** |

## Before you start

- **An instance with results in it.** If nobody has installed TestLookup yet, start with the [platform administrator guide](platform-administrator.md). If no results are arriving yet, see the [developer and SDET guide](developer-sdet.md). The examples below use the demo project "Mobile Banking App".
- **The right role.** The table shows who can do what. The role in force is the lower of your instance role and your role in the project (an instance administrator is not lowered).

| Action | Minimum role |
|---|---|
| Read Home, Inbox, the Release gate page, Trends and Reports | Any project member |
| Open the Releases page (read only) | `QA_ENGINEER` |
| Create a release, add phases, link runs, press **Evaluate gate**, override a run decision, approve quarantine proposals, generate a compliance pack | `QA_LEAD` |
| Create or publish a gate policy, unlink a run, delete a release | `ADMIN` |

- **If your role is Release Manager.** `RELEASE_MANAGER` is a job role, not a rank. For pages and buttons that ask for a rank it counts as `VIEWER`. The [release manager guide](release-manager.md) covers what the role alone can do. With only that role you can read Home, the Release gate page and the Inbox queue, and you can read a release verdict through the CLI or the API. You do not see the Releases page and you cannot press **Evaluate gate** or **Override decision**. Ask an administrator to give you the `QA_LEAD` rank and keep Release Manager as an extra role, or agree with a QA lead that they press the buttons.
- **No language model is needed.** Every verdict in this guide is computed from recorded results. A model, when one is configured, only writes explanation text.

## 1. Read today's state on Home and the Release gate page

1. Select your project in the top bar, then open **Home**.
2. Read the banner at the top. It shows a readiness word (for example **No-Go**, "release blocked by unresolved failures"), the pass rate, **New failures · 24h** and the sample size.
3. Scroll to **How this verdict is decided** at the bottom of the page and open it. The Home banner is a third reading: it covers the whole project over the selected window, and it is neither the run recommendation nor the release gate. With no published gate policy it uses its own built-in rule: Go at 95% or more with no open defects and at most 5 flaky tests, Conditional from 85% with at most 5 open defects, otherwise No-Go. It counts every open defect, whatever its severity.
4. Open **Release gate** in the sidebar. It opens on the latest run of the project and shows the **Recommendation** for that run, its pass rate, a **Risk Score** from 0 to 100 and the thresholds in use, for example "Go under risk 20 and at 90% or more · No-Go at risk 55 or under 63%".

![The Release gate page for one run: a No-Go recommendation, risk score 40, the top blocker, the Override decision button and the Why tab](images/qa-lead-release-manager-run-recommendation.png)

*The Release gate page for one run, after a deep investigation. It reads No-Go at risk 40 because the demo project has open Critical and High defects: the first of the two floors described below.*

What drives the run recommendation:

- The risk score is a weighted sum of seven dimensions: user impact, environment sensitivity, reproducibility, regression likelihood, historical recurrence, blast radius and diagnosis confidence.
- Pass rate below 63% (0.7 times the 90% minimum) or risk 55 or more gives `NO_GO`. Risk 20 or more, or pass rate below 90%, gives `CONDITIONAL_GO`. Otherwise `GO`.
- Two floors can only lower the result. An open Critical or High defect in the project gives `NO_GO`. A failed or broken test that is not quarantined, and that nobody has confirmed as flaky or infrastructure, gives at best `CONDITIONAL_GO`.
- "Evaluated with **system defaults**" means no gate policy is published. A new install has none. Only an administrator can create and publish one, under **Releases**, then **Gate policies**. QA leads can read that page.
- A banner that starts with **Quick-look decision** means the recommendation was computed on the spot from the run's totals and is not stored. **Run deep investigation** opens the run's Analysis tab, where a `QA_ENGINEER` or higher can start one (or call `POST /api/v1/deep-investigate/<run-id>` with the JSON body `{}`). Deep investigation is on by default; an administrator can turn it off in the AI settings. When it finishes, the Release gate page reads "release decision" and the result is stored.

## 2. Create a release

You need `QA_LEAD` for this step.

1. Open **Releases** and press **New release**.
2. Fill in **Release Name** (required), **Version**, **Status** (Planning, In Progress, Released or Cancelled), **Planned Release Date** and **Description**.
3. Press **Create Release**.

The release appears as a card with "Not evaluated yet". You become its owner. If the project's active release is still the automatic placeholder, or it has none, the new release also gets the **ACTIVE** badge, which matters in the next step.

To plan phases, open the release and press **Add Phase**. Give the phase a name and a type: Planning, Development, Code Freeze, QA Testing, UAT, Staging or Production. You can also use **Copy phases from…** to copy another release's phases, or **Draft from a PRD…** to build them from a document's headings. Both are offered only while the release has no phases yet. Nothing is saved from a draft until you confirm it.

## 3. Get test runs into the release

The release gate only reads runs that are linked to the release. A run arrives in a release in one of these ways, checked in this order:

1. **The upload names the release.** This is the most reliable way. With the CLI:

   ```bash
   testlookup upload file results.xml \
     --project <project-id> --build build-102 \
     --release "v1.0.1 Card Controls" --wait
   ```

   The SDK reporters read the same name from `TESTLOOKUP_RELEASE`. If no release has that name, TestLookup creates one.
2. **A GitHub milestone on the run's pull request** matches a synced release. This needs the GitHub integration, which does nothing while `AI_OFFLINE_MODE=true` (the default).
3. **An attribution rule** matches the run's branch, build number, tag or environment. QA leads manage rules under **Releases**, **⋯**, **Attribution rules**.
4. **A cut-off window** on a release contains the time the tests ran.
5. **The active release** takes every run that nothing above matched.

To add a run by hand, open the release, find **Linked Test Runs** and press **Link Run**. Linking by hand makes that release the run's primary release: the gate of the release it was in before stops reading it, but that release still lists the run and counts it in its tiles until an administrator unlinks it. Only an administrator can unlink a run.

The CLI is installed from your own instance or from a clone of the repository, not from a package registry. See the [CLI, SDK and MCP guide](../../../../user-guide/cli-sdk-mcp.md).

## 4. Follow testing progress for the release

Open the release from the **Releases** page. These views exist:

- **Counts for the release:** Runs, Tests, Passed, Failed and Pass Rate. These count every test execution in the linked runs.
- **Linked Test Runs:** one row for each run, with build, suite, date, passed, failed and pass rate.
- **Release Phases:** each phase has a status (Pending, In Progress, Completed, Skipped, Failed) and its own gate chip, for example "Gate: Not evaluated". **Record gate verdict** stores the phase verdict.
- **Against the baseline:** the difference in pass rate, tests in scope and evidence against the previous release.
- **The list page:** a health strip (up to four of **Pass rate**, **Open blockers**, **Ready to release**, **Blocked** and **Released · 30d**), a **List** and a **Calendar** view, and **Due this week**.
- **The release picker in the top bar:** filters Trends, Runs and most other pages to one release.

TestLookup does not hold a list of required suites or required builds for a release. Progress is what the linked runs show. If a suite must run before you decide, check for it in **Linked Test Runs**, or ask the CLI: `testlookup release evidence` takes a commit, an environment and the suites you expect, and reports whether the runs behind the stored verdict cover them.

## 5. Evaluate the gate and read the result

1. Open the release and press **Evaluate gate** in the **Release gate** panel. The same button is on each release card, and **Evaluate all in progress** on the list evaluates every release that is in progress.
2. Read the message that appears, for example "v1.0.1 Card Controls: No-Go — 2 blocking items".

![A release card on the Releases page showing No-Go, pass rate 83.3% over 12 tests, evidence 12 of 12 in scope, and two failed tests listed as blockers](images/qa-lead-release-manager-release-no-go.png)

*A release evaluated as No-Go. Each blocker names the test and its suite.*

The rule is fixed and the same for every release:

1. Fewer than 5 tests with a result (passed, failed or broken): **Not evaluated**.
2. Any test whose latest result is failed or broken, and is not quarantined: **No-Go**, with one line for each test.
3. More than 2,000 runs or 500,000 results, or a run that rejected results when it was uploaded: **Not evaluated**.
4. Otherwise **Go**.
5. Open defects are then added, and the worse answer wins. An open Critical or High defect that affects the release gives **No-Go**. An open defect with no severity gives **Not evaluated**. A defect affects a release when it names the release under its affected releases, or when it was found in that release and nobody has set the affected list.

How to read the evidence:

- **Pass rate** in the gate panel is over the latest result of each test. The **Pass Rate** tile above it counts every execution in every linked run. In the example below the gate reads 100.0% over 12 tests while the tile reads lower, because earlier runs had failures that later runs fixed.
- **Evidence** is the number of tests with a result. **In scope** is the number of distinct tests seen. **Runs** says how many runs this verdict read.
- A later skipped result does not clear an earlier failure. The test has to run and pass.
- A quarantined test still runs and is still recorded. Its failures are left out of the gate only for results that arrive while the quarantine is active.
- The verdict is a snapshot. A run that arrives afterwards does not change it. If **Runs** in the panel is lower than the number of linked runs, press **Re-evaluate**.

![The Release gate panel of a release after re-evaluation: Go, pass rate 100.0%, evidence 12 tests with results, 12 in scope, 4 runs in this verdict](images/qa-lead-release-manager-release-gate-go.png)

*The same release after one more run, with all 12 tests passing, and **Re-evaluate**: Go.*

## 6. Act on the result

**Change a No-Go for a release.** There is no override for the release gate. Get the failing tests fixed and rerun, or have a flaky test quarantined, or resolve the blocking defect. Then press **Re-evaluate**.

**Override a run recommendation.** This exists for single runs only, and only for a stored decision (after a deep investigation).

1. Open **Release gate** for the run and press **Override decision**.
2. Choose **Go**, **Conditional** or **No-Go**, type a reason, and press **Apply Override**.

The page then shows the new value, the line "Original recommendation", and your reason. The **History** tab lists who changed what and when. The computed recommendation is kept. A gate policy can forbid a change from No-Go to Go or require approvals from other people, and an administrator can require them for the whole instance (`RELEASE_OVERRIDE_REQUIRED_APPROVALS`, default 0). When approvals are required, your override is filed as a request and applies once the other QA leads approve it.

**Clear the approvals waiting for you.** Open **Inbox**, then **Approvals**. As a QA lead you see five sources:

| Source | What you decide |
|---|---|
| **Run reports** | **Accept** or **Reject** a generated run report |
| **Quarantine proposals** | Approve or reject putting a flaky test in quarantine |
| **Test cases** | **Claim review**, then approve or reject an authored test case |
| **Defects** | Approve a defect promoted from a group of failures |
| **Agent actions** | **Approve** or **Reject** an action an AI agent proposed |

![The Approvals tab of the Inbox with source filters for run reports, quarantine proposals, test cases, defects and agent actions, and a list of run reports awaiting review](images/qa-lead-release-manager-inbox-approvals.png)

*Inbox, Approvals, as a QA lead.*

Members below QA lead can see the run report queue but cannot accept or reject. Defects and Agent actions are shown to QA leads only.

## 7. Share the result and block a pipeline

**Summary report.** Open **Reports**. The Summary Report covers one project over a window. Use the **⋯** menu for **Export PDF** and **Export Excel**. Any project member can export.

**Share link.** On the **Release gate** page for a run, open **⋯** and choose **Share report**. Pick a layout (**Executive** or **Engineering**) and an expiry (1, 7, 14 or 30 days), then press **Create link**. The link opens that run's report read-only, without sign-in. If the run has not been analysed yet, the link starts working when its analysis finishes. It needs `QA_LEAD`, and it is the only share link in the product. There is no share link for a release, a dashboard or the Summary Report.

**Email.** Trends has **Email report…** under **⋯** (QA lead), and **Digests & views** in the Admin area can send a digest for each release with its recorded verdict. Both need an SMTP server. `SMTP_ENABLED` is off by default, and while `AI_OFFLINE_MODE=true` a mail relay outside your network is refused unless an administrator has allow-listed it.

**Block a pipeline.** Put this after the test upload, with an API key in `TESTLOOKUP_API_KEY` and your instance in `TESTLOOKUP_URL`:

```bash
testlookup release gate "v1.0.1 Card Controls" --project "Mobile Banking App"
```

```text
Release gate: NO_GO
  release   v1.0.1 Card Controls (<release-id>)
  decided   <time of the verdict>
  pass rate 83.33%  (evidence 12, runs 3)
  blockers  2
    - test_limit_blocks_over_limit_payment (SpendingLimitSuite) is FAILED
    - test_notice_expires_after_end_date (TravelNoticeSuite) is FAILED
```

| Exit code | Meaning |
|---|---|
| `0` | `GO` |
| `1` | `NO_GO` |
| `3` | No verdict: `NOT_EVALUATED`, or the release was never evaluated |
| `2` | Error, including an unknown release name |

The command reads the stored verdict. Add `--evaluate` to record a fresh one first (QA lead rights; an API key needs the `project:admin` scope), `--json` for the full body, and `--fail-open` to turn an error into exit 0 with a warning. The command's help text also mentions `CONDITIONAL_GO` and a `--fail-on` option. The release gate never returns that value, so you can ignore both. An AI assistant connected to the TestLookup MCP server can read the same stored verdict with the tools `get_release_gate` and `check_release_readiness`.

**Compliance pack.** On the release, press **Generate pack** to store a ZIP of the evidence behind the decision, with a SHA-256 manifest and a signature made with your deployment's own key. It records what was decided and on what evidence. It does not make a release compliant with any standard, and TestLookup holds no certification.

## What you have now

- A release with its runs linked by name at upload.
- A recorded Go, No-Go or Not evaluated verdict, with pass rate, evidence count and the list of blocking tests.
- A clear split between the recommendation for a run and the gate for a release.
- An Inbox queue for the approvals that only a lead can give.
- A PDF or Excel summary, a share link for a run report, and a pipeline step that fails on No-Go.

## Good to know

- **The two levels can disagree.** The run recommendation counts open Critical and High defects in the whole project. The release gate counts only open defects that affect that release. A run can read No-Go while its release reads Go, and the other way round.
- **The release gate uses little of the gate policy.** Thresholds, bands and weights in a policy change run recommendations and the Home banner only. Two settings of the project's gate policy can make it stricter: **PR test review (release only)** and **Test plan runs block the release**. A release never reads Conditional Go.
- **Go means nothing blocking was found in what was assessed.** It does not say every suite ran. Check the linked runs.
- **The gate does not lock the release status.** Setting a release to Released checks its phases, not its verdict. A release that reads No-Go or was never evaluated can still be marked Released, so make the gate part of your own process or of the pipeline step above.
- **No page lists past release verdicts.** The release shows the latest one. Earlier verdicts are stored and exported in the compliance pack.
- **Phase exit criteria are stored, not checked.** With the `release_phase_gate_enforcement` flag on (on for a new install, off on an upgraded install unless an administrator changed it), completing a phase whose gate is not Go, or skipping a phase, asks for a written reason. **Mark as Released** needs every phase completed or skipped.
- **Quarantine needs the `flaky_auto_quarantine` flag.** It is on for a new install. A quarantine starts only when an account with the QA Lead role approves it.
- **Compliance packs need the `release_compliance_pack` flag** (on for a new install). The signing key is stored encrypted in the same database, so the signature does not protect against someone who controls the database and the application secret.
- **Outbound integrations are off by default.** Jira, GitHub, GitLab and outbound webhooks do nothing while `AI_OFFLINE_MODE=true`. Email, Slack and Teams reach only a mail server or webhook on your own network, or a host an administrator has put on the offline allow-list. GitHub and GitLab receive results for each run, not the release verdict.

## Next steps

- [Release gates](../../../../user-guide/release-gates.md): gate policies, rules, overrides and approvals in full.
- [Flaky tests](../../../../user-guide/flaky-tests.md): detection, quarantine and `testlookup ci-verdict`.
- [Compliance packs](../../../../user-guide/compliance.md): contents, verification and limits.
- [Roles and permissions](../../../../user-guide/roles-and-permissions.md): ranks, job roles and project roles.
- [Dashboards](../../../../user-guide/dashboards.md) and [value metrics](../../../../user-guide/value-metrics.md): Home, Trends and the Value report.
- [Feature flags](../../../operations/feature-flags.md): defaults for new and upgraded installs.
- The in-app guide at `/docs/releases` and `/docs/inbox` on your instance.
- Other guides: [developer or SDET](developer-sdet.md), [QA engineer](qa-engineer.md), [platform administrator](platform-administrator.md), and the [guide index](./README.md).
