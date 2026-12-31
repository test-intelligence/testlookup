"""The reference collector stores a model call's bounded facts and nothing else."""
from __future__ import annotations

import importlib.util
import os
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "infra/monitoring/otel-collector/config.yml"
BINARY = os.environ.get("OTELCOL_TEST_BINARY")
KEPT = {
    "gen_ai.operation.name", "gen_ai.provider.name", "gen_ai.request.model",
    "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens", "testlookup.stage.name",
}
PAYLOAD = {
    "gen_ai.prompt", "gen_ai.completion", "gen_ai.input.messages", "gen_ai.output.messages",
    "gen_ai.system_instructions", "gen_ai.tool.call.arguments", "gen_ai.tool.call.result",
    "testlookup.pipeline_run_id",
}


def _span_statements():
    config = yaml.safe_load(CONFIG.read_text())
    groups = config["processors"]["transform/privacy"]["trace_statements"]
    return next(group["statements"] for group in groups if group["context"] == "span")


def test_the_span_allowlist_names_the_bounded_model_call_facts_and_no_payload():
    statements = _span_statements()
    keep = next(statement for statement in statements if statement.startswith("keep_keys("))
    names = set(yaml.safe_load(keep[keep.index("["):keep.rindex("]") + 1]))
    assert KEPT <= names
    assert not PAYLOAD & names
    # Each kept name has a rule that removes a value outside its closed shape.
    for name in KEPT:
        assert sum(statement.startswith(f'delete_key(attributes, "{name}") where not ') for statement in statements) == 1, name
    assert statements.index(keep) < min(
        index for index, statement in enumerate(statements) if statement.startswith('delete_key(attributes, "gen_ai.')
    )


def _harness():
    spec = importlib.util.spec_from_file_location("collector_harness", Path(__file__).with_name("test_otel_collector.py"))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _value(value):
    return {"intValue": str(value)} if isinstance(value, int) else {"stringValue": value}


def _trace(harness, identifier, attributes):
    now = time.time_ns()
    return {"resourceSpans": [{"resource": harness._resource(), "scopeSpans": [{"scope": {"name": "testlookup.llm"}, "spans": [{
        "traceId": f"{identifier:032x}", "spanId": f"{identifier:016x}", "name": "chat mistral-nemo", "kind": 3,
        "startTimeUnixNano": str(now - 1_000_000), "endTimeUnixNano": str(now),
        "attributes": [{"key": key, "value": _value(value)} for key, value in attributes.items()],
        "status": {"code": 1},
    }]}]}]}


@pytest.mark.skipif(not BINARY, reason="requires checksum-verified pinned Collector Contrib binary")
def test_real_collector_keeps_well_formed_model_call_facts_and_drops_the_rest(tmp_path):
    harness = _harness()
    good = {
        "gen_ai.operation.name": "chat", "gen_ai.provider.name": "ollama",
        "gen_ai.request.model": "mistralai/mistral-nemo:12b", "gen_ai.usage.input_tokens": 120,
        "gen_ai.usage.output_tokens": 7, "testlookup.stage.name": "root_cause", "error.type": "TimeoutError",
    }
    payload = {name: "synthetic-private-canary" for name in PAYLOAD}
    bad = {
        "gen_ai.operation.name": "synthetic-private-canary", "gen_ai.provider.name": "Synthetic Private Canary",
        "gen_ai.request.model": "synthetic private canary", "gen_ai.usage.input_tokens": "synthetic-private-canary",
        "gen_ai.usage.output_tokens": "7", "testlookup.stage.name": "Synthetic-Private-Canary",
    }
    with harness._collector(tmp_path) as (state, lock, post, _metrics, _kill, _start):
        with lock:
            state["failed"] = False
        assert post("traces", _trace(harness, 1, {**good, **payload})) == 200
        assert post("traces", _trace(harness, 2, bad)) == 200

        def received():
            with lock:
                messages = list(state["received"])
            found = {}
            for message in messages:
                for resource in message.resource_spans:
                    for scope in resource.scope_spans:
                        for span in scope.spans:
                            found[int.from_bytes(span.trace_id, "big")] = {
                                item.key: (item.value.int_value if item.value.HasField("int_value") else item.value.string_value)
                                for item in span.attributes
                            }
            return found if set(found) == {1, 2} else None

        found = harness._eventually(received)
        assert found[1] == good
        assert found[2] == {}
        with lock:
            assert "synthetic-private-canary" not in str(state["received"])
