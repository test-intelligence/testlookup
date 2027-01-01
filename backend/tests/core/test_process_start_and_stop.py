# ruff: noqa: F811 - pytest fixtures imported from other test modules are requested by name
"""What stops the API from starting, what only gets a line in the log, and what a worker leaves behind.

Real: ``main.lifespan`` and the settings it judges, the PostgreSQL capacity rule, the worker's metric files. Scripted:
the PostgreSQL server's answers and every step of the start that would reach another service.
"""
from __future__ import annotations

import os
import signal
import threading
from types import SimpleNamespace
from typing import Any

import pytest
from structlog.testing import capture_logs

import app.services.local_embedder_guard as embedder_guard
from app import main
from app.core.config import Settings, settings
from app.db import postgres
from app.worker import celery_app as worker
from tests.regression.test_development_start_names_placeholder_secrets import startup_log  # noqa: F401
from tests.regression.test_redis_requires_a_password_outside_the_host import production  # noqa: F401
from tests.regression.test_startup_heap_freeze import clean_gc_state, quiet_lifespan  # noqa: F401


class Server:
    """A PostgreSQL server that answers what the start asks it; a value that is an exception is raised."""

    def __init__(self, **answers: Any) -> None:
        self.answers = {"max_connections": "400", "superuser_reserved": "3", "reserved": "0", "role_limit": -1,
                        "superuser": False, **answers}

    async def __aenter__(self) -> "Server":
        return self

    async def __aexit__(self, *_exc: Any) -> bool:
        return False

    async def execute(self, statement: Any) -> Any:
        [name] = [name for name, words in (
            ("max_connections", "SHOW max_connections"), ("superuser_reserved", "SHOW superuser_reserved_connections"),
            ("reserved", "'reserved_connections'"), ("role_limit", "SELECT rolconnlimit"), ("superuser", "SELECT rolsuper"),
        ) if words in str(statement)]
        answer = self.answers[name]
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(scalar_one=lambda: answer, scalar_one_or_none=lambda: answer)


@pytest.fixture
def start(production, quiet_lifespan, startup_log, monkeypatch):
    """``await start(server)``: one production start; ``.log(level)`` is what it wrote at that level."""
    async def run(server: Server | None = None) -> bool:
        timed_already = SimpleNamespace(_tl_slow_query_hook=True)
        monkeypatch.setattr(postgres, "get_engine", lambda: SimpleNamespace(connect=lambda: server or Server(), sync_engine=timed_already))
        async with main.lifespan(main.app):
            return True

    run.log = lambda level: {event: fields for at, event, fields in startup_log.records if at == level}
    return run


# ── the database server ──────────────────────────────────────────────────────


async def test_production_starts_when_the_server_has_room_for_every_process(start):
    assert await start(Server(reserved="2", role_limit=390))
    measured = start.log("info")["PostgreSQL fleet connection budget verified"]
    assert (measured["server_max"], measured["superuser_reserved"], measured["reserved"], measured["role_limit"]) == (400, 3, 2, 390)
    assert start.log("warning") == {}


@pytest.mark.parametrize(("server", "reason"), [
    ({"max_connections": "100"}, "max_connections=100 is below declared"),
    ({"role_limit": 5}, "actual usable capacity is 5"), ({"reserved": "390"}, "390 reserved"),
    ({"superuser_reserved": "395"}, "395 superuser"),
])
async def test_production_does_not_start_on_a_server_that_is_too_small(server, reason, start):
    with pytest.raises(RuntimeError, match="PostgreSQL connection budget rejected") as refused:
        await start(Server(**server))
    assert reason in str(refused.value)


@pytest.mark.parametrize(("role", "level", "event"), [
    (True, "warning", "postgres_runtime_role_is_superuser"),
    (PermissionError("denied"), "info", "postgres_runtime_role_not_checked"),
])
async def test_an_all_powerful_or_unreadable_role_is_only_named(role, level, event, start):
    assert await start(Server(superuser=role))
    assert event in start.log(level)


# ── the settings ─────────────────────────────────────────────────────────────


async def test_a_critical_setting_stops_the_start_and_is_named_without_its_value(start, monkeypatch):
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "changeme-placeholder")
    with pytest.raises(RuntimeError, match="Refusing to start in production with 1 critical") as refused:
        await start()
    assert "JWT_SECRET_KEY" in str(refused.value) and "changeme-placeholder" not in str(refused.value)
    assert "JWT_SECRET_KEY" in start.log("warning")["security_check_failed"]["message"]


@pytest.mark.parametrize("baseline", ["strict", "default"])
async def test_only_the_strict_baseline_stops_a_start_that_others_are_warned_about(baseline, start, monkeypatch):
    monkeypatch.setattr(settings, "AUTH_REVOCATION_FAIL_OPEN", True)
    monkeypatch.setattr(settings, "SECURITY_BASELINE", baseline)
    if baseline == "strict":
        with pytest.raises(RuntimeError, match="SECURITY_BASELINE=strict") as refused:
            await start()
        assert "revocation" in str(refused.value).lower()
    else:
        assert await start()


async def test_a_setting_that_no_longer_does_anything_is_named(start, monkeypatch):
    monkeypatch.setattr(settings, "USER_DIRECTORY_SCOPE", "instance")
    assert await start()
    assert "USER_DIRECTORY_SCOPE" in start.log("warning")["legacy_user_directory_scope_ignored"]["message"]


def test_an_address_that_cannot_be_parsed_does_not_hide_the_other_findings(production):
    for name, value in (("PUBLIC_BASE_URL", "http://[broken"), ("REDIS_URL", "redis://[broken"),
                        ("DATABASE_URL", "postgresql://[broken"), ("JIRA_ENABLED", True), ("JIRA_WEBHOOK_SECRET", "  ")):
        production.setattr(settings, name, value)
    [warning] = settings.validate_production_secrets()
    assert warning.startswith("WARNING: JIRA_WEBHOOK_SECRET is unset"), "Jira refuses by itself: no reason not to start"


@pytest.mark.parametrize("written", [
    "https://a.example.test, https://b.example.test,", '["https://a.example.test", " https://b.example.test ", ""]',
    """'["https://a.example.test", "https://b.example.test"]'""", "'https://a.example.test,https://b.example.test'",
], ids=["list", "json", "quoted json", "quoted list"])
def test_the_allowed_origins_are_the_same_however_the_deployment_file_quotes_them(written):
    read = Settings(_env_file=None, CORS_ORIGINS_RAW=written, PUBLIC_BASE_URL="")
    assert read.CORS_ORIGINS == ["https://a.example.test", "https://b.example.test"]
    assert read.public_base_url == "https://a.example.test"


def test_without_any_origin_links_point_to_this_machine():
    assert Settings(_env_file=None, CORS_ORIGINS_RAW="[]", PUBLIC_BASE_URL="").public_base_url == "http://localhost:3000"


# ── parts the API can do without ─────────────────────────────────────────────


async def test_the_api_starts_without_its_document_store_or_its_embedder_guard(start, monkeypatch):
    def broken_guard() -> None:
        raise ImportError("chromadb is not installed")

    async def no_mongo() -> None:
        raise ConnectionError("no route to mongo")

    monkeypatch.setattr(embedder_guard, "install_offline_embedder_guard", broken_guard)
    monkeypatch.setattr(main, "ensure_mongo_indexes", no_mongo)
    assert await start()
    assert start.log("warning")["embedder_guard_install_failed"] == {"error_type": "ImportError"}
    assert start.log("warning")["Failed to create MongoDB indexes"] == {"error": "no route to mongo"}


@pytest.mark.parametrize("trouble", [None, OSError("resolver is down")])
async def test_each_notification_target_that_offline_mode_refuses_is_named_once(trouble, startup_log, monkeypatch):
    async def refused() -> list[str]:
        if trouble:
            raise trouble
        return ["Slack is refused", "SMTP is refused"]

    monkeypatch.setattr("app.services.notification.egress.offline_destination_warnings", refused)
    await main._warn_about_refused_notification_destinations()
    said = [(level, event, fields.get("message") or fields.get("error")) for level, event, fields in startup_log.records]
    assert said == ([("warning", "offline_destination_check_failed", "resolver is down")] if trouble else [
        ("warning", "offline_notification_destination_refused", text) for text in ("Slack is refused", "SMTP is refused")])


# ── a worker process that ends ───────────────────────────────────────────────


@pytest.fixture
def metric_files(tmp_path, monkeypatch):
    monkeypatch.setenv("PROMETHEUS_MULTIPROC_DIR", str(tmp_path))
    mine, other = os.getpid(), os.getpid() + 1
    for name in (f"gauge_liveall_{mine}", f"gauge_livesum_{mine}", f"gauge_liveall_{other}", f"counter_{mine}", f"histogram_{mine}"):
        (tmp_path / f"{name}.db").write_bytes(b"observed")
    return SimpleNamespace(left=lambda: {path.stem for path in tmp_path.iterdir()}, mine=mine, other=other)


def test_a_child_that_ends_takes_its_live_gauges_with_it_and_leaves_its_counts(metric_files):
    worker._clear_dead_child_metrics()
    mine, other = metric_files.mine, metric_files.other
    assert metric_files.left() == {f"gauge_liveall_{other}", f"counter_{mine}", f"histogram_{mine}"}


@pytest.mark.parametrize("why", ["metrics are off", "the files cannot be removed"])
def test_a_child_always_ends_whatever_happens_to_its_metric_files(why, metric_files, monkeypatch):
    if why == "metrics are off":
        monkeypatch.delenv("PROMETHEUS_MULTIPROC_DIR")
    else:
        def denied(*_a: Any, **_kw: Any) -> None:
            raise PermissionError("read-only file system")

        monkeypatch.setattr("prometheus_client.multiprocess.mark_process_dead", denied)
    worker._clear_dead_child_metrics()
    assert len(metric_files.left()) == 5


def test_a_worker_with_too_many_metric_files_stops_itself_after_the_last_scrape(metric_files, monkeypatch):
    steps: list[Any] = []

    def wait(seconds: float) -> None:
        assert len(steps) < 3, "the guard goes on instead of stopping the worker"
        steps.append(seconds)

    monkeypatch.setenv("WORKER_METRICS_MAX_FILES", "4")
    monkeypatch.setenv("WORKER_METRICS_FINAL_SCRAPE_GRACE_SECONDS", "65")
    monkeypatch.setattr(worker, "_reap_dead_child_metric_gauges", lambda _folder: None)
    monkeypatch.setattr(os, "kill", lambda pid, sent: steps.append((pid, sent)) if sent else None)
    monkeypatch.setattr(threading, "Event", lambda: SimpleNamespace(wait=wait))
    monkeypatch.setattr(threading, "Thread", lambda *, target, **_kw: SimpleNamespace(start=target))
    worker._start_metrics_file_guard()
    assert steps == [65.0, (os.getpid(), signal.SIGTERM)]
    assert len(metric_files.left()) == 5, "nothing is deleted before the last scrape"


@pytest.mark.parametrize(("state", "outcome", "level"), [
    ("SUCCESS", "success", "info"), ("FAILURE", "failure", "warning"), ("RETRY", "retry", "warning"), ("REVOKED", "other", "info"),
])
def test_the_collector_gets_one_line_per_finished_task(state, outcome, level, monkeypatch):
    monkeypatch.setattr(worker.settings, "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", "http://collector:4318/v1/logs")
    with capture_logs() as lines:
        worker._clear_task_log_context(task=None, state=state)
    assert [(line["event"], line["state"], line["log_level"]) for line in lines] == [("celery_task_execution", outcome, level)]
