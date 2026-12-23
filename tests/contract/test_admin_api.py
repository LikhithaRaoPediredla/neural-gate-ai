"""The admin API against real Postgres, and its effect on routing."""

import os
import uuid

import httpx
import pytest

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8080")
TOKEN = os.environ.get("ADMIN_API_TOKEN", "")

pytestmark = [pytest.mark.stack, pytest.mark.skipif(not TOKEN, reason="ADMIN_API_TOKEN is not set")]


@pytest.fixture
def admin():
    headers = {"Authorization": f"Bearer {TOKEN}"}
    with httpx.Client(base_url=BASE_URL, headers=headers, timeout=30) as client:
        yield client


def chat(key: str, model: str) -> httpx.Response:
    body = {"model": model, "messages": [{"role": "user", "content": "Say hello"}]}
    headers = {"Authorization": f"Bearer {key}"}
    return httpx.post(f"{BASE_URL}/v1/chat/completions", json=body, headers=headers, timeout=90)


def test_team_lifecycle(admin):
    name = f"team-{uuid.uuid4().hex[:8]}"
    created = admin.post("/api/teams", json={"name": name, "budget_inr": 12.5, "blocked_topics": ["x"]})
    assert created.status_code == 201
    team = created.json()
    assert admin.post("/api/teams", json={"name": name}).status_code == 409

    listed = next(t for t in admin.get("/api/teams").json() if t["name"] == name)
    assert listed["budget_inr"] == 12.5
    assert listed["blocked_topics"] == ["x"]

    # Set before the first call, because the gateway caches a team for a few seconds.
    for strategy in ("fastest", "best_quality"):
        policy = {"route": "support", "strategy": strategy}
        assert admin.put(f"/api/teams/{team['team_id']}/policy", json=policy).status_code == 200
    best, cheapest = chat(team["api_key"], "support"), chat(team["api_key"], "auto")
    assert best.status_code == cheapest.status_code == 200
    assert best.json()["model"] != cheapest.json()["model"]

    second = admin.post(f"/api/teams/{team['team_id']}/keys", json={"rpm": 5}).json()["api_key"]
    assert chat(second, "auto").status_code == 200


def test_unknown_team(admin):
    assert admin.post("/api/teams/999999999/keys", json={}).status_code == 404
