"""API key generation and hashing."""

import hashlib
import secrets

KEY_PREFIX = "tmt_"


def generate_api_key() -> str:
    return KEY_PREFIX + secrets.token_urlsafe(32)


def hash_api_key(key: str) -> str:
    """Keys carry 256 random bits, so a fast unsalted hash is safe and cheap on the hot path."""
    return hashlib.sha256(key.encode()).hexdigest()
