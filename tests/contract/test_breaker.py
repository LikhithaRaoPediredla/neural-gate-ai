"""The breaker's Lua scripts against a real Redis."""

import os
import uuid

import pytest
from redis.asyncio import Redis

from neural_gate.gateway.routing.resilience import CircuitBreaker, Permission

pytestmark = pytest.mark.stack


@pytest.fixture
async def redis():
    client = Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/1"), decode_responses=True)
    yield client
    await client.aclose()


async def test_full_cycle_is_shared_between_workers(redis, clock):
    name = f"test-{uuid.uuid4().hex}"
    options = {"failure_threshold": 2, "recovery_timeout": 10, "probe_lease": 30, "clock": clock}
    one = CircuitBreaker(redis, name, **options)
    two = CircuitBreaker(redis, name, **options)

    assert await one.allow_request() is Permission.ALLOWED
    await one.record_failure(Exception("x"))
    await two.record_failure(Exception("x"))
    assert await one.allow_request() is Permission.REJECTED
    await two.record_success()  # a late success must not close an open circuit
    assert await one.allow_request() is Permission.REJECTED

    clock.now += 11
    assert await one.allow_request() is Permission.PROBE
    assert await two.allow_request() is Permission.REJECTED
    await one.release_probe()
    assert await two.allow_request() is Permission.PROBE
    await two.record_failure(Exception("x"))
    assert await one.allow_request() is Permission.REJECTED

    clock.now += 11
    assert await one.allow_request() is Permission.PROBE
    await one.record_success()
    assert await two.allow_request() is Permission.ALLOWED
    assert await redis.exists(f"breaker:{name}") == 0
