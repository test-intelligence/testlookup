"""
Provider-agnostic LLM factory.
Switch between the local providers (Ollama, LM Studio, LocalAI, vLLM) and the
hosted ones (OpenAI, Gemini, Anthropic, OpenRouter) by changing the
LLM_PROVIDER environment variable — no agent code changes needed.
"""
import asyncio
import contextlib
import logging
import os
import re
import time
from typing import TYPE_CHECKING, Any, Optional

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable

from app.core.config import settings
from app.services.llm_call_span import LLMCallSpan

if TYPE_CHECKING:
    from app.services.agent_config_resolver import ResolvedEndpoint

logger = logging.getLogger(__name__)


def _internal_retries(runnable: Any, seen: set[int], depth: int = 0) -> int:
    """Retries made INSIDE one call by ``runnable`` or anything it wraps.

    QA-B45-R3-1: ``with_structured_output`` returns a RunnableSequence
    (RunnableBinding(bound=ChatOpenAI) | parser) with no ``max_retries`` of
    its own; reading only the top object (and its ``bound``) counted zero, so
    a structured call the SDK had retried was refunded. This walks ``bound``,
    ``first``/``middle``/``last``/``steps``, ``runnable``/``fallbacks``, and
    counts ``RunnableRetry.max_attempt_number`` (``.with_retry``) too; the
    largest count wins. ``max_retries=None`` on a model that has the field is
    the SDK's own default (2).
    """
    if runnable is None or depth > 12 or id(runnable) in seen:
        return 0
    seen.add(id(runnable))
    fields = getattr(runnable, "__dict__", None) or {}
    found = 0
    if "max_retries" in fields:
        value = fields["max_retries"]
        if value is None:
            found = 2
        elif isinstance(value, int) and not isinstance(value, bool):
            found = max(0, value)
    attempts = fields.get("max_attempt_number")
    if isinstance(attempts, int) and not isinstance(attempts, bool):
        found = max(found, attempts - 1)
    children: list[Any] = [fields.get(name) for name in ("bound", "first", "last", "runnable")]
    for name in ("middle", "steps", "fallbacks"):
        value = fields.get(name)
        if isinstance(value, (list, tuple)):
            children.extend(value)
    for child in children:
        found = max(found, _internal_retries(child, seen, depth + 1))
    return found



_TOOLS_REFUSED = re.compile(
    r"\btools?\b.*\b(support|not allowed|unsupported)|\bsupport\w*\b.*\btools?\b",
    re.IGNORECASE | re.DOTALL,
)


@contextlib.asynccontextmanager
async def _closing(stream: Any) -> Any:
    """``contextlib.aclosing`` for any async iterator: a provider stream is
    closed (its HTTP response released) however the caller leaves it."""
    try:
        yield stream
    finally:
        aclose = getattr(stream, "aclose", None)
        if aclose is not None:
            await aclose()


def tools_unsupported_error(exc: BaseException) -> bool:
    """A provider refusing the ``tools`` parameter: a model without tool use.

    OpenRouter answers 404 "No endpoints found that support tool use"; Ollama
    400 "... does not support tools". Not an outage -- the circuit breaker
    must not count it (404 is otherwise a model-unavailable signal), and the
    caller can retry without tools.
    """
    status = None
    for candidate in (exc, getattr(exc, "response", None)):
        code = getattr(candidate, "status_code", None)
        if isinstance(code, int):
            status = code
            break
    return status in (None, 400, 404, 422) and bool(_TOOLS_REFUSED.search(str(exc)))


class PipelineBudgetExceeded(RuntimeError):
    """Raised before provider invocation when a graph budget envelope is denied."""


class BudgetedLLM:
    """Small LangChain-compatible gate around a provider model.

    The lifecycle hook installs a ContextVar for the active graph stage. This
    wrapper checks it at the actual invocation boundary so every provider,
    including direct graph call sites, shares the same admission decision.
    """

    def __init__(
        self,
        inner: BaseChatModel,
        *,
        provider: str = "unknown",
        model: str = "unknown",
        base_url: str | None = None,
        connect_retries: int = 0,
        default_timeout_seconds: float | None = None,
    ):
        self._inner = inner
        self._provider = provider
        self._model = model
        self._base_url = base_url
        # Re-audit L2: AI_MAX_RETRIES for a provider client with no retry of
        # its own (ChatOllama). Connect-phase failures only -- no request
        # reached the server, so a retry cannot double-bill or double-run it,
        # and a read timeout is NOT retried (it would multiply the stage's
        # wall clock by the retry count). Clients with native retries get
        # AI_MAX_RETRIES through their own ``max_retries`` instead.
        self._connect_retries = max(0, int(connect_retries or 0))
        # AIC-02: the Settings > AI "Timeout (seconds)" in force when the model
        # was built (``get_llm`` stamps the frozen pipeline value, else the
        # live effective config). It bounds EVERY provider call made through
        # this wrapper, so a call site without its own ``wait_for`` is bounded
        # too. ``None`` = unbounded (a wrapper built by hand, e.g. in a test).
        self._default_timeout_seconds = _timeout_or_none(default_timeout_seconds)

    @property
    def default_timeout_seconds(self) -> float | None:
        """The per-call timeout this wrapper enforces, or ``None`` (unbounded)."""
        return self._default_timeout_seconds

    def _slot_kwargs(self, slot_timeout: Optional[float]) -> dict[str, float]:
        """``cluster_llm_slot`` keywords: the caller's slot wait, else this
        wrapper's call timeout, else nothing (the slot's own default)."""
        wait = slot_timeout if slot_timeout is not None else self._default_timeout_seconds
        return {"timeout": wait} if wait is not None else {}

    def _derive(self, inner: Any) -> "BudgetedLLM":
        """A wrapper around a derived client (``bind``, ``bind_tools``,
        ``with_structured_output``) that keeps EVERY gate setting of this one:
        a derived model that forgot one would be a call without that gate."""
        return BudgetedLLM(
            inner,
            provider=self._provider,
            model=self._model,
            base_url=self._base_url,
            connect_retries=self._connect_retries,
            default_timeout_seconds=self._default_timeout_seconds,
        )

    def _retryable(self, exc: BaseException) -> bool:
        """Only a failure that PROVES nothing was sent: the connect phase.

        ``ConnectionError`` also covers ``ConnectionResetError``,
        ``BrokenPipeError`` and ``ConnectionAbortedError``, which come AFTER
        bytes left: retrying them re-runs, and re-bills, the request
        (QA-B45-R2-1). An offline pin refusal (llm_egress.OffBoxTargetError)
        is policy, not a transient fault, so it is never retried either.
        """
        try:
            import httpx
        except ImportError:  # pragma: no cover
            return isinstance(exc, ConnectionRefusedError)
        return isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, ConnectionRefusedError))

    def _sdk_retries(self) -> int:
        """Attempts the provider SDK retries INSIDE one call (its ``max_retries``).

        ``None`` on a client that has the field means the SDK's own default
        (2 for OpenAI/Anthropic), so it counts as retrying. A client without
        the field (ChatOllama) does not retry; BudgetedLLM does, connect-phase
        only.
        """
        return _internal_retries(self._inner, set())

    @staticmethod
    def _note_metered_at_settle(charged_usd: float, tokens: Optional[tuple[int, int]]) -> None:
        """Tell the active stage that settle already wrote this call to the
        Postgres meter (R-B45-R3-2/3). A failed call, or one with no reported
        usage, is metered at settle; the investigator agents then priced an
        estimate of the same call and ``mark_stage_done`` metered it again --
        two meter rows, and two ``llm_calls``, for one call."""
        from app.services.pipeline_budget_service import get_pipeline_budget_context

        context = get_pipeline_budget_context()
        if context is None:
            return
        context["settle_metered_usd"] = float(context.get("settle_metered_usd") or 0.0) + float(charged_usd)
        context["settle_metered_calls"] = int(context.get("settle_metered_calls") or 0) + 1
        context["settle_metered_input_tokens"] = (
            int(context.get("settle_metered_input_tokens") or 0) + (tokens[0] if tokens else 0)
        )
        context["settle_metered_output_tokens"] = (
            int(context.get("settle_metered_output_tokens") or 0) + (tokens[1] if tokens else 0)
        )

    @staticmethod
    def _retry_delay(attempt: int) -> float:
        return min(0.5 * (2 ** attempt), 8.0)

    async def _call_async(self, args, kwargs):
        import asyncio

        attempt = 0
        while True:
            try:
                return await self._inner.ainvoke(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 -- re-raised unless retryable
                if attempt >= self._connect_retries or not self._retryable(exc):
                    raise
                await asyncio.sleep(self._retry_delay(attempt))
                attempt += 1

    def _call_sync(self, args, kwargs):
        attempt = 0
        while True:
            try:
                return self._inner.invoke(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001 -- re-raised unless retryable
                if attempt >= self._connect_retries or not self._retryable(exc):
                    raise
                time.sleep(self._retry_delay(attempt))
                attempt += 1

    def _check(self) -> None:
        from app.services.pipeline_budget_service import get_pipeline_budget_context

        context = get_pipeline_budget_context()
        if context and context.get("blocked"):
            raise PipelineBudgetExceeded(
                str(context.get("stop_reason") or "pipeline_budget_exhausted")
            )

    def _prepare_invocation(self, args, kwargs):
        from app.services.llm_policy_service import (
            record_invocation_audit,
            sanitize_invocation,
        )

        stats = {"redacted_strings": 0}
        clean_args = tuple(sanitize_invocation(item, stats=stats) for item in args)
        clean_kwargs = {
            key: sanitize_invocation(value, stats=stats)
            for key, value in kwargs.items()
        }
        record_invocation_audit(provider=self._provider, model=self._model, stats=stats)
        return clean_args, clean_kwargs

    @staticmethod
    def _record_usage(result) -> bool:
        """Add the call to the active stage's budget context. Returns whether
        there was one: a stage meters (and bills) the calls it observed."""
        from app.services.pipeline_budget_service import get_pipeline_budget_context

        context = get_pipeline_budget_context()
        if context is None:
            return False
        context["observed_llm_calls"] = int(context.get("observed_llm_calls") or 0) + 1
        usage = getattr(result, "usage_metadata", None) or {}
        if not isinstance(usage, dict):
            usage = {}
        response_usage = getattr(result, "response_metadata", None) or {}
        if isinstance(response_usage, dict):
            response_usage = response_usage.get("token_usage") or response_usage.get("usage") or {}
        if not isinstance(response_usage, dict):
            response_usage = {}
        input_tokens = usage.get("input_tokens", response_usage.get("prompt_tokens", 0))
        output_tokens = usage.get("output_tokens", response_usage.get("completion_tokens", 0))
        if isinstance(input_tokens, int) and input_tokens >= 0:
            context["observed_input_tokens"] = int(context.get("observed_input_tokens") or 0) + input_tokens
        if isinstance(output_tokens, int) and output_tokens >= 0:
            context["observed_output_tokens"] = int(context.get("observed_output_tokens") or 0) + output_tokens
        return True

    def _observe(self, status: str, elapsed: float) -> None:
        """Record one provider call. Never raises -- telemetry is not the call.

        ``llm_requests_total`` and ``llm_request_duration_seconds`` were both
        declared and never emitted; the latency histogram backs two panels on
        the Grafana overview dashboard (p50 and p95 by provider), which have
        therefore been empty since they were written. This wrapper is the one
        place every provider and every graph call site passes through, and it
        already knows the provider, so it is where the emission belongs.
        """
        try:
            from app.core.metrics import (
                llm_request_duration_seconds,
                llm_requests_total,
            )

            llm_requests_total.labels(provider=self._provider, status=status).inc()
            # Latency is observed for failures too: a provider that times out
            # at 120s is exactly the signal these panels exist to show, and
            # dropping it would make an outage look like reduced traffic.
            llm_request_duration_seconds.labels(provider=self._provider).observe(elapsed)
        except Exception:  # noqa: BLE001 -- metrics must never break inference
            pass

    @staticmethod
    def _status_for(exc: BaseException) -> str:
        # The declared vocabulary is success|failure|timeout. asyncio.TimeoutError
        # is an alias of the builtin from 3.11, so one check covers both.
        return "timeout" if isinstance(exc, TimeoutError) else "failure"

    async def ainvoke(self, *args, **kwargs):
        # _check() raises PipelineBudgetExceeded BEFORE any provider call, so
        # it is deliberately outside the timed region: no request was made, and
        # counting it as a failed LLM call would blame the provider for a
        # budget decision taken here.
        self._check()
        from app.services.llm_circuit_breaker import (
            LLMCircuitBreaker,
            require_available,
        )

        # E5.4: reject an OPEN provider endpoint before sanitisation, cost
        # reservation, or a cluster slot. The caller's established exception
        # path then produces its deterministic fallback immediately.
        await require_available(self._provider, self._base_url)
        args, kwargs = self._prepare_invocation(args, kwargs)
        from app.services import llm_cost_reservation as cost
        from app.services.llm_cluster_semaphore import cluster_llm_slot

        # Re-audit M13: reserve this call's worst case against the project's
        # monthly cap atomically, BEFORE the provider is called. Raises
        # CostCapExceeded (no request made) when the cap cannot absorb it.
        input_tokens = cost.estimate_input_tokens(args, self._estimate_kwargs(kwargs))
        reservation = await cost.reserve(
            self._provider,
            self._model,
            input_tokens=input_tokens,
            max_output_tokens=cost.output_ceiling(self._inner, settings.LLM_MAX_TOKENS),
        )
        # Nothing is charged unless the provider may have been reached: a
        # failure while waiting for the slot (or a cancellation there) never
        # sent anything.
        actual_usd = 0.0
        record_meter = False
        tokens: Optional[tuple[int, int]] = None
        try:
            # Re-audit M12: one cluster-wide slot per in-flight call. The wait
            # for a slot is bounded by the same timeout as the call (when this
            # wrapper has none, the slot's own default applies).
            async with cluster_llm_slot(self._provider, **self._slot_kwargs(None)):
                started = time.perf_counter()
                call_span = LLMCallSpan(self._provider, self._model)
                try:
                    # AIC-02: the call itself, after admission, is bounded by
                    # the configured timeout. Expiry raises TimeoutError, which
                    # is observed as status="timeout", counted by the circuit
                    # breaker and kept at its reserved worst case (the request
                    # was sent), like any read timeout.
                    async with asyncio.timeout(self._default_timeout_seconds):
                        with call_span.active():
                            result = await self._call_async(args, kwargs)
                except BaseException as exc:
                    call_span.fail(exc)
                    self._observe(self._status_for(exc), time.perf_counter() - started)
                    if not tools_unsupported_error(exc):
                        await LLMCircuitBreaker.record_failure(
                            self._provider, self._base_url, exc
                        )
                    # QA-B45-A1: a failure after the request was sent (read
                    # timeout, cancellation, 5xx) may still be billed. Keep
                    # the worst case, and meter it: no stage records a
                    # failed call. QA-B45-R2-1: a client that retries inside
                    # the call shows only its LAST attempt's error; attempt
                    # 1 may have been sent (and billed) before attempt 2
                    # failed to connect. Such a failure never proves nothing
                    # was sent.
                    if reservation is not None and (
                        self._sdk_retries() > 0 or not cost.failure_proves_no_request(exc)
                    ):
                        actual_usd = reservation.estimated_usd
                        record_meter = True
                    raise
                call_span.succeed(result)
                self._observe("success", time.perf_counter() - started)
                await LLMCircuitBreaker.record_success(self._provider, self._base_url)
                metered_by_stage = self._record_usage(result)
                if reservation is not None:
                    # Settled at the usage the provider reported for the
                    # attempt that succeeded. Residual (QA-B45-R2-1): an
                    # earlier attempt the SDK retried after a read timeout
                    # may also have been billed, and is not seen here; the
                    # SDKs do not report their retries. Charging the worst
                    # case on every success instead would refuse calls long
                    # before the real spend reached the cap.
                    tokens = cost.usage_tokens(result)
                    actual_usd = (
                        cost.price(self._provider, self._model, *tokens)
                        if tokens is not None
                        # Unreported usage: keep the worst case rather than guess low.
                        else reservation.estimated_usd
                    )
                    # A stage prices the TOKENS it observed. A call whose
                    # usage was not reported added none, so the stage cannot
                    # price it: meter its reserved worst case here, or it
                    # reaches only the Redis counter (b45 r2 item 7).
                    record_meter = not metered_by_stage or tokens is None
                return result
        finally:
            await cost.settle(
                reservation, actual_usd, record_meter=record_meter,
                input_tokens=tokens[0] if tokens else 0,
                output_tokens=tokens[1] if tokens else 0,
            )
            if reservation is not None and record_meter and actual_usd > 0:
                self._note_metered_at_settle(actual_usd, tokens)

    # Providers whose client takes ``stream_usage`` (OpenAI's ``stream_options``).
    # Other OpenAI-wire servers (LM Studio, LocalAI, vLLM) may reject the
    # option with a 400 on older versions, so they are not asked.
    _STREAM_USAGE_PROVIDERS = frozenset({"openai", "openrouter"})

    def _stream_kwargs(self, kwargs: dict) -> dict:
        """Ask the provider to report usage on its last chunk.

        A stream reports no token usage unless asked, and an unreported call is
        settled at its reserved worst case -- every chat turn would be billed
        against the cap at the output ceiling.
        """
        if "stream_usage" in kwargs or self._provider not in self._STREAM_USAGE_PROVIDERS:
            return kwargs
        return {**kwargs, "stream_usage": True}

    def _estimate_kwargs(self, kwargs: dict) -> dict:
        """The call's kwargs plus what is bound into the client (``bind_tools``
        schemas are sent with every request and count as prompt tokens)."""
        bound = getattr(self._inner, "kwargs", None)
        return {**bound, **kwargs} if isinstance(bound, dict) else kwargs

    async def astream(
        self,
        *args,
        idle_timeout: Optional[float] = None,
        slot_timeout: Optional[float] = None,
        **kwargs,
    ):
        """Stream one provider call through the same gates as :meth:`ainvoke`.

        Admission (budget context, circuit breaker, sanitisation, the cost
        reservation, a cluster slot held for the whole stream) happens before
        the first chunk; settlement happens once, on the aggregate of every
        chunk.

        ``idle_timeout`` bounds the wait for the first chunk and for every gap
        after it, measured from admission (``slot_timeout`` bounds the wait for
        a cluster slot); either defaults to this wrapper's configured timeout
        when the caller gives none. A stall raises ``TimeoutError`` through the failure
        path: observed as a timeout and counted by the circuit breaker, so a
        provider that hangs every call gets its circuit opened instead of
        being waited on by each chat turn.

        A consumer that stops early (``aclose`` / cancellation) has still sent
        the request, so it keeps the reserved worst case like a failed call --
        but that is the caller's decision, not a provider fault, so it is never
        counted against the breaker. Nor is a provider's refusal of the
        ``tools`` parameter (a model without tool use): it is not an outage.

        Connect-phase failures are retried only while no chunk has been
        yielded: once text reached the caller a retry would repeat it.
        """
        self._check()
        from app.services.llm_circuit_breaker import (
            LLMCircuitBreaker,
            require_available,
        )

        # AIC-02: a caller that gives no idle bound gets the configured timeout
        # (a provider that stops sending is bounded like a non-streamed call),
        # and the slot wait defaults to it too.
        if idle_timeout is None:
            idle_timeout = self._default_timeout_seconds
        if slot_timeout is None:
            slot_timeout = self._default_timeout_seconds
        await require_available(self._provider, self._base_url)
        args, kwargs = self._prepare_invocation(args, kwargs)
        kwargs = self._stream_kwargs(kwargs)
        from app.services import llm_cost_reservation as cost
        from app.services.llm_cluster_semaphore import cluster_llm_slot

        input_tokens = cost.estimate_input_tokens(args, self._estimate_kwargs(kwargs))
        reservation = await cost.reserve(
            self._provider,
            self._model,
            input_tokens=input_tokens,
            max_output_tokens=cost.output_ceiling(self._inner, settings.LLM_MAX_TOKENS),
        )
        actual_usd = 0.0
        record_meter = False
        tokens: Optional[tuple[int, int]] = None
        try:
            async with cluster_llm_slot(self._provider, timeout=slot_timeout):
                started = time.perf_counter()
                # Not made current: a context token must not cross a ``yield``.
                call_span = LLMCallSpan(self._provider, self._model)
                aggregate = None
                yielded = False
                attempt = 0
                try:
                    while True:
                        try:
                            async with _closing(self._inner.astream(*args, **kwargs)) as stream:
                                iterator = stream.__aiter__()
                                while True:
                                    # The timeout wraps only the pull, in this
                                    # task: never a ``yield`` (the consumer's
                                    # time is not the provider's) and never a
                                    # second task (the client's ContextVars and
                                    # HTTP stream stay in the task that opened
                                    # them).
                                    try:
                                        async with asyncio.timeout(idle_timeout):
                                            chunk = await iterator.__anext__()
                                    except StopAsyncIteration:
                                        break
                                    aggregate = chunk if aggregate is None else aggregate + chunk
                                    yielded = True
                                    yield chunk
                            break
                        except Exception as exc:  # noqa: BLE001 -- re-raised unless retryable
                            if (
                                yielded
                                or attempt >= self._connect_retries
                                or not self._retryable(exc)
                            ):
                                raise
                            await asyncio.sleep(self._retry_delay(attempt))
                            attempt += 1
                except (GeneratorExit, asyncio.CancelledError):
                    # The caller stopped reading. The request was sent, so the
                    # worst case stays reserved and is metered; the provider
                    # did nothing wrong.
                    call_span.stop_early()
                    if reservation is not None:
                        actual_usd = reservation.estimated_usd
                        record_meter = True
                    raise
                except BaseException as exc:
                    call_span.fail(exc)
                    self._observe(self._status_for(exc), time.perf_counter() - started)
                    if not tools_unsupported_error(exc):
                        await LLMCircuitBreaker.record_failure(
                            self._provider, self._base_url, exc
                        )
                    if reservation is not None and (
                        self._sdk_retries() > 0 or not cost.failure_proves_no_request(exc)
                    ):
                        actual_usd = reservation.estimated_usd
                        record_meter = True
                    raise
                call_span.succeed(aggregate)
                self._observe("success", time.perf_counter() - started)
                await LLMCircuitBreaker.record_success(self._provider, self._base_url)
                metered_by_stage = self._record_usage(aggregate) if aggregate is not None else False
                if reservation is not None:
                    tokens = cost.usage_tokens(aggregate) if aggregate is not None else None
                    actual_usd = (
                        cost.price(self._provider, self._model, *tokens)
                        if tokens is not None
                        else reservation.estimated_usd
                    )
                    record_meter = not metered_by_stage or tokens is None
        finally:
            await cost.settle(
                reservation, actual_usd, record_meter=record_meter,
                input_tokens=tokens[0] if tokens else 0,
                output_tokens=tokens[1] if tokens else 0,
            )
            if reservation is not None and record_meter and actual_usd > 0:
                self._note_metered_at_settle(actual_usd, tokens)

    def invoke(self, *args, **kwargs):
        self._check()
        from app.services.llm_circuit_breaker import (
            CircuitBreakerOpen,
            LLMCircuitBreaker,
            scope_for,
        )

        if LLMCircuitBreaker.is_known_open(self._provider, self._base_url):
            raise CircuitBreakerOpen(
                scope_for(self._provider, self._base_url),
                LLMCircuitBreaker.cached_retry_after_seconds(
                    self._provider, self._base_url
                ),
            )
        args, kwargs = self._prepare_invocation(args, kwargs)
        from app.services import llm_cost_reservation as cost

        # The reservation store is async. A synchronous call charged to a
        # capped-eligible project cannot reserve, so it is refused rather than
        # let through unchecked (re-audit M13). No app code path uses it today.
        if cost.current_cost_scope() and cost.price(
            self._provider,
            self._model,
            cost.estimate_input_tokens(args, kwargs),
            cost.output_ceiling(self._inner, settings.LLM_MAX_TOKENS),
        ) > 0:
            raise cost.CostCapExceeded(
                "synchronous invoke cannot reserve against the LLM cost cap; use ainvoke"
            )
        started = time.perf_counter()
        call_span = LLMCallSpan(self._provider, self._model)
        try:
            with call_span.active():
                result = self._call_sync(args, kwargs)
        except BaseException as exc:
            call_span.fail(exc)
            self._observe(self._status_for(exc), time.perf_counter() - started)
            raise
        call_span.succeed(result)
        self._observe("success", time.perf_counter() - started)
        self._record_usage(result)
        return result

    def bind(self, *args, **kwargs):
        return self._derive(self._inner.bind(*args, **kwargs))

    def as_runnable(self) -> "BudgetedRunnable":
        """This wrapper as a LangChain ``Runnable``, for code that composes the
        model into a chain (``create_react_agent``, ``prompt | llm``)."""
        return BudgetedRunnable(self)

    def as_chat_model(self) -> "BudgetedChatModel":
        """This wrapper as a LangChain ``BaseChatModel``, for a library that
        drives the model through ``agenerate_prompt`` (Ragas)."""
        return BudgetedChatModel(budgeted=self)

    def bind_tools(self, *args, **kwargs):
        """Tool binding that stays inside the gates.

        Without this, ``__getattr__`` handed back the inner model's binding --
        a provider call with no budget check, cost reservation, circuit breaker
        or cluster slot.
        """
        return self._derive(self._inner.bind_tools(*args, **kwargs))

    @property
    def provider_name(self) -> str:
        return self._provider

    @property
    def model_label(self) -> str:
        return self._model

    def with_structured_output(self, *args, **kwargs):
        return self._derive(self._inner.with_structured_output(*args, **kwargs))

    def __getattr__(self, name):
        return getattr(self._inner, name)


class BudgetedRunnable(Runnable[Any, Any]):
    """A ``BudgetedLLM`` that LangChain accepts as a ``Runnable``.

    ``BudgetedLLM`` is a plain wrapper, so ``create_react_agent(llm=...)``
    rejected it ("Expected a Runnable, callable or dict"): the pipeline's
    ReAct triage slow path raised that on every call that reached it and fell
    back to rules (homelab ``ai_analysis`` routing, 2026-09-11; reproduced in
    the backend pod 2026-10-09). Handing the agent the inner model instead
    would have bypassed every gate.

    Every call goes through the wrapper's ``invoke`` / ``ainvoke``, so the
    budget check, sanitisation, cost reservation, cluster slot and circuit
    breaker all still apply. ``bind(stop=...)`` (the ReAct agent binds its
    stop sequence) is the base ``Runnable`` binding: the bound keyword
    arguments arrive here and are passed on to the provider call.
    """

    def __init__(self, llm: BudgetedLLM) -> None:
        self._llm = llm

    def invoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        return self._llm.invoke(input, **kwargs)

    async def ainvoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        return await self._llm.ainvoke(input, **kwargs)


class BudgetedChatModel(BaseChatModel):
    """A ``BudgetedLLM`` that LangChain accepts as a ``BaseChatModel``.

    Ragas's ``LangchainLLMWrapper`` calls ``agenerate_prompt`` on the model it
    is given. Handed a ``BudgetedLLM``, that name resolves through
    ``__getattr__`` to the inner provider model: a call with no budget check,
    cost reservation, circuit breaker or cluster slot. Here every generation
    is one ``BudgetedLLM.ainvoke`` (``invoke`` when called synchronously), so
    all of them apply.

    No ``temperature`` or ``n`` field, on purpose: Ragas sets them on the model
    when it finds them. The judge keeps the Admin → AI → AI configuration temperature, and
    ``n`` completions arrive as ``n`` separate gated calls.
    """

    budgeted: Any

    @property
    def _llm_type(self) -> str:
        return f"budgeted-{self.budgeted.provider_name}"

    @staticmethod
    def _call_kwargs(stop: Optional[list[str]], kwargs: dict) -> dict:
        return {**kwargs, "stop": stop} if stop is not None else dict(kwargs)

    @staticmethod
    def _result(message: Any) -> ChatResult:
        if not isinstance(message, BaseMessage):
            message = AIMessage(content=str(getattr(message, "content", message)))
        return ChatResult(generations=[ChatGeneration(message=message)])

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: Optional[list[str]] = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self._result(self.budgeted.invoke(messages, **self._call_kwargs(stop, kwargs)))

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: Optional[list[str]] = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self._result(
            await self.budgeted.ainvoke(messages, **self._call_kwargs(stop, kwargs))
        )


def _budgeted(
    model: BaseChatModel,
    *,
    provider: str,
    model_name: str,
    base_url: str | None = None,
    connect_retries: int = 0,
    default_timeout_seconds: float | None = None,
) -> BudgetedLLM:
    return BudgetedLLM(
        model,
        provider=provider,
        model=model_name,
        base_url=base_url,
        connect_retries=connect_retries,
        default_timeout_seconds=default_timeout_seconds,
    )


def _timeout_or_none(raw: Any) -> float | None:
    """A usable timeout in seconds (> 0, finite, not a bool), else ``None``."""
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if value != value or value <= 0 or value == float("inf"):
        return None
    return value


def _stamped_timeout(effective: dict) -> int:
    """The timeout ``get_llm`` stamps on a model: the frozen pipeline value when
    the call runs inside a pipeline, else the effective config's (DB over env)."""
    from app.services.pipeline_ai_scope import current_ai_scope, effective_llm_timeout

    if current_ai_scope() is None:
        live = _timeout_or_none(effective.get("timeout_seconds"))
        if live is not None:
            return max(1, int(live))
    # In a pipeline: the frozen value. With no usable effective value: the
    # env default (pipeline_ai_scope owns that read).
    return effective_llm_timeout(None)


def llm_call_timeout(llm: Any, *, cap: Optional[int] = None) -> int:
    """The timeout a caller that already holds a model should wait on it.

    A ``BudgetedLLM`` from ``get_llm`` carries the Admin → AI → AI configuration timeout it was
    built with (frozen pipeline value, else the effective config): that value,
    tightened by ``cap``, with no second config read. Any other model (a test
    double) gets the pipeline scope's value or the env default. No I/O.
    """
    from app.services.pipeline_ai_scope import effective_llm_timeout

    stamped = llm.default_timeout_seconds if isinstance(llm, BudgetedLLM) else None
    if stamped is None:
        return effective_llm_timeout(None, cap=cap)
    seconds = max(1, int(stamped))
    return max(1, min(seconds, int(cap))) if cap is not None else seconds


async def live_llm_timeout_seconds(*, cap: Optional[int] = None) -> int:
    """The LLM call timeout for a caller with no pipeline state in hand.

    Inside a pipeline: the value frozen at its start (``pipeline_ai_scope``).
    Outside one (RAG generation): the live Admin → AI → AI configuration value
    (``get_effective_ai_config``, 60 s cache). Tightened by ``cap``. Never
    raises; an unreadable config falls back to the env default. A caller that
    already holds a model from ``get_llm`` uses :func:`llm_call_timeout`
    instead (no second read).
    """
    from app.services.pipeline_ai_scope import current_ai_scope, effective_llm_timeout

    if current_ai_scope() is not None:
        return effective_llm_timeout(None, cap=cap)
    value: Optional[float] = None
    try:
        from app.services.ai_config_resolver import get_effective_ai_config  # noqa: PLC0415

        value = _timeout_or_none((await get_effective_ai_config()).get("timeout_seconds"))
    except Exception:  # noqa: BLE001 -- the env default below
        value = None
    if value is None:
        return effective_llm_timeout(None, cap=cap)
    seconds = max(1, int(value))
    return max(1, min(seconds, int(cap))) if cap is not None else seconds


def _pinned_http_clients(offline: bool) -> dict:
    """``http_client``/``http_async_client`` for an OpenAI-wire LOCAL provider.

    Under AI_OFFLINE_MODE the connection is pinned to the on-box addresses
    validated at connect time (re-audit N8); online, the SDK's own clients.
    """
    if not offline:
        return {}
    from app.services.llm_egress import local_only_async_client, local_only_sync_client

    return {
        "http_client": local_only_sync_client(),
        "http_async_client": local_only_async_client(),
    }


def _default_llm_base_url(provider: str) -> str | None:
    return {
        "ollama": settings.OLLAMA_BASE_URL,
        "lmstudio": settings.LMSTUDIO_BASE_URL,
        "localai": settings.LOCALAI_BASE_URL,
        "vllm": settings.VLLM_BASE_URL,
    }.get(provider)


async def get_llm(
    provider: Optional[str] = None,
    model: Optional[str] = None,
    temperature: Optional[float] = None,
    track: Optional[str] = None,
    endpoint: Optional["ResolvedEndpoint"] = None,
) -> BaseChatModel:
    """
    Return a LangChain chat model for the configured provider.

    Args:
        provider:    Override LLM_PROVIDER env var
        model:       Override LLM_MODEL env var (takes precedence over registry)
        temperature: Override LLM_TEMPERATURE env var
        track:       If set ("reasoning"), check ModelRegistry for a promoted fine-tuned
                     model before falling back to LLM_MODEL. Used by run_triage_agent.
        endpoint:    A policy-resolved project tier endpoint. Provider, model,
                     temperature, max tokens, and base URL are consumed as one
                     unit; credentials still come only from global config.

    Returns:
        A LangChain BaseChatModel compatible with ReAct agents
    """
    # LP-1: Use runtime config resolver instead of static env-only settings
    _effective: dict = {}
    if provider is None or endpoint is not None:
        from app.services.ai_config_resolver import get_effective_ai_config  # noqa: PLC0415
        try:
            _effective = await get_effective_ai_config()
        except Exception:
            pass  # Fall through to env defaults
    # AIC-02: every model this builds is bounded by the Settings > AI timeout:
    # the value frozen into the pipeline when called inside one, else the
    # effective config's. An explicit ``provider`` (no app caller passes one:
    # it is the tests' and tools' resolver-free path) keeps skipping the config
    # read and gets the pipeline value or the env default.
    _timeout = _stamped_timeout(_effective)

    endpoint_provider = endpoint.provider if endpoint is not None else None
    endpoint_model = endpoint.model if endpoint is not None else None
    endpoint_temperature = endpoint.temperature if endpoint is not None else None
    _provider = (endpoint_provider or provider or _effective.get("provider") or settings.LLM_PROVIDER).lower()
    _temperature = (
        endpoint_temperature
        if endpoint_temperature is not None
        else temperature if temperature is not None
        else _effective.get("temperature", settings.LLM_TEMPERATURE)
    )
    _max_tokens = endpoint.max_tokens if endpoint is not None else _effective.get("max_tokens", settings.LLM_MAX_TOKENS)
    _base_url = (
        endpoint.base_url or _default_llm_base_url(_provider)
        if endpoint is not None
        else _effective.get("base_url") or _default_llm_base_url(_provider)
    )
    _offline = _effective.get("offline_mode", settings.AI_OFFLINE_MODE)
    from app.services.llm_policy_service import enforce_provider_policy_async

    # Async: the residency lookup must not block the event loop (re-audit N11).
    await enforce_provider_policy_async(_provider, offline=bool(_offline), base_url=_base_url)
    _retries = max(0, int(settings.AI_MAX_RETRIES or 0))

    # Resolve model name: explicit override > fine-tuned registry > effective config > env default
    if endpoint_model:
        _model = endpoint_model
    elif model:
        _model = model
    elif track:
        _model = await _async_get_active_model(track) or _effective.get("model", settings.LLM_MODEL)
    else:
        _model = _effective.get("model", settings.LLM_MODEL)

    if track:
        logger.info("Initialising LLM: provider=%s model=%s track=%s", _provider, _model, track)
    else:
        logger.info("Initialising LLM: provider=%s model=%s", _provider, _model)

    if _provider == "ollama":
        from langchain_ollama import ChatOllama
        chat = ChatOllama(
            model=_model,
            base_url=_base_url or settings.OLLAMA_BASE_URL,
            temperature=_temperature,
            # num_predict caps OUTPUT; num_ctx is the CONTEXT window. Leaving
            # num_ctx unset let Ollama apply its own default and truncate long
            # prompts server-side with no error -- silent evidence loss (F-5).
            num_predict=_max_tokens,
            num_ctx=settings.OLLAMA_NUM_CTX,
        )
        if _offline:
            from app.services.llm_egress import pin_ollama_clients
            pin_ollama_clients(chat)
        # ChatOllama has no retry of its own; BudgetedLLM applies AI_MAX_RETRIES
        # to connect-phase failures (re-audit L2).
        return _budgeted(
            chat,
            provider=_provider,
            model_name=_model,
            base_url=_base_url or settings.OLLAMA_BASE_URL,
            connect_retries=_retries,
            default_timeout_seconds=_timeout,
        )

    elif _provider == "lmstudio":
        from langchain_openai import ChatOpenAI
        return _budgeted(ChatOpenAI(  # type: ignore
            model=_model,
            base_url=_base_url or settings.LMSTUDIO_BASE_URL,
            api_key="lm-studio",  # type: ignore
            temperature=_temperature,
            max_tokens=_max_tokens,
            max_retries=_retries,
            **_pinned_http_clients(bool(_offline)),
        ), provider=_provider, model_name=_model, base_url=_base_url or settings.LMSTUDIO_BASE_URL, default_timeout_seconds=_timeout)

    elif _provider == "localai":
        from langchain_openai import ChatOpenAI
        return _budgeted(ChatOpenAI(  # type: ignore
            model=_model,
            base_url=_base_url or settings.LOCALAI_BASE_URL,
            api_key="localai",  # type: ignore
            temperature=_temperature,
            max_tokens=_max_tokens,
            max_retries=_retries,
            **_pinned_http_clients(bool(_offline)),
        ), provider=_provider, model_name=_model, base_url=_base_url or settings.LOCALAI_BASE_URL, default_timeout_seconds=_timeout)

    elif _provider == "vllm":
        from langchain_openai import ChatOpenAI
        return _budgeted(ChatOpenAI(  # type: ignore
            model=_model,
            base_url=_base_url or settings.VLLM_BASE_URL,
            api_key="vllm",  # type: ignore
            temperature=_temperature,
            max_tokens=_max_tokens,
            max_retries=_retries,
            **_pinned_http_clients(bool(_offline)),
        ), provider=_provider, model_name=_model, base_url=_base_url or settings.VLLM_BASE_URL, default_timeout_seconds=_timeout)

    elif _provider == "openai":
        if _offline:
            raise ValueError("AI_OFFLINE_MODE=true but LLM_PROVIDER=openai — refusing to call external API")
        _api_key = _effective.get("openai_api_key") or settings.OPENAI_API_KEY
        from langchain_openai import ChatOpenAI
        # Omitted (not None) when unset, so langchain's OPENAI_API_BASE
        # fallback still applies; typed so mypy does not match a narrowed
        # dict value against every keyword parameter.
        _openai_base: dict[str, Any] = {"base_url": _base_url} if _base_url else {}
        _openai_breaker_url = (
            _base_url
            or os.getenv("OPENAI_API_BASE")
            or os.getenv("OPENAI_BASE_URL")
        )
        return _budgeted(ChatOpenAI(  # type: ignore
            model=_model,
            api_key=_api_key,  # type: ignore
            **_openai_base,
            temperature=_temperature,
            max_tokens=_max_tokens,
            max_retries=_retries,
        ), provider=_provider, model_name=_model, base_url=_openai_breaker_url, default_timeout_seconds=_timeout)

    elif _provider == "gemini":
        if _offline:
            raise ValueError("AI_OFFLINE_MODE=true but LLM_PROVIDER=gemini — refusing to call external API")
        _api_key = _effective.get("google_api_key") or settings.GOOGLE_API_KEY
        from langchain_google_genai import ChatGoogleGenerativeAI
        return _budgeted(ChatGoogleGenerativeAI(  # type: ignore
            model=_model,
            google_api_key=_api_key,
            temperature=_temperature,
            max_output_tokens=_max_tokens,
            max_retries=_retries,
        ), provider=_provider, model_name=_model, base_url=_base_url, default_timeout_seconds=_timeout)

    elif _provider == "anthropic":
        if _offline:
            raise ValueError("AI_OFFLINE_MODE=true but LLM_PROVIDER=anthropic — refusing to call external API")
        _api_key = _effective.get("anthropic_api_key") or getattr(settings, "ANTHROPIC_API_KEY", None)
        if not _api_key:
            raise ValueError("Anthropic API key not configured. Set it in Admin → AI → AI configuration.")
        from langchain_anthropic import ChatAnthropic
        return _budgeted(ChatAnthropic(  # type: ignore
            model=_model,
            api_key=_api_key,
            temperature=_temperature,
            max_tokens=_max_tokens,
            max_retries=_retries,
        ), provider=_provider, model_name=_model, base_url=_base_url, default_timeout_seconds=_timeout)

    elif _provider == "openrouter":
        if _offline:
            raise ValueError("AI_OFFLINE_MODE=true but LLM_PROVIDER=openrouter — refusing to call external API")
        _api_key = _effective.get("openrouter_api_key") or settings.OPENROUTER_API_KEY
        if not _api_key:
            raise ValueError(
                "OpenRouter API key not configured. Set OPENROUTER_API_KEY "
                "(or configure it in Admin → AI → AI configuration)."
            )
        # OpenRouter is OpenAI-wire-compatible, so ChatOpenAI drives it with a
        # different base URL. The two extra headers are how OpenRouter
        # attributes spend on its dashboard.
        from langchain_openai import ChatOpenAI
        return _budgeted(ChatOpenAI(  # type: ignore
            model=_model,
            api_key=_api_key,  # type: ignore
            base_url=_base_url or settings.OPENROUTER_BASE_URL,
            temperature=_temperature,
            max_tokens=_max_tokens,
            max_retries=_retries,
            default_headers={
                "HTTP-Referer": settings.OPENROUTER_SITE_URL,
                "X-Title": settings.OPENROUTER_APP_NAME,
            },
        ), provider=_provider, model_name=_model, base_url=_base_url or settings.OPENROUTER_BASE_URL, default_timeout_seconds=_timeout)

    else:
        raise ValueError(f"Unknown LLM provider: '{_provider}'. "
                         f"Supported: ollama, lmstudio, localai, vllm, openai, "
                         f"gemini, anthropic, openrouter")


def get_embedding_model():
    """Return a LangChain embedding model for semantic search."""
    provider = settings.EMBEDDING_PROVIDER.lower()
    model = settings.EMBEDDING_MODEL
    from app.services.llm_policy_service import enforce_provider_policy

    enforce_provider_policy(
        provider,
        offline=bool(settings.AI_OFFLINE_MODE),
        base_url=settings.OLLAMA_BASE_URL if provider == "ollama" else None,
    )

    logger.info(f"Initialising embedding model: provider={provider}, model={model}")

    if provider == "ollama":
        from langchain_ollama import OllamaEmbeddings
        embeddings = OllamaEmbeddings(
            model=model,
            base_url=settings.OLLAMA_BASE_URL,
        )
        if settings.AI_OFFLINE_MODE:
            # Same connect-time pin as the chat models (re-audit N8).
            from app.services.llm_egress import pin_ollama_clients
            pin_ollama_clients(embeddings)
        return embeddings
    elif provider == "openai":
        if settings.AI_OFFLINE_MODE:
            raise ValueError("AI_OFFLINE_MODE=true — cannot use OpenAI embeddings")
        from langchain_openai import OpenAIEmbeddings
        return OpenAIEmbeddings(model=model, api_key=settings.OPENAI_API_KEY)
    else:
        # Fallback: use Ollama with default embedding model
        from langchain_ollama import OllamaEmbeddings
        embeddings = OllamaEmbeddings(model="nomic-embed-text", base_url=settings.OLLAMA_BASE_URL)
        if settings.AI_OFFLINE_MODE:
            from app.services.llm_egress import pin_ollama_clients
            pin_ollama_clients(embeddings)
        return embeddings


async def _async_get_active_model(track: str) -> Optional[str]:
    """Check ModelRegistry for a promoted fine-tuned model.

    Returns None (best-effort) if the registry is unreachable.
    """
    try:
        from app.services.model_registry import ModelRegistry
        return await ModelRegistry.get_active_model(track)
    except Exception:
        return None
