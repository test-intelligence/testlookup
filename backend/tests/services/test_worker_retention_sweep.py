"""``run_retention_purges``: the hourly task that DELETES customer data.

The per-project purge itself (holds, floors, cutoffs) has its own suites. Here
the task body runs for real on an in-memory database: every housekeeping step
stages through its own session, so a step whose commit is missing leaves no row
to find, and a step that fails must neither leave half its work behind nor stop
the project purges that follow it.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.models.postgres import AppSetting, DeletionJob, RefreshTokenRecord, SettingsAuditLog
from app.services import deletion_job_service, retention_service
from app.services.expired_credential_cleanup import purge_expired_credentials as REAL_CREDENTIAL_CLEANUP
from app.worker import tasks
from tests.worker_task_fakes import LockRedis, TaskDb

#: step -> (what the task calls, what a healthy step answers, its key in the task's result)
STEPS = {
    "memory": ("app.services.agent_memory_service.run_scheduled_expiry", {"expired": 2}, "agent_memory"),
    "credentials": ("app.services.expired_credential_cleanup.purge_expired_credentials",
                    {"refresh_token_records": 3}, "expired_credentials"),
    "webhooks": ("app.services.notification_webhook_secret.seal_stored_plaintext", 4, "notification_webhooks_sealed"),
    "ledger": ("app.services.erasure_ledger.lock_out_pending", ["one", "two"],
               "erased_accounts_locked_out_after_restore"),
    "chat": ("app.services.chat_retention.purge_idle_conversations", 6, "chat_conversations_deleted"),
    "operational": ("app.services.operational_retention.purge", {"webhook_deliveries": 7}, "operational_rows_deleted"),
    "overrides": ("app.services.release_override_requests.expire_stale", 8, "release_override_requests_expired"),
    "seal": ("app.services.audit_seal.seal", {"access_audit_logs": 4, "settings_audit_log": 5},
             "audit_checkpoints_sealed"),
    "protection": ("app.services.audit_protection.report_if_lifted", True, "audit_protection"),
    "stream": ("app.services.audit_stream.forward", {"status": "ok", "sent": {"a": 4, "b": 6}}, "audit_rows_streamed"),
}
REPORTED = {"ledger": 2, "seal": 9, "stream": 10, "protection": {"status": "switched_off_in_database"}}


class World:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.db = TaskDb(["app_settings", "settings_audit_log", "deletion_jobs", "refresh_token_records",
                          "password_reset_tokens", "oauth_tokens", "oauth_authorization_codes", "oauth_grants",
                          "projects"], monkeypatch)
        self.redis = LockRedis()
        self.order: list[str] = []
        self.broken: set[str] = set()
        self.empty = False
        self.due: list[uuid.UUID] = []
        self.failing_project: uuid.UUID | None = None

        for name, (target, answer, _key) in STEPS.items():
            monkeypatch.setattr(target, self._step(name, answer))
        monkeypatch.setattr("app.services.identity_retention_service.run_scheduled_batch", self._batch("identity"))
        monkeypatch.setattr("app.worker.upload_receipts.sweep_terminal_uploads", self._batch("uploads"))
        monkeypatch.setattr("app.db.redis_client.get_redis", lambda: self.redis)
        monkeypatch.setattr("app.services.cache_service.bump_analytics_epoch", self._nothing)
        monkeypatch.setattr(tasks, "_record_retention_purge", self._nothing)
        monkeypatch.setattr(retention_service, "due_project_ids", self._due)
        monkeypatch.setattr(retention_service, "run_purge", self._purge)
        monkeypatch.setattr("app.core.config.settings.AUDIT_SEAL_ENABLED", True)
        monkeypatch.setattr("app.core.config.settings.AUDIT_STREAM_URL", "https://siem.example.test/in")

    @staticmethod
    async def _nothing(*_a: Any, **_kw: Any) -> None:
        return None

    def _step(self, name: str, answer: Any) -> Any:
        async def step(db: Any, **_kw: Any) -> Any:
            self.order.append(name)
            if self.empty:
                return type(answer)()
            db.add(AppSetting(key=f"step.{name}", value={"done": True}))
            await db.flush()
            if name in self.broken:
                raise RuntimeError("synthetic outage")
            return answer

        return step

    def _batch(self, name: str) -> Any:
        async def batch(**_kw: Any) -> dict[str, Any]:
            self.order.append(name)
            if name in self.broken:
                raise RuntimeError("synthetic outage")
            return {"status": "ok"}

        return batch

    async def _due(self, _db: Any, *, now: datetime) -> list[uuid.UUID]:
        self.order.append("due")
        return list(self.due)

    async def _purge(self, db: Any, *, project_id: uuid.UUID, mode: str) -> dict[str, Any]:
        assert mode == "execute"
        db.add(AppSetting(key=f"purged.{project_id}", value={}))
        await db.flush()
        if project_id == self.failing_project:
            raise RuntimeError("holds unreadable")
        return {"counts": {"postgres": {"runs": 1}}, "cutoffs": {}}

    def kept(self) -> set[str]:
        return {row.key for row in self.db.all(AppSetting)}


@pytest.fixture
def world(monkeypatch):
    w = World(monkeypatch)
    yield w
    w.db.close()


def _run(project_id: uuid.UUID | None = None) -> dict[str, Any]:
    return tasks.run_retention_purges.run(project_id=str(project_id) if project_id else None)


def test_every_housekeeping_step_is_committed_and_its_count_reported(world):
    result = _run()
    assert world.kept() == {f"step.{name}" for name in STEPS}
    for name, (_target, answer, key) in STEPS.items():
        assert result[key] == REPORTED.get(name, answer), name
    assert result["identity_security_events"] == {"status": "ok"}
    assert result["upload_receipts"] == {"status": "ok"}


def test_audit_rows_are_sealed_then_streamed_before_any_project_is_purged(world):
    _run()
    assert world.order.index("seal") < world.order.index("stream") < world.order.index("due")
    # Found off: that record leaves with the same run.
    assert world.order.index("protection") < world.order.index("stream")


@pytest.mark.parametrize("name", [*STEPS, "identity", "uploads"])
def test_one_failing_step_keeps_nothing_of_itself_and_stops_nothing_else(name, world):
    world.due = [uuid.uuid4()]
    world.broken = {name}
    result = _run()
    assert world.kept() == {f"step.{n}" for n in STEPS if n != name} | {f"purged.{world.due[0]}"}
    assert result["projects"] == 1 and result["errors"] == 0
    assert result["results"][str(world.due[0])]["errors"] == []


@pytest.mark.parametrize("name, key", [
    ("memory", "agent_memory"), ("credentials", "expired_credentials"),
    ("identity", "identity_security_events"), ("uploads", "upload_receipts"),
    *[(name, STEPS[name][2])
      for name in ("webhooks", "ledger", "chat", "operational", "overrides", "seal", "protection", "stream")],
])
def test_a_failed_step_says_so_and_does_not_read_as_nothing_to_do(name, key, world):
    world.broken = {name}
    assert _run()[key]["status"] == "failed"
    world.broken, world.empty = set(), True
    assert "failed" not in str(_run().get(key))


def test_purge_now_for_one_project_touches_no_instance_wide_data(world):
    """The explicit path is a project admin's button: it must not delete chats,
    credentials or other projects' data."""
    chosen, other = uuid.uuid4(), uuid.uuid4()
    world.due = [other]
    result = _run(chosen)
    assert world.order == []
    assert world.kept() == {f"purged.{chosen}"}
    assert set(result) == {"projects", "errors", "results", "skipped"}
    assert set(result["results"]) == {str(chosen)}


def test_sealing_and_streaming_are_off_unless_configured(world, monkeypatch):
    monkeypatch.setattr("app.core.config.settings.AUDIT_SEAL_ENABLED", False)
    monkeypatch.setattr("app.core.config.settings.AUDIT_STREAM_URL", "")
    result = _run()
    assert not {"step.seal", "step.stream"} & world.kept()
    assert "audit_checkpoints_sealed" not in result and "audit_rows_streamed" not in result


def test_a_failing_project_is_rolled_back_recorded_and_does_not_stop_the_next(world):
    bad, good = uuid.uuid4(), uuid.uuid4()
    world.due, world.failing_project = [bad, good], bad
    result = _run()
    assert result["projects"] == 2 and result["errors"] == 1
    assert f"purged.{bad}" not in world.kept() and f"purged.{good}" in world.kept()

    jobs = {job.project_id: job for job in world.db.all(DeletionJob)}
    assert jobs[bad].status == deletion_job_service.FAILED and "holds unreadable" in jobs[bad].error
    assert jobs[good].status == deletion_job_service.COMPLETED
    audit = {row.changed_fields["project_id"]: row.changed_fields for row in world.db.all(SettingsAuditLog)}
    assert audit[str(bad)]["errors"] == ["holds unreadable"] and audit[str(bad)]["counts"] is None
    assert audit[str(good)]["errors"] == [] and audit[str(good)]["counts"] == {"postgres": {"runs": 1}}
    assert world.redis.data == {}, "both purge locks are released"


def test_a_project_another_worker_is_purging_is_left_alone(world):
    pid = uuid.uuid4()
    world.redis.data[f"testlookup:lock:retention-purge:{pid}"] = "another-task"
    result = _run(pid)
    assert result["skipped"] == {str(pid): "already_running"}
    assert world.kept() == set() and world.db.all(DeletionJob) == []
    assert world.redis.data[f"testlookup:lock:retention-purge:{pid}"] == "another-task"


def test_the_real_credential_cleanup_deletes_only_what_expired_long_ago(world, monkeypatch):
    monkeypatch.setattr(STEPS["credentials"][0], REAL_CREDENTIAL_CLEANUP)
    now = datetime.now(timezone.utc)
    old, live = uuid.uuid4(), uuid.uuid4()
    for row_id, expires in ((old, now - timedelta(days=400)), (live, now + timedelta(days=400))):
        world.db.add(RefreshTokenRecord(id=row_id, user_id=uuid.uuid4(), jti_hash=row_id.hex * 2,
                                        issued_at=now - timedelta(days=500), expires_at=expires,
                                        replay_detected=False))
    result = _run()
    assert [row.id for row in world.db.all(RefreshTokenRecord)] == [live]
    assert result["expired_credentials"] == {
        "refresh_token_records": 1, "password_reset_tokens": 0,
        "oauth_tokens": 0, "oauth_authorization_codes": 0, "oauth_grants": 0,
    }
