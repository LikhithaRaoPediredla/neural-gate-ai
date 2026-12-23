"""Shared FastAPI dependencies."""

import secrets

from fastapi import Depends, Header, HTTPException
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.core.config import get_settings
from neural_gate.common.db.session import get_session
from neural_gate.control_plane.services.team_service import TeamService


async def require_admin(authorization: str | None = Header(default=None)) -> None:
    """Fails closed: without a configured token, no admin request is accepted."""
    expected = get_settings().admin_api_token
    if not expected:
        raise HTTPException(status_code=503, detail="ADMIN_API_TOKEN is not configured")
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not secrets.compare_digest(token.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Invalid admin token")


def get_team_service(session: AsyncSession = Depends(get_session)) -> TeamService:
    return TeamService(session)
