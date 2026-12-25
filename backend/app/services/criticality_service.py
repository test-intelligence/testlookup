"""
Criticality Service — shared risk scoring model.

Single source of truth for:
  - 7-dimension weights (driven by settings for runtime configurability)
  - Composite risk computation
  - Recommendation thresholds
  - Cluster-level proportional contribution scoring
  - Scoring model metadata (served via GET /api/v1/scoring-model)

Replaces the inline _WEIGHTS + _compute_dimension_scores in release_risk_agent.py.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Mapping

from app.models.postgres import FailureCategory

if TYPE_CHECKING:
    from app.models.postgres import ReleaseGatePolicy

# 2 (product findings D-04, D-95, D-146): open defects weigh by severity; a
# product bug counts whether or not it carries the flaky flag; and
# ``apply_verdict_floor`` holds GO back while a release-blocking failure or
# defect is open. Decisions stored under model 1 keep their own version and
# are not replayed under this one.
SCORE_MODEL_VERSION = 2

#: Raw ``user_impact`` points per open defect, by severity. It was 2 for any
#: defect, so an open P1 added 0.5 to the composite.
DEFECT_SEVERITY_PRESSURE: dict[str, float] = {
    "CRITICAL": 40.0,
    "HIGH": 20.0,
    "MEDIUM": 5.0,
    "LOW": 2.0,
}
_DEFECT_PRESSURE_OTHER = 2.0

#: A product bug that also carries the flaky flag counts half. The flag used to
#: remove it from ``user_impact`` entirely, so a consistent regression mislabelled
#: flaky scored as no product impact at all (D-146).
_FLAKY_PRODUCT_BUG_WEIGHT = 0.5

# Thresholds for composite risk → recommendation
_GO_THRESHOLD = 20    # composite_risk < 20  → GO
_NO_GO_THRESHOLD = 55  # composite_risk ≥ 55 → NO_GO

# A pass rate below ``HARD_FLOOR_FACTOR × threshold`` forces NO_GO regardless of
# the composite score. Exported (and imported by release_council_service rather
# than re-typed as a literal 0.7) so the value that decides the verdict and the
# value published in the response snapshot cannot drift apart.
HARD_FLOOR_FACTOR = 0.7


def _weights() -> dict[str, float]:
    """Return 7-dimension weights driven by settings (runtime-configurable)."""
    # Late import to avoid circular deps at module load time
    from app.core.config import settings  # noqa: PLC0415

    return {
        "user_impact":       settings.RISK_WEIGHT_USER_IMPACT,
        "env_sensitivity":   settings.RISK_WEIGHT_ENV_SENSITIVITY,
        "reproducibility":   settings.RISK_WEIGHT_REPRODUCIBILITY,
        "regression_likely": settings.RISK_WEIGHT_REGRESSION_LIKELY,
        "hist_recurrence":   settings.RISK_WEIGHT_HIST_RECURRENCE,
        "blast_radius":      settings.RISK_WEIGHT_BLAST_RADIUS,
        "diagnosis_conf":    settings.RISK_WEIGHT_DIAGNOSIS_CONF,
    }


# Per-dimension human-readable description — served by GET /api/v1/scoring-model
# and consumed by the frontend CriticalityMatrix "Why this score?" tooltip.
_DIMENSION_DESCRIPTIONS: dict[str, str] = {
    "user_impact": (
        "Proportion of PRODUCT_BUG failures plus open defect pressure, weighted "
        "by severity (critical 40, high 20, medium 5, low 2 points). "
        "High when core user-visible features are broken."
    ),
    "env_sensitivity": (
        "Infrastructure failure rate plus severe anomaly count. "
        "High when the environment itself is unstable rather than the application code."
    ),
    "reproducibility": (
        "Fraction of non-flaky failures multiplied by (1 − pass_rate). "
        "High when failures are reliably reproduced, not intermittent."
    ),
    "regression_likely": (
        "New regressions detected this run vs recent baselines times regression severity. "
        "High when fresh code changes introduced failures."
    ),
    "hist_recurrence": (
        "Ratio of failing tests that are NOT new regressions — i.e. known issues "
        "still failing from a prior run. High when unresolved failures recur."
    ),
    "blast_radius": (
        "Clusters spanning more than 3 tests plus overall failure breadth. "
        "High when failures spread across many services or test suites."
    ),
    "diagnosis_conf": (
        "Inverted average AI confidence score. "
        "High when the AI is uncertain about root-cause — signals manual review may be needed."
    ),
}


def compute_dimension_scores(
    analyses: dict,
    anomalies: list[dict],
    pass_rate: float,
    is_regression: bool,
    regression_tests: list[str],
    failure_clusters: list[dict],
    open_defects: int | Mapping[str, int],
) -> dict[str, float]:
    """
    Compute all 7 risk dimensions from run-level pipeline data.

    Each dimension is 0–100 (raw, before weighting).
    """
    total_analysed = len(analyses) or 1

    product_bug_weight = sum(
        _FLAKY_PRODUCT_BUG_WEIGHT if a.get("is_flaky") else 1.0
        for a in analyses.values()
        if a.get("failure_category") == FailureCategory.PRODUCT_BUG
    )
    infra_failures = [
        a for a in analyses.values()
        if a.get("failure_category") == FailureCategory.INFRASTRUCTURE
    ]
    flaky_count = sum(1 for a in analyses.values() if a.get("is_flaky"))
    non_flaky = total_analysed - flaky_count

    # 1. User impact: product bug rate + open defect pressure
    user_impact = min(
        100.0, (product_bug_weight / total_analysed) * 80 + defect_pressure(open_defects)
    )

    # 2. Env sensitivity: infra failures + severe anomaly count
    severe_anomalies = sum(1 for a in anomalies if a.get("severity") == "HIGH")
    env_sensitivity = min(100.0, (len(infra_failures) / total_analysed) * 60 + severe_anomalies * 10)

    # 3. Reproducibility: non-flaky rate × failure depth
    reproducibility = min(100.0, (non_flaky / total_analysed) * (100 - pass_rate))

    # 4. Regression likelihood: new regressions this run
    regression_likely = min(100.0, len(regression_tests) * 15 + (50 if is_regression else 0))

    # 5. Historical recurrence: failing tests this run that are NOT new
    # regressions are, by definition, KNOWN/RECURRING failures (still failing
    # from a prior run). ``regression_tests`` holds the new-failure test_case_ids
    # (AnomalyAgent); the complement over the analysed failures is the recurrence
    # set. This previously counted low-confidence analyses, which (a) DOUBLE-
    # COUNTED the same AI-uncertainty signal already captured by ``diagnosis_conf``
    # below — inflating composite risk through two weighted terms whenever the AI
    # was merely unsure — and (b) contradicted this dimension's own definition
    # ("known issues recurring"). It now measures actual recurrence.
    new_regression_ids = {str(t) for t in (regression_tests or [])}
    recurring = sum(1 for k in analyses if str(k) not in new_regression_ids)
    hist_recurrence = min(100.0, (recurring / total_analysed) * 80)

    # 6. Blast radius: clusters spanning multiple test cases
    multi_suite_clusters = sum(1 for c in failure_clusters if c.get("size", 1) > 3)
    blast_radius = min(100.0, multi_suite_clusters * 20 + (1 - pass_rate / 100) * 40)

    # 7. Diagnosis confidence (inverted): low avg confidence = uncertain risk
    avg_conf = (
        sum(a.get("confidence_score", 0) for a in analyses.values()) / total_analysed
        if analyses else 0
    )
    diagnosis_conf = max(0.0, 100.0 - avg_conf)

    return {
        "user_impact":       round(user_impact, 1),
        "env_sensitivity":   round(env_sensitivity, 1),
        "reproducibility":   round(reproducibility, 1),
        "regression_likely": round(regression_likely, 1),
        "hist_recurrence":   round(hist_recurrence, 1),
        "blast_radius":      round(blast_radius, 1),
        "diagnosis_conf":    round(diagnosis_conf, 1),
    }


def defect_pressure(open_defects: int | Mapping[str, int] | None) -> float:
    """Raw ``user_impact`` points for the project's open defects.

    A severity breakdown weighs each defect by ``DEFECT_SEVERITY_PRESSURE``. A
    bare count (older callers and stored snapshots) keeps 2 points a defect.
    """
    if not open_defects:
        return 0.0
    if isinstance(open_defects, Mapping):
        return float(sum(
            DEFECT_SEVERITY_PRESSURE.get(str(severity).upper(), _DEFECT_PRESSURE_OTHER) * int(count or 0)
            for severity, count in open_defects.items()
        ))
    return float(open_defects) * _DEFECT_PRESSURE_OTHER


def apply_verdict_floor(
    recommendation: str,
    *,
    blocking_failures: int = 0,
    blocking_defects: int = 0,
) -> tuple[str, list[str]]:
    """The verdict a run's open problems allow, and the reasons it was lowered.

    * An open CRITICAL or HIGH defect means NO_GO, as it does for the release
      (``release_defect_service.BLOCKING_SEVERITIES``).
    * A failed test that is not quarantined and not classed flaky or
      infrastructure means at best CONDITIONAL_GO.

    Applied after the score and the failure-kind budgets, before policy rules
    escalate. It never raises a verdict. Before it, a run with four product
    failures and an open P1 defect read GO ("release cleared"), while the
    release containing it read NO_GO (D-04, D-83, D-146).
    """
    reasons: list[str] = []
    if blocking_defects > 0 and recommendation != "NO_GO":
        noun = "defect" if blocking_defects == 1 else "defects"
        reasons.append(f"{blocking_defects} open critical or high {noun}")
        return "NO_GO", reasons
    if blocking_failures > 0 and recommendation == "GO":
        noun = "failure" if blocking_failures == 1 else "failures"
        reasons.append(
            f"{blocking_failures} {noun} not quarantined and not classed flaky or infrastructure"
        )
        return "CONDITIONAL_GO", reasons
    return recommendation, reasons


def compute_composite(
    dim_scores: dict[str, float],
    weights: dict[str, float] | None = None,
) -> float:
    """Weighted sum of dimension scores, clamped to [0, 100].

    When *weights* is None the global defaults from config are used.
    Policy-based release gates pass custom weights from the active policy.
    """
    w = weights or _weights()
    composite = sum(dim_scores.get(k, 0.0) * w.get(k, 0.0) for k in w)
    return round(max(0.0, min(100.0, composite)), 1)


def diagnosis_confidence(dim_scores: Mapping[str, float] | None) -> int:
    """How sure the AI is of the diagnoses behind these scores, 0-100 (0 when nothing was analysed).

    ``diagnosis_conf`` is a risk, so it holds the inverse and falls as the AI
    gets surer. The composite is no confidence either: it adds up risks.
    """
    uncertainty = (dim_scores or {}).get("diagnosis_conf")
    if uncertainty is None:
        return 0
    return round(max(0.0, min(100.0, 100.0 - uncertainty)))


def score_to_recommendation(
    composite: float,
    pass_rate: float,
    threshold: float,
    go_threshold: float = _GO_THRESHOLD,
    no_go_threshold: float = _NO_GO_THRESHOLD,
    hard_floor_factor: float = HARD_FLOOR_FACTOR,
) -> str:
    """Map composite score + pass-rate to GO / CONDITIONAL_GO / NO_GO.

    Order matters — the two NO_GO rules are evaluated first so that nothing
    below can *soften* a NO_GO.

    1. Below ``hard_floor_factor × threshold`` -> NO_GO. Catastrophic, whatever
       the composite says.
    2. Composite at/above ``no_go_threshold`` -> NO_GO.
    3. Composite at/above ``go_threshold`` -> CONDITIONAL_GO.
    4. **Pass rate below the configured ``threshold`` -> CONDITIONAL_GO.**
    5. Otherwise -> GO.

    Rule 4 is the fix for a measured gap: ``threshold`` (the *configured* release
    bar, e.g. 90%) previously gated nothing at all — only 70% of it acted as a
    NO_GO floor. Every run between 63% and 100% returned a clean **GO**, so a
    build with a third of its suite failing was reported as ship-ready. Measured
    across nine levels on a throwaway project:

        pass_rate  100  95  89  83  70  64 | 62     50     0
        before     GO   GO  GO  GO  GO  GO | NO_GO  NO_GO  NO_GO
        after      GO   GO  CG  CG  CG  CG | NO_GO  NO_GO  NO_GO

    It also makes CONDITIONAL_GO reachable. On the cheap "synthesized" path the
    analysis-driven dimensions all score 0, so the composite only ever ran 5-13
    before jumping to 60 via the hard-floor bump — clearing the entire
    [go_threshold, no_go_threshold) band. One of the product's three documented
    states could never occur there. Rule 4 restores it using the operator's own
    configured number rather than a new magic constant.

    All threshold parameters accept policy-driven overrides for ENT-02, so a
    project's ReleaseGatePolicy controls where this band sits via
    ``pass_rate_minimum``.
    """
    if pass_rate < threshold * hard_floor_factor:
        return "NO_GO"
    if composite >= no_go_threshold:
        return "NO_GO"
    if composite >= go_threshold:
        return "CONDITIONAL_GO"
    if pass_rate < threshold:
        # Above the floor but under the configured bar: not a catastrophe, and
        # not a clean go either. Never a plain GO below your own threshold.
        return "CONDITIONAL_GO"
    return "GO"


def score_cluster(
    cluster: dict,
    all_dim_scores: dict[str, float],
    total_analyses: int,
    member_count: int,
) -> dict[str, float]:
    """
    Return each dimension's proportional contribution for a single cluster.

    Uses the full run-level dimension scores and scales them by the fraction of
    the cluster's members vs all analysed tests.  This gives each cluster a
    "share" of the overall risk, proportional to how many failing tests it owns.

    Returns: {dim_name: scaled_score (0-100)}
    """
    if not all_dim_scores or total_analyses == 0 or member_count == 0:
        return {}

    fraction = member_count / total_analyses
    return {
        dim: round(score * fraction, 1)
        for dim, score in all_dim_scores.items()
    }


def _dimensions(weights: dict[str, float]) -> list[dict]:
    return [
        {
            "name": dim,
            "weight": weight,
            "description": _DIMENSION_DESCRIPTIONS.get(dim, ""),
        }
        for dim, weight in weights.items()
    ]


def get_scoring_model_info(
    policy: ReleaseGatePolicy | None = None,
    *,
    level: str | None = None,
) -> dict:
    """
    Return the full scoring model metadata.

    Served by GET /api/v1/scoring-model.
    Consumed by the frontend CriticalityMatrix "Why this score?" tooltip.

    With no ``level`` this is the deployment's default model (config weights,
    module thresholds), unchanged for the callers that score clusters.

    With ``level`` (the second value of ``resolve_effective_policy``), it is
    the model the verdict applies for that project: thresholds and weights are
    read through the SAME extractors ``evaluate_policy`` uses, so the numbers
    "Why this score?" shows cannot diverge from the ones that decided. A
    ``policy`` of ``None`` at level ``hardcoded`` is the config defaults, said
    so in ``policy``.
    """
    if level is None:
        return {
            "version": SCORE_MODEL_VERSION,
            "go_threshold": _GO_THRESHOLD,
            "no_go_threshold": _NO_GO_THRESHOLD,
            "dimensions": _dimensions(_weights()),
        }

    # Late import: policy_evaluator_service imports this module.
    from app.services.policy_evaluator_service import (  # noqa: PLC0415
        _extract_thresholds,
        _extract_weights,
    )

    thresholds = _extract_thresholds(policy)
    return {
        "version": SCORE_MODEL_VERSION,
        "go_threshold": thresholds["go_threshold"],
        "no_go_threshold": thresholds["no_go_threshold"],
        "pass_rate_minimum": thresholds["pass_rate_minimum"],
        "pass_rate_hard_floor_factor": thresholds["pass_rate_hard_floor_factor"],
        "dimensions": _dimensions(_extract_weights(policy)),
        "policy": {
            "policy_id": str(policy.id) if policy is not None and policy.id else None,
            "name": policy.name if policy is not None else None,
            "version": policy.version if policy is not None else None,
            "level": level,
        },
    }
