"""Opt-in error tracking: off unless asked for, narrow in what it sends, and
never in the way.

The client package is optional, so these tests give the module a stand-in
``sentry_sdk`` and check what it is told. The real client against a real
GlitchTip server is covered by the operator guide's verification steps.
"""
from __future__ import annotations

import contextlib
import logging
import sys
import types

import pytest

from app.core import error_tracking
from app.core.config import Settings, settings

DSN = "http://0123456789abcdef0123456789abcdef@glitchtip:8000/1"


class _Scope:
    def __init__(self) -> None:
        self.tags: dict[str, str] = {}

    def set_tag(self, key: str, value: str) -> None:
        self.tags[key] = value


class _Client(types.ModuleType):
    def __init__(self, fail: type[BaseException] | None = None) -> None:
        super().__init__("sentry_sdk")
        self.inits: list[dict] = []
        self.process_tags: dict[str, str] = {}
        self.captured: list[tuple[BaseException, dict[str, str]]] = []
        self.flushes: list[float] = []
        self.closes = 0
        self._fail = fail
        self._scope: _Scope | None = None

    def init(self, **kwargs) -> None:
        if self._fail:
            raise self._fail(f"boom {DSN}")
        self.inits.append(kwargs)

    def set_tag(self, key: str, value: str) -> None:
        self.process_tags[key] = value

    @contextlib.contextmanager
    def new_scope(self):
        self._scope = _Scope()
        try:
            yield self._scope
        finally:
            self._scope = None

    def capture_exception(self, exc: BaseException) -> str:
        if self._fail:
            raise self._fail("boom")
        assert self._scope is not None, "captured outside its own scope: tags would leak to the next event"
        self.captured.append((exc, dict(self._scope.tags)))
        return f"event-{len(self.captured)}"

    def flush(self, timeout: float) -> None:
        self.flushes.append(timeout)
        if self._fail:
            raise self._fail("boom")

    def get_client(self):
        return types.SimpleNamespace(close=self._close)

    def _close(self) -> None:
        self.closes += 1


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(error_tracking, "_started_pid", None)
    monkeypatch.setattr(error_tracking, "_client", None)
    monkeypatch.setattr(error_tracking, "_send_messages", True)
    monkeypatch.setattr(settings, "ERROR_TRACKING_ENABLED", True)
    monkeypatch.setattr(settings, "ERROR_TRACKING_DSN", DSN)
    monkeypatch.setattr(settings, "ERROR_TRACKING_SAMPLE_RATE", 1.0)
    monkeypatch.setattr(settings, "ERROR_TRACKING_SEND_MESSAGES", True)


@pytest.fixture
def client(monkeypatch) -> _Client:
    fake = _Client()
    monkeypatch.setitem(sys.modules, "sentry_sdk", fake)
    return fake


def _reasons(caplog) -> list[str]:
    return [r.reason for r in caplog.records if r.getMessage() == "error_tracking_not_started"]


def _event() -> dict:
    return {
        "exception": {"values": [{
            "type": "ValueError", "value": "bad row 42",
            "stacktrace": {"frames": [{"function": "f", "lineno": 3, "vars": {"password": "x"}}]},
        }]},
        "tags": {"role": "api", "request_id": "r-1", "customer": "acme"},
        "request": {"headers": {"Authorization": "Bearer x"}},
        "user": {"id": 7},
        "breadcrumbs": {"values": [{"message": "x"}]},
        "extra": {"sys.argv": ["x"]},
        "modules": {"x": "1"},
        "threads": {"values": []},
        "server_name": "host-17",
        "release": "testlookup@1",
    }


def test_the_shipped_defaults_report_nothing() -> None:
    fields = Settings.model_fields

    assert fields["ERROR_TRACKING_ENABLED"].default is False
    assert fields["ERROR_TRACKING_DSN"].default == ""
    assert fields["ERROR_TRACKING_SAMPLE_RATE"].default == 1.0
    assert fields["ERROR_TRACKING_SEND_MESSAGES"].default is True


def test_off_means_the_client_is_never_imported_or_started(monkeypatch, client, caplog) -> None:
    monkeypatch.setattr(settings, "ERROR_TRACKING_ENABLED", False)

    with caplog.at_level(logging.INFO, logger="app.core.error_tracking"):
        assert error_tracking.setup_error_tracking("api") is False
        assert error_tracking.capture_error(ValueError("x"), request_id="r") is None

    assert client.inits == [] and client.captured == [] and caplog.records == []


def test_on_starts_one_client_that_collects_nothing_by_itself(monkeypatch, client, caplog) -> None:
    monkeypatch.setattr(settings, "ERROR_TRACKING_SAMPLE_RATE", 0.25)

    with caplog.at_level(logging.INFO, logger="app.core.error_tracking"):
        assert error_tracking.setup_error_tracking("worker") is True
        assert error_tracking.setup_error_tracking("worker") is True, "a second call in one process is a no-op"

    assert len(client.inits) == 1
    options = client.inits[0]
    assert options["dsn"] == DSN
    assert options["release"] == f"testlookup@{settings.APP_VERSION}"
    assert options["environment"] == settings.APP_ENV
    assert options["server_name"] == "testlookup-worker", "never the host's own name"
    assert options["sample_rate"] == 0.25
    assert options["default_integrations"] is False and options["auto_enabling_integrations"] is False
    assert options["integrations"] == [] and options["max_breadcrumbs"] == 0
    assert options["max_request_body_size"] == "never"
    assert options["traces_sample_rate"] is None
    assert options["auto_session_tracking"] is False and options["send_client_reports"] is False
    assert options["before_send"] is error_tracking._scrub
    assert options["data_collection"] == {
        "user_info": False,
        "cookies": {"mode": "off"},
        "http_headers": {"request": {"mode": "off"}},
        "http_bodies": [],
        "url_query_params": {"mode": "off"},
        "graphql": {"document": False, "variables": False},
        "gen_ai": {"inputs": False, "outputs": False},
        "mcp": {"inputs": False, "outputs": False},
        "database_query_data": False,
        "queues": False,
        "stack_frame_variables": False,
    }
    assert client.process_tags == {"role": "worker"}
    assert [r.getMessage() for r in caplog.records] == ["error_tracking_started"]
    assert DSN not in caplog.text and "0123456789abcdef" not in caplog.text


@pytest.mark.parametrize(("dsn", "reason"), [
    ("", "no_dsn"),
    ("   ", "no_dsn"),
    ("glitchtip:8000/1", "invalid_dsn"),
    ("ftp://secretkey@glitchtip:8000/1", "invalid_dsn"),
    ("http://glitchtip:8000/1", "invalid_dsn"),
    ("http://secretkey@/1", "invalid_dsn"),
    ("http://secretkey:secret2@glitchtip:8000/1", "invalid_dsn"),
    ("http://secretkey@glitchtip:8000/", "invalid_dsn"),
    ("http://secretkey@glitchtip:8000/project", "invalid_dsn"),
    ("http://secretkey@glitchtip:8000/١", "invalid_dsn"),
    ("http://secretkey@glitchtip:8000/1?x=secret", "invalid_dsn"),
    ("http://secretkey@glitchtip:8000/1#secret", "invalid_dsn"),
    ("http://secretkey@[::1/1", "invalid_dsn"),
])
def test_a_missing_or_malformed_dsn_starts_nothing_and_says_why(monkeypatch, client, caplog, dsn, reason) -> None:
    monkeypatch.setattr(settings, "ERROR_TRACKING_DSN", dsn)

    with caplog.at_level(logging.INFO, logger="app.core.error_tracking"):
        assert error_tracking.setup_error_tracking("api") is False

    assert client.inits == [] and _reasons(caplog) == [reason]
    assert "secret" not in caplog.text, "the DSN is never logged: it holds a key"


@pytest.mark.parametrize("dsn", [DSN, "https://abc@errors.example.com/42", "https://abc@errors.example.com/prefix/42"])
def test_a_well_formed_dsn_is_accepted(dsn) -> None:
    assert error_tracking.valid_dsn(dsn) is True


def test_an_image_without_the_client_starts_normally_and_says_why(monkeypatch, caplog) -> None:
    monkeypatch.setitem(sys.modules, "sentry_sdk", None)  # import raises ImportError

    with caplog.at_level(logging.INFO, logger="app.core.error_tracking"):
        assert error_tracking.setup_error_tracking("api") is False

    assert _reasons(caplog) == ["client_not_installed"]
    assert error_tracking.capture_error(ValueError("x")) is None


def test_an_unknown_role_starts_nothing(client, caplog) -> None:
    with caplog.at_level(logging.INFO, logger="app.core.error_tracking"):
        assert error_tracking.setup_error_tracking("beat") is False

    assert client.inits == [] and _reasons(caplog) == ["unknown_role"]


def test_a_client_that_fails_to_start_does_not_stop_the_process(monkeypatch, caplog) -> None:
    monkeypatch.setitem(sys.modules, "sentry_sdk", _Client(fail=RuntimeError))

    with caplog.at_level(logging.INFO, logger="app.core.error_tracking"):
        assert error_tracking.setup_error_tracking("api") is False

    record = next(r for r in caplog.records if r.getMessage() == "error_tracking_not_started")
    assert (record.reason, record.error_type) == ("client_error", "RuntimeError")
    assert "0123456789abcdef" not in caplog.text, "only the error's type is logged"
    error_tracking.shutdown_error_tracking()  # nothing was started: must not call the client


def test_a_capture_carries_only_the_allowed_tags(client) -> None:
    error_tracking.setup_error_tracking("api")
    exc = ValueError("bad")

    event_id = error_tracking.capture_error(
        exc, request_id="req-1", route="/api/v1/runs/{run_id}", method="GET", trace_id="t" * 32,
        customer="acme", body="{...}", task=None,
    )

    assert event_id == "event-1"
    assert client.captured == [(exc, {
        "request_id": "req-1", "route": "/api/v1/runs/{run_id}", "method": "GET", "trace_id": "t" * 32,
    })]


def test_a_task_failure_carries_its_name_and_id_and_tags_do_not_carry_over(client) -> None:
    error_tracking.setup_error_tracking("worker")

    error_tracking.capture_error(ValueError("a"), request_id="req-1", trace_id="")
    error_tracking.capture_error(KeyError("b"), task="app.worker.tasks.parse", task_id="tid-9", trace_id="")

    assert client.captured[1][1] == {"task": "app.worker.tasks.parse", "task_id": "tid-9"}


def test_a_long_tag_is_cut(client) -> None:
    error_tracking.setup_error_tracking("api")

    error_tracking.capture_error(ValueError("a"), route="/" + "x" * 500, trace_id="")

    assert len(client.captured[0][1]["route"]) == 200


def test_the_trace_id_of_the_current_span_is_added(monkeypatch, client) -> None:
    error_tracking.setup_error_tracking("api")
    monkeypatch.setattr(error_tracking, "_current_trace_id", lambda: "ab" * 16)

    error_tracking.capture_error(ValueError("a"))

    assert client.captured[0][1] == {"trace_id": "ab" * 16}


def test_no_span_means_no_trace_tag() -> None:
    assert error_tracking._current_trace_id() == ""


def test_a_failing_capture_is_logged_and_never_raised(monkeypatch, caplog) -> None:
    fake = _Client(fail=OSError)
    monkeypatch.setattr(error_tracking, "_started_pid", error_tracking.os.getpid())
    monkeypatch.setattr(error_tracking, "_client", fake)

    with caplog.at_level(logging.WARNING, logger="app.core.error_tracking"):
        assert error_tracking.capture_error(ValueError("the original error")) is None

    assert [(r.getMessage(), r.error_type) for r in caplog.records] == [("error_tracking_capture_failed", "OSError")]


def test_a_forked_child_does_not_report_through_its_parents_client(monkeypatch, client) -> None:
    error_tracking.setup_error_tracking("worker")
    parent = error_tracking._started_pid
    monkeypatch.setattr(error_tracking.os, "getpid", lambda: parent + 1)

    assert error_tracking.capture_error(ValueError("x")) is None
    assert client.captured == []

    assert error_tracking.setup_error_tracking("worker") is True
    assert len(client.inits) == 2 and error_tracking._started_pid == parent + 1
    assert error_tracking.capture_error(ValueError("x"), trace_id="") == "event-1"


def test_the_last_step_removes_everything_this_module_did_not_put_there() -> None:
    event = error_tracking._scrub(_event(), {})

    assert sorted(event) == ["exception", "release", "tags"]
    assert event["tags"] == {"role": "api", "request_id": "r-1"}
    exception = event["exception"]["values"][0]
    assert exception["value"] == "bad row 42"
    assert exception["stacktrace"]["frames"] == [{"function": "f", "lineno": 3}]


def test_messages_can_be_withheld(monkeypatch, client) -> None:
    monkeypatch.setattr(settings, "ERROR_TRACKING_SEND_MESSAGES", False)
    error_tracking.setup_error_tracking("api")

    exception = error_tracking._scrub(_event(), {})["exception"]["values"][0]

    assert exception == {"type": "ValueError", "value": "", "stacktrace": {"frames": [{"function": "f", "lineno": 3}]}}


@pytest.mark.parametrize("event", [{}, {"exception": None}, {"exception": {"values": None}}, {"tags": [["a", "b"]]},
                                   {"exception": {"values": [{"type": "E", "stacktrace": None}]}}])
def test_the_last_step_accepts_an_event_of_any_shape(event) -> None:
    assert error_tracking._scrub(event, {}) is event


def test_shutdown_flushes_once_and_only_in_the_process_that_started_it(monkeypatch, client) -> None:
    error_tracking.shutdown_error_tracking()
    assert client.flushes == [], "nothing started yet"

    error_tracking.setup_error_tracking("api")
    started = error_tracking._started_pid
    with monkeypatch.context() as patch:
        patch.setattr(error_tracking.os, "getpid", lambda: started + 1)
        error_tracking.shutdown_error_tracking()
    assert client.flushes == [], "a forked child must not stop its parent's client"

    error_tracking.shutdown_error_tracking()
    error_tracking.shutdown_error_tracking()
    assert client.flushes == [2] and client.closes == 1
    assert error_tracking.capture_error(ValueError("x")) is None, "stopped: nothing more is sent"


def test_a_failing_shutdown_is_logged_and_swallowed(monkeypatch, caplog) -> None:
    fake = _Client(fail=OSError)
    monkeypatch.setattr(error_tracking, "_started_pid", error_tracking.os.getpid())
    monkeypatch.setattr(error_tracking, "_client", fake)

    with caplog.at_level(logging.WARNING, logger="app.core.error_tracking"):
        error_tracking.shutdown_error_tracking()

    assert error_tracking._client is None
    assert [(r.getMessage(), r.error_type) for r in caplog.records] == [("error_tracking_shutdown_failed", "OSError")]


@pytest.mark.parametrize("rate", [-0.1, 1.1])
def test_the_sample_rate_is_bounded(rate) -> None:
    with pytest.raises(ValueError):
        Settings(ERROR_TRACKING_SAMPLE_RATE=rate)


def test_the_worker_starts_reports_and_stops_in_each_task_child(client) -> None:
    from celery.signals import task_failure, worker_process_init, worker_process_shutdown

    import app.worker.celery_app  # noqa: F401 - connects the handlers
    from app.worker.error_tracking import (
        report_task_failure, start_worker_error_tracking, stop_worker_error_tracking,
    )

    assert start_worker_error_tracking in [receiver for _, receiver in worker_process_init.receivers]
    assert report_task_failure in [receiver for _, receiver in task_failure.receivers]
    assert stop_worker_error_tracking in [receiver for _, receiver in worker_process_shutdown.receivers]

    start_worker_error_tracking(sender=None)
    assert client.inits[0]["server_name"] == "testlookup-worker"

    exc = RuntimeError("task broke")
    task = types.SimpleNamespace(name="app.worker.tasks.parse_report")
    report_task_failure(
        sender=task, task_id="tid-1", exception=exc, args=("project-data",), kwargs={"token": "x"},
        traceback=None, einfo=None,
    )
    captured, tags = client.captured[0]
    assert captured is exc
    assert {key: tags[key] for key in ("task", "task_id")} == {"task": "app.worker.tasks.parse_report", "task_id": "tid-1"}
    assert "project-data" not in str(tags) and "token" not in str(tags), "task arguments stay in the worker"

    report_task_failure(sender=task, task_id="tid-2", exception="not an exception")
    assert len(client.captured) == 1

    stop_worker_error_tracking(sender=None)
    assert client.closes == 1


def test_the_worker_handlers_never_raise(monkeypatch) -> None:
    from app.worker import error_tracking as worker_error_tracking

    def boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(error_tracking, "setup_error_tracking", boom)
    monkeypatch.setattr(error_tracking, "capture_error", boom)
    monkeypatch.setattr(error_tracking, "shutdown_error_tracking", boom)

    worker_error_tracking.start_worker_error_tracking()
    worker_error_tracking.report_task_failure(sender=None, task_id="t", exception=ValueError("x"))
    worker_error_tracking.stop_worker_error_tracking()


def test_the_api_starts_error_tracking_when_it_serves_and_not_when_imported() -> None:
    """Worker code imports app.main; only the lifespan, which runs when the API
    serves, may start the "api" client."""
    import ast
    import inspect

    import app.main as main

    tree = ast.parse(inspect.getsource(main))
    calls = [
        (node.func.id, [a.value for a in node.args if isinstance(a, ast.Constant)], getattr(top, "name", None))
        for top in tree.body
        for node in ast.walk(top)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        and node.func.id in ("setup_error_tracking", "shutdown_error_tracking")
    ]
    assert calls == [("setup_error_tracking", ["api"], "lifespan"), ("shutdown_error_tracking", [], "lifespan")]
    lifespan = inspect.getsource(main.lifespan.__wrapped__ if hasattr(main.lifespan, "__wrapped__") else main.lifespan)
    assert (
        lifespan.index('setup_error_tracking("api")')
        < lifespan.index("yield  # Application runs here")
        < lifespan.index("shutdown_error_tracking()")
    )


async def test_an_unhandled_api_error_is_reported_with_the_id_the_caller_is_told_to_quote(monkeypatch, client) -> None:
    from starlette.requests import Request

    from app.core import analytics_errors

    error_tracking.setup_error_tracking("api")
    scope = {
        "type": "http", "method": "POST", "path": "/api/v1/runs/123", "raw_path": b"/api/v1/runs/123",
        "query_string": b"token=query-secret", "headers": [(b"authorization", b"Bearer header-secret")],
        "state": {},
    }
    request = Request(scope)
    exc = RuntimeError("db down")

    response = await analytics_errors.unhandled_exception_handler(request, exc)

    assert response.status_code == 500
    captured, tags = client.captured[0]
    assert captured is exc
    assert tags["request_id"] == response.headers["X-Request-ID"] != ""
    assert tags["method"] == "POST"
    assert "secret" not in str(tags)


def test_the_task_failure_handler_passes_on_the_name_and_id_and_nothing_else(monkeypatch) -> None:
    from app.worker import error_tracking as worker_error_tracking

    calls: list[tuple[BaseException, dict]] = []
    monkeypatch.setattr(error_tracking, "capture_error", lambda exc, **tags: calls.append((exc, tags)))
    exc = RuntimeError("task broke")

    worker_error_tracking.report_task_failure(
        sender=types.SimpleNamespace(name="app.worker.tasks.parse_report"), task_id="tid-1", exception=exc,
        args=("project-data",), kwargs={"token": "x"}, traceback=None, einfo=None,
    )

    assert calls == [(exc, {"task": "app.worker.tasks.parse_report", "task_id": "tid-1"})]
