"""Tracing around an agent step may fail, the step may not (``agent_step_tracing.trace_agent_step``).

Every node of the pipeline runs inside this context manager. If a broken exporter could swallow a step's error, a failed
analysis would be stored as a finished one; if it could raise, telemetry would stop the pipeline.
What a healthy span carries is in ``test_agent_step_tracing.py``.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.services import agent_step_tracing as tracing


class Span:
    def __init__(self, fails=False) -> None:
        self.fails, self.attributes = fails, {}

    def set_attribute(self, name, value):
        if self.fails:
            raise RuntimeError("attribute refused")
        self.attributes[name] = value


class Tracer:
    """One span; ``broken`` names the part of the tracing that raises."""

    def __init__(self, broken=None) -> None:
        self.broken, self.span, self.started, self.ended_with = broken, Span(broken == "attribute"), {}, "still open"

    def start_as_current_span(self, _name, *, attributes):
        if self.broken == "start":
            raise RuntimeError("no exporter")
        self.started = attributes
        return self

    def __enter__(self):
        return self.span

    def __exit__(self, kind, _error, _traceback):
        self.ended_with = kind
        if self.broken == "export":
            raise RuntimeError("collector is down")


class Counter:
    def __init__(self, fails) -> None:
        self.fails, self.counted = fails, []

    def labels(self, **labels):
        if self.fails:
            raise ValueError("label set refused")
        return SimpleNamespace(inc=lambda: self.counted.append(labels))


@pytest.fixture
def install(monkeypatch):
    def with_broken(part=None):
        tracer, counter = Tracer(part), Counter(part == "metric")
        monkeypatch.setattr(tracing, "get_tracer", lambda _name: tracer)
        monkeypatch.setattr(tracing, "agent_invocations_total", counter)
        return tracer, counter

    return with_broken


@pytest.mark.parametrize("broken", [None, "start", "attribute", "metric", "export"])
def test_the_step_runs_and_its_own_error_comes_out_whatever_part_of_tracing_fails(install, broken):
    tracer, counter = install(broken)
    done = []

    with tracing.trace_agent_step("summary", {}):
        tracing.record_gen_ai_request(provider="ollama", model="m")
        done.append("worked")
    with pytest.raises(KeyError, match="the step's own error"):
        with tracing.trace_agent_step("summary", {}):
            raise KeyError("the step's own error")

    assert done == ["worked"]
    if broken not in ("start",):
        assert tracer.ended_with is KeyError, "the span was not told how the step ended"
    if broken != "metric":
        assert [labels["status"] for labels in counter.counted] == ["success", "error"]


def test_a_stage_nobody_registered_is_traced_under_its_own_name(install):
    tracer, counter = install()
    with tracing.trace_agent_step("made_up", {"pipeline_run_id": "p1", "_attempt": 3}):
        pass
    assert counter.counted == [{"agent": "agent.made_up.unknown", "tier": "deterministic", "status": "success"}]
    assert (tracer.started["testlookup.agent_id"], tracer.started["testlookup.pipeline_run_id"], tracer.started["attempt"]) == (
        "agent.made_up.unknown", "p1", 3)


@pytest.mark.parametrize(("attempt", "shown"), [(None, 1), (0, 1), (-2, 1), (True, 1), ("4", 1), (4, 4)])
def test_the_attempt_is_a_real_count_starting_at_one(install, attempt, shown):
    tracer, _counter = install()
    with tracing.trace_agent_step("summary", {"_attempt": attempt}):
        pass
    assert tracer.started["attempt"] == shown


def test_only_real_token_counts_are_added_up(install):
    """A provider that reports nothing, or nonsense, must not make the total of the others wrong."""
    tracer, _counter = install()
    with tracing.trace_agent_step("summary", {}):
        tracing.record_gen_ai_request(provider="ollama", model="m")
        tracing.record_gen_ai_request(provider="", model="")
        for reported in ((100, 20), (-5, -1), (True, True), (None, "7"), (1.5, 3)):
            tracing.record_gen_ai_usage(input_tokens=reported[0], output_tokens=reported[1])
    shown = tracer.span.attributes
    assert (shown["gen_ai.usage.input_tokens"], shown["gen_ai.usage.output_tokens"], shown["testlookup.llm_calls"]) == (100, 23, 2)
    assert (shown["gen_ai.provider.name"], shown["gen_ai.request.model"]) == ("unknown", "unknown")


def test_a_step_inside_a_step_keeps_its_calls_to_itself_and_nothing_leaks_out(install, monkeypatch):
    install()
    outer, inner = Tracer(), Tracer()
    tracers = iter((outer, inner))
    monkeypatch.setattr(tracing, "get_tracer", lambda _name: next(tracers))

    with tracing.trace_agent_step("summary", {}):
        with pytest.raises(RuntimeError):
            with tracing.trace_agent_step("triage", {}):
                tracing.record_gen_ai_usage(input_tokens=5, output_tokens=5)
                raise RuntimeError("inner failed")
        tracing.record_gen_ai_usage(input_tokens=1, output_tokens=2)
    tracing.record_gen_ai_request(provider="ollama", model="m")  # outside every step, as is the next line
    tracing.record_gen_ai_usage(input_tokens=1000, output_tokens=1000)

    assert [(t.span.attributes["gen_ai.usage.input_tokens"], t.span.attributes["testlookup.step.outcome"]) for t in (outer, inner)] == [
        (1, "success"), (5, "error")]
