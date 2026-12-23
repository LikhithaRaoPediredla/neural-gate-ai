"""Requests per minute for each API key, as an exact sliding window."""

import math
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

from neural_gate.common.core.logger import logger
from neural_gate.common.schemas.policy import TeamContext
from neural_gate.gateway.errors import GatewayError

WINDOW_SECONDS = 60

# Rejected requests are not recorded, so a client that keeps retrying is not locked out forever.
_CHECK = """
local now, window, limit = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window)
local used = redis.call('ZCARD', KEYS[1])
if used >= limit then
  local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  local wait = window
  if oldest[2] then wait = tonumber(oldest[2]) + window - now end
  return {-1, wait}
end
redis.call('ZADD', KEYS[1], now, ARGV[4])
redis.call('PEXPIRE', KEYS[1], window)
return {limit - used - 1, 0}
"""


@dataclass(frozen=True, slots=True)
class RateLimitStatus:
    limit: int
    remaining: int

    def headers(self) -> dict[str, str]:
        return {
            "X-RateLimit-Limit-Requests": str(self.limit),
            "X-RateLimit-Remaining-Requests": str(self.remaining),
        }


class RateLimiter:
    def __init__(self, redis: Redis, clock: Callable[[], float] = time.time) -> None:
        self._redis = redis
        self._clock = clock

    async def check(self, team: TeamContext) -> RateLimitStatus | None:
        """Count this request, or raise a 429. If Redis is down, requests are allowed."""
        limit = team.rpm_limit
        if limit is None:
            return None
        now_ms = int(self._clock() * 1000)
        try:
            remaining, wait_ms = await self._redis.eval(
                _CHECK, 1, f"rpm:{team.key_id}", now_ms, WINDOW_SECONDS * 1000, limit, uuid.uuid4().hex
            )
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning(f"Rate limit unavailable, allowing the request: {exc!r}")
            return None
        if remaining >= 0:
            return RateLimitStatus(limit, remaining)
        retry_after = max(1, math.ceil(wait_ms / 1000))
        raise GatewayError(
            429,
            f"Rate limit reached: {limit} requests per minute for this key. Retry in {retry_after}s.",
            error_type="rate_limit_error",
            code="rate_limit_exceeded",
            headers={"Retry-After": str(retry_after), **RateLimitStatus(limit, 0).headers()},
        )
