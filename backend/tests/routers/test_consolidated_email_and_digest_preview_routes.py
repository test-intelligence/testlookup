"""Quality reports by email: the consolidated report a person asks for, and the preview of a project's digest.

A report is reported as sent only when the relay took it, and one that the relay did take is never asked for again. A
preview shows the figures of the one project it was asked for.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError

from app.models.postgres import (
    EmailReportPreference,
    EmailReportRolePolicy,
    FailureCluster,
    Project,
    ProjectActivityEvent,
    Release,
    ReleaseDecision,
    ReleaseGateDecision,
    TestCase as CaseRow,
    TestRun as RunRow,
    UserRole,
)
from app.routers import consolidated_reports
from app.routers.reports import EMAIL_NOT_CONFIGURED
from app.services.notification import egress, email_service
from tests.routers.deployed_app import deployed_app
from tests.routers.router_app import auth, database, make_project, make_user, save

EMAIL = "/api/v1/reports/email-consolidated"
PREVIEW = "/api/v1/digests/preview"


@pytest.fixture
async def sessions():
    async with database(RunRow, CaseRow, EmailReportPreference, EmailReportRolePolicy, FailureCluster, Release,
                        ReleaseDecision, ReleaseGateDecision) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with deployed_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def team(sessions):
    checkout, search = await make_project(sessions, name="Checkout"), await make_project(sessions, name="Search")
    return SimpleNamespace(
        checkout=checkout, search=search, dana=await make_user(sessions, UserRole.QA_ENGINEER, checkout, search),
        stranger=await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions)),
        body={"projects": [{"project_id": str(checkout.id)}, {"project_id": str(search.id)}], "days": 7})


async def _run(sessions, project, rate, *, days_ago, status="PASSED"):
    at = datetime.now(timezone.utc) - timedelta(days=days_ago)
    return await save(sessions, RunRow(
        id=uuid.uuid4(), project_id=project.id, build_number="1", status=status, pass_rate=rate, total_tests=10,
        passed_tests=10, failed_tests=0, broken_tests=0, skipped_tests=0, created_at=at, start_time=at))


# -- one email for several projects --------------------------------------------------------------------------------


@pytest.fixture
def relay(monkeypatch):
    """A relay that takes every message; the mailbox lookup (PostgreSQL SQL) finds the caller's address."""
    relay = SimpleNamespace(taken=[], prepared=None)

    async def _status():
        if relay.prepared:
            await relay.prepared()
        return {"enabled": True, "host": "relay.example.test"}, None, None

    async def _send(to, subject, _html, *, text_body, smtp_cfg):
        relay.taken.append((to, subject, text_body))

    async def _mailbox(_db, _user_id):
        return "dana@example.test"

    async def _nothing(*_args, **_kwargs):
        return None

    monkeypatch.setattr(consolidated_reports, "_relay_status", _status)
    monkeypatch.setattr(consolidated_reports, "personal_consolidated_address", _mailbox)
    monkeypatch.setattr(consolidated_reports, "enforce_rate_limit", _nothing)
    monkeypatch.setattr(egress, "assert_recipients_allowed_async", _nothing)
    monkeypatch.setattr(email_service, "send_html_email", _send)
    return relay


async def _emailed(sessions) -> set:
    async with sessions() as db:
        return {event.project_id for event in (await db.scalars(select(ProjectActivityEvent))).all()}


async def test_without_a_relay_the_person_is_told_what_to_set_up(client, sessions, team, relay, monkeypatch):
    from app.routers import reports

    async def _switched_off():
        return {"enabled": False, "host": "relay.example.test"}

    monkeypatch.setattr(email_service, "get_smtp_config", _switched_off)
    monkeypatch.setattr(consolidated_reports, "_relay_status", reports._relay_status)
    answer = await client.post(EMAIL, json=team.body, headers=auth(team.dana))
    assert (answer.status_code, answer.json()["detail"]) == (503, EMAIL_NOT_CONFIGURED)
    assert relay.taken == [] and await _emailed(sessions) == set()


async def test_an_address_the_deployment_may_not_mail_stops_the_report(client, sessions, team, relay, monkeypatch):
    async def _blocked(host, addresses):
        assert (host, addresses) == ("relay.example.test", ["dana@example.test"])
        raise egress.OfflineEgressBlocked("Offline mode: example.test is not an allowed mail domain.")

    monkeypatch.setattr(egress, "assert_recipients_allowed_async", _blocked)
    answer = await client.post(EMAIL, json=team.body, headers=auth(team.dana))
    assert (answer.status_code, answer.json()["detail"]) == (
        503, "Offline mode: example.test is not an allowed mail domain.")
    assert relay.taken == [] and await _emailed(sessions) == set()


async def test_a_project_archived_while_the_report_is_prepared_stops_it(client, sessions, team, relay):
    async def _archived():
        async with sessions() as db:
            await db.execute(update(Project).where(Project.id == team.search.id).values(is_active=False))
            await db.commit()

    relay.prepared = _archived
    answer = await client.post(EMAIL, json=team.body, headers=auth(team.dana))
    assert (answer.status_code, answer.json()["detail"]) == (404, "One or more selected projects are unavailable.")
    assert relay.taken == [] and await _emailed(sessions) == set()


async def test_a_history_that_cannot_be_written_does_not_ask_for_a_second_copy(
    client, sessions, team, relay, monkeypatch,
):
    async def _down(*_args, **_kwargs):
        raise OperationalError("INSERT", {}, Exception("the disk is full"))

    monkeypatch.setattr(consolidated_reports, "record_activity", _down)
    answer = await client.post(EMAIL, json=team.body, headers=auth(team.dana))
    assert (answer.status_code, answer.json()) == (200, {"status": "sent", "sent_to": 1, "window_days": 7})
    assert [to for to, _subject, _text in relay.taken] == ["dana@example.test"] and await _emailed(sessions) == set()


async def test_a_sent_report_is_on_record_in_each_project(client, sessions, team, relay):
    await _run(sessions, team.checkout, 100, days_ago=1)
    assert (await client.post(EMAIL, json=team.body, headers=auth(team.dana))).status_code == 200
    [(_to, _subject, text)] = relay.taken
    assert "Checkout" in text and "Search" in text
    assert await _emailed(sessions) == {team.checkout.id, team.search.id}
    foreign = {**team.body, "projects": [*team.body["projects"], {"project_id": str(uuid.uuid4())}]}
    assert (await client.post(EMAIL, json=foreign, headers=auth(team.dana))).status_code == 404
    assert len(relay.taken) == 1


# -- the digest a subscription would send -----------------------------------------------------------------------------


async def test_a_preview_adds_up_one_projects_period_and_compares_it_with_the_one_before(client, sessions, team):
    await _run(sessions, team.checkout, 50, days_ago=0.5, status="FAILED")
    await _run(sessions, team.checkout, 100, days_ago=3)
    await _run(sessions, team.checkout, 90, days_ago=9)
    await _run(sessions, team.search, 0, days_ago=0.5, status="FAILED")

    async def _preview(**params):
        answer = await client.get(PREVIEW, params=params, headers=auth(team.dana))
        assert answer.status_code == 200, answer.text
        return answer.json()

    weekly = await _preview(project_id=str(team.checkout.id))
    assert (weekly["project_name"], weekly["period"], weekly["total_runs"]) == ("Checkout", "weekly", 2)
    assert (weekly["avg_pass_rate"], weekly["pass_rate_trend"], weekly["new_regressions"]) == (75.0, -15.0, 1)
    daily = await _preview(project_id=str(team.checkout.id), period="daily")
    assert (daily["total_runs"], daily["avg_pass_rate"]) == (1, 50.0)
    assert (await _preview())["total_runs"] == 0  # no project named: nothing, never every project


async def test_a_preview_is_for_people_of_the_project_and_for_a_period_that_exists(client, team):
    url = f"{PREVIEW}?project_id={team.checkout.id}"
    assert (await client.get(url, headers=auth(team.stranger))).status_code == 403
    refused = await client.get(f"{url}&period=monthly", headers=auth(team.dana))
    assert refused.status_code == 422 and "weekly" in refused.json()["detail"]
