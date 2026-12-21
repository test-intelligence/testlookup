"""AI-S15 on real PostgreSQL: the answers every release-decision client is checked against.

The CLI and the MCP server each read a release's stored decision from the same
three routes. Their own tests used hand-written answers, each a different
subset of what the API sends, so no pull-request check held the two clients to
one decision.

``golden/release_decision_client_bodies.json`` is that one decision. This test
makes it through the real application: one release that is first never
evaluated, then holds a stored ``NOT_EVALUATED``, then a stored ``GO``, then a
stored ``NO_GO`` after a later build fails a test, read by a project lead and by
someone outside the project. The answers must equal the file, so the file
cannot drift from the API. ``cli/tests`` and ``mcp/tests``
replay the file through each client's own HTTP layer.

Also checked here, because no public route lists a release's decisions: reading
through every route leaves the decision rows exactly as they were recorded.

The rows get fresh ids on every run, and the file names them with fixed ones.
Write the file again after a deliberate change to these answers with
``RELEASE_DECISION_BODIES_WRITE_GOLDEN=1``.

Requires ``TESTLOOKUP_POSTGRES_TEST_DSN`` and ``REDIS_URL``, migrated to head.
Every row is created under a fresh project and removed at teardown.
"""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

pytest.importorskip("asyncpg")
pytest.importorskip("httpx")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

GOLDEN = Path(__file__).parent / "golden" / "release_decision_client_bodies.json"
WRITE = os.environ.get("RELEASE_DECISION_BODIES_WRITE_GOLDEN") == "1"

COMMIT = "c11e" * 10
SCOPE = {"commit": COMMIT, "environment": "ci", "suite": ["checkout"], "max_age_hours": 24}
#: What the file calls the rows and the two decisions. The clients' tests read these names.
NAMES = {
    "project": "5a15c0de-0000-4000-8000-000000000001",
    "release": "5a15c0de-0000-4000-8000-000000000002",
    "run": "5a15c0de-0000-4000-8000-000000000003",
    "later_run": "5a15c0de-0000-4000-8000-000000000007",
    "not_evaluated": "5a15c0de-0000-4000-8000-000000000004",
    "go": "5a15c0de-0000-4000-8000-000000000005",
    "no_go": "5a15c0de-0000-4000-8000-000000000008",
    "policy": "5a15c0de-0000-4000-8000-000000000006",
}
DECIDED = {
    "not_evaluated": "2026-01-15T10:00:00+00:00",
    "go": "2026-01-15T11:00:00+00:00",
    "no_go": "2026-01-15T12:00:00+00:00",
}
STORED = ("not_evaluated", "go", "no_go")
STATES = ("never_evaluated", *STORED, "refused")
READS = ("gate", "gate_in_project", "evidence")


def _env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.skip(f"{name} is not configured")
    return value


@pytest.fixture
async def world(monkeypatch):
    redis_asyncio = pytest.importorskip("redis.asyncio")
    from httpx import ASGITransport, AsyncClient

    from app.core.security import create_access_token
    from app.db import postgres as app_postgres
    from app.db.postgres import get_db
    from app.main import app
    from app.models.postgres import (
        LaunchStatus,
        Project,
        ProjectMember,
        Release,
        TestCase,
        TestRun,
        TestStatus,
        User,
        UserRole,
    )

    await app_postgres.dispose_engine_for_loop()
    engine = create_async_engine(_env("TESTLOOKUP_POSTGRES_TEST_DSN"), pool_size=4, max_overflow=0)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    redis = redis_asyncio.Redis.from_url(_env("REDIS_URL"), decode_responses=True)

    async def _get_db():
        async with sessions() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_db] = _get_db
    monkeypatch.setattr("app.db.redis_client.get_redis", lambda: redis)
    monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", sessions, raising=False)

    tag = uuid.uuid4().hex[:10]
    project, release, lead, outsider = (uuid.uuid4() for _ in range(4))
    async with sessions() as db:
        db.add(Project(id=project, name=f"s15-{tag}", slug=f"s15-{tag}", is_active=True))
        for uid, label, role in ((lead, "lead", UserRole.QA_LEAD), (outsider, "outsider", UserRole.VIEWER)):
            db.add(User(
                id=uid, email=f"s15-{label}-{tag}@example.com", username=f"s15_{label}_{tag}",
                full_name=f"S15 {label}", hashed_password="!unusable", role=role.value,
            ))
        await db.flush()
        db.add(ProjectMember(project_id=project, user_id=lead, role=UserRole.QA_LEAD.value))
        db.add(Release(id=release, project_id=project, name=f"s15-{tag}", status="in_progress"))
        await db.commit()

    async def add_run(run: uuid.UUID, *, hours_ago: int, failed: int = 0) -> uuid.UUID:
        """One build of the release: the same five tests of one suite, the last ``failed`` failing."""
        at = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
        async with sessions() as db:
            db.add(TestRun(
                id=run, project_id=project, build_number=f"s15-{tag}-{hours_ago}",
                status=LaunchStatus.FAILED if failed else LaunchStatus.PASSED,
                ingestion_source="unknown", total_tests=5, passed_tests=5 - failed, failed_tests=failed,
                primary_release_id=release, commit_hash=COMMIT, environment="ci",
                start_time=at, created_at=at, updated_at=at,
            ))
            await db.flush()
            for index in range(5):
                db.add(TestCase(
                    test_run_id=run, test_name=f"checkout_{index}", suite_name="checkout",
                    # The same in every database: a blocking reason names a test by this.
                    test_fingerprint=hashlib.sha256(f"s15:checkout_{index}".encode()).hexdigest()[:32],
                    status=TestStatus.FAILED if index >= 5 - failed else TestStatus.PASSED,
                ))
            await db.commit()
        return run

    async def decisions() -> list[tuple]:
        """Every decision row of the release, oldest first, as the database holds it."""
        async with engine.connect() as conn:
            rows = await conn.execute(
                text(
                    "SELECT id::text, is_current, verdict, denominator, evidence_count, run_ids::text, "
                    "blocking_reasons::text, created_at FROM release_gate_decisions "
                    "WHERE release_id = :release ORDER BY created_at, id"
                ),
                {"release": release},
            )
            return [tuple(row) for row in rows]

    def signed_in(uid: uuid.UUID) -> dict[str, str]:
        return {"Authorization": f"Bearer {create_access_token(str(uid))}"}

    client = AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver")
    try:
        yield SimpleNamespace(
            client=client, project=project, release=release, add_run=add_run, decisions=decisions,
            lead=signed_in(lead), outsider=signed_in(outsider),
        )
    finally:
        await client.aclose()
        app.dependency_overrides.pop(get_db, None)
        async with engine.begin() as conn:
            # Runs, cases, the release and its decisions go with the project.
            await conn.execute(text("DELETE FROM projects WHERE id = :id"), {"id": project})
            await conn.execute(text("DELETE FROM users WHERE id IN (:a, :b)"), {"a": lead, "b": outsider})
        await redis.aclose()
        await engine.dispose()
        await app_postgres.dispose_engine_for_loop()


async def read(world, who: dict[str, str]) -> dict[str, dict]:
    """The three reads a client makes of one release, as one caller."""
    gate = f"/api/v1/releases/{world.release}/gate"
    in_project = {"project_id": str(world.project)}
    answers = {}
    for name, path, params in (
        ("gate", gate, None),
        ("gate_in_project", gate, in_project),
        ("evidence", gate + "/evidence", {**in_project, **SCOPE}),
    ):
        response = await world.client.get(path, params=params, headers=who)
        answers[name] = {"status": response.status_code, "body": response.json()}
    return answers


async def decide(world, verdict: str) -> dict:
    response = await world.client.post(f"/api/v1/releases/{world.release}/gate/evaluate", headers=world.lead)
    assert response.status_code == 200, response.text
    decision = response.json()
    assert (decision["verdict"], decision["recorded"]) == (verdict, True), decision["blocking_reasons"]
    return decision


def renamed(states: dict, world, run: uuid.UUID, later_run: uuid.UUID) -> dict:
    """``states`` with this run's ids and decision times replaced by the file's fixed ones."""
    swaps = {
        str(world.project): NAMES["project"], str(world.release): NAMES["release"],
        str(run): NAMES["run"], str(later_run): NAMES["later_run"],
    }
    for state in STORED:
        gate = states[state]["gate"]["body"]
        snapshot = states[state]["evidence"]["body"]["decision"]
        # One decision, one id and one time, whichever route is asked.
        assert (snapshot["id"], snapshot["decided_at"]) == (gate["decision_id"], gate["decided_at"])
        swaps[gate["decision_id"]] = NAMES[state]
        swaps[gate["decided_at"]] = DECIDED[state]
        if gate["policy_id"]:
            swaps[gate["policy_id"]] = NAMES["policy"]
    document = json.dumps(states, sort_keys=True)
    for real, fixed in swaps.items():
        document = document.replace(real, fixed)
    return json.loads(document)


async def test_the_stored_file_is_what_the_api_answers_and_reading_changes_no_decision(world):
    states = {"never_evaluated": await read(world, world.lead)}

    empty = await decide(world, "NOT_EVALUATED")
    states["not_evaluated"] = await read(world, world.lead)

    # The evidence lists matching runs by id, so the earlier build gets the lower one.
    run, later_run = sorted((uuid.uuid4(), uuid.uuid4()))
    await world.add_run(run, hours_ago=3)
    go = await decide(world, "GO")
    states["go"] = await read(world, world.lead)

    await world.add_run(later_run, hours_ago=2, failed=1)
    no_go = await decide(world, "NO_GO")
    states["no_go"] = await read(world, world.lead)
    recorded = await world.decisions()

    states["refused"] = await read(world, world.outsider)

    # Never evaluated is not a verdict: no decision, and the gate says so with its own 404.
    never = states["never_evaluated"]
    assert never["gate"] == never["gate_in_project"] == {
        "status": 404, "body": {"detail": "This release has not been evaluated yet"},
    }
    assert (never["evidence"]["status"], never["evidence"]["body"]["status"]) == (200, "never_evaluated")
    assert never["evidence"]["body"]["decision"] is None

    # A stored NOT_EVALUATED is a decision: it has an id, a time and its reasons.
    unmeasured = states["not_evaluated"]
    assert {name: unmeasured[name]["status"] for name in READS} == dict.fromkeys(READS, 200)
    assert unmeasured["gate"]["body"]["decision_id"] == empty["decision_id"]
    assert unmeasured["gate"]["body"]["verdict"] == "NOT_EVALUATED"
    assert unmeasured["gate"]["body"]["blocking_total"] == 1
    assert unmeasured["gate"]["body"]["scorecard"]["measured"] is False
    assert unmeasured["evidence"]["body"]["status"] == "insufficient"

    decided = states["go"]
    assert decided["gate"]["body"]["decision_id"] == go["decision_id"] != empty["decision_id"]
    assert (decided["gate"]["body"]["verdict"], decided["gate"]["body"]["stale"]) == ("GO", False)
    assert decided["evidence"]["body"]["status"] == "observed_match"
    assert decided["evidence"]["body"]["matching_run_ids"] == [str(run)]

    # A later build fails a test: the reason names it, and the evidence says the build ran twice.
    blocked = states["no_go"]
    assert blocked["gate"]["body"]["decision_id"] == no_go["decision_id"]
    assert (blocked["gate"]["body"]["verdict"], blocked["gate"]["body"]["blocking_total"]) == ("NO_GO", 1)
    [raw], [shown] = (blocked["gate"]["body"][key] for key in ("blocking_reasons", "blocking_reasons_display"))
    assert "checkout_4" in shown and "checkout_4" not in raw
    assert blocked["evidence"]["body"]["decision"]["blocking_reasons"] == [raw]
    assert blocked["evidence"]["body"]["status"] == "review_required"
    assert blocked["evidence"]["body"]["issues"] == ["repeated_suite_observations"]
    assert blocked["evidence"]["body"]["matching_run_ids"] == [str(run), str(later_run)]

    # Naming the project adds the project to the answer and changes nothing else.
    for state in STORED:
        assert states[state]["gate_in_project"]["body"] == {
            **states[state]["gate"]["body"], "project_id": str(world.project),
        }

    # Someone outside the project gets a refusal from every route, and no part of the decision.
    refused = states["refused"]
    assert {name: refused[name]["status"] for name in READS} == dict.fromkeys(READS, 403)
    for name in READS:
        assert set(refused[name]["body"]) == {"detail"}
        assert no_go["decision_id"] not in json.dumps(refused[name]["body"])

    # The record: three decisions, the last one standing, and no read added or changed a row.
    assert [(row[0], row[1], row[2]) for row in recorded] == [
        (empty["decision_id"], False, "NOT_EVALUATED"),
        (go["decision_id"], False, "GO"),
        (no_go["decision_id"], True, "NO_GO"),
    ]
    assert await read(world, world.lead) == states["no_go"]
    assert await read(world, world.outsider) == states["refused"]
    assert await world.decisions() == recorded

    answers = renamed(states, world, run, later_run)
    assert list(answers) == sorted(STATES)
    if WRITE:
        GOLDEN.write_text(json.dumps(answers, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    assert GOLDEN.exists(), "the stored answers are missing: run with RELEASE_DECISION_BODIES_WRITE_GOLDEN=1"
    assert answers == json.loads(GOLDEN.read_text(encoding="utf-8")), (
        "The API's answers for a release decision differ from the file the CLI and MCP tests replay. "
        "If the change is intended, write the file again with RELEASE_DECISION_BODIES_WRITE_GOLDEN=1 "
        "and run cli/tests and mcp/tests."
    )
