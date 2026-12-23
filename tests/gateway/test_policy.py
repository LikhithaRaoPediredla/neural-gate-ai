import pytest

from neural_gate.common.schemas.policy import Strategy
from neural_gate.gateway.routing.chaos import parse_chaos_header
from neural_gate.gateway.routing.policy import LatencyTracker, Router


@pytest.fixture
def latency(clock):
    return LatencyTracker(clock=clock)


@pytest.fixture
def router(specs, prices, latency):
    return Router(specs, prices, latency)


def order(router, team, model="auto", stream=False):
    return [c.provider for c in router.plan(model, team, stream)[1]]


@pytest.mark.parametrize(
    ("strategy", "expected"),
    [
        (Strategy.CHEAPEST, ["alpha", "gamma", "beta"]),
        (Strategy.FASTEST, ["gamma", "beta", "alpha"]),
        (Strategy.BEST_QUALITY, ["beta", "gamma", "alpha"]),
    ],
)
def test_strategies_order_the_candidates(router, team, strategy, expected):
    team.routes = {"default": strategy}
    assert order(router, team) == expected


def test_named_route_overrides_the_default(router, team):
    team.routes = {"default": Strategy.CHEAPEST, "refunds": Strategy.BEST_QUALITY}
    assert order(router, team, "refunds")[0] == "beta"
    assert order(router, team, "unknown")[0] == "alpha"


def test_known_model_goes_first_with_the_rest_as_fallbacks(router, team):
    assert order(router, team, "beta-model") == ["beta", "alpha", "gamma"]


def test_fastest_follows_measured_latency_until_it_expires(router, team, latency, clock):
    team.routes = {"default": Strategy.FASTEST}
    latency.record("gamma-model", False, 5000)
    assert order(router, team)[-1] == "gamma"
    assert order(router, team, stream=True)[0] == "gamma"
    clock.now += 121
    assert order(router, team)[0] == "gamma"


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        (None, set()),
        ("fail-provider=groq", {"groq"}),
        (" Fail-Provider = Groq , fail-provider=gemini", {"groq", "gemini"}),
        ("something-else=groq", set()),
        ("fail-provider=", set()),
    ],
)
def test_chaos_header(header, expected):
    assert parse_chaos_header(header) == expected
