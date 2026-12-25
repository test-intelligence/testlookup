"""``/api/v1/reports`` and ``/api/v1/shared``: report files, the links that show them, and what is recorded of both."""
from __future__ import annotations

import io
import json
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.security import hash_token
from app.models.postgres import (
    AccessAuditLog,
    AgentPipelineRun,
    EmailReportPreference,
    EmailReportRolePolicy,
    LiveSession,
    ProjectActivityEvent,
    ReportExport,
    ReportShareLink,
    ReviewRequest,
    RunIntelligenceSnapshot,
    TestRun,
    UserRole,
)
from app.routers import reports, summary_report
from app.services import evidence_bundle_service, report_service, trends_report_pdf, trends_report_service
from app.services.intelligence_snapshot_service import CURRENT_SCHEMA_VERSION
from app.services.notification import egress
from app.services.report_distribution_policy import AI_NOTICE_UNREVIEWED, DRAFT_WATERMARK
from app.services.report_export_service import RenderedExport
from tests.routers.router_app import auth, database, make_project, make_user, running_app, save

REPORTS = "/api/v1/reports"
SHARED = "/api/v1/shared/reports"


@pytest.fixture
async def sessions():
    async with database(
            AgentPipelineRun, EmailReportPreference, EmailReportRolePolicy, LiveSession, ReportExport, ReportShareLink,
            ReviewRequest, RunIntelligenceSnapshot, TestRun) as maker:
        yield maker


@pytest.fixture
async def client(sessions, monkeypatch, fake_redis):
    async with running_app(sessions, monkeypatch, fake_redis) as ac:
        yield ac


@pytest.fixture
async def project(sessions):
    return await make_project(sessions, name="Check Out / EU")


@pytest.fixture
async def lead(sessions, project):
    return await make_user(sessions, UserRole.QA_LEAD, project, full_name="Lea")


@pytest.fixture
async def viewer(sessions, project):
    return await make_user(sessions, UserRole.VIEWER, project)


@pytest.fixture
async def outsider(sessions):
    return await make_user(sessions, UserRole.QA_LEAD, await make_project(sessions))


async def _run(sessions, project, *, analysed=True):
    run = await save(sessions, TestRun(
        id=uuid.uuid4(), project_id=project.id, build_number="b-7", branch="main", status="FAILED", total_tests=4,
        passed_tests=3, failed_tests=1, pass_rate=75.0))
    if analysed:
        await save(sessions, RunIntelligenceSnapshot(run_id=run.id, schema_version=CURRENT_SCHEMA_VERSION, payload={
            "run": {"build_number": "b-7"}, "release_decision": {"recommendation": "NO_GO", "risk_score": 71}}))
    return run


async def _recorded(sessions):
    """What the audit trail and the project's activity say was taken."""
    async with sessions() as db:
        audit = (await db.execute(select(AccessAuditLog).order_by(AccessAuditLog.created_at))).scalars().all()
        activity = (await db.execute(select(ProjectActivityEvent))).scalars().all()
    return [row for row in audit if row.action.startswith("report")], [entry.entity_label for entry in activity]


# -- files ------------------------------------------------------------------------


async def test_the_trends_file_is_named_for_its_project_and_recorded(
        client, sessions, project, viewer, outsider, monkeypatch):
    async def _report(_db, scope):
        assert (scope.project_id, scope.window_days, list(scope.suite_names)) == (project.id, 7, ["API"])
        return {"project_name": project.name}

    monkeypatch.setattr(trends_report_service, "build_trends_report", _report)
    monkeypatch.setattr(trends_report_pdf, "render_trends_report_pdf", lambda report: b"%PDF " + report["project_name"].encode())
    asked = {"project_id": str(project.id), "days": 7, "suite_name": "API"}
    for person, params, status in ((outsider, asked, 403), (viewer, {**asked, "days": 91}, 422),
                                   (viewer, {**asked, "project_id": "all"}, 422)):
        refused = await client.get(f"{REPORTS}/trends/pdf", headers=auth(person), params=params)
        assert refused.status_code == status, refused.text
    assert await _recorded(sessions) == ([], [])

    answer = await client.get(f"{REPORTS}/trends/pdf", headers=auth(viewer), params=asked)
    assert (answer.status_code, answer.content) == (200, b"%PDF Check Out / EU"), answer.text
    assert answer.headers["Content-Disposition"] == 'attachment; filename="trends-check_out_eu-7d.pdf"'
    [audit], activity = await _recorded(sessions)
    assert (audit.action, audit.actor_user_id, audit.project_id) == ("report_trends_export_pdf", viewer.id, project.id)
    assert audit.after_value == {"days": 7, "release_ids": [], "suite_names": ["API"], "size_bytes": len(answer.content)}
    assert activity == ["Trends PDF, last 7 days"]


async def test_an_evidence_bundle_is_recorded_only_when_it_was_made(
        client, sessions, project, viewer, outsider, monkeypatch):
    run, admin = await _run(sessions, project), await make_user(sessions, UserRole.ADMIN)
    monkeypatch.setattr(evidence_bundle_service, "render_report_pdf", lambda report: b"%PDF " + report.layout.encode())

    async def bundle(user, run_id):
        return await client.get(f"{REPORTS}/runs/{run_id}/evidence-bundle", headers=auth(user))

    for person, run_id in ((outsider, run.id), (viewer, uuid.uuid4()), (admin, uuid.uuid4())):
        refused = await bundle(person, run_id)
        assert (refused.status_code, refused.json()["detail"]) == (404, "Test run not found")
    with monkeypatch.context() as patch:
        async def _broken(*_args):
            raise OSError("/srv/evidence is not mounted")

        patch.setattr(evidence_bundle_service, "build_evidence_bundle", _broken)
        failed = await bundle(viewer, run.id)
        assert (failed.status_code, failed.json()["detail"]) == (500, "Bundle generation failed")
    assert await _recorded(sessions) == ([], [])

    answer = await bundle(viewer, run.id)
    assert answer.status_code == 200, answer.text
    with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
        assert json.loads(archive.read("release-decision.json"))["recommendation"] == "NO_GO"
        assert archive.read("intelligence-report.pdf") == b"%PDF engineering"
    [audit], activity = await _recorded(sessions)
    assert (audit.action, audit.actor_user_id, audit.after_value) == (
        "report_export_bundle", viewer.id, {"run_id": str(run.id)})
    assert activity == [f"Run {str(run.id)[:8]} evidence bundle"]


async def test_the_same_report_is_decided_the_same_way_in_every_file(client, sessions, project, viewer, monkeypatch):
    """The evidence bundle follows the review rule of the PDF."""
    run = await _run(sessions, project)
    monkeypatch.setattr(settings, "REVIEW_GATE_ENFORCED", True)
    alone = await client.get(f"{REPORTS}/runs/{run.id}/pdf", headers=auth(viewer))
    if alone.status_code != 409:
        pytest.fail(f"the PDF was not refused: {alone.status_code}")
    bundled = await client.get(f"{REPORTS}/runs/{run.id}/evidence-bundle", headers=auth(viewer))
    assert (bundled.status_code, bundled.json()["detail"]["code"]) == (409, "report_pending_review")


async def test_a_bundle_that_leaves_before_its_review_says_so_in_every_part(
        client, sessions, project, lead, viewer, monkeypatch):
    run = await _run(sessions, project)
    monkeypatch.setattr(evidence_bundle_service, "render_report_pdf",
                        lambda report: f"{report.draft_watermark}|{report.ai_notice}".encode())

    async def bundle(user, status=200, **options):
        answer = await client.get(f"{REPORTS}/runs/{run.id}/evidence-bundle", headers=auth(user), params=options)
        assert answer.status_code == status, answer.text
        if status != 200:
            return None
        with zipfile.ZipFile(io.BytesIO(answer.content)) as archive:
            shown = archive.read("intelligence-report.pdf").decode().split("|")
            marks = [json.loads(archive.read(f"{name}.json")).get("draft_watermark")
                     for name in ("intelligence-snapshot", "release-decision")]
        return shown, marks

    assert await bundle(viewer) == (["", AI_NOTICE_UNREVIEWED], [None, None])
    monkeypatch.setattr(settings, "REVIEW_GATE_ENFORCED", True)
    await bundle(viewer, 403, include_unreviewed=True)
    assert await bundle(lead, include_unreviewed=True) == ([DRAFT_WATERMARK, ""], [DRAFT_WATERMARK] * 2)


# -- share links ------------------------------------------------------------------


async def _link(sessions, run, creator, token, **values):
    return await save(sessions, ReportShareLink(**{
        "id": uuid.uuid4(), "run_id": run.id, "project_id": run.project_id, "token_hash": hash_token(token),
        "report_layout": "executive", "created_by_id": creator.id, "created_by_name": "Lea", "access_count": 0,
        "is_revoked": False, "expires_at": datetime.now(timezone.utc) + timedelta(days=1), **values}))


@pytest.mark.parametrize("kind", ["", "/pdf"])
async def test_a_link_shows_its_report_only_while_it_is_valid(client, sessions, project, lead, monkeypatch, kind):
    async def _nothing(_db, _run_id):
        return {}

    run = await _run(sessions, project)
    used = {
        "good": await _link(sessions, run, lead, "good"),
        "revoked": await _link(sessions, run, lead, "revoked", is_revoked=True),
        "old": await _link(sessions, run, lead, "old", expires_at=datetime.now(timezone.utc) - timedelta(minutes=1)),
        "early": await _link(sessions, await _run(sessions, project, analysed=False), lead, "early"),
    }
    for token, reason in (("unknown", "Invalid share link"), ("revoked", "This share link has been revoked"),
                          ("old", "This share link has expired")):
        refused = await client.get(f"{SHARED}/{token}{kind}")
        assert (refused.status_code, refused.json()["detail"]) == (403, reason)
    with monkeypatch.context() as patch:
        patch.setattr("app.services.intelligence_snapshot_service.get_or_compute", _nothing)
        early = await client.get(f"{SHARED}/early{kind}")
        assert (early.status_code, "No intelligence snapshot" in early.json()["detail"]) == (404, True)
    assert await _recorded(sessions) == ([], [])

    shown = await client.get(f"{SHARED}/good{kind}")
    assert shown.status_code == 200, shown.text
    assert shown.content.startswith(b"%PDF") if kind else "b-7" in shown.text
    [audit], _activity = await _recorded(sessions)
    assert (audit.action, audit.actor_name, audit.project_id) == ("report_share_accessed", "anonymous_share", project.id)
    async with sessions() as db:
        assert {name: (await db.get(ReportShareLink, link.id)).access_count for name, link in used.items()} == {
            "good": 1, "revoked": 0, "old": 0, "early": 0}


async def test_a_report_that_does_not_exist_yet_is_neither_shared_nor_downloaded(
        client, sessions, project, lead, monkeypatch):
    async def _nothing(_db, _run_id):
        return {}

    streaming = uuid.uuid4()  # its results are not stored yet
    await save(sessions, LiveSession(
        id=streaming, project_id=project.id, run_id=str(streaming), client_name="ci", session_token_hash="h",
        status="active", started_at=datetime.now(timezone.utc)))
    shared = await client.post(f"{REPORTS}/runs/{streaming}/share", headers=auth(lead), json={})
    assert (shared.status_code, shared.json()["detail"]) == (404, "Run not found")
    monkeypatch.setattr("app.services.intelligence_snapshot_service.get_or_compute", _nothing)
    run = await _run(sessions, project, analysed=False)
    missing = await client.get(f"{REPORTS}/runs/{run.id}/pdf", headers=auth(lead))
    assert (missing.status_code, "No intelligence snapshot" in missing.json()["detail"]) == (404, True)
    assert await _recorded(sessions) == ([], [])


# -- the trends report by email ---------------------------------------------------


@pytest.fixture
def relay(monkeypatch):
    """A relay that is set up; ``sent`` lists the addresses it took, and it refuses the ones in ``blocked``."""

    class Relay:
        sent, blocked = [], set()

    relay = Relay()
    relay.sent, relay.blocked = [], set()

    async def _report(_db, scope, **_kwargs):
        return {"project_name": "Checkout", "window_days": scope.window_days}

    async def _ready():
        return {"enabled": True, "host": "relay.example"}, None, None

    async def _allowed(_host, _addresses):
        return None

    async def _send(_cfg, address, *_args, **_kwargs):
        if address in relay.blocked:
            raise egress.OfflineEgressBlocked("Offline mode is on")
        relay.sent.append(address)

    monkeypatch.setattr(trends_report_service, "build_trends_report", _report)
    for name in ("trends_email_subject", "build_trends_email_html", "build_trends_email_text"):
        monkeypatch.setattr(report_service, name, lambda *_args, **_kwargs: "text")
    monkeypatch.setattr(reports, "_relay_status", _ready)
    monkeypatch.setattr(egress, "assert_recipients_allowed_async", _allowed)
    monkeypatch.setattr(report_service, "send_trends_email", _send)
    return relay


async def test_a_report_is_mailed_to_people_of_the_project_and_counted(client, sessions, project, lead, viewer, relay):
    agent = await make_user(sessions, UserRole.AGENT, project, principal_type="agent")

    async def mail(*people):
        return await client.post(f"{REPORTS}/email-trends", headers=auth(lead), json={
            "project_id": str(project.id), "recipient_user_ids": [str(person.id) for person in people]})

    refused = await mail(viewer, agent)
    assert (refused.status_code, refused.json()["detail"]) == (422, reports.NOT_A_MEMBER)
    relay.blocked = {viewer.email, lead.email}
    blocked = await mail(viewer, lead)
    assert (blocked.status_code, blocked.json()["detail"]) == (503, "Offline mode is on")
    assert (relay.sent, (await _recorded(sessions))[1]) == ([], [])

    relay.blocked = {lead.email}
    partly = await mail(viewer, lead)
    assert (partly.status_code, "already accepted 1 of 2" in partly.json()["detail"]) == (503, True)
    assert (relay.sent, (await _recorded(sessions))[1]) == ([viewer.email], ["Trends, last 30 days"])


# -- the summary report's files ---------------------------------------------------


async def test_a_summary_workbook_is_recorded(client, sessions, project, viewer, outsider, monkeypatch):
    async def _render(_db, scope, mode, fmt):
        return RenderedExport(f"{fmt} {mode} {scope.window_days}".encode(), "summary.xlsx", "application/x-workbook")

    monkeypatch.setattr(summary_report.export_svc, "render_summary_export", _render)
    path, params = f"{REPORTS}/summary/xlsx", {"project_id": str(project.id), "days": 14, "mode": "latest"}
    assert (await client.get(path, headers=auth(outsider), params=params)).status_code == 403
    assert await _recorded(sessions) == ([], [])
    answer = await client.get(path, headers=auth(viewer), params=params)
    assert (answer.status_code, answer.content, answer.headers["Content-Type"]) == (
        200, b"xlsx latest 14", "application/x-workbook"), answer.text
    [audit], _activity = await _recorded(sessions)
    assert (audit.action, audit.actor_user_id, audit.after_value["mode"]) == (
        "report_summary_export_xlsx", viewer.id, "latest")


async def test_a_person_lists_their_own_exports_and_a_member_reads_any(
        client, sessions, project, viewer, lead, outsider):
    now = datetime.now(timezone.utc)

    async def export(owner, hours, **values):
        return await save(sessions, ReportExport(**{
            "id": uuid.uuid4(), "project_id": project.id, "requested_by_id": owner.id, "report": "summary",
            "format": "pdf", "params": {"mode": "window"}, "status": "queued", "attempts": 0,
            "requested_at": now - timedelta(hours=hours), "expires_at": now + timedelta(hours=1), **values}))

    older = await export(viewer, 2, status="completed", filename="summary.pdf")
    newer = await export(viewer, 1, status="failed", error="The report could not be drawn")
    await export(viewer, 3, expires_at=now - timedelta(minutes=1))
    theirs = await export(lead, 0)

    listed = await client.get(f"{REPORTS}/summary/exports", headers=auth(viewer), params={"project_id": str(project.id)})
    assert [row["id"] for row in listed.json()] == [str(newer.id), str(older.id)], listed.text
    assert [(row["retryable"], row["download_url"]) for row in listed.json()] == [
        (True, None), (False, f"{REPORTS}/summary/exports/{older.id}/download")]
    read = await client.get(f"{REPORTS}/summary/exports/{theirs.id}", headers=auth(viewer))
    assert (read.status_code, read.json()["status"]) == (200, "queued"), read.text
    administrator = await make_user(sessions, UserRole.ADMIN)
    for person, export_id, status in ((outsider, theirs.id, 403), (viewer, uuid.uuid4(), 404),
                                      (administrator, uuid.uuid4(), 404)):
        assert (await client.get(f"{REPORTS}/summary/exports/{export_id}", headers=auth(person))).status_code == status
