"""Load test: concurrent streams, and how much time the gateway adds to each request.

    export MOCK_FIRST_TOKEN_MS=400 MOCK_TOKEN_INTERVAL_MS=60    # the pace of a real model
    docker compose up -d --wait gateway
    docker compose run --rm --no-deps tests python scripts/load_test.py

Overhead is the gateway's own time up to the first token, as it reports in X-Tomato-Overhead-Ms:
everything except waiting for a model. The small model that settles unclear topics is a model too;
the time to the first byte includes it. Needs EVAL_HOOKS_ENABLED on the target. Every question is
different, so no request is spared work by an exact cache hit.
"""

import argparse
import asyncio
import os
import random
import time
import uuid
from dataclasses import dataclass, field

import httpx

TOPICS = ["refunds", "late deliveries", "gift cards", "allergies", "large orders", "cancelled orders"]


@dataclass
class Result:
    overhead_ms: list[float] = field(default_factory=list)
    judge_ms: list[float] = field(default_factory=list)
    first_byte_ms: list[float] = field(default_factory=list)
    failures: int = 0
    seconds: float = 0.0


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


async def stream_once(client: httpx.AsyncClient, headers: dict[str, str], result: Result) -> None:
    # The mock provider echoes the question, so its length sets how long the stream lasts.
    topics = ", ".join(random.choices(TOPICS, k=random.randint(1, 8)))  # noqa: S311
    question = f"Ticket {uuid.uuid4().hex[:8]}: what are the rules for {topics}?"
    body = {"model": "auto", "stream": True, "messages": [{"role": "user", "content": question}]}
    started = time.perf_counter()
    first_byte = None
    async with client.stream("POST", "/v1/chat/completions", json=body, headers=headers) as response:
        finished = False
        async for line in response.aiter_lines():
            first_byte = first_byte or time.perf_counter()
            finished = finished or line == "data: [DONE]"
    if response.status_code != 200 or not finished:
        result.failures += 1
        return
    result.first_byte_ms.append((first_byte - started) * 1000)
    result.overhead_ms.append(float(response.headers["x-tomato-overhead-ms"]))
    result.judge_ms.append(float(response.headers["x-tomato-judge-ms"]))


async def run(options: argparse.Namespace, headers: dict[str, str], limits: dict, *, burst: bool) -> Result:
    """Keep all streams busy, started at different moments. In a burst, start them all at once, in waves."""
    result = Result()
    connections = httpx.Limits(max_connections=options.streams, max_keepalive_connections=options.streams)
    async with httpx.AsyncClient(base_url=options.url, timeout=60, limits=connections) as client:
        created = await client.post("/api/eval/team", json=limits)
        created.raise_for_status()
        headers = {"Authorization": f"Bearer {created.json()['api_key']}", **headers}
        await asyncio.gather(*(stream_once(client, headers, Result()) for _ in range(options.streams)))
        started = time.perf_counter()

        async def worker() -> None:
            await asyncio.sleep(random.uniform(0, 2))  # noqa: S311
            while time.perf_counter() - started < options.seconds:
                await stream_once(client, headers, result)

        if burst:
            while time.perf_counter() - started < options.seconds:
                await asyncio.gather(*(stream_once(client, headers, result) for _ in range(options.streams)))
        else:
            await asyncio.gather(*(worker() for _ in range(options.streams)))
        result.seconds = time.perf_counter() - started
    return result


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--url", default=os.environ.get("BASE_URL", "http://localhost:8080"))
    parser.add_argument("--streams", type=int, default=50)
    parser.add_argument("--seconds", type=float, default=8)
    options = parser.parse_args()
    topics = {"blocked_topics": ["politics"]}
    scenarios = [
        ("Cache off", {"X-Tomato-Cache": "off"}, {}, False),
        ("Cache on", {}, {}, False),
        ("Cache, blocked topics", {}, topics, False),
        ("Cache on, all at once", {}, {}, True),
        ("Cache, blocked topics, all at once", {}, topics, True),
    ]
    print(f"{options.streams} concurrent streams, {options.seconds:g} s each\n")
    print(
        "| Scenario | Requests | Per second | Failed | Overhead p50 | p95 | p99 "
        "| Asked small model | First byte p95 |"
    )
    print("|---|---|---|---|---|---|---|---|---|")
    for name, headers, limits, burst in scenarios:
        result = await run(options, headers, limits, burst=burst)
        count = len(result.overhead_ms)
        overhead = [f"{percentile(result.overhead_ms, f):.1f} ms" for f in (0.5, 0.95, 0.99)]
        asked = f"{sum(ms > 0 for ms in result.judge_ms) / count:.0%}"
        first_byte = f"{percentile(result.first_byte_ms, 0.95):.0f} ms"
        rate = f"{count / result.seconds:.0f}"
        print(
            "|",
            " | ".join([name, str(count), rate, str(result.failures), *overhead, asked, first_byte]),
            "|",
            flush=True,
        )


if __name__ == "__main__":
    asyncio.run(main())
