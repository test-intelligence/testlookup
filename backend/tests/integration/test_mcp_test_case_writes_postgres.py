"""TM-8 W2: an assistant proposes a test case, an edit or a result, and nothing is saved until a person approves it.

The real app with real credentials: the proposal comes with a QA engineer's API
key (what an MCP server sends), the decision with a signed-in browser session
and a second factor. The factor alone is replaced (``load_totp_secret`` /
``verify_totp``). Requires ``TESTLOOKUP_POSTGRES_TEST_DSN`` and ``REDIS_URL``,
migrated to head.
"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, func, select, update

from app.models.postgres import (
    AccessAuditLog,
    ApiKey,
    ManagedTestCase as CaseRow,
    McpWriteApproval,
    TestCaseAuditLog as AuditRow,
    TestCaseVersion as CaseVersionRow,
    TestPlanRunItem as RunItemRow,
    User,
)
from tests.integration.plan_run_world import STEPS, call, case, edit, items, plan, plan_run_world, start

pytest.importorskip("asyncpg")
pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

APPROVALS = "/api/v1/mcp/write-approvals"
TM = "/api/v1/test-management"
HEADER = "X-MCP-Write-Approval"


@pytest.fixture
async def world(monkeypatch):
    from httpx import ASGITransport, AsyncClient

    from app.core.security import create_access_token
    from app.db.postgres import get_db
    from app.db.redis_client import close_redis
    from app.main import app
    from app.services import mfa_service

    await close_redis()
    async with plan_run_world(monkeypatch) as made:

        async def _get_db():
            async with made.factory() as session:
                yield session

        monkeypatch.setitem(app.dependency_overrides, get_db, _get_db)
        monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", made.factory, raising=False)
        steps = iter(range(1, 1000))
        monkeypatch.setattr(
            mfa_service, "load_totp_secret", AsyncMock(return_value=SimpleNamespace(usable=True, secret="seed")),
        )
        monkeypatch.setattr(mfa_service, "verify_totp", lambda *_args: next(steps))
        people = [made.enzo, made.lena, made.tess, made.vera, made.outsider]
        made.keys = {person.id: f"qai_{secrets.token_urlsafe(32)}" for person in people}
        async with made.factory() as session:
            session.add_all([
                ApiKey(
                    id=uuid.uuid4(), user_id=who, name="tm8 assistant", scopes=["project:read", "project:write"],
                    key_hash=hashlib.sha256(raw.encode()).hexdigest(), key_hint=raw[:8] + "...",
                )
                for who, raw in made.keys.items()
            ])
            await session.execute(update(User).where(User.id.in_(made.keys)).values(mfa_enabled=True))
            await session.commit()
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as http:

            async def send(who, method, path, *, expect, **kwargs):
                headers = {**who, **kwargs.pop("headers", {})}
                answer = await http.request(method, path, headers=headers, **kwargs)
                assert answer.status_code == expect, f"{method} {path}: {answer.status_code} {answer.text}"
                return answer.json() if answer.content else None

            made.send = send
            made.key = lambda person: {"X-API-Key": made.keys[person.id]}
            made.browser = lambda person: {"Authorization": f"Bearer {create_access_token(str(person.id))}"}
            yield made
        async with made.factory() as session:
            await session.execute(delete(McpWriteApproval).where(McpWriteApproval.proposed_by_id.in_(made.keys)))
            await session.execute(delete(ApiKey).where(ApiKey.user_id.in_(made.keys)))
            await session.execute(delete(AccessAuditLog).where(AccessAuditLog.actor_user_id.in_(made.keys)))
            await session.commit()
    await close_redis()


async def propose(world, action, arguments, *, who=None, expect=200):
    return await world.send(
        world.key(who or world.enzo), "POST", APPROVALS, expect=expect, json={"action": action, "arguments": arguments},
    )


async def approve(world, approval_id, *, who=None):
    await world.send(
        world.browser(who or world.lena), "POST", f"{APPROVALS}/{approval_id}/decision", expect=200,
        json={"decision": "approved", "code": "123456"},
    )


async def ready(world, action, arguments, *, who=None):
    """Proposed, approved and consumed, as the MCP server does it: the headers of the write itself."""
    key = world.key(who or world.enzo)
    made = await propose(world, action, arguments, who=who)
    await approve(world, made["approval_id"])
    status = await world.send(key, "GET", f"{APPROVALS}/{made['approval_id']}", expect=200)
    await world.send(
        key, "POST", f"{APPROVALS}/{made['approval_id']}/consume", expect=200,
        json={"action": action, "arguments": arguments, "receipt": status["receipt"]},
    )
    return {**key, HEADER: made["approval_id"]}


async def cases_of(world):
    async with world.factory() as session:
        return await session.scalar(
            select(func.count()).select_from(CaseRow).where(CaseRow.project_id == world.project.id)
        )


async def versions(world, case_id):
    async with world.factory() as session:
        return (await session.execute(
            select(CaseVersionRow.version, CaseVersionRow.source, CaseVersionRow.changed_by_id)
            .where(CaseVersionRow.test_case_id == uuid.UUID(str(case_id))).order_by(CaseVersionRow.version)
        )).all()


async def test_a_case_is_saved_as_a_draft_only_after_a_person_approved_it(world):
    body = {
        "project_id": str(world.project.id), "title": "Refund a card payment", "steps": STEPS[:2], "priority": "P1",
        "tags": ["refund"],
    }
    made = await propose(world, "case.create", body)
    review = await world.send(world.browser(world.lena), "GET", f"{APPROVALS}/{made['approval_id']}/review", expect=200)
    assert (review["action_title"], review["target"]) == (
        "Create a draft test case", "A new test case. It is saved as a draft.",
    )
    assert review["arguments"] == {**body, "priority": "high"}         # what will be saved, not what was typed
    assert await cases_of(world) == 0

    key = world.key(world.enzo)
    waiting = await world.send(
        key, "POST", f"{TM}/cases", expect=409, json=body, headers={HEADER: made["approval_id"]},
    )
    assert waiting["detail"]["code"] == "approval_not_consumed"
    # The assistant's own key cannot decide, and nor can a session without a second factor.
    decision = f"{APPROVALS}/{made['approval_id']}/decision"
    await world.send(key, "POST", decision, expect=403, json={"decision": "approved", "code": "123456"})
    await world.send(world.browser(world.lena), "POST", decision, expect=422, json={"decision": "approved"})
    assert await cases_of(world) == 0

    headers = await ready(world, "case.create", body)
    saved = await world.send(headers, "POST", f"{TM}/cases", expect=201, json=body)
    assert (saved["status"], saved["version"], saved["ai_generated"]) == ("draft", 1, True)
    assert await versions(world, saved["id"]) == [(1, "ai", world.enzo.id)]
    async with world.factory() as session:
        logged = (await session.scalars(
            select(AuditRow.details).where(AuditRow.entity_id == uuid.UUID(saved["id"]))
        )).all()
        kept = await session.get(McpWriteApproval, uuid.UUID(headers[HEADER]))
    assert logged == [
        "Test case 'Refund a card payment' created. Written by an AI assistant and approved by a person",
    ]
    assert (kept.status, kept.arguments) == ("executed", {})
    again = await world.send(headers, "POST", f"{TM}/cases", expect=409, json=body)
    assert again["detail"]["code"] == "approval_replayed"
    assert await cases_of(world) == 1


async def test_only_the_approved_values_can_be_saved(world):
    body = {"project_id": str(world.project.id), "title": "Pay by voucher", "steps": STEPS[:1]}
    headers = await ready(world, "case.create", body)
    for other, status in (
        ({**body, "title": "Pay by anything"}, 409),
        ({key: value for key, value in body.items() if key != "steps"}, 409),
        ({**body, "project_id": str(world.other.id)}, 409),
        ({**body, "assignee_id": str(world.lena.id)}, 422),           # not something an assistant may propose
        ({**body, "parameters": [{"name": "card", "value": "4111", "masked": True}]}, 422),
    ):
        await world.send(headers, "POST", f"{TM}/cases", expect=status, json=other)
    case_id = await case(world, "Pay by card")
    mismatch = await world.send(
        headers, "PATCH", f"{TM}/cases/{case_id}", expect=409, json={"title": "Taken over", "expected_version": 1},
    )
    assert mismatch["detail"]["code"] == "approval_action_mismatch"
    await world.send(headers, "POST", f"{TM}/cases", expect=201, json=body)


async def test_an_edit_shows_what_it_replaces_and_becomes_a_version_from_ai(world):
    case_id = await case(world, "Pay by card", preconditions="A full basket")
    arguments = {
        "case_id": str(case_id), "expected_version": 1, "title": "Pay by saved card",
        "steps": [*STEPS, {"step_number": 4, "action": "Remove the card"}], "change_summary": "Cover saved cards",
    }
    made = await propose(world, "case.update", arguments)
    review = await world.send(world.browser(world.lena), "GET", f"{APPROVALS}/{made['approval_id']}/review", expect=200)
    assert review["target"] == f"TC-{str(case_id)[:6].upper()} Pay by card (version 1, draft)"
    assert review["current"] == {"title": "Pay by card", "steps": STEPS}

    headers = await ready(world, "case.update", arguments)
    body = {key: value for key, value in arguments.items() if key != "case_id"}
    saved = await world.send(headers, "PATCH", f"{TM}/cases/{case_id}", expect=200, json=body)
    assert (saved["title"], saved["version"], saved["status"], len(saved["steps"])) == ("Pay by saved card", 2, "draft", 4)
    assert saved["preconditions"] == "A full basket"
    assert saved["ai_generated"] is False                               # a person wrote the case
    assert await versions(world, case_id) == [(1, "person", world.tess.id), (2, "ai", world.enzo.id)]


async def test_an_edit_of_a_version_that_changed_is_refused_at_every_step(world):
    case_id = await case(world, "Pay by card")
    arguments = {"case_id": str(case_id), "expected_version": 1, "title": "Pay by saved card"}
    headers = await ready(world, "case.update", arguments)
    waiting = await propose(world, "case.update", arguments)
    await edit(world, case_id, title="Pay by any card")

    body = {"expected_version": 1, "title": "Pay by saved card"}
    drifted = await world.send(headers, "PATCH", f"{TM}/cases/{case_id}", expect=409, json=body)
    assert drifted["detail"]["code"] == "approval_target_drifted"
    await approve(world, waiting["approval_id"])
    status = await world.send(world.key(world.enzo), "GET", f"{APPROVALS}/{waiting['approval_id']}", expect=200)
    late = await world.send(
        world.key(world.enzo), "POST", f"{APPROVALS}/{waiting['approval_id']}/consume", expect=409,
        json={"action": "case.update", "arguments": arguments, "receipt": status["receipt"]},
    )
    assert late["detail"]["code"] == "approval_target_drifted"
    asked = await propose(world, "case.update", arguments, expect=409)
    assert asked["detail"] == {
        "code": "target_changed",
        "message": "The test case is at version 2, not 1. Read it again, then propose the edit against that version.",
    }
    assert [version for version, _source, _by in await versions(world, case_id)] == [1, 2]


async def test_a_result_is_recorded_once_it_is_approved(world):
    plan_id, cases = await plan(world, "Pay by card", "Pay by invoice")
    run = await start(world, plan_id, name="Release check")
    item = (await items(world, run["id"]))["Pay by card"]
    arguments = {
        "plan_run_id": run["id"], "run_item_id": item["id"], "status": "failed", "notes": "The card was refused",
        "steps": [{"step_number": 2, "status": "failed", "note": "Error 51"}],
    }
    made = await propose(world, "plan_run.record_result", arguments)
    review = await world.send(world.browser(world.lena), "GET", f"{APPROVALS}/{made['approval_id']}/review", expect=200)
    short = f"TC-{str(cases['Pay by card'][0])[:6].upper()}"
    assert review["target"] == f"{short} Pay by card (version 1) in Release check of Sprint 42"
    assert review["current"] == {"status": "not_run", "results recorded": 0}

    headers = await ready(world, "plan_run.record_result", arguments)
    path = f"{TM}/plan-runs/{run['id']}/items/{item['id']}/results"
    body = {key: value for key, value in arguments.items() if key not in ("plan_run_id", "run_item_id")}
    other = (await items(world, run["id"]))["Pay by invoice"]
    await world.send(headers, "POST", path.replace(item["id"], other["id"]), expect=409, json=body)
    recorded = await world.send(headers, "POST", path, expect=201, json=body)
    result = recorded["results"][0]
    assert (recorded["status"], result["notes"], result["recorded_by_name"]) == (
        "failed", "The card was refused", "TM5 Engineer",
    )
    await world.send(headers, "POST", path, expect=409, json=body)
    async with world.factory() as session:
        counts = (await session.execute(
            select(RunItemRow.id, RunItemRow.result_count).where(RunItemRow.run_id == uuid.UUID(run["id"]))
        )).all()
    assert {str(row.id): row.result_count for row in counts} == {item["id"]: 1, other["id"]: 0}


async def test_a_result_that_came_first_stops_the_approved_one(world):
    plan_id, _cases = await plan(world, "Pay by card")
    run = await start(world, plan_id)
    item = (await items(world, run["id"]))["Pay by card"]
    arguments = {"plan_run_id": run["id"], "run_item_id": item["id"], "status": "passed"}
    headers = await ready(world, "plan_run.record_result", arguments)
    path = f"/plan-runs/{run['id']}/items/{item['id']}/results"
    await call(world, "POST", path, user=world.tess, expect=201, json={"status": "blocked"})
    drifted = await world.send(headers, "POST", f"{TM}{path}", expect=409, json={"status": "passed"})
    assert drifted["detail"]["code"] == "approval_target_drifted"
    assert (await items(world, run["id"]))["Pay by card"]["status"] == "blocked"


async def test_what_could_not_be_saved_is_refused_before_a_person_is_asked(world):
    project, case_id = str(world.project.id), await case(world, "Pay by card")
    plan_id, _cases = await plan(world, "Pay by invoice")
    run = await start(world, plan_id, name="Smoke")
    item = (await items(world, run["id"]))["Pay by invoice"]
    target = {"plan_run_id": run["id"], "run_item_id": item["id"]}
    edit_of = {"case_id": str(case_id), "expected_version": 1}
    refusals = [
        ("case.create", {"project_id": project, "title": "ab"}, 422, "title: String should have at least 3 characters"),
        ("case.create", {"project_id": project, "title": "A case", "priority": "urgent"}, 422, "priority: "),
        ("case.create", {"project_id": project, "title": "A case", "status": "approved"}, 422, "a value that this action"),
        ("case.create", {"project_id": project, "title": "A case", "assignee_id": project}, 422, "a value that this action"),
        ("case.create", {"project_id": project, "title": "A case", "parameters": []}, 422, "a value that this action"),
        ("case.update", {**edit_of, "priority": "urgent"}, 422, "priority must be"),
        ("case.update", edit_of, 422, "Name at least one field to change."),
        ("case.update", {**edit_of, "case_id": str(uuid.uuid4()), "title": "A case"}, 404, "There is no test case"),
        ("case.update", {"case_id": str(case_id), "title": "A case"}, 422, "expected_version: Field required"),
        ("plan_run.record_result", target, 422, "Choose a result"),
        ("plan_run.record_result", {**target, "status": "ok"}, 422, "status: "),
        ("plan_run.record_result", {**target, "steps": [{"step_number": 9, "status": "passed"}]}, 422, "Step 9 is not"),
        ("plan_run.record_result", {**target, "status": "passed", "steps": [{"step_number": 1, "status": "failed"}]},
         422, "note"),
        ("plan_run.record_result", {**target, "run_item_id": str(uuid.uuid4()), "status": "passed"}, 404, "no such"),
    ]
    for action, arguments, status, said in refusals:
        refused = await propose(world, action, arguments, expect=status)
        assert said in refused["detail"]["message"], (action, arguments, refused)

    await call(world, "POST", f"/plan-runs/{run['id']}/close", expect=200)
    closed = await propose(world, "plan_run.record_result", {**target, "status": "passed"}, expect=409)
    assert closed["detail"]["message"].startswith('"Smoke" is closed')
    await call(world, "DELETE", f"/cases/{case_id}", user=world.lena, expect=204)
    retired = await propose(world, "case.update", {**edit_of, "title": "A case"}, expect=409)
    assert retired["detail"]["message"] == "This test case is deprecated and cannot be edited."
    world.flag.on = False
    off = await propose(world, "plan_run.record_result", {**target, "status": "passed"}, expect=404)
    assert off["detail"]["message"] == "Test plan runs are off for this project."
    async with world.factory() as session:
        assert await session.scalar(
            select(func.count()).select_from(McpWriteApproval).where(McpWriteApproval.project_id == world.project.id)
        ) == 0


async def test_nobody_learns_about_or_writes_to_a_project_they_are_not_in(world):
    case_id = await case(world, "Pay by card")
    await edit(world, case_id, title="Pay by any card")
    plan_id, _cases = await plan(world, "Pay by invoice")
    run = await start(world, plan_id, name="Secret name")
    item = (await items(world, run["id"]))["Pay by invoice"]
    await call(world, "POST", f"/plan-runs/{run['id']}/close", expect=200)
    for who in (world.outsider, world.vera, world.tess):
        for action, arguments in (
            ("case.create", {"project_id": str(world.project.id), "title": "A case"}),
            ("case.update", {"case_id": str(case_id), "expected_version": 1, "title": "A case"}),
            ("plan_run.record_result", {"plan_run_id": run["id"], "run_item_id": item["id"], "status": "passed"}),
        ):
            refused = await propose(world, action, arguments, who=who, expect=403)
            assert "version 2" not in str(refused) and "Secret name" not in str(refused)
    made = await propose(world, "case.create", {"project_id": str(world.project.id), "title": "A case"})
    for who in (world.outsider, world.tess):
        await world.send(
            world.browser(who), "GET", f"{APPROVALS}/{made['approval_id']}/review", expect=403,
        )


async def test_an_agent_can_neither_ask_for_these_writes_nor_approve_its_own_case(world):
    """TM-8: a registered agent may write a draft with its own key. A person decides about it."""
    from app.services import agent_principal_service as agents

    async with world.factory() as session:
        admin = await session.get(User, world.lena.id)
        agent = await agents.register_agent(
            session, actor=admin, name=f"TM8 agent {uuid.uuid4().hex[:8]}", purpose="Write drafts",
            sponsor_user_id=world.lena.id, project_ids=[world.project.id], permissions=[], expires_days=2,
        )
        _row, raw = await agents.mint_agent_key(
            session, agent, actor=admin, project_id=world.project.id, name="writer",
            scopes=["project:read", "project:write"], expires_days=1,
        )
        agent_id = agent.id
        own = CaseRow(project_id=world.project.id, title="The agent's own case", status="draft", version=1,
                      author_id=agent_id, ai_generated=True)
        session.add(own)
        await session.commit()
        own_id = own.id
    key = {"X-API-Key": raw}
    try:
        for path, body in (
            (f"{TM}/cases/{own_id}/review-action", {"action": "approve"}),
            (f"{TM}/cases/{own_id}/transition", {"action": "approve"}),
            (APPROVALS, {"action": "case.create", "arguments": {"project_id": str(world.project.id), "title": "A case"}}),
        ):
            await world.send(key, "POST", path, expect=403, json=body)
        await world.send(key, "PATCH", f"{TM}/cases/{own_id}", expect=403, json={"title": "Mine", "expected_version": 1})
        async with world.factory() as session:
            kept = await session.get(CaseRow, own_id)
            assert (kept.title, kept.status, kept.version) == ("The agent's own case", "draft", 1)
    finally:
        async with world.factory() as session:
            await session.execute(delete(CaseRow).where(CaseRow.id == own_id))
            await session.execute(delete(AccessAuditLog).where(AccessAuditLog.actor_user_id == agent_id))
            await session.execute(delete(User).where(User.id == agent_id))
            await session.commit()
