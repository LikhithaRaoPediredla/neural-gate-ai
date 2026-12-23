from datetime import UTC, datetime, timedelta

import pytest

from neural_gate.common.db.tables import AgentRefund
from neural_gate.refund_agent.policy import assess
from neural_gate.refund_agent.setup import demo_orders

NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)
ORDERS = {order.id: order for order in demo_orders(NOW)}


def test_only_the_named_items_are_refunded():
    result = assess(ORDERS["ORD-1001"], ["garlic naan"], None, NOW)
    assert (result.allowed, result.items, result.amount_paise) == (True, ("Garlic Naan",), 120_00)
    assert not result.needs_approval


def test_naming_an_item_twice_pays_once():
    assert assess(ORDERS["ORD-1001"], ["naan", "Garlic Naan"], None, NOW).amount_paise == 120_00


def test_no_items_means_the_whole_order():
    assert assess(ORDERS["ORD-1001"], [], None, NOW).amount_paise == 490_00


def test_large_amounts_need_a_person():
    assert assess(ORDERS["ORD-2001"], [], None, NOW).needs_approval


def test_a_cancelled_order_is_refunded_in_full():
    assert assess(ORDERS["ORD-2002"], ["anything"], None, NOW).amount_paise == 340_00


@pytest.mark.parametrize(
    ("order_id", "items", "reason"),
    [
        ("ORD-1002", [], "period"),
        ("ORD-1003", [], "not been delivered"),
        ("ORD-1001", ["pizza"], "exactly one"),
        ("ORD-1001", ["a"], "exactly one"),
        ("ORD-1001", [" "], "exactly one"),
    ],
)
def test_refusals(order_id, items, reason):
    result = assess(ORDERS[order_id], items, None, NOW)
    assert not result.allowed
    assert reason in result.explanation


def test_the_period_ends_after_48_hours():
    order = ORDERS["ORD-1001"]
    assert assess(order, [], None, order.closed_at + timedelta(hours=48)).allowed
    assert not assess(order, [], None, order.closed_at + timedelta(hours=48, seconds=1)).allowed


def test_a_second_refund_is_refused():
    existing = AgentRefund(
        order_id="ORD-1001", items=[], amount_paise=1, reason="x", status="rejected", session_id="s"
    )
    assert not assess(ORDERS["ORD-1001"], [], existing, NOW).allowed
