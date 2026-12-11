"""AI agent for grounded two-run comparison reports."""
from __future__ import annotations

import json
import re
from typing import Any

import structlog

from app.models.agent_contracts import RunCompareAgentOutput, validate_agent_contract
from app.services.llm_json_parser import parse_llm_json
from app.services.prompt_registry import get_prompt_text

logger = structlog.get_logger("agents.run_compare")

#: Part of ``uq_run_comparison_report_scope`` and of ``run_compare_ai_service._get_row``'s
#: filter, so v2 reports (they carry ``ai_changes``, AIH-03) never serve a cached v1 row.
#: The prompt TEXT is unchanged (W03 contract 0.12): the AI-analysis changes ride in the
#: LLM context as plain data, and ``ai_changes`` is attached deterministically after
#: parsing, whatever the model returned.
PROMPT_VERSION = "run_compare_v2"

#: ``ai_analysis_changes`` in the LLM context keeps at most this many test changes.
_CONTEXT_TEST_CHANGES = 10

# Prompt texts live in the prompt registry (AI-F2) — edit there, with a
# manifest bump + eval-gate attestation.
_SYSTEM_PROMPT = get_prompt_text("run_compare_system")

_REPORT_PROMPT = get_prompt_text("run_compare_report")


class RunCompareAgent:
    """Small, stateless agent that narrates a deterministic run diff."""

    async def generate(self, compare_payload: dict[str, Any]) -> dict[str, Any]:
        context = _build_context(compare_payload)
        fallback = build_fallback_report(compare_payload)
        try:
            from app.services.llm_factory import get_llm

            llm = await get_llm(temperature=0.0)
            response = await llm.ainvoke(
                _REPORT_PROMPT.format(
                    system=_SYSTEM_PROMPT,
                    context=json.dumps(context, default=str, ensure_ascii=True),
                )
            )
            raw = getattr(response, "content", str(response))
            parsed, err = parse_llm_json(
                raw,
                expected_keys=[
                    "executive_summary",
                    "risk_level",
                    "key_differences",
                    "new_risks",
                    "resolved_risks",
                    "duration_concerns",
                    "recommended_actions",
                    "confidence",
                    "confidence_reason",
                ],
                fallback=fallback,
                context="run_compare_report",
            )
            if err:
                parsed = fallback
            else:
                # D-148: nothing compared the model's figures with the payload.
                # A summary that states a failure count, total or pass rate
                # the two sides do not have is replaced by the deterministic
                # report.
                wrong = summary_figure_mismatches(
                    str(parsed.get("executive_summary") or ""), compare_payload
                )
                if wrong:
                    logger.warning("run_compare_ai_report_figures_rejected", figures=wrong[:5])
                    parsed, err = fallback, "figures_mismatch"
            parsed["status"] = "ready"
            parsed["fallback_used"] = bool(err)
            parsed["ai_changes"] = ai_changes_of(compare_payload)
            parsed["markdown_report"] = _markdown_from_report(parsed)
            report = validate_agent_contract(
                RunCompareAgentOutput,
                parsed,
                agent_name="run_compare",
                agent_version="v1",
                fallback_used=bool(parsed.get("fallback_used")),
                confidence=int(parsed.get("confidence") or 0),
                evidence_refs=[{"type": "risk_level", "id": str(parsed.get("risk_level"))}],
                decision_reason=str(parsed.get("confidence_reason") or "run_compare_ai_report"),
            )
            report["ai_changes"] = ai_changes_of(compare_payload)
            return report
        except Exception as exc:
            # structlog's BoundLogger doesn't accept positional ``%s``-style
            # args; passing them raises TypeError mid-except, which would
            # propagate the original LLM failure as a 500 from the compare
            # endpoint. Use kwargs.
            logger.warning("run_compare_ai_report_fallback_used", error=str(exc))
            return build_validated_fallback_report(compare_payload)


#: D-148 / review findings 5-6: only a CLEAR claim about a side's totals is
#: checked, and anything else passes (a false negative costs nothing; a false
#: positive swaps a correct narrative for the deterministic one, and the swap
#: is cached). Two shapes are read:
#:
#: * a failed-out-of-total claim: "2 failed tests out of 10", "2 tests failed
#:   out of 10", "2 of the 10 tests failed";
#: * a pass or failure RATE: "a pass rate of 80.0%", "93.8% pass rate",
#:   "failure rate of 6%". "took 40% longer", "rose by 150%", "(100%)" and
#:   "30% slower" are not rates and are not read.
_TESTS = r"(?:tests?|test\s+cases?|cases?)"
_FAILED_OUT_OF_RE = re.compile(
    rf"\b(\d+)\s+(?:failed|failing)\s+{_TESTS}\s+(?:out\s+)?of\s+(?:the\s+)?(\d+)\b(?!\s*%)"
    rf"|\b(\d+)\s+{_TESTS}\s+failed\s+(?:out\s+)?of\s+(?:the\s+)?(\d+)\b(?!\s*%)"
    rf"|\b(\d+)\s+(?:out\s+)?of\s+(?:the\s+)?(\d+)\s+{_TESTS}\s+(?:failed|were\s+failing|are\s+failing|fail)\b",
    re.IGNORECASE,
)
#: "PR 482 failed ...": a number that names something is not a count.
_NOT_A_COUNT_BEFORE = re.compile(
    r"(?:build|run|version|pr|job|step|stage|attempt|commit|pipeline|issue|ticket|#|no\.)\s*$",
    re.IGNORECASE,
)
_RATE_LINK = r"\s+(?:of|was|is|at|=|:|stood\s+at|stayed\s+at|remained\s+at|remains\s+at)?\s*(?:about\s+|around\s+)?"
_PASS_RATE_RE = re.compile(
    rf"\b(?:pass(?:ing)?|success)\s+rate{_RATE_LINK}(\d+(?:\.(\d+))?)\s*%"
    rf"|\b(\d+(?:\.(\d+))?)\s*%\s+(?:pass(?:ing)?|success)\s+rate\b",
    re.IGNORECASE,
)
_FAIL_RATE_RE = re.compile(
    rf"\bfail(?:ure)?\s+rate{_RATE_LINK}(\d+(?:\.(\d+))?)\s*%"
    rf"|\b(\d+(?:\.(\d+))?)\s*%\s+fail(?:ure)?\s+rate\b",
    re.IGNORECASE,
)


def _side_int(side: dict, key: str) -> int:
    try:
        return int(side.get(key) or 0)
    except (TypeError, ValueError):
        return 0


def _rate_mismatch(match: re.Match, rates: list[float]) -> bool:
    value_text = match.group(1) or match.group(3)
    decimals = len(match.group(2) or match.group(4) or "")
    tolerance = 0.5 * 10 ** -decimals + 1e-9
    return bool(rates) and not any(abs(float(value_text) - rate) <= tolerance for rate in rates)


def summary_figure_mismatches(summary: str, compare_payload: dict[str, Any]) -> list[str]:
    """The figures in ``summary`` that clearly contradict ``left`` / ``right``
    (D-148): a failed-out-of-total claim whose count is no side's failures or
    whose total is no side's total, or a pass / failure rate that is no side's.

    Lenient on purpose (review findings 5-6): a figure passes when it matches
    either side (or both runs together); a rate passes within the rounding its
    written precision allows; every other number in the text is ignored.
    """
    sides = [s for s in (compare_payload.get("left"), compare_payload.get("right")) if isinstance(s, dict)]
    if not sides or not summary:
        return []

    failed = {_side_int(s, "failed_tests") for s in sides}
    failed |= {_side_int(s, "failed_tests") + _side_int(s, "broken_tests") for s in sides}
    totals = {_side_int(s, "total_tests") for s in sides}
    totals |= {
        _side_int(s, "passed_tests") + _side_int(s, "failed_tests") + _side_int(s, "broken_tests") for s in sides
    }
    if len(sides) == 2:  # "out of 130 across both runs"
        failed.add(sum(_side_int(s, "failed_tests") for s in sides))
        totals.add(sum(_side_int(s, "total_tests") for s in sides))
    pass_rates = [float(s["pass_rate"]) for s in sides if isinstance(s.get("pass_rate"), (int, float))]
    fail_rates = [100.0 - rate for rate in pass_rates]

    wrong: list[str] = []
    for match in _FAILED_OUT_OF_RE.finditer(summary):
        if _NOT_A_COUNT_BEFORE.search(summary[: match.start()]):
            continue
        count_text, total_text = next(
            (match.group(i), match.group(i + 1)) for i in (1, 3, 5) if match.group(i) is not None
        )
        if int(count_text) not in failed or int(total_text) not in totals:
            wrong.append(match.group(0))
    wrong += [m.group(0) for m in _PASS_RATE_RE.finditer(summary) if _rate_mismatch(m, pass_rates)]
    wrong += [m.group(0) for m in _FAIL_RATE_RE.finditer(summary) if _rate_mismatch(m, fail_rates)]
    return wrong


def build_validated_fallback_report(
    compare_payload: dict[str, Any],
) -> dict[str, Any]:
    """Build the contract-valid deterministic report without creating an LLM."""
    fallback = build_fallback_report(compare_payload)
    fallback["status"] = "ready"
    fallback["fallback_used"] = True
    fallback["ai_changes"] = ai_changes_of(compare_payload)
    fallback["markdown_report"] = _markdown_from_report(fallback)
    report = validate_agent_contract(
        RunCompareAgentOutput,
        fallback,
        agent_name="run_compare",
        agent_version="v1",
        fallback_used=True,
        confidence=int(fallback.get("confidence") or 0),
        evidence_refs=[
            {"type": "risk_level", "id": str(fallback.get("risk_level"))}
        ],
        decision_reason="run_compare_deterministic_fallback",
    )
    report["ai_changes"] = ai_changes_of(compare_payload)
    return report


def _available_ai_diff(compare_payload: dict[str, Any]) -> dict[str, Any] | None:
    brief = compare_payload.get("ai_analysis_diff")
    if isinstance(brief, dict) and brief.get("available"):
        return brief
    return None


def ai_changes_of(compare_payload: dict[str, Any]) -> list[str]:
    """The report's ``ai_changes``: the deterministic lines of the payload's
    ``ai_analysis_diff`` (``ai_history_core.build_ai_changes``), or ``[]``. Never
    model output, so the list is the same whether the LLM answered or not."""
    brief = _available_ai_diff(compare_payload)
    changes = brief.get("ai_changes") if brief else None
    return [str(item) for item in changes] if isinstance(changes, list) else []


def _top_deltas(compare_payload: dict[str, Any], classification: str, limit: int = 8) -> list[dict[str, Any]]:
    return [
        {
            "test_name": d.get("test_name"),
            "suite_name": d.get("suite_name"),
            "left_status": d.get("left_status"),
            "right_status": d.get("right_status"),
            "delta_duration_ms": d.get("delta_duration_ms"),
            "error_hint": d.get("error_message"),
        }
        for d in compare_payload.get("test_deltas", [])
        if d.get("classification") == classification
    ][:limit]


def _build_context(compare_payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "scope": compare_payload.get("scope"),
        "suite_name": compare_payload.get("suite_name"),
        "selection": compare_payload.get("selection"),
        "left": compare_payload.get("left"),
        "right": compare_payload.get("right"),
        "deltas": {
            "delta_total": compare_payload.get("delta_total"),
            "delta_passed": compare_payload.get("delta_passed"),
            "delta_failed": compare_payload.get("delta_failed"),
            "delta_broken": compare_payload.get("delta_broken"),
            "delta_skipped": compare_payload.get("delta_skipped"),
            "delta_pass_rate": compare_payload.get("delta_pass_rate"),
            "delta_duration_ms": compare_payload.get("delta_duration_ms"),
            "new_failures": compare_payload.get("new_failures"),
            "fixed": compare_payload.get("fixed"),
            "still_failing": compare_payload.get("still_failing"),
            "regressed": compare_payload.get("regressed"),
            "coverage_changes": compare_payload.get("coverage_changes"),
            "duration_spikes": compare_payload.get("duration_spikes"),
            "new_tests": compare_payload.get("new_tests"),
            "removed_tests": compare_payload.get("removed_tests"),
            "renamed": compare_payload.get("renamed"),
        },
        "top_new_failures": _top_deltas(compare_payload, "new_failure"),
        "top_regressions": _top_deltas(compare_payload, "regressed"),
        "top_coverage_changes": _top_deltas(compare_payload, "coverage_change"),
        "top_still_failing": _top_deltas(compare_payload, "still_failing"),
        "top_duration_spikes": _top_deltas(compare_payload, "duration_spike"),
        "top_fixed": _top_deltas(compare_payload, "fixed"),
        **_ai_analysis_context(compare_payload),
    }


def _ai_analysis_context(compare_payload: dict[str, Any]) -> dict[str, Any]:
    """AIH-03: how the AI analysis changed between the two runs, as plain data for the
    model (only when it could be computed; at most ``_CONTEXT_TEST_CHANGES`` test changes)."""
    brief = _available_ai_diff(compare_payload)
    if brief is None:
        return {}
    changes = dict(brief)
    test_changes = changes.get("test_changes")
    if isinstance(test_changes, list):
        changes["test_changes"] = test_changes[:_CONTEXT_TEST_CHANGES]
    return {"ai_analysis_changes": changes}


def build_fallback_report(compare_payload: dict[str, Any]) -> dict[str, Any]:
    new_failures = int(compare_payload.get("new_failures") or 0)
    regressed = int(compare_payload.get("regressed") or 0)
    still_failing = int(compare_payload.get("still_failing") or 0)
    duration_spikes = int(compare_payload.get("duration_spikes") or 0)
    fixed = int(compare_payload.get("fixed") or 0)
    delta_pass_rate = compare_payload.get("delta_pass_rate")
    suite = compare_payload.get("suite_name")
    scope_label = f"suite {suite}" if suite else "the selected runs"

    risk_level = "LOW"
    if new_failures >= 5 or regressed >= 5:
        risk_level = "CRITICAL"
    elif new_failures or regressed:
        risk_level = "HIGH"
    elif still_failing or duration_spikes:
        risk_level = "MEDIUM"

    key_differences = [
        f"{new_failures} new failure(s)",
        f"{regressed} regression(s)",
        f"{fixed} fixed test(s)",
        f"{duration_spikes} duration spike(s)",
    ]
    coverage_changes = compare_payload.get("coverage_changes")
    if coverage_changes:
        key_differences.append(f"{coverage_changes} coverage change(s) involving skipped or unknown outcomes")
    if delta_pass_rate is not None:
        key_differences.insert(0, f"Pass rate changed by {delta_pass_rate:+.1f} percentage points")

    executive_summary = (
        f"Comparison for {scope_label} found {new_failures} new failure(s), "
        f"{regressed} regression(s), and {fixed} fixed test(s). "
        f"Risk level is {risk_level} based on deterministic status and duration deltas. "
        "Insufficient AI analysis evidence for root-cause claims."
    )

    return {
        "status": "ready",
        "executive_summary": executive_summary,
        "risk_level": risk_level,
        "key_differences": key_differences,
        "new_risks": [
            item.get("test_name") or "Unnamed test"
            for item in _top_deltas(compare_payload, "new_failure", limit=5)
        ],
        "resolved_risks": [
            item.get("test_name") or "Unnamed test"
            for item in _top_deltas(compare_payload, "fixed", limit=5)
        ],
        "duration_concerns": [
            item.get("test_name") or "Unnamed test"
            for item in _top_deltas(compare_payload, "duration_spike", limit=5)
        ],
        "recommended_actions": _recommended_actions(risk_level, new_failures, regressed, duration_spikes),
        "confidence": 65 if risk_level in ("LOW", "MEDIUM") else 75,
        "confidence_reason": "Deterministic comparison was available; root-cause evidence was not included.",
        "fallback_used": True,
    }


def _recommended_actions(
    risk_level: str,
    new_failures: int,
    regressed: int,
    duration_spikes: int,
) -> list[str]:
    actions: list[str] = []
    if new_failures or regressed:
        actions.append("Triage new failures before release decisions.")
    if duration_spikes:
        actions.append("Review duration spikes for infrastructure or performance regressions.")
    if risk_level in ("LOW", "MEDIUM"):
        actions.append("Review the diff table and rerun only the impacted suite if needed.")
    return actions or ["No immediate action required beyond normal review."]


def _markdown_from_report(report: dict[str, Any]) -> str:
    def bullets(items: list[str]) -> str:
        return "\n".join(f"- {item}" for item in items) or "- None"

    sections = [
        "## Executive Summary\n" + str(report.get("executive_summary") or ""),
        "## Key Differences\n" + bullets(report.get("key_differences") or []),
        "## Recommended Actions\n" + bullets(report.get("recommended_actions") or []),
        f"## Confidence\n{report.get('confidence', 0)}/100 - {report.get('confidence_reason', '')}",
    ]
    ai_changes = report.get("ai_changes") or []
    if ai_changes:
        sections.append("## AI analysis changes\n" + bullets([str(item) for item in ai_changes]))
    return "\n\n".join(sections)
