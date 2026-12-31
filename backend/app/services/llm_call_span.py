"""One OpenTelemetry span per model call, named by the GenAI conventions.

The agent workflow already traces each step (``agent_step_tracing``). A step
can make several model calls, and chat and triage call a model outside any
step, so the call itself had no span: its duration, its failure and its token
count could not be read from a trace.

A span holds the operation, the provider, the model name, the reported token
counts and, on failure, the exception's class name. It never holds a prompt,
a completion, a tool argument or an address. Nothing here may raise: tracing
is not the call.
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Iterator

from app.core.tracing import get_tracer

logger = logging.getLogger(__name__)

TRACER_NAME = "testlookup.llm"
OPERATION = "chat"
_MAX_PROVIDER_CHARS = 64
# "chat " plus the model stays inside the collector's 128-character span name.
_MAX_MODEL_CHARS = 120


class LLMCallSpan:
    """The span of one provider call. Every method swallows its own errors."""

    def __init__(self, provider: str, model: str) -> None:
        self._span: Any = None
        self._ended = False
        provider = str(provider or "unknown")[:_MAX_PROVIDER_CHARS]
        model = str(model or "unknown")[:_MAX_MODEL_CHARS]
        try:
            from opentelemetry.trace import SpanKind

            self._span = get_tracer(TRACER_NAME).start_span(
                f"{OPERATION} {model}",
                kind=SpanKind.CLIENT,
                attributes={
                    "gen_ai.operation.name": OPERATION,
                    "gen_ai.provider.name": provider,
                    "gen_ai.request.model": model,
                },
            )
        except Exception:  # noqa: BLE001 -- inference continues without the span
            logger.debug("llm_call_span_start_failed", exc_info=True)

    @contextmanager
    def active(self) -> Iterator[None]:
        """Make the span current, so the HTTP client's span becomes its child.

        Enter and leave in the same task, and never across a ``yield`` of an
        async generator: the context token belongs to the task that set it.
        """
        manager = None
        if self._span is not None:
            try:
                from opentelemetry import trace

                manager = trace.use_span(
                    self._span, end_on_exit=False, record_exception=False, set_status_on_exception=False,
                )
                manager.__enter__()
            except Exception:  # noqa: BLE001
                logger.debug("llm_call_span_activate_failed", exc_info=True)
                manager = None
        try:
            yield
        finally:
            if manager is not None:
                try:
                    manager.__exit__(None, None, None)
                except Exception:  # noqa: BLE001
                    logger.debug("llm_call_span_deactivate_failed", exc_info=True)

    def _end(self) -> None:
        if self._span is None or self._ended:
            return
        self._ended = True
        try:
            self._span.end()
        except Exception:  # noqa: BLE001
            logger.debug("llm_call_span_end_failed", exc_info=True)

    def succeed(self, result: Any) -> None:
        """End the span with the token counts the provider reported, if any."""
        if self._span is None or self._ended:
            return
        try:
            from app.services import llm_cost_reservation as cost

            tokens = cost.usage_tokens(result) if result is not None else None
            if tokens is not None:
                self._span.set_attribute("gen_ai.usage.input_tokens", int(tokens[0]))
                self._span.set_attribute("gen_ai.usage.output_tokens", int(tokens[1]))
        except Exception:  # noqa: BLE001
            logger.debug("llm_call_span_usage_failed", exc_info=True)
        self._end()

    def fail(self, exc: BaseException) -> None:
        """End the span as failed. Only the exception's class name is kept:
        a provider's message can quote the prompt."""
        if self._span is None or self._ended:
            return
        try:
            from opentelemetry.trace import Status, StatusCode

            self._span.set_attribute("error.type", type(exc).__name__[:128])
            self._span.set_status(Status(StatusCode.ERROR))
        except Exception:  # noqa: BLE001
            logger.debug("llm_call_span_failure_failed", exc_info=True)
        self._end()

    def stop_early(self) -> None:
        """End the span of a stream its reader stopped: not a provider fault."""
        if self._span is None or self._ended:
            return
        try:
            self._span.set_attribute("testlookup.llm.stream_stopped_early", True)
        except Exception:  # noqa: BLE001
            logger.debug("llm_call_span_stop_failed", exc_info=True)
        self._end()


__all__ = ["LLMCallSpan", "OPERATION", "TRACER_NAME"]
