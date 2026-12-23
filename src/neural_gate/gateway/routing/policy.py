"""Orders candidate models for a request according to the team's policy."""

import time
from collections.abc import Callable
from dataclasses import dataclass

from neural_gate.common.core.provider_config import ModelSpec, PriceBook, ProviderSpec
from neural_gate.common.schemas.policy import DEFAULT_ROUTE, Strategy, TeamContext

# Typical chat traffic sends about three input tokens per output token.
INPUT_WEIGHT, OUTPUT_WEIGHT = 0.75, 0.25


@dataclass(frozen=True, slots=True)
class Candidate:
    provider: str
    model: ModelSpec


class LatencyTracker:
    """Moving average of observed latency per model.

    An estimate expires after ``max_age`` seconds and falls back to the configured
    value, so one slow period does not exclude a model forever.
    """

    def __init__(
        self, *, alpha: float = 0.3, max_age: float = 120.0, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._alpha = alpha
        self._max_age = max_age
        self._clock = clock
        self._samples: dict[tuple[str, bool], tuple[float, float]] = {}

    def record(self, model: str, stream: bool, latency_ms: float) -> None:
        previous = self._current(model, stream)
        value = latency_ms if previous is None else previous + self._alpha * (latency_ms - previous)
        self._samples[model, stream] = (value, self._clock())

    def estimate(self, spec: ModelSpec, stream: bool) -> float:
        current = self._current(spec.id, stream)
        return float(spec.typical_latency_ms) if current is None else current

    def _current(self, model: str, stream: bool) -> float | None:
        sample = self._samples.get((model, stream))
        if sample is None or self._clock() - sample[1] > self._max_age:
            return None
        return sample[0]


class Router:
    """Chooses the order in which models are tried."""

    def __init__(self, providers: list[ProviderSpec], prices: PriceBook, latency: LatencyTracker) -> None:
        self.candidates = [Candidate(p.name, m) for p in providers for m in p.models]
        self._prices = prices
        self._latency = latency

    def plan(self, requested_model: str, team: TeamContext, stream: bool) -> tuple[Strategy, list[Candidate]]:
        """Return the strategy used and every candidate, best first.

        A known model is tried first and the rest are fallbacks. Any other name is
        treated as a route name and uses the team's policy for it.
        """
        pinned = [c for c in self.candidates if c.model.id == requested_model]
        strategy = team.strategy_for(DEFAULT_ROUTE if pinned else requested_model)
        ranked = sorted(self.candidates, key=lambda c: self._rank(c, strategy, stream))
        return strategy, pinned + [c for c in ranked if c not in pinned]

    def cheapest(self) -> list[Candidate]:
        """Every candidate, lowest price first."""
        return sorted(self.candidates, key=lambda c: self._rank(c, Strategy.CHEAPEST, False))

    def _rank(self, candidate: Candidate, strategy: Strategy, stream: bool) -> float:
        if strategy is Strategy.BEST_QUALITY:
            return -candidate.model.quality
        if strategy is Strategy.FASTEST:
            return self._latency.estimate(candidate.model, stream)
        price = self._prices.models[candidate.model.id]
        return INPUT_WEIGHT * price.input + OUTPUT_WEIGHT * price.output
