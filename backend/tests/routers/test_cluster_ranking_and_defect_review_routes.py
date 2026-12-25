"""Failure clusters in triage order, and the lead's decision on a suggested defect."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.postgres import Defect, FailureCluster, ProjectActivityEvent, TestRun, UserRole
from app.routers import deep_investigation
from app.services import cache_service, defect_promoted_webhook
from app.services import deep_investigation_insights_service as insights
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

DEEP = "/api/v1/deep-investigate"
AT = datetime(2026, 5, 1, tzinfo=timezone.utc)


@pytest.fixture
async def sessions():
    async with database(TestRun, FailureCluster, Defect) as maker:
        yield maker


@pytest.fixture
def webhooks(monkeypatch):
    sent: list = []

    async def _emit(defect_id):
        sent.append(defect_id)

    async def _bump(_project_id):
        return None

    monkeypatch.setattr(defect_promoted_webhook, "emit_defect_promoted", _emit)
    monkeypatch.setattr(cache_service, "bump_analytics_epoch", _bump)
    return sent


@pytest.fixture
async def client(sessions, webhooks, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def lead(sessions, project):
    return await make_user(sessions, UserRole.QA_LEAD, project)


@pytest.fixture
async def run(sessions, project):
    return await save(sessions, TestRun(
        id=uuid.uuid4(), project_id=project.id, build_number="1", status="FAILED", created_at=AT))


async def _clusters(sessions, run, pipeline, at, sizes: dict[str, int], **values):
    await save(sessions, *[
        FailureCluster(id=uuid.uuid4(), test_run_id=run.id, pipeline_run_id=pipeline, cluster_id=name, label=name,
                       size=size, member_test_ids=[], created_at=at, **values) for name, size in sizes.items()])


async def test_clusters_of_the_newest_analysis_are_ranked_by_impact(client, sessions, project, run, lead):
    path = f"{DEEP}/{run.id}/clusters/ranked"
    assert (await client.get(path, headers=auth(lead))).json() == {"items": [], "total": 0, "truncated": False}
    await _clusters(sessions, run, uuid.uuid4(), AT, {"stale": 50})
    await _clusters(sessions, run, uuid.uuid4(), AT + timedelta(hours=1), {"small": 3, "large": 10, "middle": 4})
    body = (await client.get(path, headers=auth(lead))).json()
    assert [(c["cluster_id"], c["criticality_level"], c["impact_rank"]) for c in body["items"]] == [
        ("large", "HIGH", 1), ("middle", "MEDIUM", 2), ("small", "LOW", 3)]
    assert (body["total"], body["truncated"]) == (3, False)
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    assert (await client.get(path, headers=auth(outsider))).status_code in (403, 404)


async def test_a_long_ranking_says_how_many_clusters_were_left_out(client, sessions, run, lead):
    limit = deep_investigation.RANKED_CLUSTER_LIMIT
    await _clusters(sessions, run, uuid.uuid4(), AT, {f"c{n}": n for n in range(1, limit + 4)})
    body = (await client.get(f"{DEEP}/{run.id}/clusters/ranked", headers=auth(lead))).json()
    assert (len(body["items"]), body["total"], body["truncated"]) == (limit, limit + 3, True)
    assert not {"c1", "c2", "c3"} & {c["cluster_id"] for c in body["items"]}


async def test_the_history_is_one_projects(client, sessions, project, lead, monkeypatch):
    async def _history(_db, project_id, *, page, size):  # PostgreSQL's LATERAL joins; see tests/integration
        return {"project_id": project_id, "total": 0, "page": page, "size": size, "items": []}

    monkeypatch.setattr(insights, "deep_history", _history)
    path = f"{DEEP}/history"
    body = (await client.get(f"{path}?project_id={project.id}&page=2&size=5", headers=auth(lead))).json()
    assert (body["project_id"], body["page"], body["size"]) == (str(project.id), 2, 5)
    assert (await client.get(path, headers=auth(lead))).status_code == 422
    other = await make_project(sessions)
    assert (await client.get(f"{path}?project_id={other.id}", headers=auth(lead))).status_code == 403


# -- reviewing a suggested defect -------------------------------------------------


async def _defect(sessions, project, **values) -> Defect:
    return await save(sessions, Defect(**{
        "id": uuid.uuid4(), "project_id": project.id, "title": "Checkout fails", "severity": "HIGH",
        "resolution_status": "OPEN", "approval_status": "pending_review", "is_duplicate": False,
        "recurrence_count": 0, "external_status_conflict": False, **values}))


async def _review(client, user, defect, **body):
    return await client.post(f"{DEEP}/defects/{defect.id}/review", json=body, headers=auth(user))


async def _after(sessions, defect):
    async with sessions() as db:
        row = await db.get(Defect, defect.id)
        events = (await db.execute(select(ProjectActivityEvent))).scalars().all()
    return row, [e.event_type for e in events]


async def test_an_approved_suggestion_is_a_promoted_defect(client, sessions, project, lead, webhooks):
    defect = await _defect(sessions, project, cluster_id="cl_1")
    response = await _review(client, lead, defect, action="approve")
    assert response.status_code == 200, response.text
    assert (response.json()["approval_status"], response.json()["jira_status"]) == ("approved", "not_requested")
    row, events = await _after(sessions, defect)
    assert (row.approval_status, row.approved_by, row.resolution_status) == ("approved", lead.id, "OPEN")
    assert events == ["defect.promoted"] and webhooks == [defect.id]
    assert (await _review(client, lead, defect, action="reject", reason="late")).status_code == 404
    assert (await _after(sessions, defect))[0].approval_status == "approved"


async def test_an_approval_stands_when_filing_the_ticket_breaks(
    client, sessions, project, lead, webhooks, monkeypatch,
):
    async def _broken(db, defect, *_a, **_k):
        defect.title = "half written"
        await db.flush()
        raise ConnectionError("jira.example.com refused")

    async def _no_webhook(_defect_id):
        raise ConnectionError("webhook down")

    monkeypatch.setattr(deep_investigation, "file_issue_for_defect", _broken)
    monkeypatch.setattr(defect_promoted_webhook, "emit_defect_promoted", _no_webhook)
    defect = await _defect(sessions, project, policy_evaluation={"jira_project_key": "PAY"})
    body = (await _review(client, lead, defect, action="approve")).json()
    assert (body["approval_status"], body["jira_status"], body["jira_error"]) == (
        "approved", "failed", "ConnectionError")
    row, _events = await _after(sessions, defect)
    assert (row.approval_status, row.title) == ("approved", "Checkout fails")


async def test_a_filed_ticket_is_linked_and_recorded(client, sessions, project, lead, monkeypatch):
    asked: list = []

    async def _filed(_db, defect, _actor, *, jira_project_key):
        asked.append(jira_project_key)
        defect.jira_ticket_id, defect.jira_ticket_url = "PAY-1", "https://jira.example.com/browse/PAY-1"
        return {"status": "filed", "reason": None, "error": None, "jira_key": "PAY-1"}

    monkeypatch.setattr(deep_investigation, "file_issue_for_defect", _filed)
    defect = await _defect(sessions, project, policy_evaluation={"requested_project_key": " PAY "})
    body = (await _review(client, lead, defect, action="approve")).json()
    assert (body["jira_status"], body["jira_ticket"]["key"]) == ("filed", "PAY-1") and "PAY-1" in body["message"]
    row, events = await _after(sessions, defect)
    assert (asked, row.jira_ticket_id, events) == (["PAY"], "PAY-1", ["defect.ticket_created"])


async def test_a_rejected_suggestion_is_closed_with_its_reason(client, sessions, project, lead, webhooks):
    defect = await _defect(sessions, project)
    body = (await _review(client, lead, defect, action="reject", reason="a test data problem")).json()
    assert body["approval_status"] == "rejected" and "a test data problem" in body["message"]
    row, events = await _after(sessions, defect)
    assert (row.approval_status, row.resolution_status) == ("rejected", "INVALID")
    assert events == ["defect.updated"] and webhooks == []
    assert (await _review(client, lead, defect, action="reject", reason="again")).status_code == 404


async def test_a_review_that_is_unclear_or_not_the_callers_changes_nothing(client, sessions, project, lead):
    defect = await _defect(sessions, project)
    for body in ({"action": "maybe"}, {"action": "reject"}, {"action": "reject", "reason": "  "}):
        assert (await _review(client, lead, defect, **body)).status_code == 422
    engineer = await make_user(sessions, UserRole.QA_ENGINEER, project)
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    for user in (engineer, outsider):
        assert (await _review(client, user, defect, action="approve")).status_code == 403
    unknown = await client.post(f"{DEEP}/defects/{uuid.uuid4()}/review", json={"action": "approve"},
                                headers=auth(lead))
    assert unknown.status_code == 404
    row, events = await _after(sessions, defect)
    assert (row.approval_status, events) == ("pending_review", [])
