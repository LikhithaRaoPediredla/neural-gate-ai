"""The agent loop: ask the model, run the tools it picks, repeat until it answers."""

import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from neural_gate.common.core.logger import logger
from neural_gate.refund_agent.tools import TOOL_DEFINITIONS

PROMPT_NAME = "refund-agent"
MAX_MODEL_CALLS = 8
GAVE_UP = "Sorry, I could not finish this. A member of our support team will take over."

# Version 1 of the registered prompt. Later versions are made and promoted in the dashboard.
FIRST_PROMPT = """You are the refund assistant of Tomato, a food delivery service. \
You are talking to {{ customer }}, who is signed in.

- Use the tools for every fact about orders and refunds. Never guess an amount or a rule.
- Find out which order and which items are affected, and what was wrong with them.
- Check the refund first. Tell the customer the items and the amount, and ask them to confirm.
- Create the refund only after they agree. If it needs approval, say that a person will review it.
- If a refund is not allowed, explain why, kindly. The rules have no exceptions.
- Only help with orders and refunds. Keep replies to a few short sentences, in the customer's language."""

ToolCall = Callable[[str, str], Awaitable[dict[str, Any]]]


class GatewayCallError(Exception):
    """The gateway did not answer the agent."""


class RefundAgent:
    def __init__(self, client: httpx.AsyncClient, api_key: str) -> None:
        self._client = client
        self._api_key = api_key

    async def reply(
        self, history: list[dict[str, Any]], customer: str, session_id: str, call_tool: ToolCall
    ) -> tuple[str, list[dict[str, Any]]]:
        """Answer the last message. Extends ``history`` in place; returns the reply and the tool steps."""
        steps: list[dict[str, Any]] = []
        for _ in range(MAX_MODEL_CALLS):
            message = await self._ask(history, customer, session_id)
            history.append(message)
            calls = message.get("tool_calls") or []
            if not calls:
                return message.get("content") or GAVE_UP, steps
            for call in calls:
                name, arguments = call["function"]["name"], call["function"].get("arguments") or "{}"
                result = await call_tool(name, arguments)
                steps.append({"tool": name, "arguments": arguments, "result": result})
                content = json.dumps(result, ensure_ascii=False)
                history.append({"role": "tool", "tool_call_id": call["id"], "content": content})
        logger.bind(session_id=session_id).warning("Agent stopped at its step limit")
        history.append({"role": "assistant", "content": GAVE_UP})
        return GAVE_UP, steps

    async def _ask(self, history: list[dict[str, Any]], customer: str, session_id: str) -> dict[str, Any]:
        body = {
            "model": "auto",
            "prompt": {"name": PROMPT_NAME, "variables": {"customer": customer}},
            "messages": history,
            "tools": TOOL_DEFINITIONS,
        }
        headers = {"Authorization": f"Bearer {self._api_key}", "X-Tomato-Session": session_id}
        try:
            response = await self._client.post("/v1/chat/completions", json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise GatewayCallError("The gateway cannot be reached") from exc
        if response.is_error:
            detail = response.json().get("error", {}).get("message", "unknown error")
            raise GatewayCallError(f"The gateway refused the request: {detail}")
        return response.json()["choices"][0]["message"]
