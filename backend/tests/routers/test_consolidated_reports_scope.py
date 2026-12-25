"""The consolidated email: which projects a caller may include, what it totals, and who receives it.

The mailbox lookup is PostgreSQL-only SQL and is covered in tests/integration; here it is a seam.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from app.core import deps
from app.db.postgres import get_db
from app.models.postgres import (
    EmailReportPreference, EmailReportRolePolicy, Project, ProjectActivityEvent, ProjectMember, User,
)
from app.routers import consolidated_reports, notifications
from app.services import consolidated_email_report as reports
from app.services.notification import egress, email_service
from tests.integration_world_fakes import add_project, add_run, open_world

PATH = "/api/v1/reports/email-consolidated"
ADDRESS = "dana@example.test"


@pytest.fixture
async def w(monkeypatch):
    async with open_world() as maker:
        world = SimpleNamespace(maker=maker, mail=[], address=ADDRESS, user=None, send_error=None)
        world.P, world.Q, world.foreign = [await add_project(maker, n) for n in ("Checkout", "Search", "Payroll")]
        world.user = await _user(world, "QA_ENGINEER", world.P, world.Q)

        async def session():
            async with maker() as db:
                yield db

        async def mailbox(_db, user_id):
            assert user_id == world.user.id
            return world.address

        async def relay():
            return {"enabled": True, "host": "relay.example.test"}, None, None

        async def send(to, subject, html, *, text_body, smtp_cfg):
            if world.send_error:
                raise world.send_error
            world.mail.append((to, subject, text_body, html))

        async def nothing(*_args, **_kwargs):
            return None

        monkeypatch.setattr(consolidated_reports, "personal_consolidated_address", mailbox)
        monkeypatch.setattr(consolidated_reports, "_relay_status", relay)
        monkeypatch.setattr(consolidated_reports, "enforce_rate_limit", nothing)
        monkeypatch.setattr(egress, "assert_recipients_allowed_async", nothing)
        monkeypatch.setattr(email_service, "send_html_email", send)
        app = FastAPI()
        app.include_router(consolidated_reports.router)
        app.include_router(notifications.router)
        app.dependency_overrides[get_db] = session
        app.dependency_overrides[deps.get_current_user_or_api_key] = lambda: world.user
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            world.client = client
            yield world


async def _user(world, role, *projects) -> User:
    user_id = uuid.uuid4()
    async with world.maker() as db:
        db.add(User(id=user_id, email=f"{user_id.hex[:8]}@example.test", username=user_id.hex[:8],
                    hashed_password="not-a-hash", role=role, is_active=True))
        db.add_all([ProjectMember(project_id=p, user_id=user_id, role=role) for p in projects])
        await db.commit()
        return await db.get(User, user_id)


def _body(*projects, **extra):
    return {"projects": [p if isinstance(p, dict) else {"project_id": str(p)} for p in projects], **extra}


async def _recent(world, project, cases, **fields):
    now = datetime.now(timezone.utc) - timedelta(minutes=1)
    return await add_run(world.maker, project, cases, created_at=now, start_time=now, **fields)


# ── who gets what ────────────────────────────────────────────────────────────


async def test_the_report_totals_the_selected_projects_and_goes_to_the_caller_only(w):
    await _recent(w, w.P, {"a": ("PASSED", None), "b": ("PASSED", None), "c": ("FAILED", "x"), "d": ("SKIPPED", None)})
    await _recent(w, w.Q, {"a": ("BROKEN", "x")})
    await _recent(w, w.foreign, {"a": ("FAILED", "x")} | {f"n{i}": ("FAILED", "x") for i in range(5)})
    response = await w.client.post(PATH, json=_body(w.P, w.Q))
    assert response.status_code == 200, response.text
    assert response.json() == {"status": "sent", "sent_to": 1, "window_days": 7}
    ((to, _subject, text, html),) = w.mail
    assert to == ADDRESS
    assert "2 of 4 evaluated executions passed." in text and "Pass rate: 50.0%" in text
    for body in (text, html):
        assert "Checkout" in body and "Search" in body and "Payroll" not in body
    async with w.maker() as db:
        rows = (await db.scalars(select(ProjectActivityEvent))).all()
    assert {r.project_id for r in rows} == {w.P, w.Q} and {r.event_type for r in rows} == {"report.emailed"}
    assert ADDRESS not in str([r.context for r in rows])


async def test_a_project_the_caller_cannot_see_refuses_the_whole_report(w):
    async with w.maker() as db:
        (await db.get(Project, w.Q)).is_active = False
        await db.commit()
    answers = [await w.client.post(PATH, json=_body(w.P, other)) for other in (w.foreign, uuid.uuid4(), w.Q)]
    # Another tenant's project, a made-up id and an archived one must be indistinguishable.
    assert {(a.status_code, a.json()["detail"]) for a in answers} == {
        (404, "One or more selected projects are unavailable.")}
    assert w.mail == []


async def test_an_archived_project_is_refused_even_when_its_sections_are_switched_off(w):
    async with w.maker() as db:
        (await db.get(Project, w.Q)).is_active = False
        db.add(EmailReportPreference(project_id=w.Q, user_id=w.user.id, sections=[]))
        await db.commit()
    assert (await w.client.post(PATH, json=_body(w.P, w.Q))).status_code == 404
    assert w.mail == []


async def test_a_caller_without_a_mailbox_of_their_own_is_refused(w):
    w.address = None
    assert (await w.client.post(PATH, json=_body(w.P, w.Q))).status_code == 403
    assert w.mail == []


async def test_a_key_bound_to_one_project_cannot_ask_for_several(w):
    setattr(w.user, deps._API_KEY_BOUND_PROJECT_ATTR, w.P)
    response = await w.client.post(PATH, json=_body(w.P, w.Q))
    assert response.status_code == 403 and w.mail == []


async def test_the_project_policy_and_the_callers_choice_decide_the_content(w):
    await _recent(w, w.P, {"a": ("PASSED", None)}, primary_suite_name="Secret suite")
    await _recent(w, w.Q, {"a": ("FAILED", "x")})
    async with w.maker() as db:
        db.add(EmailReportRolePolicy(project_id=w.P, role="QA_ENGINEER", sections=["results"]))
        db.add(EmailReportPreference(project_id=w.Q, user_id=w.user.id, sections=[]))
        await db.commit()
    assert (await w.client.post(PATH, json=_body(w.P, w.Q))).status_code == 200
    text = w.mail[0][2]
    assert "1 of 1 evaluated executions passed." in text  # Search is switched off, so its failure is not counted
    assert "Checkout" not in text and "Secret suite" not in text and "Search" not in text

    filtered = await w.client.post(PATH, json=_body({"project_id": str(w.P), "suites": ["Secret suite"]}, w.Q))
    assert filtered.status_code == 422 and "Suite details are disabled" in filtered.json()["detail"]
    async with w.maker() as db:
        db.add(EmailReportPreference(project_id=w.P, user_id=w.user.id, sections=[]))
        await db.commit()
    assert (await w.client.post(PATH, json=_body(w.P, w.Q))).status_code == 422
    assert len(w.mail) == 1


async def test_access_lost_while_the_report_is_built_stops_it(w, monkeypatch):
    build = reports.build_consolidated_report

    async def slow(db, **kwargs):
        report = await build(db, **kwargs)
        w.address = "moved@example.test"
        return report

    monkeypatch.setattr(reports, "build_consolidated_report", slow)
    assert (await w.client.post(PATH, json=_body(w.P, w.Q))).status_code == 409
    assert w.mail == []


@pytest.mark.parametrize(
    ("error", "status"),
    [(TimeoutError(), 504), (egress.OfflineEgressBlocked("offline"), 503),
     (RuntimeError("535 bad password hunter-two for relay"), 502)],
)
async def test_a_mail_that_was_not_accepted_is_not_reported_as_sent(w, error, status):
    w.send_error = error
    response = await w.client.post(PATH, json=_body(w.P, w.Q))
    assert response.status_code == status and "hunter-two" not in response.text
    async with w.maker() as db:
        assert (await db.scalars(select(ProjectActivityEvent))).all() == []


@pytest.mark.parametrize(
    "change",
    [{"days": 0}, {"days": 91}, {"recipient": "x@example.test"}, {"projects": []}],
)
async def test_an_unbounded_or_redirected_request_is_invalid(w, change):
    assert (await w.client.post(PATH, json={**_body(w.P, w.Q), **change})).status_code == 422
    assert (await w.client.post(PATH, json=_body(w.P, w.P))).status_code == 422
    assert (await w.client.post(PATH, json=_body({"project_id": str(w.P), "suites": [" "]}, w.Q))).status_code == 422
    assert w.mail == []


# ── the numbers ──────────────────────────────────────────────────────────────


async def test_runs_are_counted_once_by_window_and_effective_suite(w):
    as_of = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
    midnight = datetime(2026, 11, 9, tzinfo=timezone.utc)  # two days: the 9th and the 10th
    for start, name in ((midnight, "Cart"), (midnight - timedelta(seconds=1), "Cart"), (as_of, "Cart")):
        await add_run(w.maker, w.P, {"a": ("FAILED", "x"), "b": ("PASSED", None)}, start_time=start,
                      primary_suite_name=name, trigger_source="live_stream")
    await add_run(w.maker, w.P, {}, start_time=as_of - timedelta(hours=1), primary_suite_name=" cart ",
                  total_tests=3, passed_tests=3)  # counters only: its result rows never arrived
    await add_run(w.maker, w.P, {"z": ("BROKEN", "x")}, start_time=as_of - timedelta(hours=2),
                  primary_suite_name="Pay", trigger_source="live_stream")
    sections = {w.P: {"project", "run", "results", "suites"}}

    async def build(suites):
        async with w.maker() as db:
            report = await reports.build_consolidated_report(
                db, project_suites={w.P: suites}, sections_by_project=sections, days=2, as_of=as_of)
        return report.projects[0]

    everything = await build([])
    assert everything.runs == 3  # the run at the cutoff and the one before midnight are outside
    assert (everything.counts.total, everything.counts.passed, everything.counts.failed, everything.counts.broken) == (6, 4, 1, 1)
    # Equal failures: the larger suite first. " cart " and "Cart" are one suite.
    assert [(s.name.strip().lower(), s.counts.total) for s in everything.suites] == [("cart", 5), ("pay", 1)]
    cart = await build(["CART"])
    assert cart.runs == 2 and cart.counts.total == 5 and cart.suite_count == 1


async def test_a_project_that_vanished_is_not_silently_left_out(w):
    async with w.maker() as db:
        with pytest.raises(reports.ConsolidatedProjectUnavailable):
            await reports.build_consolidated_report(
                db, project_suites={w.P: [], uuid.uuid4(): []}, days=7,
                sections_by_project=_Everything())


class _Everything(dict):
    def get(self, _key, _default=None):
        return {"results"}

    __getitem__ = get


# ── the settings behind it ───────────────────────────────────────────────────


async def test_a_lead_narrows_a_role_and_the_members_choice_follows(w):
    member, base = w.user, f"/api/v1/notifications/projects/{w.P}"
    refused = await w.client.put(f"{base}/email-report-roles", json={"role": "QA_ENGINEER", "allowed_sections": []})
    assert refused.status_code == 403
    w.user = await _user(w, "QA_LEAD", w.P)
    narrowed = await w.client.put(
        f"{base}/email-report-roles", json={"role": "QA_ENGINEER", "allowed_sections": ["results", "run"]})
    assert narrowed.status_code == 200, narrowed.text
    shown = {row["role"]: row["allowed_sections"] for row in narrowed.json()["roles"]}
    assert set(shown["QA_ENGINEER"]) == {"results", "run"} and len(shown["QA_LEAD"]) > 2
    too_much = await w.client.put(f"{base}/email-report-roles", json={"role": "VIEWER", "allowed_sections": ["ai"]})
    assert too_much.status_code == 422
    elsewhere = await w.client.put(
        f"/api/v1/notifications/projects/{w.Q}/email-report-roles", json={"role": "VIEWER", "allowed_sections": []})
    assert elsewhere.status_code == 403

    w.user = member
    content = f"{base}/email-report-content"
    assert set((await w.client.get(content)).json()["available_sections"]) == {"results", "run"}
    assert (await w.client.put(content, json={"sections": ["suites"]})).status_code == 422
    chosen = (await w.client.put(content, json={"sections": ["run"]})).json()
    assert chosen["selected_sections"] == ["run"] and chosen["using_defaults"] is False
    back = (await w.client.put(content, json={"sections": None})).json()
    assert set(back["selected_sections"]) == {"results", "run"} and back["using_defaults"] is True
    async with w.maker() as db:
        kinds = [r.event_type for r in await db.scalars(select(ProjectActivityEvent))]
    assert sorted(kinds) == ["notification_policy.updated", "notification_pref.updated", "notification_pref.updated"]
