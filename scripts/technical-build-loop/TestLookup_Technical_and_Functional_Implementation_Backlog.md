# TestLookup technical and functional implementation backlog

**December 11, 2026 · 41 review items plus separately staged product proposals**

Use this backlog to implement the findings in the TestLookup main technical and functional review. The runtime reproductions and counts in that report belong to `66de1e2`. Follow-up source and public evidence were checked against remote `main` at `61ddbc8f7b35f15fa51b3bb3c7cf7dd22a9f6bcf` with public release `v0.1.0` as the distribution baseline. Recheck source and ticket status at the implementation base. All new tests and acceptance outcomes in this backlog are proposed.

[Review baseline](https://github.com/test-intelligence/testlookup/commit/66de1e27647ef4729c130143c0ad644067c2e5f6) · [Follow-up baseline](https://github.com/test-intelligence/testlookup/commit/61ddbc8f7b35f15fa51b3bb3c7cf7dd22a9f6bcf) · [Public release](https://github.com/test-intelligence/testlookup/releases/tag/v0.1.0)

## First development batch

| Order | Work package | Release acceptance |
| --- | --- | --- |
| 1 | **TL-R03 + TL-C02** in the CLI verdict path. Agree on run project and persisted-result completeness on the server and validate semantics at the consumer. | A mismatched project and an incompletely projected run cannot exit as success. A complete failing run and an authorized, complete passing run retain their documented exits. |
| 2 | **TL-R04** in MCP. Distinguish project signals from a stored release evaluation. | MCP, REST and CLI identify the same project and release. An unavailable or unevaluated release gives an explicit result and never renders an authoritative Go. |
| 3 | **TL-R08 + TL-X01** in Run Compare. Use counted rollups where valid and expose detail availability. | One-sided retention or worker lag never fabricates additions, removals or status transitions. A real change is still reported using two complete comparable inputs. |
| Parallel | **TL-R05, TL-A01, TL-X03, TL-O02, TL-O03** in independent owners' lanes. | Drain accepted results before SDK close, require adequate AI evaluation evidence, show truthful pipeline status, and establish image identity and writer quiescence in disposable ops drills. |

Start each fix by exercising the distinct failing condition and a healthy neighboring control at the appropriate layer. Preserve verified producer exits, explicit project context and existing release protection. Keep behavior fixes in reviewable changes. Prepare data migrations and API consumer rollouts with the owning teams before enabling new defaults.

## Delivery waves and dependencies

| Wave | Scope and prerequisites | Exit evidence |
| --- | --- | --- |
| **1 · Stop misleading success** | Deliver the first batch and its component and mounted tests. Record agreed result state, error response and CLI exit semantics. | Authoritative run/project scope and completeness are visible. Controls demonstrate trustworthy terminal results, SDK lifecycle, comparison, AI verdict, and operator tool behavior. |
| **2 · Preserve identity and provenance** | Coordinate TL-R01 and TL-R02 with TL-C01. Define the outcome and identity formats and migration policy before mass writes. Follow TL-A02/A03 with TL-A04/A05 and TL-X02/X04 as appropriate. Coordinate TL-O07/O08 on the erasure obligation model. | Native uploads and live streams reconcile without false merges. Historical references survive mixed-version readback and rollback. Review and privacy jobs have attributable completion and recover from interruption. |
| **3 · Qualify a usable patch** | Sequence TL-O04/O05/O06 before TL-O01 publication. Require completion of applicable P1 work in the release scope or a separately recorded release-owner disposition. Finish test-management, accessibility and reporting work that blocks the pilot. | Qualify the exact build and verify signed install and public-baseline upgrade using the shipped commands. Preserve required CI jobs and show progress from first result to attributable release evidence. |
| **4 · Measure scale and evaluate adoption** | Run TL-R06/R07, TL-O09/O10 and TL-X05 with representative workload and deployment owners. Stage approved product opportunities after their identity, evidence and operations prerequisites. | Separate measured improvements, observed policy controls, and proposed enhancements. Expand only after the pilot has independent adoption and reliability evidence. |

Waves are dependency groups. Teams may advance independent work sooner. Assign named owners, target releases and approved exception authority when the backlog enters planning.

## Functional requirements index

| Requirement | Expected system behavior | Traced work |
| --- | --- | --- |
| **FR-01 · Normalize results** | Persist accurate native logical outcomes, first attempts and stable logical identities across file and live ingestion. Preserve identity lineage and exact counts through historical changes. | TL-R01, TL-R02, TL-C01 |
| **FR-02 · Complete and recover ingestion** | Persist accepted work, identify incomplete projection, safely reduce or retry partial work, and fairly reconcile cleanup and scan backlog. | TL-R05–R07, TL-C02 |
| **FR-03 · Authoritative release evidence** | Bind verdicts to project, run, evidence availability and evaluated release. Carry freshness, reasons and policy. Keep scope and terminal state consistent across clients. | TL-R03, TL-R04, TL-C02, TL-C04, TL-X03 |
| **FR-04 · Compare equivalent evidence** | Compare only supported facts across runs. Make missing, unknown and skipped outcomes explicit. Invalidate old AI advice when evidence changes. | TL-R08, TL-X01, TL-X02 |
| **FR-05 · Generate and review attributable AI output** | Gate on sufficient measured evidence, validate generation boundaries, and retain the effective model, exact source and final case version with review. | TL-A01–A05, TL-X04 |
| **FR-06 · Operate core browser journeys** | Link and execute plans with durable readback. Keep scope, retries, pagination and accessibility explicit across onboarding, charts, queues and reporting. | TL-U01–U07, TL-X03 |
| **FR-07 · Qualify and distribute releases** | Build and qualify one exact candidate, publish signed release assets, and safely install, upgrade, restore and roll back using the supported entry points. | TL-O01–O06, TL-C05 |
| **FR-08 · Verify data lifecycle and platform controls** | Complete erasure obligations through recoverable states, preserve restore decisions, and record profile-scoped control and scan evidence. | TL-O03, TL-O07–O10, TL-X05–X06 |
| **FR-09 · Integrate and evolve clients** | Reconcile paginated provider data, publish actual typed responses, and preserve supported transport and packaging behavior. | TL-C03–C05 |

## Nonfunctional requirements

Approved policy and checked-in deployment limits apply. Targets for new SLOs, timeouts, rates, cost budgets and model acceptance require baseline measurement and ownership before enforcement.

| Requirement | Acceptance and evidence |
| --- | --- |
| **NFR-01 · Correctness under incomplete evidence** | For every affected verdict, claim and displayed count, test known positive, known negative and missing or degraded inputs. Incomplete evidence yields an explicit state permitted by policy. Tie reported denominators to an independent inventory or authoritative stored results. |
| **NFR-02 · Project isolation and least privilege** | Exercise authorized and unauthorized actor/project pairs in mounted tests with shared test names where relevant. Keep read paths read-only, enforce project ownership server-side, and verify no affected state or artifact is read or changed across scope. |
| **NFR-03 · Durability and concurrency** | Demonstrate stable logical identity, idempotent retries, crash and restart convergence, bounded waits and independent readback. Run service-backed cases twice against the same dependency services and include an order variation for migrations or shared state. |
| **NFR-04 · Backward compatibility** | Verify existing clients, old records and current supported formats and profiles. Regenerate contracts where changed. Introduce additive fields or explicit versions for breaking meanings and coordinate reader and writer rollout. Test historical IDs, quarantine, corrections, links, exports and rollback using seeded records. |
| **NFR-05 · Privacy and retention** | Use synthetic fixtures and restricted evidence. Keep credentials, raw personal data and sensitive parameter values out of test IDs, telemetry and shared job output. Verify cutoffs, required-store cleanup, restore protection, bounded retention and handling of deleted artifacts. |
| **NFR-06 · Performance and scale** | Compare baseline and candidate under the same workload. Measure p50/p95 and tail errors, worker and store cost, memory and list/query calls. Include largest supported representative datasets and one busy project while another progresses. Record configuration and approve regression budgets before increasing load or changing defaults. |
| **NFR-07 · Observability and operation** | Expose separate accepted, pending, retry, terminal and unavailable states. Capture correlation IDs, evidence age, queue lag, reason and authorized next action. Publish bounded-cardinality metrics and sanitized diagnostics. Record owner and alerting threshold for measured SLOs. |
| **NFR-08 · Audit and provenance** | Reconstruct a sampled decision or approval from immutable candidate or run identity, policy, evidence digest or revision, actor, clock, reason and result. Link authorized artifacts and record expiry and correction history. Keep auditability through recovery, denial and replay. |
| **NFR-09 · Accessibility and usable errors** | Apply WCAG 2.2 AA to changed high-value journeys. Verify labels, focus, keyboard progression, announcements and explicit unavailable/forbidden states. Pair automation with a keyboard and screen-reader session for the shared tabs and critical forms. [WCAG 2.2](https://www.w3.org/TR/WCAG22/) · [WAI Tabs Pattern](https://www.w3.org/WAI/ARIA/apg/patterns/tabs/) |
| **NFR-10 · Deployment and recovery** | Record source revision, image digests, manifest checksum, topology and initial/target schema. Demonstrate clean install, in-place upgrade and failure recovery at the applicable entry point. Record RPO/RTO measured with seeded data and preserve existing support and approval gates. |
| **NFR-11 · Deterministic test and AI evidence budgets** | Baseline with fixtures for deterministic evaluation and zero external model spend. Any approved model trial uses frozen inputs, explicit sample sizes/error categories, and cost and latency budgets. Missing slices and exhausted budgets remain visible. |
| **NFR-12 · Maintainability and support** | Reuse existing receipt, outbox, readiness, gate and release qualification mechanisms when the contracts fit. Align owner runbooks, API reference, user guides and upgrade instructions with changed defaults, compatibility and recovery paths. |

## How to execute and record verification

Product tests run at the changed revision via the checked-in workflows. Start with the focused component lane for red/green behavior. Use mounted or service-backed tests for actual authorization, committed stores, delays, concurrent retry, migrations, S3 and broker boundaries. Use native Playwright/TestNG and compiled reporters for producer semantics. Use hermetic Playwright for requested UI state, distinct from deployed readback. Use the declared disposable release lane for supported install and operator workflows. Preserve required checks, DCO and release approval. [Test entry points](https://github.com/test-intelligence/testlookup/blob/61ddbc8f7b35f15fa51b3bb3c7cf7dd22a9f6bcf/skills/testlookup-e2e-quality/references/testlookup-workflows.md) · [Testing guide](https://github.com/test-intelligence/testlookup/blob/61ddbc8f7b35f15fa51b3bb3c7cf7dd22a9f6bcf/docs/operations/testing.md) · [Release runner](https://github.com/test-intelligence/testlookup/blob/61ddbc8f7b35f15fa51b3bb3c7cf7dd22a9f6bcf/e2e-runner/README.md)

Each completed ticket records its baseline and candidate SHA, actor and project fixture, scenario ID, expected and actual outcome, first attempt and retries, counts, skips and reasons, and evidence links. Confirm declared executable tests were collected and executed. Maintain one mapping from review item to implementation PR, test IDs and deferred evidence. Use the existing catalogue for cross-surface obligations and assign a new catalogue ID only when the existing oracle cannot express the obligation. [Coverage ledger template](https://github.com/test-intelligence/testlookup/blob/61ddbc8f7b35f15fa51b3bb3c7cf7dd22a9f6bcf/skills/testlookup-e2e-quality/assets/coverage-ledger.md) · [Release catalogue](https://github.com/test-intelligence/testlookup/blob/61ddbc8f7b35f15fa51b3bb3c7cf7dd22a9f6bcf/e2e-runner/catalogue.yaml)

## Results, ingestion and release evidence

### TL-R01 · Correct Playwright expected-outcome mapping

- **Owner and sequence.** Backend ingestion and JavaScript SDK. P1, Wave 2. Agree on the outcome policy with Release engineering before implementing TL-R02 or rerating historical results.
- **Requirements.** Normalize Playwright’s logical result alongside expected status and ordered raw attempts for both native JSON import and live reporting. Define which intentional failures count as satisfied versus excluded in pass-rate and release calculations, and publish mappings for unexpected passes, failures, retry-to-pass, timeout, skip and missing metadata. Preserve browser/project dimensions and the recorded producer outcome. Keep the change additive for existing readers and leave historical results attributable to the normalization version that produced them.
- **Acceptance.** Given the same producer fixture and policy, file and live paths have identical logical states, durable counts and gate inputs. Expected failures and unexpected passes are distinguishable in readback, and an absent expected-status field uses a documented fallback. Retries remain visible, and an unsupported producer state is explicit.
- **Test cases.** **R01-T1** run installed Playwright with an expected failure, unexpected pass and ordinary pass, and independently match runner exit, persisted rows, count denominators and release input. **R01-T2** verify the logical and raw attempt sequence for retry-to-pass, timeout, skip and interruption across file/SDK fixtures. **R01-T3** exercise a legacy JSON report in a disposable ingestion stack and verify documented fallback and unchanged receipt behavior.

### TL-R02 · Preserve distinct Playwright and TestNG cases

- **Owner and sequence.** Backend ingestion and data, with QA and SDK owners. P1, Wave 2. Plan identities jointly with TL-R01, and inventory consumers such as canonical linkage, quarantine, historical corrections and comparisons before switching writes.
- **Requirements.** Introduce versioned producer identities. Use normalized repository-relative file, suite hierarchy, test title and Playwright project or browser as applicable. Distinguish TestNG parameterized invocations using privacy-preserving stable identity without retaining raw sensitive argument values. Separate retries from independent invocations. Define bounded migration or aliasing with deterministic behavior for one-to-many historical identities and an explicit unresolved state where information was lost.
- **Acceptance.** Distinct invocations produce distinct persisted logical IDs and correct downstream totals. Reruns with the same identity and replayed shards follow documented idempotency. Aliases preserve discoverability of old quarantine and history without transferring dispositions to unrelated split cases. Batch migration is restartable and produces an ambiguity report.
- **Test cases.** **R02-T1** run native Playwright sibling same-title groups and native TestNG mixed-result data-provider cases, then assert two independent records and denominator of two for each fixture. **R02-T2** verify same-case retry and identical shard replay versus separate browser/project and parameter dimensions. **R02-T3** run PostgreSQL upgrade and interrupted migration with historical quarantine and corrections, then verify restored continuity, ambiguous splits and raw argument omission from public readback.

### TL-R03 · Derive CLI verdict scope from the stored run

- **Owner and sequence.** CLI and Backend. P1, Wave 1. Coordinate exit/output policy with TL-C02.
- **Requirements.** Use the authorized run’s project ID for quarantine-manifest scope. Treat an explicit project selector as a consistency assertion. Use a documented, authoritative fallback for legacy responses without project ID. When scope remains unknown, return a typed reason and the documented non-success exit before consulting quarantine. Preserve successful exit behavior and output fields for properly scoped existing callers.
- **Acceptance.** Every verdict uses one proven run/project pairing. A project mismatch or unknown scope yields no manifest lookup and no successful verdict. JSON, human output and process exit status agree, with credential-free diagnostic text.
- **Test cases.** **R03-T1** run the installed CLI against two synthetic projects whose test titles match and verify only same-project policy influences the selected run. **R03-T2** exercise project mismatch, missing ownership metadata, unavailable scope lookup and a verified legacy fallback through CLI/transport fixtures and record the exit and reason. **R03-T3** confirm the valid quarantine, no-quarantine and service-error controls keep documented exit semantics.

### TL-R04 · Return authoritative release readiness through MCP

- **Owner and sequence.** MCP and Releases. P1, Wave 1. Coordinate structured results with TL-C02.
- **Requirements.** Return separately typed project pulse and release decision, with explicit evaluated, unevaluated, unavailable and stale states under the backend contract. Include effective project, release and decision/policy identity, timestamp and reason when known. Derive the headline and structured payload from the same result. Keep reads side-effect free, preserve role/project authorization and document the compatibility of existing tool names and fields.
- **Acceptance.** A positive release decision requires a matching authoritative evaluated release. No data, transient backend error or stale evidence under the documented policy appears as a positive release decision. The same record agrees with REST and renders consistently through each supported transport.
- **Test cases.** **R04-T1** call the registered tool with green project metrics and no evaluated release, backend unavailability, and a stale response. Assert explicit states in rendered and structured forms. **R04-T2** verify evaluated positive and non-positive decisions with real stored readback. **R04-T3** use synthetic scoped users over stdio and SSE in a disposable stack, check REST parity and verify an ordinary read starts no evaluation.

### TL-R05 · Drain accepted Go SDK results before closing

- **Owner and sequence.** Go SDK and Live ingestion. P1, Wave 1. Treat disabled reporting tracked by PR #668 as a distinct concern.
- **Requirements.** Coordinate periodic and eager flushes under one session lifecycle, with explicit handling of records racing the close boundary. Drain every accepted batch before successful close, honor deadlines and cancellation, and surface any unconfirmed delivery. Make repeated and concurrent close safe and define retry guarantees. Keep bounded in-flight work and preserve existing disabled-session behavior and public method compatibility.
- **Acceptance.** The session terminal request follows acknowledgment of all accepted batches on successful close. A failed or timed-out flush returns observable failure within the configured deadline. Multiple close calls converge without panic or duplicate close work.
- **Test cases.** **R05-T1** use a controllable fixture receiver to hold a valid eager flush, verify close waits, then release the acknowledgment and verify ordering. **R05-T2** exercise delayed acknowledgment, retryable and terminal failures, concurrent recording and repeated close with Go race detection. **R05-T3** run the native SDK against a disposable stack and independently read back accepted counts, completion and deduplication where the delivery contract permits retries.

### TL-R06 · Keep receipt cleanup fair when storage fails

- **Owner and sequence.** Ingestion workers and SRE. P2, Wave 4. Agree on scheduler ownership together with TL-R07.
- **Requirements.** Persist cleanup attempt, next retry time and last outcome, with bounded backoff. Share bounded cleanup capacity across projects, cap overlapping claims, and keep missing object, retryable deletion and permanent error distinguishable. Expose oldest cleanup age, pending count, attempts and project admissions without raw object keys in telemetry. Preserve live receipt and payload retention guarantees.
- **Acceptance.** In a fixture with 20 older objects that continuously fail deletion, healthy eligible objects complete within the agreed cleanup cadence. Interrupted or concurrent workers converge without changing terminal ingest status or deleting active payloads. Alerts surface sustained failure and admission impact.
- **Test cases.** **R06-T1** alternate failing and healthy object-store outcomes under a 20-item batch and verify cross-project progress in persisted receipt state. **R06-T2** interrupt after deletion but before bookkeeping, then reconcile without counting the object twice. **R06-T3** verify alert fields, backoff ceiling, claim exclusivity and protection of unexpired active uploads using disposable PostgreSQL and object storage.

### TL-R07 · Bound intake recovery and drop-folder scans

- **Owner and sequence.** Ingestion workers, data and SRE. P2, Wave 4. Instrument and baseline first, and share telemetry and workload definitions with TL-R06 and TL-O10.
- **Requirements.** Recover saved, verified payloads through an idempotent bounded relay. Expose missing original bytes as an operator or resubmission state rather than replaying unsupported work. Page discovery under time, listing and memory budgets from the first storage operation, persist forward progress, and allocate work fairly among project prefixes. Report dispatch lag, oldest eligible object and operations per completed scan without leaking object contents.
- **Acceptance.** Restart resumes from a durable checkpoint and converges after lost acknowledgments. Interrupted discovery does not miss objects under the documented listing semantics. On a fixed representative retained-prefix fixture, each tick stays within approved listing/time caps and every active project progresses.
- **Test cases.** **R07-T1** simulate broker loss, restart and delayed acknowledgment. Verify one logical terminal receipt and distinct disposition for reservations missing payloads. **R07-T2** load a large retained history with two prefixes and new objects during enumeration. Assert documented cursor progress, fairness and bounded list/HEAD counts. **R07-T3** retry an interrupted page and verify original receipt identity, downstream delivery and no double counting.

### TL-R08 · Report incomplete run comparisons explicitly

- **Owner and sequence.** Analytics backend and frontend. P1, Wave 1. Ship TL-X01 alongside this fix and make TL-X02 generation depend on reliable completeness.
- **Requirements.** Publish per-side test-detail availability and comparison completeness. Keep measured equivalent-scope rollup deltas where available, and represent unsupported test-level differences as unavailable. Withhold detailed AI briefs when their inputs are incomplete. Distinguish measured empty results from inaccessible, expired or absent detail wherever source metadata permits. Preserve legacy client compatibility while regenerating typed response contracts.
- **Acceptance.** Equal rollups with one missing detail input show the correct rollup and no fabricated test-level change. REST, browser and authorized generation agree on completeness. Fully observed genuine additions and removals still render.
- **Test cases.** **R08-T1** cover left missing, right missing, both missing, measured empty, and complete pairs with a real change in service and mounted response. **R08-T2** drive browser reload and degraded-store recovery against the completeness contract, with a case where authoritative rollups differ. **R08-T3** verify generation is withheld and existing cached content is labeled or unavailable when required evidence cannot be read.

### TL-X01 · Classify coverage transitions separately

- **Owner and sequence.** Analytics backend and frontend. P2, Wave 1 with TL-R08.
- **Requirements.** Define a complete transition matrix for known, skipped, unknown and absent states. Represent skipped/unmeasured/absent as coverage transitions where appropriate, with separate counts from newly failing and fixed. Extend machine-readable enums and help text compatibly.
- **Acceptance.** Newly skipped and newly unknown states yield no new-failure delta. Skip-to-pass does not claim a fix. The same transition renders consistently wherever exposed.
- **Test cases.** **X01-T1** table-test every supported state pair and aggregate counters. **X01-T2** check fail-to-pass and genuine new failure controls in REST and browser alongside skipped and unknown comparisons.

### TL-X02 · Scope generated comparison to evidence version

- **Owner and sequence.** Analytics backend and AI. P2, Wave 2. Depends on TL-R08 completeness and TL-X01 semantics.
- **Requirements.** Key generated comparison by scope, suite, prompt/model configuration as applicable, and immutable input revisions or stable snapshot digests. Require an explicit authorized generation or retry request, with one active claim and deterministic readback by evidence version. Reconcile stale or failed work within the configured retry budget. Keep GET/cache reads free of inference or metered side effects.
- **Acceptance.** Corrections under the same run ID cannot silently return old advice as current. Concurrent authorized requests for identical evidence produce one generation claim, and output for superseded evidence is visibly attributable.
- **Test cases.** **X02-T1** run a deterministic provider against two input revisions of the same IDs and check stale/readback behavior. **X02-T2** issue simultaneous authorized generation requests, then exercise a retryable failed claim and recovery. **X02-T3** verify a read-only viewer retrieves eligible cached data without triggering provider calls.

## AI evaluation, RAG and test-case provenance

### TL-A01 · Require planned coverage for an AI evaluation pass

- **Owner and sequence.** AI evaluation and Release engineering. P1, Wave 1. QA and release owners approve the versioned rubric and unresolved thresholds before activation.
- **Requirements.** Record planned, attempted, scored, abstained, errored and missing counts globally and per required slice. Freeze dataset, rubric, provider and scope identities and compare like-for-like runs. Require the versioned minimum completion/quality floors, maximum error/abstention rates and critical-slice coverage before a positive verdict. Report unavailable evidence explicitly and retain reasons with the evaluated snapshot.
- **Acceptance.** Three scored successes out of 100 planned and 97 errors cannot yield PASS. Missing required slices, incompatible baselines and evaluator failures prevent a positive decision. A complete run that meets quality, coverage and critical-slice policy passes, and the display/API provide matching denominators and reason.
- **Test cases.** **A01-T1** test 3/100, 0/100 and missing required slice in the gate service with deterministic scores. **A01-T2** verify boundary values under the actual configured threshold version, a complete passing control and a complete regression. **A01-T3** persist and reread a snapshot after changing the rubric, and confirm prior results keep original policy and reason.

### TL-A02 · Include test oracles in grounding and deduplication

- **Owner and sequence.** RAG and Test Management. P1, Wave 2. Share typed step representation and versioning with TL-A03 and TL-X04.
- **Requirements.** Canonicalize ordered actions with their expected results and include both in deduplication and grounding decisions. Provide the evaluator with retrieved cited evidence spans within a documented token budget. Distinguish display excerpts from verification inputs. Mark evidence truncated or unresolved when it cannot cover a cited assertion, and avoid changing historical fingerprints without a transition plan.
- **Acceptance.** Opposite expected results on the same action produce distinct canonical records and evaluation inputs. Equivalent normalized cases deduplicate under the approved identity. Relevant material beyond a display-preview cutoff can substantiate the case, subject to the evidence budget.
- **Test cases.** **A02-T1** compare same-action opposite-oracle and semantically equivalent replay fixtures through draft generation and deduplication. **A02-T2** place support after the display-preview limit and verify evidence resolution by offset/version. **A02-T3** test absent support and evaluator budget exhaustion with a deterministic provider and verify no approved ground-truth state is fabricated.

### TL-A03 · Bind citations and review to exact source and case versions

- **Owner and sequence.** Knowledge sync, AI, Test Management and data. P1, Wave 2. Depends on TL-A02’s typed oracle representation.
- **Requirements.** Freeze source revision, chunk locator and evidence hash when retrieving input. Record source update and a durable invalidation intent together, then reconcile unfinished work idempotently. Store acknowledgment against the specific revision noticed by the reviewer. Evaluate the final reviewed case version and exact evidence. An edited oracle requires reassessment or a permitted, attributable human decision retained as such.
- **Acceptance.** A concurrent sync cannot attach a fresh revision to older retrieved content. After interruption, citations converge on the correct stale state. A later source revision reopens staleness even if an earlier revision was acknowledged. Review and downstream readback identify the final case and evidence versions, actor and evaluation or human disposition.
- **Test cases.** **A03-T1** hold a deterministic provider response while the source changes and assert original evidence identity. **A03-T2** interrupt between sync commit and invalidation, retry an unchanged source, then exercise A → B acknowledgment → C reappearance. **A03-T3** edit an expected result before acceptance and verify reassessment or audited override via mounted review and persisted readback.

### TL-A04 · Record the actual model and requirement coverage

- **Owner and sequence.** AI platform and Test Management. P2, Wave 2. Align invocation evidence with TL-A03 source versions.
- **Requirements.** Persist effective provider, model, prompt/configuration revision and invocation identity, including rerouted calls. Namespace requirement identity by source and version unless requirements are explicitly reconciled. Expose proposed, cited and accepted counts with their declared denominators and unknown/empty states. Define the meaning and persistence of any displayed scalar.
- **Acceptance.** An effective override is shown as the model actually used. Two sources with identical headings retain distinct requirement IDs and correct totals. The API, UI and exports use the same coverage fields and distinguish observed zero from unavailable evidence.
- **Test cases.** **A04-T1** assert configured versus effective routing with a deterministic provider, including a fallback invocation. **A04-T2** generate from two sources with duplicate headings, cite both and approve one, then compare coverage persisted and returned. **A04-T3** exercise an older batch without a receipt and a zero-denominator batch without filling unknown fields.

### TL-A05 · Reuse corrections only for compatible evidence

- **Owner and sequence.** AI analysis and QA product. P2, Wave 2. Approve the compatibility policy and align fingerprint transition with TL-R02.
- **Requirements.** Retain the human correction for its exact occurrence. Define how another occurrence can qualify through a versioned evidence signature under the same project and canonical case. When the new failure differs or lacks evidence, show the prior correction as context and follow the new analysis/review policy. Preserve actor, timestamp and provenance.
- **Acceptance.** Reanalysis preserves the original correction. A qualifying recurrence reuses it under the approved policy and shows why. A changed failure for the same test does not silently inherit a categorical verdict or fixed confidence. Manual and agent paths agree under the same evidence.
- **Test cases.** **A05-T1** reanalyze a corrected occurrence, a compatible recurrence and a different/new evidence signature with both entry points. **A05-T2** verify cases with ambiguous legacy identity or missing evidence require the documented review state. **A05-T3** verify no attribution is lost in corrections created before migration.

### TL-X04 · Validate RAG generation at both boundaries

- **Owner and sequence.** AI API and Test Management. P2, Wave 2 with TL-A02.
- **Requirements.** Define bounded typed generation preferences and provider-response cases. Reject invalid requested counts before inference. Normalize structured output before citation assembly, with explicit dispositions for invalid or partially valid batches. Preserve preview/publish parity and existing supported clients. Return safe, actionable errors without raw provider content.
- **Acceptance.** Bad preferences or provider items yield documented responses and no unintended writes. A valid request with bounded options can complete preview and persist under existing authorization, and telemetry distinguishes validation, provider and citation failures.
- **Test cases.** **X04-T1** verify wrong types, out-of-range counts, unknown optional fields and boundary-valid requests at the mounted API. **X04-T2** use a deterministic provider to return unsupported item types, incomplete required fields and valid controls, asserting preview and durable outcomes. **X04-T3** verify existing typed output and client reference generation remain compatible.

## Product workflows and accessibility

Source findings appear in section 4 of the technical review. Use browser fixtures to cover visible state and request shape, with deployed readback for changed persistence and permission contracts.

### TL-U01 · Reconcile suite-to-plan linking

- **Priority and owner** P1 · Test Management · Wave 3.
- **Requirements** Resolve the full suite with stable pagination and link in bounded batches or one equivalent server job. Keep project, plan, case and case-version scope explicit. Return added, already linked and failed counts plus failed-case identifiers that the user can retry. Repeated requests and concurrent duplicate submissions must preserve one plan item per supported case/version key.
- **Acceptance** Displayed counts match persisted plan items after reload. A failed-only operation leaves the panel open with its actionable error. Partial success is explicit and retrying failed entries preserves previously added items.
- **Test cases** U01-T1 browser fixture rejects the sole add and shows a recoverable failure. U01-T2 disposable candidate links a 501-case suite with one duplicate and one injected failure, reconciles all 501, then retries only the failed entry. U01-T3 integration issues concurrent identical batches and confirms no duplicate rows or cross-project writes.
- **Dependencies** Extend the plan tests described in section 4 and the TL-TCM-001 release journey. TL-E08 may reuse this path after canonical identity is stable.

### TL-U02 · Record the supported plan-execution outcomes

- **Priority and owner** P2 · Test Management UI · Wave 3.
- **Requirements** Offer passed, failed, blocked and skipped, with optional notes and duration using the server's documented unit and bounds. Keep case-version linkage visible. Make status, notes, duration and validation feedback keyboard-accessible.
- **Acceptance** Each supported outcome, added evidence and chosen case version round-trip after reload. Invalid durations get field-level feedback and leave the previous execution unchanged.
- **Test cases** U02-T1 browser plus API readback records all statuses across two versions with and without optional inputs. U02-T2 browser verifies keyboard entry, bounds and a rejected write without falsely updating state.
- **Dependencies** Reuse TL-TCM-001 and the existing execution API. Coordinate with TL-U01 on plan item scope.

### TL-U03 · Bind charts and exports to their displayed scope

- **Priority and owner** P2 · Analytics UI · Wave 3.
- **Requirements** Use project and release as part of the data identity for charts, tables and exports. Clear previous data or label its old scope and suppress export on an incompatible scope switch. Keep compatible presentation-filter refreshes usable. Discard late responses from a superseded scope and preserve accessible loading and failure feedback.
- **Acceptance** Delayed or failed project B data cannot be displayed or exported under B using project A results. Current data and exports recover when B succeeds, and compatible refresh behavior remains intact.
- **Test cases** U03-T1 hook and browser stage A → B with B delayed and then failed, verify values, scope and export states, then recover B. U03-T2 returns superseded A after B and checks current chart, table and export contain only B. U03-T3 changes a compatible filter and checks labeled refresh and settled data.
- **Dependencies** Reuse project-switch outage fixtures with actual chart components and include release changes. Coordinate export labels with TL-U07.

### TL-U04 · Preserve context across transient product failures

- **Priority and owner** P2 · Frontend · Wave 3.
- **Requirements** Differentiate loading, genuine empty state, unavailable result and forbidden access for onboarding, plan items and case deep links. Preserve the selected project, plan and requested case on retryable failures. Keep explicit retry and accessible status feedback.
- **Acceptance** A 5xx → success round trip restores each intended view with its URL and selection intact. A clean empty response shows the genuine empty state. Forbidden or missing scope retains only permitted context.
- **Test cases** U04-T1 browser parameterizes onboarding, plan items and case deep links through a failed response and retry. U04-T2 verifies a real empty result, forbidden request and permanent not-found render distinct states, with no new cross-scope request.
- **Dependencies** Check existing browser history retry work before creating a separate change. TL-E01 builds on the new recovery states.

### TL-U05 · Make reviews and comments reachable beyond the first page

- **Priority and owner** P2 · Review and Test Management backend/frontend · Wave 3.
- **Requirements** Add scoped stable continuation for review and comment reads, using deterministic sort and a tie-breaker. Retain the review API's existing `X-Total-Count` contract and use it in the queue where appropriate. Show oldest pending and age for reviews, and keep thread context and discoverability of newly added comments. Bound page sizes and verify scope on each request.
- **Acceptance** An analyst can reach the oldest pending review and a newly added comment after traversing more than 200 rows. Concurrent inserts respect documented snapshot or refresh behavior without duplicate rows or lost navigation.
- **Test cases** U05-T1 seeded service-backed API verifies 201+ rows with timestamp ties and stable continuation. U05-T2 browser adds a comment, reloads a long thread, finds it and opens its context. U05-T3 concurrent inserts and a continuation requested under another project preserve ordering and permission behavior.
- **Dependencies** Coordinate schema changes with TL-C04 and reuse the pagination model in TL-E02 where compatible.

### TL-U06 · Make shared tabs work with keyboard and assistive technology

- **Priority and owner** P2 · Design system · Wave 3.
- **Requirements** Provide a single tab entry point in the tab sequence, orientation-appropriate arrow navigation, Home and End, and the selected tab's relationship to its panel. Specify automatic or manual activation based on panel loading behavior. Keep focus visible, scrolled into view and usable at narrow width.
- **Acceptance** Shared tabs and Run Detail support keyboard-only use, and tab selection and panel names match the WAI tabs pattern. A manual screen-reader check confirms announcement of label, position and selected panel.
- **Test cases** U06-T1 component verifies arrows, wrap, Home/End, roving focus, relationships and activation. U06-T2 Playwright uses keyboard-only Run Detail at desktop and narrow widths. U06-T3 screen-reader acceptance covers complete tab-to-panel navigation with no focus trap.
- **Dependencies** Use the shared tabs and keyboard specs first. Migrate affected consumers and recheck click, focus after refresh and tab state.

### TL-U07 · Make report authorization and scope explicit

- **Priority and owner** P2 · Reporting · Wave 3.
- **Requirements** Compute HTML analysis action visibility or availability from the effective action permission. Label its project/time scope and clearly identify release-scoped or aggregated report exports. Keep server-side authority and re-check permission if membership changes. Include effective scope in export metadata.
- **Acceptance** Viewer can use authorized release summary exports and sees the appropriate availability for HTML analysis. A permitted engineer sees the digest's actual scope before requesting it. PDF and XLSX show the same release/aggregation filters selected in the summary.
- **Test cases** U07-T1 browser and mounted API exercise viewer, engineer and revoked membership. U07-T2 generates PDF/XLSX for two releases, independently verifies payload scope, labels and source totals. U07-T3 explicitly requests the project/time digest from a release-filtered page and checks its displayed scope.
- **Dependencies** TL-U03 scope contract and TL-C04 response typing, where shared.

### TL-X03 · Show Run Intelligence pipeline evidence accurately

- **Priority and owner** P1 · Run Intelligence backend and UI · Wave 1.
- **Requirements** Expose pipeline state, detail availability and recovery status as explicit fields. Distinguish unknown, not started, running, degraded, failed and complete. Use text rather than color alone. Show eviction or scheduled recovery only when the backend has that evidence.
- **Acceptance** Empty or failed stage sets cannot show Completed. Aggregate-only failures without clustering are labeled as such. A true recovery and a completed pipeline have distinct readback and render states.
- **Test cases** X03-T1 component and mounted REST status matrix covers all states, defaulting an older missing field to unknown. X03-T2 browser exercises aggregate-only and confirmed eviction plus queued recovery fixtures. X03-T3 disposable candidate reads actual running → failed and valid running → completed transitions.
- **Dependencies** Share result availability vocabulary with TL-R08 and TL-C02.

## Clients, integrations and contracts

Source findings appear in section 6 of the technical review. Verify installed client behavior against a disposable backend, using fake provider contracts for integration fault conditions.

### TL-C01 · Unify the logical test identity for upload and live

- **Priority and owner** P1 · Ingestion, realtime and SDKs · Wave 2.
- **Requirements** Use one versioned, producer-aware logical identity in file ingest, live drain and terminal finalization. Keep durable row IDs and evidence references. Preserve proven legacy aliases only within the owning project. Make reconciliation restartable and publish unresolved identity collisions for review.
- **Acceptance** Equivalent native file and live inputs resolve to one history, with both outcomes and attachments still accessible. Distinct tests remain distinct. Re-running migration or dual writes preserves row count, scope and audit references.
- **Test cases** C01-T1 sends one fixture through batch and stream in both arrival orders and validates canonical history and both artifacts. C01-T2 seeds legacy identifiers, interrupts and resumes the reconciliation, and verifies stable quarantine and correction meaning. C01-T3 exercises identical titles across projects and genuine sibling test variants as separation controls.
- **Dependencies** Agree and implement the identity contract jointly with TL-R02. Use TL-R01 producer semantics and TL-R05 SDK finalization for end-to-end parity.

### TL-C02 · Wait for durable live results before computing a CLI verdict

- **Priority and owner** P1 · Realtime and CLI · Wave 1.
- **Requirements** Expose projection completeness and relevant evidence counters separately from terminal session state. While waiting under the documented CLI deadline, verify projected outcomes against authoritative counts and scope before computing success. Incomplete data and timeouts need explicit reasons and non-success outcomes. Document behavior against older supported servers.
- **Acceptance** Closing a live run with a known failing case while projection is paused cannot produce exit 0. Once projection completes, the authorized CLI result follows persisted outcomes. Complete passing and valid in-scope quarantined controls retain their documented behavior.
- **Test cases** C02-T1 installed CLI polls a disposable worker-paused session, sees pending, then returns the correct fail after worker recovery. C02-T2 timeout reports incompleteness with machine-readable diagnostics and exit code. C02-T3 validates completed pass, correctly quarantined failure and legacy-format insufficient evidence.
- **Dependencies** Coordinate verdict scope and exit-code changes with TL-R03. Exercise SDK closure alongside TL-R05 and typed response work in TL-C04.

### TL-C03 · Reconcile all GitLab milestone pages

- **Priority and owner** P2 · Integrations · Wave 3.
- **Requirements** Follow documented pagination with bounded pages, deadlines and retries and preserve the configured provider/project route. Reconcile by stable remote milestone identity. Record checked scope, pages, terminal completion and partial failures. Retain existing milestones when enumeration is interrupted.
- **Acceptance** A project with 101 milestones imports the 101st and updates its renamed title on the next sync without duplicates. A second-page outage reports partial completion and keeps prior state recoverable.
- **Test cases** C03-T1 fake provider returns 100 + 1 and next-sync rename, then repeats sync with no changes. C03-T2 fails page two then recovers, showing partial status followed by durable full result. C03-T3 tests invalid or repeated continuation and configured page cap without sending a request outside configured scope.
- **Dependencies** Share observable sync status with TL-C04. Use fake GitLab service integration coverage.

### TL-C04 · Type critical success responses in the generated API

- **Priority and owner** P2 · API and client owners · Wave 3.
- **Requirements** Model success shapes for receipts, runs/tests, release decisions and integration sync status using mounted routes as authority. Preserve existing response fields and distinguish optional, unknown and absent values. Regenerate contract and references, and ratchet coverage on the nominated JSON success responses.
- **Acceptance** Every nominated JSON success status has an explicit field-level schema. Representative current and legacy payloads validate or have a documented compatibility path. Generator check and docs reference validation pass. Report updated schema counts with the same method as the baseline.
- **Test cases** C04-T1 mounted API validates each response against generated schema, including empty and incomplete results. C04-T2 supported CLI, frontend and MCP fixtures decode the additive shapes. C04-T3 generator and compatibility fixtures detect an accidental field removal or type change.
- **Dependencies** Coordinate final field names under TL-C02, TL-R04, TL-R08, TL-C03 and TL-U05. Work contract changes in compatible slices.

### TL-C05 · Trial supported MCP transport and signed-release package installation

- **Priority and owner** P3 · Platform and SDKs · Wave 4 discovery.
- **Requirements** Select the pinned MCP SDK, protocol revision and supported client matrix, then prototype scoped Streamable HTTP while retaining stdio and supported SSE migration. Verify candidate clients against the selected revision's request metadata and streaming behavior. Strengthen existing distribution with versioned, digest-pinned artifacts and an install/support matrix. Retain protocol-safe output, scoped identity, documented recovery and current client compatibility. [MCP transport specification](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports)
- **Acceptance** An approved client matrix covers supported MCP modes and one clean install with a matching package checksum and successful receipt or documented equivalent for each supported reporting client. Unsupported cases have clear outcomes. Budget and support scope are approved before adding new registries.
- **Test cases** C05-T1 calls one read and an approved write through each transport on a disposable candidate, validating scopes and session termination. C05-T2 exercises clean package installation, checksum checks, version reporting and real receipt readback. C05-T3 verifies legacy-client compatibility and wrong-version recovery.
- **Dependencies** TL-O01 and TL-O05 for release artifacts and TL-C04 for compatibility. Keep optional transport and registry expansion separate from defect remediation.

## Release engineering, operations and defensive controls

### TL-O01 · Ship an eligible authenticated installer

- **Owner and evidence.** Release engineering · P1 · Observed in the public release inventory.
- **Requirements.** Qualify and publish a patch with the installer, version-matched trusted provenance, signed checksums, manifest and assets for each advertised mode. Validate the draft asset set before immutable publication. Keep source installation documented until an eligible release is live.
- **Acceptance.** On a clean supported Linux host, the public documented command selects the eligible release and verifies the installer and provenance before execution. The running application and migration image match the manifest. Sign-in and a synthetic upload from receipt to persisted result succeed.
- **Test cases.** **O01-T1 · Bootstrap admission.** Bootstrap script tests cover eligible, missing asset, wrong version and untrusted signature fixtures. Invalid evidence stops before execution. **O01-T2 · Shipped installation.** Rehearse on a clean supported Linux host with the exact assets. Repeat the documented authenticated command against the authorized public artifact after release. Save observed revision, running digests and receipt-to-persisted result.
- **Dependencies.** TL-O02–O05 and the affected release gates. The release owner authorizes publication.

### TL-O02 · Verify the actual Compose upgrade target

- **Owner and evidence.** Release engineering and SRE · P1 · Reproduced at Compose rendering for the clone-based operator path with a prior digest override.
- **Requirements.** Resolve and verify the target release manifest before making changes. Stage and atomically update the authenticated override, including backend, migration and worker images, while preserving local configuration. If the operator path cannot safely regenerate the override, refuse with an actionable instruction before mutation. Probe the running digests, application revision, migration heads and preserved data.
- **Acceptance.** Exit zero only when the intended application and migrator images have run and data readback and health pass. A healthy previous image produces a nonzero result. Keep the last verified configuration available for documented rollback.
- **Test cases.** **O02-T1 · Compose render.** Render an old override with a new requested version and assert a verified rewrite or preflight refusal. A correct target override is the control. **O02-T2 · Shipped upgrade.** Use seeded data and the documented supported public baseline in disposable Compose. Verify digests and records after upgrade. Induce a synthetic migration failure and verify exact rollback identity and seeded records.
- **Dependencies.** TL-O03 for the backup/restore drill and TL-O05 for durable public-release baseline evidence.

### TL-O03 · Quiesce every Compose writer before backup and restore

- **Owner and evidence.** SRE and worker owners · P1 · Source-confirmed in operator scripts.
- **Requirements.** Share a profile-aware inventory of write-capable application services, including `worker-children` where declared. Stop new writers and wait for a bounded drain or documented safe stop before snapshots or restore writes. Keep the required datastores reachable. Surface whichever service prevents quiescence and recover only from a known safe phase.
- **Acceptance.** At the snapshot or restore-write boundary all active writers for the selected profile are verifiably stopped or quiescent. A timeout fails before data mutation. Approved recovery restarts the appropriate services and reconciles original jobs and store state.
- **Test cases.** **O03-T1 · Writer inventory.** Exercise dev, lite and release profiles with a deliberately omitted writer control. The inventory guard identifies the omission before backup. **O03-T2 · In-flight child.** Hold a synthetic accepted child task across quiesce. The operator command waits or fails before the snapshot. After completion a backup round trip reconciles records exactly once.

### TL-O04 · Preserve exact-commit qualification evidence

- **Owner and evidence.** DevEx and release engineering · P1 · Observed cancellation and timing gaps.
- **Requirements.** Track the publication disposition of each eligible source SHA and separate retained build/evidence identities from any mutable latest alias. Audit newer-run replacement independently for CI and Secret scan. Select a bounded queue and recovery policy. Wait for an exact verified manifest or trigger qualification after verified publication. Expose a retry for the same SHA that conforms to the existing provenance trust policy.
- **Acceptance.** An admitted candidate either produces its own unexpired verified manifest or gets an explicit recoverable blocked state tied to its SHA. Evidence for a neighboring commit cannot resolve it. Delayed publication remains pending until a defined deadline and eventually emits the exact outcome.
- **Test cases.** **O04-T1 · Rapid pushes.** In a test repository delay the first image publication and submit several eligible main SHAs. Each eligible candidate receives its own publication evidence or explicit recoverable disposition. **O04-T2 · Recovery.** Exercise exhausted capacity, stale completion, expired/missing artifact and wrong digest. Each remains non-promotable. A valid same-SHA replacement unblocks the original candidate.
- **Dependencies.** Release administrators choose the admission, timeout, retention and retry policy. GitHub supports a bounded `queue: max` option that requires compatible concurrency settings. [Concurrency behavior](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)

### TL-O05 · Qualify the declared harness and supported upgrade baseline

- **Owner and evidence.** Release engineering · P2 · Source-confirmed separation of verified source SHA, harness checkout and interim baseline.
- **Requirements.** Record and verify candidate SHA, manifest SHA-256, image digests, harness SHA, prior manifest, profile and tier. Pin allowed protected harness revisions or compatible versions. Retain verification for each supported public baseline through its support period. Preserve the nearby-main baseline rehearsal as separately labeled evidence.
- **Acceptance.** Promotion sees the claimed candidate, actual approved harness and a completed supported-release upgrade via the shipped operator path, with verified migration, preserved data and rollback. Missing compatibility or required baseline evidence blocks and identifies the missing inputs.
- **Test cases.** **O05-T1 · Resolver.** A mismatched harness, expired interim manifest and unapproved fallback produce explicit blocked states. A valid supported manifest survives intermediate CI expiry. **O05-T2 · Baseline drill.** Upgrade from the supported public artifact in isolation, record both exact digests and harness revision, and independently read retained records after rollback.
- **Dependencies.** TL-O02–O04. Release owners define compatibility matrix and support window.

### TL-O06 · Publish a required result on docs-only and mixed PRs

- **Owner and evidence.** DevEx and repository administrators · P2 · Observed configuration risk from path filters and the effective main ruleset.
- **Requirements.** Add an always-triggered trusted policy job that records changed-path classification and actual required job conclusions. Default unknown or unclassifiable paths to the applicable full checks. Coordinate ruleset cutover with expected app and context, preserving existing requirements through the transition.
- **Acceptance.** Each eligible PR publishes a result on the applicable SHA. Docs-only and QA-only changes complete after their policy checks. Mixed changes require the same product and defensive checks as today. Required job failure, cancellation or absence remains blocking.
- **Test cases.** **O06-T1 · Trigger matrix.** Test docs-only, QA-only, mixed, cross-scope rename, unknown changed files and failed dependencies. The authoritative check populates and returns the policy result for each. **O06-T2 · Rule wiring.** Verify the decisive check SHA for each case in a controlled repository and include the merge queue event if used. [GitHub required-check behavior](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks)

### TL-O07 · Confirm cache cleanup before erasure completion

- **Owner and evidence.** Privacy and data platform · P1 · Source-confirmed.
- **Requirements.** Persist per-store cleanup state and required outcomes. Propagate partial Redis cleanup or an unavailable required cache as pending or failed with a retry reason. Restart from the last confirmed phase using the same job identity. Scrub sensitive content from error and audit emissions and scope cleanup to the synthetic subject under test.
- **Acceptance.** A job reports completed only after all required stores are verified, including cache cleanup where configured. An outage surfaces pending work and its next retry or operator action. Unrelated subject data stays intact.
- **Test cases.** **O07-T1 · Redis interruption.** Seed owned and neighboring entries. Interrupt before deletion and after one delete. Resume the same job. Completion reflects all required removals, preserves control data and writes one completion audit. **O07-T2 · Empty and optional.** Compare an already-empty configured store and an intentionally unconfigured store. Record distinct supported dispositions.
- **Dependencies.** TL-O08 defines the configured restore-protection completion boundary.

### TL-O08 · Persist erasure ledger confirmation and verify before restore access

- **Owner and evidence.** Privacy and SRE · P1 · Source-confirmed across worker completion and restore script.
- **Requirements.** Commit a durable ledger intent with the erasure state and reconcile it idempotently using a stable job ID. Require readable confirmed ledger evidence when the profile enables restore protection. Protect the out-of-band store and retain redacted correlation and status. Hold application access if required verification is unavailable and report explicitly when the ledger is intentionally unconfigured.
- **Acceptance.** Interrupted erasure resumes until ledger confirmation or a durable operator-action state. A configured restore with an unreadable ledger never reports a clean verdict or exposes restored access. Affected accounts identified by the ledger stay locked until defined remediation.
- **Test cases.** **O08-T1 · Ledger interruption.** Interrupt after the database operation and before ledger confirmation, then reconcile one entry. **O08-T2 · Restore decision.** Restore a synthetic backup from before erasure. Verify the restored subject and authorized control after ledger processing. An unreadable required ledger leaves the restore restricted. An intentionally unconfigured profile reports its actual policy disposition.
- **Dependencies.** Shared state model with TL-O07. Configure storage/retention and owner recovery procedure before release qualification.

### TL-O09 · Verify defensive policy coverage and deployment ingress

- **Owner and evidence.** AppSec, repository administrators and SRE · P2 · Public configuration observed and source-confirmed.
- **Requirements.** Review enforcement and bypass policy for completed CodeQL results. Retain existing release blockers, with a digest-scoped inventory of all scanner findings and fix availability, reviewed exception owner and expiry. Generate the EKS application-port policy from the approved environment ALB CIDRs. Require deliberate, audited exceptions and an explicit rendered policy result.
- **Acceptance.** A normal change receives auditable scanning and merge dispositions. Reviewers can see which exact digest was assessed, which findings are release-blocking and why an exception applies. Each approved EKS render verifies the expected application-port sources and preserves legitimate ALB and internal connectivity.
- **Test cases.** **O09-T1 · Control reporting.** Compare report-only, blocking, accepted and expired dispositions with synthetic scan reports. Missing required results cannot pass under the proposed policy. **O09-T2 · Deployment policy.** Render a synthetic environment subnet fixture and missing-input control. Verify a permitted application path and denied unrelated path in the authorized disposable deployment.
- **Dependencies.** Effective ruleset changes require repository owner authorization. AppSec owns scanner thresholds and exception retention.

### TL-O10 · Establish measurable reliability and capacity budgets

- **Owner and evidence.** SRE and backend · P2 · Measurement gap and scale hypothesis.
- **Requirements.** Define SLIs for durable receipt completion, live connection startup and delivery, expected schedule slots, and backup restore. Count error, missing and unmeasured outcomes explicitly. Benchmark connection bootstrap as unrelated runs grow and large comparisons on representative 50,000-case inputs. Record latency, peak memory, Redis requests and database query time using the same workload and topology.
- **Acceptance.** SRE approves and records numerical budgets from measured baseline and profile requirements before setting enforcement. Results include workload sizes, sample counts, p50/p95, error rates, limits and recovery time/data loss measured from drills. Optimizations preserve project isolation, total counts, stable order and reconnect continuity.
- **Test cases.** **O10-T1 · Scaling and fairness.** Sweep unrelated active runs, large comparisons and a degraded dependency beside a healthy project. Record stage and tail budgets. **O10-T2 · SLI readback.** Reconcile dashboard denominators to raw receipts through reconnect, exact-count comparison, missing schedule slot and a backup round trip.
- **Dependencies.** TL-R06–R08 for cleanup, scan and comparison behavior. TL-O02–O03 for operator timing and return-to-service evidence.

### TL-X05 · Bound archive membership checks during erasure

- **Owner and evidence.** Data platform and privacy · P2 · Source-supported scale/availability risk.
- **Requirements.** Persist a privacy-minimized project-scoped membership reference at export generation and update the export/retention lifecycle atomically with its index disposition. Reconcile older archives through a bounded, resumable queue. Keep an unreadable archive discoverable as unresolved and allow unrelated resolved work to advance.
- **Acceptance.** Indexed exports need no full download for routine impact assessment. Affected exports are found and handled consistently. A legacy unreadable archive never silently passes affected subjects' erasure obligations, and attempts stay within approved byte/time/work limits and are recoverable.
- **Test cases.** **X05-T1 · Reference lifecycle.** Cover new indexed archives, same-subject cross-project isolation, no match and expiry. Confirm bounded I/O and authorized visibility. **X05-T2 · Legacy reconciliation.** Interrupt index recovery and present an unreadable synthetic legacy archive. The erasure retains accurate partial status, and unrelated work continues.
- **Dependencies.** TL-O07–O08 state and audit conventions. Approve index retention and staff access before rollout.

### TL-X06 · Align offline notification docs and qualify the optional demo image

- **Owner and evidence.** Docs, AppSec and release engineering · P3 · Source-supported documentation and optional evidence gaps.
- **Requirements.** Make SMTP documentation match enforced offline recipient-domain and delivery behavior. Include the optional tunnel image and resolved platform digest in the published demo profile inventory, signature verification and qualification when that mode is advertised.
- **Acceptance.** One documented offline SMTP rule matches exercised configuration. Approved demo mode binds exact optional image evidence to the release. Missing or mismatched proof leaves only that mode unavailable.
- **Test cases.** **X06-T1 · Offline mail.** Use a local fake mail sink for synthetic permitted and denied recipients. Docs and configured recipient-domain behavior agree. **X06-T2 · Optional image.** Compare architecture, digest and signed inventory. The optional demo refuses missing or mismatched image evidence. The ordinary authenticated profile keeps its own smoke result.
- **Dependencies.** TL-O01 draft asset validation and TL-O09 digest-scoped inventory.

## Product improvements and pilot experiments

The technical review §7 proposes these as investments to validate with pilot data. Defect acceptance belongs to the linked remediation work. Feature gates, owner approval and agreed measurement windows apply before broad rollout.

### TL-E01 · Guide the first result through diagnosis

- **Owner and timing** Product onboarding and QA · Wave 3 pilot after the verified install and recovery fixes.
- **Requirements** Offer framework-specific connection checks and upload recipes in Getting Started. Keep the receipt available after reload, preserve project choice on validation failure and link the persisted result to attributable failure evidence and an authorized release view. Respect profile capabilities and actor permissions.
- **Acceptance** From a clean install, a tester follows one guided recipe to terminal, persisted results and traces the seeded failing case without changing project or losing receipt context. Measure setup completions over all starts, time to first persisted run and time to first attributable diagnosis. Count blocked profiles in the denominator.
- **Test cases** E01-T1 disposable clean-host journey installs, uploads, reloads during pending and verifies persisted counts and evidence. E01-T2 browser covers validation, connection failure, unavailable diagnosis and retry. E01-T3 alternate scoped caller opens the authorized link and confirms access decisions match API scope.
- **Dependencies** TL-O01, TL-U04, TL-C02 and TL-X03.

### TL-E02 · Create an owned triage inbox and actionable quarantine queue

- **Owner and timing** Triage and QA product · Wave 4 pilot.
- **Requirements** Project a single filterable queue from recurrence, assignment, quarantine reviews and linked defects. Show unanswered, working and resolved states, owner, age, source availability and confidence. For quarantine, show reason, observed reruns, expiry and when the selected verdict policy honors it. Preserve deep links and audit history.
- **Acceptance** An authorized team can take ownership, find related recurrence, approve or expire a quarantine and resolve the work item with durable timestamps and scope. Measure median acknowledgment and resolution time, duplicates, ownership coverage, age distribution, expiries and false-green outcomes from adjudication.
- **Test cases** E02-T1 disposable browser journey assigns a repeating failure, refreshes a shared link, and checks durable owner and audit information. E02-T2 approved versus expired quarantine fixtures agree with CLI verdict. E02-T3 missing sources, paginated age order and repeated sync keep one item with clear status.
- **Dependencies** TL-R03, TL-U05 and TL-C01. Coordinate TL-E07 analyst rules with the same queue.

### TL-E03 · Publish one attributable release decision packet

- **Owner and timing** Releases and audit · Wave 3 pilot after decision and contract fixes.
- **Requirements** Publish a versioned envelope with exact scope, policy version, evaluated time, source runs, denominator, unavailable inputs and override rationale where present. Use the same decision reference in UI, CLI, MCP and PR checks. Offer an authorized signed export on configured profiles and preserve the distinction between advisory evidence and an existing verdict.
- **Acceptance** A reviewer can reconstruct the same scoped decision through all supported readers, including incomplete evidence and an override. The configured export verifies its signature and points to source runs. Measure required evidence completeness and reviewer time to reconstruct.
- **Test cases** E03-T1 exact-candidate journey compares UI, mounted REST, installed CLI and registered MCP fields for GO, NO_GO and unevaluated outcomes. E03-T2 opens a recorded override and checks its attributed reason and original decision across consumers. E03-T3 verifies export success, expired references, unauthorized access and a rejected signature fixture.
- **Dependencies** TL-R03, TL-R04, TL-C02, TL-C04 and TL-U07.

### TL-E04 · Pilot grounded AI and requirement review against a baseline

- **Owner and timing** AI QA and requirement owners · Wave 4 gated pilot.
- **Requirements** Track reviewed source excerpt versions, connector freshness and generated case/oracle versions. Stage document intake in one approved project with scoped evidence. Freeze manual, facts-only and AI comparison cohorts, capability holdouts, severe-error rubric, completion floor, time and cost limits. Record all attempted, unmeasured and rejected outputs.
- **Acceptance** The pilot shows source, freshness and exact expected outcomes to a reviewer. Acceptance requires adjudication against the frozen rubric, with complete counts for severe errors, evidence support, unmeasured cases, p95 latency and cost per accepted result. Define target values and reviewer cohort before pilot entry.
- **Test cases** E04-T1 offline fixtures cover source revision changes, stale connectors, unsupported expected outcome and review correction. E04-T2 compares blinded reviewer decisions across all cohort arms, including model or evaluator outage. E04-T3 authorized candidate pilot records acceptance, corrections and source-resolution baseline.
- **Dependencies** TL-A01–A05 and TL-X04. Use existing AI pilot evidence and approval records rather than opening a parallel enablement path.

### TL-E05 · Establish operator-managed self-hosting acceptance

- **Owner and timing** SRE, packaging and support · Wave 3 after shipped release procedures qualify.
- **Requirements** Publish a supported-profile matrix with installer, exact image identity, dependencies and available backup/restore actions. Give operators receipt-based first-run and recovery diagnostics. Record customer-visible reliability measurements from durable events and restore evidence. Agree thresholds independently for each supported profile.
- **Acceptance** A second operator follows the shipped guide on the selected profiles and verifies installed identity, terminal receipt and previous-supported upgrade and rollback. Report first-attempt install outcomes, receipt latency percentiles and drill-measured recovery point and recovery time over all runs.
- **Test cases** E05-T1 clean supported profiles establish exact revision and upload readback. E05-T2 disposable prior-release upgrade and rollback retain evidence and expected digest. E05-T3 captures missing optional dependency feedback and a controlled recovery drill with durable timestamps.
- **Dependencies** TL-O01–O05 and TL-O10. Reuse those fixes as technical gates and treat this story as the operator/customer journey.

### TL-E06 · Measure advisory test-impact and same-commit rerun recommendations

- **Owner and timing** Test Intelligence and CI owners · Wave 4 experiment after stable identity.
- **Requirements** Start with opt-in same-commit rerun suggestions. In shadow, propose impacted tests using versioned change and coverage inputs and explain each recommended case or unknown classification. Run the full required suite in parallel and preserve stable denominators and harness provenance.
- **Acceptance** Every recommendation has reason and exact commit. Missing coverage retains full-suite execution. Compare suggested versus full-suite outcomes on the same commits and report missed required failures, projected CI minutes and explanation coverage before proposing any enforcement.
- **Test cases** E06-T1 shadow records an impacted change, an unproven file mapping and renamed identities with explicit fallback. E06-T2 uses a known required failure outside the recommendation and verifies it is counted as a miss. E06-T3 same-commit flaky reruns retain first and subsequent evidence separately.
- **Dependencies** TL-R01, TL-R02, TL-C01 and TL-E09 for dispatch integration.

### TL-E07 · Turn confirmed feedback into reviewable project rules

- **Owner and timing** Triage and AI · Wave 4 pilot.
- **Requirements** Allow an authorized reviewer to propose and approve a project-scoped deterministic recurrence rule with owner, effective version, evidence, compatible signature, expiry and undo. Show the rule match and evidence before model narrative. Keep historical decisions reproducible.
- **Acceptance** A confirmed applicable recurrence uses the exact reviewed rule. Different evidence for the same test routes to normal review. Scope, version and rollback are auditable. Track reuse and incorrect matches over adjudicated decisions.
- **Test cases** E07-T1 synthetic same-signature and differing-signature failures validate both paths. E07-T2 conflicting rules follow published precedence and scoped approval. E07-T3 rollback prevents new application and retains the original decision's evidence reference.
- **Dependencies** TL-A05, TL-C01 and TL-E02.

### TL-E08 · Link authored test versions to automated execution

- **Owner and timing** Test Management and CI · Wave 4 pilot.
- **Requirements** Add a dry-run import with unmatched queue and reviewed merge/split preview, using versioned canonical identity. Keep manual history, case-version and requirement links and make application scoped, replay-safe and auditable.
- **Acceptance** An authorized reviewer reconciles an authored requirement and case version with native CI execution and release evidence. Ambiguous aliases remain reviewable and distinct cases stay distinct. Track unmatched, reviewed, applied and rejected counts.
- **Test cases** E08-T1 planned case becomes automated and preserves original manual and automated results through the release packet. E08-T2 dry-run previews a genuinely ambiguous match without any writes. E08-T3 approves a reconciliation, repeats the import and confirms stable counts and no loss of references.
- **Dependencies** TL-R02, TL-C01, TL-U01 and TL-E03.

### TL-E09 · Hand off approved reruns to connected CI

- **Owner and timing** Integrations and release engineering · Wave 4 pilot.
- **Requirements** Request a bounded rerun through an approved GitHub Actions or Jenkins connection, scoped to the project, workflow and exact commit. Check current authorization, expose a durable request receipt, reconcile provider status and link returned results. Deduplicate retries, bound provider calls and surface disabled or offline state.
- **Acceptance** Each supported adapter returns traceable acceptance and attaches the matching result after completion. Duplicate deliveries keep one logical request. Missing provider evidence is recorded as pending or terminal failure with a reason. Measure request-to-result time and reconciliation success against all accepted requests.
- **Test cases** E09-T1 provider fixtures prove GitHub Actions and Jenkins request, delayed callback and persisted exact-commit result. E09-T2 tests duplicate delivery, timeout, approved retry and unmatched response without losing the original receipt. E09-T3 verifies revoked or disabled integration yields no outbound dispatch.
- **Dependencies** TL-C02, TL-C04 and exact-source CI evidence in TL-O04. Keep suggestions from TL-E06 advisory during the pilot.

## End-to-end acceptance matrix

All cases below are planned. The authorized release owner chooses the applicable tier and deployment profiles. Use the owning component's regression as well as the durable result oracle where the workflow crosses components.

| Case | Test and fixture | Expected result | Evidence lane |
| --- | --- | --- | --- |
| **E2E-01 · Native result to release** | Run genuine Playwright and TestNG fixtures with distinct sibling/parameter cases, retries and expectations. Upload the native artifacts and run the matching Playwright live fixture. | Producer behavior, durable receipt/case rows, ordered attempts, totals and release inputs agree. Same-scope historical IDs and quarantine read back after migration. | Native producer + disposable runner, extend `TL-INGEST-002` and relevant format obligations. |
| **E2E-02 · Scope and projection** | Seed two projects with matching cases and different approved quarantine. In one project, hold live case projection across terminal status. | Wrong scope is refused. Incomplete projected failure cannot produce a green CLI exit. After release of the barrier, persisted rows, counts and the authoritative verdict agree. | Service-backed queue + installed CLI, extend `TL-SPINE-001` and applicable CLI/LIVE obligations. |
| **E2E-03 · Evidence across clients** | Inspect one evaluated release and one unevaluated or unavailable release through REST, UI, CLI and registered MCP, with distinct actor scopes. | The same decision, release and policy are named for evaluated evidence. Other states are explicit and do not render a release Go. Access and read side effects follow the role contract. | Disposable multi-client journey, `TL-SPINE-001`, `TL-ROLE-001` and `TL-GATE-003`. |
| **E2E-04 · Compare full and retained results** | Compare two complete runs, then remove detail from each side in turn in a retention fixture and restore a comparable control. | Only the complete comparison asserts test transitions. Published rollups carry the scope and provenance. Cached description follows the evidence version. | Service data + browser and actual API. |
| **E2E-05 · Grounded case and AI evaluation** | Freeze source v1, capture citations during generation, change source and final case oracle, and exercise accepted review. Run complete and incomplete evaluation cohorts. | Evidence version attaches to the exact case snapshot. Later sync and edit trigger the expected review state. Sparse scored successes cannot qualify an incomplete cohort. | Synthetic provider + disposable release journey, `TL-TCM-003` and `TL-TCM-004` where applicable. |
| **E2E-06 · Plan and accessible navigation** | Link a 501-case suite with partial results, retry, execute a skipped case with optional evidence, and reload. Navigate key forms and shared tabs using keyboard and screen reader. | Exact durable counts and case version survive retry and reload. Controls provide a consistent keyboard, announcement and retry experience. | Browser CI plus mounted durable plan journey, extend `TL-TCM-001`. |
| **E2E-07 · Queue and provider continuity** | Use a large pending-review fixture, concurrent comments, browser context change and multi-page synthetic GitLab provider. | Cursor traversal stays stable and complete. Scoped UI never labels earlier project results as current, and the 101st milestone and updated state persist. | Mounted integration and browser. |
| **E2E-08 · Shipped install, upgrade and rollback** | Start at a supported public manifest. Run the documented authenticated install or operator upgrade, including stale override and failure-recovery controls. | Installed revision, digests and migration state match the intended manifest. Healthy old build cannot pass. Recovery restores promised records and an exact previous build. | Disposable supported Compose host, release manifests plus shipped-command evidence, `TL-DEPLOY-001` and `TL-DEPLOY-002`. |
| **E2E-09 · Erasure, quiescence and restore** | Seed synthetic subjects, pause a writer, simulate required cache and ledger dependencies becoming unavailable, and restore a controlled backup. | API reports pending while obligations remain. Unverified restoration stays restricted under a configured required policy. Restored evidence matches the authorized subject-control assertions. | Service-backed and disposable backup drill. |
| **E2E-10 · Exact CI evidence** | Delay a main build, run a rapid eligible push set, and compare docs-only, QA-only and mixed events in a dedicated policy test repository. | No candidate uses another SHA's manifest. Expired or missing artifacts do not authorize promotion. Required jobs and intentional skips reconcile to the check actually evaluated by the ruleset. | Workflow fixtures + authorized policy dry run. |
| **E2E-11 · Supported profile and throughput** | Run two comparable passes on the same isolated services, then vary test order and workload mix with degraded storage or provider response. | Unrelated projects make progress within the measured profile budget. Exact counts, restart reconciliation and diagnostic signals remain consistent. Any skipped protection is explicit. | Service-backed repeatability and workload baseline. |

## Product and policy decisions to record

| Decision | Owner | Due before |
| --- | --- | --- |
| Whether a Playwright expected failure counts as satisfied or excluded, and how prior result versions are rendered | QA and Release engineering | TL-R01 acceptance and any history backfill |
| Identity components, aliases and handling of irrecoverable historical ambiguity | Data and ingestion | TL-R02/TL-C01 new-identity writes |
| Minimum planned/scored coverage, required slices, serious error rubric and opt-in approved provider scope | AI evaluation and QA | TL-A01 and any provider pilot |
| Conditions where past correction signatures can carry forward | QA product | TL-A05 default behavior |
| Required backing stores, ledger settings, retention, restore release criteria and evidence access | Privacy, data platform and SRE | TL-O07/TL-O08 profile acceptance |
| Supported deployment/profile and release-window evidence, budget owners, and exception sign-off | Release and SRE | TL-O01 publication and rollout |
| Supported transports, compatible MCP SDK/client versions and package matrix | Platform/SDK | TL-C05 advertised support |
| Scope, metrics and policy exceptions for product experiments | Product and target pilot owner | Any TL-E item used outside shadow or an approved pilot |

## Definition of done

1. The failure or gap is demonstrated on a pinned baseline at the nearest feasible layer, with a healthy neighboring control. Existing evidence is linked where it suffices. Every new behavioral claim is independently observable.
2. Component, mounted and disposable proofs cover the relevant boundaries. The actual candidate and supported profile are recorded. Expected errors, denied actions and interrupted work have observable state and readback.
3. Required checks, release guards and prior callers stay compatible with the approved contract. Migrations, stage ownership and rollback are tested where applicable. Each accepted waiver has an owner, scope, reason, risk and expiry.
4. Operational acceptance records artifact identity, outcome and remaining limits. Archive sanitized logs, JUnit or verification records, evidence IDs and the first-attempt status. An environment block stays visible as open verification.
5. Documentation, contracts and data lineage agree with shipped behavior. Update the review finding with implementation and acceptance evidence only after verification.
