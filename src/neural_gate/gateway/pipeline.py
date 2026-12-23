"""The ordered steps of one chat request.

Rate limit, registered prompt, redaction, blocked topics, routing plan, budget, cache, provider call, then
charging and tracing. The budget comes before the cache so that a team over its budget
always gets a clear refusal.
"""

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator, Coroutine
from typing import Any

from fastapi.responses import JSONResponse, Response, StreamingResponse

from neural_gate.common.core.logger import logger
from neural_gate.common.pricing import cost_micro_inr
from neural_gate.common.schemas.openai import ChatCompletionRequest, CompletionResult, StreamEvent, Usage
from neural_gate.common.schemas.policy import TeamContext
from neural_gate.common.schemas.trace import RequestTrace
from neural_gate.gateway.cache.key import CacheKey, build_key
from neural_gate.gateway.cache.semantic_cache import CachedAnswer, SemanticCache
from neural_gate.gateway.errors import GatewayError
from neural_gate.gateway.guardrails.input import redact_request
from neural_gate.gateway.guardrails.output import InvalidJsonError, JsonGuard, repair_request
from neural_gate.gateway.guardrails.topics import TopicGuard
from neural_gate.gateway.judge import judge_wait_ms
from neural_gate.gateway.limits.budget import BudgetGuard, Reservation
from neural_gate.gateway.limits.rate_limit import RateLimiter
from neural_gate.gateway.prompts import PromptStore
from neural_gate.gateway.providers.base import ProviderError
from neural_gate.gateway.routing.executor import Execution, Executor
from neural_gate.gateway.routing.policy import Candidate, Router
from neural_gate.gateway.streaming import DONE, ChunkBuilder, encode
from neural_gate.gateway.tracing import TraceExporter

# Rough figures for budget reservations, and for clients that disconnect before usage arrives.
CHARS_PER_TOKEN = 4
EXPECTED_OUTPUT_TOKENS = 512
REPLAY_CHUNK_CHARS = 40


class ChatPipeline:
    def __init__(
        self,
        router: Router,
        executor: Executor,
        rate_limiter: RateLimiter,
        budget: BudgetGuard,
        exporter: TraceExporter,
        prompts: PromptStore,
        topics: TopicGuard,
        cache: SemanticCache | None,
    ) -> None:
        self._router = router
        self._executor = executor
        self._rate_limiter = rate_limiter
        self._budget = budget
        self._exporter = exporter
        self._prompts = prompts
        self._topics = topics
        self._cache = cache
        self._detached: set[asyncio.Task[None]] = set()

    async def handle(
        self,
        request: ChatCompletionRequest,
        team: TeamContext,
        *,
        chaos: frozenset[str],
        request_id: str,
        session_id: str = "",
        use_cache: bool = True,
    ) -> Response:
        started = time.perf_counter()
        judge_wait_ms.set(0.0)
        trace = RequestTrace(
            request_id=request_id,
            team_id=team.team_id,
            team_name=team.team_name,
            requested_model=request.model,
            stream=request.stream,
            session_id=session_id,
        )
        execution = Execution()
        reservation: Reservation | None = None
        try:
            limit = await self._rate_limiter.check(team)
            json_guard = JsonGuard.for_request(request)
            request, trace.prompt_name, trace.prompt_version = await self._prompts.apply(
                request, team.team_id
            )
            request, trace.pii_redacted = redact_request(request)
            await self._topics.check(request, team, chaos)
            strategy, candidates = self._router.plan(request.model, team, request.stream)
            trace.strategy = strategy.value
            reservation = await self._reserve(request, team, candidates)
            call = {"chaos": chaos, "team_id": team.team_id}
            limit_headers = limit.headers() if limit else {}

            # A chaos request must exercise the providers, so it neither reads nor fills the cache.
            cacheable = self._cache and use_cache and not chaos
            prompt_version = f"{trace.prompt_name}@{trace.prompt_version}"
            key = build_key(request, team.team_id, strategy.value, prompt_version) if cacheable else None
            cached = await self._cache.find(key) if self._cache and key else None
            if cached:
                key = None
                trace.cache_hit = True
                execution.provider, execution.model = cached.provider, cached.model

            if cached:
                result = CompletionResult({"role": "assistant", "content": cached.text}, "stop", Usage())
            elif json_guard or not request.stream:
                result = await self._executor.complete(request, candidates, execution, **call)
                if json_guard:
                    result = await self._ensure_json(
                        json_guard, result, request, candidates, execution, trace, call
                    )

            if request.stream:
                if cached or json_guard:
                    events = _replay(result)
                else:
                    events = await self._executor.open_stream(request, candidates, execution, **call)
                self._describe(trace, execution, started)
                trace.first_token_ms = _elapsed_ms(started)
                return StreamingResponse(
                    self._stream(request, events, trace, reservation, started, key),
                    media_type="text/event-stream",
                    headers={
                        "Cache-Control": "no-cache",
                        "X-Accel-Buffering": "no",
                        **limit_headers,
                        **_headers(trace),
                    },
                )

        except BaseException as exc:
            self._describe(trace, execution, started)
            await self._finish(trace, reservation, None, started, exc)
            raise

        self._describe(trace, execution, started)
        await self._finish(trace, reservation, result.usage, started)
        self._remember(key, trace, result.message.get("content"), result.finish_reason)
        usage = Usage(trace.prompt_tokens, trace.completion_tokens)
        body = {
            "id": _completion_id(),
            "object": "chat.completion",
            "created": int(time.time()),
            "model": trace.model,
            "choices": [{"index": 0, "message": result.message, "finish_reason": result.finish_reason}],
            "usage": usage.as_openai(),
        }
        return JSONResponse(body, headers={**limit_headers, **_headers(trace)})

    async def _ensure_json(
        self,
        guard: JsonGuard,
        result: CompletionResult,
        request: ChatCompletionRequest,
        candidates: list[Candidate],
        execution: Execution,
        trace: RequestTrace,
        call: dict[str, Any],
    ) -> CompletionResult:
        """Validate the answer, asking the model to repair it once.

        Tool calls are not JSON answers, and a cut-off answer is reported by its finish reason.
        """
        if result.finish_reason != "stop":
            return result
        try:
            return _with_text(result, guard.check(result.message.get("content")))
        except InvalidJsonError as exc:
            problem = str(exc)
        _charge(trace, execution.model, result.usage)
        trace.json_repaired = True
        logger.bind(model=execution.model).warning(
            "Answer does not match the JSON format, asking for a repair"
        )

        # The model that answered goes first; the others remain as fallbacks.
        ordered = sorted(candidates, key=lambda c: c.model.id != execution.model)
        retry = repair_request(request, result.message.get("content"), problem)
        repaired = await self._executor.complete(retry, ordered, execution, **call)
        try:
            return _with_text(repaired, guard.check(repaired.message.get("content")))
        except InvalidJsonError as exc:
            _charge(trace, execution.model, repaired.usage)
            raise GatewayError(
                502,
                f"The model did not return JSON in the requested format, even after one repair:\n{exc}",
                error_type="server_error",
                code="invalid_json_output",
                headers={"x-should-retry": "false"},
            ) from exc

    async def _reserve(
        self, request: ChatCompletionRequest, team: TeamContext, candidates: list[Candidate]
    ) -> Reservation:
        expected = min(request.output_limit or EXPECTED_OUTPUT_TOKENS, EXPECTED_OUTPUT_TOKENS)
        estimate = Usage(_prompt_tokens(request), expected)
        cost = _cost(candidates[0].model.id, estimate) if candidates else 0
        return await self._budget.reserve(team, estimate, cost)

    async def _stream(
        self,
        request: ChatCompletionRequest,
        events: AsyncIterator[StreamEvent],
        trace: RequestTrace,
        reservation: Reservation,
        started: float,
        key: CacheKey | None,
    ) -> AsyncIterator[str]:
        chunks = ChunkBuilder(_completion_id(), int(time.time()), trace.model)
        usage: Usage | None = None
        output_chars = 0
        answer: list[str] = []
        finish_reason: str | None = None
        finished = False
        try:
            yield chunks.role()
            async for event in events:
                usage = event.usage or usage
                output_chars += _output_chars(event)
                finish_reason = event.finish_reason or finish_reason
                if key:
                    answer.append(event.delta.get("content") or "")
                chunk = chunks.event(event)
                if chunk:
                    yield chunk
            # Charge before the final event, so the client's next request sees the new total.
            finished = True
            await self._finish(trace, reservation, usage or _estimate(trace, request, output_chars), started)
            if usage and request.include_usage:
                yield chunks.usage(Usage(trace.prompt_tokens, trace.completion_tokens))
            self._remember(key, trace, "".join(answer), finish_reason)
            yield DONE
        except ProviderError as exc:
            # Too late to fall back. An error event with no [DONE] tells clients the answer is incomplete.
            logger.bind(provider=trace.provider).warning(f"Stream interrupted: {exc}")
            error = GatewayError(
                502,
                "The provider stream was interrupted",
                error_type="server_error",
                code="stream_interrupted",
            )
            finished = True
            usage = usage or _estimate(trace, request, output_chars)
            await self._finish(trace, reservation, usage, started, error)
            yield encode(error.body())
        finally:
            if not finished:
                # The client left and this task is being cancelled, so charge from a separate one.
                usage = usage or _estimate(trace, request, output_chars)
                self._detach(self._abandon(events, trace, reservation, usage, started))

    async def _abandon(
        self,
        events: AsyncIterator[StreamEvent],
        trace: RequestTrace,
        reservation: Reservation,
        usage: Usage,
        started: float,
    ) -> None:
        """Record a stream the client stopped reading, then close the provider connection."""
        await self._finish(trace, reservation, usage, started, GeneratorExit())
        await events.aclose()

    def _remember(
        self, key: CacheKey | None, trace: RequestTrace, answer: str | None, finish_reason: str | None
    ) -> None:
        """Cache a complete answer in the background. Cut-off and refused answers are not kept."""
        if self._cache and key and answer and finish_reason == "stop":
            self._detach(self._cache.save(key, CachedAnswer(answer, trace.provider, trace.model)))

    async def drain(self) -> None:
        """Wait for background work at shutdown."""
        await asyncio.gather(*self._detached, return_exceptions=True)

    def _detach(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self._detached.add(task)
        task.add_done_callback(self._detached.discard)

    @staticmethod
    def _describe(trace: RequestTrace, execution: Execution, started: float) -> None:
        trace.provider = execution.provider
        trace.model = execution.model
        trace.attempts = execution.attempts
        trace.fallback = execution.fallback
        trace.judge_ms = round(judge_wait_ms.get(), 2)
        waited = execution.provider_ms + trace.judge_ms
        trace.overhead_ms = round(max(0.0, _elapsed_ms(started) - waited), 2)

    async def _finish(
        self,
        trace: RequestTrace,
        reservation: Reservation | None,
        usage: Usage | None,
        started: float,
        error: BaseException | None = None,
    ) -> None:
        """Charge the team and hand the trace to the exporter. Runs once per request."""
        if usage is not None and trace.model:
            _charge(trace, trace.model, usage)
        trace.latency_ms = _elapsed_ms(started)
        if error is not None:
            _describe_error(trace, error)
        self._exporter.submit(trace)
        logger.bind(trace=trace.as_dict()).info("Chat request finished")
        if reservation is not None:
            if trace.json_repaired:  # both attempts used tokens
                usage = Usage(trace.prompt_tokens, trace.completion_tokens)
            await self._budget.settle(reservation, usage, trace.cost_micro_inr)


def _describe_error(trace: RequestTrace, error: BaseException) -> None:
    if isinstance(error, GatewayError):
        trace.status = "error" if error.status_code >= 500 else "rejected"
        trace.status_code = error.status_code
        trace.error = error.code or "error"
    elif isinstance(error, Exception):
        trace.status, trace.status_code, trace.error = "error", 500, "internal_error"
    else:  # cancelled: the client went away, which is not a platform error
        trace.status, trace.status_code, trace.error = "rejected", 499, "client_disconnected"


def _headers(trace: RequestTrace) -> dict[str, str]:
    prompt = {"X-Tomato-Prompt": f"{trace.prompt_name}@{trace.prompt_version}"} if trace.prompt_name else {}
    return {
        **prompt,
        "X-Tomato-Provider": trace.provider,
        "X-Tomato-Model": trace.model,
        "X-Tomato-Fallback": str(trace.fallback).lower(),
        "X-Tomato-Cache": "hit" if trace.cache_hit else "miss",
        "X-Tomato-Overhead-Ms": f"{trace.overhead_ms:.2f}",
        "X-Tomato-Judge-Ms": f"{trace.judge_ms:.2f}",
    }


async def _replay(result: CompletionResult) -> AsyncIterator[StreamEvent]:
    """Stream a finished answer. Usage comes first, so it is never estimated."""
    yield StreamEvent(usage=result.usage)
    text = result.message.get("content") or ""
    for start in range(0, len(text), REPLAY_CHUNK_CHARS):
        yield StreamEvent(delta={"content": text[start : start + REPLAY_CHUNK_CHARS]})
    calls = result.message.get("tool_calls")
    if calls:
        yield StreamEvent(delta={"tool_calls": [{"index": i, **call} for i, call in enumerate(calls)]})
    yield StreamEvent(finish_reason=result.finish_reason)


def _with_text(result: CompletionResult, text: str) -> CompletionResult:
    return CompletionResult({**result.message, "content": text}, result.finish_reason, result.usage)


def _charge(trace: RequestTrace, model: str, usage: Usage) -> None:
    """Add one provider call to the trace; a repaired answer takes two."""
    trace.prompt_tokens += usage.prompt_tokens
    trace.completion_tokens += usage.completion_tokens
    trace.cost_micro_inr += _cost(model, usage)


def _completion_id() -> str:
    return f"chatcmpl-{uuid.uuid4().hex}"


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)


def _cost(model: str, usage: Usage) -> int:
    return cost_micro_inr(model, usage.prompt_tokens, usage.completion_tokens)


def _output_chars(event: StreamEvent) -> int:
    calls: list[dict[str, Any]] = event.delta.get("tool_calls") or []
    arguments = sum(len((call.get("function") or {}).get("arguments") or "") for call in calls)
    return len(event.delta.get("content") or "") + arguments


def _prompt_tokens(request: ChatCompletionRequest) -> int:
    chars = sum(len(m.content) if isinstance(m.content, str) else 0 for m in request.messages)
    parts = [p for m in request.messages if isinstance(m.content, list) for p in m.content]
    chars += sum(len(part.get("text") or "") for part in parts)
    chars += len(json.dumps(request.tools)) if request.tools else 0
    return chars // CHARS_PER_TOKEN + 1


def _estimate(trace: RequestTrace, request: ChatCompletionRequest, output_chars: int) -> Usage:
    trace.usage_estimated = True
    return Usage(_prompt_tokens(request), output_chars // CHARS_PER_TOKEN + 1)
