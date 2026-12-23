"""Datasets, evaluation runs and their comparison."""

import statistics
from collections import defaultdict

from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.core.config import get_settings
from neural_gate.common.core.provider_config import load_enabled_providers
from neural_gate.common.db.errors import NotFoundError, TeamNotFoundError
from neural_gate.common.db.repositories.eval_repository import EvalRepository
from neural_gate.common.db.repositories.prompt_repository import PromptRepository
from neural_gate.common.db.repositories.team_repository import TeamRepository
from neural_gate.common.db.tables import EvalResult, EvalRun
from neural_gate.common.pricing import MICRO_PER_INR
from neural_gate.control_plane.schemas import (
    DatasetCreate,
    EvalComparison,
    EvalRunCreate,
    EvalRunDetail,
    EvalRunView,
)


class EvalService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._evals = EvalRepository(session)

    async def save_dataset(self, team_id: int, data: DatasetCreate) -> None:
        if await TeamRepository(self._session).get_team(team_id) is None:
            raise TeamNotFoundError(f"Team {team_id} does not exist")
        await self._evals.save_dataset(team_id, data.name, [case.model_dump() for case in data.cases])
        await self._session.commit()

    async def list_datasets(self, team_id: int) -> list[DatasetCreate]:
        return [
            DatasetCreate(name=dataset.name, cases=dataset.cases)
            for dataset in await self._evals.list_datasets(team_id)
        ]

    async def start_run(self, team_id: int, data: EvalRunCreate) -> EvalRunView:
        """Check everything the run refers to, then queue it."""
        dataset = await self._evals.get_dataset(team_id, data.dataset)
        if dataset is None:
            raise NotFoundError(f"Dataset '{data.dataset}' does not exist")
        prompts = PromptRepository(self._session)
        for version in data.versions:
            if await prompts.find_version(team_id, data.prompt, version) is None:
                raise NotFoundError(f"Prompt '{data.prompt}' has no version {version}")
        available = {m.id for spec in load_enabled_providers(get_settings()) for m in spec.models}
        unknown = sorted(set(data.models) - available)
        if unknown:
            raise NotFoundError(
                f"Unknown models: {', '.join(unknown)}. Available: {', '.join(sorted(available))}"
            )
        run = await self._evals.add_run(
            EvalRun(
                team_id=team_id,
                prompt_name=data.prompt,
                dataset_name=data.dataset,
                versions=list(dict.fromkeys(data.versions)),
                models=list(dict.fromkeys(data.models)),
                cases=dataset.cases,
            )
        )
        view = _view(run, [])
        await self._session.commit()
        return view

    async def list_runs(self, team_id: int) -> list[EvalRunView]:
        runs = await self._evals.list_runs(team_id)
        by_run: dict[int, list[EvalResult]] = defaultdict(list)
        for result in await self._evals.results([run.id for run in runs]):
            by_run[result.run_id].append(result)
        return [_view(run, by_run[run.id]) for run in runs]

    async def get_run(self, team_id: int, run_id: int) -> EvalRunDetail:
        run = await self._evals.get_run(team_id, run_id)
        if run is None:
            raise NotFoundError(f"Evaluation run {run_id} does not exist")
        results = await self._evals.results([run.id])
        return EvalRunDetail(
            **_view(run, results).model_dump(),
            cases=run.cases,
            results=[result.model_dump(exclude={"id", "run_id"}) for result in results],
        )


def _view(run: EvalRun, results: list[EvalResult]) -> EvalRunView:
    return EvalRunView(
        run_id=run.id,
        prompt=run.prompt_name,
        dataset=run.dataset_name,
        status=run.status,
        error=run.error,
        completed=len(results),
        total=len(run.versions) * len(run.models) * len(run.cases),
        comparison=compare(results),
    )


def compare(results: list[EvalResult]) -> list[EvalComparison]:
    """One row for each prompt version and model. A case that got no answer counts as failed."""
    groups: dict[tuple[int, str], list[EvalResult]] = defaultdict(list)
    for result in results:
        groups[result.version, result.model].append(result)
    rows = []
    for (version, model), group in sorted(groups.items()):
        latencies = [r.latency_ms for r in group if not r.error]
        rows.append(
            EvalComparison(
                version=version,
                model=model,
                cases=len(group),
                errors=sum(bool(r.error) for r in group),
                accuracy=round(sum(r.passed for r in group) / len(group), 4),
                median_latency_ms=round(statistics.median(latencies), 1) if latencies else None,
                cost_inr=sum(r.cost_micro_inr for r in group) / MICRO_PER_INR,
            )
        )
    return rows
