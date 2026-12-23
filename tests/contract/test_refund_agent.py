"""The refund agent against the running stack, and its refund tool against real Postgres."""

import asyncio
import os
import time
import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.core.config import get_settings
from neural_gate.refund_agent.tools import RefundTools

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8080")
TOKEN = os.environ.get("ADMIN_API_TOKEN", "")

pytestmark = [pytest.mark.stack, pytest.mark.skipif(not TOKEN, reason="ADMIN_API_TOKEN is not set")]


@pytest.fixture
def admin():
    headers = {"Authorization": f"Bearer {TOKEN}"}
    with httpx.Client(base_url=BASE_URL, headers=headers, timeout=60) as client:
        assert client.post("/agent/reset").status_code == 204
        yield client
        client.post("/agent/reset")


async def call_tool(customer: str, name: str, arguments: str) -> dict:
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    try:
        async with async_sessionmaker(engine, class_=AsyncSession)() as session:
            return await RefundTools(session, customer, "test").call(name, arguments)
    finally:
        await engine.dispose()


def test_a_conversation_uses_tools_and_leaves_traces(admin):
    first = admin.post("/agent/chat", json={"customer": "Asha", "message": "My naan was missing"})
    assert first.status_code == 200, first.text
    reply = first.json()
    assert reply["steps"][0]["tool"] == "list_orders"
    assert [o["order_id"] for o in reply["steps"][0]["result"]["orders"]] == [
        "ORD-1001",
        "ORD-1002",
        "ORD-1003",
    ]

    for _ in range(50):
        traces = admin.get("/api/traces", params={"session_id": reply["session_id"]}).json()
        if len(traces) == 2:
            break
        time.sleep(0.2)
    assert len(traces) == 2
    assert {t["prompt_name"] for t in traces} == {"refund-agent"}


async def test_simultaneous_refunds_pay_once(admin):
    arguments = '{"order_id": "ORD-1001", "items": ["Garlic Naan"], "reason": "missing_item"}'
    results = await asyncio.gather(*(call_tool("Asha", "issue_refund", arguments) for _ in range(5)))
    assert sum(result["allowed"] for result in results) == 1
    refunds = admin.get("/agent/refunds").json()
    assert [(r["amount_paise"], r["status"]) for r in refunds] == [(120_00, "refunded")]


async def test_another_customers_order_is_invisible(admin):
    arguments = '{"order_id": "ORD-2002", "reason": "order_cancelled"}'
    assert "no order" in (await call_tool("Asha", "issue_refund", arguments))["error"]
    assert admin.get("/agent/refunds").json() == []


async def test_a_large_refund_waits_for_a_person(admin):
    arguments = '{"order_id": "ORD-2001", "reason": "wrong_item"}'
    assert (await call_tool("Ravi", "issue_refund", arguments))["status"] == "waiting_for_approval"
    path = f"/agent/refunds/{admin.get('/agent/refunds').json()[0]['id']}/decision"
    assert admin.post(path, json={"approve": True}).json() == {"status": "refunded"}
    assert admin.post(path, json={"approve": False}).status_code == 409


def test_the_agent_needs_the_admin_token():
    body = {"customer": "Asha", "message": uuid.uuid4().hex}
    assert httpx.post(f"{BASE_URL}/agent/chat", json=body, timeout=30).status_code == 401


async def test_old_demo_orders_are_restored_for_a_new_conversation(admin):
    engine = create_async_engine(get_settings().database_url, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.execute(text("UPDATE agent_order SET closed_at = closed_at - interval '3 days'"))
    await engine.dispose()
    arguments = '{"order_id": "ORD-1001"}'
    assert not (await call_tool("Asha", "check_refund", arguments))["allowed"]
    assert admin.post("/agent/chat", json={"customer": "Asha", "message": "hi"}).status_code == 200
    assert (await call_tool("Asha", "check_refund", arguments))["allowed"]
