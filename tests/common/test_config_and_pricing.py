import pytest
from pydantic import ValidationError

from neural_gate.common.core.config import Settings
from neural_gate.common.core.provider_config import get_price_book, load_enabled_providers
from neural_gate.common.pricing import cost_micro_inr


def settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


def test_only_providers_with_a_key_are_enabled():
    enabled = load_enabled_providers(settings(gemini_api_key="k", enable_mock_providers=False))
    assert [p.name for p in enabled] == ["gemini"]


def test_mocks_replace_real_providers():
    enabled = load_enabled_providers(settings(gemini_api_key="k", enable_mock_providers=True))
    assert [p.name for p in enabled] == ["mock-a", "mock-b"]


def test_mocks_are_refused_in_production():
    with pytest.raises(ValidationError):
        settings(environment="PROD", enable_mock_providers=True)


def test_every_model_has_a_price():
    keys = {"anthropic_api_key": "k", "gemini_api_key": "k", "groq_api_key": "k"}
    specs = load_enabled_providers(settings(**keys)) + load_enabled_providers(
        settings(enable_mock_providers=True)
    )
    assert {m.id for p in specs for m in p.models} == set(get_price_book().models)


def test_cost_in_micro_rupees(prices):
    # 1,000 x $0.1/M + 200 x $0.5/M = $0.0002 = 0.02 rupees at 100 per dollar
    assert cost_micro_inr("alpha-model", 1000, 200, prices) == 20_000


def test_cost_rounds_up_and_zero_is_free(prices):
    prices.inr_per_usd = 1
    assert cost_micro_inr("alpha-model", 1, 0, prices) == 1
    assert cost_micro_inr("alpha-model", 0, 0, prices) == 0
