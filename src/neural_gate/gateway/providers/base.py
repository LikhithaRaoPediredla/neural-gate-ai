"""The interface every provider adapter implements."""

from abc import ABC, abstractmethod
from collections.abc import AsyncGenerator

from neural_gate.common.core.provider_config import ModelSpec
from neural_gate.common.schemas.openai import ChatCompletionRequest, CompletionResult, StreamEvent

RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504, 529})
REQUEST_FAULT_STATUS_CODES = frozenset({400, 413, 422})


class ProviderError(Exception):
    """A provider call failed. ``status`` is the HTTP status, or the closest equivalent."""

    def __init__(
        self, message: str, *, status: int, retry_after: float | None = None, timed_out: bool = False
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after
        self.timed_out = timed_out

    def worth_retrying(self, max_wait: float) -> bool:
        """Retry the same provider only when it is likely to help soon.

        After a timeout, or when asked to wait longer than ``max_wait``, falling back is faster.
        """
        if self.timed_out or self.status not in RETRYABLE_STATUS_CODES:
            return False
        return self.retry_after is None or self.retry_after <= max_wait


def counts_as_failure(exc: BaseException) -> bool:
    """True when the provider is at fault. A malformed request must not open the breaker."""
    return not (isinstance(exc, ProviderError) and exc.status in REQUEST_FAULT_STATUS_CODES)


def parse_retry_after(value: str | None) -> float | None:
    try:
        return float(value) if value else None
    except ValueError:
        return None


class LLMProvider(ABC):
    """Translates between the OpenAI format and one provider's API.

    Adapters raise only ``ProviderError``. They never retry; the executor does.
    """

    def __init__(self, name: str) -> None:
        self.name = name

    @abstractmethod
    async def complete(self, request: ChatCompletionRequest, model: ModelSpec) -> CompletionResult:
        """Return the whole answer."""

    @abstractmethod
    def stream(self, request: ChatCompletionRequest, model: ModelSpec) -> AsyncGenerator[StreamEvent, None]:
        """Yield the answer in pieces. The first event must carry real output."""

    async def close(self) -> None:  # noqa: B027 - optional hook
        """Release connections (application shutdown)."""
