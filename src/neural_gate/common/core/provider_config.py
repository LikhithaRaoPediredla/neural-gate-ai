"""Loads the provider and price catalogues from ``config/``."""

from functools import lru_cache
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from neural_gate.common.core.config import Settings, get_settings


class ModelSpec(BaseModel):
    """One model offered by a provider."""

    id: str
    quality: int
    typical_latency_ms: int
    min_max_tokens: int = 0
    forced_tool_choice: bool = True
    thought_signatures: bool = False
    params: dict[str, Any] = Field(default_factory=dict)


class ProviderSpec(BaseModel):
    """One upstream provider and its models."""

    name: str
    type: Literal["anthropic", "openai_compatible", "mock"]
    base_url: str = ""
    api_key_setting: str = ""
    models: list[ModelSpec]

    def api_key(self, settings: Settings) -> str:
        return getattr(settings, self.api_key_setting) if self.api_key_setting else ""


class ModelPrice(BaseModel):
    """USD per million tokens."""

    input: float
    output: float


class PriceBook(BaseModel):
    inr_per_usd: float
    models: dict[str, ModelPrice]


def _read_yaml(settings: Settings, name: str) -> dict[str, Any]:
    return yaml.safe_load((settings.config_dir / name).read_text(encoding="utf-8"))


def load_enabled_providers(settings: Settings) -> list[ProviderSpec]:
    """Return usable providers in fallback order: mocks when enabled, else those with a key."""
    raw = _read_yaml(settings, "providers.yaml")
    if settings.enable_mock_providers:
        return [ProviderSpec.model_validate(p) for p in raw["mock_providers"]]
    specs = [ProviderSpec.model_validate(p) for p in raw["providers"]]
    return [spec for spec in specs if spec.api_key(settings)]


@lru_cache
def get_price_book() -> PriceBook:
    return PriceBook.model_validate(_read_yaml(get_settings(), "prices.yaml"))
