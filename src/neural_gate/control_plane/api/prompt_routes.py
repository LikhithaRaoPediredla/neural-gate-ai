"""Admin API for prompts, datasets and evaluations of one team."""

from fastapi import APIRouter, Depends
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.db.session import get_session
from neural_gate.control_plane.api.dependencies import require_admin
from neural_gate.control_plane.schemas import (
    DatasetCreate,
    EvalRunCreate,
    EvalRunDetail,
    EvalRunView,
    PromptCreate,
    PromptPromote,
    PromptSummary,
    PromptVersionView,
)
from neural_gate.control_plane.services.eval_service import EvalService
from neural_gate.control_plane.services.prompt_service import PromptService

router = APIRouter(
    prefix="/api/teams/{team_id}", tags=["Prompts and evaluations"], dependencies=[Depends(require_admin)]
)


def get_prompt_service(session: AsyncSession = Depends(get_session)) -> PromptService:
    return PromptService(session)


def get_eval_service(session: AsyncSession = Depends(get_session)) -> EvalService:
    return EvalService(session)


@router.post("/prompts", status_code=201)
async def add_prompt_version(
    team_id: int, data: PromptCreate, service: PromptService = Depends(get_prompt_service)
) -> PromptVersionView:
    return await service.add_version(team_id, data)


@router.get("/prompts")
async def list_prompts(
    team_id: int, service: PromptService = Depends(get_prompt_service)
) -> list[PromptSummary]:
    return await service.list_prompts(team_id)


@router.post("/prompts/{name}/promote")
async def promote_prompt(
    team_id: int, name: str, data: PromptPromote, service: PromptService = Depends(get_prompt_service)
) -> PromptPromote:
    await service.promote(team_id, name, data.version)
    return data


@router.put("/datasets")
async def save_dataset(
    team_id: int, data: DatasetCreate, service: EvalService = Depends(get_eval_service)
) -> DatasetCreate:
    await service.save_dataset(team_id, data)
    return data


@router.get("/datasets")
async def list_datasets(
    team_id: int, service: EvalService = Depends(get_eval_service)
) -> list[DatasetCreate]:
    return await service.list_datasets(team_id)


@router.post("/evals", status_code=202)
async def start_eval(
    team_id: int, data: EvalRunCreate, service: EvalService = Depends(get_eval_service)
) -> EvalRunView:
    return await service.start_run(team_id, data)


@router.get("/evals")
async def list_evals(team_id: int, service: EvalService = Depends(get_eval_service)) -> list[EvalRunView]:
    return await service.list_runs(team_id)


@router.get("/evals/{run_id}")
async def get_eval(
    team_id: int, run_id: int, service: EvalService = Depends(get_eval_service)
) -> EvalRunDetail:
    return await service.get_run(team_id, run_id)
