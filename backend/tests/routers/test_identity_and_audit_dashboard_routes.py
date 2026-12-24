"""``/api/v1/identity`` and ``/api/v1/audit-dashboard``: who signed in and who changed what, and who may read it."""
from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models.postgres import (
    AccessAuditLog,
    AIAnalysis,
    AppSetting,
    FederatedIdentity,
    IdentityEvent,
    NotificationLog,
    ReleaseDecision,
    SettingsAuditLog,
    SSOConfiguration,
    TestCase as CaseRow,
    TestCaseAuditLog as CaseAuditRow,
    TestRun as RunRow,
    UserRole,
)
from app.services import audit_dashboard_service, identity_retention_service as retention
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

IDENTITY, AUDIT = "/api/v1/identity", "/api/v1/audit-dashboard"
HOLDS = f"{IDENTITY}/retention/holds"
PERSON = uuid.UUID(int=7)


@pytest.fixture
async def sessions():
    async with database(RunRow, CaseRow, AIAnalysis, ReleaseDecision, NotificationLog, CaseAuditRow) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def admin(sessions):
    return auth(await make_user(sessions, UserRole.ADMIN))


@pytest.fixture
async def lead(sessions):
    return auth(await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions)))


def _ago(**span) -> datetime:
    return datetime.now(timezone.utc) - timedelta(**span)


# -- how long sign-ins are kept ----------------------------------------------------------------------------


async def test_holds_are_placed_and_released_one_by_one_with_a_reason_on_record(client, sessions, admin):
    first = await client.post(HOLDS, json={"reason": "case 7"}, headers=admin)
    second = await client.post(HOLDS, json={"reason": "case 8"}, headers=admin)
    assert (first.status_code, second.status_code) == (201, 201), first.text
    release = f"{HOLDS}/{first.json()['id']}/release"
    phrase = {"reason": "case 7 is closed", "confirmation": retention.RELEASE_CONFIRMATION}

    assert (await client.post(release, json={**phrase, "confirmation": "yes"}, headers=admin)).status_code == 422
    assert (await client.get(f"{IDENTITY}/retention/policy", headers=admin)).json()["active_hold_count"] == 2
    left = await client.post(release, json=phrase, headers=admin)

    assert left.status_code == 200 and [h["reason"] for h in left.json()["holds"]] == ["case 8"]
    assert (await client.get(f"{IDENTITY}/retention/policy", headers=admin)).json()["active_hold_count"] == 1
    again = await client.post(release, json=phrase, headers=admin)
    assert (again.status_code, again.json()["detail"]["code"]) == (404, "hold_not_found")
    async with sessions() as db:
        audited = (await db.execute(select(SettingsAuditLog.action, SettingsAuditLog.reason))).all()
    assert sorted(map(tuple, audited)) == [
        ("hold_placed", "case 7"), ("hold_placed", "case 8"), ("hold_released", "case 7 is closed")]


async def test_turning_expiry_off_is_kept_and_leaves_the_holds_alone(client, sessions, admin):
    await save(sessions, AppSetting(key=retention.POLICY_KEY, is_secret_backed=False, value={
        "enabled": True, "retention_days": 400, "approved_at": _ago(days=1).isoformat()}))
    await client.post(HOLDS, json={"reason": "case 7"}, headers=admin)

    answer = await client.post(f"{IDENTITY}/retention/disable", json={"reason": "new policy"}, headers=admin)

    stored = (await client.get(f"{IDENTITY}/retention/policy", headers=admin)).json()
    assert answer.json() == stored
    assert (stored["enabled"], stored["retention_days"], stored["active_hold_count"]) == (False, 400, 1)


async def test_an_unreadable_policy_is_reported_never_taken_for_the_default(client, sessions, admin):
    await save(sessions, AppSetting(key=retention.POLICY_KEY, value={"enabled": "perhaps"}, is_secret_backed=False))
    for path in ("policy", "preview"):
        response = await client.get(f"{IDENTITY}/retention/{path}", headers=admin)
        assert (response.status_code, response.json()["detail"]["code"]) == (409, "policy_unreadable")


# -- identity events and the state of a directory ----------------------------------------------------------------


@pytest.fixture
async def directory(sessions):
    """Two identity providers; the first has two people, sign-ins, a failure and a directory sync."""
    okta, other = [SSOConfiguration(id=uuid.uuid4(), display_name=name, provider_type="SAML", is_active=True)
                   for name in ("Okta", "Entra")]

    def _event(config, kind, *, success=True, person=None, **ago):
        return IdentityEvent(id=uuid.uuid4(), sso_config_id=config.id, event_type=kind, success=success,
                             user_id=person, created_at=_ago(**ago))

    await save(
        sessions, okta, other,
        *[FederatedIdentity(id=uuid.uuid4(), user_id=uuid.uuid4(), sso_config_id=c.id, external_id=f"x{n}")
          for n, c in enumerate((okta, okta, other))],
        _event(okta, "SSO_LOGIN", hours=30), _event(okta, "SSO_LOGIN", hours=2),
        _event(okta, "SSO_LOGIN", success=False, person=PERSON, hours=1), _event(okta, "SCIM_USER_UPDATED", hours=3),
        _event(other, "SSO_LOGIN", success=False, minutes=5), _event(other, "SCIM_USER_CREATED", minutes=4),
        _event(okta, "SSO_LOGIN", days=40))
    return okta, other


async def test_identity_events_are_filtered_by_kind_outcome_person_provider_and_age(client, directory, admin, lead):
    okta, _other = directory

    async def _found(**filters):
        body = (await client.get(f"{IDENTITY}/events", params=filters, headers=admin)).json()
        assert len(body["items"]) == min(body["total"], filters.get("page_size", 50))
        return body

    assert (await _found())["total"] == 6
    assert (await _found(days=90))["total"] == 7
    assert {e["event_type"] for e in (await _found(event_type="SCIM_USER_CREATED"))["items"]} == {"SCIM_USER_CREATED"}
    assert (await _found(success=False))["total"] == 2
    assert (await _found(success=False, sso_config_id=str(okta.id)))["total"] == 1
    assert [e["user_id"] for e in (await _found(user_id=str(PERSON)))["items"]] == [str(PERSON)]
    page = await _found(event_type="SSO_LOGIN", success=True, page_size=1)
    assert page["total"] == 2 and datetime.fromisoformat(page["items"][0]["created_at"]) > _ago(hours=3)
    assert (await client.get(f"{IDENTITY}/events", headers=lead)).status_code == 403


async def test_a_directorys_state_counts_that_directory_only(client, directory, admin, lead):
    okta, _other = directory
    url = f"{IDENTITY}/sync-status"

    one = (await client.get(url, params={"sso_config_id": str(okta.id)}, headers=admin)).json()
    everyone = (await client.get(url, headers=admin)).json()

    assert (one["sso_display_name"], one["total_federated_users"], one["recent_failures"]) == ("Okta", 2, 1)
    assert _ago(hours=3) < datetime.fromisoformat(one["last_sso_login_at"]) < _ago(hours=1)  # not the failed one
    assert datetime.fromisoformat(one["last_scim_sync_at"]) < _ago(hours=2)
    assert [e["event_type"] for e in one["recent_events"]] == ["SSO_LOGIN", "SSO_LOGIN", "SCIM_USER_UPDATED"]
    assert (everyone["sso_display_name"], everyone["total_federated_users"], everyone["recent_failures"]) == (None, 3, 2)
    assert len(everyone["recent_events"]) == 5
    assert (await client.get(url, headers=lead)).status_code == 403


# -- the audit dashboard -------------------------------------------------------------------------------------------


async def test_a_lead_filters_by_a_category_that_exists(client, lead, sessions):
    listed = {c["key"]: c["description"] for c in (await client.get(f"{AUDIT}/categories", headers=lead)).json()}
    assert set(listed) == set(audit_dashboard_service.AUDIT_CATEGORIES)
    assert all(" " in words for words in listed.values())  # a sentence for people, not the key again
    refused = await client.get(f"{AUDIT}/events", params={"category": "logins"}, headers=lead)
    assert refused.status_code == 400 and "test_management" in refused.json()["detail"]
    assert (await client.get(f"{AUDIT}/events", params={"category": "report"}, headers=lead)).json()["total"] == 0
    viewer = auth(await make_user(sessions, UserRole.VIEWER, await make_project(sessions)))
    assert (await client.get(f"{AUDIT}/categories", headers=viewer)).status_code == 403


async def _busy(sessions, project, *rates, **values):
    for rate in rates:
        run = RunRow(id=uuid.uuid4(), project_id=project.id, build_number="1", total_tests=10, pass_rate=rate,
                     status="PASSED" if rate == 100 else "FAILED", created_at=_ago(hours=5), **values)
        case = CaseRow(id=uuid.uuid4(), test_run_id=run.id, test_name="t", test_fingerprint="fp", status="FAILED")
        await save(sessions, run, case, AIAnalysis(id=uuid.uuid4(), test_case_id=case.id, created_at=_ago(hours=4)),
                   ReleaseDecision(id=uuid.uuid4(), test_run_id=run.id, recommendation="GO", created_at=_ago(hours=4)),
                   AccessAuditLog(id=uuid.uuid4(), project_id=project.id, action="grant", created_at=_ago(hours=4)))


async def test_a_projects_figures_hold_that_project_and_period_only(client, sessions, admin):
    ours, theirs = await make_project(sessions), await make_project(sessions)
    lead = auth(await make_user(sessions, UserRole.QA_LEAD, ours))
    await _busy(sessions, ours, 100, 50)
    await _busy(sessions, theirs, 0)
    await save(sessions, RunRow(id=uuid.uuid4(), project_id=ours.id, build_number="0", status="FAILED", total_tests=10,
                                pass_rate=0, created_at=_ago(days=8)))

    body = (await client.get(f"{AUDIT}/observability/{ours.id}", headers=lead)).json()

    assert (body["total_runs"], body["failed_runs"], body["total_tests"], body["avg_pass_rate"]) == (2, 1, 20, 75.0)
    assert (body["ai_analyses_count"], body["release_decisions_count"], body["audit_events_count"]) == (2, 2, 2)
    longer = (await client.get(f"{AUDIT}/observability/{ours.id}", params={"days": 30}, headers=lead)).json()
    assert (longer["total_runs"], longer["failed_runs"]) == (3, 2)
    assert (await client.get(f"{AUDIT}/observability/{theirs.id}", headers=lead)).status_code == 403


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "product bug: get_tenant_observability answers null for an average pass rate of 0, the value for 'no runs'"))
async def test_a_project_whose_every_test_failed_averages_zero(client, sessions, admin):
    project = await make_project(sessions)
    await _busy(sessions, project, 0, 0)
    body = (await client.get(f"{AUDIT}/observability/{project.id}", headers=admin)).json()
    assert (body["total_runs"], body["avg_pass_rate"]) == (2, 0.0)


async def test_an_administrator_exports_one_project_and_a_cut_export_says_so(client, sessions, admin, monkeypatch):
    ours, theirs = await make_project(sessions), await make_project(sessions)
    await save(sessions, *[
        AccessAuditLog(id=uuid.uuid4(), project_id=project.id, action=action, actor_name=name, created_at=_ago(days=day),
                       after_value={"role": "QA_LEAD"})
        for project, action, name, day in (
            (ours, "member_added", "=cmd", 1), (ours, "member_removed", "ana", 2), (ours, "role_changed", "bo", 3),
            (theirs, "member_added", "eve", 1), (ours, "member_added", "old", 40))])
    query = {"project_id": str(ours.id), "category": "access"}

    whole = await client.get(f"{AUDIT}/export", params=query, headers=admin)
    monkeypatch.setattr(audit_dashboard_service, "EXPORT_MAX_ROWS", 2)
    cut = await client.get(f"{AUDIT}/export", params=query, headers=admin)

    def _headers(response):
        return tuple(response.headers[f"X-Audit-Export-{name}"] for name in ("Rows", "Total", "Truncated"))

    assert (_headers(whole), _headers(cut)) == (("3", "3", "false"), ("2", "3", "true"))
    assert "audit-export-30d.csv" in whole.headers["Content-Disposition"]
    rows = list(csv.DictReader(io.StringIO(whole.text)))
    assert [(r["action"], r["actor_name"]) for r in rows] == [
        ("member_added", "'=cmd"), ("member_removed", "ana"), ("role_changed", "bo")]
    assert "2 of 3 events exported" in cut.text.splitlines()[-1]


async def test_the_audit_export_is_an_administrators(client, sessions, lead):
    assert (await client.get(f"{AUDIT}/export", headers=lead)).status_code == 403
