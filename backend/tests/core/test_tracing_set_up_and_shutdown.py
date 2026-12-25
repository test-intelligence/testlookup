"""Tracing is optional: a missing part, a failing instrumentor or a dead sink never stops the process.

And what does leave the process goes only to the collector it was meant for. ``tests/test_tracing.py`` covers which
exporter is chosen; here are the ways in which setting one up, sending to it and shutting it down can go wrong.
"""
from __future__ import annotations

import logging
import sys
from types import SimpleNamespace
from typing import Any

import pytest
import requests
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http import trace_exporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.core import tracing
from tests.test_tracing import _exporters, _spy

STATE = ("_provider", "_provider_pid", "_shutdown_thread", "_shutdown_requested", "_shutdown_deadline", "_initialised", "_exit_registered")


@pytest.fixture(autouse=True)
def own_tracing_state(monkeypatch):
    """The module's record of the process-wide provider, put back afterwards; the exit hook counts as registered."""
    for name in STATE:
        monkeypatch.setattr(tracing, name, getattr(tracing, name))
    monkeypatch.setattr(tracing, "_initialised", False)
    monkeypatch.setattr(tracing, "_exit_registered", True)


def start(environment: str = "production", endpoint: str | None = "http://otel-collector:4318") -> bool:
    return tracing.setup_tracing("testlookup", "1.0", environment, otlp_endpoint=endpoint)


# ── sending to the collector ─────────────────────────────────────────────────


@pytest.mark.parametrize(("endpoint", "inside"), [
    ("http://otel-collector:4318", True), ("http://testlookup-otel.testlookup-telemetry.svc:4318/v1/traces", True),
    ("https://traces.example.test:4318", False), ("http://otel-collector.example.test:4318", False),
])
def test_spans_for_the_deployments_own_collector_take_no_detour(endpoint, inside, monkeypatch):
    """No proxy of the environment and no redirect: a stray setting must not carry the spans out of the cluster."""
    _spy(monkeypatch)
    sessions: list[requests.Session] = []

    class Exporter(trace_exporter.OTLPSpanExporter):
        def __init__(self, **kwargs: Any) -> None:
            super().__init__(**kwargs)
            sessions.append(kwargs.get("session") or requests.Session())

    monkeypatch.setattr(trace_exporter, "OTLPSpanExporter", Exporter)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.setenv(name, "http://proxy.example.test:3128")
    for name in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(name, raising=False)
    assert start(endpoint=endpoint) is True
    [session] = sessions
    proxies = session.merge_environment_settings(endpoint, {}, False, None, None)["proxies"]
    assert bool(proxies) is (not inside)

    asked: list[str] = []

    class MovedElsewhere(requests.adapters.BaseAdapter):
        def send(self, request: Any, **_kw: Any) -> requests.Response:
            asked.append(request.url)
            answer = requests.Response()
            answer.status_code, answer.request, answer.url = 307, request, request.url
            answer.headers["Location"] = "https://elsewhere.example.test/v1/traces"
            answer.raw = SimpleNamespace(close=lambda: None, read=lambda *_a, **_kw: b"", release_conn=lambda: None)
            return answer

        def close(self) -> None:
            return None

    for scheme in ("http://", "https://"):
        session.mount(scheme, MovedElsewhere())
    with pytest.raises(requests.TooManyRedirects):
        session.post(endpoint, data=b"spans")
    assert (len(asked) == 1) is inside and asked[0].startswith(endpoint)


# ── a part that is missing or broken ─────────────────────────────────────────


@pytest.mark.parametrize(("environment", "sinks", "said"), [
    ("development", 1, "falling back to ConsoleSpanExporter"), ("production", 0, "spans are NOT exported"),
])
def test_without_the_exporter_package_only_a_developer_gets_the_spans_on_the_console(environment, sinks, said, monkeypatch, caplog):
    consoles, providers = _spy(monkeypatch)
    monkeypatch.setitem(sys.modules, "opentelemetry.exporter.otlp.proto.http.trace_exporter", None)
    with caplog.at_level(logging.WARNING, logger=tracing.__name__):
        assert start(environment) is True
    assert len(consoles) == len(_exporters(providers[0])) == sinks
    assert said in caplog.text


def test_without_the_sdk_the_process_starts_untraced(monkeypatch, caplog):
    _consoles, providers = _spy(monkeypatch)
    monkeypatch.setitem(sys.modules, "opentelemetry.sdk.trace", None)
    with caplog.at_level(logging.WARNING, logger=tracing.__name__):
        assert start() is False
    assert providers == [] and "tracing disabled" in caplog.text


def test_one_instrumentor_that_fails_leaves_the_others_in_place(monkeypatch, caplog):
    monkeypatch.setattr(trace, "set_tracer_provider", lambda _provider: None)
    done: list[str] = []

    def broken() -> None:
        raise RuntimeError("unsupported version")

    for name in ("fastapi", "httpx", "redis"):
        monkeypatch.setattr(tracing, f"_instrument_{name}", lambda name=name: done.append(name))
    monkeypatch.setattr(tracing, "_instrument_sqlalchemy", broken)
    with caplog.at_level(logging.WARNING, logger=tracing.__name__):
        assert start(endpoint=None) is True
    assert done == ["fastapi", "httpx", "redis"]
    assert "skipped for SQLAlchemy: unsupported version" in caplog.text


@pytest.mark.parametrize("trouble", [None, ConnectionError("collector is gone")])
def test_the_last_spans_are_sent_once_and_a_failure_does_not_hold_the_exit(trouble, caplog):
    drained: list[str] = []

    def shutdown() -> None:
        drained.append("asked")
        if trouble:
            raise trouble

    tracing._prepare_provider_shutdown(SimpleNamespace(shutdown=shutdown))
    with caplog.at_level(logging.WARNING, logger=tracing.__name__):
        assert tracing.shutdown_tracing() is True
        assert tracing.shutdown_tracing() is True
    assert drained == ["asked"]
    assert ("trace_shutdown_failed" in caplog.text) is bool(trouble)


# ── addresses in spans ───────────────────────────────────────────────────────


@pytest.mark.parametrize(("key", "address", "exported"), [
    ("http.url", "http://[::1]:8000/api/v1/runs?token=fake-token", "http://[::1]:8000/api/v1/runs?[REDACTED]"),
    ("url.full", "/api/v1/runs?token=fake-token", "/api/v1/runs?[REDACTED]"),
    ("url.full", "/api/v1/runs#fake-token", "/api/v1/runs"),
    ("http.url", "file:///srv/fake-token", "[REDACTED]"),
    ("http.url", "http://api.test:port/fake-token", None),
], ids=["ipv6", "path only", "fragment", "no host", "cannot be read"])
def test_an_unusual_address_loses_its_secret_part_or_is_left_out(key, address, exported):
    provider, sink = TracerProvider(), InMemorySpanExporter()
    tracing.add_url_redaction(provider)
    provider.add_span_processor(SimpleSpanProcessor(sink))
    with provider.get_tracer("test").start_as_current_span("call") as span:
        span.set_attributes({key: address, "http.method": "GET"})
    provider.shutdown()
    [sent] = sink.get_finished_spans()
    assert dict(sent.attributes) == {"http.method": "GET", **({key: exported} if exported else {})}
    assert "fake-token" not in sent.to_json()
