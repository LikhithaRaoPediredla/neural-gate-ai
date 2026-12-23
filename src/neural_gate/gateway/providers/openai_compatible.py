"""Adapter for providers with an OpenAI-compatible endpoint (Gemini, Groq)."""

import json
from collections.abc import AsyncGenerator
from typing import Any

import httpx

from neural_gate.common.core.provider_config import ModelSpec
from neural_gate.common.schemas.openai import (
    ChatCompletionRequest,
    ChatMessage,
    CompletionResult,
    StreamEvent,
    Usage,
)
from neural_gate.gateway.providers.base import LLMProvider, ProviderError, parse_retry_after
from neural_gate.gateway.providers.http_pool import get_http_client

_FORWARDED_FIELDS = (
    "tools",
    "tool_choice",
    "parallel_tool_calls",
    "response_format",
    "temperature",
    "top_p",
    "stop",
)
MAX_ERROR_CHARS = 300

# Google's documented stand-in for tool calls that were made by another model, or whose
# signature the client did not keep.
_NO_SIGNATURE = {"google": {"thought_signature": "skip_thought_signature_validator"}}


class OpenAICompatibleProvider(LLMProvider):
    def __init__(
        self, name: str, base_url: str, api_key: str, client: httpx.AsyncClient | None = None
    ) -> None:
        super().__init__(name)
        self._url = f"{base_url.rstrip('/')}/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"}
        self._client = client

    async def complete(self, request: ChatCompletionRequest, model: ModelSpec) -> CompletionResult:
        try:
            response = await self._http.post(
                self._url, json=build_payload(request, model, stream=False), headers=self._headers
            )
        except httpx.HTTPError as exc:
            raise self._transport_error(exc) from exc
        if response.is_error:
            raise self._status_error(response)
        try:
            body = response.json()
            choice = body["choices"][0]
            raw = choice["message"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError(f"{self.name} returned an unreadable response", status=502) from exc

        message: dict[str, Any] = {"role": "assistant", "content": raw.get("content")}
        if raw.get("tool_calls"):
            message["tool_calls"] = [_clean_tool_call(call) for call in raw["tool_calls"]]
        finish = "tool_calls" if raw.get("tool_calls") else choice.get("finish_reason") or "stop"
        return CompletionResult(message, finish, _usage(body.get("usage")) or Usage())

    async def stream(
        self, request: ChatCompletionRequest, model: ModelSpec
    ) -> AsyncGenerator[StreamEvent, None]:
        payload = build_payload(request, model, stream=True)
        saw_tool_call = finished = False
        try:
            async with self._http.stream("POST", self._url, json=payload, headers=self._headers) as response:
                if response.is_error:
                    await response.aread()
                    raise self._status_error(response)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    event = self._parse_chunk(data)
                    if event.delta.get("tool_calls"):
                        saw_tool_call = True
                    if event.finish_reason:
                        finished = True
                        if saw_tool_call:
                            event.finish_reason = "tool_calls"
                    if event.delta or event.finish_reason or event.usage:
                        yield event
        except httpx.HTTPError as exc:
            raise self._transport_error(exc) from exc
        if not finished:
            raise ProviderError(f"{self.name} ended the stream early", status=502)

    @property
    def _http(self) -> httpx.AsyncClient:
        return self._client or get_http_client()

    def _parse_chunk(self, data: str) -> StreamEvent:
        try:
            chunk = json.loads(data)
        except ValueError as exc:
            raise ProviderError(f"{self.name} sent an unreadable stream chunk", status=502) from exc
        if "error" in chunk:
            raise ProviderError(f"{self.name} failed mid-stream: {_error_text(chunk)}", status=502)
        event = StreamEvent(usage=_usage(chunk.get("usage")))
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            if delta.get("content"):
                event.delta["content"] = delta["content"]
            if delta.get("tool_calls"):
                event.delta["tool_calls"] = [
                    {"index": call.get("index", position), **_clean_tool_call(call)}
                    for position, call in enumerate(delta["tool_calls"])
                ]
            event.finish_reason = choice.get("finish_reason")
        return event

    def _status_error(self, response: httpx.Response) -> ProviderError:
        try:
            detail = _error_text(response.json())
        except ValueError:
            detail = response.text
        return ProviderError(
            f"{self.name} returned HTTP {response.status_code}: {detail[:MAX_ERROR_CHARS]}",
            status=response.status_code,
            retry_after=parse_retry_after(response.headers.get("retry-after")),
        )

    def _transport_error(self, exc: httpx.HTTPError) -> ProviderError:
        timed_out = isinstance(exc, httpx.TimeoutException)
        return ProviderError(
            f"{self.name} connection failed: {type(exc).__name__}",
            status=504 if timed_out else 503,
            timed_out=timed_out,
        )


def build_payload(request: ChatCompletionRequest, model: ModelSpec, *, stream: bool) -> dict[str, Any]:
    """Forward known fields only: providers reject fields they do not support."""
    payload: dict[str, Any] = {
        "model": model.id,
        "messages": [_message(m, model) for m in request.messages],
        **model.params,
    }
    for name in _FORWARDED_FIELDS:
        value = getattr(request, name)
        if value is not None:
            payload[name] = value
    if request.output_limit:
        payload["max_tokens"] = max(request.output_limit, model.min_max_tokens)
    if stream:
        payload["stream"] = True
        payload["stream_options"] = {"include_usage": True}
    return payload


def _message(message: ChatMessage, model: ModelSpec) -> dict[str, Any]:
    role = "system" if message.role == "developer" else message.role
    result: dict[str, Any] = {"role": role, "content": message.content}
    if message.tool_calls:
        calls = [_clean_tool_call(call) for call in message.tool_calls]
        for call in calls:
            signature = call.pop("extra_content", None)
            if model.thought_signatures:
                call["extra_content"] = signature or _NO_SIGNATURE
        result["tool_calls"] = calls
    if message.tool_call_id:
        result["tool_call_id"] = message.tool_call_id
    return result


def _clean_tool_call(call: dict[str, Any]) -> dict[str, Any]:
    fields = ("id", "type", "function", "extra_content")
    return {key: call[key] for key in fields if call.get(key) is not None}


def _usage(raw: dict[str, Any] | None) -> Usage | None:
    if not raw:
        return None
    prompt = raw.get("prompt_tokens") or 0
    # Some providers count reasoning only in the total, and it is billed as output.
    total = raw.get("total_tokens") or 0
    return Usage(prompt, max(raw.get("completion_tokens") or 0, total - prompt))


def _error_text(body: Any) -> str:
    if isinstance(body, list) and body:
        body = body[0]
    error = body.get("error", body) if isinstance(body, dict) else body
    return str(error.get("message", error)) if isinstance(error, dict) else str(error)
