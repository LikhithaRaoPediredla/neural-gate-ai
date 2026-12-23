"""Queries for datasets and evaluation runs. Callers own the transaction and commit."""

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, or_
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.db.tables import Dataset, EvalResult, EvalRun

# A run without a heartbeat for this long belonged to a runner that died.
STALE_AFTER = timedelta(minutes=5)


class EvalRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def save_dataset(self, team_id: int, name: str, cases: list[dict[str, Any]]) -> None:
        statement = insert(Dataset).values(team_id=team_id, name=name, cases=cases)
        await self.session.execute(
            statement.on_conflict_do_update(constraint="uq_dataset_team_name", set_={"cases": cases})
        )

    async def get_dataset(self, team_id: int, name: str) -> Dataset | None:
        statement = select(Dataset).where(Dataset.team_id == team_id, Dataset.name == name)
        return (await self.session.exec(statement)).first()

    async def list_datasets(self, team_id: int) -> list[Dataset]:
        statement = select(Dataset).where(Dataset.team_id == team_id).order_by(col(Dataset.name))
        return list((await self.session.exec(statement)).all())

    async def add_run(self, run: EvalRun) -> EvalRun:
        self.session.add(run)
        await self.session.flush()
        return run

    async def list_runs(self, team_id: int, limit: int = 50) -> list[EvalRun]:
        statement = select(EvalRun).where(EvalRun.team_id == team_id).order_by(col(EvalRun.id).desc())
        return list((await self.session.exec(statement.limit(limit))).all())

    async def get_run(self, team_id: int, run_id: int) -> EvalRun | None:
        statement = select(EvalRun).where(EvalRun.team_id == team_id, EvalRun.id == run_id)
        return (await self.session.exec(statement)).first()

    async def results(self, run_ids: list[int]) -> list[EvalResult]:
        statement = (
            select(EvalResult)
            .where(col(EvalResult.run_id).in_(run_ids))
            .order_by(col(EvalResult.version), col(EvalResult.model), col(EvalResult.case_index))
        )
        return list((await self.session.exec(statement)).all())

    async def claim_run(self) -> EvalRun | None:
        """Take the oldest waiting run. ``SKIP LOCKED`` lets several runners share the queue."""
        now = datetime.now(UTC)
        abandoned = and_(col(EvalRun.status) == "running", col(EvalRun.heartbeat_at) < now - STALE_AFTER)
        statement = (
            select(EvalRun)
            .where(or_(col(EvalRun.status) == "queued", abandoned))
            .order_by(col(EvalRun.id))
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        run = (await self.session.exec(statement)).first()
        if run:
            await self.session.execute(delete(EvalResult).where(col(EvalResult.run_id) == run.id))
            run.status, run.heartbeat_at = "running", now
            self.session.add(run)
        return run

    async def add_result(self, result: EvalResult) -> None:
        self.session.add(result)
        run = await self.session.get(EvalRun, result.run_id)
        if run:
            run.heartbeat_at = datetime.now(UTC)
            self.session.add(run)

    async def finish_run(self, run_id: int, status: str, error: str = "") -> None:
        run = await self.session.get(EvalRun, run_id)
        if run:
            run.status, run.error, run.finished_at = status, error, datetime.now(UTC)
            self.session.add(run)
