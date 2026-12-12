"""
Release Risk Agent (Stage 6).

Produces a structured go/no-go release recommendation using a two-step approach:

Step 1 — Deterministic 7-dimension scoring model:
  Computes an explainable, auditable risk score from quantitative pipeline data.
  No LLM required for the score itself — results are reproducible and debuggable.

  Dimensions (each 0–100, weighted):
    1. user_impact        (weight 0.25) — PRODUCT_BUG count + failed test blast radius
    2. env_sensitivity    (weight 0.10) — infrastructure failures / env anomalies
    3. reproducibility    (weight 0.15) — fraction of non-flaky failures
    4. regression_likely  (weight 0.20) — new regressions vs historical baseline
    5. hist_recurrence    (weight 0.10) — failures that appeared before (known issues)
    6. blast_radius       (weight 0.15) — clusters spanning multiple suites/services
    7. diagnosis_conf     (weight 0.05) — average confidence score of analyses

  composite_risk = Σ(dim_i * weight_i), clipped to [0, 100]

Step 2 — LLM reasoning (optional):
  The LLM receives the deterministic scores and is asked ONLY to write a narrative
  explanation and enumerate specific blocking issues / conditions.  The recommendation
  itself is derived from the composite score, not the LLM output, making it tamper-proof.

  Recommendation thresholds (configurable via settings):
    composite_risk < 20  → GO
    20 ≤ composite_risk < 55 → CONDITIONAL_GO
    composite_risk ≥ 55  → NO_GO

  Pass-rate hard floor: if pass_rate < threshold * 0.7 → NO_GO regardless of score.
"""
import asyncio
import json
import structlog
import uuid

from app.agents.base import BaseAgent
from app.agents.consistency import (
    check_release_consistency,
    log_consistency_failures,
)
from app.agents.evidence import EvidenceRef
from app.core.config import settings
from app.db.postgres import AsyncSessionLocal
from app.models.agent_contracts import ReleaseRiskAgentOutput, validate_agent_contract
from app.models.postgres import Defect, ReleaseDecision
from app.services.defect_status import ACTIVE_STATUSES
from app.services.criticality_service import (
    SCORE_MODEL_VERSION,
    apply_verdict_floor,
    compute_composite,
    compute_dimension_scores,
    score_to_recommendation,
)
from app.models.llm_schemas import ReleaseReasoning, validate_llm_output_with_error
from app.services.llm_factory import get_llm
from app.services.llm_json_parser import parse_llm_json
from app.services.pipeline_ai_scope import effective_llm_timeout
from app.services.pipeline_lease import LeaseLost, verify_lease
from app.services.prompt_registry import get_prompt_text
from app.services.redaction_service import redact_text
from app.services.untrusted_input import WRAP_OVERHEAD, wrap_untrusted

logger = structlog.get_logger("agents.release_risk")

# AIC-02: the reasoning call waits at most this long, and never longer than the
# Settings > AI timeout frozen into the pipeline (computed per run, not at import).
_AGENT_ID = "agent.release_risk.v1"
_LLM_REASONING_TIMEOUT_CAP = 90
_RELEASE_SUMMARY_PROMPT_LIMIT = 4000 + WRAP_OVERHEAD
_RELEASE_FAILURE_PROMPT_LIMIT = 120 + WRAP_OVERHEAD
_RELEASE_CATEGORY_PROMPT_LIMIT = 64 + WRAP_OVERHEAD

# Prompt text lives in the prompt registry (AI-F2) — edit there, with a
# manifest bump + eval-gate attestation.
_REASONING_PROMPT = get_prompt_text("release_risk_reasoning")

# Composite risk thresholds below which LLM is skipped (cost optimization)
_EXTREME_GO_THRESHOLD = 10         # Clearly safe — skip LLM
_EXTREME_NO_GO_THRESHOLD = 75      # Clearly blocked — skip LLM


REASONING_FALLBACK = "fallback"
# input_snapshot["verdict_driver"] when scoring raised and the stage stored its
# substitute CONDITIONAL_GO at risk 50 (S-B-4).
VERDICT_DRIVER_SCORER_FAILED = "scorer_failed"
_FALLBACK_MARKER = "LLM reasoning unavailable"


def _keeps_stored_reasoning(record, decision: dict) -> bool:
    """True when a retry has only the fallback text for the same scores.

    A deep run whose first attempt was reaped and second resumed wrote the row
    twice: the model's paragraph and its blockers, then "LLM reasoning
    unavailable" with none, a minute later and with no user action (D-147).
    The fallback says nothing the model's answer for the same dimension scores
    did not, so the stored explanation stays. New scores always replace it.
    """
    if decision.get("reasoning_source") != REASONING_FALLBACK:
        return False
    stored = getattr(record, "reasoning", None) or ""
    if not stored or _FALLBACK_MARKER in stored:
        return False
    return getattr(record, "dimension_scores", None) == decision.get("dimension_scores")


class ReleaseRiskAgent(BaseAgent):
    stage_name = "release_risk"

    async def run(self, state: dict) -> dict:
        pipeline_run_id: str = state["pipeline_run_id"]
        project_id: str = state["project_id"]
        test_run_id: str = state["test_run_id"]

        await self.mark_stage_running(pipeline_run_id)
        await self.broadcast_progress(project_id, {"status": "running", "message": "Evaluating release readiness…"})

        scorer_failed = False
        try:
            decision = await self._evaluate(state)
        except Exception as exc:
            scorer_failed = True
            # structlog-on-stdlib-positional-args trap: pass via kwargs.
            logger.error(
                "release_risk_evaluation_failed",
                error=str(exc), exc_info=True,
            )
            decision = {
                "recommendation": "CONDITIONAL_GO",
                "risk_score": 50,
                "dimension_scores": {},
                "blocking_issues": [],
                "conditions_for_go": ["Manual review required — automated assessment failed"],
                "reasoning": f"Release risk agent encountered an error: {exc}",
            }
            # A substituted CONDITIONAL_GO at risk 50 is indistinguishable, in
            # the stored decision, from one the scorer actually computed. This
            # stage gates releases, so the substitution has to be on the record.
            await self.log_decision(
                pipeline_run_id,
                decision_point="release_scoring",
                chosen="fallback_conditional_go",
                rationale=(
                    "deterministic scoring failed; substituted CONDITIONAL_GO at risk 50 "
                    "pending manual review rather than emitting a computed verdict"
                ),
                alternatives=["computed_recommendation"],
                context={"error_type": type(exc).__name__},
            )

        # Assemble input snapshot for audit/reproducibility
        state["release_memory_context"] = decision.get("memory_context")
        input_snapshot = await self._assemble_input_snapshot(state, decision)
        if scorer_failed:
            # S-B-4: the substitute verdict above is not a measured one. The
            # gate page reads this exact key to say "not scored" instead of
            # drawing a 50 ring the scorer never computed.
            input_snapshot["verdict_driver"] = VERDICT_DRIVER_SCORER_FAILED
        decision["input_snapshot"] = input_snapshot
        await self._persist_decision(
            test_run_id,
            pipeline_run_id,
            decision,
            input_snapshot=input_snapshot,
            fencing_token=state.get("_fencing_token"),
        )

        # The GO / CONDITIONAL_GO / NO_GO call is the pipeline's terminal
        # judgement and the one a human is most likely to be asked to justify.
        await self.log_decision(
            pipeline_run_id,
            decision_point="release_recommendation",
            chosen=str(decision["recommendation"]),
            rationale=(
                f"risk score {decision['risk_score']} across "
                f"{len(decision.get('dimension_scores') or {})} dimension(s); "
                f"{len(decision.get('blocking_issues') or [])} blocking issue(s), "
                f"{len(decision.get('conditions_for_go') or [])} condition(s) for go"
            ),
            alternatives=[
                option for option in ("GO", "CONDITIONAL_GO", "NO_GO")
                if option != decision["recommendation"]
            ],
            context={
                "risk_score": decision["risk_score"],
                "composite_risk": decision.get("composite_risk", decision["risk_score"]),
                "blocking_issues": len(decision.get("blocking_issues") or []),
                "score_model_version": str(decision.get("score_model_version") or ""),
            },
        )
        await self.mark_stage_done(
            pipeline_run_id,
            result_data={
                "recommendation": decision["recommendation"],
                "risk_score": decision["risk_score"],
                "composite_risk": decision.get("composite_risk", decision["risk_score"]),
            },
        )
        await self.broadcast_progress(project_id, {
            "status": "completed",
            "recommendation": decision["recommendation"],
            "risk_score": decision["risk_score"],
        })

        consistency_report = check_release_consistency(decision)
        log_consistency_failures(consistency_report, pipeline_run_id=pipeline_run_id)

        structured_evidence = [
            EvidenceRef(
                source="score_model",
                ref_id=str(decision.get("score_model_version", SCORE_MODEL_VERSION) or "v1"),
                strength="strong",
                contribution=max(0, min(100, int(100 - decision.get("risk_score", 50)))),
            ),
        ]
        if consistency_report is not None:
            structured_evidence.append(EvidenceRef(
                source="consistency_report",
                ref_id=consistency_report.agent,
                strength="weak",
                contribution=100 if consistency_report.all_passed else 0,
            ))

        return validate_agent_contract(
            ReleaseRiskAgentOutput,
            {"release_decision": decision},
            agent_name=self.stage_name,
            structured_evidence=structured_evidence,
            decision_reason=(
                f"Deterministic release score produced {decision['recommendation']} "
                f"at risk {decision['risk_score']}"
                + consistency_report.decision_suffix()
            ),
        )

    # ── Evaluation orchestrator ───────────────────────────────────────────────

    async def _evaluate(self, state: dict) -> dict:
        analyses = state.get("analyses", {})
        release_analyses = self._release_safe_analyses(analyses)
        anomalies = state.get("anomalies", [])
        pass_rate = state.get("pass_rate", 0.0)
        is_regression = state.get("is_regression", False)
        regression_tests = state.get("regression_tests", [])
        failure_clusters = state.get("failure_clusters", [])
        executive_summary = state.get("executive_summary", "")

        release_memory_context = await self._load_release_memory_context(state["project_id"])
        open_defects = int(release_memory_context.get("open_defects") or 0)
        # D-04: the run's unquarantined real failures and the project's open
        # defects by severity. The score saw failures only through the pass
        # rate and every defect as 2 points, so four product failures and an
        # open P1 read GO.
        signals = await self._load_run_release_signals(state)
        by_severity = signals.get("open_defects_by_severity") or {}
        blocking_failures = int(signals.get("blocking_failures") or 0)
        blocking_defects = int(signals.get("blocking_defects") or 0)

        # ── Step 1: deterministic dimension scoring ───────────────────────────
        dim_scores = compute_dimension_scores(
            analyses=release_analyses,
            anomalies=anomalies,
            pass_rate=pass_rate,
            is_regression=is_regression,
            regression_tests=regression_tests,
            failure_clusters=failure_clusters,
            open_defects=by_severity or open_defects,
        )

        composite = compute_composite(dim_scores)

        # ── Policy-based evaluation (ENT-02) ─────────────────────────────
        # Resolve the effective policy for this project and evaluate all rules.
        # If no policy is configured, falls back to hardcoded thresholds.
        policy_result = None
        policy_context = {
            "flaky_count": sum(
                1 for a in release_analyses.values() if a.get("is_flaky")
            ),
            "open_defects": open_defects,
            "open_defects_source": release_memory_context.get("source"),
            "regression_test_count": len(regression_tests),
            "blocking_failures": blocking_failures,
            "blocking_defects": blocking_defects,
            "open_defects_by_severity": dict(by_severity),
            "failure_kind_counts": self._failure_kind_counts(release_analyses),
            "failure_kind_confidences": self._failure_kind_confidences(
                release_analyses
            ),
        }
        await self._attach_duration_regressions(state, policy_context)
        try:
            from app.services.policy_evaluator_service import evaluate_policy
            async with AsyncSessionLocal() as policy_db:
                policy_result = await evaluate_policy(
                    project_id=state["project_id"],
                    dim_scores=dim_scores,
                    pass_rate=pass_rate,
                    context=policy_context,
                    db=policy_db,
                )
                composite = policy_result.effective_composite
                recommendation = policy_result.recommendation
        except Exception as exc:
            logger.warning("policy_evaluation_failed_using_defaults", error=str(exc))
            policy_result = None

        if policy_result is None:
            # Freeze the hardcoded fallback as an explicit synthetic policy so
            # the terminal critic can replay the exact verdict later without
            # consulting mutable configuration or active policy state.
            threshold = settings.RELEASE_PASS_RATE_THRESHOLD
            try:
                from types import SimpleNamespace

                from app.services.criticality_service import HARD_FLOOR_FACTOR, _weights
                from app.services.policy_evaluator_service import evaluate_policy

                frozen_default = SimpleNamespace(
                    id=None,
                    version=None,
                    rules={
                        "thresholds": {
                            "go_threshold": 20.0,
                            "no_go_threshold": 55.0,
                            "pass_rate_minimum": threshold,
                            "pass_rate_hard_floor_factor": HARD_FLOOR_FACTOR,
                        },
                        "dimension_weights": _weights(),
                        "rules": [],
                    },
                )
                policy_result = await evaluate_policy(
                    project_id=None,
                    dim_scores=dim_scores,
                    pass_rate=pass_rate,
                    context=policy_context,
                    db=None,  # type: ignore[arg-type] -- override is DB-free
                    policy_override=frozen_default,
                )
                policy_result.policy_level = "hardcoded"
                policy_result.policy_snapshot["policy_level"] = "hardcoded"
                composite = policy_result.effective_composite
                recommendation = policy_result.recommendation
            except Exception as exc:
                logger.error("hardcoded_policy_snapshot_failed", error=str(exc))
                if pass_rate < threshold * 0.7:
                    composite = max(composite, 60.0)
                recommendation = score_to_recommendation(composite, pass_rate, threshold)
                recommendation, _reasons = apply_verdict_floor(
                    recommendation,
                    blocking_failures=blocking_failures,
                    blocking_defects=blocking_defects,
                )

        # ── Step 2: LLM reasoning (non-blocking — failures gracefully degrade) ─
        # Cost optimization: skip LLM for extreme scores (saves ~10K tokens/day)
        deterministic_only = bool(state.get("_cost_budget_block")) or state.get(
            "_cost_budget_mode_override"
        ) in {"ml", "rules"}
        if deterministic_only:
            llm_extras = {
                "reasoning": (
                    f"Composite risk score {composite:.1f}/100. "
                    "Narrative enrichment was skipped by the persisted cost-budget "
                    "decision; the recommendation and risk score remain deterministic."
                ),
                "blocking_issues": self._deterministic_blocking_issues(dim_scores),
                "conditions_for_go": [],
            }
        elif composite < _EXTREME_GO_THRESHOLD:
            llm_extras = {
                "reasoning": (
                    f"Composite risk score {composite:.1f}/100 — all dimensions in the green zone. "
                    f"Pass rate {pass_rate:.1f}% is well above threshold. No LLM reasoning required."
                ),
                "blocking_issues": [],
                "conditions_for_go": [],
            }
        elif composite >= _EXTREME_NO_GO_THRESHOLD:
            blocking = self._deterministic_blocking_issues(dim_scores)
            llm_extras = {
                "reasoning": (
                    f"Composite risk score {composite:.1f}/100 — critical risk across multiple dimensions. "
                    f"Pass rate {pass_rate:.1f}%. Release is strongly blocked."
                ),
                "blocking_issues": blocking,
                "conditions_for_go": [],
            }
        else:
            llm_extras = await self._get_llm_reasoning(
                dim_scores,
                composite,
                recommendation,
                executive_summary,
                release_analyses,
                timeout=effective_llm_timeout(
                    state, agent_id=_AGENT_ID, cap=_LLM_REASONING_TIMEOUT_CAP
                ),
            )

        result = {
            "recommendation": recommendation,
            "risk_score": int(composite),
            "composite_risk": composite,
            "dimension_scores": dim_scores,
            "blocking_issues": llm_extras.get("blocking_issues", []),
            "conditions_for_go": llm_extras.get("conditions_for_go", []),
            "reasoning": llm_extras.get("reasoning", f"Composite risk {composite:.1f}/100."),
            "reasoning_source": llm_extras.get("reasoning_source", "deterministic"),
            "score_model_version": SCORE_MODEL_VERSION,
            "memory_context": release_memory_context,
            "policy_replay_context": policy_context,
        }

        # Attach policy evaluation for persistence (ENT-02)
        if policy_result is not None:
            result["policy_id"] = policy_result.policy_id
            result["policy_evaluation"] = policy_result.to_dict()
            # Add policy-triggered blocking issues to the list
            for ev in policy_result.rule_evaluations:
                if not ev.passed and ev.action == "BLOCK":
                    result["blocking_issues"].append(f"[Policy] {ev.message}")
                elif not ev.passed and ev.action == "WARN":
                    result["conditions_for_go"].append(f"[Policy] {ev.message}")
            # Kind-budget downgrade counterfactual (US-9.3) — a downgraded
            # NO_GO is conditional on the excused failures really being
            # infra/test-code noise, so surface it as a condition for go.
            # Only when the downgrade actually survived (a failing BLOCK
            # rule can restore NO_GO, in which case the counterfactual
            # lives in the policy_evaluation trail instead).
            if policy_result.kind_rule_applied and policy_result.kind_counterfactual:
                result["conditions_for_go"].append(
                    f"[Policy] {policy_result.kind_counterfactual}"
                )

        return result

    @staticmethod
    def _release_safe_analyses(analyses: object) -> dict[str, dict]:
        """Release-facing copies with uncorroborated LLM categories withheld."""
        from app.services.kind_evidence import release_safe_analysis

        if not isinstance(analyses, dict):
            return {}
        return {
            str(test_id): release_safe_analysis(
                analysis,
                history=(
                    analysis.get("flakiness_data")
                    if isinstance(analysis, dict)
                    else None
                ),
            )
            for test_id, analysis in analyses.items()
        }

    @staticmethod
    async def _attach_duration_regressions(state: dict, policy_context: dict) -> None:
        """Add the run's stored duration findings for the opt-in
        ``perf_regression`` policy rule (EXEC-05). Only when the run was
        evaluated, so a run without findings -- and every policy without the
        rule -- sees exactly the context it saw before. Own session, and never
        raises: a failed read cannot poison the policy evaluation's session,
        it only leaves the rule reporting "not measured"."""
        try:
            from app.services.duration_regression_service import load_policy_summary

            async with AsyncSessionLocal() as db:
                summary = await load_policy_summary(db, state.get("test_run_id"))
        except Exception as exc:  # noqa: BLE001 -- the gate must still evaluate
            logger.warning("duration_regressions_context_failed", error=str(exc))
            return
        if summary is not None:
            policy_context["duration_regressions"] = summary

    @staticmethod
    def _failure_kind_counts(analyses: dict) -> dict[str, int]:
        """Bucket analyzed failures into the derived kind triad (US-9.3).

        Uses the canonical mapping in ``app/services/failure_kind.py`` over
        each analysis's classifier verdict. Analyses that errored (or carry
        no category) resolve to ``unknown`` — the kind-aware gate counts
        unknown as product, so classification gaps can never soften a
        verdict. Execution status isn't carried on the analysis dicts, so
        the BROKEN nudge does not apply here (also conservative: those rows
        stay unknown → product).
        """
        from app.services.failure_kind import FAILURE_KINDS, failure_kind

        counts: dict[str, int] = {kind: 0 for kind in FAILURE_KINDS}
        for analysis in analyses.values():
            if not isinstance(analysis, dict):
                counts["unknown"] += 1
                continue
            kind = failure_kind(analysis.get("failure_category"), analysis.get("status"))
            counts[kind] = counts.get(kind, 0) + 1
        return counts

    @staticmethod
    def _failure_kind_confidences(analyses: dict) -> dict[str, list[int | None]]:
        """Per-failure kind confidences bucketed by kind (AI-4).

        Parallel to :meth:`_failure_kind_counts` — for each kind, one entry
        per analyzed failure of that kind carrying its evidence-checklist
        confidence (``_audit.kind_evidence.confidence``), falling back to the
        plain classifier confidence, or None when neither is known. Consumed
        by ``policy_evaluator_service._apply_kind_rules`` when a kind budget
        sets ``min_confidence_to_excuse`` (None entries are conservatively
        treated as below any floor).
        """
        from app.services.failure_kind import FAILURE_KINDS, failure_kind
        from app.services.kind_evidence import kind_confidence_of

        confidences: dict[str, list[int | None]] = {kind: [] for kind in FAILURE_KINDS}
        for analysis in analyses.values():
            if not isinstance(analysis, dict):
                confidences["unknown"].append(None)
                continue
            kind = failure_kind(analysis.get("failure_category"), analysis.get("status"))
            confidences.setdefault(kind, []).append(kind_confidence_of(analysis))
        return confidences

    # ── LLM reasoning (Step 2) ────────────────────────────────────────────────

    async def _get_llm_reasoning(
        self,
        dim_scores: dict,
        composite: float,
        recommendation: str,
        executive_summary: str,
        analyses: dict,
        *,
        timeout: int | None = None,
    ) -> dict:
        if timeout is None:
            timeout = effective_llm_timeout(
                None, agent_id=_AGENT_ID, cap=_LLM_REASONING_TIMEOUT_CAP
            )
        failure_lines = []
        for tc_id, a in list(analyses.items())[:10]:
            cat = wrap_untrusted(
                str(a.get("failure_category") or "UNKNOWN"),
                limit=_RELEASE_CATEGORY_PROMPT_LIMIT,
            )
            conf = a.get("confidence_score", 0)
            summary = wrap_untrusted(
                str(a.get("root_cause_summary") or "")[:120],
                limit=_RELEASE_FAILURE_PROMPT_LIMIT,
            )
            failure_lines.append(f"- [{cat}] conf={conf}% {summary}")

        safe_summary = (
            wrap_untrusted(
                str(executive_summary), limit=_RELEASE_SUMMARY_PROMPT_LIMIT
            )
            if executive_summary
            else f"Composite risk: {composite:.1f}/100"
        )

        prompt = redact_text(_REASONING_PROMPT.format(
            scores_json=json.dumps(dim_scores, indent=2),
            composite=composite,
            recommendation=recommendation,
            summary=safe_summary,
            failures="\n".join(failure_lines) if failure_lines else "No failures",
        ))

        try:
            llm = await get_llm(temperature=0.0)
            response = await asyncio.wait_for(
                llm.ainvoke(prompt),
                timeout=timeout,
            )
            _raw = response.content if hasattr(response, "content") else str(response)
            content = str(_raw).strip()

            parsed, error = parse_llm_json(
                content,
                expected_keys=["reasoning", "blocking_issues", "conditions_for_go"],
                context="release_risk_reasoning",
            )
            if error:
                logger.warning("LLM reasoning parse issue", reason=error)
            else:
                validated, validation_error = validate_llm_output_with_error(
                    ReleaseReasoning, parsed, context="release_risk_reasoning",
                )
                if validation_error is None:
                    return {**validated, "reasoning_source": "llm"}
                logger.warning(
                    "LLM reasoning schema invalid",
                    error_type="schema_validation",
                )
        except asyncio.TimeoutError:
            logger.warning("LLM reasoning timed out", timeout=timeout)
        except Exception as exc:
            logger.warning("LLM reasoning step failed (non-blocking)", error=str(exc))

        # Deterministic fallback
        blocking = self._deterministic_blocking_issues(dim_scores)
        return {
            "reasoning": (
                f"Composite risk score {composite:.1f}/100 (weights: user_impact=25%, "
                f"regression=20%, blast_radius=15%, reproducibility=15%). "
                f"Recommendation derived deterministically — LLM reasoning unavailable."
            ),
            "blocking_issues": blocking,
            "conditions_for_go": ["Resolve product bugs and rerun failing suites"] if blocking else [],
            "reasoning_source": REASONING_FALLBACK,
        }

    @staticmethod
    def _deterministic_blocking_issues(dim_scores: dict) -> list[str]:
        """Generate blocking issues from dimension scores without LLM."""
        blocking: list[str] = []
        if dim_scores.get("user_impact", 0) > 50:
            blocking.append(f"High user impact score ({dim_scores['user_impact']:.0f}/100) — product bugs detected")
        if dim_scores.get("regression_likely", 0) > 40:
            blocking.append(f"Regression risk elevated ({dim_scores['regression_likely']:.0f}/100)")
        if dim_scores.get("blast_radius", 0) > 50:
            blocking.append(f"Wide blast radius ({dim_scores['blast_radius']:.0f}/100) — failures span multiple clusters")
        return blocking

    # ── Input snapshot ──────────────────────────────────────────────────────

    @staticmethod
    async def _assemble_input_snapshot(state: dict, decision: dict | None = None) -> dict:
        """Build a JSON-serializable snapshot of all inputs used for the decision."""
        from datetime import datetime, timezone as tz
        clusters = state.get("failure_clusters", [])
        decision = decision or {}
        policy_evaluation = decision.get("policy_evaluation") or {}
        policy_context = decision.get("policy_replay_context") or {}
        release_analyses = ReleaseRiskAgent._release_safe_analyses(
            state.get("analyses", {}) or {}
        )
        return {
            "assembled_at": datetime.now(tz.utc).isoformat(),
            "score_model_version": SCORE_MODEL_VERSION,
            "memory_context": state.get("release_memory_context"),
            "pass_rate": state.get("pass_rate", 0.0),
            "total_tests": state.get("total_tests", 0),
            "is_regression": state.get("is_regression", False),
            "regression_test_count": len(state.get("regression_tests", [])),
            "analysis_count": len(state.get("analyses", {})),
            "anomaly_count": len(state.get("anomalies", [])),
            "cluster_count": len(clusters),
            "cluster_summary": [
                {
                    "label": c.get("label", ""),
                    "size": c.get("size", 0),
                    "regression_classification": c.get("regression_classification"),
                }
                for c in clusters[:20]
            ],
            "flaky_finding_count": len(state.get("flaky_findings", [])),
            "test_health_finding_count": len(state.get("test_health_findings", [])),
            # US-9.3 — frozen kind breakdown so the decision is reproducible
            # and the policy simulator can replay kind-aware policies.
            "failure_kind_counts": policy_context.get(
                "failure_kind_counts"
            ) or ReleaseRiskAgent._failure_kind_counts(
                release_analyses
            ),
            # AI-4 — frozen per-failure kind confidences so the simulator can
            # replay policies that set a min_confidence_to_excuse floor.
            "failure_kind_confidences": policy_context.get(
                "failure_kind_confidences"
            ) or ReleaseRiskAgent._failure_kind_confidences(
                release_analyses
            ),
            "dimension_scores": decision.get("dimension_scores") or {},
            "policy_context": policy_context,
            "policy_snapshot": policy_evaluation.get("policy_snapshot") or {},
            "policy_evaluator_version": policy_evaluation.get("evaluator_version"),
        }

    # ── DB helpers ────────────────────────────────────────────────────────────

    @staticmethod
    async def _load_release_memory_context(project_id: str) -> dict:
        async with AsyncSessionLocal() as db:
            try:
                from app.services.agent_memory_service import load_release_risk_memory_context

                memory_context = await load_release_risk_memory_context(
                    db,
                    uuid.UUID(str(project_id)),
                )
                if (
                    memory_context.get("memory_entry_count")
                    or memory_context.get("open_defects")
                ):
                    return memory_context
            except Exception as exc:
                logger.debug("release_risk_memory_context_unavailable", error=str(exc))

            open_defects = await ReleaseRiskAgent._count_open_defects_from_db(db, project_id)
            return {
                "schema_version": 1,
                "memory_layer_version": "agent_memory.consumer_context:v1",
                "source": "defect_table_fallback",
                "open_defects": open_defects,
                "memory_entry_count": 0,
                "memory_references": [],
                "retrieval_audit": {
                    "consumer": "release_risk",
                    "retrieval_strategy": "defect_table_fallback",
                    "project_id": str(project_id),
                },
            }

    @staticmethod
    async def _count_open_defects(project_id: str) -> int:
        context = await ReleaseRiskAgent._load_release_memory_context(project_id)
        return int(context.get("open_defects") or 0)

    @staticmethod
    async def _load_run_release_signals(state: dict) -> dict:
        """The run's blocking failures and the project's open defects by severity."""
        from app.services.run_release_signals import load_run_release_signals

        async with AsyncSessionLocal() as db:
            return await load_run_release_signals(
                db, state.get("test_run_id"), state.get("project_id")
            )

    @staticmethod
    async def _count_open_defects_from_db(db, project_id: str) -> int:
        from sqlalchemy import func as sa_func, select
        result = await db.execute(
            select(sa_func.count(Defect.id))
            .where(Defect.project_id == uuid.UUID(str(project_id)))
            # Live = OPEN or IN_PROGRESS (W06 DEF-01).
            .where(Defect.resolution_status.in_(ACTIVE_STATUSES))
        )
        return int(result.scalar() or 0)

    async def _persist_decision(
        self,
        test_run_id: str,
        pipeline_run_id: str,
        decision: dict,
        input_snapshot: dict | None = None,
        fencing_token: str | None = None,
    ) -> None:
        async with AsyncSessionLocal() as db:
            from sqlalchemy import select
            # D-147: a reaped attempt and its resumed successor both reach this
            # write. The reaper rotates the pipeline's fencing token, so the
            # attempt whose token is gone must not overwrite the decision the
            # live attempt owns. ``None`` (an unfenced caller) passes through.
            if not await verify_lease(db, pipeline_run_id, fencing_token):
                logger.warning(
                    "release_decision_write_fenced_out",
                    pipeline_run_id=str(pipeline_run_id),
                    test_run_id=str(test_run_id),
                )
                raise LeaseLost(pipeline_run_id, fencing_token)
            existing = await db.execute(
                select(ReleaseDecision)
                .where(ReleaseDecision.test_run_id == test_run_id)
                .with_for_update()
            )
            record = existing.scalar_one_or_none()
            if record:
                record.pipeline_run_id = uuid.UUID(str(pipeline_run_id))
                # Risk is an observed automated fact, not part of the human
                # verdict. Keep it current even while the override stands.
                record.risk_score = decision["risk_score"]
                if record.human_override is None:
                    record.recommendation = decision["recommendation"]
                # Once an override exists, recommendation is the explicit human
                # verdict and original_* remains its immutable pre-override
                # snapshot. The row lock serializes this with apply_override,
                # whichever transaction starts first.
                if not _keeps_stored_reasoning(record, decision):
                    record.blocking_issues = decision.get("blocking_issues", [])
                    record.conditions_for_go = decision.get("conditions_for_go", [])
                    record.reasoning = decision.get("reasoning", "")
                record.dimension_scores = decision.get("dimension_scores")
                record.composite_risk = decision.get("composite_risk")
                record.score_model_version = decision.get("score_model_version")
                record.policy_id = decision.get("policy_id")
                record.policy_evaluation = decision.get("policy_evaluation")
                if input_snapshot:
                    record.input_snapshot = input_snapshot
            else:
                db.add(ReleaseDecision(
                    test_run_id=test_run_id,
                    pipeline_run_id=uuid.UUID(str(pipeline_run_id)),
                    recommendation=decision["recommendation"],
                    risk_score=decision["risk_score"],
                    blocking_issues=decision.get("blocking_issues", []),
                    conditions_for_go=decision.get("conditions_for_go", []),
                    reasoning=decision.get("reasoning", ""),
                    dimension_scores=decision.get("dimension_scores"),
                    composite_risk=decision.get("composite_risk"),
                    score_model_version=decision.get("score_model_version"),
                    policy_id=decision.get("policy_id"),
                    policy_evaluation=decision.get("policy_evaluation"),
                    input_snapshot=input_snapshot,
                ))
            await db.commit()

        # AI-1 auto-trigger (shadow): a recorded NO_GO gate decision enqueues
        # an investigation for the run. Own try/except — a broken
        # investigator must NEVER affect the release gate. The service
        # re-checks the agent policy, one-active-per-run, and
        # max_runs_per_day itself.
        if decision.get("recommendation") == "NO_GO":
            try:
                from app.services.agent_investigation_service import (
                    maybe_auto_trigger,
                )

                await maybe_auto_trigger(
                    uuid.UUID(str(test_run_id)), "auto:gate_no_go"
                )
            except Exception as exc:  # noqa: BLE001 — host path isolation
                self.logger.warning(
                    "investigator_auto_trigger_hook_failed",
                    test_run_id=str(test_run_id),
                    error=str(exc),
                )
