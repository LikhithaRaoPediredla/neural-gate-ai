"""Liveness and readiness probes shared by every HTTP service."""

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from neural_gate.common.core.logger import logger
from neural_gate.common.db.session import ping_database
from neural_gate.common.redis_client import get_redis

HEALTH_CHECK_TIMEOUT_SECONDS = 3.0

router = APIRouter(tags=["Health"])


@router.get("/health/live")
async def liveness() -> dict[str, str]:
    """The process is up. Never touches dependencies, so an outage does not cause restarts."""
    return {"status": "alive"}


@router.get("/health/ready")
async def readiness() -> JSONResponse:
    """200 when Postgres and Redis answer, 503 otherwise."""

    async def check(name: str, probe) -> tuple[str, str]:
        try:
            await asyncio.wait_for(probe(), timeout=HEALTH_CHECK_TIMEOUT_SECONDS)
            return name, "ok"
        except Exception as exc:
            logger.warning(f"Readiness check failed for {name}: {exc!r}")
            return name, "error"

    checks = dict(await asyncio.gather(check("database", ping_database), check("redis", get_redis().ping)))
    healthy = all(status == "ok" for status in checks.values())
    return JSONResponse(
        {"status": "healthy" if healthy else "unhealthy", **checks}, status_code=200 if healthy else 503
    )
