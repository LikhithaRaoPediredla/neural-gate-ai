"""Control plane entry point: settings for teams, keys and policies."""

from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette_context import plugins
from starlette_context.middleware import RawContextMiddleware

from neural_gate.common.core import health
from neural_gate.common.core.config import get_settings
from neural_gate.common.core.logger import logger
from neural_gate.common.db.errors import ConflictError, NotFoundError
from neural_gate.common.db.session import close_database
from neural_gate.common.redis_client import close_redis
from neural_gate.control_plane.api import eval_hook_routes, prompt_routes, stats_routes, team_routes

STATIC_DIR = Path(__file__).parent / "static"
# The dashboard holds the admin token, so it may only run its own scripts and call its own API.
CONTENT_POLICY = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"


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

    @app.get("/admin", include_in_schema=False)
    async def open_dashboard() -> RedirectResponse:
        return RedirectResponse("/admin/")

    app.mount("/admin", StaticFiles(directory=STATIC_DIR, html=True), name="dashboard")

    @app.middleware("http")
    async def protect_dashboard(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        if request.url.path.startswith("/admin"):
            response.headers["Content-Security-Policy"] = CONTENT_POLICY
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.exception_handler(NotFoundError)
    async def handle_not_found(_: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(ConflictError)
    async def handle_conflict(_: Request, exc: ConflictError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    return app


app = create_app()
