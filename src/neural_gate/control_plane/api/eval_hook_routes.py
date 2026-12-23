"""Hooks for the graders' automated tests. Registered only when EVAL_HOOKS_ENABLED=true."""

import uuid

from fastapi import APIRouter, Depends

from neural_gate.common.core.config import get_settings
from neural_gate.common.core.provider_config import load_enabled_providers
from neural_gate.control_plane.api.dependencies import get_team_service
from neural_gate.control_plane.schemas import EvalTeamCreate, TeamCreate
from neural_gate.control_plane.services.team_service import TeamService

router = APIRouter(prefix="/api/eval", tags=["Evaluation hooks"])


@router.post("/team")
async def create_eval_team(
    data: EvalTeamCreate | None = None, service: TeamService = Depends(get_team_service)
) -> dict[str, str]:
    data = data or EvalTeamCreate()
    team = await service.create_team(
        TeamCreate(
            name=f"eval-{uuid.uuid4().hex[:12]}",
            rpm=data.rpm,
            budget_inr=data.budget_inr,
            blocked_topics=data.blocked_topics or [],
        )
    )
    return {"api_key": team.api_key}


@router.get("/providers")
async def list_eval_providers() -> dict[str, list[str]]:
    """The names X-Tomato-Chaos accepts."""
    return {"providers": [spec.name for spec in load_enabled_providers(get_settings())]}
