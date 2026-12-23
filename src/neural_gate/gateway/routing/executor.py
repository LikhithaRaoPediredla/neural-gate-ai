"""Runs a request against candidates in order, with retry, breaker and fallback."""

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from redis.asyncio import Redis

from neural_gate.common.core.config import Settings
from neural_gate.common.core.logger import logger
from neural_gate.common.schemas.openai import ChatCompletionRequest, CompletionResult, StreamEvent
from neural_gate.gateway.errors import GatewayError
from neural_gate.gateway.providers.base import LLMProvider, ProviderError, counts_as_failure
from neural_gate.gateway.routing.chaos import raise_if_failing
from neural_gate.gateway.routing.policy import Candidate, LatencyTracker
from neural_gate.gateway.routing.resilience import (
    CircuitBreaker,
    CircuitOpenError,
    circuit_breaker,
    retry_with_backoff,
)

T = TypeVar("T")


@dataclass(slots=True)
class Execution:
    """Who answered, and what was tried on the way."""

    provider: str = ""
    model: str = ""
    provider_ms: float = 0.0
    attempts: list[dict[str, Any]] = field(default_factory=list)

    @property
    def fallback(self) -> bool:
        return any(attempt["outcome"] != "ok" for attempt in self.attempts)


class Executor:
    def __init__(
        self,
        providers: dict[str, LLMProvider],
        redis: Redis,
        latency: LatencyTracker,
        settings: Settings,
    ) -> None:
        self._providers = providers
        self._redis = redis
        self._latency = latency
        self._settings = settings

    async def complete(
        self,
        request: ChatCompletionRequest,
        candidates: list[Candidate],
        execution: Execution,
        *,
        chaos: frozenset[str],
        team_id: int,
    ) -> CompletionResult:
        async def call(candidate: Candidate) -> CompletionResult:
            provider = self._providers[candidate.provider]
            async with _deadline(self._settings.provider_total_timeout_seconds, candidate.provider):
                return await provider.complete(request, candidate.model)

        result, _ = await self._first_success(call, candidates, execution, chaos, team_id, stream=False)
        return result

    async def open_stream(
        self,
        request: ChatCompletionRequest,
        candidates: list[Candidate],
        execution: Execution,
        *,
        chaos: frozenset[str],
        team_id: int,
    ) -> AsyncIterator[StreamEvent]:
        """Return a stream whose first token has already arrived.

        Fallback is only possible up to that point: once the client has received
        part of an answer, another model cannot continue it.
        """

        async def call(candidate: Candidate) -> tuple[StreamEvent, AsyncIterator[StreamEvent]]:
            events = self._providers[candidate.provider].stream(request, candidate.model)
            try:
                async with _deadline(self._settings.provider_first_token_timeout_seconds, candidate.provider):
                    return await anext(events), events
            except StopAsyncIteration:
                raise ProviderError(f"{candidate.provider} returned an empty stream", status=502) from None
            except BaseException:
                await events.aclose()
                raise

        (first, events), breaker = await self._first_success(
            call, candidates, execution, chaos, team_id, stream=True
        )
        return self._continue_stream(first, events, breaker, execution.provider)

    async def _continue_stream(
        self, first: StreamEvent, events: Any, breaker: CircuitBreaker, provider: str
    ) -> AsyncIterator[StreamEvent]:
        try:
            yield first
            while True:
                try:
                    async with _deadline(self._settings.provider_idle_timeout_seconds, provider):
                        event = await anext(events)
                except StopAsyncIteration:
                    return
                except ProviderError as exc:
                    await breaker.record_failure(exc)
                    raise
                yield event
        finally:
            await events.aclose()

    async def _first_success(
        self,
        call: Callable[[Candidate], Awaitable[T]],
        candidates: list[Candidate],
        execution: Execution,
        chaos: frozenset[str],
        team_id: int,
        *,
        stream: bool,
    ) -> tuple[T, CircuitBreaker]:
        skipped: list[Candidate] = []
        failed_providers: set[str] = set()
        errors: list[ProviderError] = []

        # Second pass: if open breakers left nothing to try, trying beats refusing.
        for guarded in (True, False):
            for candidate in candidates if guarded else skipped:
                if candidate.provider in failed_providers:
                    continue
                breaker = self._breaker(candidate.provider, chaos, team_id)
                attempt = self._resilient(call, chaos, breaker if guarded else None)
                started = time.perf_counter()
                try:
                    result = await attempt(candidate)
                except CircuitOpenError:
                    skipped.append(candidate)
                    self._note(execution, candidate, started, "breaker_open")
                    continue
                except ProviderError as exc:
                    errors.append(exc)
                    if counts_as_failure(exc):
                        failed_providers.add(candidate.provider)
                    self._note(execution, candidate, started, str(exc))
                    logger.bind(
                        provider=candidate.provider, model=candidate.model.id, status=exc.status
                    ).warning(f"Provider failed, trying the next one: {exc}")
                    continue
                elapsed_ms = self._note(execution, candidate, started, "ok")
                self._latency.record(candidate.model.id, stream, elapsed_ms)
                execution.provider, execution.model = candidate.provider, candidate.model.id
                return result, breaker
            if errors:
                break

        raise _final_error(errors)

    def _resilient(
        self, call: Callable[[Candidate], Awaitable[T]], chaos: frozenset[str], breaker: CircuitBreaker | None
    ) -> Callable[[Candidate], Awaitable[T]]:
        """Wrap a provider call: breaker outermost, then retry, then the chaos hook."""
        settings = self._settings

        @retry_with_backoff(
            max_retries=settings.retry_max_retries,
            base_delay=settings.retry_base_delay_seconds,
            max_delay=settings.retry_max_delay_seconds,
            retry_on=(ProviderError,),
            retry_if=lambda exc: exc.worth_retrying(settings.retry_max_delay_seconds),
        )
        async def attempt(candidate: Candidate) -> T:
            raise_if_failing(candidate.provider, chaos)
            return await call(candidate)

        return circuit_breaker(breaker)(attempt) if breaker else attempt

    def _breaker(self, provider: str, chaos: frozenset[str], team_id: int) -> CircuitBreaker:
        """Simulated failures use a separate circuit, so chaos tests cannot affect real traffic."""
        name = f"chaos:{team_id}:{provider}" if provider.lower() in chaos else provider
        return CircuitBreaker(
            self._redis,
            name,
            failure_threshold=self._settings.breaker_failure_threshold,
            recovery_timeout=self._settings.breaker_recovery_seconds,
            probe_lease=self._settings.provider_total_timeout_seconds,
            count_if=counts_as_failure,
        )

    @staticmethod
    def _note(execution: Execution, candidate: Candidate, started: float, outcome: str) -> float:
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        execution.provider_ms += elapsed_ms
        execution.attempts.append(
            {
                "provider": candidate.provider,
                "model": candidate.model.id,
                "outcome": outcome,
                "duration_ms": elapsed_ms,
            }
        )
        return elapsed_ms


class _deadline:
    """``asyncio.timeout`` that reports expiry as a provider failure."""

    def __init__(self, seconds: float, provider: str) -> None:
        self._timeout = asyncio.timeout(seconds)
        self._seconds = seconds
        self._provider = provider

    async def __aenter__(self) -> None:
        await self._timeout.__aenter__()

    async def __aexit__(self, *exc_info: Any) -> None:
        try:
            await self._timeout.__aexit__(*exc_info)
        except TimeoutError as exc:
            raise ProviderError(
                f"{self._provider} did not respond within {self._seconds:g}s", status=504, timed_out=True
            ) from exc


def _final_error(errors: list[ProviderError]) -> GatewayError:
    """If every provider rejected the request itself, the client must fix it; otherwise 503."""
    if errors and all(exc.status in (400, 413, 422) for exc in errors):
        return GatewayError(400, str(errors[0]), code="provider_rejected_request")
    return GatewayError(
        503,
        "All providers are currently unavailable. Please retry shortly.",
        error_type="server_error",
        code="all_providers_failed",
        headers={"Retry-After": "5"},
    )
