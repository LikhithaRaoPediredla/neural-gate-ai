"""Prompt versions and promotion."""

from collections.abc import Awaitable, Callable

from redis.exceptions import RedisError
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.core.logger import logger
from neural_gate.common.db.errors import NotFoundError, TeamNotFoundError
from neural_gate.common.db.repositories.prompt_repository import PromptRepository
from neural_gate.common.db.repositories.team_repository import TeamRepository
from neural_gate.common.prompt_template import find_variables
from neural_gate.common.redis_client import PROMPT_CHANNEL, get_redis
from neural_gate.control_plane.schemas import PromptCreate, PromptSummary, PromptVersionView

Announce = Callable[[str, str], Awaitable[object]]


async def publish(channel: str, message: str) -> None:
    await get_redis().publish(channel, message)


class PromptService:
    def __init__(self, session: AsyncSession, announce: Announce = publish) -> None:
        self._session = session
        self._prompts = PromptRepository(session)
        self._announce = announce

    async def add_version(self, team_id: int, data: PromptCreate) -> PromptVersionView:
        if await TeamRepository(self._session).get_team(team_id) is None:
            raise TeamNotFoundError(f"Team {team_id} does not exist")
        messages = [message.model_dump() for message in data.messages]
        entry = await self._prompts.add_version(team_id, data.name, messages)
        view = PromptVersionView(version=entry.version, messages=messages, variables=find_variables(messages))
        await self._session.commit()
        return view

    async def promote(self, team_id: int, name: str, version: int) -> None:
        """Make a version live. Running gateways switch at once, without a deploy."""
        prompt = await self._prompts.get(team_id, name, lock=True)
        if prompt is None or await self._prompts.find_version(team_id, name, version) is None:
            raise NotFoundError(f"Prompt '{name}' has no version {version}")
        previous, prompt.live_version = prompt.live_version, version
        self._session.add(prompt)
        await self._session.commit()
        logger.bind(team_id=team_id, prompt=name, previous=previous, live=version).info("Prompt promoted")
        try:
            await self._announce(PROMPT_CHANNEL, f"{team_id}:{name}")
        except (RedisError, OSError, TimeoutError) as exc:
            logger.warning(f"Promotion not announced; gateways pick it up when their cache expires: {exc!r}")

    async def list_prompts(self, team_id: int) -> list[PromptSummary]:
        summaries: dict[str, PromptSummary] = {}
        for prompt, version in await self._prompts.list_all(team_id):
            summary = summaries.setdefault(
                prompt.name, PromptSummary(name=prompt.name, live_version=prompt.live_version, versions=[])
            )
            summary.versions.append(
                PromptVersionView(
                    version=version.version,
                    messages=version.messages,
                    variables=find_variables(version.messages),
                )
            )
        return list(summaries.values())
