"""The MCP server through a real MCP client."""

import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import httpx
import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8080")
TOKEN = os.environ.get("ADMIN_API_TOKEN", "")

pytestmark = pytest.mark.stack


def new_key(**limits) -> str:
    return httpx.post(f"{BASE_URL}/api/eval/team", json=limits, timeout=30).json()["api_key"]


@asynccontextmanager
async def connect(key: str) -> AsyncGenerator[Client, None]:
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {key}"}, timeout=60) as http:
        async with Client(streamable_http_client(f"{BASE_URL}/mcp", http_client=http)) as client:
            yield client


async def test_tools_work_with_the_teams_key():
    async with connect(new_key(budget_inr=5)) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert {"ask_model", "use_prompt", "team_usage", "compare_teams"} <= names

        answer = await client.call_tool("ask_model", {"message": "Hello from MCP"})
        assert not answer.is_error
        assert "Hello from MCP" in answer.structured_content["answer"]

        usage = (await client.call_tool("team_usage", {})).structured_content
        assert usage["tokens"] == answer.structured_content["tokens"]
        assert usage["budget_inr"] == 5


async def test_team_limits_apply():
    async with connect(new_key(rpm=1)) as client:
        assert not (await client.call_tool("ask_model", {"message": "one"})).is_error
        refused = await client.call_tool("ask_model", {"message": "two"})
        assert refused.is_error
        assert "rate_limit_exceeded" in refused.content[0].text


async def test_an_invalid_key_is_refused():
    async with connect("wrong") as client:
        result = await client.call_tool("ask_model", {"message": "hi"})
        assert result.is_error
        assert "invalid_api_key" in result.content[0].text


def test_a_key_is_required():
    assert httpx.post(f"{BASE_URL}/mcp", json={}, timeout=30).status_code == 401


@pytest.mark.skipif(not TOKEN, reason="ADMIN_API_TOKEN is not set")
async def test_reports_on_all_teams_need_the_admin_token():
    async with connect(new_key()) as client:
        assert (await client.call_tool("compare_teams", {})).is_error
    async with connect(TOKEN) as client:
        report = (await client.call_tool("compare_teams", {"period": "today"})).structured_content
        spend = [team["spend_inr"] for team in report["teams"]]
        assert spend == sorted(spend, reverse=True)
        yesterday = await client.call_tool("compare_teams", {"period": "yesterday"})
        assert not yesterday.is_error
        assert yesterday.structured_content["until"] == report["since"]
        assert not (await client.call_tool("recent_requests", {})).is_error
