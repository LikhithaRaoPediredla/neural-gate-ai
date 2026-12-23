"""Works out whether a request can be cached, and under which key."""

import hashlib
import json
from dataclasses import dataclass

from neural_gate.common.schemas.openai import ChatCompletionRequest
from neural_gate.gateway.cache.wording import is_time_sensitive

# These do not affect the answer.
_NOT_IN_SCOPE = {"messages", "stream", "stream_options", "user", "metadata"}


@dataclass(frozen=True, slots=True)
class CacheKey:
    team_id: int
    scope_hash: str
    prompt: str

    @property
    def prompt_hash(self) -> str:
        return _hash(self.prompt)


def build_key(
    request: ChatCompletionRequest, team_id: int, strategy: str, prompt_version: str = ""
) -> CacheKey | None:
    """Return the key, or None when the answer must be fresh.

    ``prompt_version`` keeps a promoted prompt from being answered with its predecessor's answers.

    The request is already redacted. Two people's numbers can both read ``<PHONE>``, which is
    safe: the provider only ever saw the placeholder, so the answer cannot depend on the number.
    """
    last = request.messages[-1]
    if request.tools or last.role != "user" or any(message.tool_calls for message in request.messages):
        return None
    if any(not isinstance(message.content, str) for message in request.messages):
        return None
    prompt = last.text.strip()
    if not prompt or is_time_sensitive(prompt):
        return None
    scope = {
        "strategy": strategy,
        "prompt_version": prompt_version,
        "options": request.model_dump(mode="json", exclude=_NOT_IN_SCOPE, exclude_none=True),
        "context": [message.model_dump(mode="json", exclude_none=True) for message in request.messages[:-1]],
    }
    return CacheKey(team_id, _hash(json.dumps(scope, sort_keys=True, ensure_ascii=False)), prompt)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()
