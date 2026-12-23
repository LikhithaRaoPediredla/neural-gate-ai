"""Prepares what the agent needs at start-up: its team, key, prompt and demonstration orders."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, text, update
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.core.api_keys import KEY_PREFIX, generate_api_key, hash_api_key
from neural_gate.common.db.repositories.prompt_repository import PromptRepository
from neural_gate.common.db.repositories.refund_repository import RefundRepository
from neural_gate.common.db.repositories.team_repository import TeamRepository
from neural_gate.common.db.tables import AgentOrder, ApiKey, Team
from neural_gate.common.pricing import MICRO_PER_INR
from neural_gate.common.schemas.policy import DEFAULT_ROUTE, Strategy
from neural_gate.refund_agent.agent import FIRST_PROMPT, PROMPT_NAME

TEAM_NAME = "refund-agent"
MONTHLY_BUDGET_INR = 100
REQUESTS_PER_MINUTE = 60
SETUP_LOCK = 7_310_001
DEMO_ORDERS_MAX_AGE = timedelta(hours=24)


async def prepare(session: AsyncSession) -> str:
    """Return a new API key for the agent's team. Settings changed by an admin are kept."""
    await _lock(session)
    teams = TeamRepository(session)
    team = (await session.exec(select(Team).where(Team.name == TEAM_NAME))).first()
    if team is None:
        team = await teams.add_team(
            Team(name=TEAM_NAME, budget_micro_inr=MONTHLY_BUDGET_INR * MICRO_PER_INR, blocked_topics=[])
        )
        await teams.set_policy(team.id, DEFAULT_ROUTE, Strategy.CHEAPEST)
    team_id = team.id
    prompts = PromptRepository(session)
    if await prompts.get(team_id, PROMPT_NAME) is None:
        await prompts.add_version(team_id, PROMPT_NAME, [{"role": "system", "content": FIRST_PROMPT}])
    await _restore_if_old(session)

    # Only the hash of a key is stored, so every start uses a new one and retires the old.
    await session.execute(
        update(ApiKey)
        .where(col(ApiKey.team_id) == team_id, col(ApiKey.revoked_at).is_(None))
        .values(revoked_at=func.now())
    )
    key = generate_api_key()
    await teams.add_key(
        ApiKey(
            team_id=team_id,
            key_hash=hash_api_key(key),
            key_prefix=key[: len(KEY_PREFIX) + 4],
            rpm_limit=REQUESTS_PER_MINUTE,
        )
    )
    await session.commit()
    return key


async def keep_demo_orders_fresh(session: AsyncSession) -> None:
    """Restore the demonstration orders once a day; otherwise all would outlive the refund period."""
    await _lock(session)
    await _restore_if_old(session)
    await session.commit()


async def _restore_if_old(session: AsyncSession) -> None:
    now = datetime.now(UTC)
    repository = RefundRepository(session)
    closed = [order.closed_at for order in await repository.orders() if order.closed_at]
    if not closed or now - max(closed) > DEMO_ORDERS_MAX_AGE:
        session.expunge_all()
        await repository.replace_orders(demo_orders(now))


async def _lock(session: AsyncSession) -> None:
    await (await session.connection()).execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": SETUP_LOCK})


def demo_orders(now: datetime) -> list[AgentOrder]:
    """One order for each rule: refundable, too old, on its way, needing approval, and cancelled."""

    def order(
        number: int, customer: str, restaurant: str, status: str, hours_ago: float | None, *items: tuple
    ) -> AgentOrder:
        return AgentOrder(
            id=f"ORD-{number}",
            customer=customer,
            restaurant=restaurant,
            status=status,
            closed_at=None if hours_ago is None else now - timedelta(hours=hours_ago),
            items=[{"name": n, "quantity": q, "paid_paise": rupees * 100} for n, q, rupees in items],
        )

    return [
        order(
            1001,
            "Asha",
            "Punjab Kitchen",
            "delivered",
            3,
            ("Paneer Butter Masala", 1, 280),
            ("Garlic Naan", 2, 120),
            ("Gulab Jamun", 1, 90),
        ),
        order(1002, "Asha", "Dosa Corner", "delivered", 120, ("Masala Dosa", 2, 240)),
        order(1003, "Asha", "Wok Express", "on_the_way", None, ("Hakka Noodles", 1, 210)),
        order(
            2001, "Ravi", "Biryani House", "delivered", 1, ("Family Biryani Bucket", 1, 899), ("Raita", 1, 80)
        ),
        order(2002, "Ravi", "Pizza Point", "cancelled_by_restaurant", 2, ("Farmhouse Pizza", 1, 340)),
    ]
