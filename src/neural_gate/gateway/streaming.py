"""Server-sent events in the OpenAI chunk format."""

import json
from typing import Any

from neural_gate.common.schemas.openai import StreamEvent, Usage

DONE = "data: [DONE]\n\n"


def encode(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, separators=(',', ':'), ensure_ascii=False)}\n\n"


class ChunkBuilder:
    """Creates the chunks of one streamed response."""

    def __init__(self, completion_id: str, created: int, model: str) -> None:
        self._base = {
            "id": completion_id,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
        }

    def role(self) -> str:
        return self._choice({"role": "assistant", "content": ""}, None)

    def event(self, event: StreamEvent) -> str | None:
        """Encode an event, or return None when it carries only usage."""
        if not event.delta and not event.finish_reason:
            return None
        return self._choice(event.delta, event.finish_reason)

    def usage(self, usage: Usage) -> str:
        return encode({**self._base, "choices": [], "usage": usage.as_openai()})

    def _choice(self, delta: dict[str, Any], finish_reason: str | None) -> str:
        choice = {"index": 0, "delta": delta, "finish_reason": finish_reason}
        return encode({**self._base, "choices": [choice]})
