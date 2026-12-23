import asyncio

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from neural_gate.gateway.routing import resilience
from neural_gate.gateway.routing.resilience import (
    CircuitBreaker,
    CircuitOpenError,
    circuit_breaker,
    retry_with_backoff,
)
from tests.gateway.fakes import FakeRedis


class Boom(Exception):
    pass


class Ignored(Exception):
    pass


@pytest.fixture
def sleeps(monkeypatch):
    calls: list[float] = []

    async def fake_sleep(delay):
        calls.append(delay)

    monkeypatch.setattr(resilience.asyncio, "sleep", fake_sleep)
    return calls


@pytest.fixture
def breaker(clock):
    return CircuitBreaker(
        FakeRedis(),
        "p",
        failure_threshold=2,
        recovery_timeout=10,
        count_if=lambda e: not isinstance(e, Ignored),
        clock=clock,
    )


def guarded(breaker, outcome):
    calls = []

    @circuit_breaker(breaker)
    async def call():
        calls.append(1)
        if isinstance(outcome[0], BaseException):
            raise outcome[0]
        return outcome[0]

    return call, calls


async def fail(call, times):
    for _ in range(times):
        with pytest.raises(Boom):
            await call()


def test_backoff_is_exponential_and_capped():
    assert [resilience.backoff_delay(n, 1.0, 5.0, 0.0) for n in range(5)] == [1, 2, 4, 5, 5]
    assert 2.0 <= resilience.backoff_delay(1, 1.0, 5.0, 0.5) <= 3.0


async def test_retry_succeeds_after_transient_failures(sleeps):
    attempts = []

    @retry_with_backoff(max_retries=3, base_delay=1.0, max_delay=10, jitter=0, retry_on=(Boom,))
    async def flaky():
        attempts.append(1)
        if len(attempts) < 3:
            raise Boom
        return "ok"

    assert await flaky() == "ok"
    assert sleeps == [1.0, 2.0]


async def test_retry_respects_the_predicate(sleeps):
    @retry_with_backoff(max_retries=3, retry_if=lambda _: False)
    async def fails():
        raise Boom

    with pytest.raises(Boom):
        await fails()
    assert sleeps == []


async def test_opens_after_threshold_then_rejects_without_calling(breaker):
    call, calls = guarded(breaker, [Boom()])
    await fail(call, 2)
    with pytest.raises(CircuitOpenError):
        await call()
    assert len(calls) == 2


async def test_success_resets_the_failure_count(breaker):
    outcome = [Boom()]
    call, _ = guarded(breaker, outcome)
    await fail(call, 1)
    outcome[0] = "ok"
    await call()
    outcome[0] = Boom()
    await fail(call, 1)
    outcome[0] = "ok"
    assert await call() == "ok"


async def test_successful_probe_closes_the_circuit(breaker, clock):
    outcome = [Boom()]
    call, _ = guarded(breaker, outcome)
    await fail(call, 2)
    clock.now += 11
    outcome[0] = "ok"
    assert await call() == "ok"
    assert await call() == "ok"


async def test_failed_probe_reopens_the_circuit(breaker, clock):
    call, _ = guarded(breaker, [Boom()])
    await fail(call, 2)
    clock.now += 11
    await fail(call, 1)
    with pytest.raises(CircuitOpenError):
        await call()


async def test_only_one_probe_at_a_time_and_cancel_releases_it(breaker, clock):
    call, _ = guarded(breaker, [Boom()])
    await fail(call, 2)
    clock.now += 11

    @circuit_breaker(breaker)
    async def slow():
        await asyncio.Event().wait()

    probe = asyncio.create_task(slow())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    with pytest.raises(CircuitOpenError):
        await call()
    probe.cancel()
    with pytest.raises(asyncio.CancelledError):
        await probe
    await fail(call, 1)


async def test_uncounted_errors_do_not_open_the_circuit(breaker):
    call, calls = guarded(breaker, [Ignored()])
    for _ in range(5):
        with pytest.raises(Ignored):
            await call()
    assert len(calls) == 5


async def test_calls_are_allowed_when_redis_is_down(clock):
    class DownRedis:
        async def eval(self, *_):
            raise RedisConnectionError("down")

    call, _ = guarded(CircuitBreaker(DownRedis(), "p", failure_threshold=1, clock=clock), ["ok"])
    assert await call() == "ok"
