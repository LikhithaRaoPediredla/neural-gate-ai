"""GET /v1/models and GET /v1/usage."""

from typing import Any

from fastapi import APIRouter, Depends, Request

from neural_gate.common.schemas.policy import TeamContext
from neural_gate.gateway.auth import require_team

router = APIRouter(prefix="/v1", tags=["Models"], dependencies=[Depends(require_team)])


@router.get("/models")
async def list_models(request: Request) -> dict[str, Any]:
    candidates = request.app.state.router.candidates
    models = [{"id": c.model.id, "object": "model", "created": 0, "owned_by": c.provider} for c in candidates]
    auto = {"id": "auto", "object": "model", "created": 0, "owned_by": "neural-gate"}
    return {"object": "list", "data": [auto, *models]}


@router.get("/usage")
async def get_usage(request: Request, team: TeamContext = Depends(require_team)) -> dict[str, object]:
    """This month's spend and tokens, with the team's budgets."""
    return await request.app.state.budget.usage(team)
