"""In-memory stand-ins for Redis and providers."""

import asyncio
from typing import Any

from neural_gate.common.schemas.openai import CompletionResult, StreamEvent, Usage
from neural_gate.gateway.providers.base import LLMProvider, ProviderError
from neural_gate.gateway.routing import resilience


class FakeRedis:
    """Runs the breaker scripts in Python. The Lua itself is covered by tests/contract/test_breaker.py."""

    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, Any]] = {}

    async def eval(self, script: str, _: int, key: str, *args: float) -> str:
        state = self.hashes.get(key, {}).get("state", "closed")
        entry = self.hashes.setdefault(key, {"failures": 0})
        if script == resilience._ALLOW:
            now, recovery, lease = args
            if state == "closed":
                return "allowed"
            if state == "open" and now - entry["opened_at"] < recovery:
                return "rejected"
            if state == "half_open" and now < entry["probe_until"]:
                return "rejected"
            entry.update(state="half_open", probe_until=now + lease)
            return "probe"
        if script == resilience._SUCCESS:
            if state != "open":
                del self.hashes[key]
            return state
        if script == resilience._FAILURE:
            now, threshold, _ttl = args
            if state == "open":
                return "unchanged"
            entry["failures"] += 1
            if state == "half_open" or entry["failures"] >= threshold:
                entry.update(state="open", opened_at=now)
                return "opened"
            return "unchanged"
        entry["probe_until"] = 0
        return "ok"


class ScriptedProvider(LLMProvider):
    """Plays back outcomes: an exception to raise, or a string to answer. The last one repeats."""

    def __init__(self, name: str, *outcomes: Any, fail_after_first: ProviderError | None = None, hang=False):
        super().__init__(name)
        self.outcomes = list(outcomes) or [f"hello from {name}"]
        self.fail_after_first = fail_after_first
        self.hang = hang
        self.calls = 0
        self.requests: list[Any] = []
        self.closed_streams = 0

    def _next(self) -> str:
        self.calls += 1
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def complete(self, request, model) -> CompletionResult:
        self.requests.append(request)
        text = self._next()
        if self.hang:
            await asyncio.sleep(60)
        return CompletionResult({"role": "assistant", "content": text}, "stop", Usage(10, 5))

    async def stream(self, request, model):
        self.requests.append(request)
        try:
            text = self._next()
            if self.hang:
                await asyncio.sleep(60)
            for word in text.split():
                yield StreamEvent(delta={"content": word})
                if self.fail_after_first:
                    raise self.fail_after_first
            yield StreamEvent(finish_reason="stop", usage=Usage(10, 5))
        finally:
            self.closed_streams += 1
