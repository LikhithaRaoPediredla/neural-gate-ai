"""What the platform records about one gateway request."""

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

STREAM_NAME = "traces"


@dataclass(slots=True)
class RequestTrace:
    """``status`` is ok, error (the platform failed) or rejected (limits or a bad request)."""

    request_id: str
    team_id: int
    team_name: str
    requested_model: str
    stream: bool
    session_id: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    strategy: str = ""
    provider: str = ""
    model: str = ""
    status: str = "ok"
    status_code: int = 200
    error: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    usage_estimated: bool = False
    cost_micro_inr: int = 0
    latency_ms: float = 0.0
    first_token_ms: float = 0.0
    overhead_ms: float = 0.0  # the gateway's own time, without waiting for any model
    judge_ms: float = 0.0  # waiting for the small model that settles unclear topics and cache matches
    cache_hit: bool = False
    fallback: bool = False
    pii_redacted: int = 0
    json_repaired: bool = False
    prompt_name: str = ""
    prompt_version: int = 0
    attempts: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)
