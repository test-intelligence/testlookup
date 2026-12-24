"""The setup checklist, usage events, and the three readiness reports."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.postgres import (
    AppSetting,
    ProductUsageEvent,
    ProjectMember,
    RunCommitRange,
    TenantOnboardingStatus,
    TestRun,
    UserRole,
)
from app.routers import metrics
from app.routers import onboarding as onboarding_router
from app.services import onboarding_service
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

ONBOARDING = "/api/v1/onboarding"


@pytest.fixture
async def sessions():
    async with database(TenantOnboardingStatus, ProductUsageEvent, TestRun, RunCommitRange) as maker:
        yield maker


@pytest.fixture
def table_exists(monkeypatch):
    answer = {"value": True}

    async def _exists(_db):  # asks PostgreSQL's information_schema
        return answer["value"]

    monkeypatch.setattr(onboarding_service, "_table_exists", _exists)
    return answer


@pytest.fixture
async def client(sessions, table_exists, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def lead(sessions, project):
    return await make_user(sessions, UserRole.QA_LEAD, project)


def _steps(body) -> dict[str, str]:
    return {s["key"]: s["status"] for s in body["steps"]}


async def _act(client, user, project, verb, step):
    return await client.post(f"{ONBOARDING}/{project.id}/{verb}", json={"step_key": step}, headers=auth(user))


async def _row(sessions, project, step):
    async with sessions() as db:
        return (await db.execute(select(TenantOnboardingStatus).where(
            TenantOnboardingStatus.project_id == project.id, TenantOnboardingStatus.step_key == step,
        ))).scalar_one_or_none()


async def test_a_completed_step_keeps_the_person_who_did_it_first(client, sessions, project, lead):
    second = await make_user(sessions, UserRole.QA_ENGINEER, project)
    first = await _act(client, lead, project, "complete", "upload_run")
    assert (first.status_code, first.json()["completed_count"], first.json()["progress_pct"]) == (200, 1, 20)
    before = await _row(sessions, project, "upload_run")
    assert (await _act(client, second, project, "complete", "upload_run")).status_code == 200
    after = await _row(sessions, project, "upload_run")
    assert (after.completed_by, after.completed_at) == (lead.id, before.completed_at)
    other = await make_project(sessions)
    assert await _row(sessions, other, "upload_run") is None


async def test_a_step_is_skipped_restored_and_done(client, sessions, project, lead):
    skipped = (await _act(client, lead, project, "skip", "connect_jira")).json()
    assert (_steps(skipped)["connect_jira"], skipped["skipped_count"], skipped["progress_pct"]) == ("skipped", 1, 0)
    assert _steps((await _act(client, lead, project, "restore", "connect_jira")).json())["connect_jira"] == "pending"
    done = (await _act(client, lead, project, "complete", "connect_jira")).json()
    assert _steps(done)["connect_jira"] == "completed"
    assert (await _row(sessions, project, "connect_jira")).completed_by == lead.id
    # A finished step is not reopened, and one that exists can still be skipped.
    assert _steps((await _act(client, lead, project, "restore", "connect_jira")).json())["connect_jira"] == "completed"
    assert _steps((await _act(client, lead, project, "skip", "connect_jira")).json())["connect_jira"] == "skipped"


@pytest.mark.parametrize("verb", ["complete", "skip", "restore"])
async def test_an_unknown_step_is_422_and_a_failure_is_500(client, sessions, project, lead, verb, monkeypatch):
    unknown = await _act(client, lead, project, verb, "make_tea")
    assert unknown.status_code == 422 and "make_tea" in unknown.text
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    assert (await _act(client, outsider, project, verb, "upload_run")).status_code == 403

    async def _broken(*_a, **_k):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(onboarding_router, f"{verb}_step", _broken)
    failed = await _act(client, lead, project, verb, "upload_run")
    assert failed.status_code == 500 and "went away" not in failed.text


async def test_without_its_table_every_step_reads_pending(client, project, lead, table_exists):
    table_exists["value"] = False
    for verb in ("complete", "skip", "restore"):
        response = await _act(client, lead, project, verb, "upload_run")
        assert response.status_code == 200 and set(_steps(response.json()).values()) == {"pending"}
    detected = await client.post(f"{ONBOARDING}/{project.id}/detect", headers=auth(lead))
    assert detected.json()["completed_count"] == 0


async def test_detection_ticks_what_the_project_already_has(client, sessions, project, lead):
    detect = f"{ONBOARDING}/{project.id}/detect"
    await _act(client, lead, project, "skip", "connect_telemetry")
    await _act(client, lead, project, "skip", "connect_jira")
    await _act(client, lead, project, "restore", "connect_jira")
    await save(sessions, AppSetting(key="integrations_config", value={
        "jira_enabled": True, "splunk_enabled": True, "ocp_enabled": False, "slack_enabled": False}))
    other = await make_project(sessions)
    await save(sessions, TestRun(id=uuid.uuid4(), project_id=other.id, build_number="1", status="PASSED"))
    first = _steps((await client.post(detect, headers=auth(lead))).json())
    assert first == {"create_project": "completed", "upload_run": "pending", "connect_jira": "completed",
                     "connect_telemetry": "skipped", "view_intelligence": "pending"}
    await save(sessions, TestRun(id=uuid.uuid4(), project_id=project.id, build_number="1", status="PASSED"))
    assert _steps((await client.post(detect, headers=auth(lead))).json())["upload_run"] == "completed"
    assert (await _row(sessions, project, "upload_run")).status == "completed"
    admin = await make_user(sessions, UserRole.ADMIN)
    fresh = _steps((await client.post(f"{ONBOARDING}/{other.id}/detect", headers=auth(admin))).json())
    assert (fresh["connect_telemetry"], fresh["upload_run"], fresh["view_intelligence"]) == (
        "completed", "completed", "pending")


async def test_a_detection_that_fails_saves_nothing_and_shows_an_empty_checklist(
    client, sessions, project, lead, monkeypatch,
):
    async def _broken(project_id, db):
        db.add(TenantOnboardingStatus(project_id=project_id, step_key="upload_run", status="completed"))
        await db.flush()
        raise RuntimeError("no such setting")

    monkeypatch.setattr(onboarding_router, "auto_detect_progress", _broken)
    monkeypatch.setattr(onboarding_router, "get_onboarding_status", _broken)
    for method, tail in (("POST", "detect"), ("GET", "status")):
        response = await client.request(method, f"{ONBOARDING}/{project.id}/{tail}", headers=auth(lead))
        assert (response.status_code, response.json()["steps"], response.json()["is_complete"]) == (200, [], False)
    assert await _row(sessions, project, "upload_run") is None


# -- usage events -----------------------------------------------------------------


async def _track(client, user, **body):
    return await client.post(f"{ONBOARDING}/track", json=body, headers=auth(user))


async def test_usage_is_filed_under_a_project_the_caller_is_in(client, sessions, project, lead):
    other = await make_project(sessions)
    assert (await _track(client, lead, event_name="opened", project_id=str(project.id), payload={"n": 1})).json() == {
        "status": "tracked"}
    assert (await _track(client, lead, event_name="opened", project_id="all")).status_code == 200
    assert (await _track(client, lead, event_name="spied", project_id=str(other.id))).status_code == 403
    await save(sessions, ProductUsageEvent(
        event_name="older", project_id=project.id, created_at=datetime(2026, 1, 1, tzinfo=timezone.utc)))

    admin = await make_user(sessions, UserRole.ADMIN)

    async def _events(query=""):
        response = await client.get(f"{ONBOARDING}/events{query}", headers=auth(admin))
        assert response.status_code == 200
        return [(e["event_name"], e["project_id"]) for e in response.json()]

    everything = await _events()
    assert sorted(everything[:2], key=str) == sorted([("opened", str(project.id)), ("opened", None)], key=str)
    assert everything[2:] == [("older", str(project.id))]
    assert len(await _events("?limit=1")) == 1
    assert await _events("?event_name=older") == [("older", str(project.id))]
    assert await _events(f"?project_id={other.id}") == []
    assert {name for name, _ in await _events(f"?project_id={project.id}")} == {"opened", "older"}
    assert (await client.get(f"{ONBOARDING}/events", headers=auth(lead))).status_code == 403


async def test_usage_that_cannot_be_read_is_an_empty_list():
    async with database() as bare:  # no usage table
        async with bare() as db:
            assert await onboarding_service.get_usage_events(db) == []


# -- readiness --------------------------------------------------------------------


async def test_test_impact_readiness_counts_one_projects_recent_ranges(client, sessions, project, lead):
    now, other = datetime.now(timezone.utc), await make_project(sessions)

    async def _range(owner, days_ago, path):
        await save(sessions, RunCommitRange(
            id=uuid.uuid4(), run_id=uuid.uuid4(), project_id=owner.id, source="github", base_source="previous_run",
            commits=[{"sha": "a" * 40, "files": [path]}], resolved_at=now - timedelta(days=days_ago),
            created_at=now))

    await _range(project, 1, "a.py")
    await _range(project, 5, "b.py")
    await _range(project, 60, "c.py")
    await _range(other, 1, "z.py")

    path = f"/api/v1/metrics/tia-readiness?project_id={project.id}"
    wide = (await client.get(path, headers=auth(lead))).json()
    narrow = (await client.get(f"{path}&days=30", headers=auth(lead))).json()

    assert (wide["project_id"], wide["available"]) == (str(project.id), False)
    assert (wide["usable_runs"], wide["distinct_paths"], narrow["usable_runs"]) == (3, 3, 2)


@pytest.mark.parametrize("report,service", [
    ("tia-readiness", "get_tia_readiness"), ("flaky-readiness", "get_flaky_readiness"),
    ("detection-timing", "measure_detection_timing")])
async def test_a_readiness_report_covers_only_the_callers_projects(
    client, sessions, project, lead, monkeypatch, report, service,
):
    async def _measure(_db, project_id, **window):
        return {"project_id": str(project_id), "available": True, "window": list(window.values())}

    monkeypatch.setattr(metrics, service, _measure)
    admin = await make_user(sessions, UserRole.ADMIN)
    outsider = await make_user(sessions, UserRole.QA_LEAD)
    await save(sessions, ProjectMember(
        user_id=outsider.id, project_id=(await make_project(sessions)).id, role="QA_LEAD"))

    async def _ask(user, project_id):
        return await client.get(f"/api/v1/metrics/{report}?project_id={project_id}&days=14", headers=auth(user))

    for user in (lead, admin):
        assert (await _ask(user, project.id)).json() == {
            "project_id": str(project.id), "available": True, "window": [14]}
    for user, project_id in ((outsider, project.id), (outsider, uuid.uuid4()), (lead, "all")):
        hidden = await _ask(user, project_id)
        assert (hidden.status_code, hidden.json()["available"]) == (200, False)
        assert hidden.json()["insufficient_data_reason"]
    assert (await _ask(admin, "all")).status_code == 422
