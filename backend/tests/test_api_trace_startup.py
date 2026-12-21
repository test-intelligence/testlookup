"""Exercise real API HTTP instrumentation in a fresh interpreter."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("enabled", ["true", "false"])
def test_api_server_span_and_access_log_share_incoming_trace(enabled):
    # The global tracer provider and FastAPI instrumentor are process-wide.
    # A fresh process avoids coupling this test to pytest's import order.
    code = """
import json
import os
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from app.main import app

enabled = os.environ["OTEL_ENABLED"] == "true"
exporter = InMemorySpanExporter()
if enabled:
    trace.get_tracer_provider().add_span_processor(SimpleSpanProcessor(exporter))
trace_id = "1" * 32
parent_id = "2" * 16
# Exercise the real application stack without starting its service-backed lifespan.
response = TestClient(app).get("/health/version", headers={
    "traceparent": f"00-{trace_id}-{parent_id}-01",
})
assert response.status_code == 200, response.text
assert response.headers.get("X-Request-ID")
servers = [s for s in exporter.get_finished_spans() if s.kind == trace.SpanKind.SERVER]
if enabled:
    server, = servers
    assert server.context.trace_id == int(trace_id, 16)
    assert server.parent.span_id == int(parent_id, 16)
    print(json.dumps({"test_server_span_id": format(server.context.span_id, "016x")}))
else:
    assert not servers
"""
    env = {
        **os.environ,
        "OTEL_ENABLED": enabled,
        "OTEL_EXPORTER_OTLP_ENDPOINT": "",
        "OTEL_TRACES_SAMPLER": "always_on",
        "OTEL_PYTHON_FASTAPI_EXCLUDED_URLS": "",
        "OTEL_PYTHON_EXCLUDED_URLS": "",
        "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": "",
        "LOG_FORMAT": "json",
        "LOG_LEVEL": "INFO",
        "APP_ENV": "development",
    }
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    records = []
    for line in (result.stdout + "\n" + result.stderr).splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            records.append(record)
    request_log, = [r for r in records if r.get("event") == "http_request"]
    if enabled == "true":
        receipt, = [r for r in records if "test_server_span_id" in r]
        assert request_log["trace_id"] == "1" * 32
        assert request_log["span_id"] == receipt["test_server_span_id"]
    else:
        assert not request_log.get("trace_id")
        assert not request_log.get("span_id")
