"""
Test Summary Agent — Stage 4 of the offline pipeline.

Generates a 4-layer structured report from anomaly-detection and root-cause-analysis outputs:

  Layer 1 — 3-sentence executive summary (for release managers / stakeholders)
  Layer 2 — Structured incident view  (what failed / likely cause / scope / criticality / release impact)
  Layer 3 — Evidence pack             (logs, stack traces, flaky history, similar failures)
  Layer 4 — Action plan               (mitigation / fix recommendation / validation / rollback guidance)

All 4 layers are stored in MongoDB[run_summaries] under their own keys.
"""
import asyncio
import hashlib
import json
import re
import structlog
import uuid
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Literal, Mapping, Optional

from pydantic import BaseModel
from sqlalchemy import select

from app.agents.base import BaseAgent
from app.agents.consistency import (
    check_summary_consistency,
    log_consistency_failures,
)
from app.core.config import settings
from app.core.metrics import model_escalations_total
from app.core.pass_rate import failing_count
from app.db.mongo import Collections, get_mongo_db
from app.db.postgres import AsyncSessionLocal
from app.models.agent_contracts import SummaryAgentOutput, validate_agent_contract
from app.models.postgres import AgentPipelineRun, AgentStageResult, TestCase, TestRun
from app.models.llm_schemas import (
    ActionPlan,
    EvidencePack,
    IncidentView,
    validate_llm_output_with_error,
)
from app.services.category_normalizer import normalize_category
from app.services.confidence_validation import failed_explanation
from app.services.evidence_catalogue import (
    build_evidence_catalogue,
    coverage_summary,
    ground_layer,
    render_catalogue,
)
from app.services.inline_invocation import SEEDED_STATUS, is_inline_state
from app.services.llm_factory import get_llm
from app.services.llm_json_parser import parse_llm_json
from app.services.model_router import choose_model, decide_escalation, provenance
from app.services.pipeline_ai_scope import effective_llm_timeout
from app.services.pipeline_budget_service import (
    get_pipeline_budget_context,
    remaining_cost_usd,
)
from app.services.step_llm_budget import StepLLMBudget
from app.services.prompt_registry import get_prompt, get_prompt_text
from app.services.redaction_service import redact_text
from app.services.resilience import truncate_to_token_budget, truncate_with_report
from app.services.untrusted_input import WRAP_OVERHEAD, wrap_untrusted


def _prompt_version_tag(prompt_id: str) -> str:
    return get_prompt(prompt_id).version_tag

logger = structlog.get_logger("agents.summary")

# Max tokens for context sent to LLM (reserve overhead for prompt template)
_MAX_CONTEXT_TOKENS = max(512, settings.LLM_MAX_TOKENS - 1500)
# AIC-02: the call timeouts are computed PER RUN from the Settings > AI
# "Timeout (seconds)" frozen into the pipeline (``effective_llm_timeout``), not
# at import from the environment. These are this stage's own caps on it.
_AGENT_ID = "agent.summary.v1"
# Each LLM layer call: at most 120 s, never more than the configured timeout.
_LAYER_TIMEOUT_CAP = 120
# Semantic enrichment is useful but non-critical; keep summary generation moving
# if vector search or embedding infrastructure is slow: timeout // 30, kept
# between 2 and 10 s.
_SIMILAR_FAILURES_CAP = 10
_SIMILAR_FAILURES_FLOOR = 2

# Ingest schemas cap these values before they reach this stage.  Add marker
# overhead so structural wrapping preserves every previously accepted
# character (root-cause and evidence values retain their existing local cuts).
_SUMMARY_BUILD_LIMIT = 100 + WRAP_OVERHEAD
_SUMMARY_BRANCH_LIMIT = 255 + WRAP_OVERHEAD
_SUMMARY_TEST_NAME_LIMIT = 1000 + WRAP_OVERHEAD
_SUMMARY_SUITE_NAME_LIMIT = 500 + WRAP_OVERHEAD
_SUMMARY_CATEGORY_LIMIT = 64 + WRAP_OVERHEAD
_SUMMARY_ROOT_CAUSE_LIMIT = 200 + WRAP_OVERHEAD
_SUMMARY_ANOMALY_LIMIT = 4000 + WRAP_OVERHEAD
_SUMMARY_REPAIR_REPORT_LIMIT = 1600 + WRAP_OVERHEAD
_SUMMARY_EVIDENCE_NAME_LIMIT = 120 + WRAP_OVERHEAD
_SUMMARY_EVIDENCE_EXCERPT_LIMIT = 150 + WRAP_OVERHEAD


def summary_timeouts(state: Optional[Mapping[str, Any]] = None) -> tuple[int, int]:
    """``(layer_timeout, similar_failures_timeout)`` for one summary run.

    ``state`` is the pipeline state (its frozen ``llm_timeout_seconds`` and any
    explicit project override for this agent); without one, the pipeline scope
    or the env default applies.
    """
    effective = effective_llm_timeout(state, agent_id=_AGENT_ID)
    layer = effective_llm_timeout(state, agent_id=_AGENT_ID, cap=_LAYER_TIMEOUT_CAP)
    similar = min(_SIMILAR_FAILURES_CAP, max(_SIMILAR_FAILURES_FLOOR, effective // 30))
    return layer, similar
# Registry-derived version tags (AI-F2): v<version>:<hash12> of the exact
# prompt bytes in use — recorded in summary provenance.
_SUMMARY_PROMPT_VERSIONS = {
    "system": _prompt_version_tag("summary_system"),
    "executive_summary": _prompt_version_tag("summary_executive"),
    "incident_view": _prompt_version_tag("summary_incident_view"),
    "evidence_pack": _prompt_version_tag("summary_evidence_pack"),
    "action_plan": _prompt_version_tag("summary_action_plan"),
}


# Prompt texts live in the prompt registry (AI-F2) — edit there, with a
# manifest bump + eval-gate attestation.
_SYSTEM_PROMPT = get_prompt_text("summary_system")

# ── Layer prompts ─────────────────────────────────────────────────────────────

_EXEC_SUMMARY_PROMPT = get_prompt_text("summary_executive")

_INCIDENT_VIEW_PROMPT = get_prompt_text("summary_incident_view")

_EVIDENCE_PACK_PROMPT = get_prompt_text("summary_evidence_pack")

_ACTION_PLAN_PROMPT = get_prompt_text("summary_action_plan")


def _hash_text(value: object) -> str | None:
    if value is None:
        return None
    text = str(value)
    if not text:
        return None
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def _hash_json(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8", errors="ignore")).hexdigest()


def _summary_prompt_value(
    value: object,
    *,
    limit: int,
    already_wrapped: bool = False,
) -> str:
    """Render one CI/model value as data without double-wrapping inline input."""
    text = str(value or "")
    if already_wrapped:
        # Only inline_invocation.seed_state selects this branch.  That adapter
        # has already scrubbed, neutralised and wrapped every seeded value.
        return text
    return wrap_untrusted(text, limit=limit)


class SummaryLLMUnavailable(RuntimeError):
    """The configured LLM could not produce any part of the structured report.

    Raised so the caller falls through to ``_build_fallback_structured_report``,
    which assembles all four layers from stored pipeline evidence. Without this
    signal the per-layer error handlers below absorb every failure individually
    and the agent emits an executive summary that points the reader at a
    "detailed breakdown" consisting of three empty objects.
    """

    def __init__(
        self,
        message: str,
        *,
        routing_provenance: dict[str, Any] | None = None,
        fallback_kind: str = "model_failed",
    ) -> None:
        super().__init__(message)
        self.routing_provenance = routing_provenance or {}
        # D-13: why no model wrote the summary: "no_model" (the stage is set to the rules tier),
        # "refused" (the AI settings allow no endpoint for it), "budget", or "model_failed".
        self.fallback_kind = fallback_kind


# D-13: the fallback says why it is a fallback. "The configured LLM was unavailable" is only true
# when a model is configured and failed; on a model-free install it names a model that was never there,
# and when the AI settings refuse the model or the budget ran out it sends the reader to the wrong fix.
FALLBACK_SENTENCES = {
    "model_failed": "This summary was generated from stored pipeline evidence because the configured LLM was unavailable.",
    "no_model": "This summary was built from the stored results; no language model is in use.",
    "refused": "This summary was built from the stored results; the AI settings allow no language model for this step.",
    "budget": "This summary was built from the stored results; the language model budget for this run was used up.",
    "unverified": "This summary uses stored results because the model's report conflicted with the evidence.",
}
FALLBACK_PROGRESS = {
    "model_failed": "Summary generated in fallback mode because the configured LLM was unavailable",
    "no_model": "Summary built from the stored results; no language model is in use",
    "refused": "Summary built from the stored results; the AI settings allow no language model for this step",
    "budget": "Summary built from the stored results; the language model budget for this run was used up",
    "unverified": "Summary built from stored results after the model's report conflicted with the evidence",
}
# ``similar_failures_status`` of a stored evidence pack whose search for past
# failures did not happen. Absent when it did, whatever it found.
SIMILAR_FAILURES_UNAVAILABLE = "unavailable"
SIMILAR_FAILURES_UNAVAILABLE_LINE = (
    "**Similar past failures:** not searched, because the search index did not answer."
)
_BUDGET_REASONS = frozenset({"budget", "capability_unbudgeted", "step_llm_budget"})


def _is_budget_refusal(exc: BaseException | None) -> bool:
    """Whether a model call was refused before it was made because a budget is used up (issue 1010).

    The run's call, token or cost envelope and the project's monthly cap: the
    model was never asked, so nothing says that it was unavailable.
    """
    from app.services.llm_cost_reservation import CostCapExceeded
    from app.services.llm_factory import PipelineBudgetExceeded

    seen = 0
    while exc is not None and seen < 5:
        if isinstance(exc, (PipelineBudgetExceeded, CostCapExceeded)):
            return True
        exc, seen = exc.__cause__, seen + 1
    return False


def _confirmed_category(analysis: dict) -> str:
    """The category the run's Tests tab shows for this failure (issue 1010).

    A model's category is stored as a suggestion until something else supports
    it, and the test is listed as UNKNOWN until then; the summary named the
    suggestion as the run's dominant category. An analysis that does not say
    which engine made it is taken as it is.
    """
    from app.services.kind_evidence import release_safe_analysis

    if failed_explanation(analysis) and not analysis.get("human_corrected"):
        return "UNKNOWN"
    if analysis.get("_audit") or analysis.get("_routing"):
        analysis = release_safe_analysis(analysis, history=analysis.get("flakiness_data"))
    return normalize_category(analysis.get("failure_category"))


def _category_sentence(analyses: dict[str, dict]) -> str:
    """What the run's failures are, in the words of the Tests tab."""
    confirmed = Counter(_confirmed_category(a) for a in analyses.values())
    if not confirmed:
        return "No failure category was determined."
    top, _ = confirmed.most_common(1)[0]
    if top != "UNKNOWN":
        return f"The dominant failure category was {top.replace('_', ' ').lower()}."
    if len(confirmed) > 1:
        return f"{confirmed['UNKNOWN']} of {len(analyses)} failures have no confirmed category."
    suggested = Counter(
        normalize_category(a.get("failure_category")) for a in analyses.values() if not failed_explanation(a)
    )
    suggested.pop("UNKNOWN", None)
    if not suggested:
        return "No failure category was determined."
    name, count = suggested.most_common(1)[0]
    return (
        f"No failure category is confirmed yet; the analysis suggests {name.replace('_', ' ').lower()} "
        f"for {count} of {len(analyses)}, awaiting review."
    )


def _fallback_kind_for(choice_reason: str, endpoints: dict[str, Any]) -> str:
    """Why the router gave the summary no endpoint (D-13), from its reason and the resolved endpoints."""
    if choice_reason == "tier":
        return "no_model"
    if choice_reason in _BUDGET_REASONS:
        return "budget"
    if not any(endpoints.values()):
        return "refused"
    return "model_failed"


def _analysis_mode_is_rules() -> bool:
    """D-13: Rules mode uses no model, so a summary model that failed there was never the install's engine."""
    try:
        from app.services.analysis_router import get_analysis_mode

        return get_analysis_mode() == "rules"
    except Exception:  # noqa: BLE001 - the wording must never break the summary
        return False


def _completion_message(fallback_reason: str | None, fallback_kind: str = "model_failed") -> str:
    """The progress event's message once the summary is stored (D-13: the same choice as the sentence)."""
    if not fallback_reason:
        return "Structured test run summary generated"
    return FALLBACK_PROGRESS.get(fallback_kind, FALLBACK_PROGRESS["model_failed"])


def _layer_has_content(layer: object) -> bool:
    """True when an LLM layer carries something a reader could act on.

    A failed :meth:`SummaryAgent._call_json_layer` returns a bare ``{}``; a
    successful one always carries parsed or schema-defaulted keys. Judging on
    content rather than on a caught exception also catches the case where the
    model answered but said nothing, which is equally useless downstream.
    """
    if not isinstance(layer, dict):
        return bool(layer)
    return any(value for value in layer.values())


def _failure_breakdown(counts: dict[str, int]) -> dict[str, int]:
    """The incident view and the executive panel count the same confirmed categories."""
    return {
        "product_bugs": counts.get("PRODUCT_BUG", 0),
        "infrastructure": counts.get("INFRASTRUCTURE", 0),
        "test_data": counts.get("TEST_DATA", 0),
        "automation_defect": counts.get("AUTOMATION_DEFECT", 0),
        "flaky": counts.get("FLAKY", 0),
        "unknown": counts.get("UNKNOWN", 0),
    }


def _unverified_narrative(analyses: dict[str, dict], anomalies: list[dict], *layers: Any) -> bool:
    """Check model prose across *all* layers before we add server-owned facts and citations."""
    def prose(value: Any):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for key, field in value.items():
                if key not in {"failure_breakdown", "citations", "evidence_ids"}:
                    yield from prose(field)
        elif isinstance(value, (list, tuple)):
            for item in value:
                yield from prose(item)

    # The model sometimes promoted a withheld category even when the
    # prompt explicitly described it as a suggestion. Use the stored report
    # in that case, where the qualifier is under server control.
    confirmed = {_confirmed_category(a) for a in analyses.values()}
    withheld = {normalize_category(a.get("failure_category")) for a in analyses.values()} - confirmed - {"UNKNOWN"}
    incomplete = any(failed_explanation(a) for a in analyses.values())
    regression = any(a.get("type") == "pass_rate_regression" for a in anomalies)
    for text in prose(layers):
        words = re.sub(r"[_-]+", " ", text.lower())
        if any(re.search(r"\b" + name.lower().replace("_", " ") + r"s?\b", words) for name in withheld):
            return True
        if incomplete and re.search(r"\b(?:invalid json|ai (?:analysis|explanation)|parse structured output)\b", words):
            return True
        # No individual prior rate is supplied to the model. A drop can
        # only be attributed to the suite median measured by this stage.
        if re.search(r"\b(?:previous|prior|last)\b[^.!?%]{0,35}\d+(?:\.\d+)?\s*%", words):
            return True
        if "pass rate" in words and re.search(r"\b(?:drop(?:ped)?|fell|declin(?:e|ed)|decreas(?:e|ed))\b", words):
            if not regression or "median" not in words:
                return True
    return False


def _usable_root_cause(analysis: dict) -> str:
    """The analysis's root cause, or "" when its explanation step failed.

    A failed explanation (unparseable LLM output, a timeout) stores
    ``"AI analysis could not complete. Reason: Could not parse structured
    output from agent (invalid_json) ..."`` as its root cause, while keeping
    the classifier's category and confidence. Quoted to the summary model as
    a cause, it came back as "6 tests failing due to invalid JSON parsing
    issues" -- the pipeline's own failure reported as the run's (E2E
    2026-10-10).
    """
    text = str(analysis.get("root_cause_summary") or "").strip()
    if failed_explanation(analysis):
        return ""
    if _confirmed_category(analysis) == "UNKNOWN" != normalize_category(analysis.get("failure_category")):
        return ""
    return text


def _format_results_line(run_data: dict[str, Any]) -> str:
    """One results line whose numbers actually reconcile.

    This used to read ``6 tests, 2 failures, 60.0% pass rate``, which does not
    add up: 6 - 2 = 4 passed would be 66.7%. The missing term is the skipped
    test, because pass rate is ``passed / executed`` and the line never
    mentioned skips or said what the rate was over.

    Both consumers of that line were harmed by it. Handed figures that do not
    reconcile, the LLM invented a count to make the arithmetic work ("Pass rate
    was 60.0% with 1 failure out of 6 tests" — observed on the reference K3s install
    2026-08-16), and the deterministic fallback printed the same contradiction
    straight at the user with no model involved at all.

    Counts are stated only when the run actually carries them and are never
    derived by subtraction — inferring "passed" from the others would invent a
    number nobody measured, which is the failure mode this line already had.

    An inline invocation (W23c F-1, owner-approved 2026-11-03) seeds counts true
    of the SUPPLIED failures only: n tests, n failed, 0.0 %. Printed here as the
    build's "Results … Pass rate 0.0%", the live model restated them as the run's
    result although the anchor run passed — summary_system v2's rule alone did
    not stop it (reference K3s install, 2026-11-04). So the line names them as supplied
    failures and carries no pass rate.

    With that line the re-walk (F-OR07-2, same day) no longer stated a pass
    rate, but still closed "This indicates a potential release readiness
    issue": the line said what the failures are not, and nothing about release.
    It now states that too, as a fact of the data, because the small model
    follows the data over the system rule.
    """
    if run_data.get("status") == SEEDED_STATUS:
        supplied = int(run_data.get("failed_tests") or 0)
        noun = "failure" if supplied == 1 else "failures"
        return (
            f"Supplied {noun}: {supplied}, sent by the caller with this request. "
            "They are not this build's results; this data carries no pass rate for the build "
            "and says nothing about whether the build is ready to release."
        )
    total = int(run_data.get("total_tests") or 0)
    failed = int(run_data.get("failed_tests") or 0)
    pass_rate = float(run_data.get("pass_rate") or 0.0)
    passed = run_data.get("passed_tests")
    skipped = run_data.get("skipped_tests")

    breakdown = [f"{failed} failed"]
    if passed is not None:
        breakdown.insert(0, f"{int(passed)} passed")
    # Named only when there are any: most runs have none, and without them the
    # numbers of a run whose tests broke do not add up to its total.
    for column, word in (("broken_tests", "broken"), ("unknown_tests", "without a clear result")):
        if count := int(run_data.get(column) or 0):
            breakdown.append(f"{count} {word}")
    if skipped is not None:
        breakdown.append(f"{int(skipped)} skipped")

    return (
        f"Results: {total} tests — {', '.join(breakdown)}. "
        f"Pass rate {pass_rate:.1f}% (passed / executed; skipped excluded)."
    )


# F-OR07-2: the live model copies the data-block markers (``<<data>>`` /
# ``<</data>>``, ``inline_input_vocab.UNTRUSTED_OPEN`` / ``UNTRUSTED_CLOSE``)
# into its prose -- "the <<data>>or07a walk sample<</data>> test" (reference K3s install,
# 2026-11-04). They are prompt plumbing, never words for a reader. A caller's
# value can never contain them (``untrusted_input.neutralise`` turns ``<<`` into
# ``‹‹`` before wrapping), so removing them from the generated report removes
# nothing the caller wrote. Spacing variants a model may produce are covered.
_DATA_MARKER = re.compile(r"<<\s*/?\s*data\s*>>", re.IGNORECASE)
# A marker standing between two blanks ("the <<data>> x") takes one blank with
# it, so the prose keeps single spacing.
_DATA_MARKER_BETWEEN_BLANKS = re.compile(r"(?<=[ \t])<<\s*/?\s*data\s*>>[ \t]+", re.IGNORECASE)


def _strip_data_markers(value: Any) -> Any:
    """``value`` with every data-block marker removed from every string in it (dicts and lists walked)."""
    if isinstance(value, str):
        if "<<" not in value:
            return value
        return _DATA_MARKER.sub("", _DATA_MARKER_BETWEEN_BLANKS.sub("", value))
    if isinstance(value, dict):
        return {key: _strip_data_markers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_strip_data_markers(item) for item in value]
    return value


class SummaryAgent(BaseAgent):
    stage_name = "summary"

    async def run(self, state: dict) -> dict:
        pipeline_run_id = state["pipeline_run_id"]
        test_run_id = state["test_run_id"]
        project_id = state["project_id"]

        await self.mark_stage_running(pipeline_run_id)
        await self.broadcast_progress(
            project_id,
            {"status": "running", "message": "Generating structured test run summary…"},
        )

        # Which operation is in flight. The handler below wraps the whole body,
        # so without this a failure anywhere reports the same opaque sentence --
        # which is how 765 "Event loop is closed" rows accumulated on the
        # reference K3s install with no way to tell WHICH await raised.
        current_op = "read_state"
        # AIC-02: this run's call timeouts, from the timeout frozen into the
        # pipeline (and an explicit project override for this agent), computed
        # once and handed to every helper that waits on the LLM or the search.
        layer_timeout, similar_timeout = summary_timeouts(state)
        step_budget: StepLLMBudget | None = None
        if state.get("step_llm_budget") is not None:
            try:
                step_budget = StepLLMBudget.from_state(state["step_llm_budget"])
            except ValueError:
                step_budget = StepLLMBudget(limit=0)
        try:
            run_data = state.get("test_run_data") or {}
            anomalies = state.get("anomalies") or []
            analyses = state.get("analyses") or {}
            anomaly_summary = state.get("anomaly_summary") or ""
            stage_errors = state.get("stage_errors") or {}
            stage_quality = state.get("stage_quality") or "normal"

            # Fetch similar historical failures BEFORE LLM call to enrich context
            current_op = "fetch_similar_failures"
            lookup: dict[str, str] = {}
            similar_failures = await self._fetch_similar_failures(
                run_data=run_data,
                analyses=analyses,
                state=state,
                similar_timeout=similar_timeout,
                lookup=lookup,
            )
            current_op = "build_provenance"
            summary_provenance = self._build_summary_provenance(
                run_data=run_data,
                anomaly_summary=anomaly_summary,
                anomalies=anomalies,
                analyses=analyses,
                similar_failures=similar_failures,
                stage_quality=stage_quality,
                stage_errors=stage_errors,
                layer_timeout=layer_timeout,
                similar_timeout=similar_timeout,
            )

            fallback_reason: str | None = None
            fallback_kind = "model_failed"
            current_op = "generate_structured_report"
            if state.get("_cost_budget_mode_override") in {"ml", "rules"}:
                fallback_reason = (
                    "LLM summary disabled by the pipeline cost-budget downgrade"
                )
                fallback_kind = "budget"
                structured = self._build_fallback_structured_report(
                    run_data=run_data,
                    anomaly_summary=anomaly_summary,
                    anomalies=anomalies,
                    analyses=analyses,
                    similar_failures=similar_failures,
                    error_message=fallback_reason,
                    fallback_kind=fallback_kind,
                )
            else:
                try:
                    structured, routing_provenance = await self._generate_tiered_report(
                        run_data=run_data,
                        anomaly_summary=anomaly_summary,
                        anomalies=anomalies,
                        analyses=analyses,
                        similar_failures=similar_failures,
                        stage_quality=stage_quality,
                        stage_errors=stage_errors,
                        pipeline_run_id=pipeline_run_id,
                        project_id=project_id,
                        test_run_id=test_run_id,
                        failed_test_ids=state.get("failed_test_ids") or [],
                        step_budget=step_budget,
                        tier_override=(
                            "llm" if state.get("model_tier_override") == "llm" else None
                        ),
                        layer_timeout=layer_timeout,
                    )
                    summary_provenance.update(routing_provenance)
                except Exception as exc:
                    fallback_reason = str(exc)
                    if isinstance(exc, SummaryLLMUnavailable):
                        summary_provenance.update(exc.routing_provenance)
                        fallback_kind = exc.fallback_kind
                    elif _is_budget_refusal(exc):
                        fallback_kind = "budget"
                    if fallback_kind == "model_failed" and _analysis_mode_is_rules():
                        fallback_kind = "no_model"
                    logger.warning(
                        "summary_llm_unavailable_generating_deterministic_fallback_su",
                        error=exc,
                    )
                    structured = self._build_fallback_structured_report(
                        run_data=run_data,
                        anomaly_summary=anomaly_summary,
                        anomalies=anomalies,
                        analyses=analyses,
                        error_message=fallback_reason,
                        similar_failures=similar_failures,
                        fallback_kind=fallback_kind,
                    )
            summary_provenance["fallback_used"] = bool(fallback_reason)
            summary_provenance["fallback_reason_sha256"] = _hash_text(fallback_reason)
            if lookup.get("status") == SIMILAR_FAILURES_UNAVAILABLE:
                # An empty list alone reads as "nothing like this happened before" (#1009).
                summary_provenance["similar_failures_status"] = SIMILAR_FAILURES_UNAVAILABLE
                evidence_layer = structured.get("layer3_evidence_pack")
                if isinstance(evidence_layer, dict):
                    evidence_layer["similar_failures_status"] = SIMILAR_FAILURES_UNAVAILABLE
            # F-OR07-2: one choke point for both paths (model and fallback),
            # before anything is stored, rendered, checked or returned.
            structured = _strip_data_markers(structured)
            structured["_provenance"] = summary_provenance

            # Persist all 4 layers to MongoDB
            current_op = "store_summary"
            await self._store_summary(test_run_id, structured, state)

            # Legacy fields kept for backward compatibility
            executive_summary = structured["layer1_executive_summary"]
            markdown_report = self._build_markdown(structured)

            await self.mark_stage_done(
                pipeline_run_id,
                result_data={
                    "summary_length": len(markdown_report),
                    "layers": 4,
                    "fallback_used": bool(fallback_reason),
                    "fallback_reason": fallback_reason,
                    "summary_provenance": summary_provenance,
                },
            )
            await self.broadcast_progress(
                project_id,
                {
                    "status": "completed",
                    "message": _completion_message(fallback_reason, fallback_kind),
                },
            )

            consistency_report = check_summary_consistency(
                structured=structured,
                run_data=run_data,
                failed_test_ids=state.get("failed_test_ids") or [],
                analyses=analyses,
            )
            log_consistency_failures(consistency_report, pipeline_run_id=pipeline_run_id)

            summary_decision_reason = (
                "deterministic_summary_fallback"
                if fallback_reason else "structured_summary_generated"
            ) + consistency_report.decision_suffix()

            contracted = validate_agent_contract(
                SummaryAgentOutput,
                {
                    "executive_summary": executive_summary,
                    "summary_markdown": markdown_report,
                    "structured_summary": structured,
                    "summary_provenance": summary_provenance,
                    "completed_stages": ["summary"],
                    "errors": [],
                    "current_stage": "triage",
                },
                agent_name=self.stage_name,
                fallback_used=bool(fallback_reason),
                confidence=70 if fallback_reason else 90,
                evidence_refs=[
                    {
                        "type": "summary_provenance",
                        "id": summary_provenance.get("context_sha256"),
                    },
                    {
                        "type": "ordered_analysis_ids",
                        "id": summary_provenance.get("ordered_analysis_ids_sha256"),
                    },
                    consistency_report.evidence_ref(),
                ],
                decision_reason=summary_decision_reason,
            )
            if step_budget is not None:
                contracted["step_llm_budget"] = step_budget.as_state()
            return contracted

        except Exception as exc:
            # Name the operation AND the exception type. "Summary agent error:
            # Event loop is closed" told an operator nothing actionable; the
            # same failure now reads "... during store_summary
            # [RuntimeError]: Event loop is closed".
            error_msg = (
                f"Summary agent error during {current_op} "
                f"[{type(exc).__name__}]: {exc}"
            )
            logger.error(error_msg, exc_info=True)
            await self.mark_stage_done(pipeline_run_id, error=error_msg)
            contracted = validate_agent_contract(
                SummaryAgentOutput,
                {
                    "executive_summary": None,
                    "summary_markdown": None,
                    "structured_summary": None,
                    "errors": [error_msg],
                    "completed_stages": ["summary"],
                    "current_stage": "triage",
                },
                agent_name=self.stage_name,
                fallback_used=True,
                confidence=0,
                decision_reason="summary_agent_exception",
            )
            if step_budget is not None:
                contracted["step_llm_budget"] = step_budget.as_state()
            return contracted

    # ── Context builder ───────────────────────────────────────────────────────

    @staticmethod
    def _sorted_analyses(analyses: dict[str, dict]) -> list[tuple[str, dict]]:
        """Return analyses in a stable, high-signal order for prompts/reports."""
        def sort_key(item: tuple[str, dict]) -> tuple[int, str, str]:
            test_id, analysis = item
            try:
                confidence = int(analysis.get("confidence_score") or 0)
            except (TypeError, ValueError):
                confidence = 0
            category = str(analysis.get("failure_category") or "UNKNOWN")
            return (-confidence, category, str(test_id))

        return sorted(analyses.items(), key=sort_key)

    @classmethod
    def _ground_flaky_ids(
        cls, layer3: dict, analyses: dict[str, dict],
    ) -> tuple[dict, list[str]]:
        """``layer3`` with ``flaky_test_ids`` taken from the analyses (re-audit N29).

        The ids are the analysed tests marked ``is_flaky``, in the report's
        own order -- the rule the deterministic fallback and the assembler
        already apply, so every summary path cites the same id space the
        consistency check verifies. Returns the payload and the model entries
        that did not resolve (by id or by test name) to one of those tests.
        """
        flaky_ids = [
            str(test_id) for test_id, analysis in cls._sorted_analyses(analyses)
            if isinstance(analysis, dict) and analysis.get("is_flaky")
        ]
        by_name: dict[str, str] = {}
        for test_id, analysis in analyses.items():
            if not isinstance(analysis, dict):
                continue
            for name in (analysis.get("test_name"), (analysis.get("meta") or {}).get("test_name")):
                if name:
                    by_name.setdefault(str(name), str(test_id))
        flaky_set = set(flaky_ids)
        cited = layer3.get("flaky_test_ids")
        dropped = [
            str(entry) for entry in (cited if isinstance(cited, list) else [])
            if str(entry).strip()
            and (str(entry) if str(entry) in flaky_set else by_name.get(str(entry))) not in flaky_set
        ]
        return {**layer3, "flaky_test_ids": flaky_ids[:10]}, dropped

    def _build_context(
        self,
        run_data: dict,
        anomaly_summary: str,
        anomalies: list[dict],
        analyses: dict[str, dict],
        similar_failures: list[dict] | None = None,
        stage_quality: str = "normal",
        stage_errors: dict[str, list[str]] | None = None,
        catalogue: list[dict] | None = None,
    ) -> str:
        inline_values_are_wrapped = run_data.get("status") == SEEDED_STATUS
        build = _summary_prompt_value(
            run_data.get("build_number") or "?", limit=_SUMMARY_BUILD_LIMIT
        )
        branch = _summary_prompt_value(
            run_data.get("branch") or "?", limit=_SUMMARY_BRANCH_LIMIT
        )

        # FR-001: name the test and its suite.
        #
        # These bullets used to read `[CATEGORY] conf=N%: <summary>` — the test
        # id was bound to `_tc_id` and discarded, so the model had no test name
        # to report and no suite to attribute the run to. That is why generated
        # reports described failure counts and categories but never said which
        # tests failed: the information never reached the prompt.
        #
        # `meta` is threaded through from the analysis stage and carries the
        # name/suite; when it is missing the bullet says so rather than leaving
        # a blank that reads like an unnamed test.
        analysis_bullets = []
        sorted_analyses = self._sorted_analyses(analyses)
        kept, dropped = 0, 0
        for tc_id, analysis in sorted_analyses[:15]:
            if analysis.get("confidence_score", 0) >= 50:
                cat = _confirmed_category(analysis)
                # A suggested category, its score and even a note about an
                # explanation failure were being repeated as established causes.
                conf = "" if cat == "UNKNOWN" else f"conf={analysis.get('confidence_score', 0)}%: "
                summary = (
                    _usable_root_cause(analysis)[:200]
                    or "root cause not determined"
                )
                is_flaky = " [FLAKY]" if analysis.get("is_flaky") else ""
                name = (
                    analysis.get("test_name")
                    or (analysis.get("meta") or {}).get("test_name")
                    or f"test {str(tc_id)[:8]}"
                )
                suite = (
                    analysis.get("suite_name")
                    or (analysis.get("meta") or {}).get("suite_name")
                )
                safe_name = _summary_prompt_value(
                    name,
                    limit=_SUMMARY_TEST_NAME_LIMIT,
                    already_wrapped=inline_values_are_wrapped,
                )
                safe_summary = _summary_prompt_value(
                    summary,
                    limit=_SUMMARY_ROOT_CAUSE_LIMIT,
                    already_wrapped=inline_values_are_wrapped,
                )
                safe_category = _summary_prompt_value(
                    cat,
                    limit=_SUMMARY_CATEGORY_LIMIT,
                    already_wrapped=inline_values_are_wrapped,
                )
                where = (
                    " [suite: "
                    + _summary_prompt_value(
                        suite,
                        limit=_SUMMARY_SUITE_NAME_LIMIT,
                        already_wrapped=inline_values_are_wrapped,
                    )
                    + "]"
                    if suite
                    else ""
                )
                analysis_bullets.append(
                    f"- {safe_name}{where} [{safe_category}]{is_flaky} "
                    f"{conf}{safe_summary}"
                )
                kept += 1
            else:
                dropped += 1
        # A confidence floor that silently removes everything turns a run with
        # only low-confidence analyses into "No analyses available" — which
        # reads as "nothing was analysed" rather than "nothing was confident".
        if dropped:
            analysis_bullets.append(
                f"- ({dropped} further analysed failure(s) omitted here for "
                f"scoring below the 50% confidence floor — they were analysed, "
                f"not absent)"
            )

        # F-3: evidence reaches the model as a NUMBERED catalogue so each layer
        # can cite it by id. Previously these excerpts were rendered unlabelled
        # and citations were recovered by looking for 40 verbatim characters of
        # an excerpt in the generated prose -- which a paraphrasing model never
        # produces, leaving every analytical claim uncitable.
        prompt_catalogue = []
        for entry in catalogue or []:
            if not isinstance(entry, dict):
                continue
            prompt_entry = dict(entry)
            prompt_entry["test_name"] = _summary_prompt_value(
                entry.get("test_name"),
                limit=_SUMMARY_EVIDENCE_NAME_LIMIT,
                already_wrapped=inline_values_are_wrapped,
            )
            prompt_entry["excerpt"] = _summary_prompt_value(
                entry.get("excerpt"),
                limit=_SUMMARY_EVIDENCE_EXCERPT_LIMIT,
                already_wrapped=inline_values_are_wrapped,
            )
            prompt_catalogue.append(prompt_entry)
        evidence_block = render_catalogue(prompt_catalogue)

        # Include similar historical failures if available
        similar_section = ""
        if similar_failures:
            names = [sf.get("test_name", "") for sf in similar_failures[:3] if sf.get("test_name")]
            if names:
                similar_section = (
                    f"\n\nSimilar historical failures ({len(similar_failures)}):\n"
                    + "\n".join(
                        "  - "
                        + _summary_prompt_value(
                            n, limit=_SUMMARY_TEST_NAME_LIMIT
                        )
                        for n in names
                    )
                )

        # Surface analysis quality indicator from upstream stages
        quality_note = ""
        stage_errors = stage_errors or {}
        if stage_quality == "degraded":
            error_stages = ", ".join(stage_errors.keys()) if stage_errors else "unknown"
            quality_note = (
                f"\n\nANALYSIS QUALITY: DEGRADED — some upstream stages ({error_stages}) "
                "had errors or timeouts. Data below may be incomplete.\n"
            )

        safe_anomaly_summary = (
            _summary_prompt_value(
                anomaly_summary, limit=_SUMMARY_ANOMALY_LIMIT
            )
            if anomaly_summary
            else "None detected."
        )
        raw_context = (
            f"Build: {build} | Branch: {branch}\n"
            f"{_format_results_line(run_data)}\n"
            + quality_note
            + f"\nAnomalies ({len(anomalies)} detected):\n{safe_anomaly_summary}\n\n"
            f"Top failure root causes ({kept} above threshold):\n"
            + ("\n".join(analysis_bullets) or "No analyses available.")
            + evidence_block
            + similar_section
        )
        return redact_text(raw_context)

    def _build_summary_provenance(
        self,
        run_data: dict,
        anomaly_summary: str,
        anomalies: list[dict],
        analyses: dict[str, dict],
        similar_failures: list[dict] | None = None,
        stage_quality: str = "normal",
        stage_errors: dict[str, list[str]] | None = None,
        layer_timeout: int | None = None,
        similar_timeout: int | None = None,
    ) -> dict[str, Any]:
        """Build deterministic fingerprints for replaying summary generation."""
        default_layer, default_similar = summary_timeouts(None)
        layer_timeout = layer_timeout if layer_timeout is not None else default_layer
        similar_timeout = similar_timeout if similar_timeout is not None else default_similar
        context = self._build_context(
            run_data,
            anomaly_summary,
            anomalies,
            analyses,
            similar_failures=similar_failures or [],
            stage_quality=stage_quality,
            stage_errors=stage_errors or {},
        )
        safe_context = truncate_to_token_budget(context, _MAX_CONTEXT_TOKENS)
        sorted_analysis_ids = [test_id for test_id, _analysis in self._sorted_analyses(analyses)]
        prompt_templates = {
            "system": _SYSTEM_PROMPT,
            "executive_summary": _EXEC_SUMMARY_PROMPT,
            "incident_view": _INCIDENT_VIEW_PROMPT,
            "evidence_pack": _EVIDENCE_PACK_PROMPT,
            "action_plan": _ACTION_PLAN_PROMPT,
        }
        return {
            "schema_version": 1,
            "generated_by": "agents.summary_agent",
            "context_sha256": _hash_text(context),
            "safe_context_sha256": _hash_text(safe_context),
            "input_fingerprints": {
                "run_data_sha256": _hash_json(run_data),
                "anomaly_summary_sha256": _hash_text(anomaly_summary),
                "anomalies_sha256": _hash_json(anomalies),
                "analyses_sha256": _hash_json(analyses),
                "similar_failures_sha256": _hash_json(similar_failures or []),
                "ordered_analysis_ids_sha256": _hash_json(sorted_analysis_ids),
            },
            "prompt_versions": dict(_SUMMARY_PROMPT_VERSIONS),
            "prompt_template_hashes": {
                key: _hash_text(template) for key, template in prompt_templates.items()
            },
            "model_config_snapshot": {
                "provider": settings.LLM_PROVIDER,
                "model": settings.LLM_MODEL,
                "temperature": settings.LLM_TEMPERATURE,
                "max_tokens": settings.LLM_MAX_TOKENS,
                "context_token_budget": _MAX_CONTEXT_TOKENS,
                "layer_timeout_seconds": layer_timeout,
                "similar_failures_timeout_seconds": similar_timeout,
            },
            "stage_quality": stage_quality,
            "stage_errors_sha256": _hash_json(stage_errors or {}),
        }

    # ── LLM calls ─────────────────────────────────────────────────────────────

    async def _routing_inputs(
        self,
        *,
        project_id: str,
        pipeline_run_id: str,
    ) -> tuple[Any, float | None, int]:
        """Resolve the project policy and this stage's remaining soft budget."""

        from app.services.agent_capability_registry import get_capability  # noqa: PLC0415
        from app.services.agent_config_resolver import resolve_for_pipeline  # noqa: PLC0415

        project_uuid = uuid.UUID(str(project_id))
        agent_id = get_capability(self.stage_name).capability_id
        async with AsyncSessionLocal() as db:
            pipeline = (
                await db.execute(
                    select(AgentPipelineRun).where(
                        AgentPipelineRun.id == pipeline_run_id
                    )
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
            # The current stage already reserved its envelope in BaseAgent.
            # Add that envelope back for the router's within-stage soft check.
            remaining += max(0.0, float(receipt.get("cost_usd") or 0.0))

        max_calls = int(resolved.config.budget.max_llm_calls_per_run)
        if stage is not None and isinstance(stage.allocated_budget, dict):
            if "max_llm_calls" in stage.allocated_budget:
                allocated = max(
                    0, int(stage.allocated_budget.get("max_llm_calls") or 0)
                )
                max_calls = min(max_calls, allocated)
        observed = int((get_pipeline_budget_context() or {}).get("observed_llm_calls") or 0)
        return resolved, remaining, max(0, max_calls - observed)

    @staticmethod
    def _observed_tokens() -> int:
        context = get_pipeline_budget_context() or {}
        return max(0, int(context.get("observed_input_tokens") or 0)) + max(
            0, int(context.get("observed_output_tokens") or 0)
        )

    @staticmethod
    def _report_failures(
        structured: dict,
        *,
        validation_failures: list[str],
        run_data: dict[str, Any],
        failed_test_ids: list[str],
        analyses: dict[str, dict],
    ) -> list[str]:
        failures = list(validation_failures)
        consistency = check_summary_consistency(
            structured=structured,
            run_data=run_data,
            failed_test_ids=failed_test_ids,
            analyses=analyses,
        )
        failures.extend(f"consistency:{check.name}" for check in consistency.failed)
        return failures

    async def _generate_tiered_report(
        self,
        *,
        run_data: dict,
        anomaly_summary: str,
        anomalies: list[dict],
        analyses: dict[str, dict],
        similar_failures: list[dict] | None,
        stage_quality: str,
        stage_errors: dict[str, list[str]] | None,
        pipeline_run_id: str,
        project_id: str,
        test_run_id: str,
        failed_test_ids: list[str],
        step_budget: StepLLMBudget | None = None,
        tier_override: Literal["llm"] | None = None,
        layer_timeout: int | None = None,
    ) -> tuple[dict, dict[str, Any]]:
        """Run summary on SLM, repair once, then escalate or fall back."""
        from app.services.tier_comparison_service import enqueue_shadow_pair  # noqa: PLC0415

        resolved, budget_remaining, step_calls = await self._routing_inputs(
            project_id=project_id,
            pipeline_run_id=pipeline_run_id,
        )
        requested = resolved.config.model.tier
        choice = choose_model(
            self.stage_name,
            resolved,
            budget_remaining_usd=budget_remaining,
            tier_override=tier_override,
        )
        initial_provenance = provenance(
            requested, choice, escalations=0, fallback_used=choice.tier == "deterministic"
        )
        await self.log_decision(
            pipeline_run_id,
            decision_point="summary_model_tier",
            chosen=choice.tier,
            rationale=choice.reason,
            context=initial_provenance,
        )
        if choice.endpoint is None:
            raise SummaryLLMUnavailable(
                choice.reason,
                routing_provenance=initial_provenance,
                fallback_kind=_fallback_kind_for(choice.reason, resolved.endpoints),
            )

        llm = await get_llm(endpoint=choice.endpoint)
        before_tokens = self._observed_tokens()
        validation_failures: list[str] = []
        structured = await self._generate_structured_report(
            run_data=run_data,
            anomaly_summary=anomaly_summary,
            anomalies=anomalies,
            analyses=analyses,
            similar_failures=similar_failures,
            stage_quality=stage_quality,
            stage_errors=stage_errors,
            pipeline_run_id=pipeline_run_id,
            llm=llm,
            validation_failures=validation_failures,
            layer_timeout=layer_timeout,
        )
        failures = self._report_failures(
            structured,
            validation_failures=validation_failures,
            run_data=run_data,
            failed_test_ids=failed_test_ids,
            analyses=analyses,
        )

        # The repair is one complete SLM pass, so both schema failures and
        # cross-layer consistency failures get a chance to be corrected.
        if choice.tier == "slm" and failures:
            await self.log_decision(
                pipeline_run_id,
                decision_point="summary_slm_repair",
                chosen="repair_once",
                rationale="; ".join(failures)[:1000],
            )
            validation_failures = []
            structured = await self._generate_structured_report(
                run_data=run_data,
                anomaly_summary=anomaly_summary,
                anomalies=anomalies,
                analyses=analyses,
                similar_failures=similar_failures,
                stage_quality=stage_quality,
                stage_errors=stage_errors,
                pipeline_run_id=pipeline_run_id,
                llm=llm,
                validation_failures=validation_failures,
                repair_instruction="Correct these validation failures: "
                + "; ".join(failures)[:1500],
                layer_timeout=layer_timeout,
            )
            failures = self._report_failures(
                structured,
                validation_failures=validation_failures,
                run_data=run_data,
                failed_test_ids=failed_test_ids,
                analyses=analyses,
            )

        candidate_tokens = self._observed_tokens() - before_tokens
        if not failures:
            return structured, provenance(requested, choice, 0, False)

        decision = decide_escalation(
            self.stage_name,
            choice,
            resolved,
            trigger="validation_failure",
            confidence=None,
            escalations=0,
            step_llm_calls_remaining=step_calls,
            budget_remaining_usd=budget_remaining,
            step_budget=step_budget,
        )
        if decision.action != "escalate" or decision.choice.endpoint is None:
            fallback_provenance = provenance(
                requested,
                decision.choice,
                decision.escalations,
                True,
            )
            raise SummaryLLMUnavailable(
                decision.reason,
                routing_provenance=fallback_provenance,
                fallback_kind=_fallback_kind_for(decision.reason, resolved.endpoints),
            )

        model_escalations_total.labels(
            agent=self.stage_name,
            **{"from": choice.tier, "to": decision.choice.tier},
        ).inc()

        await self.log_decision(
            pipeline_run_id,
            decision_point="summary_model_escalation",
            chosen="llm",
            rationale="SLM output failed after one repair: " + "; ".join(failures)[:900],
        )
        llm = await get_llm(endpoint=decision.choice.endpoint)
        before_llm_tokens = self._observed_tokens()
        llm_validation_failures: list[str] = []
        llm_structured = await self._generate_structured_report(
            run_data=run_data,
            anomaly_summary=anomaly_summary,
            anomalies=anomalies,
            analyses=analyses,
            similar_failures=similar_failures,
            stage_quality=stage_quality,
            stage_errors=stage_errors,
            pipeline_run_id=pipeline_run_id,
            llm=llm,
            validation_failures=llm_validation_failures,
            repair_instruction="Replace the invalid SLM result with a contract-valid report.",
            layer_timeout=layer_timeout,
        )
        llm_failures = self._report_failures(
            llm_structured,
            validation_failures=llm_validation_failures,
            run_data=run_data,
            failed_test_ids=failed_test_ids,
            analyses=analyses,
        )
        llm_tokens = self._observed_tokens() - before_llm_tokens
        enqueue_shadow_pair(
            config=resolved.config,
            project_id=uuid.UUID(str(project_id)),
            agent_id=resolved.agent_id,
            sample_key=f"summary:{test_run_id}",
            incumbent_tier="llm",
            candidate_tier="slm",
            incumbent_output=llm_structured,
            candidate_output=structured,
            incumbent_tokens=llm_tokens,
            candidate_tokens=candidate_tokens,
        )
        final_provenance = provenance(
            requested,
            decision.choice,
            decision.escalations,
            bool(llm_failures),
        )
        if llm_failures:
            raise SummaryLLMUnavailable(
                "LLM escalation failed summary validation: " + "; ".join(llm_failures),
                routing_provenance=final_provenance,
            )
        return llm_structured, final_provenance

    async def _generate_structured_report(
        self,
        run_data: dict,
        anomaly_summary: str,
        anomalies: list[dict],
        analyses: dict[str, dict],
        similar_failures: list[dict] | None = None,
        stage_quality: str = "normal",
        stage_errors: dict[str, list[str]] | None = None,
        pipeline_run_id: str | None = None,
        llm: Any | None = None,
        validation_failures: list[str] | None = None,
        repair_instruction: str | None = None,
        layer_timeout: int | None = None,
    ) -> dict:
        if layer_timeout is None:
            layer_timeout = summary_timeouts(None)[0]
        # F-3: one catalogue per run, built ONCE and shared by every layer call.
        # The three layers are separate invocations; a catalogue rebuilt per call
        # could renumber and silently turn a correct citation into a wrong one.
        catalogue = build_evidence_catalogue(analyses)
        context = self._build_context(
            run_data, anomaly_summary, anomalies, analyses,
            similar_failures=similar_failures or [],
            stage_quality=stage_quality,
            stage_errors=stage_errors or {},
            catalogue=catalogue,
        )
        if repair_instruction:
            context += (
                "\n\nREPAIR REQUIREMENT: Correct the previous output using this "
                "validation report as data:\n"
                + _summary_prompt_value(
                    repair_instruction, limit=_SUMMARY_REPAIR_REPORT_LIMIT
                )
            )
        if llm is None:
            llm = await get_llm()

        # Layer 1: executive summary (plain text) with timeout
        safe_context = truncate_to_token_budget(context, _MAX_CONTEXT_TOKENS)
        layer1_error: str | None = None
        try:
            exec_resp = await asyncio.wait_for(
                llm.ainvoke(
                    _EXEC_SUMMARY_PROMPT.format(system=_SYSTEM_PROMPT, context=safe_context)
                ),
                timeout=layer_timeout,
            )
            layer1 = _extract_text(exec_resp)
        except asyncio.TimeoutError:
            logger.warning("Executive summary LLM call timed out", timeout=layer_timeout)
            layer1_error = f"executive summary timed out after {layer_timeout}s"
            layer1 = "Executive summary generation timed out. Please refer to the detailed breakdown below."
        except Exception as exc:
            # An invoke-level failure — model not pulled, provider unreachable,
            # bad credentials — will fail identically for layers 2-4. Bail out
            # now rather than burning three more doomed calls and emitting a
            # report whose "detailed breakdown below" is empty.
            logger.warning("Executive summary LLM call failed", error=str(exc))
            raise SummaryLLMUnavailable(
                str(exc), fallback_kind="budget" if _is_budget_refusal(exc) else "model_failed"
            ) from exc

        # Layers 2, 3, 4: independent JSON layers, issued concurrently (F-6).
        #
        # They were sequential, so the stage cost the SUM of three round-trips
        # where the slowest alone would do. Nothing forced the ordering: the
        # three use different prompts, write disjoint keys, and none reads
        # another -- layer3's similar_historical_failures, the grounding pass
        # and the executive panel all run after all three have returned.
        #
        # The comment this replaces said "in sequence to respect LLM rate
        # limits". It dates from the initial commit rather than from any
        # incident, and three concurrent requests sit far inside the burst
        # limit of every provider this deployment has run. A provider that
        # does throttle is already handled: _call_json_layer turns any
        # invoke-level failure into an empty layer, exactly as it would have
        # sequentially.
        #
        # Measured first, on the reference K3s install over 30 days (1,191 summary stages):
        # only 308 of them make these calls at all -- the other 880 make none
        # and finish in 0.22s. On the 308 the stage takes a p50 of 41.2s for
        # four calls, so this is worth having on a quarter of runs and a no-op
        # on the rest. See the F-6 row in the review doc for why the token
        # half of the finding is NOT addressed here.
        #
        # gather() and not a fan-out of tasks: no exception escapes
        # _call_json_layer (it returns {} instead), so there is no sibling to
        # cancel, and a cancelled stage still cancels all three together.
        layer2, layer3, layer4 = await asyncio.gather(
            self._call_json_layer(
                llm, _INCIDENT_VIEW_PROMPT, context,
                expected_keys=["what_failed", "likely_cause", "criticality", "release_impact"],
                layer_name="incident_view",
                pipeline_run_id=pipeline_run_id,
                validation_failures=validation_failures,
                layer_timeout=layer_timeout,
            ),
            self._call_json_layer(
                llm, _EVIDENCE_PACK_PROMPT, context,
                expected_keys=["top_stack_traces", "log_anomalies", "data_sources_used"],
                layer_name="evidence_pack",
                pipeline_run_id=pipeline_run_id,
                validation_failures=validation_failures,
                layer_timeout=layer_timeout,
            ),
            self._call_json_layer(
                llm, _ACTION_PLAN_PROMPT, context,
                expected_keys=["immediate_mitigation", "fix_recommendations", "validation_steps"],
                layer_name="action_plan",
                pipeline_run_id=pipeline_run_id,
                validation_failures=validation_failures,
                layer_timeout=layer_timeout,
            ),
        )

        # A timeout on layer 1 does not on its own prove the model is unusable,
        # so the layers above still get their turn. But if nothing survived, the
        # report has no content to show and the deterministic fallback — built
        # from stored pipeline evidence — is strictly better than four blanks.
        if layer1_error and not any(
            _layer_has_content(layer) for layer in (layer2, layer3, layer4)
        ):
            raise SummaryLLMUnavailable(layer1_error)

        if _unverified_narrative(analyses, anomalies, layer1, layer2, layer3, layer4):
            raise SummaryLLMUnavailable("summary_conflicts_with_evidence", fallback_kind="unverified")

        # Post-processing: attach similar_failures to layer3
        if isinstance(layer3, dict) and similar_failures:
            layer3["similar_historical_failures"] = [
                str(sf.get("test_name", ""))[:100] for sf in similar_failures[:5]
            ]

        # F-3: resolve each layer's model-supplied evidence_ids against the
        # catalogue THIS server built. An id outside it resolves to nothing and
        # is counted, so a fabricated citation cannot reach the stored report.
        #
        # This replaces summary_assembler.extract_citations, which required 40
        # verbatim characters of an excerpt to appear in the prose and ran on
        # layer 3 alone -- so a paraphrasing model produced no citations, and
        # the layers a reader acts on could not carry one at all.
        grounding_records = []
        grounded_layers = {}
        for layer_name, payload in (
            ("layer2_incident_view", layer2),
            ("layer3_evidence_pack", layer3),
            ("layer4_action_plan", layer4),
        ):
            result = ground_layer(payload, catalogue, layer_name=layer_name)
            grounded_layers[layer_name] = result["payload"]
            grounding_records.append(result["grounding"])
            if result["grounding"]["unresolved"] and pipeline_run_id:
                await self.log_decision(
                    pipeline_run_id,
                    decision_point="citation_unresolved",
                    chosen="dropped",
                    rationale=(
                        f"{len(result['grounding']['unresolved'])} evidence id(s) "
                        "were not in the catalogue served to the model"
                    ),
                    context={
                        "layer": layer_name,
                        "unresolved": result["grounding"]["unresolved"][:5],
                        "catalogue_size": len(catalogue),
                    },
                )
        layer2 = grounded_layers["layer2_incident_view"]
        # D-145 / S-B-5: the release verdict is not the model's to choose. This
        # stage runs before the release-risk stage, so whatever the model wrote
        # here was a free guess that changed on every regeneration and could
        # contradict the gate. The read fills it from the stored decision.
        if isinstance(layer2, dict) and "release_impact" in layer2:
            layer2["release_impact"] = None
        layer3 = grounded_layers["layer3_evidence_pack"]
        layer4 = grounded_layers["layer4_action_plan"]
        citation_coverage = coverage_summary(grounding_records)

        # Re-audit N29: the evidence-pack prompt asks for "flaky_test_ids", but
        # the context shows the model each failure by NAME and never by id, so
        # the model answered with names ("test_beta"). The consistency check
        # compares them with this run's analysed ids and failed 226 of 490
        # reference K3s install summaries -- every one of them on names. The list is a fact
        # the analyses already hold, so it is set from them, as the
        # deterministic fallback and the assembler already do; a model entry
        # that does not resolve to a flaky analysed test is dropped, on record.
        if isinstance(layer3, dict):
            layer3, flaky_dropped = self._ground_flaky_ids(layer3, analyses)
            if flaky_dropped and pipeline_run_id:
                await self.log_decision(
                    pipeline_run_id,
                    decision_point="flaky_ids_unresolved",
                    chosen="dropped",
                    rationale=(
                        f"{len(flaky_dropped)} flaky entr(y/ies) named by the model did not "
                        "resolve to a flaky test analysed in this run"
                    ),
                    context={"dropped": flaky_dropped[:5]},
                )

        # ── Executive panel (deterministic, never LLM-generated) ─────────
        from app.services.executive_panel_builder import build_executive_panel  # noqa: PLC0415

        category_counts: dict[str, int] = {}
        flaky_count = 0
        ep_actions: list[str] = []
        for _tc_id, analysis in self._sorted_analyses(analyses):
            cat = _confirmed_category(analysis)
            category_counts[cat] = category_counts.get(cat, 0) + 1
            if analysis.get("is_flaky"):
                flaky_count += 1
            if cat == "UNKNOWN":
                continue
            for a in (analysis.get("recommended_actions") or [])[:2]:
                a_text = str(a).strip()
                if a_text and a_text not in ep_actions:
                    ep_actions.append(a_text)

        if layer2 and category_counts:
            layer2["failure_breakdown"] = _failure_breakdown(category_counts)

        # No release signal at this stage (D-145): the read fills it from the
        # stored decision, or the panel shows none.
        executive_panel = build_executive_panel(
            run_data=run_data,
            category_counts=category_counts,
            flaky_count=flaky_count,
            anomaly_count=len(anomalies),
            cluster_count=0,
            release_impact=None,
            recommended_actions=ep_actions[:3],
        )

        return {
            "executive_panel": executive_panel,
            "layer1_executive_summary": layer1,
            "layer2_incident_view": layer2,
            "layer3_evidence_pack": layer3,
            "layer4_action_plan": layer4,
            # F-3: how much of this report is actually tied to evidence, and
            # how many ids the model invented. Persisted with the summary so
            # the baseline harness reads a measurement rather than inferring
            # one from the presence of a citations array.
            "citation_coverage": citation_coverage,
        }

    # Map layer names to Pydantic schemas for structured validation
    _LAYER_SCHEMAS: dict[str, type[BaseModel]] = {
        "incident_view": IncidentView,
        "evidence_pack": EvidencePack,
        "action_plan": ActionPlan,
    }

    async def _try_structured_layer(
        self,
        llm,
        prompt: str,
        schema_model: type[BaseModel],
        layer_name: str,
        pipeline_run_id: str | None,
        expected_keys: list[str] | None = None,
        layer_timeout: int | None = None,
    ) -> dict | None:
        """Ask the provider to return the schema directly. None = fall back.

        Returns None rather than raising for every failure mode -- unsupported
        provider, transport error, timeout, or a response that is somehow still
        not the schema. The caller then runs the prose path, so the worst case
        of trying is one wasted call, never a lost report.

        A structured success is recorded as a decision so adoption is
        measurable: the baseline harness counts schema failures per LLM call,
        and without this marker a drop in failures could not be attributed to
        this change rather than to the model having a good day.
        """
        try:
            structured_llm = llm.with_structured_output(schema_model)
        except Exception as exc:  # noqa: BLE001 — provider cannot do it
            logger.debug(
                "structured_output_unsupported", layer=layer_name, error=str(exc)[:200]
            )
            return None

        if layer_timeout is None:
            layer_timeout = summary_timeouts(None)[0]
        try:
            result = await asyncio.wait_for(
                structured_llm.ainvoke(prompt), timeout=layer_timeout
            )
        except Exception as exc:  # noqa: BLE001 — includes TimeoutError
            logger.warning(
                "structured_output_call_failed",
                layer=layer_name,
                error_type=type(exc).__name__,
            )
            return None

        # Providers may hand back the model, a dict, or (on some paths) raw text.
        if isinstance(result, schema_model):
            if expected_keys and not set(expected_keys) <= result.model_fields_set:
                logger.warning(
                    "structured_output_required_fields_missing",
                    layer=layer_name,
                    missing=sorted(set(expected_keys) - result.model_fields_set),
                )
                return None
            payload = result.model_dump()
        elif isinstance(result, dict):
            if expected_keys and not set(expected_keys) <= set(result):
                logger.warning(
                    "structured_output_required_fields_missing",
                    layer=layer_name,
                    missing=sorted(set(expected_keys) - set(result)),
                )
                return None
            try:
                payload = schema_model.model_validate(result).model_dump()
            except Exception as exc:  # noqa: BLE001 — invalid model output
                logger.warning(
                    "structured_output_schema_invalid",
                    layer=layer_name,
                    error=str(exc)[:500],
                )
                return None
        else:
            logger.debug("structured_output_unexpected_shape", layer=layer_name)
            return None

        if pipeline_run_id:
            await self.log_decision(
                pipeline_run_id,
                decision_point="summary_structured_output",
                chosen="native_schema",
                rationale=(
                    "provider returned the layer schema directly; no prose "
                    "parsing was required"
                ),
                context={"layer": layer_name, "schema": schema_model.__name__},
            )
        return payload

    async def _call_json_layer(
        self,
        llm,
        prompt_template: str,
        context: str,
        expected_keys: list[str] | None = None,
        layer_name: str = "unknown",
        pipeline_run_id: str | None = None,
        validation_failures: list[str] | None = None,
        layer_timeout: int | None = None,
    ) -> dict:
        """Call LLM with a JSON-requesting prompt. Returns parsed dict or error stub.

        F-4: tries provider-native structured output first, falling back to the
        historical parse-from-prose path. This stage is where the failures
        actually are -- measured on the reference K3s install 2026-08-22, the summary made 796
        of the pipeline's 1,557 LLM calls and accounted for **all 57** recorded
        schema failures (7.16%); every other stage measured zero. Recovering
        JSON with a regex is what makes those 57 possible.

        The fallback is not optional politeness: ``with_structured_output``
        needs provider support (function calling / json_schema), and this
        deployment has already run three different models. A provider that
        cannot do it must still produce a report.
        """
        # Truncate context to token budget, and RECORD it when it happens.
        # Dropping evidence silently is what made F-5 invisible: six call sites
        # truncated and none of them counted it, so a summary written from a
        # partial context looked identical to one written from the whole thing.
        # This is the layer path, so the decision log picks it up where the
        # baseline harness already reads.
        report = truncate_with_report(
            context, _MAX_CONTEXT_TOKENS, label=layer_name or "layer"
        )
        safe_context = report.text
        if report.truncated and pipeline_run_id:
            await self.log_decision(
                pipeline_run_id,
                decision_point="context_truncated",
                chosen=layer_name or "layer",
                rationale=(
                    f"context exceeded {_MAX_CONTEXT_TOKENS} tokens; dropped "
                    f"{report.dropped_chars} of {report.original_chars} chars "
                    f"({report.dropped_fraction:.1%})"
                ),
            )
        prompt = prompt_template.format(system=_SYSTEM_PROMPT, context=safe_context)
        schema_model = self._LAYER_SCHEMAS.get(layer_name)
        if layer_timeout is None:
            layer_timeout = summary_timeouts(None)[0]

        if schema_model is not None:
            structured = await self._try_structured_layer(
                llm,
                prompt,
                schema_model,
                layer_name,
                pipeline_run_id,
                expected_keys,
                layer_timeout=layer_timeout,
            )
            if structured is not None:
                return structured

        try:
            resp = await asyncio.wait_for(
                llm.ainvoke(prompt),
                timeout=layer_timeout,
            )
            raw = _extract_text(resp)
            parsed, error = parse_llm_json(
                raw,
                expected_keys=expected_keys,
                context=f"summary_{layer_name}",
            )
            if error:
                logger.warning("JSON layer parse issue", layer=layer_name, reason=error)
                if pipeline_run_id:
                    await self.log_decision(
                        pipeline_run_id,
                        decision_point="summary_schema_validation",
                        chosen="parse_fallback",
                        rationale=error,
                        context={
                            "layer": layer_name,
                            "schema": self._LAYER_SCHEMAS.get(layer_name).__name__
                            if self._LAYER_SCHEMAS.get(layer_name) else None,
                            "expected_keys": expected_keys or [],
                        },
                    )
            # Validate through Pydantic schema if available
            schema = self._LAYER_SCHEMAS.get(layer_name)
            if schema:
                parsed, validation_error = validate_llm_output_with_error(
                    schema, parsed, context=f"summary_{layer_name}"
                )
                if validation_error and pipeline_run_id:
                    await self.log_decision(
                        pipeline_run_id,
                        decision_point="summary_schema_validation",
                        chosen="schema_defaults",
                        rationale=validation_error,
                        context={
                            "layer": layer_name,
                            "schema": schema.__name__,
                            "expected_keys": expected_keys or [],
                        },
                    )
            failure = (validation_error or error) if schema else error
            if failure and validation_failures is not None:
                validation_failures.append(f"{layer_name}:{failure}")
            return parsed
        except asyncio.TimeoutError:
            logger.warning("JSON layer call timed out", layer=layer_name, timeout=layer_timeout)
            if validation_failures is not None:
                validation_failures.append(f"{layer_name}:timeout")
            return {}
        except Exception as exc:
            logger.warning("JSON layer call failed", layer=layer_name, error=str(exc))
            if validation_failures is not None:
                validation_failures.append(f"{layer_name}:{type(exc).__name__}")
        return {}

    async def _fetch_similar_failures(
        self,
        run_data: dict,
        analyses: dict,
        state: dict,
        similar_timeout: int | None = None,
        lookup: dict[str, str] | None = None,
    ) -> list[dict]:
        """Retrieve similar historical failures via semantic search (blocks before LLM).

        A lookup that failed or timed out never costs the summary: the list is
        empty, and ``lookup["status"]`` is set to ``SIMILAR_FAILURES_UNAVAILABLE``
        so the report can say the search did not happen.
        """
        lookup = {} if lookup is None else lookup
        # W23c AGT-11: no project-history search keyed on a pasted inline input.
        if is_inline_state(state):
            return []
        if similar_timeout is None:
            similar_timeout = summary_timeouts(state)[1]
        top_error = ""
        for _tc_id, analysis in self._sorted_analyses(analyses)[:5]:
            root_cause = _usable_root_cause(analysis)
            if root_cause and len(root_cause) > 20:
                top_error = root_cause[:200]
                break

        if not top_error:
            return []

        try:
            from app.db.postgres import AsyncSessionLocal  # noqa: PLC0415
            from app.models.postgres import TestStatus  # noqa: PLC0415
            from app.services.agent_memory_service import recall_similar  # noqa: PLC0415
            from app.services.semantic_search import semantic_search  # noqa: PLC0415

            async with AsyncSessionLocal() as db:
                project_id = state.get("project_id")
                if project_id:
                    try:
                        memory_matches = await asyncio.wait_for(
                            recall_similar(
                                db=db,
                                project_id=uuid.UUID(str(project_id)),
                                error_signature=top_error,
                                entity_type="analysis",
                                limit=5,
                                raise_on_provider_error=True,
                            ),
                            timeout=similar_timeout,
                        )
                    except asyncio.TimeoutError:
                        raise  # the same store is asked next: do not wait for it twice
                    except Exception as exc:  # noqa: BLE001 -- the test search below may still answer
                        logger.warning("similar_failures_memory_unavailable", error_type=type(exc).__name__)
                        lookup["status"] = SIMILAR_FAILURES_UNAVAILABLE
                        memory_matches = []
                    named = self._format_memory_recall_items(
                        memory_matches, await self._remembered_test_names(db, project_id, memory_matches),
                    )
                    if named:
                        return named

                items, _total, _pages = await asyncio.wait_for(
                    semantic_search(
                        db=db,
                        q=top_error,
                        page=1,
                        size=5,
                        project_id=state.get("project_id"),
                        status=TestStatus.FAILED.value,
                        raise_on_provider_error=True,
                    ),
                    timeout=similar_timeout,
                )
            if items:
                lookup.pop("status", None)
            return items
        except asyncio.TimeoutError:
            logger.warning(
                "similar_failures_retrieval_timed_out",
                timeout_seconds=similar_timeout,
            )
            lookup["status"] = SIMILAR_FAILURES_UNAVAILABLE
            return []
        except Exception as exc:
            # The type only: the error can quote the failure text that was searched for.
            logger.warning("similar_failures_retrieval_failed_non_blocking", error_type=type(exc).__name__)
            lookup["status"] = SIMILAR_FAILURES_UNAVAILABLE
            return []

    @staticmethod
    async def _remembered_test_names(
        db: Any, project_id: Any, matches: list[dict[str, Any]],
    ) -> dict[str, str]:
        """Test names by test id: an analysis memory holds only the id of its test."""
        test_ids = []
        for match in matches:
            try:
                test_ids.append(uuid.UUID(str(getattr(match.get("memory"), "entity_id", ""))))
            except ValueError:
                continue
        if not test_ids:
            return {}
        rows = await db.execute(
            select(TestCase.id, TestCase.test_name)
            .join(TestRun, TestRun.id == TestCase.test_run_id)
            .where(TestCase.id.in_(test_ids), TestRun.project_id == uuid.UUID(str(project_id)))
        )
        return {str(row.id): row.test_name for row in rows}

    @staticmethod
    def _format_memory_recall_items(
        matches: list[dict[str, Any]], test_names: dict[str, str],
    ) -> list[dict[str, Any]]:
        """Convert audited memory recall results into summary-context items.

        The report lists them by test name, so a match whose test has none is left out.
        """
        items: list[dict[str, Any]] = []
        for match in sorted(
            matches,
            key=lambda item: (
                -float(item.get("similarity") or 0),
                str(getattr(item.get("memory"), "id", "")),
            ),
        ):
            memory = match.get("memory")
            test_id = str(getattr(memory, "entity_id", ""))
            if test_id not in test_names:
                continue
            items.append({
                "test_case_id": test_id,
                "test_name": test_names[test_id],
                "failure_category": getattr(memory, "failure_category", None),
                "root_cause_summary": getattr(memory, "root_cause_summary", None),
                "relevance_score": match.get("similarity"),
                "source_mode_used": "agent_memory",
                "retrieval_audit": match.get("retrieval_audit"),
                "memory_reference": match.get("memory_reference"),
            })
        return items[:5]

    def _build_fallback_structured_report(
        self,
        run_data: dict[str, Any],
        anomaly_summary: str,
        anomalies: list[dict[str, Any]],
        analyses: dict[str, dict[str, Any]],
        error_message: str | None = None,
        similar_failures: list[dict[str, Any]] | None = None,
        fallback_kind: str = "model_failed",
    ) -> dict[str, Any]:
        failed = failing_count(run_data)
        pass_rate = float(run_data.get("pass_rate") or 0.0)
        build = run_data.get("build_number") or "unknown"
        branch = run_data.get("branch") or "unknown"

        category_counts: dict[str, int] = {}
        recommended_actions: list[str] = []
        stack_traces: list[str] = []
        flaky_test_ids: list[str] = []
        data_sources: set[str] = set()

        for test_id, analysis in self._sorted_analyses(analyses):
            category = _confirmed_category(analysis)
            category_counts[category] = category_counts.get(category, 0) + 1

            if analysis.get("is_flaky"):
                flaky_test_ids.append(str(test_id))

            for action in (analysis.get("recommended_actions") or []) if category != "UNKNOWN" else []:
                action_text = str(action).strip()
                if action_text and action_text not in recommended_actions:
                    recommended_actions.append(action_text)

            for evidence in analysis.get("evidence_references") or []:
                source = str(evidence.get("source") or "").strip()
                excerpt = str(evidence.get("excerpt") or "").strip()
                if source:
                    data_sources.add(source)
                if excerpt and len(stack_traces) < 3:
                    stack_traces.append(excerpt[:300])

        if failed == 0:
            criticality = "LOW"
        elif pass_rate >= 90:
            criticality = "MEDIUM"
        elif pass_rate >= 75:
            criticality = "HIGH"
        else:
            criticality = "CRITICAL"
        # D-145 / S-B-5: no release verdict guessed from the pass rate. The
        # read fills it from the stored release decision, or leaves it empty.
        release_impact = None

        # W23c F-1: an inline invocation's counts are the caller's supplied failures, not the build's.
        # D-119: no release verdict in the sentence. This stage runs before the release-risk stage, so it could
        # only guess one from the pass rate, and the guess outlived the stored decision and any override.
        inline = run_data.get("status") == SEEDED_STATUS
        comparison = ""
        for finding in anomalies:
            if finding.get("type") == "pass_rate_regression" and not inline:
                median = finding.get("baseline_pass_rate")
                sample = finding.get("sample_size")
                if median is not None and sample:
                    comparison = (
                        f"The rate is below the {median:.1f}% median of {sample} "
                        f"prior {'run' if sample == 1 else 'runs'} of this suite. "
                    )
                break
        summary_sentence = (
            f"Build {build} on branch {branch} — {_format_results_line(run_data)} "
            f"{comparison}{_category_sentence(analyses)} "
            + FALLBACK_SENTENCES.get(fallback_kind, FALLBACK_SENTENCES["model_failed"])
        )

        log_anomalies = [
            str(item.get("description") or item.get("summary") or item.get("message") or item)
            for item in anomalies[:5]
        ]
        if anomaly_summary and not log_anomalies:
            log_anomalies = [anomaly_summary]

        likely_cause = "Insufficient evidence to determine root cause."
        for analysis in analyses.values():
            root_cause_summary = _usable_root_cause(analysis)
            if root_cause_summary:
                likely_cause = root_cause_summary
                break

        if error_message and fallback_kind == "model_failed":
            immediate_mitigation = "Verify the configured local LLM model is available, then re-run the summary stage."
        elif fallback_kind == "refused":
            immediate_mitigation = "Check the AI settings if a language model should write this summary."
        else:
            immediate_mitigation = "Review the failing suites and rerun the affected tests."


        fallback_fix_recommendations = recommended_actions[:5] or [
            "Review the top failing tests and confirm whether the issue is product, environment, or test-data related.",
            *(
                ["Restore or retarget the configured Ollama model before re-running AI-assisted summary generation."]
                if fallback_kind == "model_failed"
                else []
            ),
        ]

        # ── Executive panel (structured, scannable) ────────────────────
        from app.services.executive_panel_builder import build_executive_panel

        executive_panel = build_executive_panel(
            run_data=run_data,
            category_counts=category_counts,
            flaky_count=len(flaky_test_ids),
            anomaly_count=len(anomalies),
            cluster_count=0,
            release_impact=release_impact,
            recommended_actions=fallback_fix_recommendations[:3],
        )

        return {
            "executive_panel": executive_panel,
            "layer1_executive_summary": summary_sentence,
            "layer2_incident_view": {
                "what_failed": anomaly_summary or f"{failed} tests failed in build {build}",
                "likely_cause": likely_cause,
                "scope": run_data.get("jenkins_job") or run_data.get("ocp_namespace") or "test run scope not recorded",
                "criticality": criticality,
                "release_impact": release_impact,
                "failure_breakdown": _failure_breakdown(category_counts),
            },
            "layer3_evidence_pack": {
                "top_stack_traces": stack_traces,
                "log_anomalies": [item for item in log_anomalies if item],
                "flaky_test_ids": flaky_test_ids[:10],
                "similar_historical_failures": [
                    str(sf.get("test_name", ""))[:100]
                    for sf in (similar_failures or [])[:5]
                ],
                "data_sources_used": sorted(data_sources),
                "citations": [],
            },
            "layer4_action_plan": {
                "immediate_mitigation": immediate_mitigation,
                "fix_recommendations": fallback_fix_recommendations,
                "validation_steps": [
                    "Re-run the failed suites after addressing the top suspected cause.",
                    "Confirm the configured summary model is present before retrying the AI pipeline.",
                ],
                "rollback_guidance": "Rollback the last relevant environment or application change if the same failures persist after remediation.",
                "owner_hints": {
                    "qa": "Validate the failing scenarios and capture any repeatable evidence.",
                    "developer": "Investigate the dominant failure category and remediate the highest-impact root cause first.",
                    "sre": "Check environment health, service dependencies, and local model availability for the AI stack.",
                    "release_manager": (
                        "These are failures supplied with the request, not this run's results: judge the release "
                        "from the run itself."
                        if inline
                        else "Read this run's verdict on the release gate; resolve the failures before release."
                    ),
                },
            },
        }

    @staticmethod
    def _stringify_value(value: Any) -> str:
        if value is None:
            return ""
        if hasattr(value, "value"):
            return str(value.value)
        return str(value)

    # ── Markdown builder (backward-compat legacy field) ────────────────────────

    def _build_markdown(self, structured: dict) -> str:
        layer1 = structured.get("layer1_executive_summary", "")
        layer2 = structured.get("layer2_incident_view", {})
        layer3 = structured.get("layer3_evidence_pack", {})
        layer4 = structured.get("layer4_action_plan", {})

        sections: list[str] = []
        sections.append(f"## Executive Summary\n{layer1}")

        if layer2:
            sections.append(
                "## Incident View\n"
                f"**What failed:** {layer2.get('what_failed', '—')}\n"
                f"**Likely cause:** {layer2.get('likely_cause', '—')}\n"
                f"**Scope:** {layer2.get('scope', '—')}\n"
                f"**Criticality:** {layer2.get('criticality', '—')}\n"
                f"**Release impact:** {layer2.get('release_impact') or '—'}"
            )

        if layer3:
            sources = ", ".join(layer3.get("data_sources_used", []))
            flaky = ", ".join(layer3.get("flaky_test_ids", []))
            anomalies_text = "\n".join(f"- {a}" for a in layer3.get("log_anomalies", []))
            sections.append(
                "## Evidence Pack\n"
                f"**Data sources:** {sources or '—'}\n"
                f"**Flaky tests:** {flaky or 'None'}\n"
                + (f"{SIMILAR_FAILURES_UNAVAILABLE_LINE}\n"
                   if layer3.get("similar_failures_status") == SIMILAR_FAILURES_UNAVAILABLE else "")
                + (f"**Log anomalies:**\n{anomalies_text}" if anomalies_text else "")
            )

        if layer4:
            fix_recs = "\n".join(f"- {r}" for r in layer4.get("fix_recommendations", []))
            val_steps = "\n".join(f"- {s}" for s in layer4.get("validation_steps", []))
            sections.append(
                "## Action Plan\n"
                f"**Immediate mitigation:** {layer4.get('immediate_mitigation', '—')}\n\n"
                f"**Fix recommendations:**\n{fix_recs or '—'}\n\n"
                f"**Validation steps:**\n{val_steps or '—'}\n\n"
                f"**Rollback guidance:** {layer4.get('rollback_guidance', '—')}"
            )

        return "\n\n".join(sections)

    # ── Persistence ───────────────────────────────────────────────────────────

    async def _store_summary(
        self,
        test_run_id: str,
        structured: dict,
        state: dict,
    ) -> None:
        # W23c AGT-11: an inline-input invocation's summary is a draft of the INVOCATION: no
        # run_summaries write (the run's latest summary) and no AI-history version. Its output
        # lives only in its agent_stage_results row.
        if is_inline_state(state):
            return
        db = get_mongo_db()
        now = datetime.now(timezone.utc)

        # Extract citations from layer3 if present
        layer3 = structured.get("layer3_evidence_pack") or {}
        citations = layer3.get("citations", []) if isinstance(layer3, dict) else []
        data_sources = (
            layer3.get("data_sources_used", []) if isinstance(layer3, dict) else []
        )
        summary_provenance = structured.get("_provenance") or {}
        # Read the flag from the provenance block, which is where ``run()``
        # actually records it. This previously read ``structured["_fallback_
        # _used"]`` — a key nothing in the codebase ever wrote, so the stored
        # value was False for every summary ever generated, including ones
        # whose own text said the LLM had been unavailable.
        fallback_used = bool(summary_provenance.get("fallback_used", False))

        # The content fields, built once: the ``$set`` below keeps them as the
        # LATEST summary (the fast read), and AIH-01 appends the same dict as
        # an immutable ``run_summary`` version (W03 contract section 1.4).
        payload = {
            # Layer 1: backward-compat field
            "executive_summary": structured.get("layer1_executive_summary"),
            # Legacy markdown report built from all layers
            "markdown_report": self._build_markdown(structured),
            # All 4 layers stored independently for structured API access
            "layer1_executive_summary": structured.get("layer1_executive_summary"),
            "layer2_incident_view": structured.get("layer2_incident_view"),
            "layer3_evidence_pack": structured.get("layer3_evidence_pack"),
            "layer4_action_plan": structured.get("layer4_action_plan"),
            # Structured executive panel (ES-2)
            "executive_panel": structured.get("executive_panel"),
            # Pipeline metadata
            "anomaly_count": len(state.get("anomalies") or []),
            "is_regression": state.get("is_regression", False),
            "analysis_count": len(state.get("analyses") or {}),
            # Epic 6 additions
            "fallback_used": fallback_used,
            "citations": citations,
            "summary_provenance": summary_provenance,
        }

        await db[Collections.RUN_SUMMARIES].update_one(
            {"test_run_id": test_run_id},
            {
                "$set": {
                    "test_run_id": test_run_id,
                    "project_id": state.get("project_id"),
                    "build_number": state.get("build_number"),
                    **payload,
                    "generated_at": now,
                    "schema_version": 4,  # v4 = v3 + executive_panel
                    "provenance": {
                        "schema_version": 4,
                        "data_sources_used": data_sources,
                        "fallback_used": fallback_used,
                        "generated_at": now.isoformat(),
                        "summary_provenance": summary_provenance,
                    },
                }
            },
            upsert=True,
        )
        # AIH-01: the immutable version. Never raises: the summary is stored.
        from app.services.ai_history_service import record_run_summary_version

        await record_run_summary_version(
            mongo=db,
            test_run_id=test_run_id,
            project_id=state.get("project_id"),
            pipeline_run_id=state.get("pipeline_run_id"),
            payload=payload,
            generated_at=now,
        )


def _extract_text(response) -> str:
    raw = response.content if hasattr(response, "content") else str(response)
    return str(raw).strip()
