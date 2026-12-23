"""Reuses answers to questions a team has already asked.

A wrong answer costs more than a miss, so similarity only proposes candidates. An answer
is reused when the wording is equivalent, or when the small model confirms it.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from neural_gate.common.core.logger import logger
from neural_gate.common.db.repositories.cache_repository import CacheRepository
from neural_gate.common.db.session import get_session_factory
from neural_gate.common.db.tables import CacheEntry
from neural_gate.gateway.cache.key import CacheKey
from neural_gate.gateway.cache.wording import Match, compare, is_comparable
from neural_gate.gateway.embedder import THREADS, Embedder
from neural_gate.gateway.judge import Judge

CANDIDATES = 3
MAX_LOOKUPS = THREADS  # more would only queue for the embedding threads
MAX_SAVES = 4
MAX_WAIT_SECONDS = 0.01


@dataclass(frozen=True, slots=True)
class CachedAnswer:
    text: str
    provider: str
    model: str


class SemanticCache:
    """Any failure is a miss: the cache must never break or noticeably delay a request.

    Few lookups run at once. Under heavy load the rest skip the cache instead of queueing.
    """

    def __init__(
        self,
        embedder: Embedder,
        judge: Judge,
        *,
        ttl_seconds: int,
        min_similarity: float,
        lookup_timeout_seconds: float,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._embedder = embedder
        self._judge = judge
        self._ttl = timedelta(seconds=ttl_seconds)
        self._min_similarity = min_similarity
        self._timeout = lookup_timeout_seconds
        self._clock = clock
        self._lookups = asyncio.Semaphore(MAX_LOOKUPS)
        self._saves = asyncio.Semaphore(MAX_SAVES)

    async def find(self, key: CacheKey) -> CachedAnswer | None:
        try:
            async with asyncio.timeout(MAX_WAIT_SECONDS):
                await self._lookups.acquire()
        except TimeoutError:
            return None
        try:
            async with asyncio.timeout(self._timeout):
                found = await self._candidates(key)
        except Exception as exc:
            logger.warning(f"Cache lookup failed, treating it as a miss: {exc!r}")
            return None
        finally:
            self._lookups.release()
        unsure: CacheEntry | None = None
        for entry, similarity in found:
            match = compare(key.prompt, entry.prompt)
            if match is Match.SAME:
                return self._hit(key, entry, similarity, "wording")
            if match is Match.UNSURE:
                unsure = unsure or entry
        # Only the closest unclear candidate is worth a model call.
        if unsure and await self._judge.same_question(key.prompt, unsure.prompt, team_id=key.team_id):
            return self._hit(key, unsure, None, "small model")
        return None

    async def save(self, key: CacheKey, answer: CachedAnswer) -> None:
        if self._saves.locked():
            return
        async with self._saves:
            await self._save(key, answer)

    async def _save(self, key: CacheKey, answer: CachedAnswer) -> None:
        try:
            embedding = await self._embedder.embed([key.prompt]) if is_comparable(key.prompt) else None
            now = self._clock()
            values = {
                "team_id": key.team_id,
                "scope_hash": key.scope_hash,
                "prompt_hash": key.prompt_hash,
                "prompt": key.prompt,
                "embedding": embedding[0] if embedding else None,
                "answer": answer.text,
                "provider": answer.provider,
                "model": answer.model,
                "expires_at": now + self._ttl,
            }
            async with get_session_factory()() as session:
                await CacheRepository(session).save(values, now)
                await session.commit()
        except Exception as exc:
            logger.warning(f"Could not cache an answer: {exc!r}")

    async def _candidates(self, key: CacheKey) -> list[tuple[CacheEntry, float]]:
        now = self._clock()
        async with get_session_factory()() as session:
            exact = await CacheRepository(session).find_exact(
                key.team_id, key.scope_hash, key.prompt_hash, now
            )
        if exact:
            return [(exact, 1.0)]
        if not is_comparable(key.prompt):
            return []
        # No connection is held while the embedding is computed.
        embedding = await self._embedder.embed([key.prompt])
        if embedding is None:
            return []
        async with get_session_factory()() as session:
            return await CacheRepository(session).find_similar(
                key.team_id, key.scope_hash, embedding[0], self._min_similarity, CANDIDATES, now
            )

    @staticmethod
    def _hit(key: CacheKey, entry: CacheEntry, similarity: float | None, reason: str) -> CachedAnswer:
        score = None if similarity is None else round(similarity, 3)
        logger.bind(team_id=key.team_id, similarity=score, matched_by=reason).info("Cache hit")
        return CachedAnswer(entry.answer, entry.provider, entry.model)
