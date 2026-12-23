"""Queries for request traces."""

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Float, case, cast, func
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.db.tables import Trace


def _percentile(fraction: float) -> Any:
    """Latency percentile over requests a provider or the cache answered."""
    return (
        func.percentile_cont(fraction).within_group(col(Trace.latency_ms)).filter(col(Trace.status) == "ok")
    )


_METRICS = (
    func.count().label("requests"),
    func.coalesce(func.sum(case((col(Trace.status) == "error", 1), else_=0)), 0).label("errors"),
    func.coalesce(func.sum(case((col(Trace.status) == "rejected", 1), else_=0)), 0).label("rejected"),
    func.coalesce(func.sum(case((col(Trace.fallback), 1), else_=0)), 0).label("fallbacks"),
    func.coalesce(func.sum(case((col(Trace.cache_hit), 1), else_=0)), 0).label("cache_hits"),
    func.coalesce(func.sum(col(Trace.prompt_tokens) + col(Trace.completion_tokens)), 0).label("tokens"),
    cast(func.coalesce(func.sum(col(Trace.cost_micro_inr)), 0), Float).label("cost_micro_inr"),
    _percentile(0.5).label("p50_ms"),
    _percentile(0.95).label("p95_ms"),
)


def _in_period(statement: Any, since: datetime, team_id: int | None, until: datetime | None = None) -> Any:
    statement = statement.where(col(Trace.created_at) >= since)
    if until is not None:
        statement = statement.where(col(Trace.created_at) < until)
    return statement if team_id is None else statement.where(col(Trace.team_id) == team_id)


class TraceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add_many(self, rows: list[dict[str, Any]]) -> None:
        """Insert traces, ignoring any already stored: the queue can deliver one twice."""
        await self.session.execute(insert(Trace).on_conflict_do_nothing(index_elements=["request_id"]), rows)

    async def totals(self, since: datetime, team_id: int | None = None) -> dict[str, Any]:
        statement = _in_period(select(*_METRICS), since, team_id)
        return dict((await self.session.execute(statement)).mappings().one())

    async def by_team(
        self, since: datetime, team_id: int | None = None, until: datetime | None = None
    ) -> list[dict[str, Any]]:
        columns = (col(Trace.team_id), func.max(col(Trace.team_name)).label("team_name"))
        statement = (
            _in_period(select(*columns, *_METRICS), since, team_id, until)
            .group_by(col(Trace.team_id))
            .order_by(func.sum(col(Trace.cost_micro_inr)).desc())
        )
        return [dict(row) for row in (await self.session.execute(statement)).mappings()]

    async def over_time(
        self, since: datetime, bucket: timedelta, team_id: int | None = None
    ) -> list[dict[str, Any]]:
        """Metrics for each time bucket that has traffic. Buckets are counted from ``since``."""
        start = func.date_bin(bucket, col(Trace.created_at), since).label("start")
        statement = _in_period(select(start, *_METRICS), since, team_id).group_by(start).order_by(start)
        return [dict(row) for row in (await self.session.execute(statement)).mappings()]

    async def recent(
        self, *, limit: int, team_id: int | None = None, session_id: str | None = None
    ) -> list[Trace]:
        statement = select(Trace).order_by(col(Trace.created_at).desc()).limit(limit)
        if team_id is not None:
            statement = statement.where(col(Trace.team_id) == team_id)
        if session_id:
            statement = statement.where(col(Trace.session_id) == session_id)
        return list((await self.session.exec(statement)).all())
