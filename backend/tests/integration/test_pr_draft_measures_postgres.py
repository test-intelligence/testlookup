"""Project-scoped PR review measures and opted-in notification staging."""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete, select, update

from app.models.postgres import (
    AgentRun,
    ChangeRequestSettings,
    GenerationBatch,
    ManagedTestCase as Case,
    NotificationLog,
    NotificationPreference as Pref,
    ProjectMember,
)
from app.routers.change_requests import router
from app.services import (
    pr_draft_notifications as notices,
    rag_review_service as reviews,
    pr_draft_measures as measures,
)
from tests.integration.pr_draft_world import world as world
from tests.integration.test_pr_draft_generation_postgres import generating as generating
from tests.integration.test_pr_draft_material_postgres import ready as ready
from tests.integration.test_pr_draft_persistence_postgres import (
    disable_score as disable_score,
    save,
    two_cases,
)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.parametrize("generating", [2], indirect=True),
]


@pytest.fixture
async def reports(generating):
    w = generating
    w.app.include_router(router)
    w.url = f"/api/v1/projects/{w.pid}/change-requests/measures"
    try:
        yield w
    finally:
        # Notifications outlive project deletion. Remove this fixture's logs
        # before its user-wide preferences cascade in the outer fixture.
        async with w.sessions.begin() as db:
            await db.execute(delete(NotificationLog).filter_by(project_id=w.pid))


async def get(w, **params):
    response = await w.client.get(w.url, params=params)
    assert response.status_code == 200, response.text[:200]
    return response.json()


async def test_only_effective_project_leads_can_read_empty_window(reports):
    w = reports
    data = await get(w)
    groups = data.pop("trust")
    assert [group["authorship"] for group in groups] == ["agent", "person", "unknown"]
    assert all(
        not group["accepted"]["total"] and group["accepted"]["percent"] is None
        for group in groups
    )
    assert data == dict(
        days=30,
        authorship_counts={"unknown": 1},
        accepted=0,
        confirmed_bugs=0,
        dismissed_bugs=0,
        rejected=0,
        acceptance_percent=None,
        acceptance_limit=50,
        below_limit=False,
        rejection_reasons={},
        median_review_seconds=None,
        unreviewed_prs=None,
        cost_usd=None,
        cost_basis=None,
    )
    for invalid in [0, 366]:
        assert (await w.client.get(w.url, params={"days": invalid})).status_code == 422
    assert (
        await w.client.get(w.url.replace(str(w.pid), str(w.other)))
    ).status_code == 403
    for actor in (w.tester, w.limited):
        w.actor = actor
        assert (await w.client.get(w.url)).status_code == 403
    w.actor = w.admin
    assert await get(w) == dict(data, trust=groups)


async def test_decisions_use_review_time_and_exclude_pending_and_other_projects(
    reports,
):
    w = reports
    saved = await save(w, two_cases())
    first, second = saved.case_ids
    data = await get(w)
    assert data["unreviewed_prs"] == 1 and data["acceptance_percent"] is None
    async with w.sessions.begin() as db:
        await reviews.reject_case(db, saved.batch_id, first, "too vague", w.lead)
    partial = await get(w)
    assert partial["acceptance_percent"] == 0 and partial["below_limit"]
    assert partial["unreviewed_prs"] == 1 and partial["rejection_reasons"] == {
        "too vague": 1
    }
    now = datetime.now(timezone.utc)
    async with w.sessions.begin() as db:
        await reviews.accept_case(db, saved.batch_id, second, None, w.admin)
        batch = await db.get(GenerationBatch, saved.batch_id)
        batch.completed_at = now - timedelta(hours=3)
        for cid, minutes in [(first, 20), (second, 40)]:
            case = await db.get(Case, cid)
            case.pr_decided_at = batch.completed_at + timedelta(minutes=minutes)
        db.add_all(
            [
                AgentRun(
                    status="completed",
                    agent_id="pr_test_drafts",
                    project_id=w.other,
                    cost_usd=300,
                    usage_status="reported",
                ),
                AgentRun(
                    status="completed",
                    agent_id="other",
                    project_id=w.pid,
                    cost_usd=400,
                    usage_status="reported",
                ),
                AgentRun(
                    status="completed",
                    agent_id="pr_test_drafts",
                    project_id=w.pid,
                    cost_usd=12,
                    usage_status="reported",
                    created_at=now - timedelta(days=10),
                ),
                AgentRun(
                    status="completed",
                    agent_id="pr_test_drafts",
                    project_id=w.pid,
                    cost_usd=0.023,
                    usage_status="reported",
                ),
            ]
        )
    both = await get(w, days=7)
    assert both["unreviewed_prs"] == 0 and both["acceptance_percent"] == 50
    assert not both["below_limit"] and both["median_review_seconds"] == 30 * 60
    assert both["cost_usd"] == 0.023 and both["cost_basis"] == "reported"
    async with w.sessions.begin() as db:
        (await db.get(ChangeRequestSettings, w.pid)).acceptance_limit = 65
        (await db.get(Case, first)).pr_decided_at = now - timedelta(days=9)
    longer = await get(w)
    assert longer["below_limit"] and longer["cost_usd"] == pytest.approx(12.023)
    assert longer["median_review_seconds"] == 40 * 60
    recent = await get(w, days=1)
    assert recent["acceptance_percent"] == 100 and recent["rejected"] == 0
    assert recent["rejection_reasons"] == {}
    async with w.sessions() as db:
        later = await measures.measure(db, w.pid, 30, now=now + timedelta(days=50))
        assert later.median_review_seconds is None and later.cost_usd is None


async def test_reviewer_alerts_are_opt_in_idempotent_and_rechecked_after_role_loss(
    reports,
):
    w = reports
    async with w.sessions.begin() as db:
        for actor in [w.lead, w.limited, w.tester, w.admin]:
            db.add(
                Pref(
                    user_id=actor.id,
                    channel="email",
                    project_id=w.pid if actor != w.lead else None,
                    events=[notices.EVENT.value]
                    if actor != w.admin
                    else ["run_failed"],
                )
            )
        db.add(
            Pref(
                user_id=w.lead.id,
                project_id=w.pid,
                channel="teams",
                events=[notices.EVENT.value],
                enabled=False,
            )
        )
    saved = await save(w, two_cases())
    async with w.sessions.begin() as db:
        await notices.stage(db, await db.get(GenerationBatch, saved.batch_id))
        logs = (
            await db.scalars(select(NotificationLog).filter_by(project_id=w.pid))
        ).all()
        assert len(logs) == 1
        row = logs[0]
        assert row.user_id == w.lead.id and row.status == "pending"
        assert row.event_type == "pr.drafts_ready" and str(saved.batch_id) in row.body
        assert "2 draft tests" in row.body and w.source.change.title not in row.body
        assert not await notices.disallowed(db, logs)
        pref = await db.get(Pref, row.preference_id)
        pref.events = []
        await db.flush()
        assert await notices.disallowed(db, logs) == {row.id}
        pref.events = [notices.EVENT.value]
        await db.execute(
            update(ProjectMember)
            .filter_by(user_id=w.lead.id, project_id=w.pid)
            .values(role="VIEWER")
        )
        assert await notices.disallowed(db, logs) == {row.id}


@pytest.mark.parametrize(
    "change,expected",
    [
        ("unchanged", "sent"),
        ("unsubscribed", "failed"),
        ("downgraded", "failed"),
        ("temporary", "pending"),
    ],
)
async def test_relay_respects_review_access_and_current_subscription(
    reports, monkeypatch, change, expected
):
    from app.services.notification import manager

    w = reports
    async with w.sessions.begin() as db:
        pref = Pref(
            user_id=w.lead.id,
            project_id=w.pid,
            channel="email",
            events=[notices.EVENT.value],
        )
        db.add(pref)
    saved = await save(w, two_cases())
    async with w.sessions.begin() as db:
        if change == "unsubscribed":
            (await db.get(Pref, pref.id)).events = ["run_failed"]
        elif change == "downgraded":
            await db.execute(
                update(ProjectMember)
                .filter_by(user_id=w.lead.id, project_id=w.pid)
                .values(role="VIEWER")
            )
    outcome = (
        ("failed", "temporary failure") if change == "temporary" else ("sent", None)
    )
    dispatch = AsyncMock(return_value=outcome)
    monkeypatch.setattr(manager, "AsyncSessionLocal", w.sessions)
    monkeypatch.setattr(manager, "_dispatch_to_channel", dispatch)
    monkeypatch.setattr(
        manager.email_service,
        "_get_smtp_cfg",
        AsyncMock(return_value={"enabled": True}),
    )
    await manager.relay_pending_notification_deliveries()
    sent = [
        call.args for call in dispatch.await_args_list if call.args[0].id == pref.id
    ]
    if change in {"unchanged", "temporary"}:
        assert len(sent) == 1
        assert str(saved.batch_id) in sent[0][3] and sent[0][4] == notices.EVENT
    else:
        assert not sent
    async with w.sessions() as db:
        log = await db.scalar(select(NotificationLog).filter_by(preference_id=pref.id))
        assert log.status == expected
        assert (log.next_delivery_at is not None) == (expected == "pending")


async def test_reasoned_zero_drafts_never_notify(reports):
    w = reports
    async with w.sessions.begin() as db:
        db.add(
            Pref(
                user_id=w.lead.id,
                project_id=w.pid,
                channel="email",
                events=[notices.EVENT.value],
            )
        )
    await save(w, {"behaviours": [], "cases": [], "reason": "Already covered"})
    async with w.sessions() as db:
        assert not await db.scalar(select(NotificationLog).filter_by(project_id=w.pid))
