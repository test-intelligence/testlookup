"""Drive the personal consolidated email through HTTP, PostgreSQL and a captured SMTP message."""
import hashlib
import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import settings
from app.models.postgres import (
    ApiKey, EmailReportPreference, EmailReportRolePolicy, Project, ProjectActivityEvent, ProjectMember, TestRun, User,
)
from app.routers import consolidated_reports as endpoint
from app.services import consolidated_email_report as report_service
from app.services.notification import egress, email_service
from tests.integration.defect_w06_world import defect_world

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
PATH = "/api/v1/reports/email-consolidated"


@pytest.fixture
async def world(monkeypatch):
    async with defect_world() as w:
        async with w.sessions.begin() as db:
            db.add(ProjectMember(project_id=w.Q, user_id=w.member_id, role="QA_ENGINEER"))
        w.body = {"projects": [{"project_id": str(w.P)}, {"project_id": str(w.Q)}]}
        w.smtp = AsyncMock()
        monkeypatch.setattr(settings, "AI_OFFLINE_MODE", False)
        monkeypatch.setattr(email_service, "_get_smtp_cfg", AsyncMock(return_value={
            "enabled": True, "host": "relay.example.test", "from_address": "reports@example.com",
        }))
        monkeypatch.setattr(email_service.aiosmtplib, "send", w.smtp)
        yield w


async def _run(db, w, project_id, cases):
    run_id = uuid.uuid4()
    states = [s for _, s in cases]
    db.add(TestRun(
        id=run_id, project_id=project_id, build_number=run_id.hex, status="FAILED", primary_suite_name="fallback",
        total_tests=len(cases), passed_tests=states.count("PASSED"), failed_tests=states.count("FAILED"),
        broken_tests=states.count("BROKEN"), skipped_tests=states.count("SKIPPED"),
    ))
    await db.flush()
    for suite, status in cases:
        await w.case(db, run_id, suite_name=suite, status=status)


async def test_two_projects_send_one_multipart_report_with_different_suite_filters(world):
    w = world
    async with w.sessions.begin() as db:
        await _run(db, w, w.P, [("Cart", "PASSED"), ("Cart", "FAILED"), ("Receipts", "PASSED"),
                                 ("Receipts", "SKIPPED"), ("Card", "FAILED")])
        await _run(db, w, w.Q, [("Card", "BROKEN"), ("Card", "PASSED"), ("Card", "SKIPPED"), ("Cart", "FAILED")])
        # Both a project role default and a personal preference narrow the second project.
        db.add(EmailReportRolePolicy(project_id=w.Q, role="QA_ENGINEER", sections=["run", "results", "suites"]))
        db.add(EmailReportPreference(project_id=w.Q, user_id=w.member_id, sections=["project", "results", "suites"]))
    w.body["projects"][0]["suites"] = ["Cart", "Receipts"]
    w.body["projects"][1]["suites"] = ["Card"]
    resp = await w.client.post(PATH, json=w.body, headers=w.member)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"status": "sent", "sent_to": 1, "window_days": 7}
    w.smtp.assert_awaited_once()
    msg = w.smtp.await_args.args[0]
    assert msg["To"] == f"w06a-member-{w.tag}@example.com" and not msg["Cc"] and not msg["Bcc"]
    assert msg.get_content_type() == "multipart/alternative"
    assert [part.get_content_type() for part in msg.get_payload()] == ["text/plain", "text/html"]
    for part in msg.get_payload():
        body = part.get_payload(decode=True).decode()
        assert "60.0%" in body and "3 of 5 evaluated executions passed" in body
        assert "7 total executions" in body and "3 passed · 1 failed · 1 broken · 2 skipped" in body
        for suite in ("Cart", "Receipts", "Card"):
            assert suite in body
        assert "1 matching run across 1 project" in body
        assert f"w06a-p-{w.tag}".lower() in body.lower() and f"w06a-q-{w.tag}".lower() not in body.lower()
    async with w.sessions() as db:
        rows = (await db.scalars(select(ProjectActivityEvent).where(
            ProjectActivityEvent.project_id.in_([w.P, w.Q]), ProjectActivityEvent.event_type == "report.emailed",
        ))).all()
    assert {r.project_id for r in rows} == {w.P, w.Q}
    assert all(r.context == {"count": 1, "window_days": 7} for r in rows)


async def test_viewer_can_send_own_project_wide_results_and_an_empty_project_contributes_nothing(world):
    w = world
    async with w.sessions.begin() as db:
        viewer = await w.user(db, role="VIEWER")
        db.add_all([ProjectMember(user_id=viewer, project_id=pid, role="VIEWER") for pid in [w.P, w.Q]])
        db.add(EmailReportPreference(user_id=viewer, project_id=w.Q, sections=[]))
        await _run(db, w, w.Q, [("Private suite", "PASSED")])
    filtered = {"projects": [{"project_id": str(w.P), "suites": ["private-filter"]}, {"project_id": str(w.Q)}]}
    denied = await w.client.post(PATH, json=filtered, headers=w.jwt(viewer))
    assert denied.status_code == 422 and "all suites" in denied.text.lower() and "private-filter" not in denied.text
    resp = await w.client.post(PATH, json=w.body, headers=w.jwt(viewer))
    assert resp.status_code == 200, resp.text
    for part in w.smtp.await_args.args[0].get_payload():
        body = part.get_payload(decode=True).decode().lower()
        assert "0 of 1 evaluated" in body and "across 1 project with result totals enabled" in body
        assert f"w06a-q-{w.tag}" not in body and "private suite" not in body
    async with w.sessions.begin() as db:
        db.add(EmailReportPreference(user_id=viewer, project_id=w.P, sections=["trends"]))
    denied = await w.client.post(PATH, json=w.body, headers=w.jwt(viewer))
    assert denied.status_code == 422
    w.smtp.assert_awaited_once()


async def test_all_requests_are_bounded_personal_and_use_a_uniform_project_refusal(world):
    w = world
    project = {"project_id": str(w.P)}
    for invalid in (
        {**w.body, "recipient_email": "another@example.com"}, {"projects": [project]},
        {"projects": [project, project]}, {**w.body, "days": 91},
        {"projects": [project, {"project_id": str(w.Q), "suites": ["  "]}]},
        {"projects": [project, {"project_id": str(w.Q), "suites": [str(n) for n in range(51)]}]},
        {"projects": [{"project_id": str(uuid.uuid4())} for _ in range(11)]},
    ):
        denied = await w.client.post(PATH, json=invalid, headers=w.member)
        assert denied.status_code == 422, denied.text
    for pid in (uuid.uuid4(), w.D, w.P):
        # The outsider is a member of Q only. The admin also cannot select an archived project.
        user = w.admin if pid == w.D else w.outsider
        denied = await w.client.post(PATH, json={"projects": [{"project_id": str(w.Q)}, {"project_id": str(pid)}]}, headers=user)
        assert denied.status_code == 404 and denied.json()["detail"] == "One or more selected projects are unavailable."
    w.smtp.assert_not_awaited()


@pytest.mark.parametrize("fault", ["service", "synthetic", "ambiguous", "erased", "address_list"])
async def test_only_the_current_unique_human_mailbox_can_receive_a_report(world, fault):
    w = world
    async with w.sessions.begin() as db:
        member = await db.get(User, w.member_id)
        if fault == "service":
            member.is_service_account = True
        elif fault == "synthetic":
            member.is_synthetic = True
        elif fault == "ambiguous":
            await w.user(db, email=member.email.upper(), is_active=False)
        elif fault == "erased":
            member.email = f"u-{w.tag}@erased.invalid"
        else:
            member.email = "one@example.com,two@example.com"
    denied = await w.client.post(PATH, json=w.body, headers=w.member)
    assert denied.status_code == 403, denied.text
    w.smtp.assert_not_awaited()


@pytest.mark.parametrize("legacy", ["padded", "comment", "quoted", "display", "list", "idna"])
async def test_canonical_mailbox_is_refused_when_a_legacy_row_designates_it(world, legacy):
    w = world
    local = f"Alias-{w.tag}"
    canonical = f"{local}@bücher.de" if legacy == "idna" else f"{local}@example.com"
    alternate = {
        "padded": f" \t{canonical.upper()} ", "comment": f"{local}(old)@example.com",
        "quoted": f'"{local}"@example.com', "display": f"Archive <{canonical}>",
        "list": f"another@example.com, {canonical}", "idna": f"{local}@xn--bcher-kva.de",
    }[legacy]
    async with w.sessions.begin() as db:
        (await db.get(User, w.member_id)).email = canonical
        await w.user(db, email=alternate, is_active=False)
    denied = await w.client.post(PATH, json=w.body, headers=w.member)
    assert denied.status_code == 403 and "unique" in denied.text
    w.smtp.assert_not_awaited()


@pytest.mark.parametrize("syntax", ["padding", "comment", "quoting"])
async def test_an_address_rewritten_by_the_parser_cannot_request_mail(world, syntax):
    w = world
    local = f"raw-{w.tag}"
    raw = {"padding": f" {local}@example.com ", "comment": f"{local}@example.com (older)",
           "quoting": f'"{local}"@example.com'}[syntax]
    async with w.sessions.begin() as db:
        (await db.get(User, w.member_id)).email = raw
    assert (await w.client.post(PATH, json=w.body, headers=w.member)).status_code == 403
    w.smtp.assert_not_awaited()


async def test_unique_international_domain_uses_the_exact_stored_recipient(world):
    w = world
    expected = f"Analyst-{w.tag}@Bücher.de"
    async with w.sessions.begin() as db:
        (await db.get(User, w.member_id)).email = expected
    response = await w.client.post(PATH, json=w.body, headers=w.member)
    assert response.status_code == 200, response.text
    assert w.smtp.await_args.args[0]["To"] == expected


async def test_legacy_recipient_scan_fails_closed_at_its_bound(world, monkeypatch):
    from app.services.notification import consolidated_mailbox

    w = world
    monkeypatch.setattr(consolidated_mailbox, "_LEGACY_CANDIDATE_LIMIT", 0)
    async with w.sessions.begin() as db:
        await w.user(db, email=f"w06a-member-{w.tag}(archived)@another.example.com", is_active=False)
    assert (await w.client.post(PATH, json=w.body, headers=w.member)).status_code == 403
    w.smtp.assert_not_awaited()


async def test_unrelated_legacy_addresses_do_not_consume_the_candidates_for_this_recipient(world, monkeypatch):
    from app.services.notification import consolidated_mailbox

    w = world
    monkeypatch.setattr(consolidated_mailbox, "_LEGACY_CANDIDATE_LIMIT", 1)
    async with w.sessions.begin() as db:
        # '%', '_' and '!' are legal in a local part and must remain literals in the SQL prefilter.
        (await db.get(User, w.member_id)).email = f"f%_!{w.tag}@example.com"
        for i in range(4):
            await w.user(db, email=f"f{i}X!{w.tag}(archived)@another.example.com", is_active=False)
    response = await w.client.post(PATH, json=w.body, headers=w.member)
    assert response.status_code == 200, response.text
    assert w.smtp.await_args.args[0]["To"] == f"f%_!{w.tag}@example.com"


async def test_bound_and_read_only_keys_cannot_email_cross_project_results(world):
    w = world
    keys = []
    async with w.sessions.begin() as db:
        for scope, binding in [("project:write", w.P), ("project:read", None)]:
            value = f"qai_test_consolidated_{uuid.uuid4().hex}"
            db.add(ApiKey(user_id=w.member_id, project_id=binding, name="Consolidated test key",
                          key_hash=hashlib.sha256(value.encode()).hexdigest(), key_hint=value[:8], scopes=[scope]))
            keys.append(value)
    for value in keys:
        denied = await w.client.post(PATH, headers={"X-API-Key": value}, json=w.body)
        assert denied.status_code == 403, denied.text
    w.smtp.assert_not_awaited()


@pytest.mark.parametrize("change,expected", [("membership", 404), ("archive", 404), ("settings", 409), ("email", 409)])
async def test_access_mailbox_and_content_are_rechecked_before_smtp(world, monkeypatch, change, expected):
    w = world
    build = report_service.build_consolidated_report

    async def changed(*args, **kwargs):
        result = await build(*args, **kwargs)
        async with w.sessions.begin() as db:
            if change == "membership":
                await db.execute(delete(ProjectMember).where(ProjectMember.project_id == w.Q, ProjectMember.user_id == w.member_id))
            elif change == "archive":
                project = await db.get(Project, w.Q)
                project.is_active = False
            elif change == "settings":
                db.add(EmailReportPreference(project_id=w.Q, user_id=w.member_id, sections=["project"]))
            else:
                member = await db.get(User, w.member_id)
                member.email = f"changed-{w.tag}@example.com"
        return result

    monkeypatch.setattr(report_service, "build_consolidated_report", changed)
    resp = await w.client.post(PATH, json=w.body, headers=w.member)
    assert resp.status_code == expected, resp.text
    w.smtp.assert_not_awaited()


async def test_disabled_offline_refused_and_timed_out_delivery_do_not_report_success(world, monkeypatch):
    w = world
    with monkeypatch.context() as m:
        m.setattr(email_service, "_get_smtp_cfg", AsyncMock(return_value={"enabled": False}))
        assert (await w.client.post(PATH, json=w.body, headers=w.member)).status_code == 503
    with monkeypatch.context() as m:
        m.setattr(egress, "assert_recipients_allowed_async", AsyncMock(side_effect=egress.OfflineEgressBlocked("offline")))
        assert (await w.client.post(PATH, json=w.body, headers=w.member)).status_code == 503
    w.smtp.assert_not_awaited()
    w.smtp.side_effect = TimeoutError("private relay banner")
    assert (await w.client.post(PATH, json=w.body, headers=w.member)).status_code == 504
    w.smtp.side_effect = RuntimeError("private relay banner")
    refused = await w.client.post(PATH, json=w.body, headers=w.member)
    assert refused.status_code == 502 and "private relay banner" not in refused.text


async def test_activity_failure_after_acceptance_does_not_invite_a_second_send(world, monkeypatch):
    w = world
    monkeypatch.setattr(endpoint, "record_activity", AsyncMock(side_effect=SQLAlchemyError("audit failed")))
    resp = await w.client.post(PATH, json=w.body, headers=w.member)
    assert resp.status_code == 200, resp.text
    w.smtp.assert_awaited_once()


async def test_repeated_requests_share_the_account_limit(world, monkeypatch):
    w = world
    monkeypatch.setattr(email_service, "_get_smtp_cfg", AsyncMock(return_value={"enabled": False}))
    for _ in range(5):
        assert (await w.client.post(PATH, json=w.body, headers=w.member)).status_code == 503
    limited = await w.client.post(PATH, json=w.body, headers=w.member)
    assert limited.status_code == 429 and limited.headers.get("Retry-After"), limited.text
    w.smtp.assert_not_awaited()
