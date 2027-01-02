"""The ONE defect priority rule (W06 DEF-04 / D-6; the stored severity only since issue 1098).

``priority_of`` (Python) and ``priority_sql`` (Postgres) give the table, the KPI
totals and the trend one answer. ``CASES`` is the shared case table: the SQL
half runs it on PostgreSQL in ``tests/integration/test_defect_trend_postgres.py``,
and ``DefectsPage.test.tsx`` runs the same rows through the page's fallback.
"""
from __future__ import annotations

import re

import pytest

from app.services.defect_status import priority_of, priority_sql

#: (severity, failure_category, ai_confidence_score, expected priority). The category and the confidence are
#: inputs that must NOT matter: each unrated row below used to get a priority from them (issue 1098).
CASES: tuple[tuple[str | None, str | None, int | None, str | None], ...] = (
    ("CRITICAL", "FLAKY", None, "P0"),
    ("high", None, None, "P1"),                 # case-insensitive
    ("MEDIUM", "PRODUCT_BUG", 99, "P2"),        # a confident product bug somebody rated medium
    ("LOW", "INFRASTRUCTURE", 95, "P3"),
    (None, "PRODUCT_BUG", 95, None),            # was P0, "blocking release"
    (None, "PRODUCT_BUG", 80, None),            # was P0
    (None, "PRODUCT_BUG", 79, None),            # was P1
    (None, "INFRASTRUCTURE", None, None),       # was P2
    (None, "FLAKY", None, None),                # was P3
    (None, None, None, None),
    ("", "PRODUCT_BUG", 95, None),
    ("BLOCKER", "PRODUCT_BUG", 95, None),       # not a word the column uses
)


@pytest.mark.parametrize("severity,category,confidence,expected", CASES)
def test_priority_is_the_stored_severity_and_nothing_else(severity, category, confidence, expected):
    assert priority_of(severity) == expected


def test_priority_sql_is_plain_text_without_binds_or_a_select():
    sql = priority_sql("d")
    assert ":" not in sql and "SELECT" not in sql.upper()
    assert sql.startswith("(CASE ") and sql.endswith(" END)")


def test_priority_sql_reads_no_category_and_no_confidence():
    """An AI's confidence is about the category. It must never become a severity again (issue 1098)."""
    sql = priority_sql("d")
    assert "failure_category" not in sql and "confidence" not in sql
    assert "ELSE" not in sql  # no severity -> NULL, not a default level


def test_the_page_counts_as_p0_what_the_release_gate_counts():
    """``count_open_critical_defects`` (the policy's P0 limit) counts one stored word; so does the page's P0."""
    from app.services.metrics_service import P0_DEFECT_SEVERITY

    assert priority_of(P0_DEFECT_SEVERITY) == "P0"
    assert [word for word in ("CRITICAL", "HIGH", "MEDIUM", "LOW") if priority_of(word) == "P0"] == [P0_DEFECT_SEVERITY]


def test_priority_sql_uses_the_alias_and_refuses_anything_else():
    assert "x.severity" in priority_sql("x") and "d.severity" not in priority_sql("x")
    for bad in ("d; DROP TABLE defects", "d.x", ""):
        with pytest.raises(ValueError):
            priority_sql(bad)


def test_python_and_sql_name_the_same_severity_words():
    sql = priority_sql("d")
    pairs = dict(re.findall(r"upper\(d\.severity\) = '(\w+)' THEN '(P\d)'", sql))
    assert pairs == {"CRITICAL": "P0", "HIGH": "P1", "MEDIUM": "P2", "LOW": "P3"}
    for word, priority in pairs.items():
        assert priority_of(word) == priority
