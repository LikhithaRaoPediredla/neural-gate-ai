"""Monthly rupee and token budgets for each team.

Redis holds the running totals used for enforcement. A request reserves an estimate while
it runs, and is then charged what the provider reported. Reservations are leases, so a
crashed worker cannot hold budget forever.
"""

import math
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from redis.asyncio import Redis
from redis.exceptions import RedisError

from neural_gate.common.core.logger import logger
from neural_gate.common.periods import IST
from neural_gate.common.pricing import MICRO_PER_INR
from neural_gate.common.schemas.openai import Usage
from neural_gate.common.schemas.policy import TeamContext
from neural_gate.gateway.errors import GatewayError

RESERVATION_SECONDS = 180
USAGE_TTL_SECONDS = 62 * 24 * 3600
NO_BUDGET = -1

# Admit while anything is left, counting requests in flight. One request can therefore
# overshoot slightly, but a small budget is never refused before it has been used.
_RESERVE = """
local cost = tonumber(redis.call('HGET', KEYS[1], 'cost') or 0)
local tokens = tonumber(redis.call('HGET', KEYS[1], 'tokens') or 0)
redis.call('ZREMRANGEBYSCORE', KEYS[2], '-inf', ARGV[1])
for _, member in ipairs(redis.call('ZRANGE', KEYS[2], 0, -1)) do
  local held_cost, held_tokens = string.match(member, '|(%d+)|(%d+)$')
  cost = cost + tonumber(held_cost)
  tokens = tokens + tonumber(held_tokens)
end
local cost_budget, token_budget = tonumber(ARGV[2]), tonumber(ARGV[3])
if cost_budget >= 0 and cost >= cost_budget then return 'cost' end
if token_budget >= 0 and tokens >= token_budget then return 'tokens' end
redis.call('ZADD', KEYS[2], tonumber(ARGV[1]) + tonumber(ARGV[4]), ARGV[5])
redis.call('EXPIRE', KEYS[2], ARGV[4])
return 'ok'
"""

_SETTLE = """
if ARGV[1] ~= '' then redis.call('ZREM', KEYS[2], ARGV[1]) end
if tonumber(ARGV[3]) > 0 then
  redis.call('HINCRBY', KEYS[1], 'cost', ARGV[2])
  redis.call('HINCRBY', KEYS[1], 'tokens', ARGV[3])
  redis.call('EXPIRE', KEYS[1], ARGV[4])
end
return 'ok'
"""


@dataclass(frozen=True, slots=True)
class Reservation:
    """Ties a running request to the budget period in which it started."""

    team_id: int
    period: str
    member: str = ""

    @property
    def keys(self) -> tuple[str, str]:
        base = f"budget:{self.team_id}:{self.period}"
        return base, f"{base}:held"


class BudgetGuard:
    def __init__(self, redis: Redis, clock: Callable[[], float] = time.time) -> None:
        self._redis = redis
        self._clock = clock

    async def reserve(self, team: TeamContext, estimate: Usage, estimated_cost: int) -> Reservation:
        """Hold the estimate, or raise a 429. If Redis is down, requests are allowed."""
        now = self._clock()
        reservation = Reservation(team.team_id, period_of(now))
        if team.budget_micro_inr is None and team.token_budget is None:
            return reservation
        tokens = estimate.prompt_tokens + estimate.completion_tokens
        member = f"{uuid.uuid4().hex}|{estimated_cost}|{tokens}"
        try:
            verdict = await self._redis.eval(
                _RESERVE,
                2,
                *reservation.keys,
                now,
                NO_BUDGET if team.budget_micro_inr is None else team.budget_micro_inr,
                NO_BUDGET if team.token_budget is None else team.token_budget,
                RESERVATION_SECONDS,
                member,
            )
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning(f"Budget check unavailable, allowing the request: {exc!r}")
            return reservation
        if verdict != "ok":
            raise _budget_error(team, verdict, now)
        return Reservation(team.team_id, reservation.period, member)

    async def usage(self, team: TeamContext) -> dict[str, object]:
        """What the team has used this month, from the totals that enforcement uses."""
        reservation = Reservation(team.team_id, period_of(self._clock()))
        try:
            totals = await self._redis.hgetall(reservation.keys[0])
        except (RedisError, OSError, TimeoutError) as exc:
            raise GatewayError(
                503, "Usage is temporarily unavailable", error_type="server_error", code="usage_unavailable"
            ) from exc
        budget = team.budget_micro_inr
        return {
            "month": reservation.period,
            "spent_inr": int(totals.get("cost", 0)) / MICRO_PER_INR,
            "tokens": int(totals.get("tokens", 0)),
            "budget_inr": None if budget is None else budget / MICRO_PER_INR,
            "token_budget": team.token_budget,
        }

    async def settle(self, reservation: Reservation, usage: Usage | None, cost: int) -> None:
        """Release the reservation and charge actual usage, if there was any."""
        tokens = usage.prompt_tokens + usage.completion_tokens if usage else 0
        if not tokens and not reservation.member:
            return
        try:
            await self._redis.eval(
                _SETTLE, 2, *reservation.keys, reservation.member, cost, tokens, USAGE_TTL_SECONDS
            )
        except (RedisError, OSError, TimeoutError) as exc:
            fields = {"team_id": reservation.team_id, "cost_micro_inr": cost, "tokens": tokens}
            logger.bind(**fields).error(f"Usage was not charged to the budget: {exc!r}")


def period_of(timestamp: float) -> str:
    """Budgets follow the calendar month in India."""
    return datetime.fromtimestamp(timestamp, IST).strftime("%Y-%m")


def seconds_until_next_period(timestamp: float) -> int:
    now = datetime.fromtimestamp(timestamp, IST)
    following = (now.replace(day=1) + timedelta(days=32)).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    return math.ceil((following - now).total_seconds())


def _budget_error(team: TeamContext, kind: str, now: float) -> GatewayError:
    if kind == "cost":
        rupees = f"{(team.budget_micro_inr or 0) / MICRO_PER_INR:.6f}"
        limit = f"₹{rupees.rstrip('0').rstrip('.')}"
    else:
        limit = f"{team.token_budget} tokens"
    return GatewayError(
        429,
        f"This team's monthly budget of {limit} is used up. It resets on the 1st (IST).",
        error_type="insufficient_quota",
        code="budget_exceeded",
        # x-should-retry stops OpenAI SDKs from retrying a request that cannot succeed.
        headers={"Retry-After": str(seconds_until_next_period(now)), "x-should-retry": "false"},
    )
