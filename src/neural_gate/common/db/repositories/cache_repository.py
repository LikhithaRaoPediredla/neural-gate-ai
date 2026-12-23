"""Queries for the semantic cache. Every one is limited to a single team."""

from datetime import datetime
from typing import Any

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.db.tables import CacheEntry


class CacheRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def find_exact(
        self, team_id: int, scope_hash: str, prompt_hash: str, now: datetime
    ) -> CacheEntry | None:
        statement = self._live(team_id, scope_hash, now).where(col(CacheEntry.prompt_hash) == prompt_hash)
        return (await self.session.exec(statement)).first()

    async def find_similar(
        self, team_id: int, scope_hash: str, embedding: Any, min_similarity: float, limit: int, now: datetime
    ) -> list[tuple[CacheEntry, float]]:
        """Closest entries first. The filters leave few rows, so an exact scan is fast and misses nothing."""
        distance = CacheEntry.__table__.c.embedding.cosine_distance(embedding)
        statement = (
            self._live(team_id, scope_hash, now)
            .add_columns(distance.label("distance"))
            .where(distance <= 1 - min_similarity)
            .order_by(distance)
            .limit(limit)
        )
        return [(entry, 1 - found) for entry, found in (await self.session.execute(statement)).all()]

    async def save(self, values: dict[str, Any], now: datetime) -> None:
        """Insert or refresh an entry, and remove the team's expired ones."""
        await self.session.execute(
            delete(CacheEntry).where(
                col(CacheEntry.team_id) == values["team_id"], col(CacheEntry.expires_at) <= now
            )
        )
        statement = insert(CacheEntry).values(**values)
        await self.session.execute(
            statement.on_conflict_do_update(
                constraint="uq_cache_entry_prompt",
                set_={
                    name: statement.excluded[name] for name in ("answer", "provider", "model", "expires_at")
                },
            )
        )

    @staticmethod
    def _live(team_id: int, scope_hash: str, now: datetime) -> Any:
        return select(CacheEntry).where(
            col(CacheEntry.team_id) == team_id,
            col(CacheEntry.scope_hash) == scope_hash,
            col(CacheEntry.expires_at) > now,
        )
