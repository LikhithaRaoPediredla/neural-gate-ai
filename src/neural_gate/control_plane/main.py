"""Control plane entry point: settings for teams, keys and policies."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette_context import plugins
from starlette_context.middleware import RawContextMiddleware

from neural_gate.common.core import health
from neural_gate.common.core.config import get_settings
from neural_gate.common.core.logger import logger
from neural_gate.common.db.errors import ConflictError, NotFoundError
from neural_gate.common.db.session import close_database
from neural_gate.common.redis_client import close_redis
from neural_gate.control_plane.api import eval_hook_routes, prompt_routes, stats_routes, team_routes


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None, None]:
    logger.bind(eval_hooks=get_settings().eval_hooks_enabled).info("Control plane started")
    yield
    await close_redis()
    await close_database()


def create_app() -> FastAPI:
    app = FastAPI(title="NeuralGate Control Plane", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        RawContextMiddleware, plugins=(plugins.RequestIdPlugin(force_new_uuid=True, validate=False),)
    )
    app.include_router(team_routes.router)
    app.include_router(prompt_routes.router)
    app.include_router(stats_routes.router)
    app.include_router(health.router)
    if get_settings().eval_hooks_enabled:
        app.include_router(eval_hook_routes.router)

    @app.exception_handler(NotFoundError)
    async def handle_not_found(_: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(ConflictError)
    async def handle_conflict(_: Request, exc: ConflictError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    return app


app = create_app()
