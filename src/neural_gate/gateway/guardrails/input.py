"""Removes personal data from a request before anything else sees it."""

from collections import Counter
from typing import Any

from neural_gate.common.pii.redactor import redact_text
from neural_gate.common.schemas.openai import ChatCompletionRequest, ChatMessage


def redact_request(request: ChatCompletionRequest) -> tuple[ChatCompletionRequest, int]:
    """Return a redacted copy and the number of values replaced.

    Covers message text and tool-call arguments. Image data is left alone: it is
    encoded, so a match inside it would be a coincidence and would corrupt the image.
    """
    found: Counter[str] = Counter()

    def clean(text: str) -> str:
        redacted, counts = redact_text(text)
        found.update(counts)
        return redacted

    messages = [_redact_message(message, clean) for message in request.messages]
    if not found:
        return request, 0
    return request.model_copy(update={"messages": messages}), found.total()


def _redact_message(message: ChatMessage, clean: Any) -> ChatMessage:
    updates: dict[str, Any] = {}
    if isinstance(message.content, str):
        updates["content"] = clean(message.content)
    elif message.content:
        updates["content"] = [
            {**part, "text": clean(part["text"])} if isinstance(part.get("text"), str) else part
            for part in message.content
        ]
    if message.tool_calls:
        updates["tool_calls"] = [_redact_tool_call(call, clean) for call in message.tool_calls]
    return message.model_copy(update=updates)


def _redact_tool_call(call: dict[str, Any], clean: Any) -> dict[str, Any]:
    function = call.get("function") or {}
    if not isinstance(function.get("arguments"), str):
        return call
    return {**call, "function": {**function, "arguments": clean(function["arguments"])}}
