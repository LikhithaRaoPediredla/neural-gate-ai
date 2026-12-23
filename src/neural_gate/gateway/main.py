"""Gateway entry point: the hot path."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from starlette_context import plugins
from starlette_context.middleware import RawContextMiddleware

from neural_gate.common.core import health
from neural_gate.common.core.config import get_settings
from neural_gate.common.core.logger import logger
from neural_gate.common.core.provider_config import get_price_book, load_enabled_providers
from neural_gate.common.db.session import close_database
from neural_gate.common.redis_client import close_redis, get_redis
from neural_gate.gateway.api import chat_routes, model_routes
from neural_gate.gateway.auth import Authenticator
from neural_gate.gateway.cache.semantic_cache import SemanticCache
from neural_gate.gateway.embedder import Embedder
from neural_gate.gateway.errors import register_error_handlers
from neural_gate.gateway.guardrails.topics import TopicGuard
from neural_gate.gateway.judge import Judge
from neural_gate.gateway.limits.budget import BudgetGuard
from neural_gate.gateway.limits.rate_limit import RateLimiter
from neural_gate.gateway.pipeline import ChatPipeline
from neural_gate.gateway.prompts import PromptStore
from neural_gate.gateway.providers.http_pool import close_http_client
from neural_gate.gateway.providers.registry import build_providers
from neural_gate.gateway.routing.executor import Executor
from neural_gate.gateway.routing.policy import LatencyTracker, Router
from neural_gate.gateway.tracing import TraceExporter


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    settings = get_settings()
    specs = load_enabled_providers(settings)
    if not specs:
        logger.error("No provider is enabled: set provider API keys, or ENABLE_MOCK_PROVIDERS=true")
    providers = build_providers(specs, settings)
    latency = LatencyTracker()
    app.state.authenticator = Authenticator()
    app.state.router = Router(specs, get_price_book(), latency)
    redis = get_redis()
    exporter = TraceExporter(redis)
    exporter.start()
    embedder = Embedder()
    embedder.load()
    executor = Executor(providers, redis, latency, settings)
    judge = Judge(app.state.router, executor, settings.judge_timeout_seconds)
    cache = SemanticCache(
        embedder,
        judge,
        ttl_seconds=settings.cache_ttl_seconds,
        min_similarity=settings.cache_min_similarity,
        lookup_timeout_seconds=settings.cache_lookup_timeout_seconds,
    )
    app.state.budget = BudgetGuard(redis)
    prompts = PromptStore()
    prompts.start(redis)
    app.state.pipeline = ChatPipeline(
        app.state.router,
        executor,
        RateLimiter(redis),
        app.state.budget,
        exporter,
        prompts,
        TopicGuard(embedder, judge),
        cache if settings.cache_enabled else None,
    )
    logger.bind(providers=list(providers)).info("Gateway started")
    yield
    await app.state.pipeline.drain()
    await exporter.stop()
    prompts.stop()
    embedder.close()
    for provider in providers.values():
        await provider.close()
    await close_http_client()
    await close_redis()
    await close_database()
    logger.info("Gateway stopped")


def create_app() -> FastAPI:
    app = FastAPI(title="NeuralGate Gateway", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        RawContextMiddleware, plugins=(plugins.RequestIdPlugin(force_new_uuid=True, validate=False),)
    )
    register_error_handlers(app)
    app.include_router(chat_routes.router)
    app.include_router(model_routes.router)
    app.include_router(health.router)
    return app


app = create_app()
