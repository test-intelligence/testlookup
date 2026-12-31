"""Every model call through the real wrapper leaves one GenAI span.

The agent workflow traced each step, but not the model calls inside it, and
chat and triage call a model outside any step. These tests drive the REAL
``BudgetedLLM`` with a real OpenTelemetry provider and read the finished spans.
"""
from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessageChunk, HumanMessage
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind, StatusCode, get_current_span

from app.services import llm_call_span, llm_circuit_breaker, llm_cost_reservation as cost
from app.services.llm_cost_reservation import Reservation
from app.services.llm_factory import BudgetedLLM

PROMPT = "private prompt text 4471"
ANSWER = "private answer text 9902"


@pytest.fixture
def spans(monkeypatch):
    from app.core.config import settings

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    monkeypatch.setattr(llm_call_span, "get_tracer", provider.get_tracer)

    async def available(*_a, **_k):
        return None

    async def reserve(provider_name, model, *, input_tokens, max_output_tokens):
        return Reservation(key="k", project_id=str(uuid.uuid4()), estimated_usd=0.5, ttl_seconds=60)

    async def settle(*_a, **_k):
        return None

    async def outcome(*_a, **_k):
        return None

    monkeypatch.setattr(settings, "LLM_CLUSTER_MAX_CONCURRENT", 0)
    monkeypatch.setattr(llm_circuit_breaker, "require_available", available)
    monkeypatch.setattr(llm_circuit_breaker.LLMCircuitBreaker, "record_failure", staticmethod(outcome))
    monkeypatch.setattr(llm_circuit_breaker.LLMCircuitBreaker, "record_success", staticmethod(outcome))
    monkeypatch.setattr(llm_circuit_breaker.LLMCircuitBreaker, "is_known_open", staticmethod(lambda *_a: False))
    monkeypatch.setattr(cost, "reserve", reserve)
    monkeypatch.setattr(cost, "settle", settle)
    return exporter


class _Inner:
    max_tokens = 100

    def __init__(self, *, fail=None, usage=(21, 8), pieces=("a", "b", "c")):
        self.fail = fail
        self.usage = usage
        self.pieces = pieces
        self.span_ids: list[int] = []

    def _result(self):
        if self.fail is not None:
            raise self.fail
        usage = {"input_tokens": self.usage[0], "output_tokens": self.usage[1]} if self.usage else None
        return SimpleNamespace(content=ANSWER, usage_metadata=usage, response_metadata={})

    async def ainvoke(self, *_a, **_k):
        self.span_ids.append(get_current_span().get_span_context().span_id)
        return self._result()

    def invoke(self, *_a, **_k):
        self.span_ids.append(get_current_span().get_span_context().span_id)
        return self._result()

    def astream(self, *_a, **_k):
        return self._chunks()

    async def _chunks(self):
        for index, piece in enumerate(self.pieces):
            if self.fail is not None and index == 1:
                raise self.fail
            last = index == len(self.pieces) - 1
            yield AIMessageChunk(
                content=piece,
                usage_metadata=(
                    {"input_tokens": self.usage[0], "output_tokens": self.usage[1],
                     "total_tokens": sum(self.usage)} if last and self.usage else None
                ),
            )


def _llm(inner, model="mistral-nemo"):
    return BudgetedLLM(inner, provider="ollama", model=model)


def _only(spans):
    finished = spans.get_finished_spans()
    assert len(finished) == 1, [span.name for span in finished]
    return finished[0]


def _holds_no_text(span):
    text = repr((span.name, dict(span.attributes), span.status.description,
                 [(event.name, dict(event.attributes)) for event in span.events]))
    assert "private" not in text and "4471" not in text and "9902" not in text


@pytest.mark.asyncio
async def test_a_call_leaves_one_client_span_with_model_and_token_counts(spans):
    inner = _Inner()
    await _llm(inner).ainvoke([HumanMessage(content=PROMPT)])

    span = _only(spans)
    assert span.name == "chat mistral-nemo" and span.kind is SpanKind.CLIENT
    assert dict(span.attributes) == {
        "gen_ai.operation.name": "chat",
        "gen_ai.provider.name": "ollama",
        "gen_ai.request.model": "mistral-nemo",
        "gen_ai.usage.input_tokens": 21,
        "gen_ai.usage.output_tokens": 8,
    }
    assert span.status.status_code is StatusCode.UNSET
    assert span.instrumentation_scope.name == "testlookup.llm"
    # The span was current while the provider client ran, so the HTTP
    # client's own span becomes its child.
    assert inner.span_ids == [span.context.span_id]
    assert not get_current_span().get_span_context().is_valid
    _holds_no_text(span)


@pytest.mark.asyncio
async def test_a_failed_call_is_marked_with_the_error_class_and_not_its_message(spans):
    inner = _Inner(fail=RuntimeError(f"provider echoed: {PROMPT}"))
    with pytest.raises(RuntimeError):
        await _llm(inner).ainvoke([HumanMessage(content=PROMPT)])

    span = _only(spans)
    assert span.status.status_code is StatusCode.ERROR and not span.status.description
    assert span.attributes["error.type"] == "RuntimeError"
    assert "gen_ai.usage.input_tokens" not in span.attributes
    assert not span.events
    _holds_no_text(span)


@pytest.mark.asyncio
async def test_a_call_that_times_out_ends_its_span_as_a_timeout(spans):
    class _Slow(_Inner):
        async def ainvoke(self, *_a, **_k):
            await asyncio.sleep(5)

    llm = BudgetedLLM(_Slow(), provider="ollama", model="m", default_timeout_seconds=0.05)
    with pytest.raises(TimeoutError):
        await llm.ainvoke([HumanMessage(content=PROMPT)])

    span = _only(spans)
    assert span.attributes["error.type"] == "TimeoutError"
    assert span.status.status_code is StatusCode.ERROR


@pytest.mark.asyncio
async def test_unreported_usage_leaves_the_counts_out_instead_of_writing_zero(spans):
    await _llm(_Inner(usage=None)).ainvoke([HumanMessage(content=PROMPT)])

    span = _only(spans)
    assert "gen_ai.usage.input_tokens" not in span.attributes
    assert "gen_ai.usage.output_tokens" not in span.attributes


@pytest.mark.asyncio
async def test_a_stream_is_one_span_that_ends_with_the_reported_usage(spans):
    chunks = [chunk async for chunk in _llm(_Inner(usage=(120, 7))).astream([HumanMessage(content=PROMPT)])]

    assert "".join(chunk.content for chunk in chunks) == "abc"
    span = _only(spans)
    assert span.name == "chat mistral-nemo"
    assert span.attributes["gen_ai.usage.input_tokens"] == 120
    assert span.attributes["gen_ai.usage.output_tokens"] == 7
    assert span.status.status_code is StatusCode.UNSET
    _holds_no_text(span)


@pytest.mark.asyncio
async def test_a_stream_that_fails_midway_ends_its_span_as_failed(spans):
    stream = _llm(_Inner(fail=ConnectionResetError(PROMPT))).astream([HumanMessage(content=PROMPT)])
    with pytest.raises(ConnectionResetError):
        [chunk async for chunk in stream]

    span = _only(spans)
    assert span.attributes["error.type"] == "ConnectionResetError"
    assert span.status.status_code is StatusCode.ERROR
    _holds_no_text(span)


@pytest.mark.asyncio
async def test_a_reader_that_stops_a_stream_ends_the_span_without_blaming_the_provider(spans):
    stream = _llm(_Inner()).astream([HumanMessage(content=PROMPT)])
    assert (await stream.__anext__()).content == "a"
    await stream.aclose()

    span = _only(spans)
    assert span.status.status_code is StatusCode.UNSET
    assert "error.type" not in span.attributes
    assert span.attributes["testlookup.llm.stream_stopped_early"] is True


def test_a_synchronous_call_is_traced_too(spans):
    inner = _Inner()
    _llm(inner).invoke([HumanMessage(content=PROMPT)])

    span = _only(spans)
    assert span.attributes["gen_ai.usage.output_tokens"] == 8
    assert inner.span_ids == [span.context.span_id]


@pytest.mark.asyncio
async def test_a_call_refused_before_the_provider_leaves_no_span(spans, monkeypatch):
    async def refuse(*_a, **_k):
        raise cost.CostCapExceeded("cap")

    monkeypatch.setattr(cost, "reserve", refuse)
    with pytest.raises(cost.CostCapExceeded):
        await _llm(_Inner()).ainvoke([HumanMessage(content=PROMPT)])

    assert spans.get_finished_spans() == ()


@pytest.mark.asyncio
async def test_a_long_model_or_provider_name_is_cut(spans):
    llm = BudgetedLLM(_Inner(), provider="p" * 300, model="m" * 300)
    await llm.ainvoke([HumanMessage(content=PROMPT)])

    span = _only(spans)
    assert span.attributes["gen_ai.request.model"] == "m" * 120
    assert span.attributes["gen_ai.provider.name"] == "p" * 64
    # The reference collector replaces a span name longer than 128 characters.
    assert span.name == "chat " + "m" * 120 and len(span.name) <= 128


@pytest.mark.asyncio
async def test_a_broken_tracer_never_breaks_the_call(spans, monkeypatch):
    def broken(_name):
        raise RuntimeError("no tracer")

    monkeypatch.setattr(llm_call_span, "get_tracer", broken)
    result = await _llm(_Inner()).ainvoke([HumanMessage(content=PROMPT)])
    chunks = [chunk async for chunk in _llm(_Inner()).astream([HumanMessage(content=PROMPT)])]

    assert result.content == ANSWER and len(chunks) == 3
    assert spans.get_finished_spans() == ()


@pytest.mark.asyncio
async def test_a_span_that_cannot_be_written_never_breaks_the_call(spans, monkeypatch):
    class _Span:
        def set_attribute(self, *_a, **_k):
            raise RuntimeError("attribute refused")

        def set_status(self, *_a, **_k):
            raise RuntimeError("status refused")

        def end(self):
            raise RuntimeError("end refused")

    class _Tracer:
        def start_span(self, *_a, **_k):
            return _Span()

    monkeypatch.setattr(llm_call_span, "get_tracer", lambda _name: _Tracer())
    result = await _llm(_Inner()).ainvoke([HumanMessage(content=PROMPT)])
    with pytest.raises(RuntimeError, match="provider down"):
        await _llm(_Inner(fail=RuntimeError("provider down"))).ainvoke([HumanMessage(content=PROMPT)])

    assert result.content == ANSWER


@pytest.mark.asyncio
async def test_the_call_is_a_child_of_the_span_around_it(spans, monkeypatch):
    """An agent step's span is current when the step calls a model."""
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(spans))
    monkeypatch.setattr(llm_call_span, "get_tracer", provider.get_tracer)
    with provider.get_tracer("step").start_as_current_span("testlookup.agent.step") as step:
        await _llm(_Inner()).ainvoke([HumanMessage(content=PROMPT)])
        chunks = [chunk async for chunk in _llm(_Inner()).astream([HumanMessage(content=PROMPT)])]
        assert get_current_span() is step

    assert len(chunks) == 3
    calls = [span for span in spans.get_finished_spans() if span.name.startswith("chat ")]
    assert len(calls) == 2
    for call in calls:
        assert call.parent.span_id == step.get_span_context().span_id
        assert call.context.trace_id == step.get_span_context().trace_id
