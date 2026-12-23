"""Builds the enabled provider adapters from configuration."""

from neural_gate.common.core.config import Settings
from neural_gate.common.core.provider_config import ProviderSpec
from neural_gate.gateway.providers.anthropic import AnthropicProvider
from neural_gate.gateway.providers.base import LLMProvider
from neural_gate.gateway.providers.mock import MockProvider
from neural_gate.gateway.providers.openai_compatible import OpenAICompatibleProvider


def build_provider(spec: ProviderSpec, settings: Settings) -> LLMProvider:
    if spec.type == "anthropic":
        return AnthropicProvider(
            spec.name,
            spec.api_key(settings),
            default_max_tokens=settings.default_max_tokens,
            timeout_seconds=settings.provider_total_timeout_seconds,
            connect_timeout_seconds=settings.http_connect_timeout_seconds,
        )
    if spec.type == "openai_compatible":
        return OpenAICompatibleProvider(spec.name, spec.base_url, spec.api_key(settings))
    return MockProvider(
        spec.name,
        first_token_ms=settings.mock_first_token_ms,
        token_interval_ms=settings.mock_token_interval_ms,
    )


def build_providers(specs: list[ProviderSpec], settings: Settings) -> dict[str, LLMProvider]:
    return {spec.name: build_provider(spec, settings) for spec in specs}
