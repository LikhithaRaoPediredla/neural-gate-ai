import pytest

from neural_gate.gateway.auth import Authenticator
from neural_gate.gateway.errors import GatewayError


class Loader:
    def __init__(self, team):
        self.team = team
        self.calls = 0
        self.error: Exception | None = None

    async def __call__(self, key_hash):
        self.calls += 1
        assert len(key_hash) == 64
        if self.error:
            raise self.error
        return self.team


async def test_known_keys_are_cached_until_the_ttl(team, clock):
    loader = Loader(team)
    auth = Authenticator(loader, ttl_seconds=10, clock=clock)
    assert await auth.authenticate("Bearer k") is team
    await auth.authenticate("bearer k")
    assert loader.calls == 1
    clock.now += 11
    loader.team = None  # revoked
    with pytest.raises(GatewayError) as error:
        await auth.authenticate("Bearer k")
    assert error.value.status_code == 401


async def test_unknown_keys_are_not_cached(team, clock):
    loader = Loader(None)
    auth = Authenticator(loader, ttl_seconds=10, clock=clock)
    with pytest.raises(GatewayError):
        await auth.authenticate("Bearer k")
    loader.team = team
    assert await auth.authenticate("Bearer k") is team


async def test_cached_teams_survive_a_database_outage(team, clock):
    loader = Loader(team)
    auth = Authenticator(loader, ttl_seconds=10, clock=clock)
    await auth.authenticate("Bearer k")
    clock.now += 11
    loader.error = OSError("down")
    assert await auth.authenticate("Bearer k") is team
    with pytest.raises(GatewayError) as error:
        await auth.authenticate("Bearer other")
    assert error.value.status_code == 503


@pytest.mark.parametrize("header", [None, "", "Bearer", "Bearer  ", "Basic abc", "abc"])
async def test_malformed_headers_are_rejected(team, header):
    with pytest.raises(GatewayError) as error:
        await Authenticator(Loader(team)).authenticate(header)
    assert error.value.status_code == 401
