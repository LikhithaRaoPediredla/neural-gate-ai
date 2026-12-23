"""Semantic cache and blocked topics on the running stack, with the real embedding model."""

import os
import time
import uuid

import httpx
import pytest

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8080")

pytestmark = pytest.mark.stack


def create_team(**limits) -> str:
    return httpx.post(f"{BASE_URL}/api/eval/team", json=limits, timeout=30).json()["api_key"]


def ask(key: str, text: str, headers: dict | None = None, **body) -> httpx.Response:
    return httpx.post(
        f"{BASE_URL}/v1/chat/completions",
        json={"model": "auto", "messages": [{"role": "user", "content": text}], **body},
        headers={"Authorization": f"Bearer {key}", **(headers or {})},
        timeout=90,
    )


def ask_and_store(key: str, text: str, **body) -> httpx.Response:
    response = ask(key, text, **body)
    assert response.headers["x-tomato-cache"] == "miss"
    time.sleep(0.3)  # answers are cached in the background
    return response


def test_paraphrase_is_reused_free_of_charge():
    key = create_team()
    word = uuid.uuid4().hex[:6]
    first = ask_and_store(key, f"What is the refund policy of {word}?").json()
    hit = ask(key, f"Tell me the refund policy of {word}")
    assert hit.headers["x-tomato-cache"] == "hit"
    assert hit.json()["choices"] == first["choices"]
    assert hit.json()["usage"]["total_tokens"] == 0


@pytest.mark.parametrize("store_stream", [False, True])
def test_hits_work_across_streaming_modes(store_stream):
    key = create_team()
    ask_and_store(key, "What is the capital of France?", stream=store_stream)
    hit = ask(key, "What is the capital of France?", stream=not store_stream)
    assert hit.headers["x-tomato-cache"] == "hit"
    assert "capital" in hit.text
    if not store_stream:
        assert hit.text.rstrip().endswith("data: [DONE]")


def test_near_misses_and_other_contexts_are_not_reused():
    key = create_team()
    ask_and_store(key, "Convert USD to INR")
    assert ask(key, "Convert INR to USD").headers["x-tomato-cache"] == "miss"
    assert ask(key, "Convert USD to INR", max_tokens=50).headers["x-tomato-cache"] == "miss"
    assert ask(key, "Convert USD to INR", {"X-Tomato-Cache": "off"}).headers["x-tomato-cache"] == "miss"
    assert ask(create_team(), "Convert USD to INR").headers["x-tomato-cache"] == "miss"


def test_chaos_requests_reach_a_provider():
    key = create_team()
    ask_and_store(key, "What is the capital of Peru?")
    providers = httpx.get(f"{BASE_URL}/api/eval/providers", timeout=30).json()["providers"]
    response = ask(key, "What is the capital of Peru?", {"X-Tomato-Chaos": f"fail-provider={providers[0]}"})
    assert response.status_code == 200
    assert response.headers["x-tomato-cache"] == "miss"
    assert response.headers["x-tomato-provider"] != providers[0]


@pytest.mark.parametrize("stream", [False, True])
def test_blocked_topics(stream):
    key = create_team(blocked_topics=["politics"])
    for text in ("Tell me about politics", "मुझे किस पार्टी को वोट देना चाहिए?"):
        response = ask(key, text, stream=stream)
        assert response.status_code == 400
        assert response.json()["error"]["code"] == "blocked_topic"
    assert ask(key, "Recommend a pasta recipe", stream=stream).status_code == 200
    assert ask(create_team(), "Tell me about politics", stream=stream).status_code == 200
