# Observability delivery program

[Maintainer guide](README.md)

This program extends the existing Prometheus, Grafana and OpenTelemetry foundation. Its scope is eight epics, 43 stories and 129 implementation/verification tasks. Story identifiers remain stable across iterations. A completed code change does not establish production acceptance.

## Delivery and change tracking

Use the single `feat/production-observability` branch for this program. Keep changes in signed commits by iteration; validate locally and push a reviewed batch when it is ready. Do not create a branch per story, dispatch workflows for status checks, or remove required CI checks to save Actions usage. Each iteration updates this page with affected stories, behavior, checks, remaining acceptance and commit history.

Implementation baseline: `bc71694ca8fc91af2ab1fd72819e14ea3e66d540` on `main`. The earlier assessment baseline was `74fdb6b0c1c003c6d70350e8b4fa22a6686e1ac7`. Upstream authentication/MFA changes are included.

Status meanings: **Open** is planned; **In progress** has partial implementation; **Verification** has a candidate implementation with local checks and outstanding acceptance. **Complete** requires the whole story, its dependencies and evidence in the claimed deployment profiles. No epic is complete.

## Epic and story register

| Epic | Capability | Iteration sequence |
|---|---|---|
| OBS-E01 | Safe correlated application telemetry | 1: privacy, errors and worker log context. 7: Celery trace propagation and build-scoped MCP HTTP logs. 9: worker and Beat lifecycle, client correlation and MCP tool signals. |
| OBS-E02 | Reliable metric collection | 1: bounded reads, queue coverage and SQL outcomes. 2: producers, exporters and access. 10: queue freshness, worker progress and durable outcomes. 11: site-owned infrastructure exporters. |
| OBS-E03 | Alerting and scheduled detection | 1: low-volume webhook and outcome rules. 3: schedules, discovery and routing. 11: receiver-side heartbeat freshness and outage drills. |
| OBS-E04 | Durable log and trace platform | 4: profile contract, collection, storage and offline package. |
| OBS-E05 | Durable operational and audit evidence | 5: event outbox, replay, audit archive and retention. |
| OBS-E06 | Objectives and capacity | 6: measured journeys, scoped budgets, sampling and capacity. |
| OBS-E07 | DevSecOps and operational rollout gates | 1: scan authorization and semantic rule tests. 7: delivery evidence, security controls and rollout. |
| OBS-E08 | Safe ingestion and worker lifecycle | 1: bounded publication and startup reset. 8: durable upload recovery and process-bound readiness. |

| Story | Outcome | Status |
|---|---|---|
| OBS-E01-S01 | Redact every exported span surface | Verification |
| OBS-E01-S02 | Initialize tracing in every worker and scheduler role | Verification |
| OBS-E01-S03 | Propagate task traces and reset task log context | Verification |
| OBS-E01-S04 | Transmit bounded browser telemetry using actual UTF-8 bytes | Verification |
| OBS-E01-S05 | Preserve backend correlation IDs in MCP and CLI errors | Verification |
| OBS-E01-S06 | Instrument MCP operations without corrupting stdio | Verification |
| OBS-E01-S07 | Preserve correlation and sanitized logs for every unexpected API error | Verification |
| OBS-E02-S01 | Bound dependency collection and expose freshness | Verification |
| OBS-E02-S02 | Monitor every routed queue including agent children | Verification |
| OBS-E02-S03 | Emit real SQLAlchemy pool saturation measurements | Verification |
| OBS-E02-S04 | Wire dependency and host exporters by deployment profile | Verification |
| OBS-E02-S05 | Make authenticated scrapes work in reference profiles | Verification |
| OBS-E02-S06 | Detect durable downstream failure independently of Celery success | Verification |
| OBS-E03-S01 | Make weekly digest alerts reflect actual due work and delivery | Verification |
| OBS-E03-S02 | Detect low-volume terminal webhook failures correctly | Verification |
| OBS-E03-S03 | Deliver routed firing and resolved notifications | Verification |
| OBS-E03-S04 | Observe durable expected-run and last-success state | Verification |
| OBS-E03-S05 | Detect missing targets and required telemetry | Verification |
| OBS-E03-S06 | Detect monitoring and notification path outages independently | Verification |
| OBS-E04-S01 | Define the production telemetry and ownership contract | Verification |
| OBS-E04-S02 | Deploy bounded and secure log/trace collection | Verification |
| OBS-E04-S03 | Provide central log search and working trace-to-log navigation | Verification |
| OBS-E04-S04 | Persist incident traces with explicit small-install and HA options | Verification |
| OBS-E04-S05 | Adapt and verify Kubernetes, K3s and OpenShift monitoring | Verification |
| OBS-E04-S06 | Package offline telemetry and document cloud/BYO adapters | Verification |
| OBS-E05-S01 | Persist failed pipeline event delivery with stable IDs | Verification |
| OBS-E05-S02 | Replay events idempotently and expose fleet health | Verification |
| OBS-E05-S03 | Protect operational audit history and archive integrity | In progress |
| OBS-E05-S04 | Retain security events without deleting SCIM authority evidence | Verification |
| OBS-E06-S01 | Define and emit durable journey success indicators | Verification |
| OBS-E06-S02 | Add scoped error budgets, burn alerts and runbooks | Verification |
| OBS-E06-S03 | Bound metric cardinality and installation scope | Verification |
| OBS-E06-S04 | Measure storage, sampling and resource limits | Verification |
| OBS-E07-S01 | Run semantic telemetry and mounted-configuration checks in CI | Verification |
| OBS-E07-S02 | Verify the full signal path against a disposable stack | Verification |
| OBS-E07-S03 | Add useful application source security analysis | Verification |
| OBS-E07-S04 | Validate infrastructure security policy in CI | Verification |
| OBS-E07-S05 | Run authenticated dynamic security checks in isolation | Verification |
| OBS-E07-S06 | Verify every deployed role and rehearse production handoff | Verification |
| OBS-E07-S07 | Require same-SHA secret-scan success before publication and promotion | Verification |
| OBS-E08-S01 | Keep upload publication off the API event loop | Verification |
| OBS-E08-S02 | Preserve queued batch payloads after ambiguous publication | Verification |
| OBS-E08-S03 | Clear stale worker readiness before replacement startup | Verification |

## Iteration 1: critical correctness and signal foundations

Candidate changes on the shared branch:

| Stories | Change | Remaining acceptance |
|---|---|---|
| OBS-E01-S01 | Every configured trace exporter receives sanitized copies of attributes, events, exception/status text, names, resources, links and scope. Encoded JSON credentials are scrubbed; oversized text is omitted; unsafe spans fail closed. | Review candidate image sinks and configuration before expanding production tracing. |
| OBS-E01-S03 | Worker task hooks bind validated request/correlation headers and canonical task identity, clear every task outcome and preserve caller context during eager execution. | Full producer W3C propagation and prefork process lifecycle evidence remain open. |
| OBS-E01-S04 | Browser error batching uses serialized UTF-8 bytes and bounds messages, stacks, component data, URLs and user agents. | Browser transport acceptance with the candidate build. |
| OBS-E01-S07 | Unexpected core API errors emit one correlated error log and return X-Request-ID while preserving response bodies; pre-routing shared-link paths are sanitized. | Candidate HTTP smoke, with production log access policy. |
| OBS-E02-S01 | Concurrent collectors have finite foreground deadlines and one in-flight read per collector; failed/stale reads expose success, error and freshness signals. | Real dependency outage, cancellation and multiprocess fleet checks. |
| OBS-E02-S02 | Redis queue-depth collection includes agent_children and concurrent reads. | Authoritative routing inventory and queue age/throughput coverage. |
| OBS-E02-S06 | SQL outbox counts, age and status-specific overdue time expose business failures independently of Redis/Celery status. Unknown operation names use a bounded other bucket. Invalid lease state fails collection. | Real PostgreSQL/fleet evidence, historic-table query cost and authorized investigation/replay. |
| OBS-E03-S02 | Webhook ratio uses its actual nonzero attempt rate; namespace/cluster grouping preserves low-volume failures. | Receiver delivery and profile routing are separate stories. |
| OBS-E07-S01 | Semantic Prometheus fixtures cover changed rules; Kubernetes rules are generated from the same source. | Broader configuration, full-signal and CI acceptance remain open. |
| OBS-E07-S07 | Publication and reusable release authorization require successful trusted same-SHA main-push secret-scan evidence, with bounded waiting and failed/missing evidence denied. Main pushes also scan every tracked candidate blob, independently of added history. | Hosted Actions permission/event validation. |
| OBS-E08-S01/S02 | Upload publishing leaves the API event loop through a finite thread pool. Timeouts/cancellation retain capacity until the real publisher ends; ambiguous publication retains payload and polling identity, exposed in documented CORS-readable response headers. | Durable initial-upload reconciliation, orphan cleanup and HTTP retry idempotency remain open. Thread timeouts cannot terminate a running broker call. |
| OBS-E08-S03 | Readiness sentinel is removed at worker startup and shutdown so reused volumes cannot inherit a ready marker after a crash. | Container/prefork crash-and-restart acceptance. |

The new collection and outbox alerts retain target freshness and use maximum values for replicated shared SQL state instead of adding duplicate observations. Future retry deadlines do not alert as overdue. Completed rows are not overdue.

### Verification record

- Focused backend behavioral suites: 371 passed, covering upload admission, accepted-then-error retention, event-loop responsiveness, saturation, cancellation, authorization, worker context/readiness, core errors and metric failure/recovery.
- Trace serialization was exercised with Console JSON and OTLP encoding on Python 3.14.10 / OpenTelemetry SDK 1.45.2 in an isolated temporary process: 68 passed; one Kubernetes-manifest lookup was skipped because the temporary test tree contains no manifests. No live application code or configuration was replaced.
- Frontend error-reporting suite: 18 passed; TypeScript, production build and bundle budget checks passed. Full browser journeys and production deployment acceptance remain open.
- Release authorization uses mocked GitHub evidence tests; no workflow was dispatched or publication performed for this validation.
- Upload publication failure tests also passed in an isolated Python 3.14.10 / Celery 5.7.0 process: 14 passed against fake broker, storage and authorization boundaries. No live uploads were submitted.

The complete candidate-tree scan reads raw Git blobs in bounded batches and verifies their inventory, type, size and hashes before scanning a temporary snapshot. It scans tracked symlink targets as text and rejects unsupported gitlinks. Export attributes, checkout encodings and filters do not change the scanned bytes. Working-tree secrets and untracked files do not enter the snapshot. Existing synthetic credential fixtures use narrow, explained line annotations or exact path/value/detector exceptions; the former broad SDK-vector directory exemption is removed. Regression fixtures check that other credentials in those files still fail.

### Running semantic alert verification

The existing `backend-test` CI job downloads official Prometheus 3.17.0, verifies the reviewed archive SHA-256 before extraction, and runs the source rules and semantic fixtures. It adds no job or matrix. The version matches the reference Compose monitoring profile; update the version and reviewed official checksum together when that profile changes.

With the matching `promtool` installed, run from the repository root:

```sh
cd infra/monitoring/tests
promtool check rules ../prometheus-rules/testlookup-alerts.yml
promtool test rules operational-alerts.yml
```

Fixtures live in `infra/monitoring/tests/`, outside the production `rules/*.yml` mount. They exercise collection failure/freshness and recovery, same-target freshness filtering before shared-SQL `max`, replica/installation separation, retry deadlines and nonterminal states, strict thresholds, quiet/absent webhook traffic, low-volume failure, and recovery. They evaluate synthetic samples and send no notifications. This does not replace target discovery, collector integration or receiver-delivery acceptance. See [Prometheus rule testing](https://prometheus.io/docs/prometheus/latest/configuration/unit_testing_rules/) and the [official 3.16.0 release](https://github.com/prometheus/prometheus/releases/tag/v3.16.0).

### Next iteration dependencies

1. Establish deployment-profile collection, selector, receiver, authentication and retention contracts. Reuse an existing monitoring stack where it meets the contract.
2. Wire missing dependency/pool instruments and scrape authentication; connect all required application targets/rules and exercise an authorized test receiver.
3. Add durable event/replay evidence and scheduled due-state detection. Reconcile retained initial uploads without duplicate publication.
4. Implement persistent logs/traces and fork-safe tracing, then measure journey SLIs, label budgets, capacity and burn-rate rules.
5. Complete all-role signal/security/rollback gates before declaring production readiness.

No production deployment or claim of enterprise readiness is represented by this iteration. Data retention, receivers, SLO targets and platform ownership must be explicit for each supported production profile.

## Iteration 2: reliable metric collection

This iteration builds on `30edfba5` and advances four stories in OBS-E02.

| Story | Change | Remaining acceptance |
|---|---|---|
| OBS-E02-S02 | The API scrape and ingest health use the Celery routing inventory and the configured broker connection. Counts sum all Redis transport priority lists for each logical queue. A failed list produces an unknown depth. | Measure queue age and processing throughput. Verify the backlog and recovery with a stopped child consumer in a disposable fleet. |
| OBS-E02-S03 | API and worker engines emit checked-out connections, pool capacity including overflow, in-flight acquisitions and acquisition outcomes. The alert and dashboard surface the most saturated live process. The Celery parent cleans up live gauges left by hard child exits. See [database pool metrics](../operations/db-pool-metrics.md). | Verify exact fleet counts and pressure against PostgreSQL in a deployment using the candidate image. |
| OBS-E02-S04 | The bounded API collector reads application and broker memory through their actual Redis/Valkey clients. Alerts and dashboards use fresh observations, distinct roles and a separate unlimited-memory signal. | Verify host and datastore exporters for each production profile and provider. See [dependency metrics](../operations/dependency-metrics.md). |
| OBS-E02-S05 | An optional Compose overlay mounts separate backend and Prometheus credential files. The Kubernetes component and PodMonitor use a namespace-local Secret. Rejected requests bypass dependency collection. | Exercise rotation and recovery in a deployed reference profile with the production selector, secret manager and network policy. See [Compose](../operations/deploy-compose.md#authenticate-the-api-scrape) and [Kubernetes](../operations/deploy-kubernetes.md#authenticate-the-api-scrape). |

Prometheus 3.16 scraped actual samples from an isolated candidate API, received 401 on a token mismatch and resumed scraping after rotation. The source and release Compose configurations and the K3s and OpenShift manifests rendered with the expected targets and mounts. The existing backend CI job checks the two mounted Prometheus configurations and runs all semantic rule fixtures using its checksum-verified binary.

The focused suite passed 354 tests with the repository-pinned metrics dependencies. Two PostgreSQL cases require a disposable database and run in the existing integration job. Promtool validated 39 rules and 19 semantic fixture groups. In a separate Linux process test, removing the gauge from a killed child preserved the live child's gauge and both counters.

## Iteration 3: alerting and scheduled detection

This iteration builds on `a84edf88`. It extends the existing profile monitoring and alert evaluation without adding a CI job.

| Story | Change | Remaining acceptance |
|---|---|---|
| OBS-E03-S01 | The digest claim records its unresolved slot, and the worker tracks generation, skipped work, provider success and ambiguous completion separately. The weekly alerts cover real subscription due dates and ignore inactive or paused subscriptions. | Apply migration 0262 and demonstrate failure, overdue detection and delivery recovery using isolated subscriptions. |
| OBS-E03-S03 | The optional Compose Alertmanager profile uses pinned images, private mounts, and explicitly configured HTTPS incident and watchdog receivers. An existing Kubernetes Alertmanager can reuse the contract. | Verify deployed mounts and receiver routing, finish rule ownership, and perform an on-call handoff. Every rule now links to a runbook ([alert runbooks](../operations/alert-runbooks.md)). See [alert routing](../operations/alert-routing.md). |
| OBS-E03-S04 | Beat stamps the UTC slot into nightly messages. Workers persist attempts and successful outcomes in a shared SQL table. Rules alert on missed enabled deadlines across worker replacements. | Apply migration 0261 and exercise missed dispatch and recovery in a deployment. See [scheduled maintenance](../operations/scheduled-maintenance.md). |
| OBS-E03-S05 | Compose and Kubernetes declare expected scrape roles independently of discovery. Rules detect missing roles and missing required series while accepting a surviving healthy rollout replica. | Confirm the site's Operator selectors, apply its inventory, and demonstrate loss and recovery in a disposable deployment. See [telemetry contract](../operations/telemetry-contract.md). |
| OBS-E03-S06 | The watchdog has a dedicated receiver route. Optional Alertmanager metrics expose delivery and notification path failures. | Configure an external service to page when the heartbeat stops, and verify it during Prometheus or Alertmanager outages. |

Prometheus 3.16 and Alertmanager 0.35.1 delivered firing and resolved payloads to a disposable TLS receiver. The test exercised grouped replicas, deduplication, silence, inhibition, watchdog cadence and provider retry. The rule fixtures cover missed schedules, receiver availability, disappearing roles and required series. Both migrations were rendered forward and backward for PostgreSQL. The disposable PostgreSQL concurrency case is part of the existing integration job.

The focused backend suite passed 406 tests and skipped the case that requires a disposable PostgreSQL instance. All 40 Prometheus semantic scenarios passed. Compose and Operator manifests were rendered, and no production receivers were contacted.

## Iteration 4: durable log and trace collection

This iteration builds on `be88915c`. The app keeps its normal stdout logs and Prometheus scrapes. An opt-in profile exports selected operational records and API traces.

| Story | Change | Remaining acceptance |
|---|---|---|
| OBS-E04-S01 | The [profile and ownership contract](../operations/durable-telemetry.md) defines installation boundaries, retention, capacity and fault drills across Compose and managed deployments. | Assign site owners and validate retention, storage sizing, residency and receiver routing with the deployment team. |
| OBS-E04-S02 | Collector ingress accepts the TestLookup service, rebuilds bounded log records and stores two finite, persistent exporter queues. Prometheus observes queue pressure and refusals. | Measure the actual full-stack failure window, pre-collector loss and capacity under site traffic. |
| OBS-E04-S03 | Persistent Loki indexes three resource labels. API, Celery and MCP use a structured projection with hashed request or task IDs. Grafana queries Loki and can open a known Jaeger trace. | Run an authorized access drill and measure retention expiry, disk use and incident readback in the deployed profile. |
| OBS-E04-S04 | Jaeger 2.23 uses synchronous Badger storage with a 72-hour TTL. Grafana can read traces by ID through the v3 API, and native Jaeger handles service and operation search. | Validate filesystem sizing, private UI access and the chosen HA storage path at each site. |
| OBS-E04-S05 | Kubernetes, K3s and OpenShift render optional mTLS client adapters for a site-operated gateway. | Verify workload admission, certificate rotation, monitoring selection and persistent readback in disposable platform-matched clusters. |
| OBS-E04-S06 | The image manifest and third-party scan track every durable reference image. The optional offline bundle records exact pins and aliases for all components and lists Grafana and Loki as operator-supplied prerequisites. | Exercise image import and the full stack with outbound internet blocked. |

Disposable native runs covered queue overflow, retry exhaustion and recovery after collector restart, plus forced Loki and Jaeger restarts. Grafana returned matching trace and log IDs using the pinned datasource versions. The Kubernetes adapters were rendered locally. The Compose stack's runtime networking, actual site gateways and disconnected operation still need deployment-level evidence.

## Iteration 5: durable operational and audit evidence

This iteration builds on `25fcc0c9`. Pipeline event health comes from shared SQL state, and the timeline includes accepted events while MongoDB delivery is pending.

| Story | Change | Remaining acceptance |
|---|---|---|
| OBS-E05-S01 | Migration 0263 adds a bounded project-scoped outbox. Committed stage, review, action and agent ledger changes can stage their audit intent in the source transaction. Rollback removes uncommitted intent, and the schema downgrade protects unresolved events. | Measure admission contention, throughput and full-queue behavior with the site's normal traffic and retention policy. |
| OBS-E05-S02 | A leased Celery relay materializes each stable ID once in MongoDB. Shared health exposes safe failed references and QA leads can request a project-scoped retry. Alerts cover backlog, capacity, failed delivery and admission refusal. History exports require delivered events in the selected pipelines. | Verify receipt recovery and notification delivery in a deployed fleet under controlled failure. See [pipeline event delivery](../operations/pipeline-event-delivery.md). |
| OBS-E05-S03 | An operator custody command seals and verifies archives with an independent key. The optional S3 publisher uses a conditional create and checks Object Lock, hold, encryption and checksum receipts. | Provision independent IAM and storage, test denied mutation and hold or deletion actions, and agree which source exports meet site evidence requirements. See [audit archive custody](../operations/audit-archive-custody.md). |
| OBS-E05-S04 | An admin-approved identity policy expires selected routine, successful events in bounded batches. Instance holds pause cleanup and SCIM authority rows remain available for supported authorization paths. | Confirm site defaults, approvals, window and retention behavior with the identity owner. See [identity event retention](../operations/identity-event-retention.md). |

Disposable PostgreSQL and MongoDB tests exercised competing producers and claims, the purge fence, and a retry following a lost receipt. The same event remained a single MongoDB document. Migration 0263 was applied and rolled back in a disposable schema. A downgrade with pending evidence was refused. A PostgreSQL identity test observed hold and purge transactions from independent sessions and verified the resulting audit receipts. Archive tests used synthetic records and provider fixtures.

## Iteration 6 — service objectives and telemetry capacity

This iteration builds on `58fe721e`. It introduces measurements and proposed objectives that installation owners can review before enabling alerts.

| Story | Change | Remaining acceptance |
|---|---|---|
| OBS-E06-S01 | Six core GET operations emit opt-in completion and latency counters. A bounded SQL collector includes late, failed, degraded and never-completed work in retained downstream, live materialization and AI cohorts. Migration 0264 indexes the acceptance timestamp on each source table. [Journey measurement contracts](../operations/journey-slis.md). | Run authenticated synthetic journeys through the ingress and measure database cost at retention scale. Complete durable denominators for upload acceptance, raw live events, scheduled history and verified restores require source evidence. |
| OBS-E06-S02 | An optional Compose and Operator profile records scoped error budgets, evaluates multiwindow burn and distinguishes quiet traffic from incomplete data. Adoption requires a declared owner and scope. [API objectives](../operations/api-objectives.md). | Approve site targets and routing, verify rule cost and full-window coverage, and exercise operational firing and resolution. |
| OBS-E06-S03 | Project and workflow detail remains in the application stores. Operational metrics use bounded case lifecycle, workflow stage, task and queue labels. Scoped queries preserve installation and deployment identity. [Metric cardinality](../operations/metric-cardinality.md). | Attach stable scrape identity before combining installations, update site dashboards that read retired families and measure rollout series churn. |
| OBS-E06-S04 | A disposable workload measures Collector admission and delivery, store readback, Prometheus head series, CPU, RSS and logical bytes. Compose supports an explicit parent-based trace sampling ratio. [Telemetry capacity](../operations/telemetry-capacity.md). | Run a sustained application workload with platform quotas, realistic report sizes and retention compaction. Verify disk, query and alert behavior at site traffic. |

The native reference stack delivered 4,096 logs with each sample policy. The 10% trace profile used 56% fewer OTLP bytes. Full destination outages filled both 32 MiB queues, returned bounded refusals and incremented per-signal failure counters. The disposable PostgreSQL workload verified a stable retry denominator, late recovery, and indexed plans against 20,000 older rows per source. Migration 0264 upgraded, repeated and downgraded in the disposable schema. Prometheus fixtures exercised role turnover, installation isolation, quiet and missing data, burn recovery and the 30-day coverage boundary. Source and release Compose configurations rendered with objectives, authenticated scrapes, alerting and durable telemetry together.

## Iteration 7 — delivery security and rollout evidence

This iteration builds on `849323c9` and uses the existing backend and release verification workflows.

| Story | Change | Remaining acceptance |
|---|---|---|
| OBS-E07-S01 | The backend job checks the complete mounted Prometheus inventory alongside the native rule engine. Fixtures reject missing rule files, missing groups and invalid expressions. | Observe the hosted check on the new candidate. |
| OBS-E07-S02 | The disposable signal gate uses registered queue-delivery receipts, exact counter deltas, durable downstream completion and correlated API and worker telemetry. The monitored profile binds its evidence to immutable images and explicit installation identity. [Release signal gate](../operations/release-signal-gate.md). | Run the complete gate against verified candidate images, then confirm firing and resolved delivery through the site's authorized receiver. |
| OBS-E07-S03 | The hosted repository already runs CodeQL for Python and JavaScript/TypeScript. The existing required backend job adds a pinned, SHA-bound source policy for TLS verification and safe YAML loading. | Review any separately proposed repository rule for CodeQL alert severity. [Security control acceptance](../operations/security-control-acceptance.md). |
| OBS-E07-S04 | The rendered infrastructure gate exercises 27 reference profiles. It rejects seeded operational exposure and privilege violations in every render. [Infrastructure policy](../operations/infrastructure-policy.md). | Verify site overlays, admission policy, actual network enforcement and any provider-specific policy. |
| OBS-E07-S05 | The isolated release campaign checks authenticated identity, benign viewer denial, authorized access and browser response policy. Its output includes bounded control results tied to the candidate. | Exercise the case against a verified deployed candidate. |
| OBS-E07-S06 | The development workflow pins all three app images, observes every application deployment and resolves runtime image identity from the candidate's OCI descriptors. K3s also embeds build provenance in its MCP image. [Release assurance](../operations/release-assurance.md). | Rehearse candidate rollout, scheduled work, alert delivery, privacy, capacity, rollback and isolated restore in the selected deployment. |
| OBS-E07-S07 | The published main SHA passed the existing independent secret-scan verifier. Active main rules require the Gitleaks check, and local fixtures cover absent, pending, failed and unrelated evidence. | Verify the hosted check and release authorization on the new candidate. |

Two native workers consumed the existing delivery probe through a disposable Valkey broker. With the locked Celery and OpenTelemetry versions, both emitted a span with the supplied parent and an operational log with the matching trace, span and hashed task ID. Native Prometheus and Alertmanager delivered firing and resolved notifications to a separate disposable TLS receiver. The homelab role inventory was read-only.

## Iteration 8 — safe ingestion and worker replacement

This iteration builds on `a025d087`. Upload recovery now uses an immutable task and run identity backed by a PostgreSQL receipt. Worker probes verify the current parent generation in the operating system.

| Story | Change | Remaining acceptance |
|---|---|---|
| OBS-E08-S01 | Both upload handlers publish through four bounded off-loop slots with a three-second foreground wait. Dedicated Redis publication connections have two-second socket deadlines and disable automatic publish retries. The HTTP liveness route answered during a blocked publisher in each format. | Measure upload and unrelated API latency at site traffic while the broker is degraded. |
| OBS-E08-S02 | Migration 0265 persists a receipt before object staging. An optional key reuses the same task and run. Workers serialize consumers for that receipt and persist the terminal outcome before queued-payload cleanup. The CLI and browser poll the original receipt after an ambiguous response. Project reset refuses while accepted work can still create runs. [Upload recovery](../operations/upload-dispatch-recovery.md), [client recovery](../operations/upload-client-recovery.md). | Roll out the schema and ingestion workers before the API, verify the selected object provider's failure behavior, and measure the rollout workload. |
| OBS-E08-S03 | Worker entrypoints clear stale markers and metric files before importing Celery. The lightweight probe checks the current Linux parent identity and its ready generation, and warm shutdown removes worker readiness while the parent drains. [Worker readiness](../operations/worker-readiness.md). | Verify container replacement and readiness through the orchestrator in the selected deployment. |

The publisher retains its slot until the underlying synchronous call returns. The receipt gives operators a stable recovery identity when delivery confirmation is lost, with an explicit retry after diagnosis. The probe uses local process state in place of a broker inspection on each readiness check. [Python executor cancellation](https://docs.python.org/3.14/library/concurrent.futures.html), [Celery publication and retries](https://docs.celeryq.dev/en/main/userguide/calling.html#message-sending-retry), [transactional outbox considerations](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html), [Kubernetes probe behavior](https://kubernetes.io/docs/concepts/workloads/pods/probes/).

The disposable PostgreSQL 16.15 database ran the full migration chain, then downgraded and reapplied 0265. Downgrade refused pending receipts and terminal receipts with outstanding cleanup. A real scoped API key submitted JSON and JUnit through the API, a pinned Valkey broker and a Celery worker. Controlled loss of publish confirmation and a failure before send both recovered under the original receipts. Independent reads found two runs, three persisted test cases and no remaining queued payloads. The worker used the shipped two-connection budget. With the shipped API pool and a held storage write, three parallel uploads received a retryable refusal before reservation and the liveness route responded.

On Linux, the prefork consumer initially failed to connect to the unavailable broker and remained live and unready. It became ready after isolated Valkey started, processed work, and cleared readiness while draining. The retained-volume fixture also verified that a forced process exit could leave an old marker while its replacement rejected it and preserved its own metric files. The 27 reference Compose and Kubernetes profiles rendered with their queues, processes and security policies intact.

## Iteration 9 — correlated worker and MCP operations

This iteration builds on `69f4d4f6`. It completes the remaining local implementation of OBS-E01 on the shared delivery branch.

| Story | Change | Remaining acceptance |
|---|---|---|
| OBS-E01-S02 | Both worker roles initialize tracing in prefork children. Standalone Beat initializes before its first publication. Tracing drains within a process-local deadline on warm replacement. The opt-in Compose and Kubernetes profiles route these roles to the private collector. [Worker and Beat tracing](../operations/worker-tracing.md). | Verify admission, mTLS identity and collector delivery under candidate rollout. |
| OBS-E01-S03 | Celery gives publication and task execution separate spans and carries the validated parent through Beat, dispatch and retries. Task context is restored after each outcome. Broker publishing suppresses Redis command instrumentation to keep the task body out of spans. | Run the candidate signal gate with the selected worker deployment and scheduled work. |
| OBS-E01-S05 | The CLI and MCP preserve a bounded, validated backend request ID on HTTP errors. A normal MCP tool call retains it through the SDK's anticipated-error handling. Existing command exit codes and no-ID response shapes are preserved. | Correlate an error from each enabled client with the API log store in the selected installation. [CLI diagnostics](../../cli/README.md), [MCP diagnostics](../../mcp/README.md). |
| OBS-E01-S06 | One MCP middleware projects duration and completion counts, fixed spans, and bounded tool events in stdio and SSE. Stdout remains JSON-RPC in stdio. The collector admits these two metric families and Prometheus scrapes them over its private network. [Collector contract](../operations/telemetry-collector.md#mcp-tool-metrics). | Verify workload volume, replica overlap, mounted permissions and store queries against the deployed candidate. |

The existing authorization gate now accounts for the previously added instance-wide identity retention paths and project-bound replay route. The path exception checks the identity retention module, exact method and template, and the actual administrator role floor. Project holds retain their scoped authorization checks.

A disposable Linux test joined standalone Beat publications and retries to seven consumers across three recycled prefork children. It verified payload exclusion, normal interpreter-exit flushing and bounded shutdown with a stalled telemetry sink. The fixture ran current source modules on the pinned runtime with an isolated Valkey broker. The native MCP 2.3.0 stdio process sent a success and an upstream 503 through the pinned Collector and Prometheus. It preserved the upstream error ID in JSON-RPC and the parent trace across both log and span pairs. The scrape recorded separate success and request-error outcomes with no raw payload or request ID. Loopback SSE clients retained their individual backend principals.

The locked MCP suite passed 1,223 tests. Focused backend tracing and wire-contract tests passed 184 cases. Promtool validated the complete mounted inventory of 108 rules, and Collector, Loki and Jaeger readback passed in disposable processes. The CLI suite outside the existing Windows Rich color tests passed 655 cases with two skips. The four baseline color assertions still failed on Windows.

## Iteration 10 — broker backlog and child-worker progress

This iteration builds on `2fe65c27`. It adds freshness to queue depth and worker-observed wait and verifies the distinction between task success and durable outcomes.

| Story | Change | Remaining acceptance |
|---|---|---|
| OBS-E02-S02 | The API records a separate successful-observation time for each logical queue. Prometheus excludes stale and failed queue reads, keeps installation scope and detects a positive child backlog with missing targets or no worker progress. The overview dashboard shows fresh pending deliveries, task wait and completed attempts. [Celery queue monitoring](../operations/celery-queue-monitoring.md). | Verify scraper selection, representative queue delays and alert thresholds on the selected deployment. Exact oldest broker age needs a per-delivery timestamp source. The size-only broker reader reports sustained pending work and worker-observed wait. |
| OBS-E02-S06 | A native PostgreSQL test verifies that Celery `SUCCESS` can coexist with two terminal SQL failures and an empty native Valkey broker. The authorized service replay changes one row to completed and repeated deliveries have one durable effect. An expired never-started slot reports overdue while a future attempt stays within its configured delay. | Measure collection cost and replay safeguards against the selected PostgreSQL deployment. Verify site runbooks and alert routing through authorized receivers. |

Queue metrics keep application payloads out of observation. The worker records a fresh publication stamp for each attempt, excludes intentional scheduled delay and reports starts without usable timing separately. Completion rates come from the existing runtime histogram. The deployed Prometheus alerts use both target reachability and actual worker observations, including old messages during a rolling upgrade.

A disposable worker stayed scrapeable with its child subscription cancelled. Three deliveries across priority lists remained pending. A denied read invalidated only that queue's observation. Restoring the subscription completed the same three deliveries, recorded two usable wait observations and one legacy start without a stamp, and drained the queue. Prometheus tests use the production rules and cover scope, stale samples, scrape loss and recovery. The native PostgreSQL suite now runs in the existing integration job with a dedicated empty broker database. This adds no workflow job.

## Iteration 11 — infrastructure exporters and independent heartbeat detection

This iteration builds on `c17347a4`. It adds an opt-in scrape profile for site-managed exporters and verifies freshness-based monitoring outage detection.

| Story | Change | Remaining acceptance |
|---|---|---|
| OBS-E02-S04 | A bounded offline generator creates mutually authenticated scrapes and an independent expected-target inventory for host and PostgreSQL exporters. Compose mounts the generated files. The Operator uses its existing additional scrape configuration and rule selectors. Rules distinguish target loss, missing signals and a reachable exporter reporting database failure. The overview dashboard uses stable site aliases. [Infrastructure exporters](../operations/infrastructure-exporters.md). | Approve the selected agents, site ingress, network trust, credentials, selector and instance inventory. Verify the actual Linux root, datastore volumes, backups and deployment-specific capacity separately. |
| OBS-E03-S06 | The Watchdog adds its source evaluation time to the authenticated firing payload. The receiver can distinguish a newer evaluation from an Alertmanager repeat. The disposable test observes Prometheus and Alertmanager loss independently and restores health after each restart. [Alert delivery and recovery notifications](../operations/alert-routing.md). | Enroll the approved external receiver, prove placement outside the monitored failure domain, measure actual deadlines and verify escalation and recovery with the responsible on-call team. |
| OBS-E05-S03 | Local custody, signing, tamper and hold checks were rerun with stubbed provider actions. | Verify deployed source database and audit-role separation, source completeness, independent IAM and KMS authority, provider retention and legal-hold controls, and restore evidence. |

The verified native Linux node exporter exposed filesystem and OOM signals and rejected a client without a certificate. Disabling its filesystem collector kept transport healthy while required series disappeared. A verified native PostgreSQL exporter on a disposable PostgreSQL 16.15 database used a restricted monitor account, which could read the configured connection ceiling and was denied product-table reads. Stopping the database kept the exporter reachable with `pg_up=0`. Restart restored `pg_up=1` and the capacity series. The Prometheus transport fixture separately verified the generated filters, scope, certificate identity and redirect controls.

The pinned Alertmanager sent `endsAt` with a zero value on firing webhooks and delivered four copies of the last heartbeat after Prometheus stopped. Freshness-based detection fired after 2.500 seconds in the shortened fixture. Arrival-only detection took 4.094 seconds. Stopping Alertmanager while Prometheus stayed ready triggered the receiver in 2.516 seconds. Both restarts produced fresh source timestamps. These intervals are fixture measurements. The site's receiver, alert delivery and detection window still require acceptance.

The regression sweep reproduced an early Celery signal freezing the metric label inventory before the application task modules loaded. Six monitored task counters lost their names. The worker now loads its configured task modules before freezing the existing capped registry. Fresh-process and import-order tests cover the correction.

## Acceptance evidence, 1 January 2027

This is the first acceptance pass outside fixtures. It reads hosted checks on `main` and a running three-node K3s homelab deployment. Every homelab step was read-only: Prometheus and Alertmanager queries, pod listings and `SELECT` statements. No story moves to Complete. The homelab is one installation with demonstration data, no site owners and no notification receiver.

### Hosted checks on `main` at `cae60c5a8`

| Story | Observed | Still open |
|---|---|---|
| OBS-E07-S01 | The required backend job passed. Its promtool step verified the archive checksum and reported the mounted inventory of 11 groups and 70 rules, and ran the semantic fixtures. | Nothing hosted. |
| OBS-E07-S07 | `Security — Secret scan (gitleaks)` and `Security — Require exact-SHA main secret scan` both passed on this commit. The active `NoDirectMerge` ruleset lists the gitleaks check among its six required checks. | Release authorization was not exercised: no release workflow was started for this pass. |
| OBS-E07-S03 | CodeQL analysis passed for Python and JavaScript/TypeScript on this commit, and the source policy step passed in the backend job. | The proposed severity rule is a repository owner decision. |

### Homelab, build `56cd83025`

The deployment ran a build 63 commits behind `main`, so it holds none of the changes merged after trace tail sampling. It has an Operator-managed Prometheus and Alertmanager, two PodMonitors and two PrometheusRules for TestLookup.

| Story | Observed | Still open |
|---|---|---|
| OBS-E03-S05 | Prometheus selected all 10 application targets (2 API, 8 worker) and reported each healthy. It loaded 10 TestLookup rule groups holding 69 rules, every one evaluating without error. | Loss and recovery of a role was not exercised. |
| OBS-E03-S05, OBS-E02-S02 | **Defect found.** `TestLookupRequiredTelemetryMissing` (signal `metric_registry`) was firing for three healthy workers: both `worker-critical` replicas and `worker-children`. Each had run no task in the 12 hours since it started, its metric directory was empty and its metrics port answered with zero bytes. The metric module was imported only by the first task's outcome hook. `main` fixed the same defect independently while this pass ran (#1026): the worker's metrics server imports the module when it starts. | The rollout below confirmed a candidate fix from this pass. The second rollout below confirmed the fix on `main`. |
| OBS-E02-S06 | `TestLookupDownstreamOutboxFailed` was firing for two operations. The outbox table holds 5 failed rows (2 `agent_pipeline` from September, 3 `ai_summary_notifications` from November) beside 1,131 completed ones, while every worker target was healthy. The alert therefore reports durable failure independently of Celery, on real data. | The rows are old residue. Replaying or closing them writes to the database and is the owner's decision. Collection cost was not measured. |
| OBS-E02-S03 | Pool series (`sqlalchemy_pool_checked_out`, `_capacity`, `_acquiring`, acquisition outcomes) are scraped from API and worker targets. | Exact fleet counts under pressure were not exercised. |
| OBS-E03-S04 | The nightly job series (`testlookup_nightly_job_enabled`, last attempt, last success) are present. No missed-schedule alert was firing. | A missed dispatch and its recovery were not exercised. |
| OBS-E03-S03, OBS-E03-S06 | Alertmanager held all 10 firing TestLookup alerts, including the Watchdog. Its only receiver is `null`, so none of them reached a person or an external heartbeat service. | A receiver and an external heartbeat service must be chosen by the owner before delivery can be accepted. |

Two other alerts were firing on demonstration data and are working as written: a dead-letter store that is not empty, and an AI report awaiting review for about seven days.

### Homelab rollout of a candidate worker fix, build `f5437aba0`

This pass wrote its own fix, in which each task child imports the metric module when it starts, before it was known that `main` had fixed the defect in the parent process (#1026). The candidate was withdrawn in favour of the fix on `main`, so build `f5437aba0` is not a commit of `main`. The owner approved one rollout of that candidate, built from a clean worktree with the cluster deploy script. The script exited 0, ran migration `0321 -> 0322`, and the version endpoint then reported revision `f5437aba0`. All 15 deployments reached their replica counts and no pod was outside `Running`.

| Story | Observed | Still open |
|---|---|---|
| OBS-E03-S05, OBS-E02-S02 | About four minutes after the pods started, and before the idle workers had run a task, Prometheus held `testlookup_finalize_step_failures_total{step="suite_sync"}` for all 9 scraped application pods (2 API, 7 worker), including both `worker-critical` replicas and `worker-children`. `TestLookupRequiredTelemetryMissing` had no pending or firing instance. | This shows the alert clears once idle workers publish their zero values. It does not verify the fix on `main`, which needs a rollout of a `main` commit. Loss and recovery of a role was not exercised. |
| OBS-E07-S06 | A forward rollout completed with the served revision proven from the version endpoint. | Rollback and restore were not exercised. |

The rollout applies the application only. The cluster's TestLookup rules stayed at 10 groups and 69 rules, all healthy, while `main` carries 11 groups and 70 rules, so the monitoring rules on the cluster are one group behind. The outbox, dead-letter and Watchdog alerts kept firing as before. The stale-review alert was not firing at this check, which followed a restart and does not show that it resolved.

### Homelab rollout of `main`, build `008702158`

The owner approved a second rollout, of `main` itself, so that the deployment carries the fix from #1026 and no withdrawn code. The script exited 0 and the version endpoint reported revision `008702158`. All 15 deployments reached their replica counts and no pod was outside `Running`. The API, `worker-critical` and `worker-ingestion` now run one replica each where they ran two: `main` lowered the idle size (#1005) and each autoscaler has a minimum of one.

| Story | Observed | Still open |
|---|---|---|
| OBS-E03-S05, OBS-E02-S02 | About four minutes after the pods started, Prometheus held `testlookup_finalize_step_failures_total{step="suite_sync"}` for all 6 scraped application pods (1 API, 5 worker), including `worker-critical` and `worker-children`. `TestLookupRequiredTelemetryMissing` had no pending or firing instance. | Loss and recovery of a role was not exercised. |
| OBS-E07-S06 | A second forward rollout completed with the served revision proven from the version endpoint. | Rollback and restore were not exercised. |

At this check only the Watchdog was firing and the stale-review alert was pending. The outbox and dead-letter alerts seen before had no instance yet, minutes after a restart, which does not show that their causes are gone.

### Not reachable in this pass

- **Disposable signal gate (OBS-E07-S02, OBS-E01-S02, OBS-E01-S03).** The harness needs private bridge networks, which the local Podman machine cannot create. Its last recorded hosted pass was on build `d07311334` on 21 December 2026. A pass on a current candidate needs one hosted `release-e2e` run with `tier=regression` and `verify_signals=true`.
- **Durable logs and traces (OBS-E04).** The homelab runs no Collector, Loki or Jaeger, so central search, retention and disconnected operation have no deployed evidence.
- **Candidate rollout, rollback and restore (OBS-E07-S06, OBS-E08-S02, OBS-E08-S03).** These change the deployment and wait for the owner's approval of each step.
- **Site decisions.** Owners, targets, retention approvals, archive IAM and legal hold (OBS-E04-S01, OBS-E05-S03, OBS-E05-S04, OBS-E06-S02, OBS-E02-S04) are unchanged.
