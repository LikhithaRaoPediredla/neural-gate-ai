"""Usage statistics and traces for the dashboard."""

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.core.config import get_settings
from neural_gate.common.core.provider_config import load_enabled_providers
from neural_gate.common.db.repositories.trace_repository import TraceRepository
from neural_gate.common.db.session import get_session
from neural_gate.common.db.tables import Trace
from neural_gate.common.periods import Period, bounds
from neural_gate.common.pricing import MICRO_PER_INR
from neural_gate.control_plane.api.dependencies import require_admin

MAX_HOURS = 24 * 92
MAX_POINTS = 60
BUCKETS = [timedelta(minutes=m) for m in (1, 5, 15, 30, 60, 180, 360, 720, 1440, 2880)]

router = APIRouter(prefix="/api", tags=["Statistics"], dependencies=[Depends(require_admin)])


def _present(row: dict[str, Any]) -> dict[str, Any]:
    """Add rates and convert money to rupees. Rejected requests are not errors."""
    requests = row["requests"]
    spend = row.pop("cost_micro_inr") / MICRO_PER_INR
    return {
        **row,
        "spend_inr": round(spend, 6),
        "error_rate": round(row["errors"] / requests, 4) if requests else 0.0,
        "cache_hit_rate": round(row["cache_hits"] / requests, 4) if requests else 0.0,
    }


@router.get("/stats")
async def get_stats(
    hours: int = Query(24, ge=1, le=MAX_HOURS),
    team_id: int | None = None,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    since = datetime.now(UTC) - timedelta(hours=hours)
    repository = TraceRepository(session)
    return {
        "since": since,
        "totals": _present(await repository.totals(since, team_id)),
        "teams": [_present(row) for row in await repository.by_team(since, team_id)],
    }


@router.get("/stats/teams")
async def get_team_report(
    period: Period = Period.TODAY, session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    """Every team with traffic in a calendar period (Indian time), highest spend first."""
    since, until = bounds(period, datetime.now(UTC))
    rows = await TraceRepository(session).by_team(since, until=until)
    return {"period": period, "since": since, "until": until, "teams": [_present(row) for row in rows]}


@router.get("/stats/timeseries")
async def get_timeseries(
    hours: int = Query(24, ge=1, le=MAX_HOURS),
    team_id: int | None = None,
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Metrics over time in at most ``MAX_POINTS`` buckets. Buckets without traffic are left out."""
    period = timedelta(hours=hours)
    bucket = next(size for size in BUCKETS if period / size <= MAX_POINTS)
    since = datetime.now(UTC).replace(second=0, microsecond=0) - period
    rows = await TraceRepository(session).over_time(since, bucket, team_id)
    return {
        "since": since,
        "bucket_seconds": bucket.total_seconds(),
        "points": [_present(row) for row in rows],
    }


@router.get("/models")
async def list_models() -> dict[str, list[str]]:
    """Models that evaluations can use."""
    return {"models": [model.id for spec in load_enabled_providers(get_settings()) for model in spec.models]}


@router.get("/traces")
async def list_traces(
    limit: int = Query(50, ge=1, le=500),
    team_id: int | None = None,
    session_id: str | None = None,
    session: AsyncSession = Depends(get_session),
) -> list[Trace]:
    return await TraceRepository(session).recent(limit=limit, team_id=team_id, session_id=session_id)
