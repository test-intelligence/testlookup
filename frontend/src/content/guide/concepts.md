# Concepts and terminology

The vocabulary the product uses, defined once. The [glossary](#glossary) is one alphabetical list; a name the product also uses for the same thing is given as **also called**, and has its own entry that points to the main one.

## The core chain

```mermaid
flowchart LR
  P[Project] --> R[Test run]
  R --> TC[Test case execution]
  TC --> FP[Test fingerprint]
  FP --> H[History across runs]
  TC --> F[Failure]
  F --> CL[Cluster]
  CL --> D[Defect]
  R --> REL[Release]
```

**In words:** a project contains test runs. A run contains test case executions. Each execution maps to a fingerprint, which is what gives a test history across runs. A failed execution is a failure; similar failures group into a cluster; a cluster can be promoted to a defect. Runs can be associated with a release.

## Glossary

### A

**Agent**: one stage of the [analysis pipeline](#a). Some are pure arithmetic; some call a model. Each records what it did. A registered **AI agent identity** is a different thing: an outside program with its own role and keys; see [Roles and permissions](/docs/roles#ai-agents).

**AI analysis**: what the [analysis pipeline](#a) stored for one run: its recommendation, risk score, failure categories and clusters, and for each analysed test result a **per-test analysis** (category, root cause, confidence). Each one is kept as a version; see [AI agents and the pipeline](/docs/ai-agents). The phrase is used for this stored result only. The work that produces it is the **analysis pipeline**; the setting that chooses the engine is the **analysis mode**; a deeper look at one failure is an **investigation**; scoring an authored test case is an **AI review**.

**Analysis pipeline**: the sequence of stages run after a run finishes. See [AI agents and the pipeline](/docs/ai-agents).

**API key**: the credential a client sends in the `X-API-Key` header. There are two kinds, a **personal key** and a **project key** (also called a **streaming key**). Both are defined, with the client each one is for, in [API keys](/docs/administration#api-keys).

**Attribution**: linking a run to a release. A run that names a release goes there; otherwise TestLookup works down the **attribution ladder** (a GitHub milestone, the project's **attribution rules**, a release's cut-off window, the active release). A rule decides where a new run lands; it never moves a run that is already linked. See [Getting runs into a release](/docs/releases#getting-runs-into-a-release).

**Authored test case** (also called **test case**, **managed test case**): a test case your team writes, reviews and plans on **Test cases**, automated or manual. An [observed test](#o) can be promoted into one. See [Test management](/docs/test-management#test-cases).

### B

**Build and branch**: your CI's identifiers, carried through as metadata. Branch matters because baselines are branch-aware.

### C

**Cadence**: see [Expected run](#e).

**Canonical test**: see [Observed test](#o).

**Classification**: the category assigned to a failure.

**Cluster**: a group of failures that look alike by error text. Lets one investigation cover many failing tests. When clustering is unavailable, each test becomes its own cluster.

**Compliance pack**: a downloadable ZIP of the evidence behind a release decision, generated on the release's page by a QA lead. Each new pack is signed with the deployment's key, and **Verify** checks every file against the pack's manifest and the signature. See [Releases and gates](/docs/releases).

**Confidence**: how much evidence sits behind a result. Deliberately *not* folded into scores: a test seen 4 times and one seen 400 can produce the same number, and collapsing that is how a thin-history guess starts looking like a measurement.

### D

**Defect**: a tracked problem promoted from a cluster, with severity and evidence. May be linked to an external ticket when an issue tracker is configured.

**Digest**: a scheduled summary sent to email, Slack or Teams: daily, weekly, per run, per release or per suite. A daily or weekly digest can be narrowed with a [saved view](#s). Set up under **Admin → Integrations → Digests & views**; see [Settings and administration](/docs/administration#notifications-and-webhooks).

### E

**Electronic signature**: see [Signature](#s).

**Evidence**: the specific records a conclusion was drawn from. Every agent result carries references to its evidence, so a claim can be checked rather than believed.

**Expected run** (also called **expected cadence**, **cadence**): a statement of when TestLookup should see a run: any run of the project or runs of one suite, on given days, by a time, with a grace period. A window that ends without a run is recorded as missed in the activity feed and can notify people. It only observes: nothing starts, stops or pauses your CI. See [Expected runs](/docs/administration#expected-runs).

### F

**Failure**: a failed or broken execution. The unit of investigation.

**Fingerprint**: see [Test fingerprint](#t).

**Flakiness score**: a number from 0 to 1 for one test: the weighted mean of four signals (pass/fail flips, in-run retries, disagreement between environments, variation in duration). It is computed every night, and a test needs at least 5 observations in the last 30 days to get one. Its confidence band is reported separately. See [Flaky tests](/docs/flaky#the-score-is-four-signals-weighted).

**Flaky test**: a test whose result changes without the code under test changing. Scored, not asserted; see [Flaky tests](/docs/flaky).

### G

**Gate policy**: see [Policy](#p).

### H

**Human feedback** (also called **correction**): your judgement recorded against a result. Stored **alongside** the original, never silently replacing it.

### L

**Legal hold** (also called **retention hold**): a hold an administrator places on a project, a release, a run or a compliance pack. While it is live, nothing it covers is purged or deleted. See [Legal holds](/docs/administration#retention-and-purge).

### O

**Observed test** (also called **canonical test**): a test your runs have reported, kept once per project under its [fingerprint](#t) whatever the number of runs. You do not create these; ingestion does. They are listed on **Suites**. See [Test management](/docs/test-management#suites).

**Offline mode**: the deployment setting `AI_OFFLINE_MODE`, on in a default installation, that acts as a hard ceiling on outbound calls. With it on, the app only reaches a model on your own network, and Jira, Slack, Teams, email to outside relays, webhooks, GitHub and GitLab are blocked, whatever the settings pages say. See [Security and privacy](/docs/security).

### P

**Parallelism**: test time (summed) divided by the wall clock: 1.0× means the tests ran one after another, 4.0× means about four at a time. Shown only when both figures are known.

**Policy** (also called **gate policy**): the versioned set of thresholds, pass-rate bands, rules and hard caps the release gate applies. Each project uses one active policy, or the system default, and a past verdict keeps the policy version it was decided with. See [Gate policies](/docs/releases#gate-policies). The **Policies** tab under **Admin → AI → AI agents** is a different thing: it governs the built-in agents.

**Project**: the isolation boundary. Runs, tests, failures, defects and search results belong to exactly one project. Users see only projects they are a member of. Deleting a project is a *soft delete*: rows remain but it disappears from listings.

### Q

**Quarantine**: a recommendation and a record that a test should be isolated. **TestLookup does not modify your suite**; acting on it is a change you make. **End quarantine** takes the test out again, so its results count.

### R

**Recommendation**: see [Verdict](#v).

**Release**: a named grouping of runs used for readiness assessment, with phases. See [Releases and gates](/docs/releases#releases).

**Release gate**: the verdict for a release (or one of its phases), worked out from its linked runs' results and the release's open defects: GO, NO_GO or NOT_EVALUATED (too few tests carried results to decide), **as a recommendation**. A release gate has no CONDITIONAL_GO; a single run's recommendation can be GO, CONDITIONAL_GO or NO_GO. See [Releases and gates](/docs/releases#evaluating-the-release-gate).

**Report**: a generated artefact: run summary, decision report, export. See [Reports and outputs](/docs/reports).

**Review gate**: the administrator's setting that decides when AI reports nobody has accepted stop leaving TestLookup (PDF exports, shared links, summary emails and digests, webhooks, labels in pull request comments). It is **Audit only** until an enforcement date is set, then **Enforced**. See [Review gate](/docs/administration#review-gate).

**Risk score**: a number out of 100 for one run, built from seven dimensions of the run's own evidence and mapped to the run's recommendation; a higher score means more risk. It is arithmetic, not generated text. See [The seven risk dimensions](/docs/releases#the-seven-risk-dimensions).

### S

**Saved view**: a named set of report filters (releases, suites and a time window) saved on Trends, Failures, Coverage or another report, for yourself or shared with the project. A daily or weekly [digest](#d) can use one. See [Explorer and saved views](/docs/charts#explorer-and-saved-views).

**Search index**: the store backing search. Semantic search requires a vector store; without it, search falls back to keyword matching.

**Signature**: two different things.

- An **error signature** (also called **failure signature**) is the normalised first line of an error. Failures, and failed builds on **Runs**, that share it failed the same way. See [Runs](/docs/runs).
- An **electronic signature** is a person signing a test management decision with their password or authenticator code and saying what it means: Reviewed, Approved or Verified. A project turns it on; it is off by default. See [Test management](/docs/test-management).

**Status**: normalised outcome. *Passed*, *failed*, *broken* (an error rather than an assertion failure), *skipped*, *unknown*. Failed and broken are kept distinct because they mean different things in triage.

**Streaming key**: see [API key](#a).

**Suite**: the grouping a test belongs to. Taken from the report where present, inferred otherwise; tests without one land in the project's default suite. The **Suites** page and a suite's own page are described in [Test management](/docs/test-management#suites).

### T

**Test case execution**: one test's outcome inside one run: status, duration, error message, stack trace.

**Test fingerprint** (also called **fingerprint**): a stable identity for a test derived from its name and location. This is what lets TestLookup follow a test across runs and branches. **Rename a test and its history follows the old fingerprint.**

**Test run** (also called **run**): one execution of a suite, identified by project + build number. Carries totals, pass rate, branch, timing.

**Test time (summed)**: every test's duration in a run added up. Tests that ran in parallel are each counted in full, so it is usually longer than the wall clock. It is the "duration" older pages and exports show for a run.

### V

**Verdict**: a Go or No-Go answer TestLookup works out, always **as a recommendation**. Three things carry one:

- A **release gate**: Go, No-Go or Not evaluated. It is a snapshot, recorded when a QA lead evaluates the release, and it does not change when new runs arrive. See [Release gate](#r).
- A **run's decision report** (also called the run's **recommendation**): Go, Conditional Go, No-Go or Pending, with its [risk score](#r).
- **`ci-verdict`**, the CLI command that turns one run's result into an exit code for a pipeline, leaving quarantined failures out.

### W

**Wall clock**: how long a run (or one suite in it) took on the clock: from its first test's start to its last test's finish, or the run span the report states. **Not reported** when the report carried no timestamps; it is never filled in with the summed time.

## Relationships worth remembering

- **A fingerprint outlives a run.** History, flakiness and regression detection all hang off it.
- **A cluster is a convenience, not a truth.** It groups by resemblance; two identical messages can have different causes.
- **A defect is a decision.** Something produced a recommendation and, normally, a person accepted it.
- **A release gate reads signals, it does not create them.**

## Related

- [Getting started](/docs/getting-started)
- [How decisions are made](/docs/decisions)
