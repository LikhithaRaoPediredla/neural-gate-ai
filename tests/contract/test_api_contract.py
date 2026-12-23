"""The brief's contract, checked through Caddy with the official OpenAI SDK."""

import os
from concurrent.futures import ThreadPoolExecutor

import httpx
import openai
import pytest

pytestmark = pytest.mark.stack

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8080")
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_order",
            "description": "Look up an order",
            "parameters": {
                "type": "object",
                "properties": {"order_id": {"type": "string"}},
                "required": ["order_id"],
            },
        },
    }
]
USER = [{"role": "user", "content": "Say hello"}]


def create_team(**body) -> str:
    response = httpx.post(f"{BASE_URL}/api/eval/team", json=body or None, timeout=10)
    response.raise_for_status()
    assert set(response.json()) == {"api_key"}
    return response.json()["api_key"]


def providers() -> list[str]:
    return httpx.get(f"{BASE_URL}/api/eval/providers", timeout=10).json()["providers"]


@pytest.fixture
def client() -> openai.OpenAI:
    return openai.OpenAI(base_url=f"{BASE_URL}/v1", api_key=create_team(), max_retries=0, timeout=90)


def test_team_hook_accepts_every_option():
    assert create_team(rpm=5, budget_inr=1.5, blocked_topics=["politics"])


def test_at_least_two_providers():
    assert len(providers()) >= 2


def test_completion(client):
    result = client.chat.completions.create(model="auto", messages=USER)
    assert result.choices[0].message.content
    assert result.choices[0].finish_reason == "stop"
    assert result.usage.total_tokens == result.usage.prompt_tokens + result.usage.completion_tokens > 0


def test_streaming(client):
    stream = client.chat.completions.create(
        model="auto", messages=USER, stream=True, stream_options={"include_usage": True}
    )
    chunks = list(stream)
    assert "".join(c.choices[0].delta.content or "" for c in chunks if c.choices)
    assert chunks[-1].usage.total_tokens > 0


@pytest.mark.parametrize("stream", [False, True])
def test_tool_round_trip(client, stream):
    messages = [{"role": "user", "content": "Use the tool to look up order ORD-1042."}]
    if stream:
        with client.chat.completions.stream(model="auto", messages=messages, tools=TOOLS) as events:
            message = events.get_final_completion().choices[0].message
    else:
        message = (
            client.chat.completions.create(model="auto", messages=messages, tools=TOOLS).choices[0].message
        )
    call = message.tool_calls[0]
    assert call.function.name == "get_order"
    assert "order_id" in call.function.arguments

    messages += [
        message.model_dump(exclude_none=True),
        {"role": "tool", "tool_call_id": call.id, "content": '{"status": "delivered"}'},
    ]
    final = client.chat.completions.create(model="auto", messages=messages, tools=TOOLS)
    assert final.choices[0].message.content


@pytest.mark.parametrize("stream", [False, True])
def test_every_provider_can_fail(client, stream):
    for name in providers():
        for _ in range(3):
            response = client.chat.completions.with_raw_response.create(
                model="auto",
                messages=USER,
                stream=stream,
                extra_headers={"X-Tomato-Chaos": f"fail-provider={name}"},
            )
            assert response.headers["x-tomato-provider"] != name
            if stream:
                assert list(response.parse())


def test_errors_are_typed_for_the_openai_sdk(client):
    with pytest.raises(openai.AuthenticationError):
        client.with_options(api_key="wrong").chat.completions.create(model="auto", messages=USER)
    with pytest.raises(openai.BadRequestError):
        client.chat.completions.create(model="auto", messages=[])


def call(key: str, **body) -> httpx.Response:
    return httpx.post(
        f"{BASE_URL}/v1/chat/completions",
        json={"model": "auto", "messages": USER, **body},
        headers={"Authorization": f"Bearer {key}"},
        timeout=90,
    )


def test_rate_limit_is_exact():
    key = create_team(rpm=3)
    responses = [call(key) for _ in range(5)]
    assert [r.status_code for r in responses] == [200, 200, 200, 429, 429]
    assert responses[-1].json()["error"]["code"] == "rate_limit_exceeded"
    assert 1 <= int(responses[-1].headers["retry-after"]) <= 60


def test_rate_limit_holds_under_concurrency():
    key = create_team(rpm=5)
    with ThreadPoolExecutor(20) as pool:
        codes = list(pool.map(lambda _: call(key).status_code, range(20)))
    assert sorted(codes) == [200] * 5 + [429] * 15


@pytest.mark.parametrize("stream", [False, True])
def test_budget_allows_the_first_request_then_stops(stream):
    key = create_team(budget_inr=0.000001)
    assert call(key, stream=stream).status_code == 200
    refused = call(key, stream=stream)
    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "budget_exceeded"
    assert "₹0.000001 is used up" in refused.json()["error"]["message"]


def test_zero_budget_refuses_everything():
    assert call(create_team(budget_inr=0)).status_code == 429


@pytest.mark.parametrize("stream", [False, True])
def test_json_answers_are_validated_and_repaired(stream):
    schema = {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]}
    wanted = {"type": "json_schema", "json_schema": {"name": "place", "schema": schema}}
    key = create_team()

    def ask(text: str) -> httpx.Response:
        messages = [{"role": "user", "content": text}]
        return call(key, messages=messages, response_format=wanted, stream=stream)

    assert ask("Name a city [break-json]").status_code == 200
    failed = ask("Name a city [always-break-json]")
    assert (failed.status_code, failed.json()["error"]["code"]) == (502, "invalid_json_output")
