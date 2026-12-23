"""Adapter for Anthropic's Messages API, using the official SDK."""

import json
from collections.abc import AsyncGenerator
from typing import Any

import anthropic

from neural_gate.common.core.provider_config import ModelSpec
from neural_gate.common.schemas.openai import (
    ChatCompletionRequest,
    ChatMessage,
    CompletionResult,
    StreamEvent,
    Usage,
)
from neural_gate.gateway.providers.base import LLMProvider, ProviderError, parse_retry_after

_FINISH_REASONS = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "tool_use": "tool_calls",
    "refusal": "content_filter",
}


class AnthropicProvider(LLMProvider):
    """One SDK client per process, so its connection pool is shared by all requests."""

    def __init__(
        self,
        name: str,
        api_key: str,
        *,
        default_max_tokens: int,
        timeout_seconds: float,
        connect_timeout_seconds: float,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        super().__init__(name)
        self._default_max_tokens = default_max_tokens
        self._client = client or anthropic.AsyncAnthropic(
            api_key=api_key,
            max_retries=0,  # the executor owns retries
            timeout=anthropic.Timeout(timeout_seconds, connect=connect_timeout_seconds),
        )

    async def complete(self, request: ChatCompletionRequest, model: ModelSpec) -> CompletionResult:
        payload = build_payload(request, model, self._default_max_tokens)
        try:
            response = await self._client.messages.create(**payload)
        except anthropic.APIError as exc:
            raise self._error(exc) from exc

        text = "".join(block.text for block in response.content if block.type == "text")
        message: dict[str, Any] = {"role": "assistant", "content": text or None}
        calls = [
            {
                "id": block.id,
                "type": "function",
                "function": {"name": block.name, "arguments": json.dumps(block.input)},
            }
            for block in response.content
            if block.type == "tool_use"
        ]
        if calls:
            message["tool_calls"] = calls
        usage = Usage(_input_tokens(response.usage), response.usage.output_tokens)
        return CompletionResult(message, _finish_reason(response.stop_reason), usage)

    async def stream(
        self, request: ChatCompletionRequest, model: ModelSpec
    ) -> AsyncGenerator[StreamEvent, None]:
        payload = build_payload(request, model, self._default_max_tokens)
        usage = Usage()
        tool_index = -1
        finished = False
        try:
            async with await self._client.messages.create(**payload, stream=True) as events:
                async for event in events:
                    if event.type == "message_start":
                        usage.prompt_tokens = _input_tokens(event.message.usage)
                    elif event.type == "content_block_start" and event.content_block.type == "tool_use":
                        tool_index += 1
                        yield _tool_delta(
                            tool_index,
                            id=event.content_block.id,
                            type="function",
                            function={"name": event.content_block.name, "arguments": ""},
                        )
                    elif event.type == "content_block_delta" and event.delta.type == "text_delta":
                        if event.delta.text:
                            yield StreamEvent(delta={"content": event.delta.text})
                    elif event.type == "content_block_delta" and event.delta.type == "input_json_delta":
                        if event.delta.partial_json:
                            yield _tool_delta(tool_index, function={"arguments": event.delta.partial_json})
                    elif event.type == "message_delta":
                        finished = True
                        usage.completion_tokens = event.usage.output_tokens
                        yield StreamEvent(finish_reason=_finish_reason(event.delta.stop_reason), usage=usage)
        except anthropic.APIError as exc:
            raise self._error(exc) from exc
        if not finished:
            raise ProviderError(f"{self.name} ended the stream early", status=502)

    async def close(self) -> None:
        await self._client.close()

    def _error(self, exc: anthropic.APIError) -> ProviderError:
        if isinstance(exc, anthropic.APITimeoutError):
            return ProviderError(f"{self.name} timed out", status=504, timed_out=True)
        if isinstance(exc, anthropic.APIStatusError):
            # An error inside a stream arrives on a response that already said 200.
            status = exc.status_code if exc.status_code >= 400 else 502
            return ProviderError(
                f"{self.name} returned HTTP {status}: {exc.message[:300]}",
                status=status,
                retry_after=parse_retry_after(exc.response.headers.get("retry-after")),
            )
        return ProviderError(f"{self.name} connection failed: {type(exc).__name__}", status=503)


def build_payload(
    request: ChatCompletionRequest, model: ModelSpec, default_max_tokens: int
) -> dict[str, Any]:
    """Translate an OpenAI request.

    ``temperature`` and ``top_p`` are dropped because the API rejects them.
    """
    system, messages = _split_messages(request.messages)
    if request.response_format and request.response_format.get("type") != "text":
        system.append(_json_instruction(request.response_format))

    payload: dict[str, Any] = {
        "model": model.id,
        "max_tokens": max(request.output_limit or default_max_tokens, model.min_max_tokens),
        "messages": messages,
        **model.params,
    }
    if request.tools:
        payload["tools"] = [_tool(tool) for tool in request.tools]
        choice, instruction = _tool_choice(request, model)
        if choice:
            payload["tool_choice"] = choice
        if instruction:
            system.append(instruction)
    if system:
        payload["system"] = "\n\n".join(system)
    if request.stop:
        payload["stop_sequences"] = [request.stop] if isinstance(request.stop, str) else request.stop
    return payload


def _split_messages(messages: list[ChatMessage]) -> tuple[list[str], list[dict[str, Any]]]:
    """System messages move to the top level; tool results become user content."""
    system: list[str] = []
    result: list[dict[str, Any]] = []
    for message in messages:
        if message.role in ("system", "developer"):
            system.append(_plain_text(message.content))
            continue
        if message.role == "tool":
            role = "user"
            blocks: list[dict[str, Any]] = [
                {
                    "type": "tool_result",
                    "tool_use_id": message.tool_call_id,
                    "content": _plain_text(message.content),
                }
            ]
        else:
            role = message.role
            blocks = _content_blocks(message.content)
            blocks += [_tool_use(call) for call in message.tool_calls or []]
        if not blocks:
            continue
        # Results of parallel tool calls must arrive together in one user message.
        if result and result[-1]["role"] == role:
            result[-1]["content"].extend(blocks)
        else:
            result.append({"role": role, "content": blocks})
    return system, result


def _plain_text(content: str | list[dict[str, Any]] | None) -> str:
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content)
    return content or ""


def _content_blocks(content: str | list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if isinstance(content, str) or content is None:
        return [{"type": "text", "text": content}] if content else []
    return [_content_part(part) for part in content]


def _content_part(part: dict[str, Any]) -> dict[str, Any]:
    if part.get("type") == "text":
        return {"type": "text", "text": part["text"]}
    if part.get("type") == "image_url":
        url = part["image_url"]["url"]
        if url.startswith("data:"):
            header, _, data = url.partition(",")
            media_type = header.removeprefix("data:").removesuffix(";base64")
            return {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": data}}
        return {"type": "image", "source": {"type": "url", "url": url}}
    raise ProviderError(f"Unsupported content type '{part.get('type')}'", status=400)


def _tool_use(call: dict[str, Any]) -> dict[str, Any]:
    function = call["function"]
    try:
        arguments = json.loads(function.get("arguments") or "{}")
    except ValueError as exc:
        raise ProviderError("Tool call arguments are not valid JSON", status=400) from exc
    return {"type": "tool_use", "id": call["id"], "name": function["name"], "input": arguments}


def _tool(tool: dict[str, Any]) -> dict[str, Any]:
    function = tool["function"]
    result = {
        "name": function["name"],
        "input_schema": function.get("parameters") or {"type": "object", "properties": {}},
    }
    if function.get("description"):
        result["description"] = function["description"]
    return result


def _tool_choice(
    request: ChatCompletionRequest, model: ModelSpec
) -> tuple[dict[str, Any] | None, str | None]:
    """Return the tool choice, plus an instruction for models that cannot be forced."""
    requested = request.tool_choice
    instruction = None
    choice: dict[str, Any] | None = None
    if requested == "none":
        return {"type": "none"}, None
    if requested == "required" or isinstance(requested, dict):
        name = requested["function"]["name"] if isinstance(requested, dict) else None
        if model.forced_tool_choice:
            choice = {"type": "tool", "name": name} if name else {"type": "any"}
        else:
            choice = {"type": "auto"}
            instruction = (
                f"You must respond by calling the tool '{name}'."
                if name
                else ("You must respond by calling one of the available tools.")
            )
    if request.parallel_tool_calls is False:
        choice = {**(choice or {"type": "auto"}), "disable_parallel_tool_use": True}
    return choice, instruction


def _json_instruction(response_format: dict[str, Any]) -> str:
    instruction = "Respond with a single valid JSON value and nothing else: no prose and no code fences."
    schema = (response_format.get("json_schema") or {}).get("schema")
    return f"{instruction} It must match this JSON schema:\n{json.dumps(schema)}" if schema else instruction


def _tool_delta(index: int, **fields: Any) -> StreamEvent:
    return StreamEvent(delta={"tool_calls": [{"index": index, **fields}]})


def _finish_reason(stop_reason: str | None) -> str:
    return _FINISH_REASONS.get(stop_reason or "", "stop")


def _input_tokens(usage: Any) -> int:
    return (
        usage.input_tokens + (usage.cache_creation_input_tokens or 0) + (usage.cache_read_input_tokens or 0)
    )
