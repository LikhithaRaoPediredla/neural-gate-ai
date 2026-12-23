"""Shared HTTP client so provider calls reuse pooled keep-alive connections.

Building a client per call pays DNS, TCP and TLS every time. One client per process
keeps a pool per host. The Anthropic SDK manages its own pool in the same way.
"""

import httpx

from neural_gate.common.core.config import get_settings

_client: httpx.AsyncClient | None = None


def get_http_client() -> httpx.AsyncClient:
    """Return the process-wide client, creating it on first use."""
    global _client
    if _client is None:
        settings = get_settings()
        _client = httpx.AsyncClient(
            timeout=httpx.Timeout(
                settings.provider_total_timeout_seconds, connect=settings.http_connect_timeout_seconds
            ),
            limits=httpx.Limits(
                max_connections=settings.http_max_connections,
                max_keepalive_connections=settings.http_max_keepalive_connections,
                keepalive_expiry=settings.http_keepalive_expiry_seconds,
            ),
        )
    return _client


async def close_http_client() -> None:
    """Close the shared client (application shutdown)."""
    global _client
    client, _client = _client, None
    if client is not None:
        await client.aclose()
