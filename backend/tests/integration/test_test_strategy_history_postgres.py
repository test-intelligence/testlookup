"""TM-3 V2 / V5 / V6 against real PostgreSQL: strategy history, case links in versions, labels and the diff.

Through the real test-management router and real sessions (the app's own
session settings):

* a strategy edit is one version that names what it changed; an unchanged one
  writes nothing, and a stale one is a 409, also when the request waited on the
  row lock for the change that made it stale;
* an approval records who, when and which version; a later edit keeps the
  record and says the text has changed since; a status decided against a value
  that has moved on is refused;
* a restore brings back the document as a new version and leaves the status,
  the label and the approval alone;
* a strategy from before strategy history gets its baseline just before its
  first change, and the backfill writes the same row once per strategy on a
  1 + 1 pool;
* a case version keeps the requirement links of that moment, linking alone
  saves no version, and a version from before says "not recorded";
* a version label is set once and audited; the diff never carries a masked
  value, and neither route answers for another project's case.

Self-owned, project-scoped fixtures in the configured database; the module
skips only when the explicit opt-in DSN is absent.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.deps import get_current_active_user, get_db
from app.models.postgres import (
    DataBackfill,
    Project,
    ProjectActivityEvent,
    ProjectMember,
    TestCaseAuditLog as AuditRow,
    TestCaseRequirementLink as LinkRow,
    TestCaseVersion as CaseVersionRow,
    TestStrategy as StrategyRow,
    TestStrategyVersion as StrategyVersionRow,
    User,
    UserRole,
)
from app.models.schemas import (
    ManagedTestCaseCreate,
    ManagedTestCaseUpdate,
    TestStrategyUpdate as StrategyChange,
)
from app.routers import test_management as tm_router
from app.services import test_strategy_history_service as history
from app.services import test_strategy_history_vocab as vocab
from app.services.test_management_ai_service import update_strategy
from app.services.test_management_service import create_managed_test_case, update_managed_test_case
from app.worker.test_strategy_backfill_runner import run_baseline_backfill

asyncpg = pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

BASE = "/api/v1/test-management"


def _dsn() -> str:
    value = os.getenv("TESTLOOKUP_POSTGRES_TEST_DSN", "").strip()
    if not value:
        pytest.skip("TESTLOOKUP_POSTGRES_TEST_DSN is not configured")
    return value


@pytest.fixture
async def pg_engine():
    from app.db.postgres import dispose_engine_for_loop

    await dispose_engine_for_loop()
    engine = create_async_engine(_dsn(), pool_size=4, max_overflow=0)
    try:
        yield engine
    finally:
        await engine.dispose()
        await dispose_engine_for_loop()


def _user(token: str, name: str, role: UserRole) -> User:
    return User(
        id=uuid.uuid4(), email=f"tm3s-{name}-{token}@example.invalid", username=f"tm3s-{name}-{token}",
        full_name=f"TM3 {name.title()}", hashed_password="not-a-real-password", role=role, is_active=True,
    )


@pytest.fixture
async def world(pg_engine):
    token = uuid.uuid4().hex[:12]
    tess = _user(token, "tester", UserRole.TESTER)
    lena = _user(token, "lead", UserRole.QA_LEAD)
    vera = _user(token, "viewer", UserRole.VIEWER)
    outsider = _user(token, "outsider", UserRole.QA_LEAD)
    people = [tess, lena, vera, outsider]
    project = Project(id=uuid.uuid4(), name=f"TM3 strategies {token}", slug=f"tm3-strategies-{token}")
    other = Project(id=uuid.uuid4(), name=f"TM3 strategies other {token}", slug=f"tm3-strategies-other-{token}")
    factory = async_sessionmaker(pg_engine, expire_on_commit=False, autoflush=False)
    async with factory() as session:
        session.add_all([*people, project, other])
        await session.flush()
        session.add_all([
            ProjectMember(user_id=tess.id, project_id=project.id, role=UserRole.TESTER.value),
            ProjectMember(user_id=lena.id, project_id=project.id, role=UserRole.QA_LEAD.value),
            ProjectMember(user_id=vera.id, project_id=project.id, role=UserRole.VIEWER.value),
            ProjectMember(user_id=outsider.id, project_id=other.id, role=UserRole.QA_LEAD.value),
        ])
        await session.commit()
    try:
        yield SimpleNamespace(
            factory=factory, tess=tess, lena=lena, vera=vera, outsider=outsider, project=project, other=other,
        )
    finally:
        async with factory() as session:
            await session.execute(delete(DataBackfill).where(DataBackfill.name == "test_strategy_history"))
            await session.execute(delete(AuditRow).where(AuditRow.project_id.in_([project.id, other.id])))
            await session.execute(delete(Project).where(Project.id.in_([project.id, other.id])))
            await session.execute(delete(User).where(User.id.in_([person.id for person in people])))
            await session.commit()


def _client(world, user):
    app = FastAPI()
    app.include_router(tm_router.router)

    async def _db():
        async with world.factory() as session:
            yield session

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_active_user] = lambda: user
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _strategy(world, *, recorded=True, **values):
    """A draft strategy. ``recorded=False``: as a deployment from before 0285 holds it, with no version row."""
    async with world.factory() as session:
        row = StrategyRow(**{
            "project_id": world.project.id, "name": "Checkout strategy", "version_label": "v1.0", "status": "draft",
            "objective": "No regressions", "entry_criteria": ["Build is green"], "created_by_id": world.tess.id,
            **values,
        })
        session.add(row)
        await session.flush()
        if recorded:
            await history.record_strategy_version(
                session, row, await session.get(User, world.tess.id), vocab.CREATED, source="ai",
            )
        await session.commit()
        return row.id


async def _versions(world, strategy_id):
    async with world.factory() as session:
        return list((
            await session.execute(
                select(StrategyVersionRow).where(StrategyVersionRow.strategy_id == strategy_id)
                .order_by(StrategyVersionRow.version)
            )
        ).scalars().all())


async def _audit(world, entity_id, action):
    async with world.factory() as session:
        return list((
            await session.execute(
                select(AuditRow).where(AuditRow.entity_id == entity_id, AuditRow.action == action)
                .order_by(AuditRow.created_at)
            )
        ).scalars().all())


# ── strategy versions ────────────────────────────────────────────────────────


async def test_an_edit_is_one_version_an_unchanged_one_is_none_and_a_stale_one_is_409(world):
    strategy_id = await _strategy(world)
    url = f"{BASE}/strategies/{strategy_id}"
    async with _client(world, world.tess) as client:
        edited = await client.put(url, json={
            "objective": "No payment regressions", "version_label": "v1.1", "expected_version": 1,
            "change_summary": "Narrowed to payments",
        })
        same = await client.put(url, json={"objective": "No payment regressions", "expected_version": 2})
        stale = await client.put(url, json={"objective": "Written on v1", "expected_version": 1})
        listed = await client.get(f"{url}/history")
        newest = await client.get(f"{url}/history", params={"limit": 1})
        too_many = await client.get(f"{url}/history", params={"limit": vocab.HISTORY_LIMIT + 1})
    assert (edited.status_code, edited.json()["version"], edited.json()["version_label"]) == (200, 2, "v1.1")
    assert (same.status_code, same.json()["version"]) == (200, 2)
    assert stale.status_code == 409
    assert stale.json()["detail"] == {"current_version": 2, "expected_version": 1, "message": vocab.STALE_STRATEGY}

    rows = listed.json()
    assert [(r["version"], r["change_type"], r["changed_fields"]) for r in rows] == [
        (2, "updated", ["version_label", "objective"]), (1, "created", []),
    ]
    assert (rows[0]["changed_by_name"], rows[0]["source"], rows[0]["change_summary"]) == (
        "TM3 Tester", "person", "Narrowed to payments",
    )
    assert (rows[1]["objective"], rows[1]["entry_criteria"], rows[1]["source"]) == (
        "No regressions", ["Build is green"], "ai",
    )
    assert [r["version"] for r in newest.json()] == [2] and too_many.status_code == 422
    async with world.factory() as session:
        events = list((await session.execute(
            select(ProjectActivityEvent.summary).where(
                ProjectActivityEvent.project_id == world.project.id,
                ProjectActivityEvent.event_type == "test_strategy.versioned",
            ).order_by(ProjectActivityEvent.occurred_at)
        )).scalars().all())
    assert events == [
        "Test strategy Checkout strategy saved as v1 (created)", "Test strategy Checkout strategy saved as v2 (updated)",
    ]


async def test_a_change_of_status_and_text_together_is_an_edit(world):
    strategy_id = await _strategy(world)
    async with _client(world, world.lena) as client:
        for body in ({"status": "review", "objective": "Two things at once"}, {"status": "draft"}):
            assert (await client.put(f"{BASE}/strategies/{strategy_id}", json=body)).status_code == 200
    assert [(row.change_type, row.changed_fields) for row in await _versions(world, strategy_id)][1:] == [
        ("updated", ["status", "objective"]), ("status_changed", ["status"]),
    ]


async def test_an_approval_records_who_and_which_version_and_a_later_edit_says_so(world):
    strategy_id = await _strategy(world)
    url = f"{BASE}/strategies/{strategy_id}"
    async with _client(world, world.tess) as client:
        refused = await client.put(url, json={"status": "approved"})
    async with _client(world, world.lena) as client:
        approved = await client.put(url, json={"status": "approved", "expected_version": 1})
    async with _client(world, world.tess) as client:
        relabelled = await client.put(url, json={"version_label": "v1.0 final"})
        edited = await client.put(url, json={"scope": "Refunds too"})
        listed = await client.get(f"{BASE}/strategies", params={"project_id": str(world.project.id)})
        put_back = await client.put(url, json={"scope": None})
    assert refused.status_code == 403
    body = approved.json()
    assert (body["status"], body["version"], body["approved_version"], body["approved_by_name"]) == (
        "approved", 2, 2, "TM3 Lead",
    )
    assert body["approved_at"] and body["approved_by_id"] == str(world.lena.id)
    assert body["changed_since_approval"] is False
    # a new display name does not touch the approved text; a new scope does
    assert (relabelled.json()["version"], relabelled.json()["changed_since_approval"]) == (3, False)
    assert (edited.json()["version"], edited.json()["approved_version"], edited.json()["changed_since_approval"]) == (
        4, 2, True,
    )
    assert [(s["approved_by_name"], s["changed_since_approval"]) for s in listed.json()] == [("TM3 Lead", True)]
    assert put_back.json()["changed_since_approval"] is False, "the text reads as it was approved again"

    versions = await _versions(world, strategy_id)
    assert (versions[1].change_type, versions[1].changed_by_id, versions[1].changed_fields) == (
        "approved", world.lena.id, ["status"],
    )
    (audit,) = await _audit(world, strategy_id, "approve")
    assert (audit.actor_id, audit.new_values) == (world.lena.id, {"status": "approved", "approved_version": 2})
    assert len(await _audit(world, strategy_id, "updated")) == 3


async def test_an_edit_that_waited_for_another_change_is_checked_against_that_change(world):
    strategy_id = await _strategy(world)
    async with world.factory() as first, world.factory() as second:
        lena = await first.get(User, world.lena.id)
        strategy = await history.lock_strategy_for_change(first, strategy_id)       # the first request holds the row
        strategy.status = "active"
        await history.record_strategy_version(first, strategy, lena, vocab.STATUS_CHANGED)

        guarded = await second.get(StrategyRow, strategy_id)                        # what the route has loaded, held
        tess = await second.get(User, world.tess.id)
        # A tester sends the whole strategy back with the status they read. It was unchanged when the route
        # checked who may change it; now it would undo the lead's change.
        waiting = asyncio.create_task(update_strategy(
            second, strategy_id, StrategyChange(objective="Mine", status="draft"), tess, status_checked=guarded.status,
        ))
        await asyncio.sleep(0.3)
        assert not waiting.done()                                                   # it waits on the row lock
        await first.commit()
        with pytest.raises(HTTPException) as refused:
            await waiting
        await second.rollback()
    assert refused.value.status_code == 409
    assert refused.value.detail == {"current_version": 2, "message": vocab.STALE_STRATEGY}
    versions = await _versions(world, strategy_id)
    assert [(v.version, v.status, v.objective) for v in versions] == [
        (1, "draft", "No regressions"), (2, "active", "No regressions"),
    ]


async def test_a_restore_brings_back_the_document_and_leaves_status_label_and_approval(world):
    strategy_id = await _strategy(world)
    url = f"{BASE}/strategies/{strategy_id}"
    async with _client(world, world.lena) as client:
        await client.put(url, json={
            "name": "Payments strategy", "entry_criteria": ["Build is green", "Smoke passed"], "version_label": "v2.0",
        })                                                                          # v2
        await client.put(url, json={"status": "approved"})                          # v3
    async with _client(world, world.tess) as client:
        stale = await client.post(f"{url}/restore", json={"version": 1, "expected_version": 2})
        missing = await client.post(f"{url}/restore", json={"version": 99, "expected_version": 3})
        restored = await client.post(f"{url}/restore", json={"version": 1, "expected_version": 3})
        again = await client.post(f"{url}/restore", json={"version": 1, "expected_version": 4})
    assert stale.status_code == 409 and stale.json()["detail"]["current_version"] == 3
    assert (missing.status_code, missing.json()["detail"]) == (404, vocab.VERSION_NOT_FOUND)
    body = restored.json()
    assert (restored.status_code, body["restored"], body["from_version"]) == (200, True, 1)
    strategy = body["strategy"]
    assert (strategy["name"], strategy["entry_criteria"], strategy["version"]) == (
        "Checkout strategy", ["Build is green"], 4,
    )
    assert (strategy["status"], strategy["version_label"], strategy["approved_version"]) == ("approved", "v2.0", 3)
    assert strategy["changed_since_approval"] is True, "an old text brought back is not the approved one"
    assert (again.status_code, again.json()["restored"], again.json()["strategy"]["version"]) == (200, False, 4)

    newest = (await _versions(world, strategy_id))[-1]
    assert (newest.version, newest.change_type, newest.change_summary, newest.changed_fields) == (
        4, "restored", "Restored from v1", ["name", "entry_criteria"],
    )
    (audit,) = await _audit(world, strategy_id, "restored")
    assert (audit.old_values, audit.new_values) == ({"version": 3}, {"from_version": 1, "version": 4})


async def test_a_viewer_reads_the_history_and_restores_nothing_and_an_outsider_reads_nothing(world):
    strategy_id = await _strategy(world)
    url = f"{BASE}/strategies/{strategy_id}"
    body = {"version": 1, "expected_version": 1}
    async with _client(world, world.vera) as client:
        assert (await client.get(f"{url}/history")).status_code == 200
        assert (await client.post(f"{url}/restore", json=body)).status_code == 403
    async with _client(world, world.outsider) as client:
        assert (await client.get(f"{url}/history")).status_code in (403, 404)
        assert (await client.post(f"{url}/restore", json=body)).status_code in (403, 404)
    assert len(await _versions(world, strategy_id)) == 1


async def test_a_strategy_from_before_history_gets_its_baseline_before_its_first_change(world):
    strategy_id = await _strategy(world, recorded=False, status="approved")
    url = f"{BASE}/strategies/{strategy_id}"
    async with _client(world, world.tess) as client:
        empty = await client.get(f"{url}/history")
        read = await client.get(url)
        assert await _versions(world, strategy_id) == [], "reading writes nothing"
        await client.put(url, json={"objective": "Changed"})
    assert empty.json() == []
    assert (read.json()["version"], read.json()["approved_version"], read.json()["approved_by_name"]) == (1, None, None)
    first, second = await _versions(world, strategy_id)
    assert (first.version, first.change_type, first.source, first.changed_by_id, first.objective, first.version_label) == (
        1, "baseline", "system", None, "No regressions", "v1.0",
    )
    assert (second.version, second.change_type, second.changed_fields) == (2, "updated", ["objective"])


async def test_the_backfill_writes_one_baseline_per_strategy_once_on_a_one_plus_one_pool(world):
    legacy = [await _strategy(world, recorded=False, name=f"Old strategy {n}") for n in range(3)]
    current = await _strategy(world)
    engine = create_async_engine(_dsn(), pool_size=1, max_overflow=1, pool_timeout=5)
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    try:
        async with factory() as session:
            before = await history.strategies_without_history(session)
        assert before["without_history"] >= 3
        # a strategy a request is changing right now is left to that request
        async with world.factory() as busy:
            await busy.execute(select(StrategyRow).where(StrategyRow.id == legacy[0]).with_for_update())
            first = await run_baseline_backfill(factory, batch_size=2)
            await busy.rollback()
        assert first["written"] == before["without_history"] - 1 and first["waiting"] == 1
        assert await _versions(world, legacy[0]) == []
        second = await run_baseline_backfill(factory, batch_size=2)
        third = await run_baseline_backfill(factory, batch_size=2)
    finally:
        await engine.dispose()
    assert (second["written"], second["waiting"]) == (1, 0)
    assert (third["written"], third["batches"], third["waiting"]) == (0, 0, 0)       # safe to run again
    for strategy_id in legacy:
        (only,) = await _versions(world, strategy_id)
        assert (only.version, only.change_type, only.source, only.version_label) == (1, "baseline", "system", "v1.0")
    assert [(v.version, v.change_type) for v in await _versions(world, current)] == [(1, "created")]


# ── requirement links in case versions, labels, the diff ─────────────────────


async def _case(world, **fields):
    async with world.factory() as session:
        case = await create_managed_test_case(
            session, ManagedTestCaseCreate(project_id=world.project.id, title="Refund a payment", **fields),
            await session.get(User, world.tess.id),
        )
        await session.commit()
        return case.id


async def _edit(world, case_id, expected, **fields):
    async with world.factory() as session:
        case = await update_managed_test_case(
            session, case_id, ManagedTestCaseUpdate(expected_version=expected, **fields),
            await session.get(User, world.tess.id),
        )
        await session.commit()
        return case.version


async def _link(world, case_id, key, link_type="related"):
    async with world.factory() as session:
        session.add(LinkRow(
            project_id=world.project.id, test_case_id=case_id, requirement_key=key, requirement_key_norm=key.lower(),
            link_type=link_type,
        ))
        await session.commit()


async def _case_versions(world, case_id):
    async with world.factory() as session:
        return list((
            await session.execute(
                select(CaseVersionRow).where(CaseVersionRow.test_case_id == case_id).order_by(CaseVersionRow.version)
            )
        ).scalars().all())


async def test_a_version_keeps_the_links_of_that_moment_and_linking_alone_saves_none(world):
    case_id = await _case(world)
    await _link(world, await _case(world), "PAY-9")  # another case's link never enters this one's versions
    await _link(world, case_id, "PAY-2")
    await _link(world, case_id, "PAY-1", "verifies")
    assert len(await _case_versions(world, case_id)) == 1, "linking does not save a version"
    assert await _edit(world, case_id, 1, title="Refund a card payment") == 2
    async with world.factory() as session:
        await session.execute(delete(LinkRow).where(LinkRow.test_case_id == case_id, LinkRow.requirement_key == "PAY-2"))
        await session.commit()
    assert await _edit(world, case_id, 2, priority="high") == 3

    one, two, three = await _case_versions(world, case_id)
    assert one.requirement_links == []
    assert [(link["requirement_key"], link["link_type"]) for link in two.requirement_links] == [
        ("PAY-1", "verifies"), ("PAY-2", "related"),
    ]
    assert [link["requirement_key"] for link in three.requirement_links] == ["PAY-1"]
    assert "requirement_links" not in (three.changed_fields or [])

    async with _client(world, world.vera) as client:
        listed = await client.get(f"{BASE}/cases/{case_id}/history")
        diff = await client.get(f"{BASE}/cases/{case_id}/diff", params={"from": 1, "to": 3})
        backwards = await client.get(f"{BASE}/cases/{case_id}/diff", params={"from": 3, "to": 2})
        same = await client.get(f"{BASE}/cases/{case_id}/diff", params={"from": 2, "to": 2})
        gone = await client.get(f"{BASE}/cases/{case_id}/diff", params={"from": 1, "to": 9})
        half = await client.get(f"{BASE}/cases/{case_id}/diff", params={"from": 1})
    assert [[link["requirement_key"] for link in row["requirement_links"]] for row in listed.json()] == [
        ["PAY-1"], ["PAY-1", "PAY-2"], [],
    ]
    changes = {change["field"]: change for change in diff.json()["changes"]}
    assert set(changes) == {"title", "priority", "requirement_links"}
    assert (changes["title"]["before"], changes["title"]["after"]) == ("Refund a payment", "Refund a card payment")
    assert changes["requirement_links"]["requirement_links"] == [
        {"requirement_key": "PAY-1", "kind": "added", "before": None, "after": "verifies"},
    ]
    assert [link["kind"] for link in backwards.json()["changes"][0]["requirement_links"]] == ["added"]
    assert same.json()["changes"] == []
    assert (gone.status_code, half.status_code) == (404, 422)

    # a version from before 0285 holds no links: "not recorded", never "all of them removed"
    async with world.factory() as session:
        await session.execute(update(CaseVersionRow).where(CaseVersionRow.id == one.id).values(requirement_links=None))
        await session.commit()
    async with _client(world, world.vera) as client:
        listed = await client.get(f"{BASE}/cases/{case_id}/history")
        diff = await client.get(f"{BASE}/cases/{case_id}/diff", params={"from": 1, "to": 3})
    assert listed.json()[-1]["requirement_links"] is None
    assert "requirement_links" not in {change["field"] for change in diff.json()["changes"]}


async def test_a_masked_value_that_changed_is_named_and_never_sent(world):
    secret = {"name": "token", "mode": "masked"}
    case_id = await _case(world, parameters=[{**secret, "value": "first-secret"}, {"name": "env", "value": "qa"}])
    await _edit(world, case_id, 1, parameters=[{**secret, "value": "second-secret"}, {"name": "env", "value": "prod"}])
    stored = [version.parameters[0]["value"] for version in await _case_versions(world, case_id)]
    assert stored == ["first-secret", "second-secret"], "the stored rows hold the values, so the answer has to mask them"
    async with _client(world, world.vera) as client:
        diff = await client.get(f"{BASE}/cases/{case_id}/diff", params={"from": 1, "to": 2})
    assert "secret" not in diff.text
    (change,) = diff.json()["changes"]
    assert change["parameters"] == [
        {"name": "token", "kind": "masked", "before": None, "after": None},
        {"name": "env", "kind": "changed", "before": "qa", "after": "prod"},
    ]


async def test_a_label_is_set_once_and_audited(world):
    case_id = await _case(world)
    await _edit(world, case_id, 1, title="Refund a card payment")
    url = f"{BASE}/cases/{case_id}/history"
    async with _client(world, world.vera) as client:
        viewer = await client.put(f"{url}/1/label", json={"label": "release 2.4"})
    async with _client(world, world.outsider) as client:
        foreign = await client.put(f"{url}/1/label", json={"label": "release 2.4"})
        foreign_diff = await client.get(f"{BASE}/cases/{case_id}/diff", params={"from": 1, "to": 2})
    async with _client(world, world.tess) as client:
        first = await client.put(f"{url}/1/label", json={"label": "  release   2.4 "})
        repeated = await client.put(f"{url}/1/label", json={"label": "release 2.4"})
        other = await client.put(f"{url}/1/label", json={"label": "release 2.5"})
        unknown = await client.put(f"{url}/7/label", json={"label": "release 2.4"})
        refused = [
            (await client.put(f"{url}/2/label", json={"label": label})).status_code
            for label in ("", "   ", "x" * 61, "a\u0000b")
        ]
        listed = await client.get(url)
        diff = await client.get(f"{BASE}/cases/{case_id}/diff", params={"from": 1, "to": 2})
    assert viewer.status_code == 403 and foreign.status_code in (403, 404) and foreign_diff.status_code in (403, 404)
    assert (first.status_code, first.json()) == (
        200, {"test_case_id": str(case_id), "version": 1, "label": "release 2.4"},
    )
    assert repeated.status_code == 200
    assert (other.status_code, other.json()["detail"]) == (
        409, 'v1 already has the label "release 2.4". A label is set once.',
    )
    assert unknown.status_code == 404 and refused == [422] * 4
    assert [(row["version"], row["label"]) for row in listed.json()] == [(2, None), (1, "release 2.4")]
    assert (diff.json()["from_label"], diff.json()["to_label"]) == ("release 2.4", None)
    (audit,) = await _audit(world, case_id, "version_labelled")
    assert (audit.actor_id, audit.new_values) == (world.tess.id, {"version": 1, "label": "release 2.4"})
    async with world.factory() as session:
        feed = list((await session.execute(
            select(ProjectActivityEvent.summary).where(
                ProjectActivityEvent.project_id == world.project.id,
                ProjectActivityEvent.event_type == "test_case.version_labelled",
            )
        )).scalars().all())
    assert feed == ["Test case Refund a card payment: v1 labelled release 2.4"]
