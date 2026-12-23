"""Prompt registry and evaluations on the running stack."""

import time

import httpx
import pytest

from tests.contract.test_admin_api import BASE_URL, TOKEN, admin  # noqa: F401 - admin is a fixture

pytestmark = [pytest.mark.stack, pytest.mark.skipif(not TOKEN, reason="ADMIN_API_TOKEN is not set")]


@pytest.fixture
def team(admin):  # noqa: F811
    created = httpx.post(f"{BASE_URL}/api/eval/team", timeout=30).json()
    newest = max(admin.get("/api/teams").json(), key=lambda t: t["team_id"])
    return newest["team_id"], created["api_key"]


def add_version(admin, team_id: int, text: str) -> int:  # noqa: F811
    body = {"name": "reply", "messages": [{"role": "user", "content": text}]}
    response = admin.post(f"/api/teams/{team_id}/prompts", json=body)
    assert response.status_code == 201
    return response.json()["version"]


def use_prompt(key: str, **prompt) -> httpx.Response:
    body = {"model": "auto", "prompt": {"name": "reply", "variables": {"item": "shoes"}, **prompt}}
    headers = {"Authorization": f"Bearer {key}"}
    return httpx.post(f"{BASE_URL}/v1/chat/completions", json=body, headers=headers, timeout=60)


def test_promotion_takes_effect_without_a_deploy(admin, team):  # noqa: F811
    team_id, key = team
    assert add_version(admin, team_id, "Refund {{ item }}?") == 1
    assert add_version(admin, team_id, "Kindly refund {{ item }}?") == 2
    for _ in range(6):  # both workers have version 1 in memory
        assert use_prompt(key).headers["x-tomato-prompt"] == "reply@1"
    assert use_prompt(key, version=2).headers["x-tomato-prompt"] == "reply@2"

    path = f"/api/teams/{team_id}/prompts/reply/promote"
    assert admin.post(path, json={"version": 2}).status_code == 200
    time.sleep(0.5)
    for _ in range(6):
        response = use_prompt(key)
        assert response.headers["x-tomato-prompt"] == "reply@2"
        assert "Kindly refund shoes?" in response.json()["choices"][0]["message"]["content"]
    assert admin.post(path, json={"version": 9}).status_code == 404


def test_evaluation_compares_versions_and_models(admin, team):  # noqa: F811
    team_id, _ = team
    add_version(admin, team_id, "Refund {{ item }}?")
    add_version(admin, team_id, "Kindly refund {{ item }}?")
    cases = [
        {"variables": {"item": "shoes"}, "expected": "kindly refund shoes"},
        {"variables": {"item": "a hat"}, "expected": "refund a hat"},
    ]
    assert admin.put(f"/api/teams/{team_id}/datasets", json={"name": "d", "cases": cases}).status_code == 200
    models = ["mock-a-small", "mock-b-large"]
    run = {"prompt": "reply", "dataset": "d", "versions": [1, 2], "models": models}
    assert admin.post(f"/api/teams/{team_id}/evals", json={**run, "models": ["nope"]}).status_code == 404
    started = admin.post(f"/api/teams/{team_id}/evals", json=run)
    assert started.status_code == 202

    path = f"/api/teams/{team_id}/evals/{started.json()['run_id']}"
    for _ in range(100):
        detail = admin.get(path).json()
        if detail["status"] not in ("queued", "running"):
            break
        time.sleep(0.2)
    assert (detail["status"], detail["completed"], detail["total"]) == ("finished", 8, 8)
    accuracy = {(row["version"], row["model"]): row["accuracy"] for row in detail["comparison"]}
    assert accuracy == {(v, m): a for v, a in ((1, 0.5), (2, 1.0)) for m in models}
    assert all(row["cost_inr"] > 0 and row["median_latency_ms"] > 0 for row in detail["comparison"])
