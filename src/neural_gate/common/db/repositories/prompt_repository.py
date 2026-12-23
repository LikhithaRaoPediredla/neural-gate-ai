"""Queries for the prompt registry. Callers own the transaction and commit."""

from typing import Any

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.db.tables import Prompt, PromptVersion


class PromptRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add_version(self, team_id: int, name: str, messages: list[dict[str, str]]) -> PromptVersion:
        """Store the next version. The first version of a prompt is live at once."""
        await self.session.execute(
            insert(Prompt)
            .values(team_id=team_id, name=name, live_version=1)
            .on_conflict_do_nothing(constraint="uq_prompt_team_name")
        )
        prompt = await self.get(team_id, name, lock=True)
        newest = select(func.max(PromptVersion.version)).where(PromptVersion.prompt_id == prompt.id)
        version = ((await self.session.exec(newest)).one() or 0) + 1
        entry = PromptVersion(prompt_id=prompt.id, version=version, messages=messages)
        self.session.add(entry)
        await self.session.flush()
        return entry

    async def get(self, team_id: int, name: str, *, lock: bool = False) -> Any:
        """Return the prompt or None. ``lock`` serialises concurrent changes to it."""
        statement = select(Prompt).where(Prompt.team_id == team_id, Prompt.name == name)
        return (await self.session.exec(statement.with_for_update() if lock else statement)).first()

    async def find_version(self, team_id: int, name: str, version: int | None) -> PromptVersion | None:
        """Return one version, or the live one when ``version`` is None."""
        wanted = Prompt.live_version if version is None else version
        statement = (
            select(PromptVersion)
            .join(Prompt, col(PromptVersion.prompt_id) == col(Prompt.id))
            .where(Prompt.team_id == team_id, Prompt.name == name, PromptVersion.version == wanted)
        )
        return (await self.session.exec(statement)).first()

    async def list_all(self, team_id: int) -> list[tuple[Prompt, PromptVersion]]:
        statement = (
            select(Prompt, PromptVersion)
            .join(PromptVersion, col(PromptVersion.prompt_id) == col(Prompt.id))
            .where(Prompt.team_id == team_id)
            .order_by(col(Prompt.name), col(PromptVersion.version))
        )
        return list((await self.session.exec(statement)).all())
