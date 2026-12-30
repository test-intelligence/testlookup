"""The opt-in tail-sampling overlay keeps failed and slow traces and a share of the rest."""
from __future__ import annotations

import importlib.util
import json
import os
import random
import shutil
import subprocess
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / "infra/monitoring/otel-collector/config.yml"
OVERLAY = ROOT / "infra/monitoring/otel-collector/tail-sampling.yml"
COMPOSE = ROOT / "docker-compose.trace-sampling.yml"
BINARY = os.environ.get("OTELCOL_TEST_BINARY")
SETTINGS = {
    "TESTLOOKUP_TRACE_BASELINE_PERCENT": "10",
    "TESTLOOKUP_TRACE_SLOW_MS": "2000",
    "TESTLOOKUP_TRACE_DECISION_WAIT": "30s",
}


def _overlay():
    return yaml.safe_load(OVERLAY.read_text())


def test_the_overlay_changes_only_the_traces_pipeline():
    base, overlay = yaml.safe_load(BASE.read_text()), _overlay()
    assert set(overlay) == {"processors", "service"}
    assert set(overlay["processors"]) == {"tail_sampling"}
    assert overlay["service"] == {"pipelines": {"traces": {"processors": overlay["service"]["pipelines"]["traces"]["processors"]}}}
    # A later --config replaces a list whole, so the overlay must repeat the
    # base list exactly. Sampling comes last: spans wait in memory only after
    # the identity filter and the privacy projection have run.
    assert overlay["service"]["pipelines"]["traces"]["processors"] == [
        *base["service"]["pipelines"]["traces"]["processors"], "tail_sampling",
    ]
    assert "tail_sampling" not in base["processors"]
    assert "tail_sampling" not in base["service"]["pipelines"]["logs"]["processors"]


def test_failed_and_slow_traces_are_always_kept_and_memory_is_bounded():
    sampling = _overlay()["processors"]["tail_sampling"]
    policies = {policy["name"]: policy for policy in sampling["policies"]}
    assert set(policies) == {"failed", "server-error", "slow", "baseline"}
    assert policies["failed"]["status_code"] == {"status_codes": ["ERROR"]}
    assert policies["server-error"]["numeric_attribute"] == {
        "key": "http.response.status_code", "min_value": 500, "max_value": 599,
    }
    assert policies["slow"]["latency"] == {"threshold_ms": "${env:TESTLOOKUP_TRACE_SLOW_MS:-2000}"}
    assert policies["baseline"]["probabilistic"] == {
        "sampling_percentage": "${env:TESTLOOKUP_TRACE_BASELINE_PERCENT:-10}",
    }
    assert sampling["decision_wait"] == "${env:TESTLOOKUP_TRACE_DECISION_WAIT:-30s}"
    assert 0 < sampling["num_traces"] <= 10000
    # Dropped traces are not remembered beyond the in-memory window.
    assert set(sampling["decision_cache"]) == {"sampled_cache_size"}


def test_the_compose_file_and_the_overlay_agree_on_every_default():
    compose = yaml.safe_load(COMPOSE.read_text())
    assert set(compose["services"]) == {"otel-collector"}
    service = compose["services"]["otel-collector"]
    assert set(service) == {"command", "environment", "volumes"}
    assert service["command"] == [
        "--config=/etc/otelcol-contrib/config.yml", "--config=/etc/otelcol-contrib/tail-sampling.yml",
    ]
    assert service["volumes"] == [
        "./infra/monitoring/otel-collector/tail-sampling.yml:/etc/otelcol-contrib/tail-sampling.yml:ro",
    ]
    assert service["environment"] == {name: "${" + name + ":-" + default + "}" for name, default in SETTINGS.items()}
    text = OVERLAY.read_text()
    for name, default in SETTINGS.items():
        assert text.count("${env:" + name + ":-" + default + "}") == 1


def test_the_rendered_collector_keeps_its_hardening_and_gains_the_second_config():
    if shutil.which("docker") is None:
        pytest.skip("Docker Compose renderer is unavailable")
    if subprocess.run(["docker", "compose", "version"], capture_output=True, timeout=30, check=False).returncode != 0:
        pytest.skip("Docker Compose renderer is unavailable")
    placeholders = {
        name: "fixture-only"
        for name in (
            "GF_SECURITY_ADMIN_PASSWORD", "POSTGRES_PASSWORD", "MONGO_PASSWORD",
            "MINIO_ACCESS_KEY", "MINIO_SECRET_KEY", "MINIO_ROOT_USER",
            "MINIO_ROOT_PASSWORD", "FLOWER_PASSWORD", "REDIS_PASSWORD",
        )
    }
    # The defaults are under test, so a value from the caller's shell must not leak in.
    environment = {name: value for name, value in {**os.environ, **placeholders}.items() if name not in SETTINGS}
    files = ["docker-compose.yml", "docker-compose.monitoring.yml", "docker-compose.telemetry.yml"]

    def collector(extra):
        command = ["docker", "compose"]
        for name in [*files, *extra]:
            command += ["-f", name]
        rendered = subprocess.run(
            [*command, "config", "--no-env-resolution", "--format", "json"], cwd=ROOT,
            env=environment, capture_output=True, text=True, timeout=45, check=True,
        )
        return json.loads(rendered.stdout)["services"]["otel-collector"]

    before, after = collector([]), collector([COMPOSE.name])
    assert after["command"] == [
        "--config=/etc/otelcol-contrib/config.yml", "--config=/etc/otelcol-contrib/tail-sampling.yml",
    ]
    assert {name: after["environment"][name] for name in SETTINGS} == SETTINGS
    assert after["environment"]["GOMEMLIMIT"] == before["environment"]["GOMEMLIMIT"]
    mounts = {volume["target"]: volume for volume in after["volumes"]}
    assert mounts["/etc/otelcol-contrib/tail-sampling.yml"]["read_only"] is True
    assert set(mounts) == {volume["target"] for volume in before["volumes"]} | {"/etc/otelcol-contrib/tail-sampling.yml"}
    for key in ("image", "user", "read_only", "cap_drop", "security_opt", "networks", "mem_limit"):
        assert after.get(key) == before.get(key), key
    assert not after.get("ports")


@pytest.mark.skipif(not BINARY, reason="requires checksum-verified pinned Collector Contrib binary")
def test_pinned_collector_validates_the_base_with_the_overlay():
    arguments = [BINARY, "validate", "--config", str(BASE), "--config", str(OVERLAY)]
    result = subprocess.run(arguments, capture_output=True, text=True, timeout=20, check=False)
    assert result.returncode == 0, result.stderr
    bad = subprocess.run(arguments, capture_output=True, text=True, timeout=20, check=False,
                         env={**os.environ, "TESTLOOKUP_TRACE_BASELINE_PERCENT": "most"})
    assert bad.returncode != 0 and "sampling_percentage" in bad.stderr


def _harness():
    spec = importlib.util.spec_from_file_location("collector_harness", Path(__file__).with_name("test_otel_collector.py"))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _trace(harness, trace_id, span_id, *, failed=False, milliseconds=1, status=None):
    now = time.time_ns()
    attributes = [harness._attribute("http.route", "/health")]
    if status is not None:
        attributes.append({"key": "http.response.status_code", "value": {"intValue": str(status)}})
    return {"resourceSpans": [{"resource": harness._resource(), "scopeSpans": [{"scope": {"name": "synthetic"}, "spans": [{
        "traceId": f"{trace_id:032x}", "spanId": f"{span_id:016x}", "name": "synthetic.operation", "kind": 2,
        "startTimeUnixNano": str(now - milliseconds * 1_000_000), "endTimeUnixNano": str(now),
        "attributes": attributes, "status": {"code": 2 if failed else 1},
    }]}]}]}


@pytest.mark.skipif(not BINARY, reason="requires checksum-verified pinned Collector Contrib binary")
def test_real_collector_keeps_failed_slow_and_5xx_traces_and_drops_the_rest(tmp_path):
    harness = _harness()
    # Real trace ids are random; the share policy reads their low bits.
    identifiers = random.Random(7)
    groups = {name: [identifiers.getrandbits(128) for _ in range(count)]
              for name, count in (("ordinary", 40), ("failed", 3), ("slow", 3), ("server-error", 3), ("quick", 3))}
    # A zero share makes the outcome exact: only the three "always" policies keep anything.
    env = {"TESTLOOKUP_TRACE_BASELINE_PERCENT": "0", "TESTLOOKUP_TRACE_DECISION_WAIT": "2s"}
    with harness._collector(tmp_path, overlays=[OVERLAY], env=env) as (state, lock, post, _metrics, _kill, _start):
        with lock:
            state["failed"] = False
        for trace_id in groups["ordinary"]:
            assert post("traces", _trace(harness, trace_id, 1)) == 200
        for trace_id in groups["failed"]:
            assert post("traces", _trace(harness, trace_id, 1, failed=True)) == 200
        for trace_id in groups["slow"]:
            assert post("traces", _trace(harness, trace_id, 1, milliseconds=3000)) == 200
        for trace_id in groups["server-error"]:
            assert post("traces", _trace(harness, trace_id, 1, status=503)) == 200
        for trace_id in groups["quick"]:
            assert post("traces", _trace(harness, trace_id, 1, milliseconds=1500, status=404)) == 200
        expected = {(trace_id, 1) for name in ("failed", "slow", "server-error") for trace_id in groups[name]}

        def received():
            with lock:
                messages = list(state["received"])
            return {
                (int.from_bytes(span.trace_id, "big"), int.from_bytes(span.span_id, "big"))
                for message in messages for resource in message.resource_spans
                for scope in resource.scope_spans for span in scope.spans
            }

        harness._eventually(lambda: received() == expected)
        # A later span follows the decision already made for its trace.
        for trace_id in groups["failed"]:
            assert post("traces", _trace(harness, trace_id, 2)) == 200
        for trace_id in groups["ordinary"][:5]:
            assert post("traces", _trace(harness, trace_id, 2, failed=True)) == 200
        late = {(trace_id, 2) for trace_id in groups["failed"]}
        harness._eventually(lambda: received() == expected | late)
        time.sleep(3)  # longer than the decision wait: nothing else may follow
        assert received() == expected | late
