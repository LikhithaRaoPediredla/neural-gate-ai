"""Shared FastAPI dependencies."""

from fastapi import Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.core.admin_auth import require_admin
from neural_gate.common.db.session import get_session
from neural_gate.control_plane.services.team_service import TeamService

__all__ = ["get_team_service", "require_admin"]


def get_team_service(session: AsyncSession = Depends(get_session)) -> TeamService:
    return TeamService(session)
