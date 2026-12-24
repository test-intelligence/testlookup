"""A request's trace on the real application: what it links, and what leaves.

Until the application resolved ``fastapi.FastAPI`` after tracing setup, the API
made no HTTP server span at all, so nothing here could be observed. With the
span in place, three things follow that ``tests/test_api_trace_startup.py``
(the span exists and the access log carries its ids) does not look at:

* a task published while a request is being served joins that request's
  trace. The release signal gate needs it: it sends ``POST /api/v1/ingest``
  with a trace context and then looks for the ingestion worker's log line under
  the same trace id;
* the two requests that gate traces, ``GET /health/version`` and
  ``POST /api/v1/ingest``, are not left out of tracing;
* a server span is the first span to say who called. The exporter is handed
  it without the caller's address, port and user agent, and without the query
  string or any credential the request carried.

One fresh interpreter serves all of it, because the tracer provider and the
FastAPI instrumentation are process-wide. It imports the real ``app.main.app``
and puts a recorder where the OTLP exporter is built, so what the recorder
receives is what a directly configured OTLP endpoint would be sent, with no
collector in front. The broker is Kombu's in-memory transport.

Not shown here: the ingest handler itself is not run (its request is refused
as malformed before any dependency, so no database is needed). The publication
goes through ``publish_upload``, the function that handler uses, from a route
added to the real application for this test.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from app.core.tracing import CALLER_ATTRIBUTES

pytest.importorskip("opentelemetry.sdk.trace")

pytestmark = pytest.mark.regression

TRACE_ID = "0af7651916cd43dd8448eb211c80319c"
CALLER_SPAN_ID = "b7ad6b7169203331"
SENT = {
    "trace_id": TRACE_ID,
    "parent_id": CALLER_SPAN_ID,
    # Documentation address ranges (RFC 5737); nobody's address.
    "address": "203.0.113.77",
    "port": 51234,
    "forwarded": "198.51.100.9",
    "user_agent": "trace-link-agent/1.0 (synthetic)",
    "bearer": "fake-bearer-value-000",
    "cookie": "fake-cookie-value-000",
    "token": "fake-access-token-abc123",
}

_CHILD = r'''
import json
import os
import uuid

from opentelemetry.exporter.otlp.proto.http import trace_exporter
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

SENT = []


class Recorder(SpanExporter):
    # Stands where the OTLP exporter is built: what it is handed is what a
    # directly configured endpoint would be sent.
    def __init__(self, *args, **kwargs):
        pass

    def export(self, spans):
        SENT.extend(spans)
        return SpanExportResult.SUCCESS

    def shutdown(self):
        return None

    def force_flush(self, timeout_millis=30000):
        return True


trace_exporter.OTLPSpanExporter = Recorder

from celery.signals import before_task_publish
from fastapi.testclient import TestClient
from opentelemetry import trace

from app.main import app
from app.worker.celery_app import celery_app
from app.worker.upload_dispatch import publish_upload

CREATED = InMemorySpanExporter()
trace.get_tracer_provider().add_span_processor(SimpleSpanProcessor(CREATED))
published = []


def record(headers=None, **_kwargs):
    published.append((headers or {}).get("traceparent"))


# Connected after the application's own receivers, so it sees their result.
before_task_publish.connect(record, weak=False)


async def publish_probe():
    task = celery_app.tasks["app.worker.celery_app.queue_delivery_probe"]
    await publish_upload(task, kwargs={"correlation_id": "trace-link"}, task_id=str(uuid.uuid4()))
    return {"published": True}


app.add_api_route("/trace-link-probe", publish_probe, methods=["POST"])

sent = json.loads(os.environ["TRACE_LINK_SENT"])
client = TestClient(app, client=(sent["address"], sent["port"]), raise_server_exceptions=False)
headers = {
    "traceparent": "00-" + sent["trace_id"] + "-" + sent["parent_id"] + "-01",
    "Authorization": "Bearer " + sent["bearer"],
    "Cookie": "session=" + sent["cookie"],
    "User-Agent": sent["user_agent"],
    "X-Forwarded-For": sent["forwarded"],
}
statuses = {}
for method, path, body in (
    ("GET", "/health/version", None),
    # A body that is not JSON is refused before any dependency runs, so no
    # database is needed to see that the route is traced.
    ("POST", "/api/v1/ingest", b"{"),
    ("POST", "/trace-link-probe", None),
    ("GET", "/api/v1/stream/sse/11111111-1111-1111-1111-111111111111?token=" + sent["token"], None),
):
    extra = {"Content-Type": "application/json"} if body is not None else {}
    response = client.request(method, path, headers={**headers, **extra}, content=body)
    statuses[method + " " + path.split("?")[0]] = response.status_code
trace.get_tracer_provider().force_flush()


def described(spans):
    return [{
        "name": span.name,
        "kind": span.kind.name,
        "trace_id": format(span.context.trace_id, "032x"),
        "span_id": format(span.context.span_id, "016x"),
        "parent_id": format(span.parent.span_id, "016x") if span.parent else None,
        "attributes": dict(span.attributes or {}),
        "text": span.to_json(),
    } for span in spans]


print("TRACE_LINK_REPORT=" + json.dumps({
    "statuses": statuses,
    "published": published,
    "created": described(CREATED.get_finished_spans()),
    "exported": described(SENT),
}, default=str))
'''


@pytest.fixture(scope="module")
def report() -> dict:
    env = {
        **os.environ,
        "TRACE_LINK_SENT": json.dumps(SENT),
        "OTEL_ENABLED": "true",
        "OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector.invalid:4318",
        "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": "",
        "OTEL_TRACES_SAMPLER": "always_on",
        "OTEL_PYTHON_FASTAPI_EXCLUDED_URLS": "",
        "OTEL_PYTHON_EXCLUDED_URLS": "",
        "OTEL_PYTHON_ASGI_EXCLUDE_SPANS": "",
        "OTEL_SEMCONV_STABILITY_OPT_IN": "",
        "CELERY_BROKER_URL": "memory://",
        "CELERY_RESULT_BACKEND": "cache+memory://",
        "APP_ENV": "development",
        "LOG_LEVEL": "ERROR",
    }
    result = subprocess.run(
        [sys.executable, "-c", _CHILD],
        cwd=Path(__file__).resolve().parents[2],
        env=env, capture_output=True, text=True, timeout=180,
    )
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-4000:]
    lines = [line for line in result.stdout.splitlines() if line.startswith("TRACE_LINK_REPORT=")]
    assert len(lines) == 1, "the child printed no report"
    return json.loads(lines[0].split("=", 1)[1])


def _server_span(spans: list[dict], name: str) -> dict:
    matching = [span for span in spans if span["kind"] == "SERVER" and span["name"] == name]
    assert len(matching) == 1, f"expected one server span named {name!r}, found {len(matching)}"
    return matching[0]


@pytest.mark.parametrize(
    ("request_line", "status"),
    [("GET /health/version", 200), ("POST /api/v1/ingest", 422)],
)
def test_the_requests_the_signal_gate_traces_get_a_server_span(report, request_line, status):
    assert report["statuses"][request_line] == status
    span = _server_span(report["exported"], request_line)
    assert span["trace_id"] == TRACE_ID, "the server span is not in the caller's trace"
    assert span["parent_id"] == CALLER_SPAN_ID
    assert span["attributes"]["http.route"] == request_line.split(" ", 1)[1]
    assert span["attributes"]["http.status_code"] == status


def test_a_task_published_during_a_request_joins_the_requests_trace(report):
    assert report["statuses"]["POST /trace-link-probe"] == 200
    assert len(report["published"]) == 1, "exactly one task is published by the probe request"
    version, trace_id, parent_id, flags = report["published"][0].split("-")
    assert (version, trace_id, flags) == ("00", TRACE_ID, "01")

    # The header names the producer span, and that span hangs off the request.
    publish, = [span for span in report["exported"] if span["name"] == "celery.publish"]
    request = _server_span(report["exported"], "POST /trace-link-probe")
    assert publish["kind"] == "PRODUCER"
    assert publish["span_id"] == parent_id
    assert publish["trace_id"] == TRACE_ID
    assert publish["parent_id"] == request["span_id"]


def test_a_server_span_is_exported_without_who_called(report):
    created = [span for span in report["created"] if span["kind"] == "SERVER"]
    exported = [span for span in report["exported"] if span["kind"] == "SERVER"]
    assert len(created) == len(exported) == 4

    # The instrumentation did record the caller; otherwise this proves nothing.
    for span in created:
        assert SENT["address"] in span["attributes"].values(), span["name"]
        assert SENT["user_agent"] in span["attributes"].values(), span["name"]

    for span in exported:
        assert not CALLER_ATTRIBUTES & set(span["attributes"]), span["name"]
    everything = "\n".join(span["text"] for span in report["exported"])
    for value in (SENT["address"], SENT["forwarded"], SENT["user_agent"]):
        assert value not in everything


def test_a_server_span_is_exported_without_the_query_or_a_credential(report):
    everything = "\n".join(span["text"] for span in report["exported"])
    for value in (SENT["token"], SENT["bearer"], SENT["cookie"]):
        assert value not in everything
    # Still a trace of the request: the route and the outcome are kept.
    stream = _server_span(report["exported"], "GET /api/v1/stream/sse/{project_id}")
    assert stream["attributes"]["http.route"] == "/api/v1/stream/sse/{project_id}"
    assert stream["attributes"]["http.url"].endswith("?[REDACTED]")
