"""``build_rows``: the executions behind one mark of a chart. The rows are given; its SQL runs on PostgreSQL in
tests/integration/test_chart_rows_postgres.py."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.core.analytics_errors import AnalyticsQueryError
from app.services import chart_rows_service as service
from app.services.analytics_scope import AnalyticsScope

PROJECT, CASE, RUN = (uuid.UUID(int=n) for n in (1, 5, 6))
# 01:30 on 2 November in India is still 1 November in UTC, the day the window ends on.
NOW = datetime(2026, 11, 2, 1, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))


def scope(**changed) -> AnalyticsScope:
    given = {"project_id": PROJECT, "allowed_project_ids": None, "release_ids": (), "suite_names": (), "days": 30}
    return AnalyticsScope(**{**given, **changed})


def drill(metric="failed", **selected) -> service.RowsRequest:
    return service.parse_rows_request(metric, list(selected), None, selected, 1, 2, scope=scope())


class Rows:
    """A session that answers every read with ``rows``."""

    def __init__(self, *rows) -> None:
        self.rows, self.asked = rows, []

    async def execute(self, statement, params):
        self.asked.append(params)
        return SimpleNamespace(fetchall=lambda: self.rows)


def execution(**changed) -> SimpleNamespace:
    row = {"total": 5, "distinct_total": None, "id": CASE, "test_name": "pays", "test_fingerprint": "fp", "suite": "Pay",
           "status": "FAILED", "duration_ms": 12, "run_id": RUN, "created_at": datetime(2026, 10, 30, 8, 0),
           "failure_category": None, "error_line": "boom", "release_id": None, "release_name": None}
    return SimpleNamespace(**{**row, **changed})


async def test_a_page_carries_its_rows_the_total_and_what_they_mean():
    db = Rows(execution(), execution(id=RUN))
    page = await service.build_rows(db, scope(), drill(suite="pay"), now=NOW)

    assert [item["id"] for item in page["items"]] == [str(CASE), str(RUN)]
    assert (page["total"], page["pages"], page["reconciliation"]["value"]) == (5, 3, 5)
    assert page["items"][0]["created_at"] == "2026-10-30T08:00:00+00:00", "a stored time without a zone is UTC"
    assert (page["definitions"]["metric"], page["definitions"]["dimensions"]) == ("failed", ["suite"])
    (asked,) = db.asked
    assert asked["period_start"] == datetime(2026, 10, 3, tzinfo=timezone.utc), "30 UTC days that end on 1 November"
    assert PROJECT in asked.values() or str(PROJECT) in asked.values()


async def test_a_person_who_may_not_read_the_project_gets_an_empty_page_and_nothing_is_read():
    db = Rows(execution())
    page = await service.build_rows(db, scope(denied=True), drill(suite="pay"), now=NOW)
    assert (page["items"], page["total"], page["pages"], db.asked) == ([], 0, 0, [])
    assert page["definitions"]["metric"] == "failed"


def test_a_bucket_value_postgresql_cannot_store_is_refused_before_the_read():
    with pytest.raises(AnalyticsQueryError) as refused:
        drill(suite="pay" + chr(0) + "ments")
    assert refused.value.status_code == 422 and "NUL" in refused.value.message
