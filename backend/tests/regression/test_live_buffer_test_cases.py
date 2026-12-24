"""Regression: in-progress live-stream runs showed an empty per-test
table on /runs/{id} and /reports/summary while /live showed live counts.

Bug pinned (2026-05-20): during a live-stream run the per-test rows
live in the Redis event buffer (``LIVE_TESTCASES_KEY``) and are only
materialised into ``test_cases`` by the Phase 4.5 drainer (every 30s)
or at close_session. In the window before the first drain tick — or
when Celery delivery is degraded — ``/runs/{id}/tests`` read empty
Postgres even though ``/live`` reads the HINCRBY hash directly and
showed counts. See ``live-run-inprogress-display`` in memory and
commit "improved test coverage and bug fixes" (c8717a3).

Fix: ``runs_service.list_run_test_cases`` reads the run's live buffer
(``_live_buffer_rows``) and lists the buffered tests that have no stored
row. The helper reads the Redis buffer and synthesises ``TestCaseSummary``-
shaped rows so the run-detail page reflects the same real-time data
the /live page does.

CRITICAL DESIGN PIN (see ``project_regression_complete_2026_05_19`` /
the live-run-recovery follow-up): this fallback is an **inline Redis
read**, NOT an inline Celery ``apply_async`` dispatch. An earlier
attempt wired ``persist_live_session.apply_async`` inline into the
list endpoint; ``apply_async`` is a synchronous broker call that
blocks the asyncio event loop and produced a 120000ms axios-timeout
regression. ``test_list_run_test_cases_fallback_is_a_redis_read_not_celery_dispatch``
guards against re-introducing that.

What this file pins:

  * Empty buffer ⇒ ``None`` (caller keeps the empty DB result).
  * Buffer rows ⇒ deterministic uuid5 id, ``TestCaseSummary`` shape.
  * Dedup by fingerprint (md5(test_name:class_name)); latest wins.
  * ``status`` + ``suite`` filters honoured, on the row the drainer will
    store: the newest execution only, a status outside the five known values
    as UNKNOWN, and a test that names no suite under the session's suite
    (2026-12; each is shown on real stores in the integration module named
    below).
  * Non-``test_result`` events (heartbeats/logs) excluded.
  * Pagination slices the deduped set; ``total`` is the deduped count.
  * Redis-down / malformed JSON degrade to ``None``/skip (never 500).
  * With nothing stored, ``list_run_test_cases`` answers the buffer's rows,
    via a Redis read (no Celery dispatch). With stored rows it adds the
    buffered tests that are not stored yet
    (``test_run_tests_listing_includes_unprojected_rows.py``). The buffer is
    read before the stored rows; what goes wrong the other way round is
    shown on real stores in
    ``tests/integration/test_run_tests_listing_during_drain_postgres_redis.py``.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import uuid
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

RUN_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")


def _expected_id(run_id: uuid.UUID, test_name: str, class_name: str) -> uuid.UUID:
    fp = hashlib.md5(f"{test_name}:{class_name}".encode()).hexdigest()
    return uuid.uuid5(uuid.NAMESPACE_URL, f"{run_id}:{fp}")


def _ev(
    test_name: str,
    *,
    status: str = "PASSED",
    class_name: str = "com.example.Tests",
    suite_name: str | None = "API Regression",
    event_type: str | None = None,
    timestamp_ms: int | None = None,
    duration_ms=None,
) -> str:
    d: dict = {
        "test_name": test_name,
        "status": status,
        "class_name": class_name,
        "suite_name": suite_name,
    }
    if event_type is not None:
        d["event_type"] = event_type
    if timestamp_ms is not None:
        d["timestamp_ms"] = timestamp_ms
    if duration_ms is not None:
        d["duration_ms"] = duration_ms
    return json.dumps(d)


def _redis_returning(entries, *, session_suite=None):
    """A buffer of ``entries`` for a session opened with ``session_suite``."""
    redis = AsyncMock()
    redis.lrange = AsyncMock(return_value=entries)
    redis.hget = AsyncMock(return_value=session_suite)
    return redis


def _db_with_nothing_stored():
    """A session whose page of stored rows is empty."""
    page = MagicMock()
    page.scalars.return_value.all.return_value = []
    db = AsyncMock()
    db.execute = AsyncMock(return_value=page)
    return db


async def _buffer_rows(redis=None, *, get_redis=None, status=None, suite=None):
    import app.services.runs_service as rs

    patched = (
        patch("app.db.redis_client.get_redis", side_effect=get_redis)
        if get_redis is not None
        else patch("app.db.redis_client.get_redis", return_value=redis)
    )
    with patched:
        return await rs._live_buffer_rows(RUN_ID, status, suite)


async def _call(entries, *, page=1, size=50, status=None, suite=None):
    """What the listing answers for a run with these buffered events and no stored row."""
    import app.services.runs_service as rs

    with patch("app.db.redis_client.get_redis", return_value=_redis_returning(entries)), \
         patch.object(rs, "_stored_page_total_and_fingerprints", new=AsyncMock(return_value=([], 0, set()))):
        return await rs.list_run_test_cases(
            _db_with_nothing_stored(), RUN_ID, page, size, status=status, suite=suite,
        )


# ── empty / degraded paths ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_empty_buffer_returns_none():
    """No buffered events ⇒ ``None`` so the caller keeps the (empty) DB
    result rather than fabricating an empty live response."""
    assert await _buffer_rows(_redis_returning([])) is None


@pytest.mark.asyncio
async def test_redis_unavailable_returns_none_not_500():
    """``get_redis()`` raising must degrade to ``None``, never bubble a
    500 to the run-detail page."""
    def _boom():
        raise RuntimeError("redis down")

    assert await _buffer_rows(get_redis=_boom) is None


@pytest.mark.asyncio
async def test_lrange_error_returns_none():
    """A Redis read error (not just an empty list) also degrades to
    ``None`` instead of 500ing."""
    redis = AsyncMock()
    redis.lrange = AsyncMock(side_effect=ConnectionError("boom"))
    assert await _buffer_rows(redis) is None


@pytest.mark.asyncio
async def test_malformed_json_entries_are_skipped():
    """A corrupt buffer entry must not poison the whole response — the
    good rows still surface."""
    result = await _call(["{not valid json", _ev("test_ok", status="FAILED")])
    assert result is not None
    items, total, _pages = result
    assert total == 1
    assert items[0]["test_name"] == "test_ok"


# ── happy path: shape + determinism ────────────────────────────────────────


@pytest.mark.asyncio
async def test_synthesises_rows_with_testcasesummary_shape():
    items, total, pages = await _call([
        _ev("test_a", status="PASSED", duration_ms=120, timestamp_ms=1_716_163_200_000),
        _ev("test_b", status="FAILED"),
    ])
    assert total == 2
    assert pages == 1
    row = next(r for r in items if r["test_name"] == "test_a")
    # Shape mirrors schemas.TestCaseSummary so the response model
    # serialises the live rows identically to DB-backed rows.
    for key in (
        "id", "test_run_id", "test_name", "suite_name", "class_name",
        "status", "duration_ms", "created_at",
    ):
        assert key in row
    assert row["test_run_id"] == RUN_ID
    assert row["status"] == "PASSED"
    assert row["duration_ms"] == 120
    assert isinstance(row["created_at"], datetime)
    assert row["created_at"].tzinfo is not None


@pytest.mark.asyncio
async def test_id_is_deterministic_uuid5_for_stable_react_keys():
    """The id must be uuid5(run_id, fingerprint) so React keys stay
    stable across the page's polling and rows don't flicker as new
    events arrive."""
    items, _total, _pages = await _call([_ev("test_a", class_name="C")])
    assert items[0]["id"] == _expected_id(RUN_ID, "test_a", "C")


@pytest.mark.asyncio
async def test_status_defaults_to_unknown_when_absent():
    result = await _call([json.dumps({"test_name": "t", "class_name": "C"})])
    items, total, _ = result
    assert total == 1
    assert items[0]["status"] == "UNKNOWN"


# ── dedup ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_dedup_by_fingerprint_latest_execution_wins():
    """The append-only buffer holds one entry per execution; the per-test
    table is keyed by logical test. Same test_name+class_name collapses
    to one row, and the later (most recent) execution's status wins."""
    items, total, _ = await _call([
        _ev("test_flaky", status="PASSED", class_name="C"),
        _ev("test_flaky", status="FAILED", class_name="C"),
    ])
    assert total == 1
    assert items[0]["status"] == "FAILED"
    assert items[0]["id"] == _expected_id(RUN_ID, "test_flaky", "C")


# ── filters ────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_status_filter_is_honoured():
    result = await _call(
        [
            _ev("p1", status="PASSED"),
            _ev("f1", status="FAILED"),
            _ev("f2", status="FAILED"),
        ],
        status="failed",  # case-insensitive — helper upper()s it
    )
    items, total, _ = result
    assert total == 2
    assert {r["test_name"] for r in items} == {"f1", "f2"}
    assert all(r["status"] == "FAILED" for r in items)


@pytest.mark.asyncio
async def test_suite_filter_is_honoured():
    result = await _call(
        [
            _ev("a", suite_name="Auth"),
            _ev("b", suite_name="Orders"),
        ],
        suite="auth",  # case-insensitive
    )
    items, total, _ = result
    assert total == 1
    assert items[0]["test_name"] == "a"


def _listed(rows) -> list[tuple[str, str, str | None]]:
    """(test name, status, suite) of each buffered row, in the order listed."""
    return [(row["test_name"], row["status"], row["suite_name"]) for row in rows or []]


@pytest.mark.asyncio
async def test_a_test_that_names_no_suite_is_listed_under_the_sessions_suite():
    """An SDK sends the suite once, when it opens the session. The drainer
    stores a test that names none under the session's suite, so that is the
    suite the listing shows and filters on while the test is buffered. Matched
    on the event's own suite, the run listed nothing under its own suite."""
    entries = [
        _ev("pays by card", suite_name=None),
        _ev("pays by voucher", suite_name="  "),
        _ev("refunds", suite_name="Refunds"),
    ]

    def buffer():
        return _redis_returning(entries, session_suite=" Checkout ")

    assert _listed(await _buffer_rows(buffer(), suite="checkout")) == [
        ("pays by card", "PASSED", "Checkout"),
        ("pays by voucher", "PASSED", "Checkout"),
    ]
    assert _listed(await _buffer_rows(buffer(), suite="refunds")) == [("refunds", "PASSED", "Refunds")]
    assert _listed(await _buffer_rows(buffer())) == [
        ("pays by card", "PASSED", "Checkout"),
        ("pays by voucher", "PASSED", "Checkout"),
        ("refunds", "PASSED", "Refunds"),
    ]
    # The suite is read from the run's live state, the drainer's own fallback.
    redis = buffer()
    await _buffer_rows(redis)
    redis.hget.assert_awaited_once_with(f"testlookup:live:state:{RUN_ID}", "suite_name")


@pytest.mark.asyncio
@pytest.mark.parametrize("state", [None, "", b"Checkout", ConnectionError("state unreadable")],
                         ids=["no suite", "blank suite", "bytes", "read fails"])
async def test_a_session_suite_that_cannot_be_read_costs_no_buffered_test(state):
    """The session's suite is a fallback for one column. A session opened
    without one, or a live state that cannot be read, leaves a test that names
    no suite with none, and every buffered test still listed."""
    redis = _redis_returning([_ev("a", suite_name=None), _ev("b", suite_name="Orders")])
    redis.hget = AsyncMock(side_effect=state) if isinstance(state, Exception) else AsyncMock(return_value=state)

    expected = "Checkout" if state == b"Checkout" else None
    assert _listed(await _buffer_rows(redis)) == [("a", "PASSED", expected), ("b", "PASSED", "Orders")]


@pytest.mark.asyncio
async def test_status_filter_sees_only_the_newest_execution_of_a_test():
    """A test fails, is retried and passes, both still buffered. The drainer
    leaves the newest execution stored, so it is a PASSED test. Filtered
    before the older execution was dropped, it was listed under FAILED too."""
    entries = [
        _ev("retried", status="FAILED", class_name="C"),
        _ev("steady", status="FAILED", class_name="C"),
        _ev("retried", status="PASSED", class_name="C"),
    ]

    assert _listed(await _buffer_rows(_redis_returning(entries), status="FAILED")) == [
        ("steady", "FAILED", "API Regression"),
    ]
    assert _listed(await _buffer_rows(_redis_returning(entries), status="PASSED")) == [
        ("retried", "PASSED", "API Regression"),
    ]
    assert await _buffer_rows(_redis_returning(entries[::2]), status="FAILED") is None


@pytest.mark.asyncio
async def test_suite_filter_sees_only_the_newest_execution_of_a_test():
    """The same rule for ``suite``: a rerun reported under another suite moves
    the test there, as the drainer's upsert does."""
    entries = [
        _ev("moved", suite_name="Auth", class_name="C"),
        _ev("moved", suite_name="Orders", class_name="C"),
    ]

    assert await _buffer_rows(_redis_returning(entries), suite="auth") is None
    assert _listed(await _buffer_rows(_redis_returning(entries), suite="orders")) == [("moved", "PASSED", "Orders")]


@pytest.mark.asyncio
async def test_a_status_outside_the_vocabulary_is_listed_as_unknown():
    """The client's status is a free string. Kept as sent, a value that is not
    one of the five failed the route's response model: a 500 for an unfiltered
    listing of the run. The drainer stores such a value as UNKNOWN."""
    from app.models.schemas import TestCaseSummary

    entries = [
        _ev("errored", status="ERROR"),
        _ev("padded", status=" passed "),
        _ev("lower", status="failed"),
    ]

    rows = await _buffer_rows(_redis_returning(entries))
    assert _listed(rows) == [
        ("lower", "FAILED", "API Regression"),
        ("errored", "UNKNOWN", "API Regression"),
        ("padded", "UNKNOWN", "API Regression"),
    ]
    # Every row fits the response model, which is what answers 200.
    assert [TestCaseSummary.model_validate(row).status.value for row in rows] == ["FAILED", "UNKNOWN", "UNKNOWN"]
    assert [name for name, _, _ in _listed(await _buffer_rows(_redis_returning(entries), status="UNKNOWN"))] == [
        "errored", "padded",
    ]
    assert await _buffer_rows(_redis_returning(entries), status="ERROR") is None


@pytest.mark.asyncio
@pytest.mark.parametrize("session_suite", [None, "Checkout"], ids=["no session suite", "session suite"])
async def test_a_buffered_row_shows_the_status_and_suite_the_drainer_stores(session_suite):
    """The listing and the drainer read one event two ways. Whatever the
    client sent, the buffered row's status and suite are the stored row's."""
    from app.services import live_session_drainer

    events = [
        {"test_name": f"t{number}", "class_name": "C", "status": status, "suite_name": suite}
        for number, (status, suite) in enumerate(
            (status, suite)
            for status in ("PASSED", "failed", "Broken", "SKIPPED", "UNKNOWN", None, "", "ERROR", " passed ", "passed\n")
            for suite in (None, "", "   ", "Auth", "  Auth  ", "x" * 600)
        )
    ]

    rows = await _buffer_rows(_redis_returning([json.dumps(event) for event in events], session_suite=session_suite))

    listed = {row["test_name"]: (row["status"], row["suite_name"]) for row in rows}
    stored = {}
    for event in events:
        row = live_session_drainer._event_to_row(event, run_uuid=RUN_ID, default_suite=session_suite)
        stored[row["test_name"]] = (row["status"], row["suite_name"])
    assert len(stored) == len(events) == 60
    assert listed == stored


@pytest.mark.asyncio
async def test_non_test_result_events_excluded():
    """Heartbeats / logs / metrics carry an explicit ``event_type`` that
    isn't ``test_result`` and must never land in the per-test table.
    Events with no ``event_type`` (the SDK's per-test default) ARE
    included."""
    result = await _call([
        _ev("heartbeat", event_type="heartbeat"),
        _ev("log_line", event_type="log"),
        _ev("real_test", event_type="test_result"),
        _ev("legacy_no_type"),  # no event_type ⇒ treated as a test row
    ])
    items, total, _ = result
    assert total == 2
    assert {r["test_name"] for r in items} == {"real_test", "legacy_no_type"}


# ── pagination ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_pagination_slices_deduped_set():
    entries = [_ev(f"t{i}", status="PASSED", class_name=f"C{i}") for i in range(5)]
    page1 = await _call(entries, page=1, size=2)
    items1, total1, pages1 = page1
    assert total1 == 5
    assert pages1 == 3          # ceil(5/2)
    assert len(items1) == 2

    items3, total3, _ = await _call(entries, page=3, size=2)
    assert total3 == 5
    assert len(items3) == 1     # last page has the remainder


# ── list_run_test_cases wiring ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_list_run_test_cases_keeps_stored_rows_when_nothing_is_buffered():
    """When Postgres returns rows and the buffer holds nothing more, the
    stored result is returned as it is. (Until 2026-12 the buffer was not read
    at all once a row was stored, which hid a half-projected run's remaining
    tests: ``test_run_tests_listing_includes_unprojected_rows.py``.)"""
    import app.services.runs_service as rs

    db_rows = ([{"test_name": "real"}], 1, 1)
    db = AsyncMock()
    with patch.object(rs, "paginate_query", new=AsyncMock(return_value=db_rows)), \
         patch.object(rs, "_live_buffer_rows", new=AsyncMock(return_value=None)) as buf:
        out = await rs.list_run_test_cases(db, RUN_ID, 1, 50)

    assert out == db_rows
    buf.assert_awaited_once_with(RUN_ID, None, None)
    # With nothing buffered the stored result is not rebuilt from other reads.
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_list_run_test_cases_falls_back_to_buffer_when_db_empty():
    import app.services.runs_service as rs

    live = [
        {"test_name": f"synthesised-{n}", "class_name": "Auth", "status": "FAILED"} for n in range(7)
    ]
    with patch.object(rs, "_stored_page_total_and_fingerprints", new=AsyncMock(return_value=([], 0, set()))), \
         patch.object(rs, "_live_buffer_rows", new=AsyncMock(return_value=live)) as buf:
        out = await rs.list_run_test_cases(
            _db_with_nothing_stored(), RUN_ID, 1, 50, status="FAILED", suite="Auth",
        )

    assert out == (live, 7, 1)
    # Filters propagate into the buffer read so /runs?status=&suite= match.
    buf.assert_awaited_once_with(RUN_ID, "FAILED", "Auth")


@pytest.mark.asyncio
async def test_list_run_test_cases_returns_empty_db_result_when_buffer_also_empty():
    """DB empty AND buffer empty ⇒ the empty DB tuple is returned (not a
    fabricated live result)."""
    import app.services.runs_service as rs

    empty = ([], 0, 0)
    with patch.object(rs, "paginate_query", new=AsyncMock(return_value=empty)), \
         patch.object(rs, "_live_buffer_rows", new=AsyncMock(return_value=None)):
        out = await rs.list_run_test_cases(AsyncMock(), RUN_ID, 1, 50)

    assert out == empty


def test_list_run_test_cases_fallback_is_a_redis_read_not_celery_dispatch():
    """The fallback must stay an inline Redis read. Wiring
    ``persist_live_session.apply_async`` / ``.delay`` inline blocks the
    asyncio event loop (synchronous broker call) and caused a
    120000ms axios timeout. Pin that the list path never dispatches
    Celery and routes through the buffer helper instead."""
    import app.services.runs_service as rs

    list_src = inspect.getsource(rs.list_run_test_cases)
    buf_src = inspect.getsource(rs._live_buffer_rows)
    combined = list_src + buf_src

    assert "apply_async" not in combined, (
        "list_run_test_cases / _live_buffer_rows must not dispatch "
        "Celery inline — apply_async is a blocking broker call on the "
        "asyncio event loop (120s timeout regression)."
    )
    assert ".delay(" not in combined
    assert "_live_buffer_rows" in list_src, (
        "list_run_test_cases must read a run's buffered tests through the "
        "inline Redis-read helper."
    )
