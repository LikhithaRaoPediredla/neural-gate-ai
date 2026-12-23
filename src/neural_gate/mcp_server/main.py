"""MCP server: lets MCP clients use the platform as tools.

It holds no credentials: every call is made with the credential the client sent. With a team API
key, the model tools work, under that team's limits, budget and guardrails. With the admin token,
the reports about all teams work.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from neural_gate.common.core.config import get_settings
from neural_gate.common.core.logger import logger
from neural_gate.common.periods import Period

TIMEOUT_SECONDS = 180.0
MAX_TEAMS = 50
TRACE_FIELDS = ("created_at", "team_name", "status", "error", "model", "latency_ms", "cache_hit", "attempts")

_client = httpx.AsyncClient(timeout=TIMEOUT_SECONDS)
server = MCPServer(
    "tomato-ai-platform",
    instructions=(
        "With a team API key: ask models, run saved prompts and see the team's usage. "
        "With the admin token: report on the spend, latency and errors of all teams."
    ),
)


async def _call(context: Context, method: str, url: str, body: dict[str, Any] | None = None) -> Any:
    """Forward the request with the caller's own credential."""
    headers = {"Authorization": (context.headers or {}).get("authorization", "")}
    try:
        response = await _client.request(method, url, json=body, headers=headers)
    except httpx.HTTPError as exc:
        raise ToolError("The platform cannot be reached") from exc
    data = response.json()
    if response.is_error:
        error = data.get("error") or {"code": response.status_code, "message": data.get("detail")}
        raise ToolError(f"{error.get('code')}: {error.get('message')}")
    return data


async def _chat(context: Context, body: dict[str, Any]) -> dict[str, Any]:
    data = await _call(context, "POST", f"{get_settings().gateway_url}/v1/chat/completions", body)
    return {
        "answer": data["choices"][0]["message"].get("content") or "",
        "model": data["model"],
        "tokens": data["usage"]["total_tokens"],
    }


@server.tool()
async def ask_model(message: str, context: Context, system: str = "", model: str = "auto") -> dict[str, Any]:
    """Ask a language model. "auto" follows the team's routing policy, with automatic fallback."""
    messages = [{"role": "system", "content": system}] if system else []
    return await _chat(
        context, {"model": model, "messages": [*messages, {"role": "user", "content": message}]}
    )


@server.tool()
async def use_prompt(
    name: str,
    context: Context,
    variables: dict[str, str] | None = None,
    message: str = "",
    version: int | None = None,
    model: str = "auto",
) -> dict[str, Any]:
    """Run one of the team's saved prompts. Without a version, the live one is used."""
    prompt: dict[str, Any] = {"name": name, "variables": variables or {}}
    if version is not None:
        prompt["version"] = version
    messages = [{"role": "user", "content": message}] if message else []
    return await _chat(context, {"model": model, "prompt": prompt, "messages": messages})


@server.tool()
async def list_models(context: Context) -> list[str]:
    """List the models this platform offers."""
    return [
        model["id"]
        for model in (await _call(context, "GET", f"{get_settings().gateway_url}/v1/models"))["data"]
    ]


@server.tool()
async def team_usage(context: Context) -> dict[str, Any]:
    """Show what the team has spent this month and what is left of its budget."""
    return await _call(context, "GET", f"{get_settings().gateway_url}/v1/usage")


@server.tool()
async def compare_teams(context: Context, period: Period = Period.TODAY) -> dict[str, Any]:
    """Compare all teams over a calendar period, highest spend first. Needs the admin token.

    Answers questions such as "which team spent the most yesterday?". Each team has its spend in
    rupees, requests, errors, tokens, cache hits, and median (p50) and p95 latency.
    """
    url = f"{get_settings().control_plane_url}/api/stats/teams?period={period}"
    report = await _call(context, "GET", url)
    return {**report, "team_count": len(report["teams"]), "teams": report["teams"][:MAX_TEAMS]}


@server.tool()
async def recent_requests(context: Context, team_id: int | None = None) -> list[dict[str, Any]]:
    """Show the latest requests, of one team or of all, with every provider tried. Needs the admin token."""
    team = "" if team_id is None else f"&team_id={team_id}"
    traces = await _call(context, "GET", f"{get_settings().control_plane_url}/api/traces?limit=20{team}")
    return [{field: trace[field] for field in TRACE_FIELDS} for trace in traces]


class RequireKey:
    """Refuses requests without a credential before they reach the protocol handler."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not scope["path"].startswith("/health"):
            authorization = Request(scope).headers.get("authorization", "")
            if not authorization.lower().startswith("bearer "):
                message = "Send a team API key or the admin token as 'Authorization: Bearer <key>'"
                response = JSONResponse({"error": message}, 401, {"WWW-Authenticate": "Bearer"})
                await response(scope, receive, send)
                return
        await self._app(scope, receive, send)


async def _live(_: Request) -> JSONResponse:
    return JSONResponse({"status": "alive"})


def create_app() -> ASGIApp:
    # Stateless, so any replica can answer any request. The host check guards servers on a
    # developer's own machine that have no authentication; this one requires a key.
    app = server.streamable_http_app(
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    app.routes.append(Route("/health/live", _live))
    run_protocol = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(starlette: Any) -> AsyncGenerator[None, None]:
        async with run_protocol(starlette):
            logger.info("MCP server started")
            yield
        await _client.aclose()

    app.router.lifespan_context = lifespan
    return RequireKey(app)


app = create_app()
