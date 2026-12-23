"""What the platform records about one gateway request."""

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class RequestTrace:
    request_id: str
    team_id: int
    team_name: str
    requested_model: str
    stream: bool
    strategy: str = ""
    provider: str = ""
    model: str = ""
    status: str = "ok"
    error: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    usage_estimated: bool = False
    cost_micro_inr: int = 0
    latency_ms: float = 0.0
    first_token_ms: float = 0.0
    overhead_ms: float = 0.0
    fallback: bool = False
    attempts: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)
