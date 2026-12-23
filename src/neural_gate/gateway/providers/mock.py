"""A provider that needs no network, for tests, CI and load tests."""

import asyncio
import json
from collections.abc import AsyncGenerator
from typing import Any

from neural_gate.common.core.provider_config import ModelSpec
from neural_gate.common.schemas.openai import ChatCompletionRequest, CompletionResult, StreamEvent, Usage
from neural_gate.gateway.providers.base import LLMProvider

_SAMPLE_VALUES: dict[str, Any] = {
    "string": "sample",
    "integer": 1,
    "number": 1.0,
    "boolean": True,
    "array": [],
    "object": {},
}


class MockProvider(LLMProvider):
    """Echoes the last user message, or calls the first tool until it sees a tool result.

    When JSON is requested it returns a sample that fits the schema. A prompt containing
    ``[break-json]`` gets an invalid first answer, and ``[always-break-json]`` only invalid ones.
    """

    def __init__(self, name: str, *, first_token_ms: int = 0, token_interval_ms: int = 0) -> None:
        super().__init__(name)
        self._first_token = first_token_ms / 1000
        self._interval = token_interval_ms / 1000

    async def complete(self, request: ChatCompletionRequest, model: ModelSpec) -> CompletionResult:
        await asyncio.sleep(self._first_token)
        call = _tool_call(request)
        if call:
            message = {"role": "assistant", "content": None, "tool_calls": [call]}
            return CompletionResult(message, "tool_calls", _usage(request, call["function"]["arguments"]))
        text = _reply(request, model)
        return CompletionResult({"role": "assistant", "content": text}, "stop", _usage(request, text))

    async def stream(
        self, request: ChatCompletionRequest, model: ModelSpec
    ) -> AsyncGenerator[StreamEvent, None]:
        await asyncio.sleep(self._first_token)
        call = _tool_call(request)
        if call:
            arguments = call["function"]["arguments"]
            opening = {**call, "index": 0, "function": {**call["function"], "arguments": ""}}
            yield StreamEvent(delta={"tool_calls": [opening]})
            yield StreamEvent(delta={"tool_calls": [{"index": 0, "function": {"arguments": arguments}}]})
            yield StreamEvent(finish_reason="tool_calls", usage=_usage(request, arguments))
            return
        text = _reply(request, model)
        for word in text.split(" "):
            yield StreamEvent(delta={"content": f"{word} "})
            await asyncio.sleep(self._interval)
        yield StreamEvent(finish_reason="stop", usage=_usage(request, text))


def _reply(request: ChatCompletionRequest, model: ModelSpec) -> str:
    wanted = request.response_format or {}
    if wanted.get("type") in ("json_object", "json_schema"):
        prompts = [_text(m.content) for m in request.messages]
        if "[always-break-json]" in " ".join(prompts) or "[break-json]" in prompts[-1]:
            return "Sorry, here is no JSON."
        return json.dumps(_sample((wanted.get("json_schema") or {}).get("schema") or {}))
    return f"[{model.id}] {_text(request.messages[-1].content)}"


def _sample(schema: dict[str, Any]) -> Any:
    if schema.get("enum"):
        return schema["enum"][0]
    if "properties" in schema:
        return {name: _sample(part) for name, part in schema["properties"].items()}
    return _SAMPLE_VALUES.get(schema.get("type", "object"), "sample")


def _text(content: Any) -> str:
    if isinstance(content, list):
        return " ".join(part.get("text", "") for part in content)
    return content or ""


def _tool_call(request: ChatCompletionRequest) -> dict[str, Any] | None:
    if not request.tools or request.tool_choice == "none" or request.messages[-1].role == "tool":
        return None
    function = request.tools[0]["function"]
    schema = function.get("parameters") or {}
    properties = schema.get("properties") or {}
    arguments = {
        name: _SAMPLE_VALUES.get(properties.get(name, {}).get("type"), "sample")
        for name in schema.get("required") or []
    }
    return {
        "id": "call_mock_1",
        "type": "function",
        "function": {"name": function["name"], "arguments": json.dumps(arguments)},
    }


def _usage(request: ChatCompletionRequest, output: str) -> Usage:
    words = sum(len(_text(m.content).split()) for m in request.messages)
    return Usage(words, len(output.split()))
