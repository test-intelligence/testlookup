"""
Root Cause Analysis Agent — Stage 3 of the offline pipeline.

For each failed test, runs the LangChain ReAct triage agent concurrently
(bounded by a semaphore to avoid LLM overload), then persists results to
the ai_analysis PostgreSQL table.

Large analysis payloads are stored in object storage (MinIO/S3) and only
URI references are passed through the pipeline state to keep memory low.

This agent wraps the existing run_triage_agent() from services/agent.py
so the single-test analysis path is unchanged.

Improvements over baseline:
  - Enhanced context gathering (error_message, severity, historical flakiness)
  - Evidence-based confidence score validation
  - Failure category sanitization against FailureCategory enum
  - Progressive 3-tier fallback on timeout/error
  - Retry logic for low-confidence analyses
  - Priority-based analysis ordering (critical/blocker failures first)
  - Structured audit logging with timing and decision rationale
"""
import asyncio
import copy
import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.agents.base import BaseAgent
from app.agents.consistency import (
    check_analysis_consistency,
    log_consistency_failures,
)
from app.core.config import settings
from app.db.postgres import AsyncSessionLocal
from app.models.agent_contracts import AnalysisAgentOutput, validate_agent_contract
from app.models.postgres import (
    AIAnalysis,
    AgentPipelineRun,
    AgentStageResult,
    TestCase,
)
from app.services.agent import run_triage_agent
from app.services.artifact_store import store_artifact
from app.services.category_normalizer import normalize_category_in_analysis
from app.services.confidence_validation import (
    engine_label,
    stringify_value,
    validate_confidence,
)
from app.services.failure_category_sync import (
    analysis_attempt_requires_unknown_target,
    apply_human_category as _apply_human_category,
    mirror_release_category as _mirror_category_to_test_case,
    withhold_ai_category as _withhold_category_from_test_case,
)
from app.services.kind_evidence import release_safe_analysis
from app.services.prompt_registry import prompt_versions_used as _prompt_versions_used
from app.services.same_failure import answer_for_same_failure, is_shareable, same_failure_key
from app.services.step_llm_budget import StepLLMBudget

import structlog

logger = structlog.get_logger("agents.analysis")

# Priority weights for analysis ordering (higher = analyzed first)
_SEVERITY_PRIORITY = {
    "BLOCKER": 100,
    "CRITICAL": 80,
    "NORMAL": 50,
    "MINOR": 30,
    "TRIVIAL": 10,
}

# Minimum confidence to skip retry
_RETRY_CONFIDENCE_THRESHOLD = 40

# Maximum retries for low-confidence analyses
_MAX_ANALYSIS_RETRIES = 1

# Non-LLM engines and deterministic fallbacks are repeatable; retrying them
# just burns CPU/LLM fallback budget and returns the same low-confidence answer.
_DETERMINISTIC_ANALYSIS_ENGINES = {"rules", "ml", "blocked"}
# D-156 (review F6): the per-test ``mode_used`` values that are an engine
# answering (analysis_router: llm | ml | rules). Not engines: "hint"
# (classification_hint_service), "human_corrected" (analysis_corrections) and
# "unknown" (no engine recorded). Only these count towards a "mixed" stage.
_ANSWERING_ENGINES = frozenset({"llm", "ml", "rules"})
_METADATA_CACHE_TTL_SECONDS = 30
_METADATA_CACHE_MAX_ENTRIES = 64
_METADATA_CACHE: dict[str, tuple[float, dict[str, dict]]] = {}
_ANALYSIS_LATENCY_EWMA_BY_PROVIDER: dict[str, float] = {}
_LOCAL_LLM_PROVIDERS = {"ollama", "lmstudio", "localai"}
_REMOTE_LLM_PROVIDERS = {"openai", "gemini", "anthropic"}
_HIGH_LATENCY_SECONDS = 20.0
_LOW_LATENCY_SECONDS = 4.0
# D-144: the tiered root-cause path makes up to two model calls in sequence,
# the small model's verdict and then the escalated explanation. Each call is
# bounded on its own by the configured per-call timeout (``BudgetedLLM`` stamps
# it on every provider call; the ReAct loop's ``max_execution_time`` is the
# same value), so the per-test guard allows one timeout per call instead of
# splitting one timeout across both.
_TIERED_MODEL_CALLS = 2


def _progressive_tier1_timeout(timeout: int | float) -> int:
    """The quick classification's own timeout after a timed-out analysis."""
    return max(1, min(30, int(timeout) // 2))


#: A test's guard never drops below this, even with the pipeline deadline
#: almost reached (review finding 2: the bound must never go negative).
_MIN_OPERATION_SECONDS = 1.0


def _seconds_to_deadline(state: dict) -> float | None:
    """Seconds left before the pipeline's own deadline, or None (no deadline)."""
    deadline_ts = float(state.get("pipeline_deadline_ts") or 0.0)
    return deadline_ts - time.monotonic() if deadline_ts else None


#: Where ``Settings`` reads its env file (``model_config["env_file"]``).
_ENV_FILES: tuple[str, ...] = (".env",)
_CONCURRENCY_ENV = "LLM_MAX_CONCURRENT_ANALYSES"


def _concurrency_set_by_operator() -> bool:
    """Whether the operator set LLM_MAX_CONCURRENT_ANALYSES (env or env file).

    D-144 / review finding 11: ``settings.model_fields_set`` gains the name on
    ANY assignment (a test's monkeypatch, a runtime override) and keeps it, so
    it cannot tell "set by the operator" from "assigned once". This reads the
    sources ``Settings`` reads, the same way (an empty value counts as unset,
    ``env_ignore_empty``).
    """
    if os.environ.get(_CONCURRENCY_ENV, "").strip():
        return True
    try:
        from dotenv import dotenv_values

        for path in _ENV_FILES:
            if os.path.isfile(path) and str(dotenv_values(path).get(_CONCURRENCY_ENV) or "").strip():
                return True
    except Exception:  # noqa: BLE001 -- an unreadable env file is "not set"
        return False
    return False


def _hash_text(value: object) -> str | None:
    """Return a stable SHA-256 hash for audit fingerprints without raw text."""
    if value is None:
        return None
    text = str(value)
    if not text:
        return None
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def _hash_json(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8", errors="ignore")).hexdigest()


def _frozen_model_field(state: dict, key: str, default: Any) -> Any:
    """``provider``/``model`` from the pipeline's frozen mode snapshot.

    W04 AIC-04: the snapshot records the EFFECTIVE values (Admin → AI → AI configuration over
    env). A state without one (direct callers, unit harnesses) keeps the env
    value it always recorded.
    """
    resolution = state.get("analysis_mode_resolution") if isinstance(state, dict) else None
    value = resolution.get(key) if isinstance(resolution, dict) else None
    return value if isinstance(value, str) and value else default


def _effective_provider(state: dict) -> str:
    """The frozen effective provider, lower-cased (``unknown`` when none)."""
    return str(_frozen_model_field(state, "provider", settings.LLM_PROVIDER) or "unknown").lower()


def _only_replace_unknown(analysis: dict, routing_metadata: dict):
    """The ``ON CONFLICT`` condition for one upsert.

    A failed attempt may fill an empty or UNKNOWN row but never replaces a real
    answer. In Auto mode with no reachable model the deep run stored
    zero-confidence stubs over good rules results ("FLAKY -> UNKNOWN,
    confidence 85 -> 0"), then reported a confident Go on top of them (D-84).
    The attempt still reaches the version history.
    """
    if not analysis_attempt_requires_unknown_target(analysis, routing_metadata):
        return None
    category = AIAnalysis.__table__.c.failure_category
    return category.is_(None) | (category == AnalysisAgent.UNKNOWN_CATEGORY)


def _metadata_cache_key(tc_ids: list[str], project_id=None) -> str:
    return _hash_json({
        "project_id": str(project_id) if project_id is not None else None,
        "test_case_ids": sorted(str(tc_id) for tc_id in tc_ids),
    })


def _metadata_cache_get(cache_key: str) -> dict[str, dict] | None:
    cached = _METADATA_CACHE.get(cache_key)
    if not cached:
        return None
    cached_at, payload = cached
    if time.monotonic() - cached_at > _METADATA_CACHE_TTL_SECONDS:
        _METADATA_CACHE.pop(cache_key, None)
        return None
    return copy.deepcopy(payload)


def _metadata_cache_set(cache_key: str, payload: dict[str, dict]) -> None:
    if len(_METADATA_CACHE) >= _METADATA_CACHE_MAX_ENTRIES:
        oldest_key = min(_METADATA_CACHE, key=lambda key: _METADATA_CACHE[key][0])
        _METADATA_CACHE.pop(oldest_key, None)
    _METADATA_CACHE[cache_key] = (time.monotonic(), copy.deepcopy(payload))


class AnalysisAgent(BaseAgent):
    stage_name = "root_cause_analysis"
    UNKNOWN_CATEGORY = "UNKNOWN"

    @staticmethod
    def _max_failures_analyzed(state: dict) -> int | None:
        """Return the frozen Root Cause cap, or no cap for legacy runs."""
        snapshots = state.get("resolved_agent_configs")
        snapshot = (
            snapshots.get("agent.root_cause_analysis.v1")
            if isinstance(snapshots, dict)
            else None
        )
        config = snapshot.get("config") if isinstance(snapshot, dict) else None
        if not isinstance(config, dict):
            legacy = state.get("workflow_agent_configs")
            config = (
                legacy.get("agent.root_cause_analysis.v1")
                if isinstance(legacy, dict)
                else None
            )
        thresholds = config.get("thresholds") if isinstance(config, dict) else None
        limit = (
            thresholds.get("max_failures_analyzed")
            if isinstance(thresholds, dict)
            else None
        )
        if isinstance(limit, bool) or not isinstance(limit, int):
            return None
        return max(1, int(limit))

    async def run(self, state: dict) -> dict:
        pipeline_run_id = state["pipeline_run_id"]
        project_id = state["project_id"]
        failed_ids: list[str] = state.get("failed_test_ids", [])
        step_budget: StepLLMBudget | None = None
        if state.get("step_llm_budget") is not None:
            try:
                step_budget = StepLLMBudget.from_state(state["step_llm_budget"])
            except ValueError:
                step_budget = StepLLMBudget(limit=0)

        await self.mark_stage_running(pipeline_run_id)

        # Tier 1 item 2 — LLM cost budget enforcement. Evaluate the quota
        # BEFORE the first classification so every test in this stage sees
        # the same mode. A downgrade here is recorded as a decision log
        # entry so the Run Intelligence "Decision Trail" drawer explains
        # why the AI ran in reduced mode without operators having to grep
        # Prometheus.
        from app.services.llm_cost_budget import CapDecision, check_and_apply_cap
        if state.get("_cost_budget_prechecked"):
            cap_decision = CapDecision(
                action=str(state.get("_cost_budget_action") or "PRECHECKED"),
                mode_override=state.get("_cost_budget_mode_override"),
                block=bool(state.get("_cost_budget_block")),
                rationale=str(state.get("_cost_budget_rationale") or ""),
                utilization_pct=float(
                    state.get("_cost_budget_utilization_pct") or 0.0
                ),
            )
        else:
            cap_decision = await check_and_apply_cap(project_id)
        if cap_decision.is_capped():
            await self.log_decision(
                pipeline_run_id,
                decision_point="llm_cost_budget_cap",
                chosen=cap_decision.action,
                rationale=cap_decision.rationale,
                context={
                    "utilization_pct": cap_decision.utilization_pct,
                    "mode_override": cap_decision.mode_override,
                    "block": cap_decision.block,
                },
            )
        # Stash on state so _analyse_one can see it without a second DB hit.
        state["_cost_budget_mode_override"] = cap_decision.mode_override
        state["_cost_budget_block"] = cap_decision.block

        await self.broadcast_progress(
            project_id,
            {
                "status": "running",
                "message": f"Running root-cause analysis on {len(failed_ids)} failed test(s)...",
            },
        )

        if not failed_ids:
            await self.mark_stage_done(
                pipeline_run_id,
                result_data={"analysed": 0},
                project_id=project_id,
            )
            return validate_agent_contract(
                AnalysisAgentOutput,
                {
                    "analyses": {},
                    "completed_stages": ["root_cause_analysis"],
                    "errors": [],
                    "current_stage": "summary",
                },
                agent_name=self.stage_name,
                confidence=100,
                decision_reason="no_failed_tests",
            )

        # Hard block short-circuits the entire stage. Return an empty result
        # set with a stage_quality marker so the summary agent can explain
        # the gap instead of pretending all tests passed.
        if cap_decision.block:
            await self.mark_stage_done(
                pipeline_run_id,
                result_data={
                    "analysed": 0,
                    "stage_quality": "cost_budget_blocked",
                    "blocked_reason": cap_decision.rationale,
                },
                analysis_mode="blocked",
                fallback_reason=cap_decision.rationale[:200],
                project_id=project_id,
            )
            return validate_agent_contract(
                AnalysisAgentOutput,
                {
                    "analyses": {},
                    "completed_stages": ["root_cause_analysis"],
                    "errors": [],
                    "stage_errors": {"root_cause_analysis": [cap_decision.rationale]},
                    "stage_quality": "cost_budget_blocked",
                    "current_stage": "summary",
                },
                agent_name=self.stage_name,
                fallback_used=True,
                confidence=0,
                decision_reason="cost_budget_blocked",
            )

        # Fetch enriched test metadata (error_message, severity, flakiness history)
        test_meta = await self._fetch_test_metadata(failed_ids, project_id)

        # Learning loop: fetch human corrections FRESH each run (not via the
        # cached metadata) so a just-submitted correction takes effect
        # immediately. Stashed on state; _analyse_one applies it by fingerprint,
        # bypassing the known-wrong AI path. Best-effort, never blocks analysis.
        state["_human_corrections"] = await self._fetch_human_corrections(project_id, test_meta)
        # W07 FAIL-10: the project's enabled classification hints, loaded once
        # per pipeline like the corrections (THIS project's only). _analyse_one
        # applies a matching hint before any engine runs; a correction of the
        # same test still wins. Best-effort: an error means no hints.
        state["_classification_hints"] = await self._fetch_classification_hints(project_id)

        # Sort by priority: blockers/critical first, then by severity
        all_prioritized_ids = self._prioritize_tests(failed_ids, test_meta)
        failure_limit = self._max_failures_analyzed(state)
        prioritized_ids = (
            all_prioritized_ids[:failure_limit]
            if failure_limit is not None
            else all_prioritized_ids
        )
        threshold_skipped = all_prioritized_ids[len(prioritized_ids):]
        if threshold_skipped:
            await self.log_decision(
                pipeline_run_id,
                decision_point="max_failures_analyzed",
                chosen=str(len(prioritized_ids)),
                rationale=(
                    f"the frozen agent configuration limits root-cause analysis to "
                    f"{failure_limit} of {len(all_prioritized_ids)} failed tests"
                ),
                context={
                    "configured_limit": failure_limit,
                    "analysed": len(prioritized_ids),
                    "not_analysed": len(threshold_skipped),
                },
            )

        resolved_mode = str(state.get("analysis_mode_resolved") or "auto").lower()
        if (
            cap_decision.mode_override not in ("ml", "rules")
            and resolved_mode not in ("ml", "rules")
        ):
            try:
                uuid.UUID(str(project_id))
            except ValueError:
                # Unit/in-process callers historically use symbolic ids. They
                # have no project row to resolve; preserve that legacy entry
                # point while durable pipeline runs (UUID ids) use tier policy.
                logger.debug("root_cause_tier_resolution_skipped_for_symbolic_ids")
            else:
                routing_inputs = await self._routing_inputs(
                    project_id=str(project_id),
                    pipeline_run_id=str(pipeline_run_id),
                )
                state["_root_cause_tier_context"] = (
                    *routing_inputs,
                    step_budget,
                    "llm" if state.get("model_tier_override") == "llm" else None,
                )

        concurrency_policy = await self._resolve_adaptive_concurrency(state, len(prioritized_ids))
        concurrency = concurrency_policy["concurrency"]
        semaphore = asyncio.Semaphore(concurrency)
        await self.log_decision(
            pipeline_run_id,
            decision_point="analysis_concurrency_policy",
            chosen=str(concurrency),
            rationale=concurrency_policy["rationale"],
            context=concurrency_policy,
        )
        results_list = []
        # Wall-clock budget. This stage is the one that can consume a whole
        # pipeline on its own: with a local provider it runs 3-wide at up to
        # AI_TIMEOUT_SECONDS each, so a few dozen failures outlast the Celery
        # soft limit and get the entire task retried rather than degraded.
        # Checking between batches stops the stage taking on NEW work; every
        # test it never reached still gets a stored, zero-confidence record so
        # the gap is visible instead of silently absent.
        # F-7: one gather over every test, bounded by the semaphore that already
        # limits concurrency. The previous per-batch gather added a barrier the
        # semaphore did not need -- the slowest test in each batch idled the
        # rest, so the stage cost the SUM of per-batch maxima rather than total
        # work divided by concurrency.
        #
        # The budget check that used to sit between batches becomes two checks,
        # because there are two distinct cases:
        #
        #   already gone before the stage starts  -- caught here, so no task is
        #       launched merely to discard itself;
        #   expires while the stage is running    -- caught inside _analyse_one,
        #       AFTER semaphore acquisition. It has to be there: a task
        #       evaluates it when it actually gets a slot, and a check before
        #       acquisition would let every queued task pass at t=0 and then run
        #       long past the deadline. This is finer-grained than the per-batch
        #       check it replaces -- the stage stops taking on new work at the
        #       next freed slot, not the next batch boundary.
        # Issue 1010: failures that are the same failure are put to the model
        # once. The first of each kind (by priority) is analysed with the rest;
        # the others then take its answer, which costs no call.
        same_as = self._same_failures(prioritized_ids, test_meta, state)
        state["_same_failure_as"] = same_as
        state["_shared_answers"] = {}

        async def analyse(ids: list[str]) -> list[Any]:
            return list(await asyncio.gather(
                *(
                    self._analyse_with_retry(semaphore, tc_id, test_meta.get(tc_id, {}), state)
                    for tc_id in ids
                ),
                return_exceptions=True,
            ))

        deadline_ts = float(state.get("pipeline_deadline_ts") or 0.0)
        if deadline_ts and time.monotonic() >= deadline_ts:
            results_list = [
                self._build_budget_exhausted_analysis() for _ in prioritized_ids
            ]
        else:
            try:
                first = [tc_id for tc_id in prioritized_ids if tc_id not in same_as]
                by_id = dict(zip(first, await analyse(first)))
                if same_as:
                    by_id.update(zip(same_as, await analyse(list(same_as))))
                results_list = [by_id[tc_id] for tc_id in prioritized_ids]
            except Exception as gather_exc:  # pragma: no cover - gather itself failing
                logger.error("asyncio_gather_failed", error=str(gather_exc))
                results_list = [gather_exc] * len(prioritized_ids)

        budget_skipped = [
            tc_id
            for tc_id, result in zip(prioritized_ids, results_list)
            if isinstance(result, dict) and result.get("budget_exhausted")
        ]
        if budget_skipped:
            analysed = len(prioritized_ids) - len(budget_skipped)
            logger.warning(
                "analysis_budget_exhausted",
                pipeline_run_id=pipeline_run_id,
                analysed=analysed,
                not_analysed=len(budget_skipped),
            )
            await self.log_decision(
                pipeline_run_id,
                decision_point="analysis_budget_exhausted",
                chosen="stop_starting_analyses",
                rationale=(
                    f"wall-clock budget exhausted after {analysed} of "
                    f"{len(prioritized_ids)} tests; the rest are recorded unanalysed"
                ),
                context={"analysed": analysed, "not_analysed": len(budget_skipped)},
            )
        # Working notes of this stage, not part of the pipeline's state.
        state.pop("_shared_answers", None)
        state.pop("_same_failure_as", None)
        analyses: dict[str, dict] = {}
        errors: list[str] = []
        timed_out = 0
        retried = 0
        low_confidence = 0
        error_count = 0
        # W04 AIC-03: the threshold the pipeline froze at start.
        from app.services.pipeline_ai_scope import state_confidence_threshold

        low_confidence_threshold = state_confidence_threshold(state)[0]
        from app.services.privacy_service import sanitize_for_logging
        for tc_id, result in zip(prioritized_ids, results_list):
            if isinstance(result, BaseException):
                error_count += 1
                # Exception messages may contain stack traces, payload snippets,
                # URLs, or raw customer data. Strip PII before persisting the
                # error on state — it later flows through logs and any LLM-
                # assisted debugging view.
                safe_msg = sanitize_for_logging(str(result))
                errors.append(f"Analysis failed for {tc_id}: {safe_msg}")
                analyses[tc_id] = {"error": safe_msg, "confidence_score": 0}
            else:
                analyses[tc_id] = result

            # FR-001: carry the test's identity alongside its classification.
            #
            # `test_meta` already holds the name and suite — they are used to
            # prioritise and to build the classifier payload — but only the
            # classifier's own result was stored here. Every downstream reader
            # (the summary prompt above all) therefore had a category and a
            # confidence with no way to say WHICH test they belonged to, which
            # is why generated reports counted failures without ever naming one.
            meta = test_meta.get(tc_id) or {}
            # Read the per-test counters off the STORED analysis, never off
            # ``result``. On the exception branch above ``result`` IS the
            # BaseException, while ``analyses[tc_id]`` is the error dict we just
            # synthesised — so the old ``result.get("timed_out")`` raised
            # AttributeError and killed the whole stage because ONE test's task
            # failed. The guard read ``analyses.get(tc_id)`` (always a dict by
            # then) and so never protected the calls beneath it.
            #
            # The stored dict is also the honest source: it is what gets
            # persisted and what every downstream reader sees.
            analysis = analyses.get(tc_id)
            if isinstance(analysis, dict):
                analysis.setdefault("test_name", meta.get("test_name"))
                analysis.setdefault("suite_name", meta.get("suite_name"))
                if analysis.get("timed_out"):
                    timed_out += 1
                    error_count += 1
                if analysis.get("retry_count", 0) > 0:
                    retried += 1
                if analysis.get("confidence_score", 0) < low_confidence_threshold:
                    low_confidence += 1

        # Batch persist all analyses in chunked upserts (single session)
        unsaved = len(await self._batch_upsert_analyses(
            analyses,
            eval_manifest_checksum=state.get("eval_manifest_checksum"),
            project_id=project_id,
            pipeline_run_id=pipeline_run_id,
        ))

        # P2-4: Explicit error propagation — determine stage quality
        total_analysed = len(prioritized_ids)
        error_ratio = error_count / max(total_analysed, 1)
        stage_quality = "degraded" if error_ratio > 0.3 else "normal"
        if threshold_skipped:
            errors.append(
                f"{len(threshold_skipped)} of {len(all_prioritized_ids)} failed tests were not "
                f"analysed: max_failures_analyzed={failure_limit}"
            )
            stage_quality = "degraded"
        if budget_skipped:
            # Recorded as a stage error, not folded into error_ratio: these
            # tests did not fail analysis, they never got one. Saying so
            # explicitly is what puts root_cause_analysis into the decision
            # report's missing_or_failed_specialists and degrades the report.
            errors.append(
                f"{len(budget_skipped)} of {total_analysed} failed tests were not "
                "analysed: the pipeline wall-clock budget was exhausted"
            )
            stage_quality = "degraded"
        if unsaved:
            # The answers exist, but every page reads them from the database.
            errors.append(
                f"{unsaved} of {total_analysed} analyses could not be saved, so the run does not show them"
            )
            stage_quality = "degraded"
        stage_errors: dict[str, list[str]] = {}
        if errors:
            stage_errors["root_cause_analysis"] = errors

        # Summarise routing across all analyses — the dominant mode is what
        # ran for the majority; fallbacks are tallied separately so degradation
        # is visible on the stage row without joining the event log.
        mode_counts: dict[str, int] = {}
        fallback_count = 0
        for a in analyses.values():
            audit = a.get("_audit") or {}
            m = audit.get("analysis_mode") or "unknown"
            mode_counts[m] = mode_counts.get(m, 0) + 1
            if audit.get("fallback_from"):
                fallback_count += 1
        dominant_mode = max(mode_counts, key=mode_counts.get) if mode_counts else None
        # D-156: three rules answers and one model answer used to read "rules".
        # When the tests ran on more than one engine the stage says "mixed" and
        # the split stays in result_data.mode_distribution (the decision trail
        # exposes it per stage). Only an engine that answered counts towards
        # "mixed" (_ANSWERING_ENGINES): a QA lead's hint, a replayed human
        # correction or an unrecorded engine ("unknown") is not a second engine.
        recorded_engines = [m for m in mode_counts if m in _ANSWERING_ENGINES]
        stage_mode = "mixed" if len(recorded_engines) > 1 else dominant_mode
        stage_fallback_reason = (
            f"{fallback_count}/{total_analysed} tests fell back from requested engine"
            if fallback_count else None
        )
        self._record_latency_feedback(analyses, state)

        await self.mark_stage_done(
            pipeline_run_id,
            result_data={
                "analysed": len(analyses),
                "errors": len(errors),
                "timed_out": timed_out,
                "retried": retried,
                "low_confidence": low_confidence,
                "stage_quality": stage_quality,
                "error_ratio": round(error_ratio, 3),
                "mode_distribution": mode_counts,
                "fallback_count": fallback_count,
                "adaptive_concurrency": concurrency_policy,
                "budget_skipped": len(budget_skipped),
                "config_skipped": len(threshold_skipped),
                "not_saved": unsaved,
                "same_failure_reused": sum(
                    1 for a in analyses.values() if (a.get("_audit") or {}).get("same_failure_as")
                ),
            },
            analysis_mode=stage_mode,
            fallback_reason=stage_fallback_reason,
            project_id=project_id,
        )

        quality_msg = ""
        if stage_quality == "degraded":
            quality_msg = f" (quality: DEGRADED — {error_count} of {total_analysed} tests had insufficient data)"
        await self.broadcast_progress(
            project_id,
            {
                "status": "completed",
                "message": f"Root-cause analysis complete: {len(analyses)} test(s) analysed"
                + (f", {timed_out} timed out" if timed_out else "")
                + (f", {retried} retried" if retried else "")
                + (f", {len(threshold_skipped)} skipped by config" if threshold_skipped else "")
                + (f", {unsaved} could not be saved" if unsaved else "")
                + quality_msg,
            },
        )

        confidence_values = [
            int(result.get("confidence_score") or 0)
            for result in analyses.values()
            if isinstance(result.get("confidence_score"), (int, float))
        ]
        evidence_refs = [
            {"type": "analysis", "id": str(test_id)}
            for test_id in sorted(analyses.keys())
        ]
        consistency_report = check_analysis_consistency(analyses, failed_ids)
        log_consistency_failures(consistency_report, pipeline_run_id=pipeline_run_id)
        evidence_refs.append(consistency_report.evidence_ref())

        contracted = validate_agent_contract(
            AnalysisAgentOutput,
            {
                "analyses": analyses,
                "completed_stages": ["root_cause_analysis"],
                "errors": errors,
                "stage_errors": stage_errors,
                "stage_quality": stage_quality,
                "low_confidence_count": low_confidence,
                "current_stage": "summary",
            },
            agent_name=self.stage_name,
            fallback_used=bool(fallback_count or errors),
            confidence=(
                int(sum(confidence_values) / len(confidence_values))
                if confidence_values else 0
            ),
            evidence_refs=evidence_refs,
            decision_reason=(
                "root_cause_analysis_completed"
                if stage_quality == "normal" else f"root_cause_analysis_{stage_quality}"
            ) + consistency_report.decision_suffix(),
        )
        if step_budget is not None:
            contracted["step_llm_budget"] = step_budget.as_state()
        return contracted

    def _prioritize_tests(
        self, failed_ids: list[str], test_meta: dict[str, dict]
    ) -> list[str]:
        """Sort failed test IDs by priority: severity, then historical failure count."""

        def _priority_key(tc_id: str) -> tuple[int, int]:
            meta = test_meta.get(tc_id, {})
            severity = (meta.get("severity") or "NORMAL").upper()
            severity_score = _SEVERITY_PRIORITY.get(severity, 50)
            # Higher historical failure count = higher priority
            hist_failures = meta.get("historical_failure_count", 0)
            return (-severity_score, -hist_failures)

        return sorted(failed_ids, key=_priority_key)

    @staticmethod
    def _same_failures(ids: list[str], test_meta: dict[str, dict], state: dict) -> dict[str, str]:
        """``{test: the test whose answer it takes}``, for the tests a model would be asked about.

        A person's correction, a project hint and the rules or ML engine cost no
        model call and answer for one test, so none of those is grouped.
        """
        from app.services.classification_hint_service import match_hint

        mode = state.get("_cost_budget_mode_override") or state.get("analysis_mode_resolved") or "auto"
        if str(mode).lower() in ("ml", "rules"):
            return {}
        corrected = state.get("_human_corrections") or {}
        hints = state.get("_classification_hints") or []
        leads: dict[tuple[str, ...], str] = {}
        same_as: dict[str, str] = {}
        for tc_id in ids:
            meta = test_meta.get(tc_id) or {}
            if corrected.get(meta.get("test_fingerprint")) or match_hint(meta, hints) is not None:
                continue
            try:
                key = same_failure_key(meta)
            except Exception as exc:  # noqa: BLE001 - an odd message is analysed on its own
                logger.warning("same_failure_key_failed", error_type=type(exc).__name__)
                key = None
            if key is None:
                continue
            lead = leads.setdefault(key, tc_id)
            if lead != tc_id:
                same_as[tc_id] = lead
        return same_as

    async def _same_failure_answer(self, tc_id: str, meta: dict, state: dict) -> dict | None:
        """The model's answer to the same failure of another test in this run, when there is one."""
        lead_id = (state.get("_same_failure_as") or {}).get(tc_id)
        shared = (state.get("_shared_answers") or {}).get(lead_id) if lead_id else None
        if lead_id is None or shared is None:
            return None
        answer, lead_name = shared
        await self.log_decision(
            state.get("pipeline_run_id", ""),
            decision_point="same_failure_reused",
            chosen=str(answer.get("failure_category") or "UNKNOWN"),
            rationale=f"This test failed with the same error as {lead_name or lead_id}; the model was asked once for both.",
            test_case_id=tc_id,
            context={"analysed_test_case_id": lead_id},
        )
        return answer_for_same_failure(answer, lead_id=lead_id, lead_name=lead_name, meta=meta)

    @staticmethod
    def _share_answer(tc_id: str, meta: dict, analysis: dict, state: dict) -> None:
        """Keep a model's answer, as it was given, for the tests that failed the same way."""
        answers = state.get("_shared_answers")
        if answers is None or tc_id not in (state.get("_same_failure_as") or {}).values():
            return
        if not is_shareable(analysis):
            # The tiered path already spent the group's classifier and
            # explanation calls. Record the review requirement for the
            # siblings without copying the failed reply or its tool evidence.
            routing = analysis.get("_routing") or {}
            if routing.get("fallback_reason") == "invalid_explanation" and tc_id not in answers:
                answers[tc_id] = ({
                    "root_cause_summary": "AI analysis could not complete. Review this group of failures manually.",
                    "failure_category": AnalysisAgent.UNKNOWN_CATEGORY,
                    "confidence_score": 0,
                    "requires_human_review": True,
                    "schema_validated": False,
                    "_routing": {
                        "mode_used": None, "mode_resolved": "llm",
                        "fallback_from": "llm", "fallback_reason": "invalid_explanation",
                    },
                }, meta.get("test_name"))
            return
        kept = answers.get(tc_id)
        # Asked twice (a low-confidence retry): the better answer, as for the test itself.
        if kept is None or (analysis.get("confidence_score") or 0) > (kept[0].get("confidence_score") or 0):
            answers[tc_id] = (copy.deepcopy(analysis), meta.get("test_name"))

    async def _resolve_adaptive_concurrency(self, state: dict, total_tests: int) -> dict:
        """Choose per-run analysis fan-out from engine, provider, latency, and circuit state."""
        base = max(1, int(settings.LLM_MAX_CONCURRENT_ANALYSES or 1))
        # Review finding 1: the provider the pipeline froze (Settings > AI
        # over env), not the env value; a state without a snapshot keeps env.
        provider = _effective_provider(state)
        mode = str(state.get("analysis_mode_resolved") or "auto").lower()
        if state.get("_cost_budget_mode_override") in ("ml", "rules"):
            mode = str(state["_cost_budget_mode_override"])

        concurrency = base
        reasons = [f"base={base}"]
        if mode in {"ml", "rules"}:
            concurrency = min(max(base, base * 4), 16)
            reasons.append(f"deterministic_mode={mode}")
        elif provider in _REMOTE_LLM_PROVIDERS:
            concurrency = min(max(base, base * 2), 8)
            reasons.append(f"remote_provider={provider}")
        elif provider in _LOCAL_LLM_PROVIDERS:
            # D-144: a local model shares one machine; parallel calls on a
            # processor slow each other into the timeout. One at a time unless
            # the operator set LLM_MAX_CONCURRENT_ANALYSES (a GPU host).
            if _concurrency_set_by_operator():
                concurrency = min(base, 3)
                reasons.append(f"local_provider={provider}")
            else:
                concurrency = 1
                reasons.append(f"local_provider={provider}; one at a time (LLM_MAX_CONCURRENT_ANALYSES not set)")

        latency_ewma = _ANALYSIS_LATENCY_EWMA_BY_PROVIDER.get(provider)
        if latency_ewma is not None:
            if latency_ewma >= _HIGH_LATENCY_SECONDS:
                concurrency = max(1, concurrency // 2)
                reasons.append(f"high_latency_ewma={latency_ewma:.3f}s")
            elif latency_ewma <= _LOW_LATENCY_SECONDS and provider in _REMOTE_LLM_PROVIDERS:
                concurrency = min(concurrency + 1, 8)
                reasons.append(f"low_latency_ewma={latency_ewma:.3f}s")

        concurrency = max(1, min(int(concurrency), max(total_tests, 1)))
        return {
            "concurrency": concurrency,
            "base_concurrency": base,
            "analysis_mode": mode,
            "provider": provider,
            "latency_ewma_seconds": latency_ewma,
            "rationale": "; ".join(reasons),
        }

    def _record_latency_feedback(self, analyses: dict[str, dict], state: dict | None = None) -> None:
        """Update provider latency EWMA from completed per-test audit metadata."""
        durations = [
            float((analysis.get("_audit") or {}).get("analysis_duration_seconds"))
            for analysis in analyses.values()
            if isinstance((analysis.get("_audit") or {}).get("analysis_duration_seconds"), (int, float))
        ]
        if not durations:
            return
        # Keyed by the same effective provider the concurrency reads.
        provider = _effective_provider(state or {})
        observed = sum(durations) / len(durations)
        previous = _ANALYSIS_LATENCY_EWMA_BY_PROVIDER.get(provider)
        _ANALYSIS_LATENCY_EWMA_BY_PROVIDER[provider] = (
            observed if previous is None else (previous * 0.7) + (observed * 0.3)
        )

    async def _analyse_with_retry(
        self,
        semaphore: asyncio.Semaphore,
        tc_id: str,
        meta: dict,
        state: dict,
    ) -> dict:
        """Run analysis with retry for low-confidence results."""
        result = await self._analyse_one(semaphore, tc_id, meta, state)

        if self._should_retry_analysis(result, meta):
            logger.info(
                "low_confidence_retry",
                confidence_score=result.get("confidence_score", 0),
                test_case_id=tc_id,
            )
            retry_result = await self._analyse_one(semaphore, tc_id, meta, state)
            # Keep the result with higher confidence
            if retry_result.get("confidence_score", 0) > result.get("confidence_score", 0):
                retry_result["retry_count"] = 1
                retry_result["previous_confidence"] = result.get("confidence_score", 0)
                return retry_result
            result["retry_count"] = 1

        return result

    def _should_retry_analysis(self, result: dict, meta: dict) -> bool:
        """Return True only when another LLM attempt can plausibly improve output."""
        if _MAX_ANALYSIS_RETRIES <= 0:
            return False
        if result.get("confidence_score", 0) >= _RETRY_CONFIDENCE_THRESHOLD:
            return False
        if result.get("timed_out") or result.get("error"):
            return False
        if not (meta.get("error_message") or meta.get("stack_trace") or meta.get("has_stack_trace")):
            return False

        audit = result.get("_audit") or {}
        routing = result.get("_routing") or {}
        if routing.get("execution_path") == "tiered_root_cause" or routing.get("same_failure_as"):
            return False
        analysis_mode = str(audit.get("analysis_mode") or result.get("analysis_engine") or "").lower()
        if analysis_mode in _DETERMINISTIC_ANALYSIS_ENGINES:
            return False
        if result.get("classified_by") in {"rules_engine", "pattern_heuristic"}:
            return False
        if result.get("cache_hit") or result.get("semantic_similarity") is not None:
            return False
        if result.get("fallback_tier"):
            return False

        # Retry LLM parse/schema failures and under-evidenced LLM answers. These
        # are the cases where a second provider call can produce better evidence.
        if result.get("schema_validated") is False or result.get("schema_validation_error"):
            return True
        # ``auto`` is the DEFAULT mode — when it reaches here every
        # deterministic / cached / fallback path has already returned
        # False above, so an ``auto`` result this far down was produced
        # by the LLM and is just as retryable as an explicit ``llm`` one.
        # Excluding it silently disabled low-confidence retry for the
        # default configuration. (Empty string = mode not recorded ⇒
        # treat as LLM, the historical default.)
        return analysis_mode in {"llm", "auto", ""}

    async def _analyse_one(
        self,
        semaphore: asyncio.Semaphore,
        tc_id: str,
        meta: dict,
        state: dict,
    ) -> dict:
        start_time = time.perf_counter()
        pipeline_run_id = state.get("pipeline_run_id", "")
        async with semaphore:
            # The mid-run half of the budget check (F-2), moved here from the
            # batch loop (F-7). It must be INSIDE the semaphore: a task
            # evaluates this when it actually gets a slot. Checked before
            # acquisition, every queued task would pass at t=0 and then run on
            # past the deadline.
            _deadline_ts = float(state.get("pipeline_deadline_ts") or 0.0)
            if _deadline_ts and time.monotonic() >= _deadline_ts:
                return self._build_budget_exhausted_analysis()
            logger.info(
                "Analysing test case",
                test_case_id=tc_id,
                test_name=meta.get("test_name", ""),
            )
            if meta.get("has_stack_trace") and not meta.get("stack_trace"):
                meta = {**meta, "stack_trace": await self._stack_trace_of(tc_id)}

            # Check analysis mode — dispatch to ML/Rules if LLM is disabled.
            # If the LLM cost budget (checked once at the top of run()) forced
            # a downgrade, it wins over the configured mode — every test in
            # this stage runs under the downgraded engine.
            from app.services.analysis_router import AnalysisMode
            budget_override = state.get("_cost_budget_mode_override")
            if budget_override in ("ml", "rules"):
                mode = budget_override
            else:
                mode = state.get("analysis_mode_resolved") or "auto"

            # Record the routing decision so downstream consumers (UI, reports)
            # can see *which* engine ran and why, without scraping logs.
            await self.log_decision(
                pipeline_run_id,
                decision_point="route_analysis_mode",
                chosen=mode,
                rationale=(
                    "LLM cost budget override forced this engine"
                    if budget_override in ("ml", "rules")
                    else "pipeline-start analysis mode snapshot"
                ),
                test_case_id=tc_id,
                context={
                    "severity": meta.get("severity"),
                    "mode_requested": state.get("analysis_mode_requested"),
                    "mode_resolved": state.get("analysis_mode_resolved"),
                    "mode_resolution": state.get("analysis_mode_resolution"),
                },
            )

            # Learning-loop short-circuit: if a human previously corrected this
            # logical test's classification, apply it instead of re-running the
            # (known-wrong) AI path. Flows through the same post-processing +
            # audit below so provenance is recorded like any other verdict.
            analysis = None
            correction = (state.get("_human_corrections") or {}).get(
                meta.get("test_fingerprint")
            )
            if correction:
                from app.services.analysis_corrections import build_corrected_analysis
                analysis = build_corrected_analysis(correction)
                await self.log_decision(
                    pipeline_run_id,
                    decision_point="apply_human_correction",
                    chosen=correction["corrected_category"],
                    rationale=(
                        "A prior human review corrected this test's classification; "
                        "applying it instead of re-running analysis."
                    ),
                    test_case_id=tc_id,
                    context={"feedback_id": correction.get("feedback_id")},
                )
            else:
                # W07 FAIL-10: a project classification hint (a QA lead's
                # "<field> contains <text> -> <category>") classifies the test
                # before ANY engine -- ML / rules ``classify_test``,
                # ``classify_root_cause_tiered`` and ``run_triage_agent`` are all
                # skipped below, so no model is called for it.
                from app.services.classification_hint_service import (
                    build_hint_analysis,
                    hint_rationale,
                    match_hint,
                )

                hint = match_hint(meta, state.get("_classification_hints") or [])
                if hint is not None:
                    analysis = build_hint_analysis(hint, meta)
                    await self.log_decision(
                        pipeline_run_id,
                        decision_point="apply_project_hint",
                        chosen=hint["category"],
                        rationale=hint_rationale(hint),
                        test_case_id=tc_id,
                        context={"hint_id": hint.get("id")},
                    )

            if analysis is None:
                analysis = await self._same_failure_answer(tc_id, meta, state)

            if analysis is not None:
                pass  # a correction, a hint or the same failure's answer: skip the classifier dispatch
            elif mode in (AnalysisMode.ML, AnalysisMode.RULES):
                # Non-LLM path: use analysis_router (no timeout needed, <5ms)
                from app.services.analysis_router import classify_test
                run_data = state.get("test_run_data") or {}
                analysis = await classify_test(
                    test_case={
                        "test_case_id": tc_id,
                        "pipeline_run_id": pipeline_run_id,
                        "test_name": meta.get("test_name", tc_id),
                        "suite_name": meta.get("suite_name"),
                        "error_message": meta.get("error_message"),
                        "stack_trace": meta.get("stack_trace"),
                        "duration_ms": meta.get("duration_ms"),
                        "severity": meta.get("severity"),
                    },
                    history=meta.get("flakiness_data"),
                    run_context={
                        "pass_rate": run_data.get("pass_rate", 0),
                        "failed_tests": run_data.get("failed_tests", 0),
                    },
                    mode=mode,
                )
            else:
                # Tiered model path: SLM owns category/confidence. The richer
                # ReAct LLM explanation runs only for low-confidence or
                # multi-artifact evidence cases.
                # W04 AIC-02: the Settings > AI timeout frozen at pipeline
                # start, tightened by an explicit project override for this agent.
                from app.services.pipeline_ai_scope import effective_llm_timeout

                llm_timeout = effective_llm_timeout(
                    state, agent_id="agent.root_cause_analysis.v1"
                )
                tier_context = state.get("_root_cause_tier_context")
                # D-144: one timeout per model call the operation can make
                # (see _TIERED_MODEL_CALLS); the legacy path makes one.
                operation_timeout: float = llm_timeout * (
                    _TIERED_MODEL_CALLS if tier_context is not None else 1
                )
                # Review finding 2: the deadline is checked only before a
                # test starts, and Celery hard-kills the pipeline soon after
                # it. A test started near the deadline gets only the time
                # left (never less than the floor).
                deadline_left = _seconds_to_deadline(state)
                if deadline_left is not None:
                    operation_timeout = max(
                        _MIN_OPERATION_SECONDS, min(operation_timeout, deadline_left)
                    )
                try:
                    from app.services.analysis_router import classify_root_cause_tiered

                    run_data = state.get("test_run_data") or {}
                    if tier_context is None:
                        operation = run_triage_agent(
                            test_case_id=tc_id,
                            test_name=meta.get("test_name", tc_id),
                            service_name=meta.get("suite_name"),
                            error_message=meta.get("error_message"),
                            stack_trace=meta.get("stack_trace"),
                            pipeline_run_id=pipeline_run_id,
                            run_id=str(state.get("test_run_id")) if state.get("test_run_id") else None,
                            project_id=str(state.get("project_id")) if state.get("project_id") else None,
                            test_fingerprint=meta.get("test_fingerprint"),
                            history=meta.get("flakiness_data"),
                        )
                    else:
                        (
                            resolved,
                            budget_remaining,
                            step_calls,
                            step_budget,
                            tier_override,
                        ) = tier_context
                        operation = classify_root_cause_tiered(
                            test_case={
                                "test_case_id": tc_id,
                                "pipeline_run_id": pipeline_run_id,
                                "run_id": str(state.get("test_run_id")) if state.get("test_run_id") else None,
                                "project_id": state.get("project_id"),
                                "test_fingerprint": meta.get("test_fingerprint"),
                                "test_name": meta.get("test_name", tc_id),
                                "suite_name": meta.get("suite_name"),
                                "error_message": meta.get("error_message"),
                                "stack_trace": meta.get("stack_trace"),
                            },
                            history=meta.get("flakiness_data"),
                            run_context={"run_id": state.get("test_run_id"), **run_data},
                            resolved=resolved,
                            budget_remaining_usd=budget_remaining,
                            step_llm_calls_remaining=step_calls,
                            step_budget=step_budget,
                            tier_override=tier_override,
                        )
                    analysis = await asyncio.wait_for(
                        operation,
                        timeout=operation_timeout,
                    )
                except asyncio.TimeoutError:
                    logger.warning(
                        "react_agent_timeout",
                        timeout_seconds=operation_timeout,
                        per_call_timeout_seconds=llm_timeout,
                        test_case_id=tc_id,
                        fallback="progressive",
                    )
                    # The quick classification also fits in what is left of
                    # the pipeline's deadline, or is skipped (0).
                    quick_timeout = _progressive_tier1_timeout(llm_timeout)
                    left_after = _seconds_to_deadline(state)
                    if left_after is not None:
                        quick_timeout = (
                            0 if left_after < _MIN_OPERATION_SECONDS
                            else min(quick_timeout, int(left_after))
                        )
                    analysis = await self._build_progressive_fallback(
                        tc_id, meta, timeout=llm_timeout, quick_timeout=quick_timeout
                    )
                    analysis = self._record_llm_timeout_routing(
                        analysis,
                        timeout=int(operation_timeout),
                        quick_timeout=quick_timeout,
                        mode_requested=state.get("analysis_mode_requested"),
                        mode_resolved=mode,
                    )
                except Exception as exc:
                    logger.error(
                        "react_agent_failed",
                        test_case_id=tc_id,
                        error=str(exc),
                    )
                    analysis = self._rules_after_model_error(
                        exc,
                        meta,
                        {"run_id": state.get("test_run_id"), **run_data},
                        mode_requested=state.get("analysis_mode_requested"),
                        mode_resolved=mode,
                    )

                self._share_answer(tc_id, meta, analysis, state)

            # Attach only server-loaded ordered history for P2-6 and release
            # consumers. The explicit empty value clears any model-supplied
            # flag/data when no fingerprint history was available.
            analysis["flakiness_data"] = meta.get("flakiness_data") or {}

            # Post-process: validate confidence and sanitize category
            tier_routing = analysis.get("_routing") or {}
            if (
                tier_routing.get("execution_path") == "tiered_root_cause"
                and pipeline_run_id
            ):
                await self.log_decision(
                    pipeline_run_id,
                    decision_point="root_cause_model_tier",
                    chosen=str(
                        tier_routing.get("explanation_tier")
                        or tier_routing.get("tier_used")
                    ),
                    rationale=": ".join(
                        str(part)
                        for part in (
                            tier_routing.get("escalation_trigger"),
                            tier_routing.get("model_tier_reason"),
                        )
                        if part
                    ) or "SLM classification accepted",
                    test_case_id=tc_id,
                    context={
                        key: tier_routing.get(key)
                        for key in (
                            "tier_requested",
                            "tier_used",
                            "classification_tier",
                            "explanation_tier",
                            "escalations",
                            "fallback_used",
                        )
                    },
                )
            analysis = self._validate_confidence(analysis)
            analysis = self._sanitize_category(analysis)

            # Record audit metadata. Includes the routing decision returned
            # by the router so callers can see which engine ran (and, on
            # fallback, which engine was requested and why it was swapped).
            elapsed = time.perf_counter() - start_time
            routing = analysis.get("_routing") or {}
            fingerprint_context = {
                "test_case_id": tc_id,
                "test_name": meta.get("test_name", tc_id),
                "suite_name": meta.get("suite_name"),
                "error_message_hash": _hash_text(meta.get("error_message")),
                "stack_trace_hash": _hash_text(meta.get("stack_trace")),
                "severity": meta.get("severity"),
                "mode_requested": state.get("analysis_mode_requested"),
                "mode_resolved": state.get("analysis_mode_resolved") or mode,
            }
            analysis["_audit"] = {
                "analysis_duration_seconds": round(elapsed, 3),
                "test_severity": meta.get("severity"),
                "had_error_message": bool(meta.get("error_message")),
                "had_stack_trace": bool(meta.get("stack_trace")),
                "historical_failure_count": meta.get("historical_failure_count", 0),
                # An explicit None means no engine answered (a stub): never credit the
                # frozen mode with it (S-A-1).
                "analysis_mode": routing["mode_used"] if "mode_used" in routing else mode,
                "mode_requested": state.get("analysis_mode_requested") or routing.get("mode_requested") or mode,
                "mode_resolved_at_pipeline_start": state.get("analysis_mode_resolved"),
                "mode_resolution": state.get("analysis_mode_resolution"),
                "mode_resolved": routing.get("mode_resolved"),
                "fallback_from": routing.get("fallback_from"),
                "fallback_reason": routing.get("fallback_reason"),
                "tier_requested": routing.get("tier_requested"),
                "tier_used": routing.get("tier_used"),
                "classification_tier": routing.get("classification_tier"),
                "explanation_tier": routing.get("explanation_tier"),
                "classification_provider": routing.get("classification_provider"),
                "classification_model": routing.get("classification_model"),
                "explanation_provider": routing.get("explanation_provider"),
                "explanation_model": routing.get("explanation_model"),
                "escalations": routing.get("escalations"),
                "escalation_trigger": routing.get("escalation_trigger"),
                "artifact_types": routing.get("artifact_types"),
                # US-15.2: the confidence-gate evaluation for THIS analysis
                # ({threshold, observed_confidence, passed, source}), recorded
                # by the router and refreshed against the post-adjustment
                # confidence by _validate_confidence. Persisted via
                # AIAnalysis.routing_metadata (JSONB) — no schema migration.
                "threshold_check": routing.get("threshold_check"),
                "input_fingerprints": {
                    "test_name_sha256": _hash_text(meta.get("test_name", tc_id)),
                    "suite_name_sha256": _hash_text(meta.get("suite_name")),
                    "error_message_sha256": _hash_text(meta.get("error_message")),
                    "stack_trace_sha256": _hash_text(meta.get("stack_trace")),
                    "classification_context_sha256": _hash_json(fingerprint_context),
                },
                # Registry-derived version tags (AI-F2): v<version>:<hash12>
                # of the exact prompt bytes in use, plus the code-level agent
                # version label.
                "prompt_versions": {
                    **_prompt_versions_used(
                        "react_triage", "fast_classifier_system",
                    ),
                    "analysis_agent": "agents.analysis_agent:v2",
                },
                # W04 AIC-04: the EFFECTIVE provider/model frozen in the
                # pipeline's mode snapshot (stored Settings > AI over env).
                "model_config_snapshot": {
                    "provider": _frozen_model_field(state, "provider", settings.LLM_PROVIDER),
                    "model": _frozen_model_field(state, "model", settings.LLM_MODEL),
                    "temperature": settings.LLM_TEMPERATURE,
                    "max_tokens": settings.LLM_MAX_TOKENS,
                },
                "confidence_adjustments": analysis.pop("_confidence_adjustments", []),
                # AI-F4: basis of the confidence number — "heuristic_estimate"
                # (rules-engine band, no empirical calibration) vs "empirical".
                # None for LLM/ML paths that don't set it. Persisted via
                # AIAnalysis.routing_metadata (JSONB) — no schema migration.
                "confidence_basis": analysis.get("confidence_basis"),
                "confidence_rule_id": analysis.get("confidence_rule_id"),
                # W07 FAIL-10: which project hint classified the test (absent
                # otherwise), read verbatim into AnalysisProvenance.hint_*.
                **{
                    key: routing.get(key)
                    for key in ("hint_id", "hint_match_field", "hint_pattern", "hint_set_by", "same_failure_as")
                    if routing.get(key) is not None
                },
            }

            # AI-4: evidence-checklist enrichment of the derived failure kind.
            # Deterministic re-weighing of already-available signals (human
            # corrections, infra shape, fingerprint history, status,
            # classifier verdict) — NO extra LLM call. Persisted alongside
            # the rest of the _audit block via AIAnalysis.routing_metadata
            # (AI-F4 pattern, no migration). Best-effort: a failure here must
            # never lose the analysis itself.
            try:
                from app.services.kind_evidence import assemble_kind_evidence

                analysis["_audit"]["kind_evidence"] = assemble_kind_evidence(
                    analysis,
                    status=meta.get("status"),
                    error_message=meta.get("error_message"),
                    history=meta.get("flakiness_data"),
                    correction=(state.get("_human_corrections") or {}).get(
                        meta.get("test_fingerprint")
                    ),
                    prior_analyses=None,  # not enriched at write time; the
                    # read path recomputes with recall when the blob is absent
                )
            except Exception as evidence_exc:  # noqa: BLE001
                logger.debug(
                    "kind_evidence_assembly_failed",
                    test_case_id=tc_id,
                    error=str(evidence_exc),
                )

            # F-4 follow-up: record a fast-classifier failure in the decision
            # log, which is what the baseline harness reads. "low_confidence" is
            # deliberately included as a NON-failure outcome so the rate stays
            # honest -- an abstention is the classifier working, not breaking.
            classifier_outcome = analysis.get("_classifier_outcome")
            if classifier_outcome and pipeline_run_id:
                await self.log_decision(
                    pipeline_run_id,
                    decision_point=(
                        "classifier_schema_validation"
                        if classifier_outcome == "parse_failed"
                        else "classifier_call_outcome"
                    ),
                    chosen=classifier_outcome,
                    rationale=(
                        "fast classifier produced output that could not be parsed"
                        if classifier_outcome == "parse_failed"
                        else "fast classifier returned a usable verdict"
                        if classifier_outcome == "classified"
                        else f"fast classifier declined: {classifier_outcome}"
                    ),
                    test_case_id=tc_id,
                )

            # If the router recorded a fallback, surface it as a decision entry
            # so the stage-level decision_log reflects per-test anomalies.
            if routing.get("fallback_from") and pipeline_run_id:
                await self.log_decision(
                    pipeline_run_id,
                    decision_point="analysis_engine_fallback",
                    chosen=routing.get("mode_used") or "rules",
                    rationale=routing.get("fallback_reason") or "unspecified",
                    alternatives=[routing.get("fallback_from")],
                    test_case_id=tc_id,
                )

            # Store full analysis payload to object storage for large payloads
            pipeline_run_id = state.get("pipeline_run_id", "")
            if pipeline_run_id and len(str(analysis)) > 2000:
                artifact_uri = await store_artifact(
                    pipeline_run_id, "root_cause_analysis", tc_id, analysis,
                )
                if artifact_uri:
                    analysis["_artifact_uri"] = artifact_uri

            return analysis

    async def _routing_inputs(
        self,
        *,
        project_id: str,
        pipeline_run_id: str,
    ) -> tuple[object, float | None, int]:
        """Resolve project tier policy and the remaining stage budget once."""
        from app.services.agent_capability_registry import get_capability
        from app.services.agent_config_resolver import resolve_for_pipeline
        from app.services.pipeline_budget_service import (
            get_pipeline_budget_context,
            remaining_cost_usd,
        )

        project_uuid = uuid.UUID(str(project_id))
        agent_id = get_capability(self.stage_name).capability_id
        async with AsyncSessionLocal() as db:
            pipeline = (
                await db.execute(
                    select(AgentPipelineRun).where(AgentPipelineRun.id == pipeline_run_id)
                )
            ).scalar_one_or_none()
            resolved = await resolve_for_pipeline(
                db, pipeline, project_uuid, agent_id
            )
            stage = (
                await db.execute(
                    select(AgentStageResult).where(
                        AgentStageResult.pipeline_run_id == pipeline_run_id,
                        AgentStageResult.stage_name == self.stage_name,
                    )
                )
            ).scalar_one_or_none()

        metadata = (
            dict(pipeline.execution_metadata)
            if pipeline is not None and isinstance(pipeline.execution_metadata, dict)
            else {}
        )
        remaining = remaining_cost_usd(metadata)
        reservation_id = self._budget_reservations.get(pipeline_run_id)
        reservations = (metadata.get("budget_spend") or {}).get("reservations") or {}
        receipt = reservations.get(reservation_id) if reservation_id else None
        if remaining is not None and isinstance(receipt, dict):
            remaining += max(0.0, float(receipt.get("cost_usd") or 0.0))

        max_calls = int(resolved.config.budget.max_llm_calls_per_run)
        if stage is not None and isinstance(stage.allocated_budget, dict):
            if "max_llm_calls" in stage.allocated_budget:
                max_calls = min(
                    max_calls,
                    max(0, int(stage.allocated_budget.get("max_llm_calls") or 0)),
                )
        observed = int((get_pipeline_budget_context() or {}).get("observed_llm_calls") or 0)
        return resolved, remaining, max(0, max_calls - observed)

    async def _fetch_test_metadata(self, tc_ids: list[str], project_id=None) -> dict[str, dict]:
        """Fetch enriched test metadata including error details and flakiness history.

        ``project_id`` scopes the history read: without it no history is attached
        rather than one counted across every project (D-07).
        """
        cache_key = _metadata_cache_key(tc_ids, project_id)
        cached = _metadata_cache_get(cache_key)
        if cached is not None:
            logger.debug("analysis_metadata_cache_hit", test_count=len(tc_ids))
            return cached

        try:
            async with AsyncSessionLocal() as db:
                # Fetch core test case data + error info
                result = await db.execute(
                    select(
                        TestCase.id,
                        TestCase.test_name,
                        TestCase.suite_name,
                        TestCase.class_name,
                        TestCase.error_message,
                        TestCase.severity,
                        TestCase.test_fingerprint,
                        TestCase.status,
                        TestCase.duration_ms,
                        TestCase.stack_trace.is_not(None).label("has_stack_trace"),
                    ).where(TestCase.id.in_(tc_ids))
                )
                rows = result.all()

                meta: dict[str, dict] = {}
                fingerprints: dict[str, str] = {}  # tc_id -> fingerprint
                for row in rows:
                    meta[str(row.id)] = {
                        "test_name": row.test_name,
                        "suite_name": row.suite_name,
                        "class_name": row.class_name,
                        "error_message": row.error_message,
                        "severity": row.severity,
                        "test_fingerprint": row.test_fingerprint,
                        # FAILED-vs-BROKEN feeds the kind-evidence status_signal
                        # check (AI-4).
                        "status": getattr(row.status, "value", row.status),
                        "duration_ms": row.duration_ms,
                        # The trace itself is read when the test's turn comes:
                        # a run can have thousands of failures (_stack_trace_of).
                        "has_stack_trace": bool(row.has_stack_trace),
                    }
                    if row.test_fingerprint:
                        fingerprints[str(row.id)] = row.test_fingerprint

                # Fetch historical failure counts for prioritization
                if fingerprints:
                    await self._enrich_historical_counts(db, meta, fingerprints, project_id)

                _metadata_cache_set(cache_key, meta)
                return meta
        except Exception as db_exc:
            logger.error("fetch_test_metadata_failed", error=str(db_exc))
            return {}

    async def _fetch_human_corrections(
        self, project_id, test_meta: dict[str, dict]
    ) -> dict[str, dict]:
        """Return ``{test_fingerprint: correction}`` for the failing tests that a
        human previously reclassified. Best-effort: on any error (or no
        project), returns an empty map so analysis proceeds normally."""
        try:
            fingerprints = [
                m.get("test_fingerprint")
                for m in test_meta.values()
                if m.get("test_fingerprint")
            ]
            if not project_id or not fingerprints:
                return {}
            from app.services.analysis_corrections import get_corrections_for_fingerprints
            async with AsyncSessionLocal() as db:
                return await get_corrections_for_fingerprints(db, project_id, fingerprints)
        except Exception as exc:  # pragma: no cover — best-effort enrichment
            logger.debug("human_corrections_fetch_failed", error=str(exc))
            return {}

    async def _fetch_classification_hints(self, project_id) -> list[dict]:
        """W07 FAIL-10: the project's ENABLED classification hints, as plain
        dicts in precedence order, on a short session of their own (like the
        corrections). Best-effort: no project or any error means no hints, and
        analysis proceeds exactly as before."""
        try:
            pid = project_id if isinstance(project_id, uuid.UUID) else uuid.UUID(str(project_id))
        except (TypeError, ValueError, AttributeError):
            return []  # no (real) project: nothing to load, and no session opened
        try:
            from app.services.classification_hint_service import load_enabled_hints

            async with AsyncSessionLocal() as db:
                return await load_enabled_hints(db, pid)
        except Exception as exc:  # noqa: BLE001 — a hint read must never block analysis
            logger.warning("classification_hints_fetch_failed", error_type=type(exc).__name__)
            return []

    async def _enrich_historical_counts(
        self, db, meta: dict[str, dict], fingerprints: dict[str, str], project_id=None
    ) -> None:
        """Attach this project's recent, ordered history of each failing test.

        ``flakiness_data`` keeps ``pass_count`` / ``fail_count`` and adds the
        streak lengths and the intermittency label, so the rules engine can tell
        a test that broke from one that flips (D-02). The read is scoped to the
        run's project and the last 30 days (D-07); it used to count every
        project's rows with the same fingerprint, for all time.
        """
        if project_id is None:
            return
        try:
            from app.services.test_history_service import load_test_history

            history = await load_test_history(db, project_id, fingerprints.values())
            for tc_id, fp in fingerprints.items():
                if tc_id in meta:
                    stats = history.get(fp) or {"pass_count": 0, "fail_count": 0}
                    meta[tc_id]["historical_failure_count"] = stats["fail_count"]
                    meta[tc_id]["flakiness_data"] = stats
        except Exception as exc:
            logger.debug("historical_count_enrichment_failed", error=str(exc))

    async def _stack_trace_of(self, tc_id: str) -> str | None:
        """The stack trace the report carried for one test, as far as a prompt can hold it.

        Best-effort: a test can be analysed by its message alone, and the audit
        record says whether there was a trace.
        """
        from app.services.input_sanitizer import MAX_STACK_TRACE

        try:
            async with AsyncSessionLocal() as db:
                # One character more than the limit, so the cut is still marked.
                trace: str | None = await db.scalar(
                    select(func.substr(TestCase.stack_trace, 1, MAX_STACK_TRACE + 1)).where(
                        TestCase.id == tc_id
                    )
                )
                return trace
        except Exception as exc:  # noqa: BLE001 - see the docstring
            logger.warning(
                "stack_trace_read_failed", test_case_id=tc_id, error_type=type(exc).__name__
            )
            return None

    @staticmethod
    def _engine_label(analysis: dict) -> str:
        """Name the engine that actually produced this analysis.

        ``_validate_confidence`` post-processes the output of *every* engine,
        but its adjustment reasons were written as though an LLM had always
        run. On the rules path that put "LLM returned no evidence_references"
        into ``routing_metadata.confidence_adjustments`` of a record whose own
        ``llm_provider`` is ``none`` and ``analysis_mode`` is ``rules`` — a
        provenance record asserting a model call that never happened.

        Falls back to the neutral "analysis" rather than guessing, so an
        unrecognised mode never re-introduces a false claim.
        """
        return engine_label(analysis)

    def _validate_confidence(self, analysis: dict) -> dict:
        """Validate and adjust the confidence score based on evidence quality.

        The rules themselves live in ``services/confidence_validation`` because
        they are the product's policy about what a claim is worth, not a
        pipeline detail — and ``POST /api/v1/analyze`` persists confidences too.
        While this logic was a private method here, that endpoint stored the
        engine's raw number and overwrote the pipeline's validated one.
        """
        return validate_confidence(analysis)

    @staticmethod
    def _stringify_value(value) -> str:
        """Coerce an enum-like or scalar category value to a plain string."""
        return stringify_value(value)

    def _sanitize_category(self, analysis: dict) -> dict:
        """Validate failure_category against the FailureCategory enum.

        Delegates to the unified category_normalizer service which uses
        a deterministic alias map (no fuzzy matching).
        """
        return normalize_category_in_analysis(analysis)

    async def _build_progressive_fallback(
        self, tc_id: str, meta: dict, *, timeout: int | None = None,
        quick_timeout: int | None = None,
    ) -> dict:
        """
        3-tier progressive fallback when the full ReAct agent fails:
          Tier 1: Try FastClassifier (single LLM call, ~200ms)
          Tier 2: The rules engine, with the test's history
          Tier 3: Generic unknown fallback

        Tier 2 used to be a second keyword table of its own, with no history and
        its own confidences, so one failure read Flaky 85 in Rules mode and
        Product Bug 45 after a timeout (D-151). It is the rules engine now.

        ``timeout`` is the per-call LLM timeout (W04 AIC-02); tier 1 gets
        ``min(30, timeout // 2)``. D-144: that is a further model call AFTER
        the analysis's own limit expired, with its own timeout (inside the
        per-call limit). A test that falls back can therefore take its
        analysis limit plus this much; the tier-1 reason says so
        (``_record_llm_timeout_routing``). ``quick_timeout`` overrides tier 1's
        timeout (the caller fits it in the pipeline's remaining time); 0 skips
        tier 1.
        """
        error_msg = meta.get("error_message") or ""
        test_name = meta.get("test_name") or tc_id
        if timeout is None:
            from app.services.pipeline_ai_scope import effective_llm_timeout

            timeout = effective_llm_timeout(None, agent_id="agent.root_cause_analysis.v1")

        tier1_timeout = _progressive_tier1_timeout(timeout) if quick_timeout is None else quick_timeout

        # Tier 1: Fast classifier
        try:
            if tier1_timeout <= 0:
                raise TimeoutError("no time left before the pipeline deadline")
            from app.services.training.classifier import FastClassifier
            quick = await asyncio.wait_for(
                FastClassifier.classify(
                    test_name=test_name,
                    error_message=error_msg,
                    stack_trace=meta.get("stack_trace") or "",
                ),
                timeout=tier1_timeout,
            )
            if quick is not None:
                quick["fallback_tier"] = 1
                quick["fallback_reason"] = "timeout_fast_classifier"
                logger.info("progressive_fallback_tier1_ok", test_case_id=tc_id)
                return quick
        except Exception as exc:
            logger.debug(
                "progressive_fallback_tier1_failed",
                test_case_id=tc_id,
                error=str(exc),
            )

        # Tier 2: the rules engine, the same one Rules mode runs
        from app.services.analysis_router import _classify_rules

        heuristic = _classify_rules(meta, meta.get("flakiness_data"), None)
        if heuristic.get("failure_category") != self.UNKNOWN_CATEGORY:
            heuristic["fallback_tier"] = 2
            heuristic["fallback_reason"] = "timeout_rules_engine"
            logger.info("progressive_fallback_tier2_ok", test_case_id=tc_id)
            return heuristic

        # Tier 3: Generic fallback
        fallback = self._build_timeout_analysis(timeout)
        fallback["fallback_tier"] = 3
        fallback["fallback_reason"] = "timeout_generic"
        return fallback

    @staticmethod
    def _record_llm_timeout_routing(
        analysis: dict,
        *,
        timeout: int,
        mode_requested: Any,
        mode_resolved: Any,
        quick_timeout: int | None = None,
    ) -> dict:
        """Record an LLM timeout as an engine fallback (W04 AIC-02).

        The progressive fallback's own ``fallback_reason`` (``timeout_*``) sits
        on the analysis dict, not in ``_routing``, so ``_audit.fallback_from``
        stayed null, the ``analysis_engine_fallback`` decision never fired and
        the stage's ``fallback_count`` missed it.

        Tier 1 is still a model call: what timed out was the full investigation,
        so it reads "react_agent" -> "llm". Recording "llm" -> "llm" printed "The
        LLM was unavailable — this came from the LLM instead" (D-149). Tier 2 is
        the rules engine. Tier 3 is a canned stub no engine wrote, so it names
        none (S-A-1).
        """
        tier = analysis.get("fallback_tier")
        routing = dict(analysis.get("_routing") or {})
        used: str | None
        if tier == 1:
            used, source = "llm", "react_agent"
            reason = f"react_timeout: full investigation timed out after {int(timeout)} s"
            if quick_timeout:
                # D-144: the answer came from a further call after that limit
                # ("succeeded in 144 s" under a 120 s limit); say so.
                reason += f"; a quick classification then answered (allowed {int(quick_timeout)} s more)"
        else:
            used, source = ("rules" if tier == 2 else None), "llm"
            reason = f"llm_timeout: LLM timed out after {int(timeout)} s"
        routing.update({
            "mode_requested": mode_requested,
            "mode_resolved": mode_resolved,
            "mode_used": used,
            "fallback_from": source,
            "fallback_reason": reason,
        })
        analysis["_routing"] = routing
        return analysis

    def _build_timeout_analysis(self, timeout: int | None = None) -> dict:
        if timeout is None:
            from app.services.pipeline_ai_scope import effective_llm_timeout

            timeout = effective_llm_timeout(None, agent_id="agent.root_cause_analysis.v1")
        return {
            "root_cause_summary": f"Analysis timed out after {timeout}s. Manual review required.",
            "failure_category": self.UNKNOWN_CATEGORY,
            "backend_error_found": False,
            "pod_issue_found": False,
            "is_flaky": False,
            "confidence_score": 0,
            "recommended_actions": [
                "Re-run analysis with a faster LLM or higher timeout",
                "Review stack trace manually",
            ],
            "evidence_references": [],
            "requires_human_review": True,
            "timed_out": True,
            "tools_used": [],
        }

    def _build_budget_exhausted_analysis(self) -> dict:
        """The honest record for a failed test the stage never got to.

        The alternative — dropping these ids — would leave the run reporting a
        clean analysis over a subset of its failures with nothing saying so,
        which is the failure mode the deadline exists to prevent. A stored
        record with zero confidence keeps the test visible, keeps the coverage
        arithmetic honest, and flows through the same downstream readers as any
        other low-confidence verdict.
        """
        return {
            "root_cause_summary": (
                "Not analysed: the pipeline's wall-clock budget was exhausted "
                "before this test was reached. Re-run the analysis to classify it."
            ),
            "failure_category": self.UNKNOWN_CATEGORY,
            "backend_error_found": False,
            "pod_issue_found": False,
            "is_flaky": False,
            "confidence_score": 0,
            "recommended_actions": [
                "Re-run the AI analysis for this run",
                "Reduce the failure count or raise AI_PIPELINE_DEADLINE_SECONDS",
            ],
            "evidence_references": [],
            "requires_human_review": True,
            "budget_exhausted": True,
            "tools_used": [],
        }

    def _rules_after_model_error(
        self,
        exc: Exception,
        meta: dict,
        run_context: dict,
        *,
        mode_requested: str | None,
        mode_resolved: str | None,
    ) -> dict:
        """Classify with the rules engine when the model path raised.

        Auto promises "falls back to ML then rules". This path stored the
        "Analysis failed — manual review required" stub instead, so on an
        install with no reachable model every failure read as a product
        failure (D-01). The stub is kept only for a failure of the rules call
        itself, and then names no engine (S-A-1).
        """
        from app.services.analysis_router import _classify_rules
        from app.services.privacy_service import sanitize_for_persistence

        reason = sanitize_for_persistence(f"llm_error: {type(exc).__name__}")[:200]
        try:
            analysis = _classify_rules(meta, meta.get("flakiness_data"), run_context)
        except Exception as rules_exc:  # noqa: BLE001 — last resort below
            logger.error("rules_fallback_failed", error_type=type(rules_exc).__name__)
            analysis = self._build_error_analysis(exc)
            analysis["_routing"] = {
                "mode_requested": mode_requested,
                "mode_resolved": mode_resolved,
                "mode_used": None,
                "fallback_from": mode_resolved,
                "fallback_reason": reason,
            }
            return analysis
        analysis["_routing"] = {
            "mode_requested": mode_requested,
            "mode_resolved": mode_resolved,
            "mode_used": "rules",
            "fallback_from": mode_resolved,
            "fallback_reason": reason,
        }
        return analysis

    def _build_error_analysis(self, exc: Exception) -> dict:
        # This dict is persisted to AIAnalysis (root_cause_summary/error), so the
        # raw exception — which can carry DSNs, internal hostnames, or PII from the
        # failure text — must be sanitized before it crosses the persistence boundary.
        from app.services.privacy_service import sanitize_for_persistence

        safe_error = sanitize_for_persistence(str(exc))
        return {
            "root_cause_summary": "Analysis failed — manual review required.",
            "failure_category": self.UNKNOWN_CATEGORY,
            "backend_error_found": False,
            "pod_issue_found": False,
            "is_flaky": False,
            "confidence_score": 0,
            "recommended_actions": [
                "Review stack trace manually",
                "Check LLM service connectivity",
            ],
            "evidence_references": [],
            "requires_human_review": True,
            "error": safe_error,
            "tools_used": [],
        }

    async def _batch_upsert_analyses(
        self,
        analyses: dict[str, dict],
        chunk_size: int = 50,
        *,
        eval_manifest_checksum: str | None = None,
        project_id: str | None = None,
        pipeline_run_id: str | None = None,
    ) -> list[str]:
        """Batch upsert all analysis results in chunked commits (single session per chunk).

        Returns the ids of the tests whose analysis could not be saved. A
        refused chunk does not stop the others, so the caller has to say it.

        VIZ-212: once any chunk has committed, the project's analytics epoch
        is bumped — new ai_analysis rows feed the cached hours-saved model.

        AIH-01: each chunk also appends one ``ai_analysis_versions`` row per
        upserted test (trigger ``pipeline``, keyed by ``pipeline_run_id`` so a
        replayed pipeline adds nothing), flushed in the chunk's session before
        its commit. A history error never fails the upsert.
        """
        from app.services.ai_history_service import (
            snapshot_from_analysis_dict,
            stage_analysis_versions,
        )

        # An entry that holds only an error has no answer to save.
        items = [
            (tc_id, analysis) for tc_id, analysis in analyses.items()
            if analysis.get("root_cause_summary") or not analysis.get("error")
        ]
        if not items:
            return []

        not_saved: list[str] = []
        now = datetime.now(timezone.utc)
        pipeline_key: uuid.UUID | None = None
        if pipeline_run_id:
            try:
                pipeline_key = uuid.UUID(str(pipeline_run_id))
            except (TypeError, ValueError):
                pipeline_key = None
        committed = False
        for i in range(0, len(items), chunk_size):
            chunk = items[i:i + chunk_size]
            try:
                async with AsyncSessionLocal() as db:
                    snapshots = []
                    for tc_id, analysis in chunk:
                        # Persist the per-test decision audit so the trail UI
                        # can show "why did the AI route this test to engine X"
                        # without hitting the Mongo event log.
                        routing_metadata = dict(analysis.get("_audit") or {})
                        routing_metadata["eval_manifest_checksum"] = eval_manifest_checksum
                        release_analysis = release_safe_analysis(
                            analysis,
                            history=analysis.get("flakiness_data"),
                        )
                        # This field is release-facing in several readers that
                        # consume the stored row directly. Persist only the
                        # server-history verdict, never the model's flag.
                        analysis["is_flaky"] = release_analysis["is_flaky"]
                        if release_analysis.get("_release_category_withheld"):
                            analysis["requires_human_review"] = True
                            routing_metadata["release_category_status"] = (
                                "withheld_pending_corroboration"
                            )
                        else:
                            routing_metadata["release_category_status"] = "trusted"
                        routing_metadata["release_flakiness_status"] = "history_derived"
                        stmt = pg_insert(AIAnalysis).values(
                            test_case_id=tc_id,
                            root_cause_summary=analysis.get("root_cause_summary"),
                            failure_category=analysis.get("failure_category", "UNKNOWN"),
                            backend_error_found=analysis.get("backend_error_found", False),
                            pod_issue_found=analysis.get("pod_issue_found", False),
                            is_flaky=analysis.get("is_flaky", False),
                            confidence_score=analysis.get("confidence_score", 0),
                            recommended_actions=analysis.get("recommended_actions", []),
                            evidence_references=analysis.get("evidence_references", []),
                            tools_used=analysis.get("tools_used"),
                            role_actions=analysis.get("role_actions"),
                            llm_provider=analysis.get("llm_provider"),
                            llm_model=analysis.get("llm_model"),
                            requires_human_review=analysis.get("requires_human_review", True),
                            routing_metadata=routing_metadata,
                            created_at=now,
                        ).on_conflict_do_update(
                            index_elements=["test_case_id"],
                            set_={
                                "root_cause_summary": analysis.get("root_cause_summary"),
                                "failure_category": analysis.get("failure_category", self.UNKNOWN_CATEGORY),
                                "backend_error_found": analysis.get("backend_error_found", False),
                                "pod_issue_found": analysis.get("pod_issue_found", False),
                                "is_flaky": analysis.get("is_flaky", False),
                                "confidence_score": analysis.get("confidence_score", 0),
                                "recommended_actions": analysis.get("recommended_actions", []),
                                "evidence_references": analysis.get("evidence_references", []),
                                "tools_used": analysis.get("tools_used"),
                                "role_actions": analysis.get("role_actions"),
                                # AIH-01 (bug fix): a re-analysis by another model must
                                # name THAT model, and created_at is "last generated at".
                                "llm_provider": analysis.get("llm_provider"),
                                "llm_model": analysis.get("llm_model"),
                                "requires_human_review": analysis.get("requires_human_review", True),
                                "routing_metadata": routing_metadata,
                                "created_at": now,
                            },
                            where=_only_replace_unknown(analysis, routing_metadata),
                        ).returning(AIAnalysis.test_case_id)
                        write_result = await db.execute(stmt)
                        accepted = (
                            write_result is not None
                            and write_result.first() is not None
                        )
                        # PostgreSQL returns no row when ON CONFLICT's WHERE
                        # rejects a failed/UNKNOWN retry. Project only an
                        # accepted latest-row result in this transaction.
                        if accepted and analysis.get("human_corrected"):
                            await _apply_human_category(
                                db, tc_id, release_analysis.get("failure_category")
                            )
                        elif accepted and (
                            release_analysis.get("_release_category_withheld")
                            or release_analysis.get("failure_category") == self.UNKNOWN_CATEGORY
                        ):
                            await _withhold_category_from_test_case(db, tc_id)
                        elif accepted:
                            await _mirror_category_to_test_case(
                                db, tc_id, release_analysis.get("failure_category"),
                            )
                        try:
                            snapshots.append(
                                snapshot_from_analysis_dict(tc_id, analysis, routing_metadata)
                            )
                        except (TypeError, ValueError):
                            pass  # a malformed id is the upsert's problem, not history's
                    if snapshots:
                        from app.db.mongo import get_mongo_db

                        await stage_analysis_versions(
                            db,
                            snapshots,
                            trigger="pipeline",
                            pipeline_run_id=pipeline_key,
                            mongo=get_mongo_db(),
                            created_at=now,
                        )
                    await db.commit()
                    committed = True
            except Exception as exc:
                not_saved += [tc_id for tc_id, _ in chunk]
                logger.error(
                    "batch_upsert_failed",
                    chunk_start=i,
                    chunk_end=i + len(chunk),
                    error=str(exc),
                )
        if committed:
            from app.services.cache_service import bump_analytics_epoch

            await bump_analytics_epoch(project_id)
        return not_saved
