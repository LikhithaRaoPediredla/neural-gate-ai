"""Resolves an API key to its team, with a short in-memory cache."""

import time
from collections.abc import Awaitable, Callable

from fastapi import Request

from neural_gate.common.core.api_keys import hash_api_key
from neural_gate.common.core.config import get_settings
from neural_gate.common.core.logger import logger
from neural_gate.common.db.repositories.team_repository import TeamRepository
from neural_gate.common.db.session import get_session_factory
from neural_gate.common.schemas.policy import TeamContext
from neural_gate.gateway.errors import GatewayError

MAX_CACHED_KEYS = 10_000

KeyLoader = Callable[[str], Awaitable[TeamContext | None]]


async def load_from_database(key_hash: str) -> TeamContext | None:
    async with get_session_factory()() as session:
        return await TeamRepository(session).get_context_by_key_hash(key_hash)


class Authenticator:
    """Caches known keys only, so a newly created key works on its first request.

    If the database is down, an expired entry is still used: a control-plane outage
    must not reject teams the gateway already knows.
    """

    def __init__(
        self,
        loader: KeyLoader = load_from_database,
        ttl_seconds: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._loader = loader
        self._ttl = get_settings().auth_cache_ttl_seconds if ttl_seconds is None else ttl_seconds
        self._clock = clock
        self._cache: dict[str, tuple[float, TeamContext]] = {}

    async def authenticate(self, authorization: str | None) -> TeamContext:
        scheme, _, key = (authorization or "").partition(" ")
        key = key.strip()
        if scheme.lower() != "bearer" or not key:
            raise _unauthorized("Missing API key. Send it as 'Authorization: Bearer <key>'.")

        key_hash = hash_api_key(key)
        cached = self._cache.get(key_hash)
        if cached and cached[0] > self._clock():
            return cached[1]
        try:
            team = await self._loader(key_hash)
        except Exception as exc:
            if cached:
                logger.warning(f"Key lookup failed; using the cached team: {exc!r}")
                return cached[1]
            logger.error(f"Key lookup failed: {exc!r}")
            raise GatewayError(
                503, "Key lookup is unavailable", error_type="server_error", code="auth_unavailable"
            ) from exc
        if team is None:
            self._cache.pop(key_hash, None)
            raise _unauthorized("Invalid API key.")
        if len(self._cache) >= MAX_CACHED_KEYS:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key_hash] = (self._clock() + self._ttl, team)
        return team


def _unauthorized(message: str) -> GatewayError:
    return GatewayError(
        401,
        message,
        error_type="authentication_error",
        code="invalid_api_key",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def require_team(request: Request) -> TeamContext:
    """FastAPI dependency: the authenticated caller."""
    return await request.app.state.authenticator.authenticate(request.headers.get("authorization"))
