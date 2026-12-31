"""
TestLookup — Prometheus custom application metrics.

Business-level metrics that complement the HTTP-level metrics emitted automatically
by prometheus-fastapi-instrumentator.

All metric objects are module-level singletons — import directly:
    from app.core.metrics import ingestion_runs_total, pipeline_stage_duration_seconds
"""
from prometheus_client import Counter, Gauge, Histogram
from prometheus_client.core import GaugeMetricFamily

pr_draft_queue_seconds = Histogram(
    "testlookup_pr_draft_queue_seconds", "Seconds from the last snapshot update to claim.",
    buckets=(10, 20, 30, 60, 120, 300, 600, 1800),
)
pr_draft_duration_seconds = Histogram(
    "testlookup_pr_draft_duration_seconds", "Seconds spent on a PR drafting attempt.",
    buckets=(1, 5, 15, 30, 60, 120, 300, 600, 900),
)
pr_draft_jobs_total = Counter(
    "testlookup_pr_draft_jobs_total", "PR drafting attempts by outcome and fixed reason code.",
    ["outcome", "reason"],
)

# ── Ingestion ─────────────────────────────────────────────────────────────────

ingestion_runs_total = Counter(
    "testlookup_ingestion_runs_total",
    "Total test-run ingestion tasks processed",
    ["status"],  # success | failure
)

ingestion_test_cases_total = Counter(
    "testlookup_ingestion_test_cases_total",
    "Total individual test cases ingested",
    ["framework", "status"],  # framework: allure|testng|junit; status: passed|failed|skipped
)

# Re-audit H5. finalize_run's post-steps each run in their own session so one
# failure cannot poison the next -- and each failure was a log line and nothing
# else. Nine steps (suite membership, canonical sync, deletion reconcile,
# failed-test assignment, auto-tagging, quarantine tagging, release linking,
# commit range, the activity ledger) could fail on every run indefinitely with
# no metric to graph and no alert to fire.
finalize_step_failures_total = Counter(
    "testlookup_finalize_step_failures_total",
    "Post-ingestion finalize steps that raised and were rolled back",
    ["step"],
)
# The step names ingestion_pipeline.finalize_run passes (pinned against the
# call sites by tests/regression/test_alert_rules_are_deployable.py).
FINALIZE_STEPS = (
    "suite_sync", "canonical_sync", "canonical_deletion_reconcile",
    "assign_failed_tests", "auto_tagging", "quarantine_tagging",
    "release_linking", "commit_range", "activity_ledger",
    "suite_executions", "duration_regressions",
    "coverage_first_snapshot",  # D-34
)
# Create every series at 0 now. A labelled counter has no series until its
# first inc(), and that first scrape already reads 1, so increase() sees no
# change: the FIRST failure of a step never reached the alert.
for _step in FINALIZE_STEPS:
    finalize_step_failures_total.labels(step=_step)

ingestion_duration_seconds = Histogram(
    "testlookup_ingestion_duration_seconds",
    "Wall-clock time for a complete test-run ingestion",
    buckets=[1, 5, 15, 30, 60, 120, 300],
)

# An upload may not set a tag only the server may write. ``quarantined`` is the
# one that matters: it is what sets a failure aside from the release gate, so a
# report that carries it is asking to exempt its own failures. The tag is
# removed either way; this counts how often an upload tried.
ingest_reserved_tags_stripped_total = Counter(
    "testlookup_ingest_reserved_tags_stripped_total",
    "Server-only tags removed from uploaded test results, by transport",
    ["transport"],  # file | live
)
for _transport in ("file", "live"):
    ingest_reserved_tags_stripped_total.labels(transport=_transport)

# ── Test plan history backfill (TM-3 V1, TM-9 B2) ──────────────────────────────
# Plans that existed before plan history get their first version from the
# backfill task. Incremented by ``worker/test_plan_backfill_runner.run_baseline_backfill``
# after each committed batch, by the number of plans that batch wrote.
test_plan_baselines_backfilled_total = Counter(
    "testlookup_test_plan_baselines_backfilled_total",
    "Test plans given their first history version by the backfill task",
)

# ── Test strategy history backfill (TM-3 V2, TM-9 B3) ─────────────────────────
# As above, for strategies. Incremented by
# ``worker/test_strategy_backfill_runner.run_baseline_backfill`` after each committed batch.
test_strategy_baselines_backfilled_total = Counter(
    "testlookup_test_strategy_baselines_backfilled_total",
    "Test strategies given their first history version by the backfill task",
)

# ── Requirement records (TM-7, TM-9 B4) ───────────────────────────────────────
# Incremented by ``worker/requirement_backfill_runner.run_requirement_backfill`` after each committed batch.
requirement_links_backfilled_total = Counter(
    "testlookup_requirement_links_backfilled_total",
    "Requirement links of test cases given their requirement record by the backfill task",
)

# ── Test plan runs (TM-5, TM-9 B1) ─────────────────────────────────────────────
# Incremented in ``worker/test_plan_run_runner`` after each plan's commit, by the results that plan gained.
test_plan_run_results_imported_total = Counter(
    "testlookup_test_plan_run_results_imported_total",
    "Results recorded before test plan runs that the backfill task put into a run",
)

# ── Data brought in by an upgrade (TM-9 M4) ────────────────────────────────────
# Incremented in ``worker/data_backfill_runner.run_comparisons`` once per comparison; its answer is a
# ``data_backfills`` row.
data_parity_checks_total = Counter(
    "testlookup_data_parity_checks_total",
    "Nightly comparisons of the older test management data with the newer tables, by data and outcome",
    ["data", "status"],  # services/data_upgrade_vocab.NAMES; clean | drift | failed
)
for _data in ("test_plan_runs", "test_plan_history", "test_strategy_history", "requirements"):
    for _status in ("clean", "drift", "failed"):
        data_parity_checks_total.labels(data=_data, status=_status)

# ── Files on test plan results (TM-5 X4) ───────────────────────────────────────
# The first is incremented in ``services/malware_scan.scan``, once per file; the second in
# ``worker/test_evidence_runner`` for each stored file the nightly task removed because no result has it.
malware_scans_total = Counter(
    "testlookup_malware_scans_total",
    "Files people uploaded, by what the malware check said",
    ["result"],  # clean | found | unavailable | not_scanned
)
test_evidence_orphans_removed_total = Counter(
    "testlookup_test_evidence_orphans_removed_total",
    "Stored files that no test plan result and no test case has any more, removed by the nightly task",
)

# ── Manual report upload (MRU-15) ───────────────────────────────────────────────

uploads_total = Counter(
    "testlookup_uploads_total",
    "Manual report uploads by outcome and detected format",
    ["state", "format"],  # state: succeeded|failed; format: junit|testng|allure|archive|cypress|playwright
)

upload_failures_total = Counter(
    "testlookup_upload_failures_total",
    "Manual report upload failures by error code",
    ["code"],  # parse_error|empty_report|ingest_error|too_many_results|zip_bomb|unsafe_path|nested_zip|...
)

upload_processing_seconds = Histogram(
    "testlookup_upload_processing_seconds",
    "Wall-clock time to parse + ingest a SUCCESSFUL manual upload (worker side)",
    buckets=[0.5, 1, 2, 5, 15, 30, 60, 120],
)

# ── AI Pipeline ───────────────────────────────────────────────────────────────

ai_analyses_total = Counter(
    "testlookup_analyses_total",
    "Total AI root-cause analysis pipeline runs completed",
    ["workflow_type", "status"],  # workflow_type: offline|deep; status: success|failure
)

ai_analysis_duration_seconds = Histogram(
    "testlookup_analysis_duration_seconds",
    "Wall-clock time for a complete AI pipeline run",
    ["workflow_type"],
    buckets=[5, 15, 30, 60, 120, 300, 600],
)

active_pipeline_runs = Gauge(
    "testlookup_active_pipeline_runs",
    "Pipeline runs currently in progress",
    ["workflow_type"],
    multiprocess_mode="livesum",
)

pipeline_execution_context_persist_failures_total = Counter(
    "testlookup_pipeline_execution_context_persist_failures_total",
    "Pipeline runs whose frozen execution-context snapshot could not be persisted before graph execution",
)

# Re-audit M10. POST /ws/events keeps a sanitized copy of every live event in
# Mongo for the operational audit trail. That write is deliberately non-fatal
# -- the event still reaches the stream -- but it was ``except Exception:
# pass``: no log, no count. A Mongo outage left a hole in the audit trail
# covering every live event in the window, and nothing recorded that it had.
live_event_archive_failures_total = Counter(
    "testlookup_live_event_archive_failures_total",
    "Live events whose audit copy could not be written to Mongo (the event itself was still published)",
)

# VIZ-212. Every mutation bumps its project's analytics epoch AFTER the
# commit; a bump that fails (Redis slow/unreachable, corrupt counter) cannot
# roll the data change back, so it is logged -- and counted here, because a
# failed bump leaves cached dashboards stale until their TTL and a log line
# alone does not page anyone. One increment per counter that was not bumped.
analytics_epoch_bump_failures_total = Counter(
    "testlookup_analytics_epoch_bump_failures_total",
    "Analytics epoch counters that could not be incremented after a committed mutation (cached analytics stay stale until TTL)",
)

# VIZ-209. Every read through ``core.analytics_read_layer`` is timed, on the
# cached path as well as the computed one: a cache that stopped hitting shows
# up as ``outcome="miss"`` growing against ``outcome="hit"`` long before the
# latency alone crosses a threshold, and ``outcome="timeout"`` is the 503 the
# statement timeout produced. ``route`` is the path TEMPLATE, never a path
# with an id in it. The vocabulary is ``analytics_read_layer.ANALYTICS_OUTCOMES``.
analytics_query_duration_seconds = Histogram(
    "testlookup_analytics_query_duration_seconds",
    "Analytics read latency by route, including the cache lookup",
    ["route", "outcome"],  # outcome: hit|miss|timeout|error
    buckets=[0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10],
)

# VIZ-209. Each of this layer's guards fails OPEN -- an unreadable epoch, a
# Redis read that did not come back in time, a handler that handed the layer
# no scope, a ``SET LOCAL statement_timeout`` the session refused -- so the
# read still answers and the latency histogram still records a plain ``miss``.
# Nothing else distinguishes "the cache is working" from "the cache has been
# bypassed on every request for an hour", or "queries are bounded at 5 s" from
# "they are not bounded at all". The vocabulary is
# ``analytics_read_layer.ANALYTICS_DEGRADED_REASONS``.
analytics_read_degraded_total = Counter(
    "testlookup_analytics_read_degraded_total",
    "Analytics reads served with one of the bounded-read layer's guards inactive",
    ["reason"],  # no_scope|epoch_timeout|cache_timeout|cache_write_timeout|statement_timeout_not_applied
)

# Phase D G1. A 429 from ``analytics_read_layer.enforce_rate_limit`` was a log
# line and nothing else, and the HTTP instrumentator folds it into ``4xx`` with
# every validation error -- so "a dashboard is being refused" could not be
# graphed. One increment per refused request. ``route`` is the path TEMPLATE
# the limit is keyed on (``/api/v1/analytics/chart-data``; the names in
# ``analytics_read_layer.RATE_LIMITED_ROUTES`` plus any decorated route on the
# default limit), never a path with an id in it; a request with no matched
# route counts as ``unmatched``.
analytics_rate_limited_total = Counter(
    "testlookup_analytics_rate_limited_total",
    "Analytics reads refused with 429 by the per-principal rate limit, by route template",
    ["route"],
)

# ── Report exports (VIZ-607, Phase D G1) ────────────────────────────────────

# The background export runner catches its own errors and records them on the
# row, so Celery reports SUCCESS for an export that failed: the task metrics
# cannot see it. One increment per job, with the status
# ``report_export_runner.run_export_job`` returns -- the vocabulary is
# ``report_export_service.EXPORT_JOB_OUTCOMES``. A job that raises out of the
# runner (the failure could not even be recorded) counts as ``failed``.
# NOT ``report_exports_total``: that one counts the other export downloads.
report_export_jobs_total = Counter(
    "testlookup_report_export_jobs_total",
    "Background report export jobs by format and final outcome",
    ["format", "outcome"],  # format: pdf|xlsx|unknown; outcome: completed|failed|superseded|skipped
)

# W24 ADM-05: project export / import jobs by their END. The runner catches its
# own failures and records them on the row, so Celery reports SUCCESS for a job
# that failed -- this counter is how an operator tells them apart. Incremented
# by literal calls in worker/project_data_runner.py: ``succeeded`` / ``failed``
# when a job ends, ``expired`` when the janitor removes an export's archive,
# ``interrupted`` when it fails a job a dead worker left (not a data failure).
project_data_jobs_total = Counter(
    "testlookup_project_data_jobs_total",
    "Project export / import jobs by kind and final outcome",
    ["kind", "outcome"],  # kind: export|import; outcome: succeeded|failed|expired|interrupted
)

# Wall-clock time of ``report_export_service.render_summary_export`` -- the
# report build plus the ReportLab/openpyxl render -- on both paths: ``sync``
# is the download-now route (the reader is waiting on it), ``background`` the
# worker job. Every render is observed, the ones that raise included. The
# vocabulary is ``report_export_service.EXPORT_RENDER_PATHS``.
report_export_render_seconds = Histogram(
    "testlookup_report_export_render_seconds",
    "Summary report export render time by format and path",
    ["format", "path"],  # format: pdf|xlsx|unknown; path: sync|background
    buckets=[0.25, 0.5, 1, 2, 5, 10, 30, 60, 120, 300],
)

# ── Pipeline Stages ───────────────────────────────────────────────────────────

pipeline_stage_duration_seconds = Histogram(
    "testlookup_pipeline_stage_duration_seconds",
    "Duration of each individual agent stage",
    ["stage_name", "status"],  # status: completed|failed
    buckets=[0.5, 1, 2, 5, 10, 30, 60, 120],
)

pipeline_stage_runs_total = Counter(
    "testlookup_pipeline_stage_runs_total",
    "Total agent stage executions",
    ["stage_name", "status"],
)

# ── Agentic runtime (architecture E2.2) ─────────────────────────────────────

agent_invocations_total = Counter(
    "testlookup_agent_invocations_total",
    "Agent workflow-step invocations by capability, configured tier, and outcome",
    ["agent", "tier", "status"],  # status: success | error
)

agent_run_transitions_total = Counter(
    "testlookup_agent_run_transitions_total",
    "Successful agent pipeline state transitions",
    ["from", "to"],
)

agent_retry_attempts_total = Counter(
    "testlookup_agent_retry_attempts_total",
    "Agent pipeline retry attempts by workflow and bounded reason",
    ["agent", "reason"],  # reason: execution_failure | lease_expired
)

review_requests_total = Counter(
    "testlookup_review_requests_total",
    "Review requests entering each durable state",
    ["state"],  # pending_review | accepted | rejected | superseded
)

model_escalations_total = Counter(
    "testlookup_model_escalations_total",
    "Model-tier escalations selected by the agent router",
    ["agent", "from", "to"],
)

# E2.3 operational invariants. These are refreshed from the durable stores on
# every /metrics scrape (bootstrap.py), so they remain meaningful on quiet
# deployments where no request or task happens to update a process-local gauge.
agent_in_progress_overdue_seconds = Gauge(
    "testlookup_agent_in_progress_overdue_seconds",
    "Seconds the oldest in-progress agent run exceeds its configured deadline plus grace",
    multiprocess_mode="mostrecent",
)

agent_dlq_depth = Gauge(
    "testlookup_agent_dlq_depth",
    "Entries waiting across the Redis dead-letter list and stream stores",
    multiprocess_mode="mostrecent",
)

pending_review_oldest_age_seconds = Gauge(
    "testlookup_pending_review_oldest_age_seconds",
    "Age in seconds of the oldest pending agent review request",
    multiprocess_mode="mostrecent",
)

# ── Phase 6: Agent Observability & Cost Control ──────────────────────────────

pipeline_stage_tokens_total = Counter(
    "testlookup_pipeline_stage_tokens_total",
    "Total tokens consumed per agent stage",
    ["stage_name", "direction"],  # direction: input | output
)

pipeline_stage_cost_usd = Counter(
    "testlookup_pipeline_stage_cost_usd",
    "Estimated cost in USD per agent stage",
    ["stage_name"],
)

#: A cloud LLM call we could not price. Without this, an unpriced model is an
#: invisible understatement of the bill — which is the exact defect that left
#: every cost_usd at 0.00 before pricing existed.
llm_unpriced_calls_total = Counter(
    "testlookup_llm_unpriced_calls_total",
    "Cloud LLM calls with no matching entry in the price table",
    ["provider", "model"],
)

pipeline_stage_llm_calls_total = Counter(
    "testlookup_pipeline_stage_llm_calls_total",
    "Total LLM calls per agent stage",
    ["stage_name"],
)

pipeline_fallback_total = Counter(
    "testlookup_pipeline_fallback_total",
    "Number of fallback invocations per agent stage",
    ["stage_name", "reason"],  # closed capability/reason inventories: metric_dimensions.py
)

pipeline_stage_errors_by_category = Counter(
    "testlookup_pipeline_stage_errors_by_category",
    "Error counts by category per agent stage",
    ["stage_name", "error_category"],  # closed inventories: metric_dimensions.py
)

# ── Release Gate ──────────────────────────────────────────────────────────────

release_decisions_total = Counter(
    "testlookup_release_decisions_total",
    "Total release gate decisions issued",
    ["recommendation"],  # GO | NO_GO | CONDITIONAL_GO
)

# ── LLM / Inference ───────────────────────────────────────────────────────────

llm_requests_total = Counter(
    "testlookup_llm_requests_total",
    "Total LLM inference calls made",
    ["provider", "status"],  # status: success|failure|timeout
)

llm_request_duration_seconds = Histogram(
    "testlookup_llm_request_duration_seconds",
    "LLM inference latency (wall-clock)",
    ["provider"],
    buckets=[1, 2, 5, 10, 30, 60, 120],
)

llm_circuit_breaker_trips_total = Counter(
    "testlookup_llm_circuit_breaker_trips_total",
    "Number of times the LLM circuit breaker transitioned to OPEN state",
)

llm_circuit_breaker_state = Gauge(
    "testlookup_llm_circuit_breaker_state",
    "LLM endpoint circuit state: 0=CLOSED, 0.5=HALF_OPEN, 1=OPEN",
    ["provider", "endpoint"],
    multiprocess_mode="mostrecent",
)

# ── Celery ────────────────────────────────────────────────────────────────────

celery_tasks_total = Counter(
    "testlookup_celery_tasks_total",
    "Total Celery background tasks executed",
    ["task_name", "status"],  # status: success|failure|retry
)

# ``celery_task_duration_seconds`` stood here and was never emitted. It was a
# duplicate of ``celery_task_runtime_seconds`` below, which measures the same
# wall-clock execution time, carries a queue_name label as well, is emitted
# from the worker's task_postrun signal, and backs the TestLookupTaskLatencyHigh
# alert. Two names for one measurement is how the emitted one gets wired and
# the declared one is forgotten. Removed rather than wired: a second series
# with the same meaning would only invite the next reader to pick the wrong one.

# ── WebSocket ─────────────────────────────────────────────────────────────────

websocket_connections_active = Gauge(
    "testlookup_websocket_connections_active",
    "Number of active WebSocket connections (summed across all projects)",
    multiprocess_mode="livesum",
)

live_fanout_published_total = Counter(
    "testlookup_live_fanout_published_total",
    "Live dashboard notifications appended to Redis",
    ["result"],
)
live_fanout_delivered_total = Counter(
    "testlookup_live_fanout_delivered_total",
    "Live dashboard transport delivery attempts",
    ["transport", "result"],
)
live_fanout_replay_total = Counter(
    "testlookup_live_fanout_replay_total",
    "Live dashboard reconnect replay outcomes",
    ["result"],
)
live_fanout_subscriber_ready = Gauge(
    "testlookup_live_fanout_subscriber_ready",
    "Whether this API process has initialized its Redis fan-out subscriber",
    multiprocess_mode="livesum",
)

# ── Run Intelligence (Epic 11) ────────────────────────────────────────────────

run_intelligence_duration_seconds = Histogram(
    "testlookup_run_intelligence_duration_seconds",
    "Latency of the Run Intelligence aggregation endpoint",
    buckets=[0.1, 0.5, 1, 2, 5, 10, 30],
)

run_intelligence_requests_total = Counter(
    "testlookup_run_intelligence_requests_total",
    "Total Run Intelligence endpoint requests",
    ["status"],  # success | failure
)

# ── Summary Fallback (Epic 11) ───────────────────────────────────────────────

summary_fallback_total = Counter(
    "testlookup_summary_fallback_total",
    "Number of times summary generation fell back to deterministic mode",
    ["mode"],  # executive | developer | manager
)

summary_requests_total = Counter(
    "testlookup_summary_requests_total",
    "Total summary generation requests by mode",
    ["mode", "source"],  # source: llm | fallback | cached
)

# ── Semantic Search (Epic 11) ────────────────────────────────────────────────

semantic_search_total = Counter(
    "testlookup_semantic_search_total",
    "Total semantic search requests",
    ["search_type", "status"],  # search_type: keyword|semantic|hybrid; status: success|fallback|error
)

semantic_search_duration_seconds = Histogram(
    "testlookup_semantic_search_duration_seconds",
    "Semantic search latency",
    ["search_type"],
    buckets=[0.05, 0.1, 0.5, 1, 2, 5],
)

search_index_documents = Gauge(
    "testlookup_search_index_documents",
    "Number of documents in the ChromaDB search index",
    multiprocess_mode="mostrecent",
)

# ── Search (W12 SRCH-01 / -02 / -03 / -05) ──────────────────────────────────
# No label value is ever query text: every label below is a closed vocabulary.

global_search_duration_seconds = Histogram(
    "testlookup_global_search_duration_seconds",
    "Global search latency (GET /search/global)",
    ["scope"],  # all | one -- observed by routers/search.py on every call
)

global_search_zero_results_total = Counter(
    "testlookup_global_search_zero_results_total",
    "Global searches with words that found nothing (an exact zero)",
    ["scope"],  # all | one -- routers/search.py, when total == 0 and the counts are exact
)

search_after_response_writes_total = Counter(
    "testlookup_search_after_response_writes_total",
    "Writes a search schedules after its response",
    ["store", "outcome"],  # store: recent | usage; outcome: written | failed -- routers/search.py
)

embedding_generation_builds_total = Counter(
    "testlookup_embedding_generation_builds_total",
    "Embedding generation builds by outcome",
    ["outcome"],  # switched | failed | superseded -- worker/tasks.py rebuild_embedding_generation
)

embedding_generation_documents_total = Counter(
    "testlookup_embedding_generation_documents_total",
    "Documents written into a building embedding generation",
    ["family"],  # COLLECTION_FAMILIES[*].base -- worker/tasks.py rebuild_embedding_generation
)

# ── Defect Promotion (Epic 11) ───────────────────────────────────────────────

defect_promotions_total = Counter(
    "testlookup_defect_promotions_total",
    "Total defect promotions from failure clusters",
    ["result"],  # success | duplicate_detected | jira_created | jira_failed | local_only
)

# ── Release Override (Epic 11) ───────────────────────────────────────────────

release_overrides_total = Counter(
    "testlookup_release_overrides_total",
    "Total release decision overrides by QA leads",
    ["from_recommendation", "to_recommendation"],  # GO→NO_GO, etc.
)

# ── Launch Hardening (Epic 8) ─────────────────────────────────────────────────

# The declared vocabulary here used to read
#   expired_token | invalid_token | insufficient_role | inactive_user
# and NONE of those four was ever emitted. The counter's only call site is
# ``token_revocation._count``, which emits ``revocation_unavailable`` and
# ``revocation_write_failed`` — both outside the documented set. So a dashboard
# or alert filtering on reason="expired_token" matched zero series, for ever,
# while the four reasons an operator most wants to see went uncounted. Same
# class as the `backend.status-enum-vocab` gate: a consumer filtering against a
# vocabulary the producer never emits is silently, permanently empty.
#
# The four authentication reasons are now emitted from the dependency that
# actually rejects the request (`app/core/auth.py`), and the two revocation
# reasons are documented here rather than left undeclared.
auth_failures_total = Counter(
    "testlookup_auth_failures_total",
    "Total authentication/authorization failures",
    # expired_token | invalid_token | insufficient_role | inactive_user
    # | revocation_unavailable | revocation_write_failed
    ["reason"],
)

#: Every reason exists from import with value 0. A labelled counter has no
#: series until its first ``inc()``, and that first scrape already reads 1, so
#: ``increase()`` would not see the first refusal of a kind at all.
AUTH_FAILURE_REASONS = (
    "expired_token", "invalid_token", "insufficient_role", "inactive_user",
    "revocation_unavailable", "revocation_write_failed",
)
for _reason in AUTH_FAILURE_REASONS:
    auth_failures_total.labels(reason=_reason)

secret_read_failures_total = Counter(
    "testlookup_secret_read_failures_total",
    "Total failures reading secrets from secret_refs",
    ["scope"],  # ai_config | integrations_config | smtp_config
)

integration_health_gauge = Gauge(
    "testlookup_integration_health",
    "Integration provider health (1=healthy, 0.5=degraded, 0=down, -1=skipped)",
    ["provider"],
    multiprocess_mode="mostrecent",
)

# W10 INT-04: per-project integrations, counted per (provider, status) after
# each probe persist -- 2 providers (github | gitlab) x 6 statuses = 12 series
# whatever the project count, never a project label. The deployment-wide rows
# stay on integration_health_gauge above.
integration_project_health_gauge = Gauge(
    "testlookup_integration_project_health",
    "Per-project integrations (GitHub / GitLab) in each probe status, counted",
    ["provider", "status"],
    multiprocess_mode="mostrecent",
)

# W10 INT-07: incremented once per circuit-breaker trip, after the delivery's
# commit (services/webhook_breaker.py count_trip).
webhook_circuit_opened_total = Counter(
    "testlookup_webhook_circuit_opened_total",
    "Outbound webhook subscriptions paused by the circuit breaker (one per trip)",
)

feature_flag_evaluations_total = Counter(
    "testlookup_feature_flag_evaluations_total",
    "Total feature flag evaluations",
    ["flag_key", "result"],  # result: enabled | disabled | default
)

report_exports_total = Counter(
    "testlookup_report_exports_total",
    "Total report/export downloads",
    ["format", "type"],  # format: excel|word|pdf; type: test_cases|test_plan|strategy|intelligence
)

# ── Authored test-case lifecycle governance ──────────────────────────────────

test_case_transitions_total = Counter(
    "testlookup_test_case_transitions_total",
    "Validated authored test-case lifecycle transitions",
    ["from", "to", "actor_role"],
)

test_case_promotions_total = Counter(
    "testlookup_test_case_promotions_total",
    "Automation canonical cases promoted into authored test management",
)

test_case_deprecations_without_reason_total = Counter(
    "testlookup_test_case_deprecations_without_reason_total",
    "Legacy DELETE deprecations that used the first-release compatibility reason",
)

# ── Tier 0-2 operations (Phase E-3, 2026-04-15) ─────────────────────────────

quarantine_proposals_total = Counter(
    "testlookup_quarantine_proposals_total",
    "Total flaky quarantine proposals created",
    ["source"],  # auto | manual
)

quarantine_approvals_total = Counter(
    "testlookup_quarantine_approvals_total",
    "Total flaky quarantine state transitions on approval",
    ["outcome"],  # approved | rejected
)

quarantine_expired_total = Counter(
    "testlookup_quarantine_expired_total",
    "Total quarantined tests that transitioned to RELEASED or RE_QUARANTINED "
    "via the nightly maintenance sweep",
    ["terminal_state"],  # released | re_quarantined
)

perf_baseline_refresh_runs_total = Counter(
    "testlookup_perf_baseline_refresh_runs_total",
    "Total perf baseline nightly refresh task runs",
    ["status"],  # success | skipped | failure
)

retro_digest_dispatch_total = Counter(
    "testlookup_retro_digest_dispatch_total",
    "Weekly retro content generation outcomes, not successful provider deliveries",
    ["status"],  # success | skipped | failure
)

webhook_delivery_attempts_total = Counter(
    "testlookup_webhook_delivery_attempts_total",
    "Total outbound webhook delivery attempts",
    ["event_type", "result"],  # result: success | failure | retry
)

compliance_pack_generated_total = Counter(
    "testlookup_compliance_pack_generated_total",
    "Total release compliance packs generated",
    ["result"],  # success | disabled | not_available | error
)

# W11 REL-11: every verification, by its result and its signature state.
# Emitted by POST /api/v1/compliance-packs/{pack_id}/verify.
compliance_pack_verifications_total = Counter(
    "testlookup_compliance_pack_verifications_total",
    "Compliance pack verifications",
    ["result", "signature"],  # verified | tampered | unreadable  x  valid | invalid | unsigned | unknown_key
)

# W11 REL-11: a pack generated UNSIGNED because the signing key could not be
# used (the private key is unreadable after an APP_SECRET_KEY change). Emitted
# by compliance_pack_service.generate_pack. Zero is a measured zero: every
# generation either signs or lands here.
compliance_pack_signing_failures_total = Counter(
    "testlookup_compliance_pack_signing_failures_total",
    "Compliance packs generated unsigned because the signing key could not be used",
)

# W11 REL-05 / REL-07: phases created in bulk (a clone or a PRD draft), by who
# drafted them. Emitted by the clone and bulk routes in routers/releases.py.
release_phases_created_total = Counter(
    "testlookup_release_phases_created_total",
    "Release phases created in bulk (clone or a PRD draft)",
    ["source"],  # clone | rules | llm | manual
)

# W11 REL-07: PRD-to-phases drafts, by source and the reason the rules draft
# was used ("" when none). Emitted by services/release_phase_generator.py.
release_phase_drafts_total = Counter(
    "testlookup_release_phase_drafts_total",
    "PRD-to-phases drafts",
    ["source", "fallback_reason"],
)

# Orphan TestSuite rows (no run and no test case left) flagged by the
# nightly reaper. Increments once per detected orphan; nothing is deleted.
orphan_test_suites_total = Counter(
    "testlookup_orphan_test_suites_total",
    "Total orphan TestSuite rows flagged for ops review (no canonical_test_cases children)",
)

# ── Service Metadata ──────────────────────────────────────────────────────────

app_info = Gauge(
    "testlookup_app_info",
    "TestLookup static application metadata",
    ["version", "env", "llm_provider"],
    multiprocess_mode="mostrecent",
)


# ── Celery queue depth ────────────────────────────────────────────────────────
#
# ``celery_queue_length`` is what the TestLookupCeleryQueueBacklog alert rule
# fires on. It was never emitted by anything — verified against the live
# deployment's /metrics endpoint, 0 samples — so the alert that exists to catch
# "queue backing up, workers may need scaling" could never fire. That is exactly
# the condition the 2026-08-08 worker CPU-throttling fix was about.
#
# The value must be exposed by the *backend*, because that is the process
# Prometheus scrapes; a gauge set inside a worker never reaches it. Celery
# queues are plain Redis lists, so the backend can read their depth directly.
#
# Collected at scrape time rather than on a timer: a gauge refreshed by a beat
# task goes stale (and keeps reporting its last value) whenever the beat pod is
# the thing that is unhealthy.

celery_queue_length = Gauge(
    "celery_queue_length",
    "Pending tasks per Celery queue, read from the Redis broker at scrape time",
    ["queue_name"],
    multiprocess_mode="mostrecent",
)

celery_queue_depth_observed_timestamp_seconds = Gauge(
    "testlookup_celery_queue_depth_observed_timestamp_seconds",
    "UTC epoch of a complete successful logical queue depth read; zero means an explicit failed read",
    ["queue_name"],
    multiprocess_mode="mostrecent",
)


# ── Celery task runtime ───────────────────────────────────────────────────────
#
# ``celery_task_runtime_seconds`` backs the TestLookupTaskLatencyHigh alert
# (p99 > 120s). Like celery_queue_length before it, the alert existed while
# nothing emitted the metric — verified live, 0 samples.
#
# This one has to be recorded inside the WORKER, not the backend, because only
# the worker sees task execution. Workers are prefork: each child has its own
# registry, so the process exporting /metrics cannot see sibling children's
# values. prometheus_client's multiprocess mode is the mechanism — children
# write to PROMETHEUS_MULTIPROC_DIR and the exporter aggregates the files.
#
# Buckets are chosen around the alert's 120s threshold so the histogram can
# actually resolve a p99 near it; the default buckets top out at 10s, which
# would make every long task land in +Inf and the quantile meaningless.

celery_task_runtime_seconds = Histogram(
    "celery_task_runtime_seconds",
    "Celery task execution time in seconds",
    ["task_name", "queue_name"],
    buckets=(0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, float("inf")),
)

# Queue-only attempt measurements complement the existing runtime histogram's
# completion count. Unknown legacy/invalid stamps never become zero waits.
celery_task_queue_wait_seconds = Histogram(
    "celery_task_queue_wait_seconds", "Publish-to-start delay after scheduled ETA, including worker reservation",
    ["queue_name"],
    buckets=(0.01, 0.05, 0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600, float("inf")),
)
celery_task_queue_wait_unavailable_total = Counter(
    "celery_task_queue_wait_unavailable_total", "Broker execution starts without a trustworthy dispatch-ready delay",
    ["queue_name", "reason"],
)


# ── Release lifecycle (migration 0150) ────────────────────────────────────────

# TWO counters, not one, and the pairing is the point. A sweep counter that is
# never incremented and a violation counter that reads 0 look identical to a
# healthy system — "no violations" and "never ran" are the same number. Alert on
# violations only when sweeps is non-zero and increasing.
release_invariant_sweeps_total = Counter(
    "testlookup_release_invariant_sweeps_total",
    "Completed active-release reconciliation sweeps",
)

release_invariant_violations_total = Counter(
    "testlookup_release_invariant_violations_total",
    "Projects found with no active release, by what the sweep did about it",
    ["outcome"],  # repaired | repair_failed
)


# Same two-counter shape as the active-release invariant above, for the same
# reason: a drift counter reading zero is indistinguishable from a sweep that
# never ran.
release_primary_sweeps_total = Counter(
    "testlookup_release_primary_sweeps_total",
    "Completed primary_release_id drift sweeps",
)

release_primary_drift_total = Counter(
    "testlookup_release_primary_drift_total",
    "Runs whose denormalized primary_release_id disagreed with their primary link",
    ["outcome"],  # repaired | repair_failed
)


# ── Project activity ledger (epic ACT) ────────────────────────────────────────
# The ledger is best-effort by design: a write failure is swallowed so it can
# never fail the user's mutation. These two counters are therefore the ONLY way
# an operator can tell a quiet ledger ("nothing happened") from a broken one
# ("every write is being dropped"). Both are incremented in
# services/activity/service.py — declaration without emission would export a
# confident 0.0 and read as health.

activity_events_written_total = Counter(
    "testlookup_activity_events_written_total",
    "Activity ledger rows successfully written",
    ["category"],
)

activity_events_dropped_total = Counter(
    "testlookup_activity_events_dropped_total",
    "Activity ledger rows dropped, by reason",
    # unregistered_event | actor_type_not_allowed | bad_project_id | duplicate
    # | no_session_for_outcome | outcome_write_failed | attempt_write_failed
    ["reason"],
)

# W21d ACT-02: the live tail publishes a committed ledger row to Redis AFTER
# its transaction commits, and drops it (never fails the mutation) when Redis
# is down, slow or the row is too large. This counter is how an operator tells
# a dead tail from a quiet one. Incremented in services/activity/live.py.
activity_live_published_total = Counter(
    "testlookup_activity_live_published_total",
    "Activity rows offered to the live tail after commit, by result",
    # published | dropped_error | dropped_oversize | dropped_no_loop
    # | skipped_rolled_back
    ["result"],
)

# W23d AGT-14: captured HTTP exchanges offered to the Mongo store. The store is
# best-effort (a write failure never fails an ingest), so this counter is the
# only way an operator tells "no run opted in" from "every write is dropped".
# Incremented in services/http_exchange_store.py.
http_exchanges_ingested_total = Counter(
    "testlookup_http_exchanges_ingested_total",
    "Captured HTTP exchanges offered to the store, by source and outcome",
    # source: json_batch | live; outcome: stored | truncated | dropped | write_failed
    ["source", "outcome"],
)

# W25a HYG-04: one increment per FINISHED suite-membership parity comparison
# (the daily beat or "Compare now"). The evidence of D26's 7-day clock is the
# ``suite_membership_parity_runs`` row (the reference K3s install has no Prometheus); this is
# the secondary signal for deployments that scrape. An already-running skip
# writes no row and counts nothing. Incremented in worker/suite_parity_runner.py.
suite_parity_runs_total = Counter(
    "testlookup_suite_parity_runs_total",
    "Suite-membership parity comparisons finished, by status",
    # status: clean | diffs | failed (suite_parity_vocab.RUN_STATUSES minus running)
    ["status"],
)

# W25a HYG-06 (D27 a): one increment per live WebSocket connection that ends,
# by what its audit did: a new ``ws_session`` row, a reconnect folded into the
# session's row, a connection too short to audit, or an audit write that
# failed. Without it "no rows" and "every write failed" read the same.
# Incremented in routers/live.py (_record_ws_session).
ws_connections_total = Counter(
    "testlookup_ws_connections_total",
    "Live WebSocket connections ended, by audit outcome",
    # outcome: audited | merged | short | audit_failed (ws_audit_policy.WS_OUTCOMES)
    ["outcome"],
)

# Tenant/workflow current-state analytics stay in SQL and the authorized APIs.
# Process gauges retained deleted IDs and could not represent a fleet snapshot.

# Operational collection is bounded; a previous gauge value is not proof that
# its dependency was observed during the current scrape. Shared-state gauges
# use mostrecent within a pod and max (not sum) across API replicas in rules.
metric_collection_success = Gauge(
    "testlookup_metric_collection_success",
    "Whether the latest bounded collection completed successfully",
    ["collector"],
    multiprocess_mode="mostrecent",
)
metric_collection_last_success = Gauge(
    "testlookup_metric_collection_last_success_timestamp_seconds",
    "Unix timestamp of the latest complete successful collection",
    ["collector"],
    multiprocess_mode="mostrecent",
)
metric_collection_errors_total = Counter(
    "testlookup_metric_collection_errors_total",
    "Failed or timed-out operational collections",
    ["collector"],
)
downstream_outbox_entries = Gauge(
    "testlookup_downstream_outbox_entries",
    "Durable downstream operations by bounded operation and lifecycle state",
    ["operation", "status"],
    multiprocess_mode="mostrecent",
)
downstream_outbox_oldest_age_seconds = Gauge(
    "testlookup_downstream_outbox_oldest_age_seconds",
    "Age of the oldest non-completed operation in the current SQL snapshot",
    ["operation", "status"],
    multiprocess_mode="mostrecent",
)
downstream_outbox_overdue_seconds = Gauge(
    "testlookup_downstream_outbox_overdue_seconds",
    "Seconds past the oldest retry or lease deadline for nonterminal work",
    ["operation", "status"],
    multiprocess_mode="mostrecent",
)

# Redis/Valkey INFO memory is server-wide, even when logical databases differ.
# Roles identify configured endpoint authority, never URLs or credentials.
# Keep each role separate and max (never sum) redundant API observations.
redis_memory_used_bytes = Gauge(
    "redis_memory_used_bytes",
    "Allocator bytes reported by INFO memory for the configured Redis role",
    ["store_role"], multiprocess_mode="mostrecent",
)
redis_memory_max_bytes = Gauge(
    "redis_memory_max_bytes",
    "Configured Redis maxmemory bytes; zero explicitly means no dataset limit",
    ["store_role"], multiprocess_mode="mostrecent",
)
redis_memory_rss_bytes = Gauge(
    "testlookup_redis_memory_rss_bytes",
    "Process resident memory reported by Redis; not a container capacity limit",
    ["store_role"], multiprocess_mode="mostrecent",
)
redis_memory_not_counted_for_evict_bytes = Gauge(
    "testlookup_redis_memory_not_counted_for_evict_bytes",
    "Redis memory excluded from the maxmemory eviction calculation",
    ["store_role"], multiprocess_mode="mostrecent",
)
redis_memory_counted_for_evict_bytes = Gauge(
    "testlookup_redis_memory_counted_for_evict_bytes",
    "Allocator memory minus excluded eviction buffers, bounded at zero",
    ["store_role"], multiprocess_mode="mostrecent",
)
redis_memory_limit_configured = Gauge(
    "testlookup_redis_memory_limit_configured",
    "Whether the configured Redis role reports a positive maxmemory limit",
    ["store_role"], multiprocess_mode="mostrecent",
)

# SQLAlchemy pools are private to each API/prefork process. Sum their current
# absolute values, but retain the worst live process's utilization: dividing
# fleet totals would hide an exhausted child behind idle siblings. Only the
# bounded PG_PROCESS_ROLE (api/worker/operation) is exported as a label.
sqlalchemy_pool_checked_out = Gauge(
    "sqlalchemy_pool_checked_out",
    "Connections checked out from initialized process-local pools",
    ["role"], multiprocess_mode="livesum",
)
sqlalchemy_pool_size = Gauge(
    "sqlalchemy_pool_size",
    "Configured persistent size of initialized process-local pools",
    ["role"], multiprocess_mode="livesum",
)
sqlalchemy_pool_max_overflow = Gauge(
    "sqlalchemy_pool_max_overflow",
    "Configured finite overflow allowance, zero if unbounded",
    ["role"], multiprocess_mode="livesum",
)
sqlalchemy_pool_capacity = Gauge(
    "sqlalchemy_pool_capacity",
    "Configured finite pool size plus overflow, zero if unbounded",
    ["role"], multiprocess_mode="livesum",
)
sqlalchemy_pool_capacity_limited = Gauge(
    "sqlalchemy_pool_capacity_limited",
    "Initialized pools with a finite configured capacity",
    ["role"], multiprocess_mode="livesum",
)
sqlalchemy_pool_overflow = Gauge(
    "sqlalchemy_pool_overflow",
    "Open connections above persistent pool size, never negative",
    ["role"], multiprocess_mode="livesum",
)
sqlalchemy_pool_utilization_ratio = Gauge(
    "sqlalchemy_pool_utilization_ratio",
    "Maximum live process pool checked-out / finite capacity, zero if unbounded",
    ["role"], multiprocess_mode="livemax",
)
sqlalchemy_pool_acquiring = Gauge(
    "sqlalchemy_pool_acquiring",
    "Pool acquisition attempts in progress, including queue wait/connect/pre-ping",
    ["role"], multiprocess_mode="livesum",
)
sqlalchemy_pool_acquire_seconds = Histogram(
    "sqlalchemy_pool_acquire_seconds",
    "One pool acquisition duration including wait/connect/pre-ping; errors include cancellation",
    ["role", "outcome"],  # success | timeout | error
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60),
)
sqlalchemy_pool_timeouts_total = Counter(
    "sqlalchemy_pool_timeouts_total",
    "Pool queue acquisition timeouts (SQLAlchemy 3o7r), once per public attempt",
    ["role"],
)

# Absolute durable subscription snapshots; scrape replicas must not sum them.
# Schedule/state/outcome vocabularies are bounded, with no subscriber labels.
weekly_digest_subscriptions = Gauge(
    "testlookup_weekly_digest_subscriptions",
    "Enabled weekly subscriptions by durable due/observation state",
    ["schedule", "state"], multiprocess_mode="mostrecent",
)
weekly_digest_oldest_overdue_seconds = Gauge(
    "testlookup_weekly_digest_oldest_overdue_seconds",
    "Oldest unmet weekly delivery slot beyond daily-dispatch plus processing grace",
    ["schedule"], multiprocess_mode="mostrecent",
)
weekly_digest_delivery_outcomes = Gauge(
    "testlookup_weekly_digest_delivery_outcomes",
    "Enabled weekly subscriptions by last observed attempt outcome; generation is not delivery",
    ["schedule", "outcome"], multiprocess_mode="mostrecent",
)

# Nightly jobs use shared SQL observations. The schedule label comes from the
# two-job registry, with no task IDs or project data.
nightly_job_enabled = Gauge(
    "testlookup_nightly_job_enabled", "Whether the nightly job's feature is enabled", ["schedule"],
    multiprocess_mode="mostrecent",
)
nightly_job_next_due_timestamp = Gauge(
    "testlookup_nightly_job_next_due_timestamp_seconds", "Next UTC slot, or zero when disabled", ["schedule"],
    multiprocess_mode="mostrecent",
)
nightly_job_last_attempt_timestamp = Gauge(
    "testlookup_nightly_job_last_attempt_timestamp_seconds", "Start of the most recent observed slot attempt", ["schedule"],
    multiprocess_mode="mostrecent",
)
nightly_job_last_success_timestamp = Gauge(
    "testlookup_nightly_job_last_success_timestamp_seconds", "Completion of the most recent successful slot", ["schedule"],
    multiprocess_mode="mostrecent",
)
nightly_job_overdue = Gauge(
    "testlookup_nightly_job_overdue", "Whether an eligible nightly slot missed its success deadline", ["schedule"],
    multiprocess_mode="mostrecent",
)
nightly_job_started_overdue_slot = Gauge(
    "testlookup_nightly_job_started_overdue_slot", "Whether a worker began the overdue slot or a later one", ["schedule"],
    multiprocess_mode="mostrecent",
)

# Absolute shared event-delivery snapshots: API replicas observe the same
# SQL rows, so fleet queries must use max rather than sum across scrapers.
pipeline_event_outbox_entries = Gauge(
    "testlookup_pipeline_event_outbox_entries", "Retained shared pipeline event intents by delivery state",
    ["status"], multiprocess_mode="mostrecent",
)
pipeline_event_outbox_oldest_age = Gauge(
    "testlookup_pipeline_event_outbox_oldest_age_seconds", "Oldest unresolved event intent age by state",
    ["status"], multiprocess_mode="mostrecent",
)
pipeline_event_outbox_overdue = Gauge(
    "testlookup_pipeline_event_outbox_retry_overdue_seconds", "Oldest due retry or expired delivery lease by state",
    ["status"], multiprocess_mode="mostrecent",
)
pipeline_event_outbox_capacity = Gauge(
    "testlookup_pipeline_event_outbox_capacity", "Shared SQL admission row capacity including retained receipts",
    multiprocess_mode="mostrecent",
)
pipeline_event_admission_failures = Counter(
    "testlookup_pipeline_event_admission_failures_total", "Event intents refused before durable SQL acceptance",
    ["reason"],
)
for _reason in ("scope", "capacity", "storage", "contention", "payload", "conflict", "other"):
    pipeline_event_admission_failures.labels(reason=_reason)

# Journey SLIs are opt-in and explicitly installation scoped. API counters
# sum real attempts across processes; durable SQL cohorts are replicated
# absolute snapshots: select one freshest valid API target for the entire
# cohort bundle. Independent max per outcome can invent a denominator.
api_journey_events = Counter(
    "testlookup_api_journey_events_total", "Eligible completed core API attempts by proposed objective outcome",
    ["installation", "environment", "objective", "outcome"],
)
api_sli_configured = Gauge(
    "testlookup_api_sli_configured", "API target has initialized both outcomes for this scoped measurement; not objective adoption",
    ["installation", "environment", "objective"], multiprocess_mode="mostrecent",
)
journey_cohort_events = GaugeMetricFamily(
    "testlookup_journey_cohort_events", "Retained SQL intents in a matured acceptance cohort; not a cumulative counter",
    labels=["installation", "environment", "journey", "window", "outcome"],
)
journey_cohort_observed_at = GaugeMetricFamily(
    "testlookup_journey_cohort_observed_at_seconds", "UTC observation of the last complete shared SQL cohort snapshot",
    labels=["installation", "environment"],
)
journey_source_supported = GaugeMetricFamily(
    "testlookup_journey_source_supported", "Whether this journey has the documented retained SQL acceptance/completion source; not historical SLO coverage",
    labels=["installation", "environment", "journey"],
)


# ── Browser telemetry ─────────────────────────────────────────────────────────
#
# What browsers report to ``POST /api/v1/observability/frontend``. The route
# takes no credential, so anyone can post to it: these series describe what
# was REPORTED, and no alert rule may read them. Every label value comes from
# the fixed sets below (anything else is counted as ``other``), and no label
# carries a page address, so a caller cannot create a series.
FRONTEND_ERROR_KINDS = ("error", "unhandledrejection", "boundary", "other")
#: The four vitals measured in milliseconds by the ``web-vitals`` library.
FRONTEND_TIMING_VITALS = ("LCP", "INP", "FCP", "TTFB")
FRONTEND_VITALS = (*FRONTEND_TIMING_VITALS, "CLS", "other")
FRONTEND_VITAL_RATINGS = ("good", "needs-improvement", "poor", "other")

frontend_errors_total = Counter(
    "testlookup_frontend_errors_total",
    "JavaScript errors reported by browsers, by kind",
    ["kind"],
)
frontend_web_vitals_total = Counter(
    "testlookup_frontend_web_vitals_total",
    "Web vital measurements reported by browsers, by vital and the browser's own rating",
    ["vital", "rating"],
)
# Buckets sit on the published good / poor limits of each vital (LCP 2.5 s and
# 4 s, INP 0.2 s and 0.5 s, FCP 1.8 s and 3 s, TTFB 0.8 s and 1.8 s), so a
# percentile near a limit is not interpolated across it.
frontend_web_vital_seconds = Histogram(
    "testlookup_frontend_web_vital_seconds",
    "Timing web vitals reported by browsers, in seconds",
    ["vital"],
    buckets=(0.05, 0.1, 0.2, 0.35, 0.5, 0.8, 1.2, 1.8, 2.5, 3, 4, 6, 10),
)
# Cumulative layout shift has no unit; good is at most 0.1, poor is above 0.25.
frontend_layout_shift_score = Histogram(
    "testlookup_frontend_layout_shift_score",
    "Cumulative layout shift (CLS) scores reported by browsers",
    buckets=(0.01, 0.025, 0.05, 0.1, 0.15, 0.25, 0.5, 1),
)
# A labelled counter has no series until its first inc(): create them at 0 so
# the first report of a kind is an increase and an empty panel reads 0.
for _kind in FRONTEND_ERROR_KINDS:
    frontend_errors_total.labels(kind=_kind)
for _vital in FRONTEND_VITALS:
    for _rating in FRONTEND_VITAL_RATINGS:
        frontend_web_vitals_total.labels(vital=_vital, rating=_rating)
for _vital in FRONTEND_TIMING_VITALS:
    frontend_web_vital_seconds.labels(vital=_vital)
