"""``GET /runs/{id}/tests`` lists a live run's tests that are not stored yet.

A live run's tests reach ``test_cases`` one batch per drainer commit, and a
closed session's last batches wait for the persist task. The run's counters
already include every test. The listing used to read the live buffer only
when Postgres had no row at all for the run, so with one of two batches
stored it answered ``total: 1`` for a run that reports 2 tests (release
journey TL-SDK-002, playwright, hosted run 47965631983).

Now the buffered tests that have no stored row follow the stored rows, and the
total covers both. These tests drive ``list_run_test_cases`` with a stored
page and a buffer, and check the pages and totals a client would read.

The buffer is read before the stored rows, and the stored count, the "which
buffered tests are stored" lookup and the stored page are one statement. Why,
and what a drainer that lands between the reads did before, is shown on real
PostgreSQL and Redis in
``tests/integration/test_run_tests_listing_during_drain_postgres_redis.py``;
here the stores are doubles, so only the arithmetic and the order of the
calls are checked.
"""
from __future__ import annotations

import json
import uuid
from collections import namedtuple
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import app.services.runs_service as rs
from app.services.ingestion import make_test_fingerprint

RUN_ID = uuid.UUID("22222222-2222-2222-2222-222222222222")
CLASS = "release.Spec"
#: One row of the stored read: the count, the stored fingerprints, one stored test (or None).
_StoredRow = namedtuple("_StoredRow", "total stored case")


def _fingerprint(name: str, class_name: str = CLASS) -> str:
    return make_test_fingerprint(name, class_name)


def _event(name: str, status: str = "PASSED") -> str:
    return json.dumps(
        {"test_name": name, "status": status, "class_name": CLASS, "suite_name": "Release"}
    )


def _redis(entries: list[str]) -> AsyncMock:
    redis = AsyncMock()
    redis.xrange = AsyncMock(return_value=[])
    redis.lrange = AsyncMock(return_value=entries)
    return redis


def _db(rows: list) -> AsyncMock:
    """A session whose one stored read answers ``rows``."""
    result = MagicMock()
    result.all.return_value = rows
    db = AsyncMock()
    db.execute = AsyncMock(return_value=result)
    return db


async def _list(stored_page, stored_total, entries, stored_fingerprints, *, page=1, size=50, **filters):
    """List a run with ``stored_total`` stored rows (this page of them), a
    buffer of ``entries``, and ``stored_fingerprints`` already stored."""
    db = _db([])
    lookup = AsyncMock(return_value=(stored_page, stored_total, set(stored_fingerprints)))
    with patch.object(rs, "_stored_page_total_and_fingerprints", new=lookup), \
         patch("app.db.redis_client.get_redis", return_value=_redis(entries)):
        listing = await rs.list_run_test_cases(db, RUN_ID, page, size, **filters)
    # The stored rows come from that one read and from nothing else.
    db.execute.assert_not_awaited()
    return listing, lookup


@pytest.mark.asyncio
async def test_a_half_projected_run_lists_both_tests():
    """One batch stored, one still buffered: the run reports 2, the list has 2."""
    stored = MagicMock(name="stored releasefail")
    (items, total, pages), _ = await _list(
        [stored], 1,
        [_event("releasefail", "FAILED"), _event("releasepass")],
        [_fingerprint("releasefail")],
    )

    assert total == 2 and pages == 1
    assert items[0] is stored
    assert [row["test_name"] for row in items[1:]] == ["releasepass"]
    assert items[1]["test_run_id"] == RUN_ID and items[1]["status"] == "PASSED"


@pytest.mark.asyncio
async def test_a_buffered_event_of_a_stored_test_is_not_listed_twice():
    """Between the drainer's commit and its trim the same event is in both."""
    stored = MagicMock()
    (items, total, _), _ = await _list([stored], 1, [_event("releasefail", "FAILED")], [_fingerprint("releasefail")])

    assert (items, total) == ([stored], 1)


@pytest.mark.asyncio
async def test_unprojected_tests_follow_the_stored_pages():
    """3 stored and 2 buffered at 2 a page: the stored pages keep their rows,
    the buffered tests fill the rest, and no test is repeated or dropped."""
    buffer = [_event("x-one"), _event("x-two")]
    stored = [MagicMock(name=f"stored-{n}") for n in range(3)]

    (first, total, pages), _ = await _list(stored[:2], 3, buffer, [], page=1, size=2)
    (second, _, _), _ = await _list(stored[2:], 3, buffer, [], page=2, size=2)
    (third, _, _), _ = await _list([], 3, buffer, [], page=3, size=2)

    assert (total, pages) == (5, 3)
    assert first == stored[:2]
    assert second[0] is stored[2] and [row["test_name"] for row in second[1:]] == ["x-one"]
    assert [row["test_name"] for row in third] == ["x-two"]


@pytest.mark.asyncio
async def test_the_stored_count_tests_and_page_are_one_statement():
    """One statement is one snapshot. As two, a test the drainer stored between
    them was on the page and still among the buffered tests to add, or was
    counted by neither."""
    stored = MagicMock(name="stored releasefail")
    db = _db([_StoredRow(1, [_fingerprint("releasefail")], stored)])
    buffer = _redis([_event("releasefail", "FAILED"), _event("releasepass")])
    with patch("app.db.redis_client.get_redis", return_value=buffer):
        items, total, pages = await rs.list_run_test_cases(db, RUN_ID, 1, 50)

    assert db.execute.await_count == 1
    assert items[0] is stored and [row["test_name"] for row in items[1:]] == ["releasepass"]
    assert (total, pages) == (2, 1)


@pytest.mark.asyncio
async def test_the_stored_page_is_ordered_by_a_key_no_two_rows_share():
    """Tests of one status that share a name tie on ``status, test_name``, and
    PostgreSQL returns tied rows in any order, a different one per page. The
    page is cut, and the rows returned, in an order that ends in the row's id.
    (What the ties did to a run's pages is shown on real PostgreSQL in
    ``tests/integration/test_run_tests_listing_during_drain_postgres_redis.py``.)"""
    from sqlalchemy.dialects import postgresql

    db = _db([_StoredRow(0, [], None)])
    with patch("app.db.redis_client.get_redis", return_value=_redis([_event("releasepass")])):
        await rs.list_run_test_cases(db, RUN_ID, 2, 7)

    sql = str(db.execute.await_args.args[0].compile(dialect=postgresql.dialect()))
    cut, returned = (part.split(" LIMIT ")[0].strip() for part in sql.split("ORDER BY ")[1:])
    assert cut == "test_cases.status, test_cases.test_name, test_cases.id"
    assert returned == "stored_page.status, stored_page.test_name, stored_page.id"
    assert rs._TEST_LISTING_ORDER[-1] == "id"


@pytest.mark.asyncio
async def test_an_empty_stored_page_still_carries_the_stored_count():
    """Past the stored rows the page has no row of its own; the count and the
    stored tests still arrive, on a row with no test."""
    db = _db([_StoredRow(2, None, None)])
    with patch("app.db.redis_client.get_redis", return_value=_redis([_event("x-one")])):
        items, total, pages = await rs.list_run_test_cases(db, RUN_ID, 2, 2)

    assert db.execute.await_count == 1
    assert [row["test_name"] for row in items] == ["x-one"]
    assert (total, pages) == (3, 2)


@pytest.mark.asyncio
async def test_the_stored_lookup_is_asked_for_every_buffered_test_whatever_the_filter():
    """A stored FAILED row whose newer PASSED execution is buffered must not
    appear under ``status=PASSED`` as an extra test: whether a test is stored
    is asked by fingerprint alone. (The statement itself runs against real
    PostgreSQL in the integration test named above.)"""
    stored = MagicMock()
    (items, total, _), lookup = await _list(
        [stored], 1, [_event("retried", "PASSED")], [_fingerprint("retried")], status="PASSED",
    )

    assert (items, total) == ([stored], 1)
    assert lookup.await_args.args[2] == RUN_ID
    assert lookup.await_args.args[5] == [_fingerprint("retried")]


@pytest.mark.asyncio
@pytest.mark.parametrize("entries", [[], [_event("releasepass")]], ids=["nothing buffered", "one buffered"])
async def test_the_buffer_is_read_before_any_stored_row(entries):
    """The drainer commits to PostgreSQL first and removes from the buffer
    second. Reading the buffer first means a test missing from it is already
    stored; reading it second let a batch be in neither read."""
    order: list[str] = []

    async def buffer_read(*_args, **_kwargs):
        order.append("buffer")
        return []

    async def legacy_buffer_read(*_args, **_kwargs):
        order.append("buffer")
        return entries

    async def stored_read(*_args, **_kwargs):
        order.append("stored")
        result = MagicMock()
        result.scalars.return_value.all.return_value = []
        result.all.return_value = [_StoredRow(0, None, None)]
        result.scalar.return_value = 0
        return result

    redis = AsyncMock()
    redis.xrange = AsyncMock(side_effect=buffer_read)
    redis.lrange = AsyncMock(side_effect=legacy_buffer_read)
    db = AsyncMock()
    db.execute = AsyncMock(side_effect=stored_read)
    with patch("app.db.redis_client.get_redis", return_value=redis):
        await rs.list_run_test_cases(db, RUN_ID, 1, 50)

    assert "stored" in order and "buffer" in order
    assert order.index("stored") > max(i for i, read in enumerate(order) if read == "buffer"), order


@pytest.mark.asyncio
async def test_a_fully_stored_run_is_the_stored_result_unchanged():
    stored_result = ([MagicMock()], 1, 1)
    with patch.object(rs, "paginate_query", new=AsyncMock(return_value=stored_result)), \
         patch("app.db.redis_client.get_redis", return_value=_redis([])):
        db = _db([])
        out = await rs.list_run_test_cases(db, RUN_ID, 1, 50)

    assert out == stored_result
    db.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_redis_down_is_the_stored_result_not_an_error():
    stored_result = ([MagicMock()], 1, 1)

    def refuse():
        raise RuntimeError("redis down")

    with patch.object(rs, "paginate_query", new=AsyncMock(return_value=stored_result)), \
         patch("app.db.redis_client.get_redis", side_effect=refuse):
        out = await rs.list_run_test_cases(_db([]), RUN_ID, 1, 50)

    assert out == stored_result
