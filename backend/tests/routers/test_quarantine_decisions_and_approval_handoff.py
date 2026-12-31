"""A quarantine is decided by a lead directly, or by an approval a person gave in another browser session."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.postgres import (
    Defect,
    FlakyQuarantineRequest,
    McpWriteApproval,
    MfaRecoveryCode,
    SettingsAuditLog,
    UserRole,
)
from app.services import cache_service, mfa_service, notification_transitions
from app.services.mcp_write_approval_service import EXECUTION_HEADER
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

QUARANTINE = "/api/v1/quarantine"
APPROVALS = "/api/v1/mcp/write-approvals"
RECOVERY = "abcde-fghjk"


@pytest.fixture
async def sessions():
    async with database(FlakyQuarantineRequest, McpWriteApproval, Defect) as maker:
        yield maker


@pytest.fixture
def announced(monkeypatch):
    sent: list = []

    async def _dispatch(project_id, _event, tests):
        sent.append((project_id, [t["test_name"] for t in tests]))

    async def _bump(_project_id):
        return None

    monkeypatch.setattr(notification_transitions, "dispatch_quarantine_transitions", _dispatch)
    monkeypatch.setattr(cache_service, "bump_analytics_epoch", _bump)
    return sent


@pytest.fixture
async def client(sessions, announced, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions)


@pytest.fixture
async def lead(sessions, project):
    return await make_user(sessions, UserRole.QA_LEAD, project)


@pytest.fixture
async def reviewer(sessions, project):
    user = await make_user(sessions, UserRole.QA_LEAD, project, mfa_enabled=True)
    code = mfa_service.hash_token(mfa_service.normalize_recovery_code(RECOVERY))
    await save(sessions, MfaRecoveryCode(user_id=user.id, code_hash=code))
    return user


async def _request(sessions, project, status="QUARANTINED", **values) -> FlakyQuarantineRequest:
    now = datetime.now(timezone.utc)
    return await save(sessions, FlakyQuarantineRequest(**{
        "id": uuid.uuid4(), "project_id": project.id, "test_fingerprint": uuid.uuid4().hex, "test_name": "pays",
        "status": status, "detected_at": now, "created_at": now, "updated_at": now, **values}))


async def _stored(sessions, model, row_id):
    async with sessions() as db:
        return await db.get(model, row_id)


# -- reading and deciding directly ------------------------------------------------


async def test_a_request_is_shown_with_its_owner_and_defect(client, sessions, project, lead):
    owner = await make_user(sessions, UserRole.QA_ENGINEER, project, full_name="Olive Owner")
    defect = await save(sessions, Defect(
        id=uuid.uuid4(), project_id=project.id, jira_ticket_id="PAY-7", jira_status="Done",
        external_status_conflict=True))
    row = await _request(sessions, project, owner_user_id=owner.id, defect_id=defect.id, proposed_by_user_id=lead.id)
    viewer = await make_user(sessions, UserRole.VIEWER, project)
    response = await client.get(f"{QUARANTINE}/{row.id}", headers=auth(viewer))
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["owner_name"], body["defect_jira_key"]) == ("Olive Owner", "PAY-7")
    assert (body["defect_external_status"], body["defect_external_status_conflict"]) == ("Done", True)
    assert body["proposed_by_name"] == (lead.full_name or lead.username)


@pytest.mark.parametrize("verb,before,after", [
    ("reject", "PROPOSED", "REJECTED"), ("reject", "DETECTED", "REJECTED"),
    ("release", "QUARANTINED", "RELEASED"), ("release", "RECHECK_SCHEDULED", "RELEASED"),
])
async def test_a_lead_decides_once_and_the_decision_is_audited(
    client, sessions, project, lead, announced, verb, before, after,
):
    row = await _request(sessions, project, before)
    path = f"{QUARANTINE}/{row.id}/{verb}"
    first = await client.post(path, json={"notes": "root cause fixed"}, headers=auth(lead))
    again = await client.post(path, json={}, headers=auth(lead))
    assert (first.status_code, first.json()["status"], again.status_code) == (200, after, 409), first.text
    stored = await _stored(sessions, FlakyQuarantineRequest, row.id)
    assert (stored.status, stored.reviewer_notes) == (after, "root cause fixed")
    assert stored.rejected_by_user_id == (lead.id if verb == "reject" else None)
    assert announced == ([(project.id, ["pays"])] if verb == "release" else [])
    async with sessions() as db:
        [entry] = (await db.execute(select(SettingsAuditLog))).scalars().all()
    assert (entry.action, entry.actor_id) == (verb, lead.id)
    assert entry.setting_key == f"flaky_quarantine:{project.id}:{row.id}"


@pytest.mark.parametrize("verb,state", [("reject", "QUARANTINED"), ("release", "PROPOSED")])
async def test_a_decision_that_does_not_fit_the_state_changes_nothing(client, sessions, project, lead, verb, state):
    row = await _request(sessions, project, state)
    assert (await client.post(f"{QUARANTINE}/{row.id}/{verb}", json={}, headers=auth(lead))).status_code == 409
    assert (await _stored(sessions, FlakyQuarantineRequest, row.id)).status == state


async def test_only_a_lead_of_the_project_decides(client, sessions, project, lead):
    row = await _request(sessions, project)
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    engineer = await make_user(sessions, UserRole.QA_ENGINEER, project)
    assert (await client.get(f"{QUARANTINE}/{row.id}", headers=auth(outsider))).status_code == 403
    for verb in ("reject", "release"):
        for user in (outsider, engineer):
            refused = await client.post(f"{QUARANTINE}/{row.id}/{verb}", json={}, headers=auth(user))
            assert refused.status_code == 403
        unknown = await client.post(f"{QUARANTINE}/{uuid.uuid4()}/{verb}", json={}, headers=auth(lead))
        assert unknown.status_code == 404
    assert (await client.get(f"{QUARANTINE}/{uuid.uuid4()}", headers=auth(lead))).status_code == 404
    assert (await _stored(sessions, FlakyQuarantineRequest, row.id)).status == "QUARANTINED"


# -- the approval handoff ---------------------------------------------------------


async def _propose(client, session, action, arguments):
    response = await client.post(APPROVALS, json={"action": action, "arguments": arguments}, headers=session)
    assert response.status_code == 200, response.text
    return response.json()


async def _approved(client, session, reviewer, action, arguments) -> str:
    """Propose, approve in the reviewer's own browser, and consume the receipt."""
    proposal = await _propose(client, session, action, arguments)
    path = f"{APPROVALS}/{proposal['approval_id']}"
    decided = await client.post(
        f"{path}/decision", json={"decision": "approved", "recovery_code": RECOVERY}, headers=auth(reviewer))
    assert decided.status_code == 200, decided.text
    receipt = (await client.get(path, headers=session)).json()["receipt"]
    consumed = await client.post(
        f"{path}/consume", json={"action": action, "arguments": arguments, "receipt": receipt}, headers=session)
    assert (consumed.status_code, consumed.json().get("status")) == (200, "consumed"), consumed.text
    replayed = await client.post(
        f"{path}/consume", json={"action": action, "arguments": arguments, "receipt": receipt}, headers=session)
    assert (replayed.status_code, replayed.json()["detail"]["code"]) == (409, "approval_replayed")
    return proposal["approval_id"]


def _batch(project, *rows):
    return {"project_id": str(project.id), "candidates": [
        {"request_id": str(r.id), "test_name": r.test_name, "fingerprint": r.test_fingerprint, "status": r.status,
         "consecutive_passes": r.consecutive_passes} for r in rows]}


async def test_an_approved_batch_is_released_once(client, sessions, project, lead, reviewer, announced):
    rows = [await _request(sessions, project, ready_to_promote=True, consecutive_passes=9, test_name=n)
            for n in ("one", "two")]
    session, body = auth(lead), _batch(project, *rows)
    approval = await _approved(client, session, reviewer, "quarantine.promote", body)
    headers = {**session, EXECUTION_HEADER: approval}

    first = await client.post(f"{QUARANTINE}/promote-ready", json=body, headers=headers)
    again = await client.post(f"{QUARANTINE}/promote-ready", json=body, headers=headers)

    assert first.status_code == 200, first.text
    assert first.json()["released_count"] == 2
    assert {r["status"] for r in first.json()["results"]} == {"RELEASED"}
    assert (again.status_code, again.json()["detail"]["code"]) == (409, "approval_replayed")
    for row in rows:
        stored = await _stored(sessions, FlakyQuarantineRequest, row.id)
        assert (stored.status, stored.ready_to_promote) == ("RELEASED", False)
    assert announced == [(project.id, ["one", "two"])]
    approval_row = await _stored(sessions, McpWriteApproval, uuid.UUID(approval))
    assert (approval_row.status, approval_row.arguments) == ("executed", {})


async def test_a_batch_that_was_not_the_approved_one_is_refused(client, sessions, project, lead, reviewer):
    row, extra = [await _request(sessions, project, ready_to_promote=True, consecutive_passes=9) for _ in range(2)]
    session, body = auth(lead), _batch(project, row)
    approval = await _approved(client, session, reviewer, "quarantine.promote", body)
    wider = await client.post(f"{QUARANTINE}/promote-ready", json=_batch(project, row, extra),
                              headers={**session, EXECUTION_HEADER: approval})
    assert (wider.status_code, wider.json()["detail"]["code"]) == (409, "approval_arguments_mismatch")
    assert (await client.post(f"{QUARANTINE}/promote-ready", json=body, headers=session)).status_code == 422
    unknown = await client.post(f"{QUARANTINE}/promote-ready", json=body,
                                headers={**session, EXECUTION_HEADER: str(uuid.uuid4())})
    assert unknown.status_code == 404
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    foreign = await client.post(f"{QUARANTINE}/promote-ready", json=body,
                                headers={**auth(outsider), EXECUTION_HEADER: approval})
    assert foreign.status_code == 403
    assert (await _stored(sessions, FlakyQuarantineRequest, row.id)).status == "QUARANTINED"


@pytest.mark.parametrize("verb,state,word", [("release", "QUARANTINED", "reason"), ("reject", "PROPOSED", "notes")])
async def test_an_approved_decision_runs_only_as_it_was_approved(
    client, sessions, project, lead, reviewer, verb, state, word,
):
    row, session = await _request(sessions, project, state), auth(lead)
    approval = await _approved(
        client, session, reviewer, f"quarantine.{verb}", {"request_id": str(row.id), word: "agreed"})
    headers, path = {**session, EXECUTION_HEADER: approval}, f"{QUARANTINE}/{row.id}/{verb}"
    changed = await client.post(path, json={"notes": "something else"}, headers=headers)
    assert (changed.status_code, changed.json()["detail"]["code"]) == (409, "approval_arguments_mismatch")
    assert (await _stored(sessions, FlakyQuarantineRequest, row.id)).status == state
    assert (await client.post(path, json={"notes": "agreed"}, headers=headers)).status_code == 200


async def test_a_wrong_code_is_counted_and_leaves_the_proposal_open(client, sessions, project, lead, reviewer):
    row = await _request(sessions, project)
    proposal = await _propose(client, auth(lead), "quarantine.release", {"request_id": str(row.id)})
    path = f"{APPROVALS}/{proposal['approval_id']}/decision"
    before = (await _stored(sessions, type(reviewer), reviewer.id)).failed_login_attempts or 0
    wrong = await client.post(path, json={"decision": "approved", "recovery_code": "zzzzz-zzzzz"},
                              headers=auth(reviewer))
    assert (wrong.status_code, wrong.json()["detail"]["code"]) == (422, "approval_factor_invalid")
    assert (await _stored(sessions, type(reviewer), reviewer.id)).failed_login_attempts == before + 1
    assert (await _stored(sessions, McpWriteApproval, uuid.UUID(proposal["approval_id"]))).status == "pending"
    absent = await client.post(path, json={"decision": "approved"}, headers=auth(reviewer))
    assert (absent.status_code, absent.json()["detail"]["code"]) == (422, "approval_factor_required")


async def test_a_proposal_is_reviewed_elsewhere_by_someone_who_may(client, sessions, project, lead, reviewer):
    row, session = await _request(sessions, project), auth(lead)
    proposal = await _propose(client, session, "quarantine.release", {"request_id": str(row.id)})
    assert "arguments" not in proposal and proposal["review_url"].endswith(proposal["approval_id"])
    path = f"{APPROVALS}/{proposal['approval_id']}"
    shown = (await client.get(f"{path}/review", headers=auth(reviewer))).json()
    assert shown["arguments"] == {"request_id": str(row.id)}
    same = await client.get(f"{path}/review", headers=session)
    assert (same.status_code, same.json()["detail"]["code"]) == (403, "independent_browser_session_required")
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    assert (await client.get(f"{path}/review", headers=auth(outsider))).status_code == 403
    assert (await client.get(path, headers=auth(reviewer))).status_code == 404
    rejected = await client.post(f"{path}/decision", json={"decision": "rejected"}, headers=auth(reviewer))
    assert rejected.json()["status"] == "rejected"
    late = await client.post(f"{path}/decision", json={"decision": "rejected"}, headers=auth(reviewer))
    assert (late.status_code, late.json()["detail"]["code"]) == (409, "approval_already_decided")
    failed = await client.post(f"{path}/execution", json={"succeeded": True}, headers=session)
    assert (failed.status_code, failed.json()["detail"]["code"]) == (409, "approval_execution_unconfirmed")


async def test_an_expired_proposal_is_410_and_a_proposal_needs_the_role(client, sessions, project, lead, reviewer):
    row = await _request(sessions, project)
    engineer = await make_user(sessions, UserRole.QA_ENGINEER, project)
    refused = await client.post(APPROVALS, headers=auth(engineer), json={
        "action": "quarantine.release", "arguments": {"request_id": str(row.id)}})
    assert (refused.status_code, refused.json()["detail"]["code"]) == (403, "action_not_authorized")
    proposal = await _propose(client, auth(lead), "quarantine.release", {"request_id": str(row.id)})
    async with sessions() as db:
        stored = await db.get(McpWriteApproval, uuid.UUID(proposal["approval_id"]))
        stored.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        await db.commit()
    late = await client.post(f"{APPROVALS}/{proposal['approval_id']}/decision", headers=auth(reviewer),
                             json={"decision": "approved", "recovery_code": RECOVERY})
    assert (late.status_code, late.json()["detail"]["code"]) == (410, "approval_expired")


# -- issue 984: the review in words, and the two time limits ----------------------


async def test_the_review_reads_in_words_with_names_who_asked_and_the_time_left(
    client, sessions, project, lead, reviewer,
):
    row = await _request(sessions, project, "PROPOSED", test_name="checkout_total_is_rounded")
    proposal = await _propose(client, auth(lead), "quarantine.approve", {
        "request_id": str(row.id), "quarantine_duration_days": 14, "notes": "Flaky since Tuesday"})
    path = f"{APPROVALS}/{proposal['approval_id']}"

    response = await client.get(f"{path}/review", headers=auth(reviewer))
    assert response.status_code == 200, response.text
    shown = response.json()
    assert shown["summary"] == f"Quarantine test checkout_total_is_rounded in project {project.name} for 14 days"
    assert (shown["project_name"], shown["target"], shown["target_kind"]) == (
        project.name, "checkout_total_is_rounded", "Test")
    assert {"field": "Status", "before": "Proposed", "after": "Quarantined"} in shown["changes"]
    assert {"field": "Notes", "before": None, "after": "Flaky since Tuesday"} in shown["changes"]
    assert shown["requested_by"]["name"] == (lead.full_name or lead.username)
    assert shown["requested_by"]["username"] == lead.username
    assert shown["requested_by"]["via"] == "its own sign-in to TestLookup"
    assert shown["requested_at"]
    # The limit comes from the server: five minutes to approve, ten for the assistant afterwards.
    assert (shown["approve_window_seconds"], shown["carry_out_window_seconds"]) == (300, 600)
    assert 290 <= shown["seconds_left"] <= 300
    # The raw values stay available for the page's "Show raw data".
    assert shown["arguments"]["request_id"] == str(row.id) and shown["argument_digest"]

    # Someone who may not review it gets none of this.
    outsider = await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))
    refused = await client.get(f"{path}/review", headers=auth(outsider))
    assert refused.status_code == 403 and "checkout_total_is_rounded" not in refused.text


async def test_an_approval_starts_the_assistants_own_ten_minutes(client, sessions, project, lead, reviewer):
    row, session = await _request(sessions, project), auth(lead)
    arguments = {"request_id": str(row.id), "reason": "Stable again"}
    proposal = await _propose(client, session, "quarantine.release", arguments)
    approval_id = uuid.UUID(proposal["approval_id"])
    path = f"{APPROVALS}/{approval_id}"
    # The person approves with five seconds of the five minutes left.
    async with sessions() as db:
        stored = await db.get(McpWriteApproval, approval_id)
        stored.expires_at = datetime.now(timezone.utc) + timedelta(seconds=5)
        await db.commit()

    decided = await client.post(
        f"{path}/decision", json={"decision": "approved", "recovery_code": RECOVERY}, headers=auth(reviewer))
    assert decided.status_code == 200, decided.text
    body = decided.json()
    assert body["status"] == "approved" and body["carry_out_window_seconds"] == 600
    assert 590 <= body["seconds_left"] <= 600
    stored = await _stored(sessions, McpWriteApproval, approval_id)
    assert timedelta(minutes=9, seconds=50) < stored.expires_at - datetime.now(timezone.utc) <= timedelta(minutes=10)

    # The assistant's repeated call works on the new deadline, and its receipt covers it.
    status = (await client.get(path, headers=session)).json()
    assert status["status"] == "approved" and status["expires_at"] == body["expires_at"]
    consumed = await client.post(
        f"{path}/consume", json={"action": "quarantine.release", "arguments": arguments, "receipt": status["receipt"]},
        headers=session)
    assert (consumed.status_code, consumed.json().get("status")) == (200, "consumed"), consumed.text

    # After the carry-out window the guarded write is refused and nothing changes.
    async with sessions() as db:
        stored = await db.get(McpWriteApproval, approval_id)
        stored.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await db.commit()
    late = await client.post(
        f"{QUARANTINE}/{row.id}/release", json={"notes": "Stable again"}, headers={**session, EXECUTION_HEADER: str(approval_id)})
    assert (late.status_code, late.json()["detail"]["code"]) == (410, "approval_expired")
    assert (await _stored(sessions, FlakyQuarantineRequest, row.id)).status == "QUARANTINED"
