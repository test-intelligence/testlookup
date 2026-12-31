"""Opt-in continuous profiling: off unless asked for, and never in the way.

The client package is optional and has no Windows build, so these tests give
the module a stand-in ``pyroscope`` and check what it is told. The real client
against a real server is covered by the operator guide's verification steps.
"""
from __future__ import annotations

import logging
import sys
import types

import pytest

from app.core import profiling
from app.core.config import Settings, settings


class _Client(types.ModuleType):
    def __init__(self, fail: type[BaseException] | None = None) -> None:
        super().__init__("pyroscope")
        self.configured: list[dict] = []
        self.shutdowns = 0
        self._fail = fail

    def configure(self, **kwargs) -> None:
        if self._fail:
            raise self._fail("boom http://user:secret@host")
        self.configured.append(kwargs)

    def shutdown(self) -> None:
        self.shutdowns += 1
        if self._fail:
            raise self._fail("boom")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(profiling, "_started_pid", None)
    monkeypatch.setattr(profiling, "_client", None)
    monkeypatch.setattr(settings, "PROFILING_ENABLED", True)
    monkeypatch.setattr(settings, "PROFILING_SERVER_ADDRESS", "http://pyroscope:4040")
    monkeypatch.setattr(settings, "PROFILING_SAMPLE_RATE", 100)


@pytest.fixture
def client(monkeypatch) -> _Client:
    fake = _Client()
    monkeypatch.setitem(sys.modules, "pyroscope", fake)
    return fake


def _reasons(caplog) -> list[str]:
    return [r.reason for r in caplog.records if r.getMessage() == "profiling_not_started"]


def test_the_shipped_defaults_profile_nothing() -> None:
    fields = Settings.model_fields

    assert fields["PROFILING_ENABLED"].default is False
    assert fields["PROFILING_SERVER_ADDRESS"].default == ""
    assert fields["PROFILING_SAMPLE_RATE"].default == 100


def test_off_means_the_client_is_never_imported_or_configured(monkeypatch, client, caplog) -> None:
    monkeypatch.setattr(settings, "PROFILING_ENABLED", False)

    with caplog.at_level(logging.INFO, logger="app.core.profiling"):
        assert profiling.setup_profiling("api") is False

    assert client.configured == [] and caplog.records == []


def test_on_starts_one_profiler_with_fixed_labels(monkeypatch, client, caplog) -> None:
    monkeypatch.setattr(settings, "PROFILING_SAMPLE_RATE", 50)

    with caplog.at_level(logging.INFO, logger="app.core.profiling"):
        assert profiling.setup_profiling("worker") is True
        assert profiling.setup_profiling("worker") is True, "a second call in one process is a no-op"

    assert client.configured == [{
        "application_name": "testlookup-worker",
        "server_address": "http://pyroscope:4040",
        "sample_rate": 50,
        "tags": {"service_version": settings.APP_VERSION, "deployment_environment": settings.APP_ENV},
    }]
    assert [r.getMessage() for r in caplog.records] == ["profiling_started"]


def test_the_api_and_the_worker_are_separate_services(client) -> None:
    profiling.setup_profiling("api")

    assert client.configured[0]["application_name"] == "testlookup-api"


@pytest.mark.parametrize(("address", "reason"), [
    ("", "no_server_address"),
    ("   ", "no_server_address"),
    ("pyroscope:4040", "invalid_server_address"),
    ("ftp://pyroscope:4040", "invalid_server_address"),
    ("http://", "invalid_server_address"),
    ("https://user:secret@profiles.example.com", "invalid_server_address"),
    ("https://user@profiles.example.com", "invalid_server_address"),
    ("https://:secret@profiles.example.com", "invalid_server_address"),
    ("https://profiles.example.com/?token=secret", "invalid_server_address"),
    ("https://profiles.example.com/#secret", "invalid_server_address"),
    ("http://[::1", "invalid_server_address"),
])
def test_a_missing_or_unsafe_address_starts_nothing_and_says_why(monkeypatch, client, caplog, address, reason) -> None:
    monkeypatch.setattr(settings, "PROFILING_SERVER_ADDRESS", address)

    with caplog.at_level(logging.INFO, logger="app.core.profiling"):
        assert profiling.setup_profiling("api") is False

    assert client.configured == [] and _reasons(caplog) == [reason]
    assert "secret" not in caplog.text, "the address is never logged: it may hold a credential"


@pytest.mark.parametrize("address", ["http://pyroscope:4040", "https://profiles.example.com", "https://profiles.example.com/prefix"])
def test_plain_http_and_https_addresses_are_accepted(address) -> None:
    assert profiling.valid_server_address(address) is True


def test_an_image_without_the_client_starts_normally_and_says_why(monkeypatch, caplog) -> None:
    monkeypatch.setitem(sys.modules, "pyroscope", None)  # import raises ImportError

    with caplog.at_level(logging.INFO, logger="app.core.profiling"):
        assert profiling.setup_profiling("api") is False

    assert _reasons(caplog) == ["client_not_installed"]


def test_an_unknown_role_starts_nothing(client, caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app.core.profiling"):
        assert profiling.setup_profiling("beat") is False

    assert client.configured == [] and _reasons(caplog) == ["unknown_role"]


def test_a_client_that_fails_to_start_does_not_stop_the_process(monkeypatch, caplog) -> None:
    monkeypatch.setitem(sys.modules, "pyroscope", _Client(fail=RuntimeError))

    with caplog.at_level(logging.INFO, logger="app.core.profiling"):
        assert profiling.setup_profiling("api") is False

    record = next(r for r in caplog.records if r.getMessage() == "profiling_not_started")
    assert (record.reason, record.error_type) == ("client_error", "RuntimeError")
    assert "secret" not in caplog.text, "only the error's type is logged"
    profiling.shutdown_profiling()  # nothing was started: must not call the client


def test_shutdown_stops_the_profiler_once_and_only_in_the_process_that_started_it(monkeypatch, client) -> None:
    profiling.shutdown_profiling()
    assert client.shutdowns == 0, "nothing started yet"

    profiling.setup_profiling("api")
    monkeypatch.setattr(profiling.os, "getpid", lambda: profiling._started_pid + 1)
    profiling.shutdown_profiling()
    assert client.shutdowns == 0, "a forked child must not stop its parent's profiler"

    monkeypatch.undo()
    monkeypatch.setitem(sys.modules, "pyroscope", client)
    monkeypatch.setattr(profiling, "_started_pid", profiling.os.getpid())
    monkeypatch.setattr(profiling, "_client", client)
    profiling.shutdown_profiling()
    profiling.shutdown_profiling()
    assert client.shutdowns == 1


def test_a_forked_child_starts_its_own_profiler(monkeypatch, client) -> None:
    profiling.setup_profiling("worker")
    parent = profiling._started_pid
    monkeypatch.setattr(profiling.os, "getpid", lambda: parent + 1)

    assert profiling.setup_profiling("worker") is True
    assert len(client.configured) == 2 and profiling._started_pid == parent + 1


def test_a_failing_shutdown_is_logged_and_swallowed(monkeypatch, caplog) -> None:
    fake = _Client(fail=OSError)
    monkeypatch.setattr(profiling, "_started_pid", profiling.os.getpid())
    monkeypatch.setattr(profiling, "_client", fake)

    with caplog.at_level(logging.WARNING, logger="app.core.profiling"):
        profiling.shutdown_profiling()

    assert fake.shutdowns == 1 and profiling._client is None
    assert [(r.getMessage(), r.error_type) for r in caplog.records] == [("profiling_shutdown_failed", "OSError")]


@pytest.mark.parametrize("rate", [0, 251, -1])
def test_the_sample_rate_is_bounded(rate) -> None:
    with pytest.raises(ValueError):
        Settings(PROFILING_SAMPLE_RATE=rate)


def test_the_worker_starts_and_stops_profiling_in_each_task_child(monkeypatch, client) -> None:
    from celery.signals import worker_process_init, worker_process_shutdown

    import app.worker.celery_app  # noqa: F401 - connects the handlers
    from app.worker.profiling import start_worker_profiling, stop_worker_profiling

    init = [receiver for _, receiver in worker_process_init.receivers]
    stop = [receiver for _, receiver in worker_process_shutdown.receivers]
    assert start_worker_profiling in init and stop_worker_profiling in stop

    start_worker_profiling(sender=None)
    assert client.configured[0]["application_name"] == "testlookup-worker"
    stop_worker_profiling(sender=None)
    assert client.shutdowns == 1


def test_the_worker_handlers_never_raise(monkeypatch) -> None:
    from app.worker import profiling as worker_profiling

    def boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(profiling, "setup_profiling", boom)
    monkeypatch.setattr(profiling, "shutdown_profiling", boom)

    worker_profiling.start_worker_profiling()
    worker_profiling.stop_worker_profiling()


def test_the_api_starts_profiling_when_it_serves_and_not_when_imported() -> None:
    """Worker code imports app.main (for its schema and rate limiter); only the
    lifespan, which runs when the API serves, may start the "api" profiler."""
    import ast
    import inspect

    import app.main as main

    tree = ast.parse(inspect.getsource(main))
    calls = [
        (node.func.id, [a.value for a in node.args if isinstance(a, ast.Constant)], top.name if hasattr(top, "name") else None)
        for top in tree.body
        for node in ast.walk(top)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("setup_profiling", "shutdown_profiling")
    ]
    assert calls == [("setup_profiling", ["api"], "lifespan"), ("shutdown_profiling", [], "lifespan")]
    lifespan = inspect.getsource(main.lifespan.__wrapped__ if hasattr(main.lifespan, "__wrapped__") else main.lifespan)
    assert lifespan.index('setup_profiling("api")') < lifespan.index("yield  # Application runs here") < lifespan.index("shutdown_profiling()")
