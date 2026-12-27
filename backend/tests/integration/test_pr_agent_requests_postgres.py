"""Real project keys, role guards, approval transactions and the ordinary generation worker."""

from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select

from app.core import credential_context, deps
from app.models.postgres import (
    ManagedTestCase,
    AccessAuditLog,
    AgentPermissionGrant,
    ChangeSnapshot,
    ChangeRequestSettings,
    User,
)
from app.routers import (
    change_requests,
    mcp_write_approvals,
    rag_generation,
    test_management_cases,
)
from app.services import (
    agent_principal_service as agents,
    mcp_write_approval_service as approvals,
)
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_material_postgres import ready as ready
from tests.integration.test_pr_draft_jobs_postgres import (
    age,
    job as job,
    jobs,
    ledger,
    snapshot,
)

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest.fixture
async def registered(job, monkeypatch):
    w = job
    monkeypatch.setattr(deps.settings, "API_KEY_AI_SCOPE_REQUIRED", False)
    w.app.include_router(change_requests.router)
    w.app.include_router(rag_generation.router)
    w.app.include_router(test_management_cases.router, prefix="/api/v1/test-management")
    w.app.include_router(mcp_write_approvals.router)
    w.app.dependency_overrides.pop(deps.get_current_user_or_api_key)

    async def session():
        async with w.sessions() as db:
            yield db
            await db.commit()

    w.app.dependency_overrides[deps.get_db] = session
    async with w.sessions.begin() as db:
        agent = await agents.register_agent(
            db,
            actor=w.admin,
            name="PR tester",
            purpose="Request drafts",
            sponsor_user_id=w.lead.id,
            project_ids=[w.pid],
            permissions=["testcase.request_drafts"],
            expires_days=2,
        )
        w.agent_id = agent.id
        for name, scopes in [
            ("reader", ["project:read"]),
            ("writer", ["project:read", "project:write"]),
        ]:
            _, raw = await agents.mint_agent_key(
                db,
                agent,
                actor=w.admin,
                project_id=w.pid,
                name=name,
                scopes=scopes,
                expires_days=1,
            )
            setattr(w, name, {"X-API-Key": raw})
        row = await db.get(ChangeSnapshot, w.snapshot)
        row.state, row.reason = "failed", "Private failure text"
        w.pr_id = row.change_request_id
        w.base = f"/api/v1/projects/{w.pid}/change-requests"
        w.path = f"{w.base}/{w.pr_id}"
        w.form = {"snapshot_id": str(w.snapshot), "revision": row.revision}
    try:
        yield w
    finally:
        async with w.sessions.begin() as db:
            await db.execute(delete(User).where(User.id == w.agent_id))


async def test_agent_request_reuses_project_generation_and_metering(registered):
    w = registered
    listing = await w.client.get(w.base, headers=w.reader)
    assert listing.status_code == 200 and "Private failure" not in listing.text
    status = await w.client.get(w.path + "/status", headers=w.reader)
    assert status.json() == w.form | {
        "state": "failed",
        "attempt": 1,
        "draft_count": 0,
        "hidden_passed": 0,
        "hidden_failed": 0,
    }
    assert (await w.client.get(w.path, headers=w.writer)).status_code == 403
    other = w.path.replace(str(w.pid), str(w.other))
    assert (await w.client.get(other + "/status", headers=w.writer)).status_code == 403
    assert (
        await w.client.post(other + "/generate", json=w.form, headers=w.writer)
    ).status_code == 403
    post = w.path + "/generate"
    assert (await w.client.post(post, json=w.form, headers=w.reader)).status_code == 403
    response = await w.client.post(post, json=w.form, headers=w.writer)
    assert response.status_code == 202, response.text[:150]
    assert "Private failure" not in response.text
    assert (await w.client.post(post, json=w.form, headers=w.writer)).status_code == 409
    await age(w)
    assert await jobs.run_one(w.worker) == "drafted"
    finished = (await w.client.get(w.path + "/status", headers=w.reader)).json()
    assert (
        finished["attempt"] == 2
        and finished["state"] == "drafted"
        and finished["draft_count"] > 0
    )
    assert set(finished) == set(status.json())
    async with w.sessions() as db:
        case = await db.scalar(
            select(ManagedTestCase).filter_by(
                project_id=w.pid, pr_draft_decision="pending"
            )
        )
        assert case is not None
    root = "/api/v1/test-management"
    listing = await w.client.get(
        f"{root}/cases", params={"project_id": str(w.pid)}, headers=w.reader
    )
    assert listing.status_code == 200
    assert case.title not in listing.text and str(case.id) not in listing.text
    assert (
        await w.client.get(f"{root}/cases/{case.id}", headers=w.reader)
    ).status_code == 404
    review = await w.client.get(
        f"{root}/batches/{case.generation_batch_id}/preview",
        params={"project_id": str(w.pid)},
        headers=w.reader,
    )
    assert review.status_code == 403 and case.title not in review.text
    assert "attempt 2" in (await ledger(w)).summary
    w.call.assert_awaited_once()


async def test_revoked_grant_and_request_limit_cannot_queue(registered, monkeypatch):
    w = registered
    from app.core import ai_request_limit

    limit = AsyncMock(return_value=False)
    monkeypatch.setattr(ai_request_limit, "within_limit", limit)
    post = w.path + "/generate"
    assert (await w.client.post(post, json=w.form, headers=w.writer)).status_code == 429
    async with w.sessions.begin() as db:
        await db.execute(
            delete(AgentPermissionGrant).filter_by(agent_user_id=w.agent_id)
        )
    assert (await w.client.post(post, json=w.form, headers=w.writer)).status_code == 403
    limit.assert_awaited_once()
    assert (await snapshot(w)).attempt == 1
    w.call.assert_not_awaited()


async def test_refusals_precede_target_lookup_and_survive_403(registered):
    w = registered
    root = "/api/v1/test-management"
    case = f"{root}/cases/{uuid4()}"
    batch = f"{root}/batches/{uuid4()}"
    for key in [w.reader, w.writer]:
        for url, action in [
            (batch + "/accept", "accept_batch"),
            (batch + f"/cases/{uuid4()}/accept", "accept"),
            (batch + f"/cases/{uuid4()}/reject", "reject"),
            (case + "/review-action", "approve"),
            (case + "/transition", "activate"),
        ]:
            result = await w.client.post(
                url, json={"action": action, "notes": "secret"}, headers=key
            )
            assert result.status_code == 403
    async with w.sessions() as db:
        events = (
            await db.scalars(
                select(AccessAuditLog).filter_by(
                    actor_user_id=w.agent_id,
                    project_id=w.pid,
                    action="agent_decision_refused",
                )
            )
        ).all()
    assert sorted(e.after_value["operation"] for e in events) == sorted(
        ["accept_batch", "accept", "reject", "approve", "activate"] * 2
    )
    assert all(set(e.after_value) == {"operation"} for e in events)


async def test_hidden_project_restricts_even_unclassified_routes_and_mcp_reads(
    registered,
):
    from app.services import hidden_pr_cases, rag_review_service
    from app.routers import auth, test_management_baselines
    from fastapi import Depends, HTTPException
    from app.models.postgres import TestCaseExportJob
    from app.services import test_case_export_job_service as exports

    w = registered
    w.app.include_router(auth.router)
    w.app.include_router(test_management_baselines.router, prefix="/api/v1/test-management")

    # Route that might serve a previously cached report with no ORM case reads.
    @w.app.get("/mixed-content")
    async def mixed(user=Depends(deps.get_current_user_or_api_key)):
        return {"report": "cached"}

    @w.app.get("/alt-auth")
    async def alt(ctx=Depends(deps.get_api_key_context)):
        return {"report": "cached"}

    assert (await w.client.get("/mixed-content", headers=w.reader)).status_code == 200
    assert (
        await w.client.post(w.path + "/generate", json=w.form, headers=w.writer)
    ).status_code == 202
    await age(w)
    assert await jobs.run_one(w.worker) == "drafted"
    async with w.sessions.begin() as db:
        case = await db.scalar(
            select(ManagedTestCase).filter_by(
                project_id=w.pid, pr_draft_decision="pending"
            )
        )
        await rag_review_service.accept_case(
            db, case.generation_batch_id, case.id, None, w.lead
        )
        old = TestCaseExportJob(
            requested_by_id=w.agent_id,
            project_id=w.pid,
            kind="cases",
            format="csv",
            status="succeeded",
        )
        db.add(old)
        await hidden_pr_cases.set_visibility(
            db,
            w.pid,
            case.id,
            w.lead,
            hidden_pr_cases.Visibility(
                case_version=case.version, previous=False, hidden=True
            ),
        )
    async with w.sessions() as db:
        agent = await db.get(User, w.agent_id)
        with pytest.raises(HTTPException) as ticket:
            await exports.load_job_for(db, old.id, agent)
        assert ticket.value.status_code == 404
        for kind in ("cases", "history"):
            with pytest.raises(HTTPException) as denied:
                await exports.filtered_statement(
                    db, agent, kind=kind, project_id=w.pid, filters={}
                )
            assert denied.value.status_code == 403
    root = "/api/v1/test-management"
    for route in [
        "/mixed-content",
        "/alt-auth",
        f"{root}/baselines?project_id={w.pid}",
        f"{root}/cases?project_id={w.pid}",
        f"{root}/cases/{case.id}",
        w.path,
    ]:
        refused = await w.client.get(route, headers=w.reader)
        assert refused.status_code == 403 and "cached" not in refused.text
        assert case.title not in refused.text
    assert (await w.client.get("/api/v1/auth/me", headers=w.reader)).status_code == 200
    assert (await w.client.get(w.base, headers=w.reader)).status_code == 200
    status = (await w.client.get(w.path + "/status", headers=w.reader)).json()
    assert status["hidden_passed"] == status["hidden_failed"] == 0
    updated = {key: status[key] for key in ("snapshot_id", "revision")}
    args = {"project_id": str(w.pid), "change_request_id": str(w.pr_id), **updated}
    response = await w.client.post(
        "/api/v1/mcp/write-approvals",
        json={"action": "pr_drafts.request", "arguments": args},
        headers=w.writer,
    )
    assert response.status_code == 200 and case.title not in response.text
    assert (
        await w.client.post(w.path + "/generate", json=updated, headers=w.writer)
    ).status_code == 202
    async with w.sessions.begin() as db:
        await hidden_pr_cases.set_visibility(
            db,
            w.pid,
            case.id,
            w.lead,
            hidden_pr_cases.Visibility(
                case_version=case.version, previous=True, hidden=False
            ),
        )
    assert (await w.client.get("/mixed-content", headers=w.reader)).status_code == 200


async def test_strict_ai_policy_stays_in_force_for_agent_keys(registered, monkeypatch):
    w = registered
    monkeypatch.setattr(deps.settings, "API_KEY_AI_SCOPE_REQUIRED", True)
    assert (
        await w.client.post(w.path + "/generate", json=w.form, headers=w.writer)
    ).status_code == 403
    assert (await snapshot(w)).attempt == 1
    w.call.assert_not_awaited()


@pytest.mark.parametrize("drift", [False, True])
async def test_mcp_approval_pins_the_agent_target_and_is_single_use(
    registered, monkeypatch, drift
):
    w = registered
    endpoint = "/api/v1/mcp/write-approvals"
    args = {"project_id": str(w.pid), "change_request_id": str(w.pr_id), **w.form}
    body = {"action": "pr_drafts.request", "arguments": args}
    assert (
        await w.client.post(
            endpoint, json=body | {"action": "agent.invoke"}, headers=w.writer
        )
    ).status_code == 403
    result = await w.client.post(endpoint, json=body, headers=w.writer)
    assert result.status_code == 200, result.text[:180]
    approval = result.json()["approval_id"]
    url = endpoint + "/" + approval
    assert (
        await w.client.post(
            url + "/decision", json={"decision": "approved"}, headers=w.writer
        )
    ).status_code == 403
    dispatched = w.writer | {approvals.EXECUTION_HEADER: approval}
    assert (
        await w.client.post(w.path + "/generate", json=w.form, headers=dispatched)
    ).status_code == 409
    credential_context.bind(
        credential_context.KIND_SESSION,
        user_id=w.lead.id,
        scope_identity="other-session",
    )
    factor = AsyncMock()
    monkeypatch.setattr(approvals, "require_fresh_factor", factor)
    async with w.sessions.begin() as db:
        await approvals.decide(
            db, approval_id=UUID(approval), decision="approved", user=w.lead
        )
    factor.assert_awaited_once()
    status = await w.client.get(url, headers=w.writer)
    receipt = status.json()["receipt"]
    consume = body | {"receipt": receipt}
    if drift:
        async with w.sessions.begin() as db:
            policy = await db.get(ChangeRequestSettings, w.pid)
            policy.max_cases = 1 if policy.max_cases != 1 else 2
        result = await w.client.post(url + "/consume", json=consume, headers=w.writer)
        assert result.status_code == 409
        assert result.json()["detail"]["code"] == "approval_target_drifted"
        assert (await snapshot(w)).attempt == 1
        return
    assert (
        await w.client.post(url + "/consume", json=consume, headers=w.writer)
    ).status_code == 200
    assert (
        await w.client.post(w.path + "/generate", json=w.form, headers=dispatched)
    ).status_code == 202
    assert (
        await w.client.post(url + "/consume", json=consume, headers=w.writer)
    ).status_code == 409
    assert (await snapshot(w)).attempt == 2
