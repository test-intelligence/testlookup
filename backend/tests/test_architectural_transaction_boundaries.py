"""
Architectural transaction-boundary ratchet.

Parallel to ``test_architectural_authorization.py`` — this one ratchets
out the **transaction-boundary** discipline we built up through item #2:

  * Services **should not own transactions**. They stage changes with
    ``db.add`` / mutation / ``db.flush()`` and return. The router handler
    owns ``await db.commit()`` so a single commit covers the whole unit
    of work (business mutation + audit row + counter update + anything
    else the handler wants to add).

  * Services that genuinely need to own a transaction fall into a small,
    explicitly-labeled allowlist: Celery workers, scheduled tasks,
    dedicated-write-session helpers for command/query separation, or
    outermost orchestration layers. Each allowlisted module has a reason.

The test fails if:

  1. A service module with **zero allowed commits** suddenly gains a new
     ``await db.commit()`` (regression — someone reintroduced the
     anti-pattern we just removed).
  2. An allowlisted module's commit count exceeds the approved cap.
  3. An allowlist entry becomes stale (module has fewer commits than the
     allowance — tighten the cap).

The ratchet mirrors the authorization one: corrections are always
welcome (shrink the list, lower the cap), additions require team
sign-off and a written reason.

Documented CQS exceptions — GET endpoints that intentionally write:

  * ``reports.py`` ``export_run_report_pdf`` / ``export_evidence_bundle``
    write an ``AccessAuditLog`` row when an authenticated user downloads
    a PDF or evidence bundle. These are audit-trail writes — the whole
    point of the row is to record the read access, so CQS doesn't apply.
  * ``shared_reports.py`` ``view_shared_report`` /
    ``download_shared_report_pdf`` write ``AccessAuditLog`` entries for
    anonymous share-link access. Same reasoning.

These are captured in-prose rather than in an allowlist because they
live in router handlers (not services) and they stage via ``db.add``
rather than a service-level ``db.commit()``. The handler's own
``db.commit()`` is the legitimate unit-of-work write.
"""
from __future__ import annotations

import re
from pathlib import Path

# Services that have been fully converted to stage-only. A future commit
# of ``await db.commit()`` in any of these would regress item #2.
STAGE_ONLY_SERVICES: frozenset[str] = frozenset({
    # W03 AI history: the writers' transactions and the worker hook commit; these only stage.
    "ai_history_core.py",
    "ai_history_service.py",
    "ai_history_retention.py",
    "ai_history_read_service.py",
    "chat_service.py",
    "release_service.py",
    "release_council_service.py",
    "defect_promotion_service.py",
    "knowledge_source_service.py",
    "test_management_service.py",
    # TM-5 X4, X7: the route commits, and only then removes or bumps anything outside the database.
    "test_evidence_service.py",
    "test_run_defect_service.py",
    "notification_service.py",
    "action_policy.py",
    "onboarding_service.py",
    "rag_review_service.py",
    "feedback_service.py",
    "test_management_ai_service.py",
    "evidence_service.py",
    "stream_service.py",
    "share_link_service.py",
    "refresh_token_service.py",
    # ── Tier 0-2 stage-only conversions (Phase E-1, 2026-04-15) ──────
    "feature_flags.py",
    "compliance_pack_service.py",
    # ── W15 agent approvals / Act: new modules, commit-free from birth ──
    # The catalogue and the adapter protocol (pure / caller's session).
    "agent_action_types.py",
    "adapter_base.py",
    # The reviewed adapters (D16) and their explicit registry: an effect is
    # staged on the executor's session, or committed by the TARGET service
    # (quarantine), never by an adapter.
    "agent_action_registry.py",
    "quarantine_adapter.py",
    "reassign_adapter.py",
    "defect_adapter.py",
    "acknowledge_adapter.py",
    # The queue reads (the PATCH commits in its router) and the investigator's
    # proposals (staged on _finalize's session, committed by its commit).
    "agent_action_queue_service.py",
    "investigation_action_proposals.py",
    # ── W16 AI evaluation: new modules, commit-free from birth ──
    # The vocabularies (pure), the replay scorers (pure), the candidate runner
    # (stages on the worker task's sessions, which commit in worker/tasks.py)
    # and the shadow-pair service (the label route and the two nightly jobs
    # commit in routers/ai_evaluation.py / worker/tasks.py).
    "ai_eval_vocab.py",
    "ai_eval_scorers.py",
    "ai_eval_runner.py",
    "shadow_pair_service.py",
    # ── W21d ACT-02 activity live tail: new modules, commit-free from birth ──
    # services/activity/: the publish-after-commit hook (Redis only, from an
    # after_commit listener), the cross-project /activity/mine read, the
    # mention parser + in-app notification staging (the comment route
    # commits), and the wire vocabulary (constants only).
    "live.py",
    "mine.py",
    "mentions.py",
    "live_vocab.py",
    # ── W22a ACT-05 / ACT-04 retention holds + keep-last floor: new modules,
    # commit-free from birth ──
    # The hold service (the hold routes commit in routers/retention.py; the
    # explicit paths' routers and workers commit their own transactions), the
    # SET NULL reference resolver (counts inside a SAVEPOINT on the caller's
    # session) and the wire vocabulary (constants only).
    "retention_hold_service.py",
    "retention_references.py",
    "retention_vocab.py",
    # ── W22b ACT-03 / ACT-06 export before delete + purge window / instance
    # default: new modules, commit-free from birth ──
    # The export engine and its per-tier content (the worker / beat in
    # worker/tasks.py open their own sessions and commit; the collect /
    # acknowledge / execute routes commit in routers/retention.py) and the
    # instance-policy service (its routes commit in routers/app_settings.py).
    "retention_export_service.py",
    "retention_export_content.py",
    "retention_instance_service.py",
    # ── W23a FAIL-11 / TRND-03 cross-run insights + expected run cadence: new
    # modules, commit-free from birth ──
    # The read-only detectors, the insight store (the dismiss route commits in
    # routers/insights.py; the hourly beat in worker/tasks.py opens one session
    # per project per detector and commits it), the pure window math, the
    # cadence store / check / status (the routes commit in
    # routers/run_cadences.py; the quarter-hourly beat commits per project) and
    # the two wire vocabularies (constants only).
    "insight_detectors.py",
    "insights_service.py",
    "run_cadence_schedule.py",
    "run_cadence_service.py",
    "insight_vocab.py",
    "run_cadence_vocab.py",
    # ── W23b FAIL-12 / FAIL-13 history bisect narrowing + run context and
    # configuration drift: new modules, commit-free from birth ──
    # The pure narrowing walk, the read-only bisect service (a GET: one
    # statement, then Redis for the compare; it writes no Postgres row), the
    # run-context validation / redaction / staging helpers (every ingest
    # path's caller owns its commit) and the two wire vocabularies (constants
    # only).
    "bisect_narrowing.py",
    "bisect_service.py",
    "run_context_service.py",
    "bisect_vocab.py",
    "run_context_vocab.py",
    # ── W23c AGT-10 / AGT-11 review-gate re-post + inline agent input: new
    # modules, commit-free from birth ──
    # The review-gate setting (the PUT commits in routers/app_settings.py; the
    # snapshot refresh reads on its own short session and writes nothing), the
    # re-post staging / executor (staged on the accept route's transaction; the
    # executor's activity row is an attempt-mode event with db=None and the
    # Celery tasks own their sessions), the untrusted-input scrubber / wrapper
    # (pure), the inline-invocation helpers (the invoke route commits) and the
    # two wire vocabularies (constants only).
    "review_gate_setting.py",
    "report_repost_service.py",
    "review_gate_vocab.py",
    "inline_input_vocab.py",
    "untrusted_input.py",
    "inline_invocation.py",
    # ── W23d AGT-14 / AGT-15 REST payload capture + Prometheus metrics
    # correlation: new modules, commit-free from birth ──
    # The pure exchange redaction (called from the Pydantic model), the Mongo
    # exchange store (no SQL at all; the JSON-ingest worker's commit precedes
    # its write and the live route writes Mongo only), the application-metrics
    # client (a read-only outbound query; the log stage persists through the
    # workflow) and the two wire vocabularies (constants only).
    "http_exchange_vocab.py",
    "http_exchange_redaction.py",
    "http_exchange_store.py",
    "prometheus_vocab.py",
    "app_metrics_service.py",
    # ── W24 ADM-05 project export / import (settings + catalog): new modules,
    # commit-free from birth ──
    # The wire vocabulary (constants only), the entity classification (a pure
    # metadata walk), the job rows and the project provisioning shared with
    # create_project (the routers and worker/project_data_runner.py commit),
    # the export row streamer and its pure scrubbers, the import (ONE
    # transaction the runner commits or rolls back) and its pure row models.
    "project_export_vocab.py",
    "project_export_entities.py",
    "project_data_job_service.py",
    "project_provisioning.py",
    "project_export_service.py",
    "project_export_scrub.py",
    "project_import_service.py",
    "project_import_rows.py",
    # ── W30 ADM-05 phase 2 (run history): new modules, commit-free from birth ──
    # The Mongo and object specs (pure), the history export streams (read-only, on
    # the export's snapshot) and the history import (documents / objects / the
    # ledger cleanup; the runner commits or rolls back).
    "project_export_documents.py",
    "project_export_objects.py",
    "project_export_history.py",
    "project_import_history.py",
    # ── W25a HYG-04 / HYG-06: new modules, commit-free from birth ──
    # The parity vocabulary (constants only) and the comparison (reads only, on
    # the caller's session; worker/suite_parity_runner.py owns the run row's
    # two commits); the live WebSocket audit policy (constants + one pure
    # decision; routers/live.py opens the short session and commits).
    "suite_parity_vocab.py",
    "suite_membership_parity.py",
    "ws_audit_policy.py",
    # W25a Day-0 follow-up: the legacy-membership reconcile stages INSERT / UPDATE statements on the caller's
    # session (the import's one transaction; the in-pod script commits one project at a time).
    "suite_membership_reconcile.py",
    # W25d HYG-04 phase 2: the cutover switch's reads, gates and canonical reads, on the caller's session
    # (the cutover POST in routers/admin_maintenance.py commits once; the parity runner keeps its two commits).
    "suite_membership_cutover.py",
    # ── W31 STRAT-12 subject rights (per-person export, Art. 15 / 20; erasure, Art. 17): new modules,
    # commit-free from birth ──
    # The wire vocabulary (constants only), the personal-data inventory (pure data), the job rows, the
    # subject export builder, the erasure (preview reads; lock-out staged in the route's ONE transaction;
    # the Postgres phase ONE transaction the runner commits) and the account guards moved out of
    # routers/users.py. routers/subject_rights.py / subject_erasure.py and worker/subject_rights_runner.py /
    # subject_erasure_runner.py own the commits.
    "subject_rights_vocab.py",
    "subject_data_inventory.py",
    "subject_rights_job_service.py",
    # TM-2 E4: the route, the runner and the janitor own each transaction of a background case export.
    "test_case_export_job_service.py",
    # TM-1 I3, I7: the route, the runner and the janitor own each transaction of a background import and its undo.
    "test_case_import_job_service.py",
    "test_case_import_record.py",
    "test_case_import_undo_service.py",
    "subject_export_service.py",
    "subject_erasure_service.py",
    "user_account_guards.py",
    "cluster_epic_service.py",   # W36 STRAT-03: stages the epic link + activity; routers/defect_jira.py commits
    # W38 (W31 F-1, 2026-11-07): the erasure request (file / withdraw / decline / close on erasure) + its bell rows,
    # staged on the caller's session; routers/subject_erasure_requests.py and routers/subject_erasure.py commit once.
    "subject_erasure_request_service.py",
    # W38 (W31 F-2, 2026-11-08): reads / stages the scim_delete_action app_settings row; routers/app_settings.py commits.
    "scim_delete_setting.py",
    # W39 STRAT-07 (2026-11-08): the observability timeline -- the vocabulary (constants + one pure time parser) and
    # the READ-ONLY build behind GET /runs/{run_id}/observability-timeline (reads Postgres + Mongo, writes nothing).
    "observability_timeline_vocab.py",
    "run_observability_service.py",
})

# Services that still own commits, with a cap and a documented reason.
# Lower the cap when work lands that removes a commit; never raise it
# without team sign-off. Entry shape:
#   "module.py": (max_commits, "reason")
COMMIT_ALLOWLIST: dict[str, tuple[int, str]] = {
    "semantic_search.py": (
        2,
        "Outermost background projection owner: a semantic rebuild commits "
        "each fenced checkpoint after its remote Chroma upsert, so a worker "
        "loss replays at most one idempotent page. The final status transition "
        "is committed separately for the same durable-resume contract.",
    ),
    # ── Worker-owned transactions (Celery tasks) ─────────────────────
    "digest_delivery_observation.py": (
        1,
        "Worker-owned digest phase observation opens a dedicated AsyncSessionLocal "
        "and commits its lease-token-guarded update. The subscription claim remains "
        "on its caller's transaction, and this observation never asserts delivery.",
    ),
    "identity_retention_service.py": (
        1,
        "run_scheduled_batch owns a dedicated AsyncSessionLocal and commits one "
        "approved instance purge batch in its UTC window. Router-facing policy "
        "and hold mutations remain staged on the caller's transaction.",
    ),
    "nightly_job_observation.py": (
        2,
        "Worker-owned attempt and success receipts each open AsyncSessionLocal "
        "and commit their durable UTC slot observation. Feature activation remains "
        "staged atomically on the caller's feature-flag transaction.",
    ),
    "pipeline_event_delivery.py": (
        4,
        "Celery relay owns isolated sessions for durable lease or exhausted-attempt "
        "claims (two commit sites), fenced delivery outcomes, and bounded pruning "
        "of acknowledged receipts. Router-facing explicit requeue remains stage-only.",
    ),
    "deletion_job_service.py": (
        2,
        "Independent-session BY DESIGN, and the design is the point. This module records that a destructive job started, and how it ended. A ``failed`` or ``partial`` status written on the caller's session is erased by the very rollback that produced the failure, so a stage-only writer could only ever record successes — precisely the half an operator does not need. open_job and close_job therefore each open their own AsyncSessionLocal and commit it (2 commits). Both swallow their own exceptions so a bookkeeping failure cannot break the purge it is describing. Same reason the retention purge-audit row is written after its commit rather than inside it.",
    ),
    "agent_memory_service.py": (
        1,
        "Celery-task-owned: pipeline memory persist runs in an isolated "
        "AsyncSessionLocal from the worker, no HTTP request to hand off to.",
    ),
    "report_distribution_policy.py": (
        1,
        "Independent-session BY DESIGN (E8.4). record_distribution_detached "
        "commits the audit row that says an unreviewed AI report left the "
        "system, or would have, from worker paths whose own session only reads "
        "(the PR-comment and MR-note context builders). Borrowing their session "
        "would give a read-only phase a commit, and tying the row to the later "
        "external post would lose the record whenever the post fails. One "
        "commit, and it never raises.",
    ),
    "tool_call_idempotency.py": (
        1,
        "Independent-session BY DESIGN (E7.6). A mutating tool call must be "
        "claimed durably BEFORE the external request -- an 'executing' row "
        "committed ahead of filing a Jira ticket is the only thing that lets a "
        "re-run after a crash tell 'never filed' from 'filed and the answer was "
        "lost'. Its caller is a graph node mid-stage with no request transaction "
        "to borrow, and borrowing one would defer the claim until after the "
        "irreversible call. One helper holds the single commit; claim and finish "
        "each open their own session.",
    ),
    "pipeline_lease.py": (
        1,
        "Independent-session BY DESIGN, and it must outlive nothing. The "
        "lease heartbeat (E7.3) renews a pipeline's claim every 30s from "
        "inside the stage that is running, so its caller is a LangGraph node "
        "part-way through a model call -- there is no request, and no "
        "transaction of the caller's that could be committed without also "
        "committing that half-finished stage's writes. The renew therefore "
        "opens its own AsyncSessionLocal and commits it (1 commit). It must "
        "also be DURABLE the instant it succeeds: the whole point is that the "
        "reaper, in another process, can see this worker is alive. A renew "
        "staged on someone else's uncommitted transaction is invisible to the "
        "reaper and the row gets reclaimed out from under a healthy worker. "
        "Every other function here is read-only (verify_lease) or returns "
        "column values for the CALLER to set inside its own transaction "
        "(acquire_lease_fields, release_lease_fields), which is why acquiring "
        "and releasing a lease add no commits.",
    ),
    "activity/service.py": (
        1,
        "Independent-session BY DESIGN, for the 'attempt' half of the activity "
        "ledger only. The registry marks each event 'outcome' or 'attempt': an "
        "outcome event is staged on the CALLER's session and correctly dies "
        "with a rollback (no policy.updated row for an update that rolled "
        "back). An attempt event records that something was ISSUED — a full "
        "project reset, a run deletion, an export — and must survive the "
        "caller's rollback, because the half an operator needs is precisely "
        "the attempt that then failed. That path opens its own "
        "AsyncSessionLocal and commits it (1 commit), retrying "
        "DB_RETRYABLE_EXCEPTIONS and swallowing terminal failures so a "
        "bookkeeping fault can never fail the mutation it describes. Same "
        "contract, and same reason, as audit_log_service.record_attempt.",
    ),
    "ingestion.py": (
        1,
        "Outermost orchestration: the ingestion pipeline is the owning "
        "unit of work; commit at the end of the full parse/persist cycle.",
    ),
    "ingestion_pipeline.py": (
        3,
        "Outermost orchestration used by both the ingest router and Celery "
        "tasks. After the 2026-04-14 data-corruption fix, finalize_run commits "
        "the run-aggregates update in its own session and then runs each "
        "post-step (suite_sync, auto_tagging, release_linking) in a "
        "``_run_isolated`` helper that commits per step — the helper contains "
        "the second commit. A single-commit model re-introduced the bug where "
        "a failing post-step left the SQLAlchemy session in a rollback-required "
        "state and poisoned subsequent steps.",
    ),
    "run_downstream_outbox.py": (
        7,
        "Scheduled Celery relay and tracked-consumer lifecycle owner. Each "
        "transition opens an isolated AsyncSessionLocal because no HTTP "
        "request transaction exists and durable publication/execution state "
        "must survive broker or worker failure.",
    ),
    "integration_probe_service.py": (
        1,
        "Scheduled Celery beat probe: owns its own AsyncSessionLocal, "
        "no request-scoped session to hand off to.",
    ),
    "intelligence_snapshot_service.py": (
        2,
        "save_snapshot + invalidate are called from Celery workers (where "
        "the worker owns the session) and from the run_intelligence router "
        "(which now uses a dedicated AsyncSessionLocal for GET-path cache "
        "populate — item #4). Worker-owned path makes service-level commits "
        "the pragmatic fit.",
    ),
    "knowledge_sync_service.py": (
        6,
        "Worker-heavy sync pipeline with its own AsyncSessionLocal. "
        "Converting would require splitting every sync step between a "
        "request-scoped path and a worker-scoped path. Left as-is until "
        "the worker session model is redesigned. Re-added 2026-06-04: the "
        "module was wrongly clobbered to a 0-commit stub in 51dd4bc and has "
        "been restored to its full form (fix/restore-rag-knowledge-services).",
    ),
    "notification/manager.py": (
        4,
        "Called exclusively from Celery tasks (dispatch_run_notifications "
        "and siblings) via AsyncSessionLocal. Durable outbox deliveries commit "
        "their identity and lease before external I/O, then commit the "
        "token-fenced provider outcome in its own beat-owned session; legacy "
        "unscoped dispatch keeps its single terminal commit.",
    ),
    "prompt_registry.py": (
        1,
        "CLI-owned transaction (AI-F2): `python -m app.services.prompt_registry "
        "--attest <change-id>` opens its own AsyncSessionLocal to run the "
        "eval gate and persist the AIEvalGateRun row for the attestation — "
        "a developer-tooling entry point with no request handler to hand "
        "the commit to. The runtime API surface of the module (get_prompt / "
        "registry_versions / manifests) never touches the DB.",
    ),
    "notification_transitions.py": (
        1,
        "Celery-task-owned (PMF US-7.1): evaluate_run_transitions runs from "
        "the dispatch_transition_notifications worker task on its own "
        "AsyncSessionLocal and commits the notification_test_states advance "
        "before dispatching. The router-facing policy upsert is stage-only "
        "(the notifications router handler owns that commit).",
    ),
    "agent_investigation_service.py": (
        1,
        "Hook-owned (Agentic AI-1): maybe_auto_trigger fires from inside "
        "Celery-owned host paths (transition-notification evaluation, the "
        "release-gate NO_GO persist) with no request session to hand off "
        "to; it opens its own AsyncSessionLocal, commits the investigation "
        "row, and only then enqueues the Celery task — the row must be "
        "durable before the worker can pick it up. Every router-facing "
        "function in the module (start_investigation, upsert_policy, "
        "request_cancel, record_agent_run) is stage-only.",
    ),
    "evidence_artifact_service.py": (
        1,
        "Terminal-agent-owned authority capture: the decision-report agent "
        "opens an isolated AsyncSessionLocal and must commit verified, "
        "immutable artifact rows before the signed evidence snapshot and "
        "critic can reference them. There is no request-scoped transaction "
        "to hand off to, and the single commit covers the bounded capture.",
    ),
    "cluster_investigation_orchestrator.py": (
        1,
        "Celery/deep-pipeline-owned Phase 3 orchestration: child rows, parent "
        "task correlation and the ID-only outbox commit atomically before "
        "broker delivery; relay outcome and bounded join reconciliation run "
        "in isolated AsyncSessionLocal transactions with no request session.",
    ),
    "agent_action_ledger_service.py": (
        5,
        "Durable action-ledger/outbox owner: approval execution and broker "
        "relay use isolated worker sessions so action state and dispatch "
        "retries remain atomic without a request-scoped transaction. The "
        "executor (W15 AGT-03) owns exactly two: _commit_claim, the DURABLE "
        "approved -> executing claim committed BEFORE any effect (a target "
        "service such as the quarantine approve commits on its own, so the "
        "effect and its record are two transactions and a crash after the "
        "claim must be visible as executing, then reaped as outcome_unknown), "
        "and _finish, the ONE terminal write helper (every refusal, executed, "
        "failed). The relay owns the other three (claim, sent, failed). The "
        "reaper's sweep is stage-only; its commit lives in worker/tasks.py.",
    ),
    "decision_report_supersession_service.py": (
        6,
        "Durable report-supersession worker: request claiming, retry state, "
        "terminal publication and rejection each commit in isolated sessions "
        "because processing is asynchronous and has no request owner.",
    ),
    "notification_routing.py": (
        1,
        "Celery-task-owned (PMF US-7.3): record_team_delivery_logs persists "
        "the NotificationLog audit rows for team-channel deliveries. It runs "
        "inside evaluate_run_transitions (the dispatch_transition_"
        "notifications worker task) on its own AsyncSessionLocal — no "
        "request-scoped session exists to hand the commit to.",
    ),
    "rag_generation_service.py": (
        1,
        "grounded_generate commits once at the end of the happy path. The "
        "2026-06-02 review removed the failure-path rollback-then-recommit "
        "recovery: it called rollback() on the injected request session (the "
        "anti-pattern) and, because the batch was only flushed, persisted "
        "nothing — the except now just re-raises and lets get_db roll back. "
        "Ratcheted 2 -> 1. Re-added 2026-06-04 after the module was wrongly "
        "clobbered to a 0-commit stub in 51dd4bc and restored.",
    ),
    "run_diff_service.py": (
        1,
        "Dedicated write session for the diff-cache populate (CQS split, "
        "2026-06-02 review): get_baseline_diff is consumed by GET aggregators "
        "(run_intelligence_service.get_run_intelligence + the /baseline-diff "
        "endpoint) that keep using the injected session for further reads, so "
        "the RunBaseline/RunDiff cache is written via its own AsyncSessionLocal "
        "and the injected session stays read-only.",
    ),
    "run_intelligence_service.py": (
        1,
        "Dedicated write session for the defect-candidate cache populate "
        "(item #4 CQS split — see _build_and_persist_defect_candidates). "
        "The write_db is isolated from the caller's read session.",
    ),
    "suite_sync_service.py": (
        1,
        "Called from the ingestion pipeline orchestration; its persistence "
        "is the outermost unit of work for suite membership computation.",
    ),
    "test_health_coach_service.py": (
        1,
        "Dedicated write session for the flaky-coach cache populate "
        "(item #4 CQS split — see _populate_flaky_cache_in_new_session). "
        "The write_db is isolated from the caller's read session.",
    ),
    "training/exporter.py": (
        1,
        "Celery-task-owned: training data export runs in an isolated "
        "worker session, no request handoff.",
    ),
    # eval_gate_service.py — removed from allowlist 2026-05-16 (P1-2 fix).
    # ``persist_agent_stack_gate_run`` and ``set_baseline_from_eval`` are
    # called from router handlers (Depends(get_db)) only — no Celery
    # worker calls them. The single-owner commit rule applies: services
    # flush, the dependency commits (architecture/DEVELOPER_GUIDE.md §2,
    # "Layering & transactions").
    # ── Tier 0-2 services (2026-04-14 batch) ──────────────────────────
    # Each of these services integrates with audit-log writes that must
    # land in the same transaction as the primary mutation. Stage-only
    # conversion requires staging both the primary mutation and the audit
    # row in the caller's session so a single router-owned commit covers
    # both — see feature_flags.py (Phase E-1 reference conversion,
    # 2026-04-15). Services remaining below still need the same treatment.
    "llm_cost_budget.py": (
        2,
        "Tier 1-2 worker paths only: record_usage (from BaseAgent "
        "mark_stage_done) and _increment_cap_hit (from check_and_apply_cap) "
        "each open their own AsyncSessionLocal. The router-facing "
        "upsert_quota was converted to stage-only in Phase E-1 (2026-04-15).",
    ),
    "github_checks_service.py": (
        4,
        "Tier 1-5 worker paths only: post_check_run_for_run (called from "
        "the ingestion worker's finalize_run) writes last_error / "
        "last_posted_at / last_error_at on FOUR mutually-exclusive branches "
        "(retry-failure, success, non-success, and the SSRF-blocked-target "
        "branch added in the 2026-06-02 github-checks review — refuses to "
        "send the PAT to a loopback/link-local target and records it). Each "
        "runs on its own AsyncSessionLocal. The router-facing "
        "upsert_integration was converted to stage-only in Phase E-1 "
        "(2026-04-15). Ratcheted 3 → 4.",
    ),
    "github_pr_comment_service.py": (
        1,
        "Worker-path only (PMF US-4.1): post_pr_summary_for_run is called "
        "from the ingestion pipeline's post-ingestion orchestration — no "
        "request session to hand off to. The single commit lives in "
        "_record_outcome, which writes last_posted_at / last_error / "
        "last_error_at bookkeeping on the integration row via its own "
        "AsyncSessionLocal (same Integration Health surface the checks "
        "service writes).",
    ),
    "gitlab_integration_service.py": (
        1,
        "Worker-path only (PMF Epic 3 US-3.2): post_mr_note_for_run and "
        "post_commit_status_for_run are called from the ingestion pipeline's "
        "post-ingestion orchestration — no request session to hand off to. "
        "The single commit lives in _record_outcome (last_posted_at / "
        "last_error bookkeeping on its own short AsyncSessionLocal); BOTH "
        "delivery paths persist outcomes through it since the 2026-08-01 "
        "review fix restructured the commit-status path to stop holding a "
        "session across the HTTP round-trip (ratcheted 5 → 1). "
        "upsert_integration is stage-only (router owns the commit).",
    ),
    "flaky_quarantine_service.py": (
        11,
        "Tier 1-3: state-machine transitions (propose/approve/reject/"
        "release/expire/recheck) are called from both routers and the "
        "nightly Celery beat maintenance task; each transition owns its "
        "own transaction so a partial batch failure doesn't poison the "
        "rest of the sweep. +2 for the PMF US-5.4/US-5.5 lifecycle: the "
        "staleness sweep (beat) and the run-finalization stability "
        "tracker (Celery task hook) each own one commit on their own "
        "AsyncSessionLocal — no request session exists at either call "
        "site.",
    ),
    "webhook_service.py": (
        7,
        "Tier 2-6 (post 2026-05-16 P1 follow-up cleanup): subscription "
        "CRUD is now stage-only — create/update/delete_subscription let "
        "get_db commit the primary mutation; the audit row uses a fresh "
        "session inside ``_audit`` (P2-4 pattern) so audit failure no "
        "longer rolls back the subscription. The 7 remaining commits are "
        "all on isolated sessions: replay_delivery (1, enqueue-after-commit), "
        "emit_event (1, enqueue-after-commit), deliver_webhook (4, with all "
        "terminal branches sharing a token-fenced outcome helper), and "
        "``_audit``'s own fresh-session commit (1). Ratcheted 14 → 9 → 10 → 7.",
    ),
    "perf_regression_service.py": (
        1,
        "Tier 2-10 worker-only: nightly Celery beat refresh_baselines "
        "owns its own AsyncSessionLocal — no caller session to hand off "
        "to. Confirmed in Phase E-1 audit (2026-04-15) that there is no "
        "router-facing mutation path: record_observation is stage-only, "
        "detect_spikes_for_run and list_top_baselines are read-only.",
    ),
    "rag_faithfulness_service.py": (
        2,
        "Tier 2-9 worker-only: both commit paths (gate_accept, "
        "persist_evaluation) open their own AsyncSessionLocal. "
        "Confirmed in Phase E-1 audit (2026-04-15) that neither entry "
        "point accepts a caller session — gate_accept runs inside the "
        "RAG review workflow and persist_evaluation runs inside the RAG "
        "generation Celery pipeline. No router-facing mutation path to "
        "convert.",
    ),
    # ── Fresh-session / worker / atomic-operation owners (2026-05) ─────
    "audit_log_service.py": (
        1,
        "Fresh-session by design: ``record_attempt`` opens its own "
        "AsyncSessionLocal so the audit row commits independently and "
        "SURVIVES a caller rollback (an attempt is audited even when the "
        "action fails; its outcome lands with the mutation). ``record_outcome`` writes to the "
        "caller's session and does NOT commit. The single commit here is "
        "the intentional independent-durability path.",
    ),
    "live_session_drainer.py": (
        1,
        "Celery-beat-owned: ``drain_run_buffer`` opens its own "
        "AsyncSessionLocal (the ``drain-active-live-sessions`` beat task "
        "has no request session to hand off to) and commits the "
        "incrementally-drained per-test rows. Phase 4.5 incremental drain.",
    ),
    "project_reset_service.py": (
        1,
        "Outermost atomic operation: ``reset_project`` is a destructive "
        "danger-zone reset that must delete project-scoped data + write "
        "the audit row in ONE transaction (FOR UPDATE serialises "
        "concurrent resets) so a mid-way failure leaves no orphans. The "
        "service owns the unit of work; the router just dispatches.",
    ),
}

SERVICES_DIR = Path(__file__).resolve().parent.parent / "app" / "services"

# Count only real commits. Documentation (``""""``, ``#``) and variable
# assignments don't count.
_COMMIT_RE = re.compile(r"^\s*await\s+\w*db\w*\.commit\(\)\s*(#.*)?$", re.MULTILINE)


def _service_source_files() -> list[Path]:
    """All .py files under backend/app/services/, recursively."""
    return sorted(
        p for p in SERVICES_DIR.rglob("*.py")
        if p.name != "__init__.py"
    )


def _relative_name(path: Path) -> str:
    """Relative path from ``services/`` so ``notification/manager.py`` is
    distinct from a hypothetical top-level ``manager.py``."""
    return str(path.relative_to(SERVICES_DIR)).replace("\\", "/")


def _count_commits(path: Path) -> int:
    """Count ``await <session>.commit()`` occurrences in a source file."""
    text = path.read_text(encoding="utf-8")
    return len(_COMMIT_RE.findall(text))


# ── The tests ───────────────────────────────────────────────────────────────


def test_stage_only_services_have_zero_commits() -> None:
    """Every service in ``STAGE_ONLY_SERVICES`` must have **zero**
    ``await db.commit()`` occurrences. Regressing this list would
    reintroduce the anti-pattern item #2 removed.
    """
    offenders: list[tuple[str, int]] = []
    for source in _service_source_files():
        name = _relative_name(source)
        basename = source.name
        if basename not in STAGE_ONLY_SERVICES:
            continue
        count = _count_commits(source)
        if count > 0:
            offenders.append((name, count))

    assert not offenders, (
        "Stage-only services regressed — these modules should never own a "
        "transaction:\n  "
        + "\n  ".join(f"{name}: {count} commit(s)" for name, count in offenders)
        + "\n\nFix: remove the commit and let the router handler own it, "
        "following the pattern in the rest of the converted services."
    )


def test_commit_allowlist_caps_are_accurate() -> None:
    """Every allowlisted module must be within its approved cap, and the
    cap should not be set higher than the actual count (stale cap means
    we can safely tighten it).
    """
    exceeded: list[str] = []
    stale: list[str] = []

    by_relative_name = {
        _relative_name(p): _count_commits(p)
        for p in _service_source_files()
    }

    for relpath, (cap, _reason) in COMMIT_ALLOWLIST.items():
        count = by_relative_name.get(relpath, 0)
        if count > cap:
            exceeded.append(f"{relpath}: {count} commits (cap={cap})")
        elif count < cap:
            stale.append(f"{relpath}: {count} commits but cap={cap} — tighten it")

    messages: list[str] = []
    if exceeded:
        messages.append(
            "Allowlisted services exceeded their commit cap — add a stage-only "
            "refactor instead of raising the cap:\n  " + "\n  ".join(exceeded)
        )
    if stale:
        messages.append(
            "Allowlist caps are stale — lower them to match reality:\n  "
            + "\n  ".join(stale)
        )
    assert not messages, "\n\n".join(messages)


def test_new_services_are_either_stage_only_or_on_the_allowlist() -> None:
    """Any service module with a ``db.commit()`` call must be on the
    allowlist with a written reason. New files added without one fail CI.
    """
    allowlist_basenames = {
        Path(relpath).name for relpath in COMMIT_ALLOWLIST
    }

    unaccounted: list[str] = []
    for source in _service_source_files():
        count = _count_commits(source)
        if count == 0:
            continue
        relname = _relative_name(source)
        basename = source.name
        if relname in COMMIT_ALLOWLIST:
            continue
        if basename in allowlist_basenames:
            continue
        unaccounted.append(f"{relname}: {count} commit(s)")

    assert not unaccounted, (
        "Services own commits but are not on the allowlist. Either convert "
        "them to stage-only (preferred) or add an entry to "
        "COMMIT_ALLOWLIST with a written reason:\n  "
        + "\n  ".join(unaccounted)
    )


def test_allowlist_total_is_bounded() -> None:
    """Bound the total commits to the explicitly reviewed transaction owners."""
    total = sum(cap for cap, _ in COMMIT_ALLOWLIST.values())
    # Raised from 25 → 65 on 2026-04-14 to absorb the Tier 0-2 batch
    # (feature flags, LLM cost budget, compliance packs, GitHub Checks,
    # flaky quarantine, outbound webhooks, perf regression, RAG
    # faithfulness). Ratcheted 65 → 61 → 59 → 57 → 55 on 2026-04-15
    # after Phase E-1 converted feature_flags.py,
    # llm_cost_budget.upsert_quota, compliance_pack_service.generate_pack,
    # and github_checks_service.upsert_integration to stage-only.
    # Re-raised 55 → 56 later the same day to accommodate
    # webhook_service.replay_delivery, which must own its own session
    # for the same enqueue-after-commit reason as emit_event. Ratchet
    # back down further as the remaining services migrate.
    # Ratcheted 56 → 55 on 2026-05-16 after eval_gate_service was
    # removed from the allowlist (P1-2 audit fix: persist_agent_stack_gate_run
    # and set_baseline_from_eval are router-only, no Celery worker calls
    # them, so they flush and let get_db commit).
    # Ratcheted 55 → 50 on 2026-05-16 (later same day) after the webhook
    # P1 follow-up cleanup: subscription CRUD converted to stage-only
    # (14 → 9 commits remaining; the 9th is _audit's fresh-session
    # commit that ``_count_commits`` matches by regex shape).
    # Raised 50 → 51 on 2026-06-01: the webhook-service SSRF review added a
    # delivery-time "blocked unsafe target → mark FAILED" branch to
    # ``deliver`` that commits on its own worker session (9 → 10 for
    # webhook_service.py), mirroring the other deliver outcome branches.
    # Raised 51 → 52 on 2026-06-02: the github-checks SSRF review added the
    # same delivery-time blocked-target branch to ``post_check_run_for_run``
    # (3 → 4 for github_checks_service.py), on its own worker session.
    # Raised 52 → 53 on 2026-07-09: PMF US-7.1 added the transition
    # notification engine (notification_transitions.py), whose single commit
    # is Celery-task-owned — the state-store advance must be durable before
    # dispatch so re-finalization stays idempotent.
    # Raised 53 → 55 on 2026-07-09 (PMF US-5.4/US-5.5): the quarantine
    # lifecycle added two beat/task-owned commits to
    # flaky_quarantine_service.py (9 → 11) — the staleness sweep and the
    # run-finalization stability tracker, each on its own AsyncSessionLocal
    # because no request session exists at either call site, and each must
    # be durable BEFORE its notification dispatch (once-only anchors).
    # Raised 55 → 56 on 2026-07-10 (PMF US-7.3): ownership-routed
    # notifications added notification_routing.py, whose single commit is
    # Celery-task-owned — record_team_delivery_logs persists the
    # NotificationLog audit rows for team-channel deliveries from inside
    # the dispatch_transition_notifications worker task.
    # Raised 56 → 57 on 2026-07-15 (Agentic AI-F2): prompt_registry.py's
    # single commit is CLI-owned — the `--attest` entry point persists the
    # eval-gate run on its own AsyncSessionLocal (no request handler exists).
    # Raised 57 → 58 on 2026-07-15 (Agentic AI-1): agent_investigation_
    # service.py's single commit is hook-owned — maybe_auto_trigger runs
    # inside Celery-owned host paths (transition engine / gate NO_GO) on its
    # own AsyncSessionLocal and must commit the investigation row before the
    # worker task is enqueued.
    # Raised 58 → 63 on 2026-07-16: PMF Epic 3 (US-3.2) added
    # gitlab_integration_service.py, whose 5 commits are all Celery-worker-
    # owned (MR-note _record_outcome bookkeeping + the four commit-status
    # delivery-outcome branches on their own AsyncSessionLocal) — the exact
    # mirror of github_checks_service / github_pr_comment_service.
    # Lowered 63 → 59 on 2026-08-01 (post-merge review of PR #394): the
    # commit-status path was restructured to the gather-context/close-
    # session/HTTP/_record_outcome shape, collapsing its four delivery-
    # outcome commits into the single _record_outcome commit (cap 5 → 1).
    # Raised 59 -> 60 for the Phase 2 immutable evidence capture authority,
    # 60 -> 61 for the Phase 3 cluster-child transactional outbox, and
    # 61 -> 71 for the durable action-ledger and report-supersession
    # workers added in the Phase 3 decision/action slices.
    # Raised 71 -> 73 on 2026-09-01 (retention S2b): deletion_job_service's
    # two commits are the slice's load-bearing design, not a shortcut — a
    # deletion's `failed` status written on the caller's session is erased by
    # the rollback that produced the failure, so open_job and close_job each
    # own an independent AsyncSessionLocal. Making them stage-only would make
    # the table structurally incapable of recording the outcomes it exists for.
    # Raised 73 -> 84 on 2026-09-08 for H12's durable run/webhook relays and
    # the finalization readiness commit. These are worker-owned recovery
    # boundaries with no request transaction to own their state transitions.
    # Raised 84 -> 85 on 2026-09-12 for the E7.3 pipeline lease heartbeat
    # (pipeline_lease.py, 1 commit). A lease renew is only useful once it is
    # DURABLE -- the reaper is another process, and an uncommitted renew is
    # invisible to it, so the row would be reclaimed out from under a healthy
    # worker. It cannot borrow the caller's transaction either: its caller is
    # a LangGraph node mid-model-call, whose half-finished writes would be
    # committed with it.
    # 2026-09-12: 85 -> 86 for tool_call_idempotency.py (E7.6 claim-before-call).
    # 2026-09-13: 86 -> 87 for report_distribution_policy.py (E8.4 detached audit).
    # 2026-09-13: 87 -> 88 for agent_action_ledger_service.py (E8.6 policy_denied write).
    # 2026-11-27: 88 -> 96 for the observability recovery boundaries:
    # digest phase CAS (1), instance identity scheduled purge (1), nightly
    # attempt/success receipts (2), and fenced pipeline-event relay/prune (4).
    # Each owns an isolated worker session; request-facing writes stay staged.
    assert total <= 96, (
        f"COMMIT_ALLOWLIST sums to {total} allowed commits — lower the caps "
        "or remove entries instead of raising this limit."
    )
