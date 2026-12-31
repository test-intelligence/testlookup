# Observability — metrics, traces, decisions

> Companion to [README.md](./README.md). How you see inside TestLookup: the
> Prometheus/Grafana stack, OTEL tracing, structured logs, and the layer that's
> unusual here — **agent decision logs**, which make the AI pipeline's choices
> as observable as its latencies. Verified against the implementation
> 2026-09-15.

## 1. The three signals plus one

| Signal | Where it comes from | Where it goes |
|---|---|---|
| **Metrics** | `core/metrics.py` (prometheus_client) | Prometheus → Grafana (`infra/monitoring`) |
| **Traces** | `core/tracing.py` (OTEL SDK) | OTLP HTTP → Jaeger or any OTEL collector |
| **Logs** | `structlog` (JSON, kwargs-only) | stdout → your log pipeline |
| **Decisions** | `BaseAgent.log_decision` | `agent_stage_results.decision_log` + OTEL span events + the Decision Trail UI |

## 2. Metrics (`core/metrics.py`)

Domain-shaped Prometheus instruments rather than generic middleware-only
metrics: ingestion (`ingestion_runs_total`, `ingestion_test_cases_total`,
`ingestion_duration_seconds`), uploads (`uploads_total`,
`upload_failures_total`, `upload_processing_seconds`), and the AI layer
(`ai_analyses_total`, …) — so dashboards speak the product's language
("analyses per mode", not just "requests per route").

The compose sidecar stack (`docker-compose.monitoring.yml` +
`infra/monitoring/`) ships `prometheus.yml` scrape config, provisioned
**Grafana dashboards**, and **alert rules** (`prometheus-rules/testlookup-alerts.yml`)
— alerts are versioned artifacts in the repo, not console-configured state.

The web app's own errors and web vitals are counted too
(`testlookup_frontend_*`, from `routers/observability.py`) and have their own
dashboard; the route needs no sign-in, so no alert reads them. See
[browser telemetry](../docs/operations/browser-telemetry.md).

### 2a. LLM endpoint circuit breakers

`BudgetedLLM` checks a Redis-backed breaker immediately before provider
admission. State is isolated by the lowercase provider and a normalized base
URL; Redis keys and metric labels carry a stable endpoint digest rather than
the URL itself. Five consecutive availability failures open that endpoint for
120 seconds. One worker then receives a 30-second half-open probe lease; a
successful call closes the circuit and resets its failure sequence.

An open circuit raises before the monthly-cost reservation and cluster
semaphore, so summary and analysis callers enter their deterministic fallback
without waiting on a provider timeout. Authentication, validation, and other
non-availability errors do not count. A Redis bookkeeping failure is logged
and allows the provider call because the breaker store is not the inference
service.

The metrics are:

- `testlookup_llm_circuit_breaker_trips_total`, incremented once per transition
  to open; and
- `testlookup_llm_circuit_breaker_state{provider,endpoint}`, where closed is
  `0`, half-open is `0.5`, and open is `1`.

### 2b. Agent operational invariants

The `/metrics` scrape refreshes three gauges directly from PostgreSQL and
Redis, so quiet deployments still expose current state:

- `testlookup_agent_in_progress_overdue_seconds` is zero through the configured
  `AI_PIPELINE_DEADLINE_SECONDS` plus `AGENT_PIPELINE_ALERT_GRACE_SECONDS`, then
  reports the oldest run's overrun;
- `testlookup_agent_dlq_depth` totals the `persist_live_session` list and the
  shared Celery/live-event dead-letter stream; and
- `testlookup_pending_review_oldest_age_seconds` reports the oldest open
  agent-review age.

The versioned Prometheus rules alert at any deadline overrun, any DLQ entry,
and a pending review older than 24 hours. Operators can inspect both Redis DLQ
stores at `GET /api/v1/admin/dlq`; `POST /api/v1/admin/dlq/{id}/replay` accepts
only the allowlisted Celery task shapes written by the application.

### 2c. Logical Celery queue depths

`worker/queue_inventory.py` defines the five base queues (`critical`,
`ingestion`, `ai_analysis`, `agent_children`, `default`) and appends the
configured ingestion shards. Celery declarations/routes, `/health/ingestion`
and scrape collection share that inventory. Deployment worker `-Q`
subscriptions still require profile-specific verification; declaring a queue
does not establish that an active worker consumes it.

`celery_queue_length{queue_name}` and the health response's existing `queues`
map count broker-pending messages across **every Redis priority bin**, using
the configured broker URL, separator, priority steps and global key prefix.
The standard Redis transport uses four lists per logical queue; reading only
the unsuffixed list misses nonzero-priority work. Collection uses one
nontransactional read pipeline. A failed bin makes that logical queue unknown
(`null` in health), preserves other readable queues, and fails the scrape
collector's success/freshness contract. Retained metric values must be read
with `testlookup_metric_collection_success{collector="queues"}` and collection
freshness; they are not a current measurement after a failed read.

The health endpoint's `status`, `redis_reachable` and memory/admission fields
retain their existing meaning: **application admission Redis**. Queue counts
refer to the separately configured broker; an `ok` admission status does not
make a `null` queue count healthy. No new response fields are introduced.
Pipeline work is linear in the declared inventory: with default priorities,
`4 * (5 + LIVE_INGEST_SHARD_COUNT)` length reads. Large shard counts need
profile sizing; the scrape's collection deadline is not a fixed command-count
limit or a claim of unlimited throughput.

These counts exclude active, prefetched/reserved and unacknowledged deliveries.
They do not measure oldest pending age, consumption rate or durable completion.
Those require producer timestamp and consumer/lifecycle contracts plus a
disposable stopped-consumer/recovery check; no age is inferred from an arbitrary
Redis list endpoint. SQL outbox lifecycle signals remain separate. See the
[Celery Redis priority contract](https://docs.celeryq.dev/en/stable/userguide/routing.html#redis-message-priorities).

## 3. Traces (`core/tracing.py`)

`setup_tracing(otlp_endpoint=…)` wires the OTEL SDK with an OTLP HTTP exporter
(e.g. `http://jaeger:4318`); unset, tracing is a no-op — consistent with the
offline-first posture (no telemetry leaves a default install, see
[SECURITY.md §5](./SECURITY.md#5-offline-first-as-a-security-property)).
Requests, Celery stages, and agent stages become spans, so a slow analysis is
attributable to a specific pipeline stage in a Jaeger timeline. Each call to an AI
model is a child span of its stage (`chat <model>`, with the provider, the model
and the reported token counts, never the prompt or the reply).

## 4. Logs — structlog, kwargs only

JSON structured logging via `structlog`. One sharp edge is a repo convention
because it caused real 500s: **BoundLogger does not accept stdlib-style
positional args** — `logger.warning("x: %s", exc)` raises `TypeError`
*inside the except block that was handling the original error*. Always
key-value: `logger.warning("thing_failed", error=str(exc))`.

## 5. Decision logs — observability for the AI layer

Every pipeline agent subclasses `BaseAgent`, which owns the telemetry so
individual agents can't forget it: per-stage timing, a Prometheus emission, an
OTEL span per stage — and `log_decision(...)`, which records each *choice* the
agent makes (routing mode chosen, fallback taken, threshold crossed) to:

- **`agent_stage_results.decision_log`** — a JSON array committed with the
  stage checkpoint (the same rows that let the pipeline resume from the last
  good stage), and
- an **OTEL span event**, so Jaeger timelines show the decision inline with
  the latency it explains.

The user-facing ends of this are the **Decision Trail** drawer and the Agent
Pipeline page's Workflow Progress — a verdict can always answer "which stage
decided this, and why" (see [AI_QUALITY.md](./AI_QUALITY.md) for the
provenance rules this feeds).

### 5a. Agentic-layer observability

The §5 decision logs cover the **per-ingest** pipeline. Agents that *act*
(Investigator, Fixer — see [README §6](./README.md#6-agentic-layer-investigator--fixer))
are observable through a different, coarser record, because the question about
them is "what did it do and was it allowed to" rather than "which stage decided
this":

- **`agent_runs`** is the ledger: `trigger`, `status`, `mode`,
  `actions_proposed` vs `actions_taken` (the gap between the two is what
  `shadow` mode exists to show), `tokens`, `cost_usd`, `duration_ms`, and
  **`prompt_registry_digest`** — which ties the run to the exact pinned prompt
  set that produced it (see
  [AI_QUALITY.md §5](./AI_QUALITY.md#5-prompt-registry--eval-attestation-servicesprompt_manifestjson)).
  A past agent decision is therefore reproducible, not just auditable.
- **`fix_attempts`** records every Fixer attempt — `status`, `attempt_no`,
  `patch_summary`, `patch` — whether or not it succeeded. Failed attempts are
  kept deliberately: "the Fixer tried and could not" is the useful signal.
- **`GET /api/v1/agents/event-log/health`** exposes the pipeline event log's own
  health: `write_failure_count`, `dead_letter_count` against `dead_letter_limit`,
  and `recent_dead_letters`. This is the "is the observability itself working"
  surface — a silent event-log write failure would otherwise make every other
  agent signal quietly incomplete.
- Surfaces: `/agents` (activity), `/settings/agent-activity`,
  `/settings/ai-agents` (policy + budgets).

> **Reading a failed pipeline.** A `failed` run keeps its non-started stages at
> `pending` rather than rewriting them — terminal parent, non-terminal children.
> The UI derives its display from the *pipeline* status, so this is a data
> detail rather than a rendering bug, but a query counting `pending` stages
> across pipelines will over-count work that will never run.

## 6. Health surfaces

- `GET /health/live` / `/health/ready` — K8s probes.
- `GET /health/details` — per-dependency status (postgres/mongo/redis/minio/
  ollama/chroma, each probed with a time budget), uptime, and the **build
  provenance block** (`revision`, `built_at` — baked in at image build), so an
  operator can match a running container to its commit without shelling in.
  The MCP `health_check` tool renders the same payload for agents.
- **Integration Health** (`/settings/integration-health`) — the user-facing
  status board for outbound integrations.
- **System health** (`/settings/system-health`, administrators) — one page over
  `/health/details`, `/health/ingestion`, the log levels and
  `GET /api/v1/admin/system-health/signals`: the alerts `PROMETHEUS_URL` reports
  as firing or pending, and links to the operator's dashboards, alerts, logs and
  traces (`OBSERVABILITY_*_URL`). A list that was not read carries its reason
  and null counts, never zero. See `docs/operations/system-health.md`.

## Related docs

- The pipeline whose stages these signals instrument: [README.md §5](./README.md#5-ai-analysis-pipeline-langgraph)
- Deploying the monitoring stack: [DEPLOYMENT.md §2](./DEPLOYMENT.md#2-compose-variants)
- The audit trail (who-did-what, distinct from telemetry): [SECURITY.md §6](./SECURITY.md#6-audit--data-hygiene)
