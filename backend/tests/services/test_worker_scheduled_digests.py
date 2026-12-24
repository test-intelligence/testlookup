"""The scheduled digest job, from a due subscription to the mail, the refusal or the retry.

Real: who may receive it (account, membership, role), the claim, the mail body, the log row and the next
date. Replaced: the weekly figures (``generate_digest``) and the last step, the SMTP or webhook send.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app.models.postgres import (
    AppSetting,
    DigestSubscription,
    FlakyQuarantineRequest,
    NotificationLog,
    NotificationPreference,
    ProjectMember,
    User,
)
from app.models.postgres import TestCase as CaseRow
from app.models.postgres import TestRun as RunRow
from app.worker import tasks
from tests.worker_session_fakes import WorkerDb

TABLES = [
    "users", "projects", "project_members", "digest_subscriptions", "notification_logs", "notification_preferences",
    "email_report_preferences", "email_report_role_policies", "app_settings", "secret_refs",
    "flaky_quarantine_requests", "test_runs", "test_cases",
]
FIGURES = {"project_name": "Shop", "total_runs": 12, "avg_pass_rate": 91.5, "is_zero_change": False}


@pytest.fixture
def world(monkeypatch):
    db = WorkerDb(TABLES, monkeypatch)
    box = SimpleNamespace(db=db, project=db.project("shop"), mails=[], posts=[], built=[], retro=True, while_building=None)

    async def generate(_db: Any, project_id: Any, period: str = "weekly", **options: Any) -> dict[str, Any]:
        box.built.append((project_id, period, options.get("since")))
        if box.while_building:
            await box.while_building()
        return {**FIGURES, "period": period, "generated_at": "2026-12-07T07:00:00+00:00"}

    async def enabled(key: str, *, db: Any = None, project_id: Any = None, **_kw: Any) -> bool:
        return key == "weekly_retro_digest" and box.retro and project_id == box.project

    async def mail(**kwargs: Any) -> None:
        box.mails.append(kwargs)

    async def post(**kwargs: Any) -> None:
        box.posts.append(kwargs)

    async def model() -> Any:
        async def ainvoke(_prompt: str) -> Any:
            return SimpleNamespace(content="A calm week: checkout is stable again.")

        return SimpleNamespace(ainvoke=ainvoke)

    monkeypatch.setattr("app.services.digest_content_service.generate_digest", generate)
    monkeypatch.setattr("app.services.retro_digest_service.generate_digest", generate)
    monkeypatch.setattr("app.services.feature_flags.is_enabled", enabled)
    monkeypatch.setattr("app.services.llm_factory.get_llm", model)
    monkeypatch.setattr("app.core.config.settings.AI_OFFLINE_MODE", False)
    monkeypatch.setattr("app.services.notification.email_service.send_html_email_with_attachments", mail)
    monkeypatch.setattr("app.services.notification.slack_service.send_notification", post)
    monkeypatch.setattr("app.services.notification.teams_service.send_notification", post)
    db.add(AppSetting(key="smtp_config", value={"enabled": True, "host": "mail.example.test"}))
    yield box
    db.close()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _user(world: SimpleNamespace, name: str, *, role: str = "QA_ENGINEER", member: bool = True) -> uuid.UUID:
    uid = uuid.uuid4()
    world.db.add(User(id=uid, email=f"{name}@example.test", username=name, hashed_password="-", role=role))
    if member:
        world.db.add(ProjectMember(user_id=uid, project_id=world.project, role=role))
    return uid


def _subscribe(world: SimpleNamespace, user: uuid.UUID, **fields: Any) -> uuid.UUID:
    row = {"id": uuid.uuid4(), "user_id": user, "project_id": world.project, "name": "digest", "schedule": "WEEKLY",
           "channel": "email", "next_delivery_at": _now() - timedelta(hours=1),
           "created_at": _now() - timedelta(days=30), **fields}
    world.db.add(DigestSubscription(**row))
    return row["id"]


def _subscription(world: SimpleNamespace, sub_id: uuid.UUID) -> DigestSubscription:
    [row] = world.db.all(DigestSubscription, DigestSubscription.id == sub_id)
    return row


def _log(world: SimpleNamespace) -> NotificationLog:
    [row] = world.db.all(NotificationLog)
    return row


def _dispatch() -> None:
    tasks.dispatch_scheduled_digests.run()


# ── the weekly retro ─────────────────────────────────────────────────────────


def _a_week_of_results(world: SimpleNamespace) -> None:
    """One test that passed last week and fails now, one still passing, and one test released from quarantine."""
    last_week, this_week = uuid.uuid4(), uuid.uuid4()
    world.db.add(RunRow(id=last_week, project_id=world.project, build_number="1"),
                 RunRow(id=this_week, project_id=world.project, build_number="2"))
    for run, days, results in ((last_week, 9, {"pay": "PASSED", "search": "PASSED"}),
                               (this_week, 1, {"pay": "FAILED", "search": "PASSED", "new": "FAILED"})):
        world.db.add(*[CaseRow(test_run_id=run, test_fingerprint=name, test_name=name, status=status,
                                created_at=_now() - timedelta(days=days)) for name, status in results.items()])
    world.db.add(FlakyQuarantineRequest(project_id=world.project, test_fingerprint="cart", test_name="cart",
                                        status="RELEASED", updated_at=_now() - timedelta(days=2)))


def test_a_retro_subscriber_is_mailed_the_week_in_review(world):
    _a_week_of_results(world)
    sub = _subscribe(world, _user(world, "ana"), schedule="WEEKLY_RETRO")
    _dispatch()
    [mail] = world.mails
    assert mail["to_email"] == "ana@example.test"
    for part in (mail["html_body"], mail["text_body"]):
        assert "Week in review" in part and "checkout is stable again" in part
    assert "1 flaky tests recovered" in mail["text_body"] and "1 new regressions vs. last week" in mail["text_body"]
    row = _subscription(world, sub)
    assert (row.delivery_count, row.last_delivery_outcome) == (1, "sent")
    assert timedelta(days=6, hours=23) < row.next_delivery_at - _now() <= timedelta(days=7)


def test_where_the_retro_is_switched_off_its_subscriber_gets_the_plain_weekly_digest(world):
    world.retro = False
    _subscribe(world, _user(world, "ana"), schedule="WEEKLY_RETRO")
    _dispatch()
    [mail] = world.mails
    assert "Week in review" not in mail["html_body"] and "Shop" in mail["html_body"]
    assert world.built == [(world.project, "weekly", None)]
    assert _log(world).status == "sent"


@pytest.mark.xfail(strict=True, reason=(
    "BUG: digest_content_service.render_digest_text never reads retro_narrative / released_flaky, so a 'Weekly Retro' "
    "sent to Slack or Teams is the plain weekly digest. Settings > Digests offers the retro on both channels"))
@pytest.mark.parametrize("channel", ["slack", "teams"])
def test_a_retro_sent_to_a_chat_channel_contains_the_week_in_review(world, channel):
    user = _user(world, "ana")
    world.db.add(NotificationPreference(user_id=user, project_id=world.project, channel=channel, enabled=True, events=[],
                                        **{f"{channel}_webhook_url": "https://chat.example.test/ana"}))
    _subscribe(world, user, schedule="WEEKLY_RETRO", channel=channel)
    _dispatch()
    [post] = world.posts
    assert "checkout is stable again" in post["body"]


# ── who gets what ────────────────────────────────────────────────────────────


def test_a_workspace_digest_mail_carries_no_project_data_and_goes_to_an_admin_only(world):
    admin, member = _user(world, "root", role="ADMIN", member=False), _user(world, "ana")
    _subscribe(world, admin, project_id=None)
    refused = _subscribe(world, member, project_id=None)
    _dispatch()
    [mail] = world.mails
    assert mail["to_email"] == "root@example.test"
    assert "Your scheduled quality digest is ready." in mail["text_body"]
    assert world.built == [], "one project's disclosure rules cannot be applied to the whole workspace"
    [log] = world.db.all(NotificationLog, NotificationLog.user_id == member)
    assert log.status == "skipped" and "requires ADMIN" in log.error_detail
    assert _subscription(world, refused).delivery_count == 0


def test_a_subscription_whose_account_is_gone_is_closed_without_costing_the_others(world):
    orphan = _subscribe(world, uuid.uuid4(), next_delivery_at=_now() - timedelta(hours=2))
    _subscribe(world, _user(world, "ana"))
    _dispatch()
    assert [mail["to_email"] for mail in world.mails] == ["ana@example.test"]
    row = _subscription(world, orphan)
    assert (row.last_delivery_outcome, row.pending_delivery_since_at, row.delivery_count) == ("skipped", None, 0)
    assert row.next_delivery_at > _now()


@pytest.mark.xfail(strict=True, reason=(
    "BUG: tasks.py dispatch_scheduled_digests writes 'Skipped - no changes since last digest' for EVERY skipped "
    "digest. GET /notifications/history returns that text without error_detail, so somebody who was removed from "
    "the project is told that nothing changed"))
def test_somebody_who_lost_the_project_is_not_told_that_nothing_changed(world):
    _subscribe(world, _user(world, "ana", member=False))
    _dispatch()
    log = _log(world)
    assert log.status == "skipped" and "can no longer access" in log.error_detail
    assert "no changes" not in log.body


# ── deliveries that fail ─────────────────────────────────────────────────────


def test_while_mail_is_switched_off_a_digest_is_retried_soon_and_loses_no_day(world):
    sent_before = _now() - timedelta(days=8)
    sub = _subscribe(world, _user(world, "ana"), last_delivered_at=sent_before, delivery_count=3)
    [smtp] = world.db.all(AppSetting)
    world.db.run(_set(world, AppSetting, AppSetting.key == smtp.key, value={"enabled": False}))
    _dispatch()
    assert world.mails == []
    assert (_log(world).status, _log(world).error_detail) == ("failed", "SMTP is disabled")
    row = _subscription(world, sub)
    assert (row.last_delivered_at, row.delivery_count) == (sent_before, 3)
    assert timedelta(minutes=14) < row.next_delivery_at - _now() <= timedelta(minutes=15)

    world.db.run(_set(world, AppSetting, AppSetting.key == smtp.key, value={"enabled": True}))
    world.db.run(_set(world, DigestSubscription, DigestSubscription.id == sub, next_delivery_at=_now()))
    _dispatch()
    assert len(world.mails) == 1
    assert [since for *_, since in world.built] == [sent_before, sent_before], "the retry covers the same days"
    assert _subscription(world, sub).delivery_count == 4


@pytest.mark.parametrize("channel", ["slack", "teams"])
def test_a_chat_digest_without_any_webhook_is_a_failed_delivery(world, channel):
    sub = _subscribe(world, _user(world, "ana"), channel=channel)
    _dispatch()
    assert world.posts == [] and world.mails == []
    assert _log(world).error_detail == f"No {channel} webhook URL configured"
    row = _subscription(world, sub)
    assert (row.last_delivery_outcome, row.delivery_count) == ("failed", 0)
    assert row.next_delivery_at - _now() <= timedelta(minutes=15)


def test_a_digest_another_worker_has_just_claimed_is_not_sent_a_second_time(world):
    first = _subscribe(world, _user(world, "ana"))
    second = _subscribe(world, _user(world, "ben"))
    taken: list[uuid.UUID] = []

    async def the_other_worker() -> None:
        """While one digest is built, another worker claims the one still waiting."""
        if not taken:
            busy = [row.id for row in await _rows(world) if row.last_delivery_outcome == "generating"]
            taken.append(second if first in busy else first)
            await _set(world, DigestSubscription, DigestSubscription.id == taken[0],
                       next_delivery_at=_now() + timedelta(days=7), delivery_count=1)

    world.while_building = the_other_worker
    _dispatch()
    assert len(world.mails) == 1 and len(world.db.all(NotificationLog)) == 1
    assert [_subscription(world, sub).delivery_count for sub in (first, second)] == [1, 1]


def test_a_dispatch_that_cannot_read_the_subscriptions_fails_the_task(world, monkeypatch):
    def unavailable() -> Any:
        raise ConnectionError("database is starting up")

    monkeypatch.setattr("app.db.postgres.AsyncSessionLocal", unavailable)
    assert isinstance(tasks.dispatch_scheduled_digests.apply().result, ConnectionError)


async def _rows(world: SimpleNamespace) -> list[DigestSubscription]:
    from sqlalchemy import select

    async with world.db.session() as db:
        return list((await db.execute(select(DigestSubscription))).scalars().all())


async def _set(world: SimpleNamespace, model: Any, where: Any, **values: Any) -> None:
    from sqlalchemy import update

    async with world.db.session() as db:
        await db.execute(update(model).where(where).values(**values))
        await db.commit()
