from httpx import ASGITransport, AsyncClient

from neural_gate.common.core.config import Settings
from neural_gate.control_plane import main
from neural_gate.control_plane.api import dependencies


def client(monkeypatch, **values) -> AsyncClient:
    settings = Settings(_env_file=None, **values)
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(dependencies, "get_settings", lambda: settings)
    return AsyncClient(transport=ASGITransport(app=main.create_app()), base_url="http://test")


async def test_eval_hooks_are_absent_unless_enabled(monkeypatch):
    off = client(monkeypatch, eval_hooks_enabled=False)
    assert (await off.get("/api/eval/providers")).status_code == 404
    on = client(monkeypatch, eval_hooks_enabled=True)
    assert (await on.get("/api/eval/providers")).status_code == 200


async def test_admin_api_fails_closed(monkeypatch):
    headers = {"Authorization": "Bearer guess"}
    unset = client(monkeypatch, admin_api_token="")
    assert (await unset.get("/api/teams", headers=headers)).status_code == 503
    wrong = client(monkeypatch, admin_api_token="right")
    assert (await wrong.get("/api/teams", headers=headers)).status_code == 401
    assert (await wrong.get("/api/teams")).status_code == 401
