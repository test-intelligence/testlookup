"""``/api/v1/release-gate-policies``: reading, drafting, publishing and simulating the rules of a release gate."""
from __future__ import annotations

import contextlib
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.exceptions import ResponseValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.models.postgres import (
    Defect,
    ProjectActivityEvent,
    ReleaseDecision,
    ReleaseGateDecision,
    ReleaseGatePolicy,
    TestRun,
    UserRole,
)
from app.models.schemas import PolicyDocument
from app.routers import release_gate_policies
from tests.agents.agent_sqlite import accept_str_uuids
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

URL = "/api/v1/release-gate-policies"
DAY = datetime(2026, 6, 1, tzinfo=timezone.utc)
FLAKY = {"id": "fl", "name": "Flaky limit", "type": "flaky_recurrence", "params": {"max_flaky_count": 3}}


@pytest.fixture
async def sessions(monkeypatch):
    accept_str_uuids(monkeypatch)
    async with database(ReleaseGatePolicy, ReleaseDecision, ReleaseGateDecision, TestRun, Defect) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def admin(sessions):
    return await make_user(sessions, UserRole.ADMIN)


@pytest.fixture
async def lead(sessions, project):
    return await make_user(sessions, UserRole.QA_LEAD, project)


async def _policy(sessions, project, version=1, **values):
    return await save(sessions, ReleaseGatePolicy(**{
        "id": uuid.uuid4(), "project_id": getattr(project, "id", None), "version": version, "name": f"Gate {version}",
        "rules": PolicyDocument().model_dump(), "is_draft": True, "is_active": False, "created_by": uuid.uuid4(),
        "created_at": DAY + timedelta(days=version), **values}))


LIVE = {"is_draft": False, "is_active": True}


async def _stored(sessions):
    async with sessions() as db:
        rows = (await db.execute(select(ReleaseGatePolicy).order_by(ReleaseGatePolicy.version))).scalars().all()
        return [(row.name, row.is_draft, row.is_active, row.rules) for row in rows]


async def _events(sessions):
    async with sessions() as db:
        rows = (await db.execute(select(ProjectActivityEvent).order_by(text("rowid")))).scalars().all()
        return [(row.event_type, row.entity_label, (row.context or {}).get("changed")) for row in rows]


async def _names(client, user, **params):
    listed = await client.get(URL, headers=auth(user), params=params)
    assert listed.status_code == 200, listed.text
    return [row["name"] for row in listed.json()]


# -- reading ----------------------------------------------------------------------


async def test_the_list_is_narrowed_to_a_project_and_to_what_is_in_force(client, sessions, project, admin, lead):
    other = await make_project(sessions)
    await _policy(sessions, None, 1, name="Default", **LIVE)
    await _policy(sessions, project, 1, name="First", **LIVE)
    await _policy(sessions, project, 2, name="Next")
    await _policy(sessions, other, 3, name="Theirs", **LIVE)
    assert await _names(client, lead, project_id=str(project.id)) == ["Next", "First"]
    assert await _names(client, lead, project_id=str(project.id), is_active=True) == ["First"]
    assert await _names(client, lead, project_id=str(project.id), is_active=False) == ["Next"]
    assert set(await _names(client, lead, is_active=True)) == {"Default", "First"}
    assert set(await _names(client, admin, is_active=True)) == {"Default", "First", "Theirs"}
    refused = await client.get(URL, headers=auth(lead), params={"project_id": str(other.id)})
    assert refused.status_code == 403


async def test_the_policy_in_force_is_the_projects_own_else_the_default(client, sessions, project, lead):
    async def in_force():
        shown = await client.get(f"{URL}/effective/{project.id}", headers=auth(lead))
        assert shown.status_code == 200, shown.text
        return (shown.json() or {}).get("name")

    await _policy(sessions, project, 1, name="Still a draft")
    assert await in_force() is None
    await _policy(sessions, None, 1, name="Default", **LIVE)
    assert await in_force() == "Default"
    await _policy(sessions, project, 2, name="Own", **LIVE)
    assert await in_force() == "Own"
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    assert (await client.get(f"{URL}/effective/{project.id}", headers=auth(outsider))).status_code == 403


async def test_a_projects_policy_is_for_its_members_and_the_default_for_everyone(client, sessions, project, lead):
    own = await _policy(sessions, project, name="Own")
    default = await _policy(sessions, None, name="Default")
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))

    async def read(user, policy_id):
        answer = await client.get(f"{URL}/{policy_id}", headers=auth(user))
        return answer.status_code, answer.json().get("name")

    assert await read(lead, own.id) == (200, "Own")
    assert (await read(outsider, own.id))[0] == 403
    assert await read(outsider, default.id) == (200, "Default")
    assert (await read(lead, uuid.uuid4()))[0] == 404
    assert (await client.get(f"{URL}/{own.id}")).status_code == 401


# -- writing ----------------------------------------------------------------------


async def test_a_policy_is_drafted_edited_published_and_replaced(client, sessions, project, admin, lead):
    headers = auth(admin)
    first = await client.post(URL, headers=headers, json={"project_id": str(project.id), "name": "Launch"})
    assert (first.status_code, first.json()["version"], first.json()["is_draft"]) == (201, 1, True), first.text
    path = f"{URL}/{first.json()['id']}"
    edited = await client.patch(path, headers=headers, json={"name": "Launch gate", "rules": {"rules": [FLAKY]}})
    assert edited.status_code == 200, edited.text
    rules = edited.json()["rules"]
    assert rules["rules"][0]["enabled"] is True and rules["thresholds"] == PolicyDocument().thresholds.model_dump()
    assert (await client.patch(path, headers=headers, json={"name": "Launch gate"})).status_code == 200  # no change
    published = await client.post(f"{path}/publish", headers=headers)
    assert (published.status_code, published.json()["is_active"], published.json()["activated_by"]) == (
        200, True, str(admin.id))

    # In force: it can no longer be edited, published again or deleted.
    for method, url, body in (("PATCH", path, {"name": "Late edit"}), ("POST", f"{path}/publish", None),
                              ("DELETE", path, None)):
        assert (await client.request(method, url, headers=headers, json=body)).status_code == 409, method

    second = await client.post(URL, headers=headers, json={"project_id": str(project.id), "name": "Stricter"})
    assert second.json()["version"] == 2
    assert (await client.post(f"{URL}/{second.json()['id']}/publish", headers=headers)).status_code == 200
    assert [row[:3] for row in await _stored(sessions)] == [("Launch gate", False, False), ("Stricter", False, True)]
    off = await client.post(f"{URL}/{second.json()['id']}/deactivate", headers=headers)
    assert (off.status_code, off.json()["is_active"]) == (200, False)
    assert (await client.get(f"{URL}/effective/{project.id}", headers=auth(lead))).json() is None
    assert await _events(sessions) == [
        ("policy.created", "Launch v1", None), ("policy.updated", "Launch gate v1", "name, rules"),
        ("policy.activated", "Launch gate v1", None), ("policy.created", "Stricter v2", None),
        ("policy.activated", "Stricter v2", None), ("policy.updated", "Stricter v2", "deactivated")]


def _weights(**values):
    return {"dimension_weights": {**PolicyDocument().dimension_weights.model_dump(), **values}}


@pytest.mark.parametrize("rules,said", [
    ({"thresholds": {"go_threshold": 60, "no_go_threshold": 55}}, "go_threshold must be less than"),
    ({"thresholds": {"go_threshold": 55, "no_go_threshold": 55}}, "go_threshold must be less than"),
    (_weights(user_impact=0.5), "must sum to 1.0 (got 1.2500)"),
    (_weights(user_impact=0.23), "must sum to 1.0 (got 0.9800)"),
    ({"rules": [{**FLAKY, "type": "moon_phase"}]}, "Unknown rule type 'moon_phase'"),
    ({"rules": [{**FLAKY, "type": "dimension_ceiling", "params": {"dimension": "mood"}}]}, "unknown dimension 'mood'"),
    ({"rules": [{**FLAKY, "type": "dimension_ceiling"}]}, "unknown dimension 'None'"),
])
async def test_rules_that_make_no_sense_are_refused(client, sessions, project, admin, rules, said):
    draft = await _policy(sessions, project)
    before = await _stored(sessions)
    for method, url, body in (("POST", URL, {"project_id": str(project.id), "name": "Odd", "rules": rules}),
                              ("PATCH", f"{URL}/{draft.id}", {"name": "Odd", "rules": rules})):
        refused = await client.request(method, url, headers=auth(admin), json=body)
        assert refused.status_code == 422 and said in refused.json()["detail"], refused.text
    assert await _stored(sessions) == before and await _events(sessions) == []


async def test_weights_may_be_rounded(client, sessions, project, admin):
    answer = await client.post(URL, headers=auth(admin), json={
        "project_id": str(project.id), "name": "Rounded", "rules": _weights(user_impact=0.255)})
    assert answer.status_code == 201, answer.text


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "BUG: app/routers/release_gate_policies.py _validate_policy_document does not check pass_rate_bands; the schema "
    "says its edges must be strictly increasing, and only the web editor checks it"))
@pytest.mark.parametrize("bands", [
    {"orange_min": 90, "yellow_min": 95, "green_min": 50}, {"orange_min": 95, "yellow_min": 95, "green_min": 99}])
async def test_pass_rate_bands_out_of_order_are_refused(client, sessions, project, admin, bands):
    answer = await client.post(URL, headers=auth(admin), json={
        "project_id": str(project.id), "name": "Upside down", "rules": {"pass_rate_bands": bands}})
    assert answer.status_code == 422
    assert await _stored(sessions) == []


@pytest.mark.xfail(strict=True, raises=IntegrityError, reason=(
    "BUG: app/routers/release_gate_policies.py update_policy copies a null name onto a column that takes none: "
    "a 500 instead of a refusal"))
async def test_a_draft_cannot_lose_its_name(client, sessions, project, admin):
    draft = await _policy(sessions, project)
    assert (await client.patch(f"{URL}/{draft.id}", headers=auth(admin), json={"name": None})).status_code == 422


@pytest.mark.xfail(strict=True, raises=ResponseValidationError, reason=(
    "BUG: app/routers/release_gate_policies.py update_policy stores null rules (JSON null) and answers 500; from "
    "then on every list that holds the draft is a 500 too"))
async def test_a_draft_cannot_lose_its_rules(client, sessions, project, admin):
    draft = await _policy(sessions, project)
    before = await _stored(sessions)
    with contextlib.suppress(ResponseValidationError):
        await client.patch(f"{URL}/{draft.id}", headers=auth(admin), json={"rules": None})
    assert await _names(client, admin) == ["Gate 1"]
    assert await _stored(sessions) == before


async def test_writes_are_for_administrators_and_need_a_policy_that_exists(client, sessions, project, admin, lead):
    draft = await _policy(sessions, project)
    before = await _stored(sessions)

    def calls(policy_id):
        return (("PATCH", f"{URL}/{policy_id}", {"name": "Mine"}), ("POST", f"{URL}/{policy_id}/publish", None),
                ("POST", f"{URL}/{policy_id}/deactivate", None), ("DELETE", f"{URL}/{policy_id}", None))

    for method, url, body in calls(uuid.uuid4()):
        missing = await client.request(method, url, headers=auth(admin), json=body)
        assert (missing.status_code, missing.json()["detail"]) == (404, "Policy not found"), url
    simulation = {"run_id": str(uuid.uuid4()), "policy_document": {}}
    for method, url, body in (*calls(draft.id), ("POST", URL, {"project_id": str(project.id), "name": "Mine"}),
                              ("POST", f"{URL}/simulate", simulation)):
        assert (await client.request(method, url, headers=auth(lead), json=body)).status_code == 403, url
    assert await _stored(sessions) == before and await _events(sessions) == []
    assert (await client.delete(f"{URL}/{draft.id}", headers=auth(admin))).status_code == 204
    assert await _stored(sessions) == []


@pytest.mark.parametrize("method, tail, answered", [
    ("POST", "/publish", (409, release_gate_policies.ALREADY_PUBLISHED_DETAIL)), ("DELETE", "", (404, "Policy not found")),
])
async def test_the_second_of_two_administrators_is_told_the_draft_is_gone(
        client, sessions, project, admin, monkeypatch, method, tail, answered):
    """The other one's change is committed while this request waits for the lock of the project's policies."""
    draft = await _policy(sessions, project)

    async def _wait(db, _project_id):
        await db.commit()  # SQLite would go on reading the old rows
        async with sessions() as other:
            row = await other.get(ReleaseGatePolicy, draft.id)
            if method == "DELETE":
                await other.delete(row)
            else:
                row.is_draft, row.is_active = False, True
            await other.commit()

    monkeypatch.setattr(release_gate_policies, "_lock_scope", _wait)
    late = await client.request(method, f"{URL}/{draft.id}{tail}", headers=auth(admin))
    assert (late.status_code, late.json()["detail"]) == answered
    assert await _events(sessions) == []


# -- simulating -------------------------------------------------------------------


async def test_a_simulation_says_what_would_change_and_why(client, sessions, project, admin):
    async def simulate(run, document):
        return await client.post(f"{URL}/simulate", headers=auth(admin), json={
            "run_id": str(getattr(run, "id", run)), "policy_document": document})

    run = await save(sessions, TestRun(
        id=uuid.uuid4(), project_id=project.id, build_number="41", status="PASSED", pass_rate=99.5))
    for target, said in ((uuid.uuid4(), "Test run not found"), (run, "No release decision found for this run.")):
        missing = await simulate(target, {})
        assert missing.status_code == 404 and missing.json()["detail"].startswith(said)

    await save(sessions, ReleaseDecision(
        id=uuid.uuid4(), test_run_id=run.id, recommendation="GO", risk_score=5, composite_risk=5.0, dimension_scores={},
        input_snapshot={"policy_context": {"open_defects": 4, "flaky_count": 0}}))
    same = await simulate(run, {})
    assert same.status_code == 200, same.text
    assert same.json()["simulated_recommendation"] == "GO"
    assert same.json()["diff_summary"].startswith("No change: recommendation stays GO (composite 5.0")

    limit = {"id": "od", "name": "Open defects", "type": "open_defect_limit",
             "params": {"max_open_defects": 3, "action": "BLOCK"}}
    blocked = (await simulate(run, {"rules": [limit]})).json()
    assert (blocked["original_recommendation"], blocked["simulated_recommendation"]) == ("GO", "NO_GO")
    assert blocked["diff_summary"].endswith("due to rule(s): 'Open defects'")

    # One open critical defect: the default hard cap allows none.
    await save(sessions, Defect(id=uuid.uuid4(), project_id=project.id, title="Payments down", severity="CRITICAL",
                                resolution_status="OPEN"))
    capped = (await simulate(run, {})).json()
    assert (capped["simulated_recommendation"], capped["release_readiness_band"]) == ("NO_GO", "red")
    assert capped["diff_summary"].endswith("; pass-rate band red (caps: p0_defects:1>0)")
    assert await _stored(sessions) == [] and await _events(sessions) == []  # nothing is saved by looking
