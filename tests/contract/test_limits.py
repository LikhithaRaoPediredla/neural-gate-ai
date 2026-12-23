"""Rate-limit and budget scripts against a real Redis."""

import os
import uuid

import pytest
from redis.asyncio import Redis

from neural_gate.common.schemas.openai import Usage
from neural_gate.common.schemas.policy import TeamContext
from neural_gate.gateway.errors import GatewayError
from neural_gate.gateway.limits.budget import RESERVATION_SECONDS, BudgetGuard
from neural_gate.gateway.limits.rate_limit import RateLimiter

pytestmark = pytest.mark.stack

ESTIMATE = Usage(10, 10)


@pytest.fixture
async def redis():
    client = Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/1"), decode_responses=True)
    yield client
    await client.aclose()


@pytest.fixture
def team():
    number = uuid.uuid4().int % 10**9
    return TeamContext(team_id=number, team_name="t", key_id=number)


async def test_the_window_slides(redis, clock, team):
    team.rpm_limit = 2
    limiter = RateLimiter(redis, clock)
    assert (await limiter.check(team)).remaining == 1
    clock.now += 40
    assert (await limiter.check(team)).remaining == 0
    with pytest.raises(GatewayError) as error:
        await limiter.check(team)
    assert error.value.headers["Retry-After"] == "20"
    clock.now += 20
    assert (await limiter.check(team)).remaining == 0
    with pytest.raises(GatewayError):
        await limiter.check(team)


async def test_requests_in_flight_count_against_the_budget(redis, clock, team):
    team.budget_micro_inr = 100
    guard = BudgetGuard(redis, clock)
    first = await guard.reserve(team, ESTIMATE, 100)
    with pytest.raises(GatewayError):
        await guard.reserve(team, ESTIMATE, 1)
    await guard.settle(first, Usage(3, 4), 60)
    second = await guard.reserve(team, ESTIMATE, 10)
    await guard.settle(second, Usage(1, 1), 40)
    with pytest.raises(GatewayError) as error:
        await guard.reserve(team, ESTIMATE, 1)
    assert error.value.code == "budget_exceeded"
    assert await redis.hgetall(first.keys[0]) == {"cost": "100", "tokens": "9"}


async def test_failed_requests_and_crashed_workers_give_budget_back(redis, clock, team):
    team.token_budget = 20
    guard = BudgetGuard(redis, clock)
    await guard.settle(await guard.reserve(team, ESTIMATE, 0), None, 0)
    await guard.reserve(team, ESTIMATE, 0)  # never settled
    with pytest.raises(GatewayError):
        await guard.reserve(team, ESTIMATE, 0)
    clock.now += RESERVATION_SECONDS + 1
    assert (await guard.reserve(team, ESTIMATE, 0)).member


async def test_usage_is_counted_even_without_a_budget(redis, clock, team):
    guard = BudgetGuard(redis, clock)
    reservation = await guard.reserve(team, ESTIMATE, 5)
    await guard.settle(reservation, Usage(3, 4), 60)
    assert await redis.hgetall(reservation.keys[0]) == {"cost": "60", "tokens": "7"}
