"""The refund rules. They are code, so no conversation can change them."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from neural_gate.common.db.tables import AgentOrder, AgentRefund

REFUND_WINDOW = timedelta(hours=48)
APPROVAL_ABOVE_PAISE = 500_00


@dataclass(frozen=True, slots=True)
class Assessment:
    allowed: bool
    explanation: str
    items: tuple[str, ...] = ()
    amount_paise: int = 0
    needs_approval: bool = False


def assess(order: AgentOrder, wanted: list[str], existing: AgentRefund | None, now: datetime) -> Assessment:
    """Decide whether these items can be refunded, and how much that is. No items means the whole order."""
    if existing:
        return _refuse(f"This order already has a refund with status '{existing.status}'.")
    if order.status not in ("delivered", "cancelled_by_restaurant") or order.closed_at is None:
        return _refuse("The order has not been delivered yet, so it cannot be refunded.")
    if now - order.closed_at > REFUND_WINDOW:
        hours = REFUND_WINDOW // timedelta(hours=1)
        return _refuse(f"The {hours}-hour refund period for this order has ended.")
    if order.status == "cancelled_by_restaurant" or not wanted:
        chosen = order.items
    else:
        chosen = []
        for name in wanted:
            matches = [i for i in order.items if name.strip().casefold() in i["name"].casefold()]
            if not name.strip() or len(matches) != 1:
                names = ", ".join(i["name"] for i in order.items)
                return _refuse(f"'{name}' does not match exactly one item. The order contains: {names}.")
            if matches[0] not in chosen:
                chosen.append(matches[0])
    amount = sum(item["paid_paise"] for item in chosen)
    needs_approval = amount > APPROVAL_ABOVE_PAISE
    explanation = "A person must approve this amount." if needs_approval else "Can be refunded at once."
    return Assessment(True, explanation, tuple(i["name"] for i in chosen), amount, needs_approval)


def _refuse(explanation: str) -> Assessment:
    return Assessment(False, explanation)
