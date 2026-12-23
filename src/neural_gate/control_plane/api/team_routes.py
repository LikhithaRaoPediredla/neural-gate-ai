"""Admin API for teams, keys and routing policies."""

from fastapi import APIRouter, Depends

from neural_gate.control_plane.api.dependencies import get_team_service, require_admin
from neural_gate.control_plane.schemas import (
    KeyCreate,
    PolicyUpdate,
    TeamCreate,
    TeamCreated,
    TeamSummary,
    TeamUpdate,
)
from neural_gate.control_plane.services.team_service import TeamService

router = APIRouter(prefix="/api/teams", tags=["Teams"], dependencies=[Depends(require_admin)])


@router.post("", status_code=201)
async def create_team(data: TeamCreate, service: TeamService = Depends(get_team_service)) -> TeamCreated:
    return await service.create_team(data)


@router.get("")
async def list_teams(service: TeamService = Depends(get_team_service)) -> list[TeamSummary]:
    return await service.list_teams()


@router.patch("/{team_id}", status_code=204)
async def update_team(
    team_id: int, data: TeamUpdate, service: TeamService = Depends(get_team_service)
) -> None:
    await service.update_team(team_id, data)


@router.post("/{team_id}/keys", status_code=201)
async def create_key(
    team_id: int, data: KeyCreate, service: TeamService = Depends(get_team_service)
) -> dict[str, str]:
    return {"api_key": await service.create_key(team_id, data.rpm)}


@router.put("/{team_id}/policy")
async def set_policy(
    team_id: int, data: PolicyUpdate, service: TeamService = Depends(get_team_service)
) -> PolicyUpdate:
    await service.set_policy(team_id, data.route, data.strategy)
    return data
