"""Queries for the refund agent's orders. Callers own the transaction and commit."""

from sqlalchemy import delete
from sqlmodel import col, select
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.db.tables import AgentOrder, AgentRefund


class RefundRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def orders(self, customer: str | None = None) -> list[AgentOrder]:
        statement = select(AgentOrder).order_by(col(AgentOrder.id))
        if customer is not None:
            statement = statement.where(AgentOrder.customer == customer)
        return list((await self.session.exec(statement)).all())

    async def order(self, order_id: str, customer: str, *, lock: bool = False) -> AgentOrder | None:
        """Return one of this customer's orders. ``lock`` holds back concurrent refunds of it."""
        statement = select(AgentOrder).where(AgentOrder.id == order_id, AgentOrder.customer == customer)
        return (await self.session.exec(statement.with_for_update() if lock else statement)).first()

    async def refund_for(self, order_id: str) -> AgentRefund | None:
        return (await self.session.exec(select(AgentRefund).where(AgentRefund.order_id == order_id))).first()

    async def refunds(self) -> list[AgentRefund]:
        return list((await self.session.exec(select(AgentRefund).order_by(col(AgentRefund.id).desc()))).all())

    async def refund(self, refund_id: int) -> AgentRefund | None:
        return (
            await self.session.exec(select(AgentRefund).where(AgentRefund.id == refund_id).with_for_update())
        ).first()

    async def replace_orders(self, orders: list[AgentOrder]) -> None:
        await self.session.execute(delete(AgentOrder))
        self.session.add_all(orders)
        await self.session.flush()
