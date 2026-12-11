"""Comparison completeness across retained detail, suite scope, projection lag and recovery."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services import run_compare_service as svc


def _run(**overrides):
    base = dict(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        build_number="build-x",
        branch="main",
        commit_hash=None,
        status="PASSED",
        ingestion_complete=True,
        trigger_source="api",
        total_tests=10,
        passed_tests=10,
        failed_tests=0,
        broken_tests=0,
        skipped_tests=0,
        pass_rate=100.0,
        duration_ms=12345,
        start_time=datetime.now(timezone.utc),
        end_time=datetime.now(timezone.utc),
        primary_suite_name="RealisticTestNGSuite",
        suite_names=["RealisticTestNGSuite"],
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _row(name="result", status="PASSED"):
    return SimpleNamespace(test_fingerprint=name, test_name=name, suite_name="RealisticTestNGSuite",
                           status=status, duration_ms=10)


async def _compare(monkeypatch, left, right, left_detail, right_detail, suite=None):
    monkeypatch.setattr(svc, "_load_summary", AsyncMock(side_effect=[left, right]))
    monkeypatch.setattr(svc, "_load_compare_rows", AsyncMock(side_effect=[left_detail, right_detail]))
    return await svc.compare_runs(None, left.id, right.id, suite_name=suite,
                                  ai_report={"status": "ready"}, include_ai_analysis=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("suite", [None, "RealisticTestNGSuite"])
@pytest.mark.parametrize("left_count,right_count", [(0, 2), (2, 0), (0, 0), (1, 2)])
async def test_one_or_both_details_lost_preserves_only_scope_matched_rollups(monkeypatch, suite, left_count, right_count):
    left = _run(total_tests=2, passed_tests=2)
    right = _run(total_tests=2, passed_tests=1, failed_tests=1)
    left_rows = [_row("earlier"), _row("also_earlier")][:left_count]
    right_rows = [_row("later", "FAILED"), _row("still_later")][:right_count]
    result = await _compare(monkeypatch, left, right, svc._CompareRows(left_count, left_rows),
                            svc._CompareRows(right_count, right_rows), suite)
    states = ["unavailable", "partial", "complete"]
    assert result["detail_availability"] == {"left": states[left_count], "right": states[right_count]}
    assert result["rollup_available"] == {"left": True, "right": True}
    assert result["data_gap"] and result["delta_total"] == 0 and result["delta_failed"] == 1
    assert result["test_deltas"] == result["transitions"] == []
    assert result["removed_tests"] == result["new_failures"] == result["coverage_changes"] == 0
    assert result["ai_report"] is None
    assert result["ai_analysis_diff"] == {"available": False, "reason": "comparison_detail_incomplete"}


@pytest.mark.asyncio
async def test_missing_multi_suite_detail_cannot_borrow_whole_run_counts(monkeypatch):
    run = _run(suite_names=["RealisticTestNGSuite", "other"])
    result = await _compare(monkeypatch, run, _run(), svc._CompareRows(0, []),
                            svc._CompareRows(10, [_row(str(i)) for i in range(10)]), "RealisticTestNGSuite")
    assert result["rollup_available"] == {"left": False, "right": True}
    assert result["delta_pass_rate"] is None and result["delta_duration_ms"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("empty_side", ["left", "right"])
async def test_measured_empty_allows_genuine_additions_and_removals(monkeypatch, empty_side):
    empty = (_run(total_tests=0, passed_tests=0), svc._CompareRows(0, []))
    full = (_run(total_tests=1, passed_tests=1), svc._CompareRows(1, [_row()]))
    (left, left_rows), (right, right_rows) = (empty, full) if empty_side == "left" else (full, empty)
    result = await _compare(monkeypatch, left, right, left_rows, right_rows)
    assert result["data_gap"] is False and result["detail_availability"][empty_side] == "empty"
    assert [row["classification"] for row in result["test_deltas"]] == [
        "new_test" if empty_side == "left" else "removed_test"
    ]


@pytest.mark.asyncio
async def test_suite_with_no_membership_on_either_side_still_raises(monkeypatch):
    with pytest.raises(LookupError, match="was not found in the left and right run"):
        await _compare(monkeypatch, _run(), _run(), svc._CompareRows(0, []), svc._CompareRows(0, []), "other")


@pytest.mark.parametrize("overrides,rows,expected", [
    ({"ingestion_complete": False}, [_row()], "partial"),
    ({"status": "IN_PROGRESS"}, [_row()], "partial"),
    ({"total_tests": 0, "ingestion_complete": None}, [], "unavailable"),
    ({"ingestion_complete": None, "total_tests": 1}, [_row()], "complete"),
    ({"total_tests": 1}, [_row("")], "unavailable"),
    ({"total_tests": 2}, [_row("same"), _row("same")], "complete"),
])
def test_only_reconciled_terminal_rows_supply_detail(overrides, rows, expected):
    assert svc._detail_availability(_run(**overrides), svc._CompareRows(len(rows), rows)) == expected


def test_synthetic_gap_row_is_not_a_test_identity_even_when_counts_match():
    from app.services.placeholder_backfill_service import _placeholder_rows_for_run

    run = _run(total_tests=1)
    marker = SimpleNamespace(**_placeholder_rows_for_run(run, failed=1, broken=0)[0])
    assert svc._detail_availability(run, svc._CompareRows(1, [marker])) == "unavailable"
    marker.test_fingerprint = "real-test-with-a-similar-name"
    assert svc._detail_availability(run, svc._CompareRows(1, [marker])) == "complete"

@pytest.mark.asyncio
async def test_detail_reader_recovers_and_preserves_suite_and_raw_retry_counts():
    """Execute the reader's SQL, including the savepoint around missing storage."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

    run = _run(total_tests=3, suite_names=["auth", "inventory"])
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with AsyncSession(engine) as db:
            unavailable = await svc._load_compare_rows(db, run.id, "auth")
            assert unavailable.total is None

            await db.execute(text("CREATE TABLE test_runs (id TEXT, primary_suite_name TEXT, trigger_source TEXT)"))
            await db.execute(text(
                "CREATE TABLE test_cases (id TEXT, created_at DATETIME, test_run_id TEXT, test_fingerprint TEXT, "
                "test_name TEXT, suite_name TEXT, status TEXT, duration_ms INTEGER)"
            ))
            await db.execute(text("INSERT INTO test_runs VALUES (:id, 'auth', 'api')"), {"id": run.id.hex})
            await db.execute(text(
                "INSERT INTO test_cases VALUES (:id, '2026-01-01 12:00:00', :rid, :fp, :fp, :suite, :s, 15)"
            ), [{"rid": run.id.hex, "id": uuid.UUID(int=i).hex, "fp": fp, "suite": suite, "s": status}
                for i, fp, suite, status in [(1, "retry", "auth", "FAILED"), (2, "retry", "auth", "PASSED"),
                                              (3, "other", "inventory", "PASSED")]])
            recovered = await svc._load_compare_rows(db, run.id, " AUTH ")
            assert recovered.total == 3
            assert [row.status for row in recovered.scoped] == ["FAILED", "PASSED"]
            assert svc._detail_availability(run, recovered) == "complete"
            empty = await svc._load_compare_rows(db, run.id, "nonexistent")
            assert empty.total == 3 and empty.scoped == []
    finally:
        await engine.dispose()
