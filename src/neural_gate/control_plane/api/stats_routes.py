"""Usage statistics and traces for the dashboard."""

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.db.repositories.trace_repository import TraceRepository
from neural_gate.common.db.session import get_session
from neural_gate.common.db.tables import Trace
from neural_gate.common.pricing import MICRO_PER_INR
from neural_gate.control_plane.api.dependencies import require_admin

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
    hours: int = Query(24, ge=1, le=24 * 92), session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    since = datetime.now(UTC) - timedelta(hours=hours)
    repository = TraceRepository(session)
    return {
        "since": since,
        "totals": _present(await repository.totals(since)),
        "teams": [_present(row) for row in await repository.by_team(since)],
    }


@router.get("/traces")
async def list_traces(
    limit: int = Query(50, ge=1, le=500),
    team_id: int | None = None,
    session_id: str | None = None,
    session: AsyncSession = Depends(get_session),
) -> list[Trace]:
    return await TraceRepository(session).recent(limit=limit, team_id=team_id, session_id=session_id)
