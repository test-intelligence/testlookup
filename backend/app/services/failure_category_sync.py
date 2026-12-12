"""Keep ``test_cases.failure_category`` in step with the analysis of that test.

Two columns hold a failure's category: ``ai_analysis.failure_category`` (what
the analysis concluded) and ``test_cases.failure_category`` (what Failure
Analysis, the trend and chart rows, digests, failure groups and My Failures
read). ``POST /analyze`` wrote both; the pipeline's batch upsert wrote only the
first. So every run analysed by the pipeline showed its categories on Run
Intelligence and "100% Unknown" everywhere else -- the reference K3s install had 69 such
analyses and none on its test cases (E2E 2026-10-10).
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import or_, update

from app.models.postgres import FailureCategory, TestCase

_VALID = {c.value for c in FailureCategory}

SOURCE_HUMAN = "human"
SOURCE_ANALYSIS = "analysis"
SOURCE_CORROBORATED = "corroborated"


def _category_value(category: Any) -> str | None:
    value = getattr(category, "value", category)
    if not isinstance(value, str):
        return None
    value = value.strip().upper()
    return value if value in _VALID else None


def analysis_attempt_requires_unknown_target(
    analysis: Any,
    routing_metadata: Any = None,
) -> bool:
    """Whether an attempt may replace only an empty/UNKNOWN latest row.

    Failed attempts and abstentions remain useful in immutable history, but
    they must not replace an accepted answer or change its release projection.
    """
    if not isinstance(analysis, dict):
        return True
    category = _category_value(analysis.get("failure_category"))
    if category in (None, FailureCategory.UNKNOWN.value) or analysis.get("error"):
        return True
    metadata = routing_metadata if isinstance(routing_metadata, dict) else {}
    return "analysis_mode" in metadata and metadata["analysis_mode"] is None


def analysis_attempt_can_replace(
    existing_category: Any,
    analysis: Any,
    routing_metadata: Any = None,
) -> bool:
    """Apply the latest-row retry rule outside PostgreSQL upserts too."""
    if not analysis_attempt_requires_unknown_target(analysis, routing_metadata):
        return True
    existing = _category_value(existing_category)
    return existing in (None, FailureCategory.UNKNOWN.value)


async def mirror_ai_category(db, test_case_id, category: Any) -> None:
    """Copy an analysis's category onto its test case.

    Never overrides a label a person set (a correction, the bulk Classify): a
    re-run pipeline must not undo a human decision. It does replace an earlier
    analysis's label. It used to fill only an empty column, so the first
    analysis won for good and the Tests tab kept reading Flaky after a later
    analysis said Product Bug (D-85, D-150). UNKNOWN is not a category worth
    copying -- it is what an unset one already reads as.
    """
    value = _category_value(category)
    if value is None or value == FailureCategory.UNKNOWN.value:
        return
    await db.execute(
        update(TestCase)
        .where(
            TestCase.id == test_case_id,
            or_(
                TestCase.failure_category_source.is_(None),
                TestCase.failure_category_source != SOURCE_HUMAN,
            ),
        )
        .values(failure_category=value, failure_category_source=SOURCE_ANALYSIS)
    )


async def mirror_release_category(db, test_case_id, category: Any) -> None:
    """Mirror a category proven safe for automated release consumers.

    The distinct source lets later read-time gates reject legacy or otherwise
    uncorroborated analysis labels without weakening human labels.
    """
    value = _category_value(category)
    if value is None or value == FailureCategory.UNKNOWN.value:
        return
    await db.execute(
        update(TestCase)
        .where(
            TestCase.id == test_case_id,
            or_(
                TestCase.failure_category_source.is_(None),
                TestCase.failure_category_source != SOURCE_HUMAN,
            ),
        )
        .values(failure_category=value, failure_category_source=SOURCE_CORROBORATED)
    )


async def withhold_ai_category(db, test_case_id) -> None:
    """Clear only an untrusted automated category awaiting corroboration.

    A human projection remains authoritative. An accepted replacement clears
    every automated projection, including an older corroborated exemption;
    rejected retries never call this helper and therefore preserve it.
    """
    await db.execute(
        update(TestCase)
        .where(
            TestCase.id == test_case_id,
            or_(
                TestCase.failure_category_source.is_(None),
                TestCase.failure_category_source != SOURCE_HUMAN,
            ),
        )
        .values(
            failure_category=FailureCategory.UNKNOWN.value,
            failure_category_source=SOURCE_ANALYSIS,
        )
    )


async def apply_human_category(db, test_case_id, category: Any) -> None:
    """A person's correction is the category, whatever was there before."""
    value = _category_value(category)
    if value is None:
        return
    await db.execute(
        update(TestCase)
        .where(TestCase.id == test_case_id)
        .values(failure_category=value, failure_category_source=SOURCE_HUMAN)
    )
