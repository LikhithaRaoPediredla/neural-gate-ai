"""POST /v1/chat/completions."""

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import Response
from starlette_context import context

from neural_gate.common.schemas.openai import ChatCompletionRequest
from neural_gate.common.schemas.policy import TeamContext
from neural_gate.gateway.auth import require_team
from neural_gate.gateway.routing.chaos import parse_chaos_header

router = APIRouter(prefix="/v1", tags=["Chat"])


@router.post("/chat/completions", response_model=None)
async def create_chat_completion(
    payload: ChatCompletionRequest,
    request: Request,
    team: TeamContext = Depends(require_team),
    x_tomato_chaos: str | None = Header(default=None),
) -> Response:
    return await request.app.state.pipeline.handle(
        payload, team, parse_chaos_header(x_tomato_chaos), context.get("X-Request-ID", "")
    )
