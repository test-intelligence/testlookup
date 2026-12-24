"""The message sent when a run's AI summary is ready: who gets it, what it may say, what a failure costs.

The run, the subscribers and the staged deliveries (which the relay sends later) are real rows. Replaced: the
Mongo summary document, the tagging that follows, and the review gate where a test needs it to fail.
"""
from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from app.models.postgres import DigestSubscription, NotificationLog, NotificationPreference, ProjectMember, User
from app.models.postgres import TestRun as RunRow
from app.services.notification import manager
from app.services.report_distribution_policy import REVIEW_PENDING_NOTICE
from app.worker import tasks
from tests.worker_session_fakes import WorkerDb

AI_TEXT = "Checkout regressed because the payment stub timed out."
PANEL = {"headline": "2 failures", "status_signal": "NO_GO", "risk_score": 81}


@pytest.fixture
def world(monkeypatch):
    db = WorkerDb(["users", "projects", "project_members", "test_runs", "notification_preferences", "digest_subscriptions",
                 "notification_logs", "app_settings", "release_test_run_links"], monkeypatch)
    box = SimpleNamespace(db=db, project=db.project("shop"), run=uuid.uuid4(), summary=None)

    class Summaries:
        async def find_one(self, query: dict[str, Any]) -> dict[str, Any] | None:
            return box.summary if str(query["test_run_id"]) == str(box.run) else None

    async def tags(_db: Any, _run: uuid.UUID) -> None:
        return None

    monkeypatch.setattr("app.db.mongo.get_mongo_db", lambda: {"run_summaries": Summaries()})
    monkeypatch.setattr("app.services.auto_tagging_service.auto_tag_after_analysis", tags)
    monkeypatch.setattr("app.core.config.settings.REVIEW_GATE_ENFORCED", False)
    yield box
    db.close()


def _run(world: SimpleNamespace, **counts: Any) -> None:
    world.db.add(RunRow(**{"id": world.run, "project_id": world.project, "build_number": "42", "total_tests": 10,
                           "passed_tests": 8, "failed_tests": 2, "pass_rate": 80.0, **counts}))


def _reader(world: SimpleNamespace, name: str, *, email: str | None = None, trigger: str | None = "all") -> uuid.UUID:
    """A project member, subscribed to per-run digests with ``trigger`` (``None`` = to the Slack event instead)."""
    uid = uuid.uuid4()
    world.db.add(
        User(id=uid, email=f"{name}@example.test" if email is None else email, username=name, hashed_password="-"),
        ProjectMember(user_id=uid, project_id=world.project),
        DigestSubscription(user_id=uid, project_id=world.project, name=name, schedule="PER_RUN", channel="email",
                           trigger_filter=trigger) if trigger else
        NotificationPreference(user_id=uid, project_id=world.project, channel="slack", enabled=True,
                               events=["ai_analysis_complete"]),
    )
    return uid


def _send(world: SimpleNamespace, text: str | None = AI_TEXT, *, ai: bool = True, pipeline: bool = True) -> Any:
    identity = {"pipeline_run_id": str(uuid.uuid4()), "evidence_bundle_sha256": "a" * 64} if pipeline else {}
    return tasks.dispatch_ai_summary_email.apply(args=[str(world.run), str(world.project), "42"], kwargs={
        **identity, "source_executive_summary": text, "source_executive_panel": PANEL if text else None,
        "source_summary_is_ai": ai if text else None})


def _staged(world: SimpleNamespace) -> dict[uuid.UUID, NotificationLog]:
    rows = world.db.all(NotificationLog)
    assert len({row.user_id for row in rows}) == len(rows), "one message for each reader"
    return {row.user_id: row for row in rows}


# ── who is told ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("failed", "pass_rate", "told"), [
    (0, 100.0, {"all"}),
    (1, 95.0, {"all", "failed_only"}),
    (1, 90.0, {"all", "failed_only"}),
    (2, 89.9, {"all", "failed_only", "degraded_only"}),
])
def test_each_digest_filter_gets_the_runs_it_asked_for(world, failed, pass_rate, told):
    """``degraded_only`` means a pass rate under 90, on the 0-100 scale the run stores."""
    _run(world, failed_tests=failed, passed_tests=10 - failed, pass_rate=pass_rate)
    readers = {_reader(world, trigger, trigger=trigger): trigger for trigger in ("all", "failed_only", "degraded_only")}
    assert _send(world, ai=False).successful()
    staged = _staged(world)
    assert {readers[user] for user in staged} == told
    assert all(row.body == AI_TEXT and row.delivery_metadata["pass_rate"] == pass_rate for row in staged.values())


def test_an_account_without_an_address_does_not_cost_the_others_their_digest(world):
    _run(world)
    _reader(world, "robot", email="")
    ana = _reader(world, "ana")
    assert _send(world, ai=False).successful()
    assert set(_staged(world)) == {ana}


def test_a_run_that_was_deleted_meanwhile_fails_the_task_and_tells_nobody(world):
    _reader(world, "ana")
    outcome = _send(world)
    assert outcome.failed() and f"{world.run} not found" in str(outcome.result)
    assert world.db.all(NotificationLog) == []


def test_a_dispatch_that_breaks_half_way_is_retried_without_telling_anyone_twice(world, monkeypatch):
    _run(world)
    readers = {_reader(world, "slack-reader", trigger=None), _reader(world, "ana")}
    stage, attempts = manager.stage_explicit_notification_deliveries, []

    async def fails_once(*args: Any, **kwargs: Any) -> None:
        attempts.append(len((await args[0].execute(select(NotificationLog.id))).all()))
        if len(attempts) == 1:
            raise ConnectionError("connection reset")
        await stage(*args, **kwargs)

    monkeypatch.setattr(manager, "stage_explicit_notification_deliveries", fails_once)
    assert _send(world, ai=False).successful()
    assert attempts == [1, 1], "the first reader was already staged when the attempt broke"
    assert set(_staged(world)) == readers


# ── what it may say ──────────────────────────────────────────────────────────


@pytest.fixture
def broken_gate(monkeypatch):
    async def gate(*_args: Any, **_kwargs: Any) -> Any:
        raise TimeoutError("review tables are locked")

    monkeypatch.setattr("app.services.report_distribution_policy.gate_ai_summary_text", gate)


def test_while_review_is_required_a_gate_that_cannot_answer_withholds_the_ai_text(world, broken_gate, monkeypatch):
    monkeypatch.setattr("app.core.config.settings.REVIEW_GATE_ENFORCED", True)
    _run(world)
    _reader(world, "ana"), _reader(world, "slack-reader", trigger=None)
    assert _send(world).successful()
    staged = _staged(world)
    assert len(staged) == 2, "the event still reaches people"
    for row in staged.values():
        assert row.body.endswith(REVIEW_PENDING_NOTICE) and AI_TEXT not in row.body and "NO GO" not in row.body
        assert row.delivery_metadata["executive_panel"] is None, "the panel carries the AI verdict too"


def test_while_review_is_optional_a_gate_that_cannot_answer_changes_nothing(world, broken_gate):
    _run(world)
    ana = _reader(world, "ana")
    assert _send(world).successful()
    assert _staged(world)[ana].body == AI_TEXT
    assert _staged(world)[ana].delivery_metadata["executive_panel"] == PANEL


def test_an_old_queued_message_that_does_not_name_its_pipeline_is_withheld_while_review_is_required(world, monkeypatch):
    """Without the pipeline nobody can say WHICH summary was reviewed, so the run's approval must not be used."""
    async def approves(_db: Any, *, summary_text: str, **_kwargs: Any) -> tuple[str, None]:
        return summary_text, None

    monkeypatch.setattr("app.services.report_distribution_policy.gate_ai_summary_text", approves)
    monkeypatch.setattr("app.core.config.settings.REVIEW_GATE_ENFORCED", True)
    world.summary = {"executive_summary": AI_TEXT, "executive_panel": PANEL}
    _run(world)
    ana = _reader(world, "ana")
    assert _send(world, text=None, pipeline=False).successful()
    row = _staged(world)[ana]
    assert (row.body, row.delivery_metadata["executive_panel"]) == (REVIEW_PENDING_NOTICE, None)


# ── runs that failed without a FAILED test ───────────────────────────────────


@pytest.mark.xfail(strict=True, reason=(
    "BUG: tasks.py dispatch_ai_summary_email reads failed_tests alone for the 'Failed Only' filter. A run with "
    "broken tests has status FAILED, but its 'Failed Only' subscribers are never told"))
def test_a_run_whose_tests_broke_reaches_the_readers_who_asked_for_failures(world):
    _run(world, passed_tests=7, failed_tests=0, broken_tests=3, pass_rate=70.0, status="FAILED")
    ana = _reader(world, "ana", trigger="failed_only")
    _send(world)
    assert set(_staged(world)) == {ana}


@pytest.mark.xfail(strict=True, reason=(
    "BUG: notification/manager.py dispatch_ai_summary_notifications says 'All N tests passed ... No issues detected.' "
    "whenever failed_tests is 0, so also when tests broke or when every test was skipped; the AI text is dropped"))
@pytest.mark.parametrize("counts", [
    {"passed_tests": 7, "broken_tests": 3, "pass_rate": 70.0, "status": "FAILED"},
    {"passed_tests": 0, "skipped_tests": 10, "pass_rate": 0.0},
], ids=["three broke", "all skipped"])
def test_nobody_is_told_that_all_tests_passed_when_they_did_not(world, counts):
    _run(world, failed_tests=0, **counts)
    reader = _reader(world, "slack-reader", trigger=None)
    _send(world)
    assert "All 10 tests passed" not in _staged(world)[reader].body
