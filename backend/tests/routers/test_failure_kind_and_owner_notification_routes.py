"""Why a failure was given its kind, and the mail to the owner of a failing suite."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.models.postgres import AIAnalysis, TestCase, TestRun, TestSuiteOwner, UserRole
from app.worker import tasks
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

ANALYTICS = "/api/v1/analytics"
FINGERPRINT = "f" * 64


@pytest.fixture
async def sessions():
    async with database(TestRun, TestCase, AIAnalysis, TestSuiteOwner) as maker:
        yield maker


@pytest.fixture
def mailed(monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr(tasks.notify_test_suite_owner, "delay", lambda **kwargs: sent.append(kwargs))
    return sent


@pytest.fixture
async def client(sessions, mailed, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def viewer(sessions, project):
    return await make_user(sessions, UserRole.VIEWER, project)


@pytest.fixture
async def engineer(sessions, project):
    return await make_user(sessions, UserRole.QA_ENGINEER, project, full_name="Erin Engineer")


async def _failure(sessions, project, *, kind=None, days_ago=1, status="FAILED", suite="Smoke") -> TestCase:
    at = datetime.now(timezone.utc) - timedelta(days=days_ago)
    run = await save(sessions, TestRun(
        id=uuid.uuid4(), project_id=project.id, build_number="1", status="FAILED", created_at=at))
    case = await save(sessions, TestCase(
        id=uuid.uuid4(), test_run_id=run.id, test_fingerprint=FINGERPRINT, test_name="pays", status=status,
        suite_name=suite, created_at=at))
    if kind:
        await save(sessions, AIAnalysis(
            id=uuid.uuid4(), test_case_id=case.id, failure_category="PRODUCT_BUG", confidence_score=80,
            backend_error_found=False, pod_issue_found=False, is_flaky=False, requires_human_review=False,
            routing_metadata={"kind_evidence": {"kind": kind}}, created_at=at))
    return case


async def _evidence(client, user, **params):
    return await client.get(f"{ANALYTICS}/kind-evidence", params=params, headers=auth(user))


async def test_the_evidence_of_one_result_is_what_was_stored_with_it(client, sessions, project, viewer):
    case, bare = await _failure(sessions, project, kind="product_bug"), await _failure(sessions, project)
    body = (await _evidence(client, viewer, test_case_id=str(case.id))).json()
    assert body == {"found": True, "test_case_id": str(case.id), "kind_evidence": {"kind": "product_bug"}}
    assert (await _evidence(client, viewer, test_case_id=str(bare.id))).json()["found"] is False
    unknown = await _evidence(client, viewer, test_case_id=str(uuid.uuid4()))
    assert unknown.json() == {"found": False, "test_case_id": None, "kind_evidence": None}


async def test_a_fingerprint_means_its_newest_analysed_failure_in_this_project(client, sessions, project, viewer):
    other = await make_project(sessions)
    await _failure(sessions, project, kind="older", days_ago=9)
    newest = await _failure(sessions, project, kind="newer", days_ago=5)
    await _failure(sessions, project, kind="passed", days_ago=3, status="PASSED")
    await _failure(sessions, project, days_ago=2)
    await _failure(sessions, other, kind="foreign", days_ago=1)
    ask = {"project_id": str(project.id), "test_fingerprint": FINGERPRINT}
    body = (await _evidence(client, viewer, **ask)).json()
    assert (body["test_case_id"], body["kind_evidence"]) == (str(newest.id), {"kind": "newer"})
    absent = (await _evidence(client, viewer, **{**ask, "test_fingerprint": "0" * 64})).json()
    assert absent == {"found": False, "test_case_id": None, "kind_evidence": None}


async def test_evidence_of_another_project_and_an_unclear_question_are_refused(client, sessions, project, viewer):
    other = await make_project(sessions)
    foreign = await _failure(sessions, other, kind="foreign")
    assert (await _evidence(client, viewer, test_case_id=str(foreign.id))).status_code == 403
    assert (await _evidence(client, viewer, project_id=str(other.id), test_fingerprint=FINGERPRINT)).status_code == 403
    for params in ({}, {"project_id": str(project.id)}, {"test_case_id": "nope"}):
        assert (await _evidence(client, viewer, **params)).status_code == 422
    admin = await make_user(sessions, UserRole.ADMIN)
    assert (await _evidence(client, admin, test_fingerprint=FINGERPRINT)).status_code == 422
    assert (await _evidence(client, admin, test_case_id=str(foreign.id))).json()["found"] is True


# -- telling the owner ------------------------------------------------------------


async def _notify(client, user, project, **values):
    return await client.post(f"{ANALYTICS}/notify-owner", headers=auth(user), json={
        "project_id": str(project.id), "test_name": "pays", "days": 7, "fail_count": 4, **values})


async def test_the_owner_of_the_failing_suite_is_mailed(client, sessions, project, engineer, mailed):
    owner = await make_user(sessions, UserRole.QA_ENGINEER, project, full_name="Sam Suite")
    await save(sessions, TestSuiteOwner(id=uuid.uuid4(), project_id=project.id, suite_name="Smoke",
                                        owner_user_id=owner.id))
    await _failure(sessions, project)
    body = (await _notify(client, engineer, project)).json()
    assert (body["queued"], body["sent_to"], body["owner_name"], body["suite_name"], body["is_fallback_owner"]) == (
        True, owner.email, "Sam Suite", "Smoke", False)
    assert mailed == [{
        "owner_id": str(owner.id), "to_email": owner.email, "test_name": "pays", "fail_count": 4, "days": 7,
        "project_id": str(project.id), "triggered_by": "Erin Engineer"}]


async def test_without_a_suite_owner_the_project_manager_is_mailed(client, sessions, engineer, mailed):
    manager = await make_user(sessions, UserRole.QA_LEAD)
    managed = await make_project(sessions, manager_user_id=manager.id)
    sender = await make_user(sessions, UserRole.QA_ENGINEER, managed)
    await _failure(sessions, managed, suite=None)
    body = (await _notify(client, sender, managed)).json()
    assert (body["sent_to"], body["is_fallback_owner"]) == (manager.email, True)
    assert [m["to_email"] for m in mailed] == [manager.email]


async def test_nothing_is_mailed_without_a_recent_failure_or_an_owner(client, sessions, project, engineer, mailed):
    await _failure(sessions, project, days_ago=30)
    await _failure(sessions, project, status="PASSED")
    quiet = (await _notify(client, engineer, project)).json()
    assert quiet["queued"] is False and "no failing runs in the last 7 days" in quiet["reason"]
    ownerless = (await _notify(client, engineer, project, days=60)).json()
    assert (ownerless["queued"], ownerless["suite_name"]) == (False, "Smoke")
    assert "owner" in ownerless["reason"]
    unreachable = await make_user(sessions, UserRole.QA_ENGINEER, project, email="")
    await save(sessions, TestSuiteOwner(id=uuid.uuid4(), project_id=project.id, suite_name="Smoke",
                                        owner_user_id=unreachable.id))
    assert (await _notify(client, engineer, project, days=60)).json()["queued"] is False
    assert mailed == []


async def test_only_an_engineer_of_the_project_may_send_it(client, sessions, project, viewer, mailed):
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    await _failure(sessions, project)
    for user in (viewer, outsider):
        assert (await _notify(client, user, project)).status_code == 403
    assert mailed == []
