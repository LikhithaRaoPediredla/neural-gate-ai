"""The ordered steps of one chat request."""

import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi.responses import JSONResponse, Response, StreamingResponse

from neural_gate.common.core.logger import logger
from neural_gate.common.pricing import cost_micro_inr
from neural_gate.common.schemas.openai import ChatCompletionRequest, StreamEvent, Usage
from neural_gate.common.schemas.policy import TeamContext
from neural_gate.common.schemas.trace import RequestTrace
from neural_gate.gateway.errors import GatewayError
from neural_gate.gateway.providers.base import ProviderError
from neural_gate.gateway.routing.executor import Execution, Executor
from neural_gate.gateway.routing.policy import Router
from neural_gate.gateway.streaming import DONE, ChunkBuilder, encode

# Used only when a client disconnects before the provider reports usage.
CHARS_PER_TOKEN = 4


class ChatPipeline:
    def __init__(self, router: Router, executor: Executor) -> None:
        self._router = router
        self._executor = executor

    async def handle(
        self, request: ChatCompletionRequest, team: TeamContext, chaos: frozenset[str], request_id: str
    ) -> Response:
        started = time.perf_counter()
        trace = RequestTrace(
            request_id=request_id,
            team_id=team.team_id,
            team_name=team.team_name,
            requested_model=request.model,
            stream=request.stream,
        )
        strategy, candidates = self._router.plan(request.model, team, request.stream)
        trace.strategy = strategy.value
        execution = Execution()
        try:
            if request.stream:
                events = await self._executor.open_stream(
                    request, candidates, execution, chaos=chaos, team_id=team.team_id
                )
                self._describe(trace, execution, started)
                trace.first_token_ms = _elapsed_ms(started)
                return StreamingResponse(
                    self._stream(request, events, trace, started),
                    media_type="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", **_headers(trace)},
                )

            result = await self._executor.complete(
                request, candidates, execution, chaos=chaos, team_id=team.team_id
            )
        except GatewayError as exc:
            self._describe(trace, execution, started)
            self._finish(trace, None, started, error=exc.code or "error")
            raise

        self._describe(trace, execution, started)
        self._finish(trace, result.usage, started)
        body = {
            "id": _completion_id(),
            "object": "chat.completion",
            "created": int(time.time()),
            "model": trace.model,
            "choices": [{"index": 0, "message": result.message, "finish_reason": result.finish_reason}],
            "usage": result.usage.as_openai(),
        }
        return JSONResponse(body, headers=_headers(trace))

    async def _stream(
        self,
        request: ChatCompletionRequest,
        events: AsyncIterator[StreamEvent],
        trace: RequestTrace,
        started: float,
    ) -> AsyncIterator[str]:
        chunks = ChunkBuilder(_completion_id(), int(time.time()), trace.model)
        usage: Usage | None = None
        output_chars = 0
        error = "client_disconnected"
        try:
            yield chunks.role()
            async for event in events:
                usage = event.usage or usage
                output_chars += _output_chars(event)
                chunk = chunks.event(event)
                if chunk:
                    yield chunk
            if usage and request.include_usage:
                yield chunks.usage(usage)
            error = ""
            yield DONE
        except ProviderError as exc:
            # Too late to fall back. An error event with no [DONE] tells clients the answer is incomplete.
            error = "stream_interrupted"
            logger.bind(provider=trace.provider).warning(f"Stream interrupted: {exc}")
            yield encode(
                GatewayError(
                    502, "The provider stream was interrupted", error_type="server_error", code=error
                ).body()
            )
        finally:
            await events.aclose()
            if usage is None:
                trace.usage_estimated = True
                usage = _estimate_usage(request, output_chars)
            self._finish(trace, usage, started, error=error)

    @staticmethod
    def _describe(trace: RequestTrace, execution: Execution, started: float) -> None:
        trace.provider = execution.provider
        trace.model = execution.model
        trace.attempts = execution.attempts
        trace.fallback = execution.fallback
        trace.overhead_ms = round(max(0.0, _elapsed_ms(started) - execution.provider_ms), 2)

    @staticmethod
    def _finish(trace: RequestTrace, usage: Usage | None, started: float, error: str = "") -> None:
        if usage is not None and trace.model:
            trace.prompt_tokens = usage.prompt_tokens
            trace.completion_tokens = usage.completion_tokens
            trace.cost_micro_inr = cost_micro_inr(trace.model, usage.prompt_tokens, usage.completion_tokens)
        trace.latency_ms = _elapsed_ms(started)
        if error:
            trace.status, trace.error = "error", error
        logger.bind(trace=trace.as_dict()).info("Chat request finished")


def _headers(trace: RequestTrace) -> dict[str, str]:
    return {
        "X-Tomato-Provider": trace.provider,
        "X-Tomato-Model": trace.model,
        "X-Tomato-Fallback": str(trace.fallback).lower(),
        "X-Tomato-Overhead-Ms": f"{trace.overhead_ms:.2f}",
    }


def _completion_id() -> str:
    return f"chatcmpl-{uuid.uuid4().hex}"


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)


def _output_chars(event: StreamEvent) -> int:
    calls: list[dict[str, Any]] = event.delta.get("tool_calls") or []
    arguments = sum(len((call.get("function") or {}).get("arguments") or "") for call in calls)
    return len(event.delta.get("content") or "") + arguments


def _estimate_usage(request: ChatCompletionRequest, output_chars: int) -> Usage:
    prompt = json.dumps([m.model_dump(exclude_none=True) for m in request.messages], ensure_ascii=False)
    return Usage(len(prompt) // CHARS_PER_TOKEN + 1, output_chars // CHARS_PER_TOKEN + 1)
