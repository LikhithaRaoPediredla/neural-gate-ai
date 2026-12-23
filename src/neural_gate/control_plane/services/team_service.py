"""Business rules for teams, keys and routing policies."""

from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.core.api_keys import KEY_PREFIX, generate_api_key, hash_api_key
from neural_gate.common.core.logger import logger
from neural_gate.common.db.errors import TeamNotFoundError
from neural_gate.common.db.repositories.team_repository import TeamRepository
from neural_gate.common.db.tables import ApiKey, Team
from neural_gate.common.pricing import MICRO_PER_INR
from neural_gate.common.schemas.policy import DEFAULT_ROUTE, Strategy
from neural_gate.control_plane.schemas import TeamCreate, TeamCreated, TeamSummary

VISIBLE_KEY_CHARS = len(KEY_PREFIX) + 4


class TeamService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._teams = TeamRepository(session)

    async def create_team(self, data: TeamCreate) -> TeamCreated:
        """Create a team with its default route and first key, in one transaction."""
        budget = None if data.budget_inr is None else round(data.budget_inr * MICRO_PER_INR)
        team = await self._teams.add_team(
            Team(
                name=data.name,
                budget_micro_inr=budget,
                token_budget=data.token_budget,
                blocked_topics=data.blocked_topics,
            )
        )
        await self._teams.set_policy(team.id, DEFAULT_ROUTE, data.strategy)
        key = await self._add_key(team.id, data.rpm)
        await self._session.commit()
        logger.bind(team_id=team.id).info("Team created")
        return TeamCreated(team_id=team.id, name=team.name, api_key=key)

    async def create_key(self, team_id: int, rpm: int | None) -> str:
        await self._require_team(team_id)
        key = await self._add_key(team_id, rpm)
        await self._session.commit()
        return key

    async def set_policy(self, team_id: int, route: str, strategy: Strategy) -> None:
        await self._require_team(team_id)
        await self._teams.set_policy(team_id, route, strategy)
        await self._session.commit()

    async def list_teams(self) -> list[TeamSummary]:
        return [
            TeamSummary(
                team_id=team.id,
                name=team.name,
                budget_inr=None if team.budget_micro_inr is None else team.budget_micro_inr / MICRO_PER_INR,
                token_budget=team.token_budget,
                blocked_topics=team.blocked_topics,
            )
            for team in await self._teams.list_teams()
        ]

    async def _add_key(self, team_id: int, rpm: int | None) -> str:
        key = generate_api_key()
        await self._teams.add_key(
            ApiKey(
                team_id=team_id,
                key_hash=hash_api_key(key),
                key_prefix=key[:VISIBLE_KEY_CHARS],
                rpm_limit=rpm,
            )
        )
        return key

    async def _require_team(self, team_id: int) -> None:
        if await self._teams.get_team(team_id) is None:
            raise TeamNotFoundError(f"Team {team_id} does not exist")
