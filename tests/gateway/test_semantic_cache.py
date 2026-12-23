import asyncio

import pytest

from neural_gate.common.db.tables import CacheEntry
from neural_gate.gateway.cache import semantic_cache
from neural_gate.gateway.cache.key import CacheKey
from neural_gate.gateway.cache.semantic_cache import CachedAnswer, SemanticCache


class FakeJudge:
    def __init__(self, verdict: bool | None) -> None:
        self.verdict = verdict
        self.asked = 0

    async def same_question(self, *_, **__):
        self.asked += 1
        return self.verdict


def make_cache(monkeypatch, stored: str, verdict: bool | None = None, timeout: float = 1):
    judge = FakeJudge(verdict)
    cache = SemanticCache(None, judge, ttl_seconds=60, min_similarity=0.85, lookup_timeout_seconds=timeout)

    async def candidates(_):
        return [(CacheEntry(prompt=stored, answer="42", provider="p", model="m"), 0.99)]

    monkeypatch.setattr(cache, "_candidates", candidates)
    return cache, judge


def ask(prompt: str) -> CacheKey:
    return CacheKey(1, "scope", prompt)


@pytest.mark.parametrize(
    ("prompt", "verdict", "hit", "asked"),
    [
        ("Convert USD to INR", None, True, 0),
        ("Convert INR to USD", None, False, 1),
        ("Convert INR to USD", False, False, 1),
        ("Change USD into INR", True, True, 1),
        ("Convert 5 USD to INR", True, False, 0),
    ],
)
async def test_reuse_needs_equal_wording_or_a_yes(monkeypatch, prompt, verdict, hit, asked):
    cache, judge = make_cache(monkeypatch, "Convert USD to INR", verdict)
    found = await cache.find(ask(prompt))
    assert found == (CachedAnswer("42", "p", "m") if hit else None)
    assert judge.asked == asked


async def test_failures_and_slow_lookups_are_misses(monkeypatch):
    cache, _ = make_cache(monkeypatch, "x", timeout=0.01)

    async def broken(_):
        raise OSError("down")

    monkeypatch.setattr(cache, "_candidates", broken)
    assert await cache.find(ask("x")) is None
    monkeypatch.setattr(cache, "_candidates", lambda _: asyncio.sleep(5))
    assert await cache.find(ask("x")) is None
    assert cache._lookups._value == semantic_cache.MAX_LOOKUPS


async def test_a_busy_cache_is_skipped(monkeypatch):
    cache, _ = make_cache(monkeypatch, "x")
    for _ in range(semantic_cache.MAX_LOOKUPS):
        await cache._lookups.acquire()
    assert await cache.find(ask("x")) is None
    cache._lookups.release()
    assert await cache.find(ask("x"))
