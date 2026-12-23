"""Load test: concurrent streams, and how much time the gateway adds to each request.

    docker compose run --rm --no-deps tests python scripts/load_test.py

Overhead is the gateway's own time up to the first token: everything except waiting for the
provider. The gateway reports it for each response in X-Tomato-Overhead-Ms. Needs EVAL_HOOKS_ENABLED
on the target. Every question is different, so no request is spared work by an exact cache hit.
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
    first_byte_ms: list[float] = field(default_factory=list)
    failures: int = 0
    seconds: float = 0.0


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


async def stream_once(client: httpx.AsyncClient, headers: dict[str, str], result: Result) -> None:
    question = f"Ticket {uuid.uuid4().hex[:8]}: what are the rules for {random.choice(TOPICS)}?"  # noqa: S311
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


async def run(options: argparse.Namespace, pause: float, headers: dict[str, str], limits: dict) -> Result:
    result = Result()
    connections = httpx.Limits(max_connections=options.streams, max_keepalive_connections=options.streams)
    async with httpx.AsyncClient(base_url=options.url, timeout=60, limits=connections) as client:
        created = await client.post("/api/eval/team", json=limits)
        created.raise_for_status()
        headers = {"Authorization": f"Bearer {created.json()['api_key']}", **headers}
        await asyncio.gather(*(stream_once(client, headers, Result()) for _ in range(options.streams)))
        started = time.perf_counter()

        async def worker() -> None:
            while time.perf_counter() - started < options.seconds:
                await stream_once(client, headers, result)
                await asyncio.sleep(random.uniform(0, 2 * pause))  # noqa: S311

        await asyncio.gather(*(worker() for _ in range(options.streams)))
        result.seconds = time.perf_counter() - started
    return result


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--url", default=os.environ.get("BASE_URL", "http://localhost:8080"))
    parser.add_argument("--streams", type=int, default=50)
    parser.add_argument("--seconds", type=float, default=10)
    options = parser.parse_args()
    scenarios = [
        ("All features, 1 s pause", 1.0, {}, {"blocked_topics": ["politics"], "budget_inr": 1000}),
        ("Cache on, no pause", 0.0, {}, {"budget_inr": 1000}),
        ("All features, no pause", 0.0, {}, {"blocked_topics": ["politics"], "budget_inr": 1000}),
        ("Cache off, no pause", 0.0, {"X-Tomato-Cache": "off"}, {"budget_inr": 1000}),
    ]
    print(f"{options.streams} concurrent streams, {options.seconds:g} s each\n")
    print("| Scenario | Requests | Per second | Failed | Overhead p50 | p95 | p99 | First byte p95 |")
    print("|---|---|---|---|---|---|---|---|")
    for name, pause, headers, limits in scenarios:
        result = await run(options, pause, headers, limits)
        count = len(result.overhead_ms)
        overhead = [f"{percentile(result.overhead_ms, f):.1f} ms" for f in (0.5, 0.95, 0.99)]
        first_byte = f"{percentile(result.first_byte_ms, 0.95):.0f} ms"
        rate = f"{count / result.seconds:.0f}"
        print(
            "|",
            " | ".join([name, str(count), rate, str(result.failures), *overhead, first_byte]),
            "|",
            flush=True,
        )


if __name__ == "__main__":
    asyncio.run(main())
