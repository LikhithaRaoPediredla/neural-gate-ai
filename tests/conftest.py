"""Shared fixtures."""

import pytest

from neural_gate.common.core.provider_config import ModelPrice, ModelSpec, PriceBook, ProviderSpec
from neural_gate.common.schemas.openai import ChatCompletionRequest
from neural_gate.common.schemas.policy import TeamContext


class Clock:
    """A clock that tests move by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def team() -> TeamContext:
    return TeamContext(team_id=1, team_name="support", key_id=1)


@pytest.fixture
def specs() -> list[ProviderSpec]:
    def spec(name: str, quality: int, latency: int) -> ProviderSpec:
        model = ModelSpec(id=f"{name}-model", quality=quality, typical_latency_ms=latency)
        return ProviderSpec(name=name, type="mock", models=[model])

    return [spec("alpha", 50, 900), spec("beta", 95, 500), spec("gamma", 70, 100)]


@pytest.fixture
def prices() -> PriceBook:
    return PriceBook(
        inr_per_usd=100,
        models={
            "alpha-model": ModelPrice(input=0.1, output=0.5),
            "beta-model": ModelPrice(input=2, output=10),
            "gamma-model": ModelPrice(input=0.3, output=0.7),
        },
    )


@pytest.fixture
def make_request():
    def _make(**fields) -> ChatCompletionRequest:
        fields.setdefault("model", "auto")
        fields.setdefault("messages", [{"role": "user", "content": "Hello there"}])
        return ChatCompletionRequest.model_validate(fields)

    return _make
