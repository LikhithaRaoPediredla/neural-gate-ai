"""Adapters against fake HTTP servers."""

import json

import anthropic
import httpx
import pytest

from neural_gate.common.core.provider_config import ModelSpec
from neural_gate.gateway.providers import anthropic as anthropic_adapter
from neural_gate.gateway.providers.anthropic import AnthropicProvider
from neural_gate.gateway.providers.base import ProviderError
from neural_gate.gateway.providers.openai_compatible import OpenAICompatibleProvider, build_payload

MODEL = ModelSpec(id="m", quality=1, typical_latency_ms=1)
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_order",
            "description": "Look up an order",
            "parameters": {"type": "object", "properties": {"id": {"type": "string"}}},
        },
    }
]
TOOL_CONVERSATION = [
    {"role": "system", "content": "Be brief."},
    {"role": "user", "content": "Compare orders 1 and 2"},
    {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "get_order", "arguments": '{"id": "1"}'}},
            {"id": "c2", "type": "function", "function": {"name": "get_order", "arguments": '{"id": "2"}'}},
        ],
    },
    {"role": "tool", "tool_call_id": "c1", "content": "paid"},
    {"role": "tool", "tool_call_id": "c2", "content": "refunded"},
]


def sse(*events: dict) -> str:
    return "".join(f"event: {e.get('type', 'message')}\ndata: {json.dumps(e)}\n\n" for e in events)


async def collect(stream):
    return [event async for event in stream]


def compatible(handler) -> OpenAICompatibleProvider:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OpenAICompatibleProvider("groq", "https://x.test/v1/", "secret", client)


async def test_compatible_completion_with_tool_calls(make_request):
    seen = {}

    def handler(request):
        seen.update(url=str(request.url), auth=request.headers["authorization"])
        call = {"id": "c", "type": "function", "function": {"name": "f", "arguments": "{}"}, "extra": 1}
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": None, "tool_calls": [call]}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 18},
            },
        )

    result = await compatible(handler).complete(make_request(tools=TOOLS), MODEL)
    assert seen == {"url": "https://x.test/v1/chat/completions", "auth": "Bearer secret"}
    assert result.finish_reason == "tool_calls"
    assert "extra" not in result.message["tool_calls"][0]
    assert (result.usage.prompt_tokens, result.usage.completion_tokens) == (10, 8)


async def test_compatible_stream(make_request):
    def handler(request):
        assert json.loads(request.content)["stream_options"] == {"include_usage": True}
        call = {"id": "c", "function": {"name": "f", "arguments": "{}"}}
        chunks = [
            {"choices": [{"delta": {"role": "assistant", "reasoning": "hmm"}}]},
            {"choices": [{"delta": {"content": "Hi"}}]},
            {"choices": [{"delta": {"tool_calls": [call]}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 4, "completion_tokens": 2}},
        ]
        return httpx.Response(200, text=sse(*chunks) + "data: [DONE]\n\n")

    events = await collect(compatible(handler).stream(make_request(), MODEL))
    assert events[0].delta == {"content": "Hi"}
    assert events[1].delta["tool_calls"][0]["index"] == 0
    assert events[2].finish_reason == "tool_calls"
    assert events[3].usage.prompt_tokens == 4


async def test_compatible_errors(make_request):
    limited = compatible(
        lambda _: httpx.Response(429, headers={"retry-after": "7"}, json=[{"error": {"message": "slow"}}])
    )
    with pytest.raises(ProviderError, match="slow") as error:
        await limited.complete(make_request(), MODEL)
    assert (error.value.status, error.value.retry_after) == (429, 7.0)

    def refuse(_):
        raise httpx.ConnectError("no route")

    with pytest.raises(ProviderError) as error:
        await collect(compatible(refuse).stream(make_request(), MODEL))
    assert error.value.status == 503

    def slow(_):
        raise httpx.ReadTimeout("slow")

    with pytest.raises(ProviderError) as error:
        await compatible(slow).complete(make_request(), MODEL)
    assert error.value.timed_out


async def test_compatible_truncated_stream_is_an_error(make_request):
    chunk = {"choices": [{"delta": {"content": "Hi"}}]}
    provider = compatible(lambda _: httpx.Response(200, text=sse(chunk)))
    with pytest.raises(ProviderError, match="ended the stream early"):
        await collect(provider.stream(make_request(), MODEL))


def test_compatible_payload_forwards_only_known_fields(make_request):
    message = {"role": "developer", "content": "x", "annotations": []}
    request = make_request(
        messages=[message], user="u", logit_bias={}, max_completion_tokens=9, temperature=0
    )
    assert build_payload(request, MODEL, stream=False) == {
        "model": "m",
        "messages": [{"role": "system", "content": "x"}],
        "temperature": 0,
        "max_tokens": 9,
    }


def test_anthropic_payload_translates_a_tool_conversation(make_request):
    request = make_request(
        messages=TOOL_CONVERSATION, tools=TOOLS, tool_choice="required", temperature=0.2, stop="END"
    )
    payload = anthropic_adapter.build_payload(request, MODEL, 4096)
    assert payload["system"] == "Be brief."
    assert payload["max_tokens"] == 4096
    assert payload["stop_sequences"] == ["END"]
    assert payload["tool_choice"] == {"type": "any"}
    assert payload["tools"][0]["input_schema"]["type"] == "object"
    assert "temperature" not in payload
    assert [m["role"] for m in payload["messages"]] == ["user", "assistant", "user"]
    assert payload["messages"][1]["content"][0] == {
        "type": "tool_use",
        "id": "c1",
        "name": "get_order",
        "input": {"id": "1"},
    }
    assert [b["tool_use_id"] for b in payload["messages"][2]["content"]] == ["c1", "c2"]


def test_anthropic_models_that_cannot_force_tools_are_instructed(make_request):
    model = ModelSpec(id="m", quality=1, typical_latency_ms=1, forced_tool_choice=False, min_max_tokens=2048)
    choice = {"type": "function", "function": {"name": "get_order"}}
    request = make_request(tools=TOOLS, tool_choice=choice, parallel_tool_calls=False, max_tokens=10)
    payload = anthropic_adapter.build_payload(request, model, 4096)
    assert payload["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert "get_order" in payload["system"]
    assert payload["max_tokens"] == 2048


def test_anthropic_images_and_json_format(make_request):
    parts = [
        {"type": "text", "text": "What is this?"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
    ]
    schema = {"type": "object", "required": ["ok"]}
    request = make_request(
        messages=[{"role": "user", "content": parts}],
        response_format={"type": "json_schema", "json_schema": {"name": "x", "schema": schema}},
    )
    payload = anthropic_adapter.build_payload(request, MODEL, 100)
    source = payload["messages"][0]["content"][1]["source"]
    assert source == {"type": "base64", "media_type": "image/png", "data": "QUJD"}
    assert json.dumps(schema) in payload["system"]


@pytest.fixture
def anthropic_provider():
    """The real SDK client, with its HTTP transport replaced."""
    import httpx2

    def _make(handler) -> AnthropicProvider:
        http = anthropic.DefaultAsyncHttpxClient(transport=httpx2.MockTransport(handler))
        client = anthropic.AsyncAnthropic(api_key="k", max_retries=0, http_client=http)
        return AnthropicProvider(
            "anthropic",
            "k",
            default_max_tokens=100,
            timeout_seconds=5,
            connect_timeout_seconds=1,
            client=client,
        )

    return _make


USAGE = {
    "input_tokens": 10,
    "output_tokens": 1,
    "cache_read_input_tokens": 5,
    "cache_creation_input_tokens": 0,
}


async def test_anthropic_completion(anthropic_provider, make_request):
    import httpx2

    content = [
        {"type": "text", "text": "Checking."},
        {"type": "tool_use", "id": "t1", "name": "get_order", "input": {"id": "1"}},
    ]
    body = {
        "id": "msg",
        "type": "message",
        "role": "assistant",
        "model": "m",
        "content": content,
        "stop_reason": "tool_use",
        "stop_sequence": None,
        "usage": USAGE,
    }
    provider = anthropic_provider(lambda _: httpx2.Response(200, json=body))
    result = await provider.complete(make_request(tools=TOOLS), MODEL)
    assert result.finish_reason == "tool_calls"
    assert result.message["content"] == "Checking."
    assert json.loads(result.message["tool_calls"][0]["function"]["arguments"]) == {"id": "1"}
    assert (result.usage.prompt_tokens, result.usage.completion_tokens) == (15, 1)


async def test_anthropic_stream(anthropic_provider, make_request):
    import httpx2

    start = {"id": "msg", "type": "message", "role": "assistant", "model": "m", "content": []}
    tool = {"type": "tool_use", "id": "t1", "name": "get_order", "input": {}}
    events = [
        {
            "type": "message_start",
            "message": {**start, "stop_reason": None, "stop_sequence": None, "usage": USAGE},
        },
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hi"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "content_block_start", "index": 1, "content_block": tool},
        {
            "type": "content_block_delta",
            "index": 1,
            "delta": {"type": "input_json_delta", "partial_json": '{"id": "1"}'},
        },
        {"type": "content_block_stop", "index": 1},
        {
            "type": "message_delta",
            "delta": {"stop_reason": "tool_use", "stop_sequence": None},
            "usage": {"output_tokens": 9},
        },
        {"type": "message_stop"},
    ]
    headers = {"content-type": "text/event-stream"}
    provider = anthropic_provider(lambda _: httpx2.Response(200, text=sse(*events), headers=headers))
    result = await collect(provider.stream(make_request(tools=TOOLS), MODEL))
    assert result[0].delta == {"content": "Hi"}
    assert result[1].delta["tool_calls"][0]["function"]["name"] == "get_order"
    assert result[2].delta["tool_calls"][0] == {"index": 0, "function": {"arguments": '{"id": "1"}'}}
    assert result[3].finish_reason == "tool_calls"
    assert (result[3].usage.prompt_tokens, result[3].usage.completion_tokens) == (15, 9)


@pytest.mark.parametrize("status", [401, 429, 529])
async def test_anthropic_errors_keep_their_status(anthropic_provider, make_request, status):
    import httpx2

    body = {"type": "error", "error": {"type": "x", "message": "nope"}}
    provider = anthropic_provider(lambda _: httpx2.Response(status, json=body, headers={"retry-after": "3"}))
    with pytest.raises(ProviderError, match="nope") as error:
        await collect(provider.stream(make_request(), MODEL))
    assert (error.value.status, error.value.retry_after) == (status, 3.0)


def test_thought_signatures_go_only_to_models_that_need_them(make_request):
    call = {"id": "c", "type": "function", "function": {"name": "f", "arguments": "{}"}}
    signed = {**call, "extra_content": {"google": {"thought_signature": "abc"}}}

    def sent(tool_call: dict, needs_signatures: bool) -> dict:
        model = MODEL.model_copy(update={"thought_signatures": needs_signatures})
        messages = [{"role": "assistant", "tool_calls": [tool_call]}]
        payload = build_payload(make_request(messages=messages), model, stream=False)
        return payload["messages"][0]["tool_calls"][0]

    assert sent(signed, True) == signed
    assert sent(signed, False) == call
    assert "skip" in sent(call, True)["extra_content"]["google"]["thought_signature"]
