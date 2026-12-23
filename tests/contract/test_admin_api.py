"""The admin API against real Postgres, and its effect on routing."""

import os
import time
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
    created = admin.post(
        "/api/teams", json={"name": name, "budget_inr": 12.5, "blocked_topics": ["politics"]}
    )
    assert created.status_code == 201
    team = created.json()
    assert admin.post("/api/teams", json={"name": name}).status_code == 409

    listed = next(t for t in admin.get("/api/teams").json() if t["name"] == name)
    assert listed["budget_inr"] == 12.5
    assert listed["blocked_topics"] == ["politics"]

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


def wait_for_traces(admin, team_id: int, count: int) -> list[dict]:
    for _ in range(50):
        traces = admin.get("/api/traces", params={"team_id": team_id}).json()
        if len(traces) >= count:
            return traces
        time.sleep(0.1)
    raise AssertionError(f"only {len(traces)} of {count} traces arrived")


def test_traces_match_what_clients_were_told(admin):
    name = f"team-{uuid.uuid4().hex[:8]}"
    team = admin.post("/api/teams", json={"name": name, "rpm": 4}).json()
    bodies = [chat(team["api_key"], "auto") for _ in range(5)]
    assert [b.status_code for b in bodies] == [200] * 4 + [429]

    traces = wait_for_traces(admin, team["team_id"], 5)
    assert {t["request_id"] for t in traces} == {b.headers["x-request-id"] for b in bodies}
    told = sum(b.json()["usage"]["total_tokens"] for b in bodies[:4])
    assert sum(t["prompt_tokens"] + t["completion_tokens"] for t in traces) == told

    row = next(t for t in admin.get("/api/stats").json()["teams"] if t["team_id"] == team["team_id"])
    assert (row["requests"], row["rejected"], row["errors"], row["tokens"]) == (5, 1, 0, told)
    assert row["spend_inr"] > 0
    assert row["p95_ms"] >= row["p50_ms"] > 0


def test_timeseries_agrees_with_the_totals(admin):
    query = {"hours": 24}
    points = admin.get("/api/stats/timeseries", params=query).json()["points"]
    totals = admin.get("/api/stats", params=query).json()["totals"]
    assert 0 < len(points) <= 61
    assert sum(p["requests"] for p in points) == pytest.approx(totals["requests"], rel=0.05)
    team = admin.get("/api/stats", params=query).json()["teams"][0]
    one = admin.get("/api/stats", params={**query, "team_id": team["team_id"]}).json()
    assert [t["team_id"] for t in one["teams"]] == [team["team_id"]]


def test_limits_can_be_changed_and_removed(admin):
    team = admin.post("/api/teams", json={"name": f"team-{uuid.uuid4().hex[:8]}", "budget_inr": 5}).json()
    path = f"/api/teams/{team['team_id']}"

    def current() -> dict:
        return next(t for t in admin.get("/api/teams").json() if t["team_id"] == team["team_id"])

    assert admin.patch(path, json={"blocked_topics": ["politics"]}).status_code == 204
    assert (current()["budget_inr"], current()["blocked_topics"]) == (5, ["politics"])
    assert admin.patch(path, json={"budget_inr": None}).status_code == 204
    assert (current()["budget_inr"], current()["routes"]) == (None, {"default": "cheapest"})


def test_dashboard_is_served_with_a_strict_policy():
    page = httpx.get(f"{BASE_URL}/admin", follow_redirects=True, timeout=30)
    assert page.status_code == 200
    assert "default-src 'self'" in page.headers["content-security-policy"]
    script = httpx.get(f"{BASE_URL}/admin/app.js", timeout=30)
    assert "javascript" in script.headers["content-type"]
