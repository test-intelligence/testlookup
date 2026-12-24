"""Notifications at the moment of delivery: who still may get one, and what is recorded when none can be sent.

A queued notification can wait for hours. By then its owner may have left the project, its webhook may be gone or its
AI text may no longer be allowed out. The rows and queries are real; only the mail server and the webhooks are not.
"""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.core.config import settings
from app.core.deps import _API_KEY_BOUND_PROJECT_ATTR
from app.models.postgres import (
    AccessAuditLog,
    DigestSubscription,
    EmailReportPreference,
    EmailReportRolePolicy,
    NotificationLog,
    NotificationPreference,
    Project,
    ProjectMember,
    ServiceOwnershipRule,
    User,
)
from app.models.postgres import NotificationEventType as Event
from app.services import notification_routing, notification_service, report_distribution_policy
from app.services import notification_transitions as transitions
from app.services.notification import manager
from app.services.review_envelope import ReviewEnvelope
from tests.agents.agent_sqlite import aware_datetimes, sqlite_sessions

HOOK = "https://hooks.example.test/services/T0/private-part"
TEAM, EXPLICIT, REVIEW = (
    manager._TEAM_ROUTE_METADATA_KEY, manager._EXPLICIT_ROUTE_METADATA_KEY, manager._REVIEW_GATE_METADATA_KEY,
)


@pytest.fixture
async def world(monkeypatch):
    """Real rows. ``sent`` holds every message that left; ``smtp`` is the mail server setting."""
    aware_datetimes(monkeypatch)
    sent, smtp = [], {"enabled": True}

    def provider(channel, address):
        async def send_notification(**kw):
            sent.append(SimpleNamespace(channel=channel, to=kw.pop(address), **kw))
        return send_notification

    for service, channel, address in (
        (manager.email_service, "email", "to"), (manager.slack_service, "slack", "webhook_url"),
        (manager.teams_service, "teams", "webhook_url"),
    ):
        monkeypatch.setattr(service, "send_notification", provider(channel, address))
    monkeypatch.setattr(manager.email_service, "_get_smtp_cfg", AsyncMock(return_value=smtp))
    async with sqlite_sessions(
        AccessAuditLog, DigestSubscription, EmailReportPreference, EmailReportRolePolicy, NotificationLog,
        NotificationPreference, Project, ProjectMember, User,
    ) as maker:
        monkeypatch.setattr(manager, "AsyncSessionLocal", maker)
        yield SimpleNamespace(maker=maker, sent=sent, smtp=smtp)


async def _add(world, *rows):
    async with world.maker() as db:
        db.add_all(rows)
        await db.commit()
    return rows[0]


async def _project(world) -> uuid.UUID:
    return (await _add(world, Project(id=uuid.uuid4(), name="Shop", slug=uuid.uuid4().hex))).id


async def _member(world, *projects, name="ada", **values) -> uuid.UUID:
    user_id = uuid.uuid4()
    await _add(
        world,
        User(**{"id": user_id, "email": f"{name}@example.com", "username": name, "hashed_password": "x",
                "role": "QA_ENGINEER", "is_active": True, **values}),
        *[ProjectMember(user_id=user_id, project_id=project_id, role="QA_ENGINEER") for project_id in projects],
    )
    return user_id


async def _preference(world, user_id, project_id, *events, **values) -> uuid.UUID:
    return (await _add(world, NotificationPreference(**{
        "id": uuid.uuid4(), "user_id": user_id, "project_id": project_id, "channel": "email", "enabled": True,
        "events": [event.value for event in events], **values,
    }))).id


async def _queued(world, project_id, **values) -> uuid.UUID:
    return (await _add(world, NotificationLog(**{
        "id": uuid.uuid4(), "project_id": project_id, "delivery_key": uuid.uuid4().hex, "channel": "email",
        "event_type": Event.TEST_RECOVERED.value, "title": "1 test recovered", "body": "test_pay is green again",
        "status": "pending", "delivery_attempts": 0, **values,
    }))).id


async def _all(world, model, *where):
    async with world.maker() as db:
        return (await db.execute(select(model).where(*where))).scalars().all()


async def _row(world, row_id) -> NotificationLog:
    [row] = await _all(world, NotificationLog, NotificationLog.id == row_id)
    return row


# ── the relay: messages with a stored destination ────────────────────────────


async def test_a_team_message_goes_to_its_own_webhook_and_the_webhook_is_not_kept(world):
    row_id = await _queued(world, await _project(world), delivery_metadata={
        "build_number": "42", TEAM: {"team_name": "payments", "channel_type": "teams", "target": HOOK},
    })

    outcome = await manager.relay_pending_notification_deliveries()

    row, [message] = await _row(world, row_id), world.sent
    assert outcome == {"claimed": 1, "sent": 1, "retrying": 0, "failed": 0}
    # A team's webhook is the team's own: the deployment-wide private-address list must not apply to it.
    assert (message.channel, message.to, message.deployment_wide) == ("teams", HOOK, False)
    assert (row.status, row.error_detail, row.delivery_metadata) == ("sent", None, {"build_number": "42"})
    assert message.metadata == {"build_number": "42"}


@pytest.mark.parametrize(
    ("route", "mail_is_on", "reason"),
    [
        ({"channel_type": "slack", "target": ""}, True, "Notification delivery target is missing"),
        ({"channel_type": "email", "target": "pay@example.com"}, False, "SMTP is not configured — no email was sent"),
        ({"channel_type": "pager", "target": HOOK}, True, "pager delivery failed: exception_type=ValueError"),
    ],
)
async def test_a_message_that_cannot_be_sent_says_why_and_is_tried_again(world, route, mail_is_on, reason):
    world.smtp["enabled"] = mail_is_on
    row_id = await _queued(world, await _project(world), delivery_metadata={TEAM: route})

    outcome = await manager.relay_pending_notification_deliveries()

    row = await _row(world, row_id)
    assert (outcome["sent"], outcome["retrying"], world.sent) == (0, 1, [])
    assert (row.status, row.delivery_attempts, row.sent_at) == ("pending", 1, None)
    assert row.error_detail.startswith(reason)
    assert "private-part" not in row.error_detail
    assert row.next_delivery_at is not None
    assert row.delivery_metadata == {TEAM: route}  # the next try still knows where to


async def test_a_team_message_that_fails_for_good_reaches_the_projects_own_subscribers(world):
    project_id = await _project(world)
    subscriber = await _member(world, project_id)
    await _preference(world, subscriber, project_id, Event.TEST_RECOVERED)
    row_id = await _queued(world, project_id, delivery_attempts=manager._MAX_DURABLE_DELIVERY_ATTEMPTS - 1, delivery_metadata={
        TEAM: {"team_name": "payments", "channel_type": "slack", "target": "", "fallback": {
            "delivery_scope": "run-1:team-fallback:payments", "events": ["retired.event", Event.TEST_RECOVERED.value],
            "title": "1 test recovered (no team channel)", "body": "test_pay is green again", "metadata": {},
        }},
    })

    last_try = await manager.relay_pending_notification_deliveries()
    fallback = await manager.relay_pending_notification_deliveries()

    row = await _row(world, row_id)
    assert (last_try["failed"], row.status, row.routing_fallback) == (1, "failed", "delivery_failed")
    assert (fallback["sent"], [(m.to, m.title) for m in world.sent]) == (
        1, [("ada@example.com", "1 test recovered (no team channel)")],
    )


async def _digest(world, project_id, owner, **values) -> dict:
    subscription = await _add(world, DigestSubscription(**{
        "id": uuid.uuid4(), "user_id": owner, "project_id": project_id, "name": "Weekly", "is_active": True, **values,
    }))
    return {"channel_type": "email", "target": "as-staged@example.com", "digest_subscription_id": str(subscription.id)}


async def test_a_digest_goes_to_its_owners_current_address(world):
    project_id = await _project(world)
    route = await _digest(world, project_id, await _member(world, project_id, name="new-address"))
    await _queued(world, project_id, delivery_metadata={EXPLICIT: route})

    await manager.relay_pending_notification_deliveries()

    assert [message.to for message in world.sent] == ["new-address@example.com"]


@pytest.mark.parametrize(
    ("subscription", "owner"),
    [({"is_paused": True}, {}), ({}, {"is_active": False}), ({}, {"is_service_account": True})],
)
async def test_a_digest_is_held_back_once_it_is_paused_or_its_owner_may_not_read_reports(world, subscription, owner):
    project_id = await _project(world)
    route = await _digest(world, project_id, await _member(world, project_id, **owner), **subscription)
    row_id = await _queued(world, project_id, delivery_metadata={EXPLICIT: route})

    await manager.relay_pending_notification_deliveries()

    row = await _row(world, row_id)
    assert (world.sent, row.status) == ([], "pending")
    assert row.error_detail == manager._DIGEST_NOT_DELIVERABLE


# ── the relay: messages to a person's own subscription ───────────────────────


@pytest.mark.parametrize(
    ("case", "status", "reason"),
    [
        ("deleted subscription", "pending", "Notification preference no longer exists"),
        ("left the project", "pending", "Notification preference no longer exists"),
        ("service account", "pending", "Report recipient can no longer access this project"),
        ("unknown event", "pending", "Unsupported notification event: retired.event"),
        ("tries used up", "failed", "delivery_attempts_exhausted"),
    ],
)
async def test_a_message_nobody_may_receive_is_not_sent_and_says_why(world, case, status, reason):
    project_id = await _project(world)
    owner = await _member(
        world, *([] if case == "left the project" else [project_id]), is_service_account=case == "service account",
    )
    preference = await _preference(world, owner, project_id, Event.TEST_RECOVERED)
    row_id = await _queued(
        world, project_id, user_id=owner, preference_id=None if case == "deleted subscription" else preference,
        **({"event_type": "retired.event"} if case == "unknown event" else {}),
        **({"delivery_attempts": manager._MAX_DURABLE_DELIVERY_ATTEMPTS} if case == "tries used up" else {}),
    )

    await manager.relay_pending_notification_deliveries()

    row = await _row(world, row_id)
    assert (world.sent, row.status, row.sent_at) == ([], status, None)
    assert row.error_detail.startswith(reason)


# ── AI text that waited for a review ─────────────────────────────────────────

AI_TEXT = "Checkout regressed because the payment stub timed out."
GATE = {
    "original_summary": AI_TEXT, "accepted_body_prefix": "Release signal: NO GO.\n\n", "ai_generated": True,
    "original_executive_panel": {"status_signal": "NO_GO"}, "pipeline_run_id": str(uuid.UUID(int=1)),
    "evidence_bundle_sha256": "a" * 64,
}


@pytest.mark.parametrize("review_required", [True, False])
async def test_when_the_review_check_breaks_ai_text_leaves_only_where_no_review_is_required(
    world, monkeypatch, review_required,
):
    monkeypatch.setattr(settings, "REVIEW_GATE_ENFORCED", review_required)
    monkeypatch.setattr(report_distribution_policy, "gate_ai_summary_text", AsyncMock(side_effect=RuntimeError("down")))
    await _queued(world, await _project(world), run_id=uuid.uuid4(), delivery_metadata={
        "project_name": "Shop", "build_number": "42", "pass_rate": 80.0, "failed_tests": 2, REVIEW: GATE,
        EXPLICIT: {"channel_type": "slack", "target": HOOK},
    })

    await manager.relay_pending_notification_deliveries()

    [message] = world.sent
    if review_required:
        assert message.body == (
            "2 failures detected in Shop (build 42, 80.0% pass rate).\n\n"
            + report_distribution_policy.REVIEW_PENDING_NOTICE
        )
        assert message.metadata["executive_panel"] is None
        assert AI_TEXT not in json.dumps(message.metadata) and "NO_GO" not in json.dumps(message.metadata)
    else:
        assert message.body == f"Release signal: NO GO.\n\n{AI_TEXT}"
        assert message.metadata["executive_panel"] == {"status_signal": "NO_GO"}


async def test_a_message_whose_run_was_deleted_goes_out_as_staged_without_the_withheld_text(world):
    await _queued(world, await _project(world), body="Awaiting review.", run_id=None, delivery_metadata={
        REVIEW: GATE, EXPLICIT: {"channel_type": "slack", "target": HOOK},
    })

    await manager.relay_pending_notification_deliveries()

    assert [(message.body, message.metadata) for message in world.sent] == [("Awaiting review.", {})]


# ── immediate notifications ──────────────────────────────────────────────────


def _notify(project_id, run_id=None, event=Event.RUN_FAILED):
    return manager._load_and_notify(
        project_id, run_id, [event], lambda _event: ("Build 42 failed", "2 of 10 tests failed"),
        {"project_name": "Shop", "pass_rate": 80.0, "total_tests": 10, "failed_tests": 2},
    )


async def test_only_people_who_may_read_the_project_get_it_and_each_outcome_is_logged(world):
    project_id, other = await _project(world), await _project(world)
    ada, bot = await _member(world, project_id), await _member(world, project_id, name="bot", is_service_account=True)
    outsider = await _member(world, other, name="outsider")
    for user_id in (ada, bot, outsider):
        await _preference(world, user_id, None, Event.RUN_FAILED)

    await _notify(project_id)
    world.smtp["enabled"] = False
    await _notify(project_id)

    assert [message.to for message in world.sent] == ["ada@example.com"]
    logged = await _all(world, NotificationLog)
    assert {(row.user_id, row.project_id, row.status, row.error_detail, row.sent_at is not None) for row in logged} == {
        (ada, project_id, "sent", None, True),
        (ada, project_id, "failed", "SMTP is not configured — no email was sent", False),
    }


async def test_with_nobody_to_tell_nothing_is_sent_or_logged(world):
    project_id = await _project(world)
    bot = await _member(world, project_id, is_service_account=True)
    await _preference(world, bot, project_id, Event.RUN_FAILED)

    await _notify(project_id)
    await _notify(project_id, event=Event.RUN_PASSED)  # subscribed to nothing that happened

    assert world.sent == []
    assert await _all(world, NotificationLog) == []


async def test_a_mail_with_unreviewed_ai_content_is_audited_under_its_own_project(world, monkeypatch):
    project_id, other, run_id = await _project(world), await _project(world), uuid.uuid4()
    await _preference(world, await _member(world, project_id), project_id, Event.RUN_FAILED)
    unreviewed = report_distribution_policy.DistributionDecision(
        allowed=True, reason=report_distribution_policy.WOULD_REFUSE,
        envelope=ReviewEnvelope(ai_generated=True, state="pending_review", message="", review_id="review-1"),
    )
    monkeypatch.setattr(manager, "_build_run_reports", AsyncMock(return_value=(
        {}, [(unreviewed, run_id, str(project_id)), (unreviewed, uuid.uuid4(), str(other)), (None, run_id, str(project_id))],
    )))

    await _notify(project_id, run_id)

    [audit] = await _all(world, AccessAuditLog)
    assert (audit.project_id, audit.action) == (project_id, "ai_report.distribution_would_refuse")
    assert (audit.after_value["run_id"], audit.after_value["review_state"]) == (str(run_id), "pending_review")


# ── the preferences page ─────────────────────────────────────────────────────


async def test_a_key_bound_to_one_project_sees_only_that_projects_preferences(world):
    mine, other = await _project(world), await _project(world)
    ada, bob = await _member(world, mine, other), await _member(world, mine, name="bob")
    here = await _preference(world, ada, mine, teams_webhook_url="enc:v1:here")
    elsewhere = await _preference(world, ada, other, teams_webhook_url="enc:v1:elsewhere")
    everywhere = await _preference(world, ada, None, channel="slack")
    await _preference(world, bob, mine)

    async with world.maker() as db:
        user = await db.get(User, ada)
        signed_in = await notification_service.list_preferences(db, user)
        setattr(user, _API_KEY_BOUND_PROJECT_ATTR, mine)
        with_key = await notification_service.list_preferences(db, user)

    assert {pref.id for pref in signed_in} == {here, elsewhere, everywhere}
    assert [pref.id for pref in with_key] == [here]


# ── transitions: the owning team's channel, or the project's subscribers ─────


def _recovered(name, suite) -> transitions.TransitionEvent:
    return transitions.TransitionEvent(event=Event.TEST_RECOVERED.value, fingerprint=name, test_name=name, suite_name=suite)


async def _dispatch(db, project_id, events):
    return await transitions._dispatch_transition_events(
        db=db, run_id=uuid.UUID(int=7), project_id=project_id, project_name="Shop", build_number="42", events=events,
        cluster_by_tc={}, recent_failed_builds={}, delivery_scope="transition-run:7", owner_map=None,
        ownership_rules=[
            ServiceOwnershipRule(match_type="suite_name", match_pattern="pay*", service_name="pay", team_name="payments"),
            ServiceOwnershipRule(match_type="suite_name", match_pattern="find*", service_name="find", team_name="search"),
        ],
        team_channels={"payments": notification_routing.TeamChannelInfo("payments", "slack", HOOK)},
    )


async def test_each_change_is_announced_once_by_its_team_or_else_by_the_project(world):
    project_id = await _project(world)
    subscriber = await _member(world, project_id)
    await _preference(world, subscriber, project_id, Event.TEST_RECOVERED)
    events = [_recovered("test_card", "payments"), _recovered("test_query", "find-it"), _recovered("test_home", "ui")]

    async with world.maker() as db:
        nothing = await _dispatch(db, project_id, [])
        counts = await _dispatch(db, project_id, events)
        await _dispatch(db, project_id, events)  # the run is finalized again
        await db.commit()

    team, default = sorted(await _all(world, NotificationLog), key=lambda row: row.routed_team or "~")
    assert nothing == {"events": 0}
    assert (counts["events"], counts["team_batches"], counts["default_events"]) == (3, 1, 2)
    assert (team.routed_team, team.user_id, team.delivery_metadata[TEAM]["target"]) == ("payments", None, HOOK)
    assert "test_card" in team.body and "test_query" not in team.body
    assert (default.user_id, default.project_id) == (subscriber, project_id)
    assert "test_card" not in default.body and "test_query" in default.body and "test_home" in default.body
    # The project is told why the other two had no team channel of their own.
    assert "2 transitions without a team channel (1 no team channel, 1 unowned)" in default.body
