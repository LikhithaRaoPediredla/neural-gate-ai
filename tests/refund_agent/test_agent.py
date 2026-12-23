import json

import httpx
import pytest

from neural_gate.refund_agent.agent import GAVE_UP, MAX_MODEL_CALLS, GatewayCallError, RefundAgent
from neural_gate.refund_agent.tools import TOOL_DEFINITIONS, RefundTools

CALL = {"id": "c1", "type": "function", "function": {"name": "list_orders", "arguments": "{}"}}


def agent(*messages: dict, seen: list | None = None) -> RefundAgent:
    """An agent whose gateway returns these messages in turn, then repeats the last one."""
    remaining = list(messages)

    def answer(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        message = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        return httpx.Response(200, json={"choices": [{"message": message}]})

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer), base_url="http://gateway")
    return RefundAgent(client, "key")


async def run_tool(name: str, arguments: str) -> dict:
    return {"orders": ["ORD-1"]}


async def test_tool_results_go_back_to_the_model():
    seen: list[httpx.Request] = []
    history = [{"role": "user", "content": "Where is my order?"}]
    wants_tool = {"role": "assistant", "content": None, "tool_calls": [CALL]}
    final = {"role": "assistant", "content": "It is ORD-1."}
    reply, steps = await agent(wants_tool, final, seen=seen).reply(history, "Asha", "s1", run_tool)
    assert reply == "It is ORD-1."
    assert steps == [{"tool": "list_orders", "arguments": "{}", "result": {"orders": ["ORD-1"]}}]
    assert [m["role"] for m in history] == ["user", "assistant", "tool", "assistant"]
    assert history[2]["tool_call_id"] == "c1"
    assert {request.headers["x-tomato-session"] for request in seen} == {"s1"}
    assert json.loads(seen[0].content)["prompt"]["variables"] == {"customer": "Asha"}


async def test_an_endless_loop_is_stopped():
    seen: list[httpx.Request] = []
    wants_tool = {"role": "assistant", "content": None, "tool_calls": [CALL]}
    reply, _ = await agent(wants_tool, seen=seen).reply([], "Asha", "s1", run_tool)
    assert reply == GAVE_UP
    assert len(seen) == MAX_MODEL_CALLS


async def test_gateway_errors_are_reported():
    transport = httpx.MockTransport(lambda _: httpx.Response(429, json={"error": {"message": "slow down"}}))
    broken = RefundAgent(httpx.AsyncClient(transport=transport, base_url="http://gateway"), "key")
    with pytest.raises(GatewayCallError, match="slow down"):
        await broken.reply([], "Asha", "s1", run_tool)


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("delete_everything", "{}"),
        ("check_refund", "not json"),
        ("check_refund", "{}"),
        ("issue_refund", '{"order_id": "ORD-1001", "reason": "because"}'),
    ],
)
async def test_bad_tool_calls_become_readable_errors(name, arguments):
    assert "error" in await RefundTools(None, "Asha", "s1").call(name, arguments)


def test_the_model_cannot_choose_the_customer_or_the_amount():
    for tool in TOOL_DEFINITIONS:
        assert not {"customer", "amount"} & set(tool["function"]["parameters"].get("properties", {}))
