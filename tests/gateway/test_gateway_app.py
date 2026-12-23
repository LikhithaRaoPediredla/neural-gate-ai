"""The gateway app end to end, with fake providers and Redis."""

import asyncio
import json

import pytest
from httpx import ASGITransport, AsyncClient

from neural_gate.common.core.config import Settings
from neural_gate.common.schemas.trace import RequestTrace
from neural_gate.gateway import pipeline as pipeline_module
from neural_gate.gateway.auth import Authenticator
from neural_gate.gateway.cache.semantic_cache import CachedAnswer
from neural_gate.gateway.errors import GatewayError
from neural_gate.gateway.guardrails.topics import TopicGuard
from neural_gate.gateway.limits.budget import Reservation
from neural_gate.gateway.limits.rate_limit import RateLimitStatus
from neural_gate.gateway.main import create_app
from neural_gate.gateway.pipeline import ChatPipeline
from neural_gate.gateway.prompts import LoadedPrompt, PromptStore
from neural_gate.gateway.providers.base import ProviderError
from neural_gate.gateway.routing.executor import Executor
from neural_gate.gateway.routing.policy import LatencyTracker, Router
from tests.gateway.fakes import FakeRedis, ScriptedProvider

BODY = {"model": "auto", "messages": [{"role": "user", "content": "Hello there"}]}
AUTH = {"Authorization": "Bearer good"}


def unavailable() -> ProviderError:
    return ProviderError("down", status=503)


class Recorder:
    """Stands in for the trace exporter."""

    def __init__(self) -> None:
        self.traces: list[RequestTrace] = []

    def submit(self, trace: RequestTrace) -> None:
        self.traces.append(trace)


class FakeBudget:
    def __init__(self) -> None:
        self.settled: list[tuple] = []
        self.error: GatewayError | None = None

    async def reserve(self, team, estimate, cost) -> Reservation:
        if self.error:
            raise self.error
        return Reservation(team.team_id, "2026-12", "held")

    async def settle(self, reservation, usage, cost) -> None:
        self.settled.append((reservation.member, usage, cost))


class FakeLimiter:
    def __init__(self) -> None:
        self.result: RateLimitStatus | None = None

    async def check(self, team) -> RateLimitStatus | None:
        return self.result


@pytest.fixture
def recorder():
    return Recorder()


@pytest.fixture
def traces(recorder):
    return recorder.traces


@pytest.fixture
def budget():
    return FakeBudget()


@pytest.fixture
def limiter():
    return FakeLimiter()


async def load_prompt(team_id, name, version) -> LoadedPrompt | None:
    if name != "greet":
        return None
    return LoadedPrompt(version or 2, [{"role": "system", "content": "Greet {{ who }}"}])


class FakeCache:
    def __init__(self) -> None:
        self.answers: dict[str, CachedAnswer] = {}

    async def find(self, key):
        return self.answers.get(key.prompt)

    async def save(self, key, answer) -> None:
        self.answers[key.prompt] = answer


@pytest.fixture
def cache():
    return FakeCache()


@pytest.fixture
def make_client(specs, prices, team, monkeypatch, recorder, budget, limiter, cache):
    monkeypatch.setattr(pipeline_module, "cost_micro_inr", lambda *_: 7)

    def _make(**overrides) -> tuple[AsyncClient, dict[str, ScriptedProvider]]:
        providers = {s.name: overrides.pop(s.name, ScriptedProvider(s.name)) for s in specs}
        defaults = {"retry_base_delay_seconds": 0, "breaker_failure_threshold": 3}
        settings = Settings(_env_file=None, **{**defaults, **overrides})
        latency = LatencyTracker()

        async def loader(_):
            return team

        app = create_app()
        app.state.authenticator = Authenticator(loader)
        app.state.router = Router(specs, prices, latency)
        app.state.pipeline = ChatPipeline(
            app.state.router,
            Executor(providers, FakeRedis(), latency, settings),
            limiter,
            budget,
            recorder,
            PromptStore(load_prompt),
            TopicGuard(None, None),
            cache,
        )
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://test", headers=AUTH), providers

    return _make


def sse(text: str) -> list:
    data = [line[6:] for line in text.splitlines() if line.startswith("data: ")]
    return [item if item == "[DONE]" else json.loads(item) for item in data]


async def test_completion_shape_and_headers(make_client, traces):
    client, _ = make_client()
    response = await client.post("/v1/chat/completions", json=BODY)
    body = response.json()
    assert response.status_code == 200
    assert body["object"] == "chat.completion"
    assert body["model"] == "alpha-model"
    assert body["choices"][0]["message"]["content"] == "hello from alpha"
    assert body["usage"] == {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}
    assert response.headers["x-tomato-provider"] == "alpha"
    assert response.headers["x-tomato-fallback"] == "false"
    assert traces[0].cost_micro_inr == 7
    assert traces[0].request_id


async def test_stream_order_and_optional_usage(make_client, traces):
    client, _ = make_client()
    client.headers["X-Tomato-Cache"] = "off"
    plain = sse((await client.post("/v1/chat/completions", json={**BODY, "stream": True})).text)
    assert plain[0]["choices"][0]["delta"]["role"] == "assistant"
    text = [e["choices"][0]["delta"].get("content", "") for e in plain[1:-1]]
    assert "".join(text) == "hellofromalpha"
    assert plain[-2]["choices"][0]["finish_reason"] == "stop"
    assert plain[-1] == "[DONE]"

    body = {**BODY, "stream": True, "stream_options": {"include_usage": True}}
    with_usage = sse((await client.post("/v1/chat/completions", json=body)).text)
    assert with_usage[-2]["choices"] == []
    assert with_usage[-2]["usage"]["total_tokens"] == 15
    assert [t.prompt_tokens for t in traces] == [10, 10]


@pytest.mark.parametrize("stream", [False, True])
async def test_falls_back_after_one_retry(make_client, traces, stream):
    client, providers = make_client(alpha=ScriptedProvider("alpha", unavailable()))
    response = await client.post("/v1/chat/completions", json={**BODY, "stream": stream})
    assert response.status_code == 200
    assert response.headers["x-tomato-provider"] == "gamma"
    assert response.headers["x-tomato-fallback"] == "true"
    assert providers["alpha"].calls == 2
    assert [a["provider"] for a in traces[0].attempts] == ["alpha", "gamma"]


async def test_a_brief_failure_is_absorbed_by_the_retry(make_client):
    client, _ = make_client(alpha=ScriptedProvider("alpha", unavailable(), "recovered"))
    response = await client.post("/v1/chat/completions", json=BODY)
    assert response.headers["x-tomato-provider"] == "alpha"


async def test_long_retry_after_skips_the_retry(make_client):
    limited = ProviderError("limited", status=429, retry_after=30)
    client, providers = make_client(alpha=ScriptedProvider("alpha", limited))
    response = await client.post("/v1/chat/completions", json=BODY)
    assert response.headers["x-tomato-provider"] == "gamma"
    assert providers["alpha"].calls == 1


@pytest.mark.parametrize("stream", [False, True])
async def test_timeouts_fall_back_without_retrying(make_client, stream):
    client, providers = make_client(
        alpha=ScriptedProvider("alpha", hang=True),
        provider_total_timeout_seconds=0.05,
        provider_first_token_timeout_seconds=0.05,
    )
    response = await client.post("/v1/chat/completions", json={**BODY, "stream": stream})
    assert response.headers["x-tomato-provider"] == "gamma"
    assert providers["alpha"].calls == 1


async def test_open_breaker_skips_the_provider(make_client, traces):
    client, providers = make_client(alpha=ScriptedProvider("alpha", unavailable()))
    client.headers["X-Tomato-Cache"] = "off"
    for _ in range(4):
        assert (await client.post("/v1/chat/completions", json=BODY)).status_code == 200
    assert providers["alpha"].calls == 6  # three requests of two attempts, then skipped
    assert traces[-1].attempts[0]["outcome"] == "breaker_open"


@pytest.mark.parametrize("name", ["alpha", "beta", "gamma"])
@pytest.mark.parametrize("stream", [False, True])
async def test_requests_succeed_with_any_provider_failed_by_chaos(make_client, name, stream):
    client, providers = make_client()
    headers = {"X-Tomato-Chaos": f"fail-provider={name}"}
    for _ in range(6):
        body = {**BODY, "model": f"{name}-model", "stream": stream}
        response = await client.post("/v1/chat/completions", json=body, headers=headers)
        assert response.status_code == 200
        assert response.headers["x-tomato-provider"] != name
    assert providers[name].calls == 0


async def test_chaos_does_not_open_the_real_breaker(make_client):
    client, _ = make_client()
    for _ in range(5):
        await client.post(
            "/v1/chat/completions", json=BODY, headers={"X-Tomato-Chaos": "fail-provider=alpha"}
        )
    response = await client.post("/v1/chat/completions", json=BODY)
    assert response.headers["x-tomato-provider"] == "alpha"


async def test_open_breakers_never_cause_an_outage_on_their_own(make_client):
    broken = {n: ScriptedProvider(n, *[unavailable()] * 6, "back") for n in ("alpha", "beta", "gamma")}
    client, _ = make_client(**broken)
    for _ in range(3):
        assert (await client.post("/v1/chat/completions", json=BODY)).status_code == 503
    response = await client.post("/v1/chat/completions", json=BODY)
    assert response.status_code == 200
    assert response.json()["choices"][0]["message"]["content"] == "back"


async def test_all_providers_down_gives_a_clear_503(make_client, traces):
    client, _ = make_client(**{n: ScriptedProvider(n, unavailable()) for n in ("alpha", "beta", "gamma")})
    response = await client.post("/v1/chat/completions", json=BODY)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "all_providers_failed"
    assert traces[0].status == "error"


async def test_request_rejected_by_every_provider_is_a_400(make_client):
    bad = ProviderError("bad image", status=400)
    client, providers = make_client(**{n: ScriptedProvider(n, bad) for n in ("alpha", "beta", "gamma")})
    for _ in range(5):
        response = await client.post("/v1/chat/completions", json=BODY)
        assert response.status_code == 400
        assert response.json()["error"]["message"] == "bad image"
    assert providers["alpha"].calls == 5  # never retried, and the breaker stays closed


async def test_interrupted_stream_reports_an_error_without_done(make_client, traces):
    client, providers = make_client(alpha=ScriptedProvider("alpha", fail_after_first=unavailable()))
    events = sse((await client.post("/v1/chat/completions", json={**BODY, "stream": True})).text)
    assert events[-1]["error"]["code"] == "stream_interrupted"
    assert providers["alpha"].closed_streams == 1
    assert traces[0].status == "error"
    assert traces[0].usage_estimated


@pytest.mark.parametrize(
    "body",
    [
        {"messages": BODY["messages"]},
        {"model": "auto", "messages": []},
        {"model": "auto", "messages": [{"role": "alien", "content": "x"}]},
        {**BODY, "n": 2},
    ],
)
async def test_invalid_requests_use_the_openai_error_format(make_client, body):
    client, _ = make_client()
    response = await client.post("/v1/chat/completions", json=body)
    assert response.status_code == 400
    assert response.json()["error"]["type"] == "invalid_request_error"


async def test_missing_key_is_rejected_before_the_body_is_checked(make_client):
    client, _ = make_client()
    response = await client.post("/v1/chat/completions", json={}, headers={"Authorization": ""})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_api_key"


async def test_models_list_includes_auto(make_client):
    client, _ = make_client()
    ids = [m["id"] for m in (await client.get("/v1/models")).json()["data"]]
    assert ids == ["auto", "alpha-model", "beta-model", "gamma-model"]


@pytest.mark.parametrize("stream", [False, True])
async def test_usage_is_charged_once(make_client, budget, stream):
    client, _ = make_client()
    await client.post("/v1/chat/completions", json={**BODY, "stream": stream})
    [(member, usage, cost)] = budget.settled
    assert (member, usage.prompt_tokens, usage.completion_tokens, cost) == ("held", 10, 5, 7)


async def test_failed_requests_release_the_reservation_without_a_charge(make_client, budget):
    client, _ = make_client(**{n: ScriptedProvider(n, unavailable()) for n in ("alpha", "beta", "gamma")})
    await client.post("/v1/chat/completions", json=BODY)
    assert budget.settled == [("held", None, 0)]


async def test_exhausted_budget_never_reaches_a_provider(make_client, budget, traces):
    budget.error = GatewayError(429, "used up", error_type="insufficient_quota", code="budget_exceeded")
    client, providers = make_client()
    response = await client.post("/v1/chat/completions", json=BODY)
    assert response.status_code == 429
    assert sum(p.calls for p in providers.values()) == 0
    assert (traces[0].status, traces[0].error) == ("rejected", "budget_exceeded")
    assert budget.settled == []


async def test_rate_limit_headers(make_client, limiter):
    limiter.result = RateLimitStatus(limit=5, remaining=4)
    client, _ = make_client()
    response = await client.post("/v1/chat/completions", json=BODY)
    assert response.headers["x-ratelimit-remaining-requests"] == "4"


async def test_providers_never_see_personal_data(make_client, traces):
    client, providers = make_client()
    messages = [{"role": "user", "content": "I am a@b.com, call 9876543210"}]
    await client.post(
        "/v1/chat/completions",
        json={"model": "auto", "messages": messages},
        headers={"X-Tomato-Session": "refund-7"},
    )
    assert providers["alpha"].requests[0].messages[0].content == "I am <EMAIL>, call <PHONE>"
    assert traces[0].pii_redacted == 2
    assert traces[0].session_id == "refund-7"


async def test_abandoned_stream_is_charged_and_closed(make_client, budget, traces, make_request, team):
    client, providers = make_client()
    pipeline = client._transport.app.state.pipeline
    response = await pipeline.handle(make_request(stream=True), team, chaos=frozenset(), request_id="r")
    body = response.body_iterator
    await anext(body)
    await anext(body)
    await body.aclose()
    await asyncio.gather(*pipeline._detached)
    assert traces[0].error == "client_disconnected"
    assert traces[0].usage_estimated
    assert len(budget.settled) == 1
    assert providers["alpha"].closed_streams == 1


@pytest.mark.parametrize("stream", [False, True])
async def test_cache_hit_skips_providers_and_costs_nothing(make_client, cache, budget, traces, stream):
    cache.answers["Hello there"] = CachedAnswer("a cached answer " * 5, "beta", "beta-model")
    client, providers = make_client()
    response = await client.post("/v1/chat/completions", json={**BODY, "stream": stream})
    assert response.headers["x-tomato-cache"] == "hit"
    if stream:
        text = "".join(e["choices"][0]["delta"].get("content", "") for e in sse(response.text)[:-1])
    else:
        text = response.json()["choices"][0]["message"]["content"]
    assert text == "a cached answer " * 5
    assert sum(p.calls for p in providers.values()) == 0
    assert traces[0].cache_hit
    assert not traces[0].usage_estimated
    assert [(u.prompt_tokens, u.completion_tokens) for _, u, _ in budget.settled] == [(0, 0)]


@pytest.mark.parametrize("stream", [False, True])
async def test_complete_answers_are_cached(make_client, cache, stream):
    client, _ = make_client()
    await client.post("/v1/chat/completions", json={**BODY, "stream": stream})
    await client._transport.app.state.pipeline.drain()
    expected = "hellofromalpha" if stream else "hello from alpha"
    assert cache.answers["Hello there"] == CachedAnswer(expected, "alpha", "alpha-model")


async def test_interrupted_streams_are_not_cached(make_client, cache):
    broken = ScriptedProvider("alpha", fail_after_first=unavailable())
    client, _ = make_client(alpha=broken)
    await client.post("/v1/chat/completions", json={**BODY, "stream": True})
    await client._transport.app.state.pipeline.drain()
    assert cache.answers == {}


async def test_exhausted_budget_is_refused_even_when_cached(make_client, cache, budget):
    cache.answers["Hello there"] = CachedAnswer("x", "beta", "beta-model")
    budget.error = GatewayError(429, "used up", code="budget_exceeded")
    client, _ = make_client()
    assert (await client.post("/v1/chat/completions", json=BODY)).status_code == 429


JSON_BODY = {**BODY, "response_format": {"type": "json_object"}}


@pytest.mark.parametrize("stream", [False, True])
async def test_invalid_json_is_repaired_once(make_client, traces, budget, stream):
    client, providers = make_client(alpha=ScriptedProvider("alpha", "oops", '```json\n{"a": 1}\n```'))
    body = {**JSON_BODY, "stream": stream, "stream_options": {"include_usage": True}}
    response = await client.post("/v1/chat/completions", json=body)
    if stream:
        events = sse(response.text)
        text = "".join(e["choices"][0]["delta"].get("content", "") for e in events[:-2])
        usage = events[-2]["usage"]
    else:
        text = response.json()["choices"][0]["message"]["content"]
        usage = response.json()["usage"]
    assert text == '{"a": 1}'
    assert usage["total_tokens"] == 30
    assert "not valid JSON" in providers["alpha"].requests[1].messages[-1].content
    assert traces[0].json_repaired
    assert not traces[0].fallback
    [(_, charged, cost)] = budget.settled
    assert (charged.prompt_tokens, charged.completion_tokens, cost) == (20, 10, 14)


async def test_invalid_json_is_never_returned(make_client, traces, budget, cache):
    client, providers = make_client(alpha=ScriptedProvider("alpha", "oops"))
    response = await client.post("/v1/chat/completions", json=JSON_BODY)
    assert response.status_code == 502
    assert response.json()["error"]["code"] == "invalid_json_output"
    assert providers["alpha"].calls == 2
    assert budget.settled[0][1].prompt_tokens == 20
    assert traces[0].status == "error"
    assert cache.answers == {}


async def test_valid_json_needs_no_repair(make_client, traces):
    client, providers = make_client(alpha=ScriptedProvider("alpha", '{"a": 1}'))
    assert (await client.post("/v1/chat/completions", json=JSON_BODY)).status_code == 200
    assert providers["alpha"].calls == 1
    assert not traces[0].json_repaired


async def test_registered_prompt_comes_first_and_is_traced(make_client, traces):
    client, providers = make_client()
    prompt = {"name": "greet", "variables": {"who": "a@b.com"}}
    response = await client.post("/v1/chat/completions", json={**BODY, "prompt": prompt})
    sent = providers["alpha"].requests[0].messages
    assert [(m.role, m.content) for m in sent] == [("system", "Greet <EMAIL>"), ("user", "Hello there")]
    assert response.headers["x-tomato-prompt"] == "greet@2"
    assert (traces[0].prompt_name, traces[0].prompt_version) == ("greet", 2)


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"messages": []}, 400, "invalid_request"),
        ({"prompt": {"name": "greet"}}, 400, "missing_variables"),
        ({"prompt": {"name": "other"}}, 404, "prompt_not_found"),
    ],
)
async def test_unusable_prompts(make_client, body, status, code):
    client, _ = make_client()
    response = await client.post("/v1/chat/completions", json={"model": "auto", **body})
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)
