"""Refund agent entry point."""

import json
import uuid
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field
from sqlmodel.ext.asyncio.session import AsyncSession

from neural_gate.common.core import health
from neural_gate.common.core.admin_auth import require_admin
from neural_gate.common.core.config import get_settings
from neural_gate.common.core.logger import logger
from neural_gate.common.db.repositories.refund_repository import RefundRepository
from neural_gate.common.db.session import close_database, get_session, get_session_factory
from neural_gate.common.pii.redactor import redact_text
from neural_gate.common.redis_client import close_redis, get_redis
from neural_gate.refund_agent.agent import GatewayCallError, RefundAgent
from neural_gate.refund_agent.setup import demo_orders, keep_demo_orders_fresh, prepare
from neural_gate.refund_agent.tools import RefundTools

CONVERSATION_TTL_SECONDS = 3600
MAX_CONVERSATION_MESSAGES = 60
GATEWAY_TIMEOUT_SECONDS = 180.0

router = APIRouter(prefix="/agent", tags=["Refund agent"], dependencies=[Depends(require_admin)])


class ChatRequest(BaseModel):
    """``customer`` stands in for the identity a real app takes from its own sign-in."""

    customer: str
    message: str = Field(min_length=1, max_length=2000)
    session_id: str | None = Field(default=None, max_length=64)


class ChatReply(BaseModel):
    session_id: str
    reply: str
    steps: list[dict[str, Any]]


class Decision(BaseModel):
    approve: bool


@router.post("/chat")
async def chat(
    data: ChatRequest, request: Request, session: AsyncSession = Depends(get_session)
) -> ChatReply:
    if data.session_id is None:
        await keep_demo_orders_fresh(session)
    session_id = data.session_id or f"agent-{uuid.uuid4().hex[:16]}"
    # The customer is part of the key, so nobody can continue another customer's conversation.
    key = f"agent:{data.customer}:{session_id}"
    history: list[dict[str, Any]] = json.loads(await get_redis().get(key) or "[]")
    if len(history) >= MAX_CONVERSATION_MESSAGES:
        raise HTTPException(409, "This conversation is too long. Please start a new one.")
    history.append({"role": "user", "content": redact_text(data.message)[0]})
    tools = RefundTools(session, data.customer, session_id)
    agent: RefundAgent = request.app.state.agent
    failure: GatewayCallError | None = None
    try:
        reply, steps = await agent.reply(history, data.customer, session_id, tools.call)
    except GatewayCallError as exc:
        failure = exc
    # Saved after a gateway failure too, because a refund may already have been created. After any
    # other error the last good conversation is kept: this one may contain an unanswered tool call.
    await get_redis().set(key, json.dumps(history, ensure_ascii=False), ex=CONVERSATION_TTL_SECONDS)
    if failure:
        raise HTTPException(502, str(failure)) from failure
    return ChatReply(session_id=session_id, reply=reply, steps=steps)


@router.get("/orders")
async def list_orders(session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    return [order.model_dump(mode="json") for order in await RefundRepository(session).orders()]


@router.get("/refunds")
async def list_refunds(session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
    return [refund.model_dump(mode="json") for refund in await RefundRepository(session).refunds()]


@router.post("/refunds/{refund_id}/decision")
async def decide_refund(
    refund_id: int, data: Decision, session: AsyncSession = Depends(get_session)
) -> dict[str, str]:
    """A person approves or rejects a refund above the automatic limit."""
    refund = await RefundRepository(session).refund(refund_id)
    if refund is None:
        raise HTTPException(404, f"Refund {refund_id} does not exist")
    if refund.status != "waiting_for_approval":
        raise HTTPException(409, f"Refund {refund_id} is already {refund.status}")
    status = refund.status = "refunded" if data.approve else "rejected"
    session.add(refund)
    await session.commit()
    return {"status": status}


@router.post("/reset", status_code=204)
async def reset_orders(session: AsyncSession = Depends(get_session)) -> None:
    """Restore the demonstration orders and delete all refunds."""
    await RefundRepository(session).replace_orders(demo_orders(datetime.now(UTC)))
    await session.commit()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    async with get_session_factory()() as session:
        api_key = await prepare(session)
    async with httpx.AsyncClient(
        base_url=get_settings().gateway_url, timeout=GATEWAY_TIMEOUT_SECONDS
    ) as client:
        app.state.agent = RefundAgent(client, api_key)
        logger.info("Refund agent started")
        yield
    await close_redis()
    await close_database()


app = FastAPI(title="Tomato Refund Agent", version="0.1.0", lifespan=lifespan)
app.include_router(router)
app.include_router(health.router)
