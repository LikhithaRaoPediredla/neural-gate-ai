"""Resilience decorators for provider calls: retry with backoff, and a circuit breaker.

The breaker goes outermost, so an open circuit fails fast without retrying and one
exhausted retry sequence counts as a single failure::

    @circuit_breaker(breaker)
    @retry_with_backoff(max_retries=1, base_delay=0.2, retry_if=is_retryable)
    async def call(...): ...

State lives in Redis so that every gateway worker sees the same circuit.
"""

import asyncio
import functools
import random
import time
from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import ParamSpec, TypeVar

from redis.asyncio import Redis
from redis.exceptions import RedisError

from neural_gate.common.core.logger import logger

P = ParamSpec("P")
R = TypeVar("R")

ErrorPredicate = Callable[[BaseException], bool]

STATE_TTL_SECONDS = 3600


class CircuitOpenError(Exception):
    """Raised when a call is rejected because its circuit breaker is open."""


class Permission(StrEnum):
    ALLOWED = "allowed"
    PROBE = "probe"
    REJECTED = "rejected"


_ALLOW = """
local state = redis.call('HGET', KEYS[1], 'state')
if not state or state == 'closed' then return 'allowed' end
local now, recovery, lease = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
if state == 'open' then
  if now - tonumber(redis.call('HGET', KEYS[1], 'opened_at')) < recovery then return 'rejected' end
elseif now < tonumber(redis.call('HGET', KEYS[1], 'probe_until') or '0') then
  return 'rejected'
end
redis.call('HSET', KEYS[1], 'state', 'half_open', 'probe_until', now + lease)
return 'probe'
"""

# A late success from a call that started before the circuit opened must not close it.
_SUCCESS = """
local state = redis.call('HGET', KEYS[1], 'state')
if state == 'open' then return 'open' end
redis.call('DEL', KEYS[1])
return state or 'closed'
"""

_FAILURE = """
local state = redis.call('HGET', KEYS[1], 'state') or 'closed'
if state == 'open' then return 'unchanged' end
local failures = redis.call('HINCRBY', KEYS[1], 'failures', 1)
redis.call('EXPIRE', KEYS[1], ARGV[3])
if state == 'half_open' or failures >= tonumber(ARGV[2]) then
  redis.call('HSET', KEYS[1], 'state', 'open', 'opened_at', ARGV[1])
  return 'opened'
end
return 'unchanged'
"""

_RELEASE = """
if redis.call('HGET', KEYS[1], 'state') == 'half_open' then
  redis.call('HSET', KEYS[1], 'probe_until', 0)
end
return 'ok'
"""


class CircuitBreaker:
    """Closed -> open -> half-open -> closed, shared through Redis.

    Opens after ``failure_threshold`` consecutive counted failures. After
    ``recovery_timeout`` seconds one probe call is let through: success closes the
    circuit, a counted failure re-opens it. The probe slot is a lease, so a crashed
    worker cannot hold it forever. If Redis is down the breaker allows every call.
    """

    def __init__(
        self,
        redis: Redis,
        name: str,
        *,
        failure_threshold: int = 5,
        recovery_timeout: float = 15.0,
        probe_lease: float = 60.0,
        count_if: ErrorPredicate | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if failure_threshold < 1:
            raise ValueError("failure_threshold must be at least 1")
        if recovery_timeout < 0:
            raise ValueError("recovery_timeout must be non-negative")
        self.name = name
        self._redis = redis
        self._key = f"breaker:{name}"
        self._failure_threshold = failure_threshold
        self._recovery_timeout = recovery_timeout
        self._probe_lease = probe_lease
        self._count_if = count_if
        self._clock = clock

    async def allow_request(self) -> Permission:
        """Decide whether a call may proceed, reserving the probe slot when half-open."""
        result = await self._run(_ALLOW, self._clock(), self._recovery_timeout, self._probe_lease)
        if result == Permission.PROBE:
            logger.bind(breaker=self.name).warning("Circuit breaker half-open: sending one probe")
        return Permission(result) if result else Permission.ALLOWED

    async def record_success(self) -> None:
        if await self._run(_SUCCESS) == "half_open":
            logger.bind(breaker=self.name).warning("Circuit breaker closed")

    async def record_failure(self, exc: BaseException) -> None:
        """Record a failed call. Uncounted errors mean the provider was reachable."""
        if self._count_if is not None and not self._count_if(exc):
            await self.record_success()
            return
        result = await self._run(_FAILURE, self._clock(), self._failure_threshold, STATE_TTL_SECONDS)
        if result == "opened":
            logger.bind(breaker=self.name, cause=str(exc)).warning("Circuit breaker opened")

    async def release_probe(self) -> None:
        """Free the probe slot when the probing call was cancelled."""
        await self._run(_RELEASE)

    async def _run(self, script: str, *args: float) -> str | None:
        try:
            return await self._redis.eval(script, 1, self._key, *args)
        except (RedisError, OSError, TimeoutError) as exc:
            logger.bind(breaker=self.name).warning(f"Breaker state unavailable, allowing calls: {exc!r}")
            return None


def circuit_breaker(
    breaker: CircuitBreaker,
) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    """Guard an async callable with ``breaker``."""

    def decorator(func: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            permission = await breaker.allow_request()
            if permission is Permission.REJECTED:
                raise CircuitOpenError(f"Circuit breaker '{breaker.name}' is open")
            try:
                result = await func(*args, **kwargs)
            except Exception as exc:
                await breaker.record_failure(exc)
                raise
            except BaseException:
                if permission is Permission.PROBE:
                    await asyncio.shield(breaker.release_probe())
                raise
            await breaker.record_success()
            return result

        return wrapper

    return decorator


def backoff_delay(attempt: int, base_delay: float, max_delay: float, jitter: float) -> float:
    """Exponential delay for a 0-based retry number, capped, plus proportional jitter."""
    delay = min(max_delay, base_delay * (2**attempt))
    if delay > 0 and jitter > 0:
        delay += random.uniform(0, delay * jitter)  # noqa: S311 - not used for security
    return delay


def retry_with_backoff(
    *,
    max_retries: int = 1,
    base_delay: float = 0.2,
    max_delay: float = 1.0,
    jitter: float = 0.25,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
    retry_if: ErrorPredicate | None = None,
) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    """Retry an async callable with exponential backoff; re-raises the last error."""
    if max_retries < 0 or base_delay < 0 or max_delay < 0 or jitter < 0:
        raise ValueError("retry settings must be non-negative")

    def decorator(func: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            attempt = 0
            while True:
                try:
                    return await func(*args, **kwargs)
                except retry_on as exc:
                    if attempt >= max_retries or (retry_if is not None and not retry_if(exc)):
                        raise
                    delay = backoff_delay(attempt, base_delay, max_delay, jitter)
                    attempt += 1
                    logger.bind(
                        attempt=attempt, max_retries=max_retries, delay_seconds=round(delay, 3)
                    ).warning(f"Provider call failed ({exc}); retrying")
                    await asyncio.sleep(delay)

        return wrapper

    return decorator
