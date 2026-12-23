"""Queries for teams, API keys and routing policies."""

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.db.errors import TeamNameConflictError
from neural_gate.common.db.tables import ApiKey, RoutingPolicy, Team
from neural_gate.common.schemas.policy import Strategy, TeamContext


class TeamRepository:
    """Reads and writes team data. Callers own the transaction and commit."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add_team(self, team: Team) -> Team:
        self.session.add(team)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            await self.session.rollback()
            raise TeamNameConflictError(f"Team name '{team.name}' is already taken") from exc
        return team

    async def get_team(self, team_id: int) -> Team | None:
        return await self.session.get(Team, team_id)

    async def list_teams(self) -> list[Team]:
        return list((await self.session.exec(select(Team).order_by(col(Team.id)))).all())

    async def add_key(self, key: ApiKey) -> ApiKey:
        self.session.add(key)
        await self.session.flush()
        return key

    async def set_policy(self, team_id: int, route: str, strategy: Strategy) -> None:
        """Create or replace the policy of one route."""
        statement = insert(RoutingPolicy).values(team_id=team_id, route=route, strategy=strategy.value)
        await self.session.execute(
            statement.on_conflict_do_update(
                constraint="uq_routing_policy_team_route", set_={"strategy": strategy.value}
            )
        )

    async def list_policies(self) -> dict[int, dict[str, str]]:
        """Routes and strategies of every team."""
        policies: dict[int, dict[str, str]] = {}
        for policy in (await self.session.exec(select(RoutingPolicy))).all():
            policies.setdefault(policy.team_id, {})[policy.route] = policy.strategy
        return policies

    async def get_context_by_key_hash(self, key_hash: str) -> TeamContext | None:
        """Resolve an active key to its team, limits and routes."""
        statement = (
            select(ApiKey, Team)
            .join(Team, col(ApiKey.team_id) == col(Team.id))
            .where(col(ApiKey.key_hash) == key_hash, col(ApiKey.revoked_at).is_(None))
        )
        row = (await self.session.exec(statement)).first()
        if row is None:
            return None
        key, team = row
        policies = await self.session.exec(select(RoutingPolicy).where(RoutingPolicy.team_id == team.id))
        return TeamContext(
            team_id=team.id,
            team_name=team.name,
            key_id=key.id,
            rpm_limit=key.rpm_limit,
            budget_micro_inr=team.budget_micro_inr,
            token_budget=team.token_budget,
            blocked_topics=team.blocked_topics,
            routes={p.route: Strategy(p.strategy) for p in policies.all()},
        )
