"""AI-S14 on real PostgreSQL: the release evidence read counts the rows its stored decision was made on.

``tests/test_release_advisory_evidence.py`` replaces the run query's result and the whole of
``_run_suite_counts``, so no unit test runs the count statement. Here the gate's own evaluation records
each decision over rows this file writes, and the evidence read is compared with three other sources:

* the numbers written here (the input),
* the same rows read back with a plain ``SELECT`` and counted in Python (the source),
* the counts stored on the decision: its runs, its distinct tests and its skipped tests.

Covered: a suite that ran, one that was only skipped, one that was only quarantined, a mix, a status the
server does not know, a suite that never ran, a rerun of the same tests, a run id stored twice, runs on
another commit or environment, a run linked to the release after the decision, a run moved out of it, a
deleted run, another project's run and the row cap. Reading never adds or changes a decision.

Requires ``TESTLOOKUP_POSTGRES_TEST_DSN``. Every row lives under fresh projects, removed (cascade) at
teardown.
"""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

pytest.importorskip("asyncpg")

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

COMMIT = "5e14" * 10
OTHER_COMMIT = "0b5e" * 10
COUNTS = ("observations", "skipped", "quarantined", "repeated_observations")


def _dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


def cases(suite: str, count: int, status: str = "PASSED", *, quarantined: bool = False, prefix: str = "t"):
    """``count`` results of one suite: (suite, test name, status, quarantined)."""
    return [(suite, f"{prefix}{index}", status, quarantined) for index in range(count)]


class World:
    """One project's releases, runs and decisions, written and read the way the product does."""

    def __init__(self, engine, project: uuid.UUID, foreign: uuid.UUID, tag: str) -> None:
        self.engine, self.project, self.foreign, self.tag = engine, project, foreign, tag

    async def release(self, label: str, *, project: uuid.UUID | None = None) -> uuid.UUID:
        from app.models.postgres import Release

        release_id = uuid.uuid4()
        async with AsyncSession(self.engine) as db:
            db.add(Release(
                id=release_id, project_id=project or self.project,
                name=f"{label}-{self.tag}", status="in_progress",
            ))
            await db.commit()
        return release_id

    async def run(
        self, release: uuid.UUID | None, results, *, project: uuid.UUID | None = None,
        commit: str = COMMIT, environment: str = "ci", minutes_ago: int = 30,
    ) -> uuid.UUID:
        """One finished run of ``results``, attributed to ``release``, in its own transaction."""
        from app.models.postgres import TestCase, TestRun

        run_id = uuid.uuid4()
        started = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
        async with AsyncSession(self.engine) as db:
            db.add(TestRun(
                id=run_id, project_id=project or self.project, build_number=f"b-{run_id.hex[:12]}",
                status="PASSED", total_tests=len(results), commit_hash=commit, environment=environment,
                primary_release_id=release, start_time=started, created_at=started, updated_at=started,
            ))
            await db.flush()
            db.add_all([
                TestCase(
                    test_run_id=run_id, suite_name=suite, test_name=name, status=status,
                    # One test keeps one fingerprint across runs, as ingestion's does.
                    test_fingerprint=hashlib.sha256(f"{self.tag}:{suite}:{name}".encode()).hexdigest()[:32],
                    tags=["quarantined"] if quarantined else None,
                )
                for suite, name, status, quarantined in results
            ])
            await db.commit()
        return run_id

    async def decide(self, release: uuid.UUID) -> dict:
        """Record the gate's own verdict over the release's runs."""
        from app.services.release_gate_service import evaluate_release

        async with AsyncSession(self.engine) as db:
            verdict = await evaluate_release(db, release, record=True)
            await db.commit()
            return verdict

    async def store(self, release: uuid.UUID, run_ids: list[str], verdict: str = "GO") -> None:
        """A decision row naming exactly ``run_ids``, for run sets the evaluation never writes."""
        from app.services.release_gate_decision_service import record_decision

        async with AsyncSession(self.engine) as db:
            await record_decision(
                db, release, verdict, denominator=5, evidence_count=5, run_ids=run_ids,
                status_rollup={"PASSED": 5}, ingestion_complete=True, incomplete_runs={},
                blocking_reasons=[],
            )
            await db.commit()

    async def standing(self, release: uuid.UUID) -> dict | None:
        from app.services.release_gate_service import current_gate

        async with AsyncSession(self.engine) as db:
            return await current_gate(db, release)

    async def read(self, release: uuid.UUID, suites: list[str], **scope) -> dict:
        from app.services.release_advisory_evidence import advisory_evidence

        request = {"commit": COMMIT, "environment": "ci", "max_age_hours": 24, **scope}
        async with AsyncSession(self.engine) as db:
            return await advisory_evidence(
                db, release_id=release, project_id=self.project, suites=suites, **request,
            )

    async def source(self, run_ids: list[str]) -> dict[str, dict[str, int]]:
        """Per suite, the stored rows of ``run_ids`` counted here, not by the evidence statement."""
        async with self.engine.connect() as conn:
            rows = (await conn.execute(
                text(
                    "SELECT suite_name, status, tags::text, test_fingerprint "
                    "FROM test_cases WHERE test_run_id = ANY(:ids)"
                ),
                {"ids": [uuid.UUID(run_id) for run_id in run_ids]},
            )).all()
        suites: dict[str, dict] = {}
        for suite, status, tags, fingerprint in rows:
            entry = suites.setdefault(
                suite, {"observations": 0, "skipped": 0, "quarantined": 0, "tests": set()},
            )
            entry["observations"] += 1
            entry["skipped"] += status == "SKIPPED"
            # A row with no tags holds SQL NULL or the JSON scalar null.
            entry["quarantined"] += "quarantined" in ((json.loads(tags) if tags else None) or [])
            entry["tests"].add(fingerprint)
        return {
            suite: {
                "observations": entry["observations"], "skipped": entry["skipped"],
                "quarantined": entry["quarantined"],
                "repeated_observations": entry["observations"] - len(entry["tests"]),
            }
            for suite, entry in suites.items()
        }

    async def decisions(self, release: uuid.UUID) -> list[tuple]:
        """Every decision row of the release, as stored."""
        async with self.engine.connect() as conn:
            return [tuple(row) for row in (await conn.execute(
                text(
                    "SELECT id::text, is_current, verdict, denominator, evidence_count, run_ids::text, "
                    "status_rollup::text, blocking_reasons::text, created_at "
                    "FROM release_gate_decisions WHERE release_id = :release ORDER BY created_at, id"
                ),
                {"release": release},
            )).all()]


@pytest.fixture
async def world():
    import app.db.postgres as app_postgres
    from app.models.postgres import Project

    await app_postgres.dispose_engine_for_loop()
    engine = create_async_engine(_dsn(), pool_size=2, max_overflow=0)
    tag = uuid.uuid4().hex[:10]
    mine, foreign = uuid.uuid4(), uuid.uuid4()
    async with AsyncSession(engine) as db:
        db.add_all([
            Project(id=mine, name=f"ev-{tag}", slug=f"ev-{tag}", is_active=True),
            Project(id=foreign, name=f"ev-f-{tag}", slug=f"ev-f-{tag}", is_active=True),
        ])
        await db.commit()
    try:
        yield World(engine, mine, foreign, tag)
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM projects WHERE id IN (:a, :b)"), {"a": mine, "b": foreign},
            )
        await engine.dispose()
        await app_postgres.dispose_engine_for_loop()


def by_suite(evidence: dict) -> dict[str, dict]:
    return {suite["suite"]: suite for suite in evidence["suites"]}


def counted(evidence: dict) -> dict[str, dict[str, int]]:
    """The read's counts for every suite it found rows for."""
    return {
        name: {key: suite[key] for key in COUNTS}
        for name, suite in by_suite(evidence).items()
        if suite["observations"] is not None
    }


async def test_every_suite_state_is_counted_as_written_as_stored_and_as_decided(world):
    written = (
        cases("ran", 6)
        + cases("skipped-only", 3, "SKIPPED")
        + cases("quarantined-only", 2, "FAILED", quarantined=True)
        + cases("mixed", 2)
        + cases("mixed", 1, "SKIPPED", prefix="s")
        + cases("mixed", 1, "FAILED", quarantined=True, prefix="q")
        + cases("mixed", 1, "SKIPPED", quarantined=True, prefix="qs")
        + cases("unknown-status", 2, "UNKNOWN")
    )
    release = await world.release("states")
    run = await world.run(release, written)
    verdict = await world.decide(release)
    assert verdict["verdict"] == "GO", verdict["blocking_reasons"]

    named = ["ran", "skipped-only", "quarantined-only", "mixed", "unknown-status", "never-ran"]
    evidence = await world.read(release, named)

    # The input: what this test wrote, suite by suite.
    assert [
        (s["suite"], s["status"], *(s[key] for key in COUNTS)) for s in evidence["suites"]
    ] == [
        ("ran", "observed", 6, 0, 0, 0),
        ("skipped-only", "skipped_or_quarantined", 3, 3, 0, 0),
        ("quarantined-only", "skipped_or_quarantined", 2, 0, 2, 0),
        ("mixed", "observed", 5, 2, 2, 0),
        ("unknown-status", "unmeasured", 2, 0, 0, 0),
        ("never-ran", "missing", None, None, None, None),
    ]
    assert evidence["status"] == "review_required"
    assert evidence["issues"] == ["required_suites_unproven"]
    assert evidence["matching_run_ids"] == [str(run)]

    # The source: the same rows, counted without the evidence statement.
    assert counted(evidence) == await world.source(evidence["matching_run_ids"])

    # The decision: the counts the gate stored when it decided on these rows.
    stored = await world.standing(release)
    card = stored["scorecard"]
    assert evidence["decision"]["id"] == stored["decision_id"] == verdict["decision_id"]
    assert evidence["decision"]["evidence_count"] == card["evidence_count"] == 11
    assert card["run_count"] == len(evidence["matching_run_ids"]) == 1
    totals = {key: sum(suite[key] for suite in counted(evidence).values()) for key in COUNTS}
    assert card["denominator"] == totals["observations"] - totals["repeated_observations"] == 18
    assert card["status_counts"]["SKIPPED"] == totals["skipped"] == 5
    # Eighteen results, less the skipped and the two of unknown status, carry the decision's evidence.
    assert totals["observations"] - totals["skipped"] - 2 == card["evidence_count"]


async def test_a_rerun_is_counted_in_full_and_reported_as_repeated(world):
    release = await world.release("rerun")
    first = await world.run(
        release, cases("checkout", 4) + cases("checkout", 1, "FAILED", prefix="f"), minutes_ago=50,
    )
    second = await world.run(
        release, cases("checkout", 4) + cases("checkout", 1, prefix="f"), minutes_ago=20,
    )
    verdict = await world.decide(release)
    # The gate reads each test's latest result, so the rerun's pass replaces the failure.
    assert verdict["verdict"] == "GO" and verdict["scorecard"]["denominator"] == 5

    evidence = await world.read(release, ["checkout"])
    assert sorted(evidence["matching_run_ids"]) == sorted([str(first), str(second)])
    [suite] = evidence["suites"]
    assert (suite["status"], *(suite[key] for key in COUNTS)) == ("observed", 10, 0, 0, 5)
    assert evidence["issues"] == ["repeated_suite_observations"]
    assert evidence["status"] == "review_required"
    assert counted(evidence) == await world.source(evidence["matching_run_ids"])
    card = (await world.standing(release))["scorecard"]
    assert card["run_count"] == len(evidence["matching_run_ids"]) == 2
    assert card["denominator"] == suite["observations"] - suite["repeated_observations"]


async def test_a_run_id_stored_twice_is_reported_and_its_rows_are_counted_once(world):
    release = await world.release("twice")
    run = await world.run(release, cases("checkout", 5))
    await world.store(release, [str(run), str(run)])

    evidence = await world.read(release, ["checkout"])
    assert evidence["issues"] == ["duplicate_run_reference"]
    assert evidence["status"] == "review_required"
    assert evidence["matching_run_ids"] == [str(run)]
    [suite] = evidence["suites"]
    assert (suite["status"], *(suite[key] for key in COUNTS)) == ("observed", 5, 0, 0, 0)
    assert counted(evidence) == await world.source([str(run)])


async def test_runs_on_another_commit_or_environment_add_nothing_to_the_counts(world):
    release = await world.release("scopes")
    build = await world.run(release, cases("checkout", 5))
    other_commit = await world.run(release, cases("checkout", 7), commit=OTHER_COMMIT)
    other_environment = await world.run(release, cases("checkout", 4), environment="staging")
    verdict = await world.decide(release)
    assert verdict["scorecard"]["run_count"] == 3

    # Whichever build is asked about, the other two runs differ from it in commit, environment or both.
    for scope, run, observations in (
        ({}, build, 5),
        ({"commit": OTHER_COMMIT}, other_commit, 7),
        ({"environment": "staging"}, other_environment, 4),
    ):
        evidence = await world.read(release, ["checkout"], **scope)
        assert evidence["matching_run_ids"] == [str(run)], scope
        assert set(evidence["issues"]) == {"commit_mismatch", "environment_mismatch", "mixed_scope"}, scope
        assert evidence["status"] == "review_required"
        [suite] = evidence["suites"]
        assert (suite["status"], suite["observations"]) == ("observed", observations), scope
        assert counted(evidence) == await world.source([str(run)])

    # No run of the decision is this build: nothing is counted and nothing is called missing.
    nowhere = await world.read(release, ["checkout"], commit="f" * 40)
    assert nowhere["matching_run_ids"] == []
    assert nowhere["suites"] == [{
        "suite": "checkout", "status": "unknown", "observations": None, "skipped": None,
        "quarantined": None, "repeated_observations": None,
    }]
    assert {"commit_mismatch", "required_suites_unproven"} <= set(nowhere["issues"])
    assert nowhere["decision"]["verdict"] == verdict["verdict"]


async def test_a_deleted_run_leaves_its_suite_unknown_and_the_verdict_standing(world):
    release = await world.release("retention")
    kept = await world.run(release, cases("checkout", 5))
    deleted = await world.run(release, cases("payment", 6))
    verdict = await world.decide(release)
    before = await world.read(release, ["checkout", "payment"])
    assert before["status"] == "observed_match" and before["issues"] == []
    assert counted(before) == {
        "checkout": {"observations": 5, "skipped": 0, "quarantined": 0, "repeated_observations": 0},
        "payment": {"observations": 6, "skipped": 0, "quarantined": 0, "repeated_observations": 0},
    }

    async with world.engine.begin() as conn:
        await conn.execute(text("DELETE FROM test_runs WHERE id = :id"), {"id": deleted})

    after = await world.read(release, ["checkout", "payment"])
    assert after["matching_run_ids"] == [str(kept)]
    assert set(after["issues"]) == {
        "unavailable_run", "runs_removed_after_decision", "required_suites_unproven",
    }
    suites = by_suite(after)
    assert (suites["checkout"]["status"], suites["checkout"]["observations"]) == ("observed", 5)
    # The run that held the suite is gone. That is not evidence that the suite never ran.
    assert (suites["payment"]["status"], suites["payment"]["observations"]) == ("unknown", None)
    assert after["decision"] == before["decision"]
    stored = await world.standing(release)
    assert (stored["decision_id"], stored["verdict"]) == (verdict["decision_id"], "GO")
    assert stored["scorecard"]["run_count"] == 2, "the decision still names both of its runs"


async def test_a_later_run_of_the_same_build_is_reported_and_not_counted(world):
    """The decision's runs are superseded by a rerun the gate has not decided on."""
    release = await world.release("superseded")
    decided = await world.run(release, cases("checkout", 5), minutes_ago=40)
    verdict = await world.decide(release)
    before = await world.read(release, ["checkout"])
    assert (before["status"], before["issues"]) == ("observed_match", [])

    later = await world.run(
        release, cases("checkout", 4) + cases("checkout", 1, "FAILED", prefix="t4-again"), minutes_ago=1,
    )
    after = await world.read(release, ["checkout"])
    assert after["issues"] == ["runs_added_after_decision"]
    assert after["status"] == "review_required"
    # The counts stay those of the decision's own run: the later run is named by no decision.
    assert after["matching_run_ids"] == [str(decided)]
    assert str(later) not in after["matching_run_ids"]
    assert counted(after) == counted(before) == await world.source([str(decided)])
    assert after["decision"] == before["decision"]
    stored = await world.standing(release)
    assert (stored["decision_id"], stored["verdict"]) == (verdict["decision_id"], "GO")
    # The standing verdict says the same thing in its own words.
    assert (stored["stale"], stored["runs_added_since"], stored["runs_removed_since"]) == (True, 1, 0)

    # Deciding again counts the later run, and the read follows the new decision.
    again = await world.decide(release)
    assert again["verdict"] == "NO_GO"
    renewed = await world.read(release, ["checkout"])
    assert renewed["decision"]["id"] == again["decision_id"]
    assert renewed["issues"] == ["repeated_suite_observations"]
    assert sorted(renewed["matching_run_ids"]) == sorted([str(decided), str(later)])


async def test_a_run_moved_out_of_the_release_is_reported(world):
    release = await world.release("moved")
    elsewhere = await world.release("elsewhere")
    kept = await world.run(release, cases("checkout", 5))
    moved = await world.run(release, cases("payment", 5))
    await world.decide(release)
    assert (await world.read(release, ["checkout", "payment"]))["status"] == "observed_match"

    async with world.engine.begin() as conn:
        # ``updated_at`` is kept, so only the change of release is under test.
        await conn.execute(
            text("UPDATE test_runs SET primary_release_id = :to, updated_at = updated_at WHERE id = :id"),
            {"to": elsewhere, "id": moved},
        )

    after = await world.read(release, ["checkout", "payment"])
    assert after["issues"] == ["runs_removed_after_decision"]
    assert after["status"] == "review_required"
    # The run still exists in the project, so its rows are still read: the issue is what says
    # they are no longer this release's.
    assert sorted(after["matching_run_ids"]) == sorted([str(kept), str(moved)])
    stored = await world.standing(release)
    assert (stored["stale"], stored["runs_added_since"], stored["runs_removed_since"]) == (True, 0, 1)


async def test_another_projects_run_is_reported_unavailable_and_never_counted(world):
    release = await world.release("tenant")
    mine = await world.run(release, cases("checkout", 5))
    theirs = await world.run(None, cases("checkout", 9), project=world.foreign)
    await world.store(release, [str(mine), str(theirs)])

    evidence = await world.read(release, ["checkout"])
    assert evidence["matching_run_ids"] == [str(mine)]
    assert evidence["issues"] == ["unavailable_run", "runs_removed_after_decision"]
    assert evidence["status"] == "review_required"
    [suite] = evidence["suites"]
    assert suite["observations"] == 5
    assert counted(evidence) == await world.source([str(mine)])


async def test_more_rows_than_the_read_counts_leave_every_suite_unknown(world, monkeypatch):
    from app.services import release_advisory_evidence

    release = await world.release("cap")
    # Five more results belong to a suite the reader does not name. They are not part of the count.
    await world.run(release, cases("checkout", 5) + cases("payment", 5) + cases("not-asked-about", 5))
    await world.decide(release)
    monkeypatch.setattr(release_advisory_evidence, "MAX_CASES", 9)

    capped = await world.read(release, ["checkout", "payment"])
    assert "suite_evidence_truncated" in capped["issues"]
    assert [(s["status"], s["observations"]) for s in capped["suites"]] == [("unknown", None)] * 2
    assert capped["status"] == "review_required"

    monkeypatch.setattr(release_advisory_evidence, "MAX_CASES", 10)
    whole = await world.read(release, ["checkout", "payment"])
    assert whole["status"] == "observed_match"
    assert [s["observations"] for s in whole["suites"]] == [5, 5]


async def test_reading_never_adds_or_changes_a_decision(world):
    release = await world.release("history")
    never = await world.read(release, ["checkout"])
    assert (never["status"], never["decision"]) == ("never_evaluated", None)
    assert never["suites"][0]["status"] == "unknown"
    assert await world.standing(release) is None
    assert await world.decisions(release) == []

    empty = await world.decide(release)
    assert empty["verdict"] == "NOT_EVALUATED"
    unmeasured = await world.read(release, ["checkout"])
    assert unmeasured["status"] == "insufficient"
    assert unmeasured["decision"]["id"] == empty["decision_id"]
    assert unmeasured["decision"]["verdict"] == "NOT_EVALUATED"
    assert "unavailable_run_set" in unmeasured["issues"]

    await world.run(release, cases("checkout", 5))
    decided = await world.decide(release)
    assert decided["verdict"] == "GO"
    history = await world.decisions(release)
    assert [(row[1], row[2]) for row in history] == [(False, "NOT_EVALUATED"), (True, "GO")]

    reads = [await world.read(release, ["checkout", "payment"]) for _ in range(3)]
    reads.append(await world.read(release, ["checkout"], commit=OTHER_COMMIT))
    await world.standing(release)
    assert reads[0] == reads[1] == reads[2]
    assert reads[0]["decision"]["id"] == decided["decision_id"]
    assert await world.decisions(release) == history
