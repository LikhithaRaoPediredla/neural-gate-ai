"""The tools the model may call. Each works only on the signed-in customer's own orders."""

import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.core.logger import logger
from neural_gate.common.db.repositories.refund_repository import RefundRepository
from neural_gate.common.db.tables import AgentOrder, AgentRefund
from neural_gate.refund_agent.policy import Assessment, assess


class NoArguments(BaseModel):
    pass


class OrderArguments(BaseModel):
    order_id: str = Field(description="For example ORD-1001")


class ItemArguments(OrderArguments):
    items: list[str] = Field(
        default_factory=list, description="Names of the affected items. Empty means the whole order."
    )


class RefundArguments(ItemArguments):
    reason: Literal["missing_item", "wrong_item", "poor_quality", "order_cancelled"]


def rupees(paise: int) -> str:
    return f"₹{paise / 100:.2f}"


class RefundTools:
    def __init__(self, session: AsyncSession, customer: str, session_id: str) -> None:
        self._session = session
        self._orders = RefundRepository(session)
        self._customer = customer
        self._session_id = session_id

    async def call(self, name: str, arguments: str) -> dict[str, Any]:
        """Run one tool. Mistakes by the model come back as errors it can read and correct."""
        if name not in _TOOLS:
            return {"error": f"Unknown tool: {name}"}
        _, schema, run = _TOOLS[name]
        try:
            parsed = schema.model_validate(json.loads(arguments or "{}"))
        except (ValidationError, ValueError) as exc:
            return {"error": f"Invalid arguments: {exc}"[:500]}
        return await run(self, parsed)

    async def _list_orders(self, _: NoArguments) -> dict[str, Any]:
        return {"orders": [_summary(order) for order in await self._orders.orders(self._customer)]}

    async def _check_refund(self, arguments: ItemArguments) -> dict[str, Any]:
        order = await self._orders.order(arguments.order_id, self._customer)
        if order is None:
            return _not_found(arguments.order_id)
        existing = await self._orders.refund_for(order.id)
        return _describe(assess(order, arguments.items, existing, datetime.now(UTC)))

    async def _issue_refund(self, arguments: RefundArguments) -> dict[str, Any]:
        order = await self._orders.order(arguments.order_id, self._customer, lock=True)
        if order is None:
            return _not_found(arguments.order_id)
        existing = await self._orders.refund_for(order.id)
        result = assess(order, arguments.items, existing, datetime.now(UTC))
        if not result.allowed:
            await self._session.rollback()
            return _describe(result)
        status = "waiting_for_approval" if result.needs_approval else "refunded"
        self._session.add(
            AgentRefund(
                order_id=order.id,
                items=list(result.items),
                amount_paise=result.amount_paise,
                reason=arguments.reason,
                status=status,
                session_id=self._session_id,
            )
        )
        await self._session.commit()
        logger.bind(order_id=arguments.order_id, amount_paise=result.amount_paise, status=status).info(
            "Refund created"
        )
        return {**_describe(result), "status": status}


def _summary(order: AgentOrder) -> dict[str, Any]:
    items = [f"{i['quantity']} x {i['name']} ({rupees(i['paid_paise'])})" for i in order.items]
    closed = order.closed_at.isoformat(timespec="minutes") if order.closed_at else None
    return {
        "order_id": order.id,
        "restaurant": order.restaurant,
        "status": order.status,
        "delivered_or_cancelled_at": closed,
        "items": items,
    }


def _describe(result: Assessment) -> dict[str, Any]:
    if not result.allowed:
        return {"allowed": False, "explanation": result.explanation}
    return {
        "allowed": True,
        "explanation": result.explanation,
        "items": list(result.items),
        "amount": rupees(result.amount_paise),
        "needs_approval": result.needs_approval,
    }


def _not_found(order_id: str) -> dict[str, Any]:
    return {"error": f"This customer has no order {order_id}"}


Tool = tuple[str, type[BaseModel], Callable[[RefundTools, Any], Awaitable[dict[str, Any]]]]

_TOOLS: dict[str, Tool] = {
    "list_orders": ("List the customer's recent orders.", NoArguments, RefundTools._list_orders),
    "check_refund": (
        "Check whether items of an order can be refunded and how much that is. Changes nothing.",
        ItemArguments,
        RefundTools._check_refund,
    ),
    "issue_refund": (
        "Create the refund. Call this only after the customer has agreed to the checked amount.",
        RefundArguments,
        RefundTools._issue_refund,
    ),
}

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": schema.model_json_schema()},
    }
    for name, (description, schema, _) in _TOOLS.items()
]
