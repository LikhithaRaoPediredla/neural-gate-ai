"""Fills in registered prompts, using whichever version is live."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from redis.asyncio import Redis
from redis.exceptions import RedisError

from neural_gate.common.core.logger import logger
from neural_gate.common.db.repositories.prompt_repository import PromptRepository
from neural_gate.common.db.session import get_session_factory
from neural_gate.common.prompt_template import MissingVariablesError, render
from neural_gate.common.redis_client import PROMPT_CHANNEL
from neural_gate.common.schemas.openai import ChatCompletionRequest, ChatMessage
from neural_gate.gateway.errors import GatewayError

TTL_SECONDS = 30.0
MAX_CACHED = 10_000
RECONNECT_SECONDS = 1.0


@dataclass(frozen=True, slots=True)
class LoadedPrompt:
    version: int
    messages: list[dict[str, str]]


Key = tuple[int, str, int | None]
PromptLoader = Callable[[int, str, int | None], Awaitable[LoadedPrompt | None]]


async def load_from_database(team_id: int, name: str, version: int | None) -> LoadedPrompt | None:
    async with get_session_factory()() as session:
        found = await PromptRepository(session).find_version(team_id, name, version)
    return LoadedPrompt(found.version, found.messages) if found else None


class PromptStore:
    """Remembers prompts in memory.

    Promotions are announced over Redis and take effect at once in every worker. If an
    announcement is lost, entries expire after ``TTL_SECONDS``; if the database is down,
    expired entries stay in use.
    """

    def __init__(
        self, loader: PromptLoader = load_from_database, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._loader = loader
        self._clock = clock
        self._cache: dict[Key, tuple[float, LoadedPrompt]] = {}
        self._task: asyncio.Task[None] | None = None

    async def apply(
        self, request: ChatCompletionRequest, team_id: int
    ) -> tuple[ChatCompletionRequest, str, int]:
        """Put the prompt before the client's messages. Returns the request, prompt name and version."""
        reference = request.prompt
        if reference is None:
            if not request.messages:
                raise GatewayError(
                    400, "messages must not be empty", param="messages", code="invalid_request"
                )
            return request, "", 0
        prompt = await self._get((team_id, reference.name, reference.version))
        try:
            rendered = render(prompt.messages, reference.variables)
        except MissingVariablesError as exc:
            raise GatewayError(400, str(exc), param="prompt.variables", code="missing_variables") from exc
        messages = [ChatMessage.model_validate(message) for message in rendered] + request.messages
        filled = request.model_copy(update={"messages": messages, "prompt": None})
        return filled, reference.name, prompt.version

    def forget(self, team_id: int, name: str) -> None:
        for key in [k for k in self._cache if k[:2] == (team_id, name)]:
            del self._cache[key]

    def start(self, redis: Redis) -> None:
        self._task = asyncio.create_task(self._listen(redis), name="prompt-changes")

    def stop(self) -> None:
        if self._task:
            self._task.cancel()

    async def _get(self, key: Key) -> LoadedPrompt:
        cached = self._cache.get(key)
        if cached and cached[0] > self._clock():
            return cached[1]
        try:
            prompt = await self._loader(*key)
        except Exception as exc:
            if cached:
                logger.warning(f"Prompt lookup failed; using the remembered version: {exc!r}")
                return cached[1]
            raise GatewayError(
                503, "Prompt lookup is unavailable", error_type="server_error", code="prompt_unavailable"
            ) from exc
        if prompt is None:
            _, name, version = key
            wanted = name if version is None else f"{name} version {version}"
            raise GatewayError(404, f"Prompt not found: {wanted}", param="prompt", code="prompt_not_found")
        if len(self._cache) >= MAX_CACHED:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = (self._clock() + TTL_SECONDS, prompt)
        return prompt

    async def _listen(self, redis: Redis) -> None:
        while True:
            try:
                async with redis.pubsub(ignore_subscribe_messages=True) as channel:
                    await channel.subscribe(PROMPT_CHANNEL)
                    self._cache.clear()  # announcements may have been missed while disconnected
                    while True:
                        message = await channel.get_message(timeout=5.0)
                        if message:
                            team_id, _, name = message["data"].partition(":")
                            self.forget(int(team_id), name)
            except (RedisError, OSError, TimeoutError) as exc:
                logger.warning(f"Not listening for prompt changes, reconnecting: {exc!r}")
                await asyncio.sleep(RECONNECT_SECONDS)
