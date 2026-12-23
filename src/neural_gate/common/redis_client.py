"""One pooled Redis client per process."""

from redis.asyncio import BlockingConnectionPool, Redis

from neural_gate.common.core.config import get_settings

# Carries "team_id:prompt_name" whenever a prompt version goes live.
PROMPT_CHANNEL = "prompt-changes"

_client: Redis | None = None


def get_redis() -> Redis:
    """Return the process-wide client, creating it on first use."""
    global _client
    if _client is None:
        settings = get_settings()
        pool = BlockingConnectionPool.from_url(
            settings.redis_url,
            max_connections=settings.redis_max_connections,
            timeout=settings.redis_timeout_seconds,
            socket_timeout=settings.redis_timeout_seconds,
            socket_connect_timeout=settings.redis_timeout_seconds,
            decode_responses=True,
        )
        _client = Redis.from_pool(pool)
    return _client


async def close_redis() -> None:
    """Close the shared client (application shutdown)."""
    global _client
    client, _client = _client, None
    if client is not None:
        await client.aclose()
