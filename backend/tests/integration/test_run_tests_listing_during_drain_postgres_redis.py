"""A live run's test listing shows every test while the drainer stores them.

Real PostgreSQL and Redis: the fault is the order of reads against two
stores, which a suite that mocks ``db.execute`` and the Redis client cannot
see.

The drainer stores a live batch in two steps. It commits the batch's rows to
PostgreSQL, then removes the batch from the run's Redis buffer. ``GET
/runs/{id}/tests`` builds its answer from both stores. It used to read
PostgreSQL first and the buffer second, so a batch that was committed and
removed between those reads was in neither answer: a run whose counters
showed 2 tests listed 1, or none. Release journey TL-SDK-002 reads the listing
once, straight after the counters are complete, while the persist task is
storing the batches one after another.

The tests store one-test batches with the product's own ingest write and run
the product's own drainer. They stop the drainer at its two steps for each
batch, and place those steps before every store read the listing makes, in
every order the drainer can take them. Each listing must show every test once,
with a ``total`` and a page count that agree with what it lists.

The stored count, the stored tests and the stored page are one statement for
the same reason. As separate statements, a batch committed between two of them
gave a page more items than its total allowed, or a total that counted a row
the page no longer had.

The last tests are about what a buffered test is listed AS. A test waiting in
the buffer is listed with the suite and the status the drainer will store for
it, and only its newest execution counts, so a filter answers the same tests
before the drainer stores them as after. And a run's pages are ordered by a
key that no two tests share, so paging shows every test once.
"""
from __future__ import annotations

import asyncio
import inspect
import os
import uuid
from contextlib import asynccontextmanager
from itertools import combinations_with_replacement
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

#: The two tests the reporter journey delivers, one batch each: (test name, status).
DELIVERED = (("releasepass", "PASSED"), ("releasefail", "FAILED"))
STEP_TIMEOUT_SECONDS = 30


def _steps(batches, settled: int) -> tuple[str, ...]:
    """What the drainer does to the batches it has not stored yet, in the only order it can."""
    return tuple(
        f"batch {number} {step}"
        for number in range(settled + 1, len(batches) + 1)
        for step in ("committed", "removed from the buffer")
    )


def _dsn() -> str:
    value = os.environ.get("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


def _redis_url() -> str:
    value = os.environ.get("REDIS_URL", "").strip()
    if not value:
        pytest.skip("REDIS_URL is not configured")
    return value


class _Reads:
    """The listing's store reads, in order. The drainer steps that are due run just before each."""

    def __init__(self, due: tuple[int, ...], steps) -> None:
        self.due = due
        self._steps = list(steps)
        self.labels: list[str] = []
        self.steps_run = 0
        self.steps_run_between_reads = 0
        #: True only while the listing itself is reading; the drainer's own reads are not counted.
        self.listing = False

    async def before(self, label: str) -> None:
        if not self.listing:
            return
        self.labels.append(label)
        number = len(self.labels)
        self.listing = False
        try:
            while self.steps_run < len(self._steps) and self.due[self.steps_run] <= number:
                await self._steps[self.steps_run]()
                self.steps_run += 1
                if number > 1:
                    self.steps_run_between_reads += 1
        finally:
            self.listing = True

    async def run_remaining(self) -> None:
        while self.steps_run < len(self._steps):
            await self._steps[self.steps_run]()
            self.steps_run += 1


class _CountedSession:
    """A session whose statements, when the listing makes them, are counted reads."""

    _STATEMENTS = frozenset({"execute", "scalar", "scalars", "stream", "stream_scalars", "get"})

    def __init__(self, delegate, reads: _Reads) -> None:
        self._delegate = delegate
        self._reads = reads

    def __getattr__(self, name: str):
        attribute = getattr(self._delegate, name)
        if name not in self._STATEMENTS:
            return attribute

        async def counted(*args, **kwargs):
            await self._reads.before(f"postgres {name}")
            return await attribute(*args, **kwargs)

        return counted


class _CountedRedis:
    """A Redis client whose commands, when the listing makes them, are counted reads."""

    def __init__(self, delegate, current_reads) -> None:
        self._delegate = delegate
        self._current_reads = current_reads

    def __getattr__(self, name: str):
        attribute = getattr(self._delegate, name)
        if not callable(attribute):
            return attribute

        def call(*args, **kwargs):
            reads = self._current_reads()
            result = attribute(*args, **kwargs)
            if reads is None or not reads.listing or not inspect.isawaitable(result):
                return result

            async def counted():
                try:
                    await reads.before(f"redis {name}")
                except BaseException:
                    close = getattr(result, "close", None)
                    if close is not None:
                        close()
                    raise
                return await result

            return counted()

        return call


class _HeldCleanup:
    """The drainer's Redis client, held between its PostgreSQL commit and its buffer cleanup."""

    def __init__(self, delegate) -> None:
        self._delegate = delegate
        self.committed = asyncio.Event()
        self.resume = asyncio.Event()

    def __getattr__(self, name: str):
        return getattr(self._delegate, name)

    async def eval(self, script, *args):
        if "XACK" in script:
            # The acknowledge-and-delete script runs after the commit and is
            # what removes the batch from the buffer.
            self.committed.set()
            await self.resume.wait()
        return await self._delegate.eval(script, *args)


class _Drain:
    """The product's drainer for one run, one batch at a time, in its two steps."""

    def __init__(self, stores, run_id: uuid.UUID) -> None:
        self._stores = stores
        self._run_id = run_id
        self._held: _HeldCleanup | None = None
        self._task: asyncio.Task | None = None

    async def commit(self) -> None:
        from app.services import live_session_drainer

        held = _HeldCleanup(self._stores.client)
        self._stores.drainer_redis["client"] = held
        task = asyncio.create_task(
            live_session_drainer.drain_run_buffer(
                str(self._run_id), str(self._stores.project_id), build_number="listing-during-drain"
            )
        )
        reached = asyncio.create_task(held.committed.wait())
        try:
            await asyncio.wait(
                {task, reached}, return_when=asyncio.FIRST_COMPLETED, timeout=STEP_TIMEOUT_SECONDS
            )
        finally:
            reached.cancel()
        self._held, self._task = held, task
        if not held.committed.is_set():
            if task.done():
                raise AssertionError(f"the drainer ended before its cleanup: {task.result()!r}")
            raise AssertionError("the drainer did not reach its cleanup in time")

    async def cleanup(self) -> None:
        assert self._held is not None and self._task is not None
        self._held.resume.set()
        outcome = await asyncio.wait_for(self._task, STEP_TIMEOUT_SECONDS)
        self._held = self._task = None
        assert outcome["drained"] == 1, outcome

    async def abandon(self) -> None:
        """Let a held drainer go, so a failed schedule leaves no task behind."""
        if self._task is None:
            return
        assert self._held is not None
        self._held.resume.set()
        await asyncio.gather(self._task, return_exceptions=True)
        self._held = self._task = None


@asynccontextmanager
async def _stores(monkeypatch):
    """One project on the real stores, with the listing's and the drainer's clients pointed at them."""
    dsn, redis_url = _dsn(), _redis_url()
    redis_asyncio = pytest.importorskip("redis.asyncio")
    from app.db import postgres, redis_client
    from app.models.postgres import Project, TestRun
    from app.services import high_volume_detector, live_session_drainer, stream_service
    from app.services.cache_service import analytics_epoch_key
    from app.streams import live_run_state

    await postgres.dispose_engine_for_loop()
    client = redis_asyncio.Redis.from_url(redis_url, decode_responses=True)
    engine = create_async_engine(dsn, pool_size=3, max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    stores = SimpleNamespace(
        client=client,
        sessions=sessions,
        project_id=uuid.uuid4(),
        run_ids=[],
        reads=None,
        drainer_redis={"client": client},
    )

    async def _record_test_events(_project_id: str, _count: int) -> None:
        return None

    try:
        monkeypatch.setattr(postgres, "get_session_factory", lambda: sessions)
        monkeypatch.setattr(live_session_drainer, "AsyncSessionLocal", sessions)
        monkeypatch.setattr(live_session_drainer, "get_redis", lambda: stores.drainer_redis["client"])
        monkeypatch.setattr(high_volume_detector, "record_test_events", _record_test_events)
        monkeypatch.setattr(stream_service, "get_redis", lambda: client)
        monkeypatch.setattr(live_run_state, "get_redis", lambda: client)
        # The listing takes its client from here; the drainer's cache write does too,
        # and is not counted because it runs while ``reads.listing`` is False.
        counted = _CountedRedis(client, lambda: stores.reads)
        monkeypatch.setattr(redis_client, "get_redis", lambda: counted)
        async with sessions() as db:
            db.add(Project(
                id=stores.project_id,
                name=f"listing during drain {stores.project_id.hex}",
                slug=f"listing-during-drain-{stores.project_id.hex}",
                is_active=True,
            ))
            await db.commit()
        yield stores
    finally:
        try:
            try:
                mine = {str(run_id) for run_id in stores.run_ids}
                doomed = [analytics_epoch_key(stores.project_id)]
                async for key in client.scan_iter(match="testlookup:live:*", count=1000):
                    if any(run_id in key for run_id in mine):
                        doomed.append(key)
                for start in range(0, len(doomed), 500):
                    await client.delete(*doomed[start:start + 500])
            finally:
                async with sessions() as db:
                    await db.execute(delete(TestRun).where(TestRun.project_id == stores.project_id))
                    await db.execute(delete(Project).where(Project.id == stores.project_id))
                    await db.commit()
        finally:
            try:
                await client.aclose()
            finally:
                await engine.dispose()
                await postgres.dispose_engine_for_loop()


async def _deliver(stores, run_id: uuid.UUID, batches, *, session_suite: str | None = None) -> None:
    """Open a live run and deliver its batches, with the product's ingest write.

    A batch is a (test name, status) pair: one test of class ``release.Spec``
    that names its suite, ``Release``. Or it is a list of ``test_result``
    fields, delivered as they are. ``session_suite`` is the suite the session
    was opened with, which an SDK sends once and not on every event.
    """
    from app.services import stream_service
    from app.streams import LIVE_STATE_KEY

    stores.run_ids.append(run_id)
    state = {
        "run_id": str(run_id), "project_id": str(stores.project_id),
        "build_number": "listing-during-drain", "passed": 0, "failed": 0,
        "skipped": 0, "broken": 0, "unknown": 0, "total": 0,
    }
    if session_suite:
        state["suite_name"] = session_suite
    await stores.client.hset(LIVE_STATE_KEY.format(run_id=run_id), mapping=state)
    for number, batch in enumerate(batches, start=1):
        if isinstance(batch, tuple):
            name, status = batch
            events = [{
                "event_type": "test_result", "test_name": name, "status": status,
                "class_name": "release.Spec", "suite_name": "Release",
            }]
        else:
            events = [{"event_type": "test_result", **fields} for fields in batch]
        accepted = await stream_service._persist_event_batch(
            str(run_id), str(run_id), events, batch_id=f"batch-{number}",
        )
        assert accepted == len(events)


async def _list_under(stores, due: tuple[int, ...], batches, settled: int, page: int, size: int, status):
    """One fresh run, listed once while the drainer takes its steps where ``due`` puts them.

    The first ``settled`` batches are stored and removed before the listing starts.
    """
    from app.services import runs_service

    run_id = uuid.uuid4()
    await _deliver(stores, run_id, batches)
    drain = _Drain(stores, run_id)
    try:
        for _ in range(settled):
            await drain.commit()
            await drain.cleanup()
        reads = _Reads(due, [drain.commit, drain.cleanup] * (len(batches) - settled))
        stores.reads = reads
        async with stores.sessions() as db:
            reads.listing = True
            try:
                listing = await runs_service.list_run_test_cases(
                    _CountedSession(db, reads), run_id, page, size, status
                )
            finally:
                reads.listing = False
        await reads.run_remaining()
    finally:
        stores.reads = None
        await drain.abandon()
    return reads, listing


def _shown(items) -> list[tuple[str, str]]:
    def field(item, name):
        value = item[name] if isinstance(item, dict) else getattr(item, name)
        return str(getattr(value, "value", value))

    return sorted((field(item, "test_name"), field(item, "status").upper()) for item in items)


def _schedule_in_words(steps: tuple[str, ...], due: tuple[int, ...], labels: list[str]) -> str:
    parts = []
    for step, number in zip(steps, due):
        if number > len(labels):
            parts.append(f"{step} after the listing")
        elif number == 1:
            parts.append(f"{step} before the listing")
        else:
            parts.append(f"{step} between read {number - 1} ({labels[number - 2]}) and read {number} ({labels[number - 1]})")
    return "; ".join(parts)


async def _every_schedule(stores, batches, *, settled=0, page=1, size=50, status=None, problem):
    """List one fresh run per schedule of the drainer's steps; return (wrong answers, schedules tried).

    ``problem(items, total, pages)`` returns what is wrong with one answer, or None.
    """
    from app.models.postgres import TestCase, TestRun

    steps = _steps(batches, settled)
    wrong: list[str] = []
    tried: set[tuple[int, ...]] = set()
    steps_between_reads = 0
    runs_before = len(stores.run_ids)
    # ``due[i]`` is the number of the listing's read that step ``i`` runs
    # just before; a number past the last read means after the listing.
    # The number of reads is learnt from the listing itself, so the
    # schedules grow until every gap between two reads has been used.
    most_reads = 1
    while True:
        seen = 0
        for due in combinations_with_replacement(range(1, most_reads + 2), len(steps)):
            if due in tried:
                continue
            tried.add(due)
            reads, (items, total, pages) = await _list_under(stores, due, batches, settled, page, size, status)
            assert reads.steps_run == len(steps)
            # Both stores were read through the counted clients. Without this
            # a listing that found another way to its stores would pass unseen.
            assert any(label.startswith("postgres") for label in reads.labels), reads.labels
            assert any(label.startswith("redis") for label in reads.labels), reads.labels
            seen = max(seen, len(reads.labels))
            steps_between_reads += reads.steps_run_between_reads
            found = problem(items, total, pages)
            if found:
                wrong.append(
                    f"{_schedule_in_words(steps, due, reads.labels)}: {found} "
                    f"(total {total}, pages {pages}, listed {_shown(items)})"
                )
        if seen <= most_reads:
            break
        most_reads = seen

    # The drainer really took steps between the listing's reads, and stored every test.
    assert steps_between_reads > 0
    runs = stores.run_ids[runs_before:]
    async with stores.sessions() as db:
        stored = await db.scalar(
            select(func.count()).select_from(TestCase).join(TestRun, TestRun.id == TestCase.test_run_id)
            .where(TestRun.id.in_(runs))
        )
    assert stored == len({name for name, _status in batches}) * len(runs)
    return wrong, tried


@pytest.mark.parametrize(
    "status, expected",
    [
        (None, sorted(DELIVERED)),
        ("FAILED", [("releasefail", "FAILED")]),
    ],
    ids=["every test", "failed only"],
)
async def test_the_listing_shows_every_test_wherever_the_drainer_is(monkeypatch, status, expected):
    def problem(items, total, pages):
        if total != len(expected) or pages != 1 or _shown(items) != expected:
            return "the wrong tests"
        return None

    async with _stores(monkeypatch) as stores:
        wrong, tried = await _every_schedule(stores, DELIVERED, status=status, problem=problem)

    assert not wrong, (
        f"{len(wrong)} of {len(tried)} schedules listed the wrong tests "
        f"(expected total {len(expected)}, {expected}):\n" + "\n".join(wrong)
    )


async def test_a_page_past_the_stored_rows_holds_what_its_total_allows(monkeypatch):
    """Two tests are stored and a third, which sorts before both, is on its way: page 2 of size 2.

    The run has 3 tests, so page 2 holds exactly one. Read as two statements,
    a commit between the count and the page put the displaced stored row on
    the page and added the arriving test to it as well: two items, total 3.
    """
    batches = (("bravo", "PASSED"), ("charlie", "PASSED"), ("alpha", "PASSED"))

    def problem(items, total, pages):
        if total != 3 or pages != 2:
            return "the wrong total"
        if _shown(items) not in ([("alpha", "PASSED")], [("charlie", "PASSED")]):
            return "page 2 does not hold one test"
        return None

    async with _stores(monkeypatch) as stores:
        wrong, tried = await _every_schedule(stores, batches, settled=2, page=2, size=2, problem=problem)

    assert not wrong, f"{len(wrong)} of {len(tried)} schedules:\n" + "\n".join(wrong)


async def test_a_rerun_stored_during_the_listing_leaves_total_and_items_in_step(monkeypatch):
    """A test is stored FAILED; its PASSED rerun and another FAILED test are on their way: ``status=FAILED``.

    Storing the rerun takes the first test out of the FAILED rows. Read as two
    statements, a commit between the count and the page left a total of 2
    over a page of 1.
    """
    batches = (("retried", "FAILED"), ("retried", "PASSED"), ("other", "FAILED"))

    def problem(items, total, pages):
        shown = _shown(items)
        if total != len(shown) or pages != 1:
            return "total and items disagree"
        if shown not in ([("other", "FAILED")], [("other", "FAILED"), ("retried", "FAILED")]):
            return "the wrong tests"
        return None

    async with _stores(monkeypatch) as stores:
        wrong, tried = await _every_schedule(stores, batches, settled=1, status="FAILED", problem=problem)

    assert not wrong, f"{len(wrong)} of {len(tried)} schedules:\n" + "\n".join(wrong)


async def test_a_buffered_rerun_of_a_stored_test_is_listed_as_its_stored_row(monkeypatch):
    """A test is stored FAILED and its newer PASSED execution is still buffered.

    The stored row is the one listed until the drainer updates it, so the test
    is not an extra row under ``status=PASSED``: whether a buffered test is
    stored is asked by fingerprint alone, without the listing's filters.
    """
    from app.services import runs_service

    async with _stores(monkeypatch) as stores:
        run_id = uuid.uuid4()
        await _deliver(stores, run_id, [("retried", "FAILED"), ("retried", "PASSED")])
        drain = _Drain(stores, run_id)

        async def listed(status):
            async with stores.sessions() as db:
                items, total, _pages = await runs_service.list_run_test_cases(db, run_id, 1, 50, status)
            return _shown(items), total

        try:
            await drain.commit()
            await drain.cleanup()
            assert await stores.client.xlen(f"testlookup:live:evidence:{run_id}") == 1
            assert await listed("PASSED") == ([], 0)
            assert await listed("FAILED") == ([("retried", "FAILED")], 1)
            assert await listed(None) == ([("retried", "FAILED")], 1)

            await drain.commit()
            await drain.cleanup()
            assert await listed("PASSED") == ([("retried", "PASSED")], 1)
            assert await listed("FAILED") == ([], 0)
        finally:
            await drain.abandon()


# ── What a buffered test is listed as ──────────────────────────────────────


async def _store_everything(stores, run_id: uuid.UUID) -> int:
    """Run the product's drainer until the run's buffer is empty; return how many events it stored."""
    from app.services import live_session_drainer

    stores.drainer_redis["client"] = stores.client
    stored = 0
    for _ in range(100):
        outcome = await live_session_drainer.drain_run_buffer(
            str(run_id), str(stores.project_id), build_number="listing-during-drain"
        )
        if not outcome["drained"]:
            assert await stores.client.xlen(f"testlookup:live:evidence:{run_id}") == 0
            return stored
        stored += outcome["drained"]
    raise AssertionError("the drainer did not empty the buffer")


async def _answer(stores, run_id: uuid.UUID, *, page=1, size=50, status=None, suite=None):
    """What ``GET /runs/{id}/tests`` answers: the listing, through the route's own response model.

    FastAPI validates what the route returns against that model, and answers
    500 when it does not fit. So a listing this helper cannot validate is a
    500 for the caller.
    """
    from app.routers import runs as runs_router
    from app.services import runs_service

    route = next(
        route for route in runs_router.router.routes
        if getattr(route, "path", "").endswith("/{run_id}/tests") and "GET" in getattr(route, "methods", ())
    )
    async with stores.sessions() as db:
        items, total, pages = await runs_service.list_run_test_cases(db, run_id, page, size, status, suite)
        return route.response_model.model_validate(
            {"items": items, "total": total, "page": page, "size": size, "pages": pages},
            from_attributes=True,
        )


def _rows(answer) -> tuple[list[tuple[str, str, str | None]], int]:
    """(test name, status, suite) of each listed test, sorted, and the total."""
    return sorted((item.test_name, item.status.value, item.suite_name) for item in answer.items), answer.total


async def _before_and_after_storing(stores, run_id: uuid.UUID, questions) -> tuple[dict, dict]:
    """Each question's answer while every test is buffered, and again once the drainer has stored them."""
    assert await stores.client.xlen(f"testlookup:live:evidence:{run_id}") > 0
    buffered = {name: _rows(await _answer(stores, run_id, **filters)) for name, filters in questions.items()}
    assert await _store_everything(stores, run_id) > 0
    stored = {name: _rows(await _answer(stores, run_id, **filters)) for name, filters in questions.items()}
    return buffered, stored


async def test_a_buffered_test_without_a_suite_is_listed_under_its_sessions_suite(monkeypatch):
    """An SDK names the suite once, when it opens the session, and not on each event.

    The drainer stores such a test under the session's suite. While the test
    was buffered the listing matched ``suite=`` against the event's own suite
    alone, so the run listed none of its tests under its own suite until they
    were stored, and showed them with no suite.
    """
    batches = [
        [{"test_name": "pays by card", "status": "PASSED", "class_name": "checkout.Spec"}],
        [{"test_name": "pays by voucher", "status": "FAILED", "class_name": "checkout.Spec", "suite_name": "  "}],
        [{"test_name": "refunds", "status": "PASSED", "class_name": "refund.Spec", "suite_name": "Refunds"}],
    ]
    questions = {
        "the session's suite": {"suite": "checkout"},
        "a suite an event names": {"suite": "refunds"},
        "a suite nothing is in": {"suite": "billing"},
        "no filter": {},
    }

    async with _stores(monkeypatch) as stores:
        run_id = uuid.uuid4()
        await _deliver(stores, run_id, batches, session_suite="Checkout")
        buffered, stored = await _before_and_after_storing(stores, run_id, questions)

    assert stored == {
        "the session's suite": ([("pays by card", "PASSED", "Checkout"), ("pays by voucher", "FAILED", "Checkout")], 2),
        "a suite an event names": ([("refunds", "PASSED", "Refunds")], 1),
        "a suite nothing is in": ([], 0),
        "no filter": (
            [("pays by card", "PASSED", "Checkout"), ("pays by voucher", "FAILED", "Checkout"),
             ("refunds", "PASSED", "Refunds")],
            3,
        ),
    }
    assert buffered == stored


async def test_only_the_newest_buffered_execution_of_a_test_is_filtered_by_status(monkeypatch):
    """A test fails, is retried and passes, and both executions are still buffered.

    The drainer leaves the newest execution stored, so the test is a PASSED
    test. The status filter used to be applied to each buffered execution
    before the older one was dropped, so the test was listed under
    ``status=FAILED`` as well, until it was stored.
    """
    batches = [
        [{"test_name": "retried", "status": "FAILED", "class_name": "release.Spec", "suite_name": "Release"}],
        [{"test_name": "steady", "status": "FAILED", "class_name": "release.Spec", "suite_name": "Release"}],
        [{"test_name": "retried", "status": "PASSED", "class_name": "release.Spec", "suite_name": "Release"}],
    ]
    questions = {
        "failed": {"status": "FAILED"},
        "passed": {"status": "PASSED"},
        "failed or passed": {"status": ["FAILED", "PASSED"]},
        "no filter": {},
    }

    async with _stores(monkeypatch) as stores:
        run_id = uuid.uuid4()
        await _deliver(stores, run_id, batches)
        buffered, stored = await _before_and_after_storing(stores, run_id, questions)

    assert stored == {
        "failed": ([("steady", "FAILED", "Release")], 1),
        "passed": ([("retried", "PASSED", "Release")], 1),
        "failed or passed": ([("retried", "PASSED", "Release"), ("steady", "FAILED", "Release")], 2),
        "no filter": ([("retried", "PASSED", "Release"), ("steady", "FAILED", "Release")], 2),
    }
    assert buffered == stored


async def test_a_buffered_status_outside_the_vocabulary_is_listed_as_unknown(monkeypatch):
    """A client may send any status string; the drainer stores one it does not know as UNKNOWN.

    The run's counters count it as unknown too. While it was buffered the
    listing kept the client's string, which the route's response model does
    not accept: an unfiltered listing of the run was a 500, and
    ``status=UNKNOWN`` did not find the test, until it was stored.
    """
    batches = [
        [{"test_name": "errored", "status": "ERROR", "class_name": "release.Spec", "suite_name": "Release"}],
        [{"test_name": "padded", "status": " passed ", "class_name": "release.Spec", "suite_name": "Release"}],
        [{"test_name": "lower", "status": "failed", "class_name": "release.Spec", "suite_name": "Release"}],
    ]
    questions = {
        "no filter": {},
        "unknown": {"status": "UNKNOWN"},
        "failed": {"status": "FAILED"},
    }

    async with _stores(monkeypatch) as stores:
        run_id = uuid.uuid4()
        await _deliver(stores, run_id, batches)
        counted = await stores.client.hgetall(f"testlookup:live:state:{run_id}")
        try:
            buffered = {name: _rows(await _answer(stores, run_id, **filters)) for name, filters in questions.items()}
        except Exception as error:  # the response model's refusal, which the caller sees as a 500
            buffered = f"{type(error).__name__}: the listing does not fit the route's response model"
        assert await _store_everything(stores, run_id) == 3
        stored = {name: _rows(await _answer(stores, run_id, **filters)) for name, filters in questions.items()}

    assert (counted["unknown"], counted["failed"]) == ("2", "1")
    assert stored == {
        "no filter": (
            [("errored", "UNKNOWN", "Release"), ("lower", "FAILED", "Release"), ("padded", "UNKNOWN", "Release")],
            3,
        ),
        "unknown": ([("errored", "UNKNOWN", "Release"), ("padded", "UNKNOWN", "Release")], 2),
        "failed": ([("lower", "FAILED", "Release")], 1),
    }
    assert buffered == stored


#: Tests that share one name and one status, as a method of the same name does across classes.
SAME_NAME = 60
#: Read this many to a page, ordered by status and name alone, PostgreSQL 16 put one
#: of them on four pages and three on none. (At 25 to a page it happened to show each once.)
PAGE_SIZE = 7


@pytest.mark.parametrize("waiting", [0, 1], ids=["all stored", "one still buffered"])
async def test_paging_shows_every_test_of_a_run_once(monkeypatch, waiting):
    """Tests with one name and one status tie on ``status, test_name``, which was the listing's whole order.

    PostgreSQL may return tied rows in any order, and a different one for each
    page, so a test could be on two pages and another on none. The order ends
    in a key no two tests of a run share. With nothing buffered the pages are
    read one way, and with a test still buffered another; both are checked.
    """
    size = PAGE_SIZE
    stored_batch = [
        {"test_name": "saves", "status": "PASSED", "class_name": f"repository.Spec{number:02d}", "suite_name": "Release"}
        for number in range(SAME_NAME)
    ]
    batches = [stored_batch]
    if waiting:
        batches.append([
            {"test_name": "saves", "status": "PASSED", "class_name": "repository.Late", "suite_name": "Release"}
        ])

    async with _stores(monkeypatch) as stores:
        from app.services import live_session_drainer

        run_id = uuid.uuid4()
        await _deliver(stores, run_id, batches)
        outcome = await live_session_drainer.drain_run_buffer(
            str(run_id), str(stores.project_id), build_number="listing-during-drain"
        )
        assert outcome["drained"] == SAME_NAME
        assert await stores.client.xlen(f"testlookup:live:evidence:{run_id}") == waiting

        listed: list[str] = []
        pages = -(-(SAME_NAME + waiting) // size)
        for page in range(1, pages + 1):
            answer = await _answer(stores, run_id, page=page, size=size)
            assert (answer.total, answer.pages) == (SAME_NAME + waiting, pages)
            listed.extend(item.class_name for item in answer.items)

    expected = sorted(event["class_name"] for batch in batches for event in batch)
    repeated = {name: listed.count(name) for name in sorted(set(listed)) if listed.count(name) > 1}
    missing = sorted(set(expected) - set(listed))
    assert not repeated and not missing, f"times listed, when more than once: {repeated}; on no page: {missing}"
    assert sorted(listed) == expected
