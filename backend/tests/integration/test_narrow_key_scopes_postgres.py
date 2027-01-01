"""TM-8 W3 with real keys: a pipeline's key records results, or writes test cases, and can do nothing else.

The real app, real ``api_keys`` rows of a QA engineer, no override of who is
asking: the key alone decides. Requires ``TESTLOOKUP_POSTGRES_TEST_DSN`` and
``REDIS_URL``, migrated to head.
"""
from __future__ import annotations

import hashlib
import secrets
import uuid

import pytest
from sqlalchemy import delete, select

from app.models.postgres import (
    AccessAuditLog,
    ApiKey,
    ManagedTestCase as CaseRow,
    TestCaseVersion as CaseVersionRow,
    TestPlan as PlanRow,
    TestPlanRunResult as ResultRow,
)
from tests.integration.plan_run_world import BASE, STEPS, plan, plan_run_world

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

#: key -> (whose, scopes)
KEYS = {
    "recorder": ("enzo", ["project:read", "testplan:execute"]),
    "author": ("enzo", ["project:read", "testcase:write"]),
    "viewers": ("vera", ["project:read", "testcase:write", "testplan:execute"]),
}


@pytest.fixture
async def world(monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from app.db.postgres import get_db
    from app.db.redis_client import close_redis
    from app.main import app

    await close_redis()
    async with plan_run_world(monkeypatch) as made:

        async def _get_db():
            async with made.factory() as session:
                yield session

        monkeypatch.setitem(app.dependency_overrides, get_db, _get_db)
        monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", made.factory, raising=False)
        raw = {name: f"qai_{secrets.token_urlsafe(32)}" for name in KEYS}
        owners = [getattr(made, who).id for who, _scopes in KEYS.values()]
        async with made.factory() as session:
            session.add_all([
                ApiKey(
                    id=uuid.uuid4(), user_id=getattr(made, who).id, name=f"tm8 {name}", scopes=scopes,
                    key_hash=hashlib.sha256(raw[name].encode()).hexdigest(), key_hint=raw[name][:8] + "...",
                )
                for name, (who, scopes) in KEYS.items()
            ])
            await session.commit()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as http:

            async def send(key, method, path, *, expect, **kwargs):
                answer = await http.request(method, f"{BASE}{path}", headers={"X-API-Key": raw[key]}, **kwargs)
                assert answer.status_code == expect, f"{method} {path}: {answer.status_code} {answer.text}"
                return answer.json() if answer.content else None

            made.send = send
            yield made
        async with made.factory() as session:
            await session.execute(delete(ApiKey).where(ApiKey.user_id.in_(owners)))
            await session.execute(delete(AccessAuditLog).where(AccessAuditLog.actor_user_id.in_(owners)))
            await session.commit()
    await close_redis()


def _lacks(answer, scope):
    return f"do not include '{scope}'" in answer["detail"]


async def test_a_result_key_runs_a_plan_and_changes_nothing_else(world):
    plan_id, cases = await plan(world, "Pay by card", "Pay by invoice")
    case_id = cases["Pay by card"][0]
    send = world.send
    run = await send("recorder", "POST", f"/plans/{plan_id}/runs", expect=201, json={"build": "2.4.0-rc1"})
    listed = await send("recorder", "GET", f"/plan-runs/{run['id']}/items", expect=200)
    item = next(one for one in listed["items"] if one["case_title"] == "Pay by card")
    recorded = await send(
        "recorder", "POST", f"/plan-runs/{run['id']}/items/{item['id']}/results", expect=201, json={"status": "passed"},
    )
    assert (recorded["status"], recorded["results"][0]["recorded_by_name"]) == ("passed", "TM5 Engineer")
    await send(
        "recorder", "PATCH", f"/plans/{plan_id}/items/{cases['Pay by invoice'][1]}/execute", expect=200,
        json={"execution_status": "failed"},
    )

    # Everything else a QA engineer may do is refused for the scope, before any body is read.
    for method, path in (
        ("PATCH", f"/plan-runs/{run['id']}"), ("POST", f"/plan-runs/{run['id']}/close"),
        ("POST", f"/plan-runs/{run['id']}/add-new-cases"), ("DELETE", f"/plan-runs/{run['id']}"),
        ("PATCH", f"/plans/{plan_id}"), ("POST", f"/plans/{plan_id}/items"), ("POST", f"/plans/{plan_id}/clone"),
        ("DELETE", f"/plans/{plan_id}/items/{cases['Pay by card'][1]}"), ("POST", "/plans"),
    ):
        refused = await send("recorder", method, path, expect=403)
        assert _lacks(refused, "project:write"), (method, path, refused)
    for method, path in (("POST", "/cases"), ("PATCH", f"/cases/{case_id}")):
        assert _lacks(await send("recorder", method, path, expect=403), "testcase:write")
    await send("recorder", "DELETE", f"/plans/{plan_id}", expect=403)

    async with world.factory() as session:
        assert (await session.get(PlanRow, plan_id)).status == "draft"
        assert (await session.get(CaseRow, case_id)).version == 1
        statuses = (await session.scalars(select(ResultRow.status).order_by(ResultRow.recorded_at))).all()
    assert statuses[-2:] == ["passed", "failed"]


async def test_a_test_case_key_writes_cases_and_decides_nothing(world):
    send = world.send
    made = await send("author", "POST", "/cases", expect=201, json={
        "project_id": str(world.project.id), "title": "Refund a card payment", "steps": STEPS,
    })
    path = f"/cases/{made['id']}"
    edited = await send("author", "PATCH", path, expect=200, json={"title": "Refund a card", "expected_version": 1})
    assert (edited["version"], edited["status"]) == (2, "draft")
    await send("author", "PATCH", path, expect=409, json={"title": "Too late", "expected_version": 1})
    checked = await send(
        "author", "POST", f"/cases/import?project_id={world.project.id}&dry_run=false", expect=200,
        files={"file": ("cases.csv", b"Title,Priority\nPay by voucher,high\n", "text/csv")},
    )
    assert checked["summary"]["created"] == 1
    await send("author", "POST", f"{path}/request-review", expect=200)

    for method, ending in (
        ("POST", "/review-action"), ("POST", "/transition"), ("DELETE", ""),
    ):
        refused = await send("author", method, f"{path}{ending}", expect=403)
        assert _lacks(refused, "project:write"), refused
    assert _lacks(await send("author", "POST", "/cases/bulk", expect=403), "project:write")
    plan_id, _cases = await plan(world, "Pay by card")
    assert _lacks(await send("author", "POST", f"/plans/{plan_id}/runs", expect=403), "testplan:execute")

    async with world.factory() as session:
        sources = (await session.scalars(
            select(CaseVersionRow.source).where(CaseVersionRow.test_case_id == uuid.UUID(made["id"]))
            .order_by(CaseVersionRow.version)
        )).all()
    assert set(sources) == {"api"}


async def test_the_scope_gives_the_keys_owner_no_role_they_do_not_have(world):
    plan_id, _cases = await plan(world, "Pay by card")
    for method, path, body in (
        ("POST", "/cases", {"project_id": str(world.project.id), "title": "A viewer's case"}),
        ("POST", f"/plans/{plan_id}/runs", {}),
    ):
        refused = await world.send("viewers", method, path, expect=403, json=body)
        assert refused["detail"].startswith("This needs the "), refused     # the role or the permission, not a scope
    other = {"project_id": str(world.other.id), "title": "Another project's case"}
    await world.send("author", "POST", "/cases", expect=403, json=other)
