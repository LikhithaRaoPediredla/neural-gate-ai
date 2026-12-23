"""Protects administrative routes with ADMIN_API_TOKEN."""

import secrets

from fastapi import Header, HTTPException

from neural_gate.common.core.config import get_settings


async def require_admin(authorization: str | None = Header(default=None)) -> None:
    """Fails closed: without a configured token, no admin request is accepted."""
    expected = get_settings().admin_api_token
    if not expected:
        raise HTTPException(status_code=503, detail="ADMIN_API_TOKEN is not configured")
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not secrets.compare_digest(token.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Invalid admin token")
