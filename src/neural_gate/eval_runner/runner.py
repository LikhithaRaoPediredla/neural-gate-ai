"""Runs evaluations through the gateway, like any other client.

Costs, limits, guardrails and traces therefore apply exactly as they do in production.
"""

import asyncio
import time
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import func

from neural_gate.common.core.api_keys import KEY_PREFIX, generate_api_key, hash_api_key
from neural_gate.common.core.logger import logger
from neural_gate.common.db.repositories.eval_repository import EvalRepository
from neural_gate.common.db.repositories.team_repository import TeamRepository
from neural_gate.common.db.session import get_session_factory
from neural_gate.common.db.tables import ApiKey, EvalResult, EvalRun
from neural_gate.common.pricing import cost_micro_inr
from neural_gate.eval_runner.grading import grade, judge_messages

CONCURRENCY = 2
MAX_TRIES = 4
MAX_WAIT_SECONDS = 30.0
RETRY_STATUSES = {429, 502, 503, 504}


@dataclass(slots=True)
class Answer:
    text: str = ""
    error: str = ""
    latency_ms: float = 0.0
    cost_micro_inr: int = 0


class EvalRunner:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client

    async def run_next(self) -> bool:
        """Run one waiting evaluation. Returns False when there is none."""
        async with get_session_factory()() as session:
            run = await EvalRepository(session).claim_run()
            await session.commit()
        if run is None:
            return False
        logger.bind(run_id=run.id).info("Evaluation started")
        key_id, key = await _create_key(run.team_id)
        status, error = "finished", ""
        try:
            await self._run(run, key)
        except Exception as exc:
            logger.opt(exception=exc).error("Evaluation failed")
            status, error = "failed", f"{type(exc).__name__}: {exc}"[:500]
        finally:
            await _revoke_key(key_id)
        async with get_session_factory()() as session:
            await EvalRepository(session).finish_run(run.id, status, error)
            await session.commit()
        logger.bind(run_id=run.id, status=status).info("Evaluation ended")
        return True

    async def _run(self, run: EvalRun, key: str) -> None:
        slots = asyncio.Semaphore(CONCURRENCY)

        async def work(version: int, model: str, index: int, case: dict[str, Any]) -> None:
            async with slots:
                result = await self._run_case(run, key, version, model, index, case)
            async with get_session_factory()() as session:
                await EvalRepository(session).add_result(result)
                await session.commit()

        async with asyncio.TaskGroup() as group:
            for index, case in enumerate(run.cases):
                for version in run.versions:
                    for model in run.models:
                        group.create_task(work(version, model, index, case))

    async def _run_case(
        self, run: EvalRun, key: str, version: int, model: str, index: int, case: dict[str, Any]
    ) -> EvalResult:
        body: dict[str, Any] = {
            "model": model,
            "prompt": {"name": run.prompt_name, "version": version, "variables": case["variables"]},
            "messages": [{"role": "user", "content": case["input"]}] if case["input"] else [],
        }
        answer = await self.ask(key, body, run.id, expected_model=model)
        passed = False
        if not answer.error:
            if case["check"] == "judge":
                messages = judge_messages(case["expected"], answer.text)
                verdict = await self.ask(key, {"model": "judge", "messages": messages}, run.id)
                passed = verdict.text.strip(" .!\n").lower() == "yes"
                answer.error = f"judge: {verdict.error}" if verdict.error else ""
            else:
                passed = grade(case["check"], case["expected"], answer.text)
        return EvalResult(
            run_id=run.id,
            version=version,
            model=model,
            case_index=index,
            passed=passed,
            output=answer.text,
            error=answer.error,
            latency_ms=answer.latency_ms,
            cost_micro_inr=answer.cost_micro_inr,
        )

    async def ask(
        self, key: str, body: dict[str, Any], run_id: int, expected_model: str | None = None
    ) -> Answer:
        """Send one request, waiting out rate limits. Only the successful try is timed."""
        headers = {
            "Authorization": f"Bearer {key}",
            "X-Tomato-Cache": "off",
            "X-Tomato-Session": f"eval-{run_id}",
        }
        error = ""
        for attempt in range(MAX_TRIES):
            wait = 2.0**attempt
            started = time.perf_counter()
            try:
                response = await self._client.post("/v1/chat/completions", json=body, headers=headers)
            except httpx.HTTPError as exc:
                error = f"gateway unreachable: {type(exc).__name__}"
            else:
                latency_ms = (time.perf_counter() - started) * 1000
                if response.is_success:
                    data = response.json()
                    if expected_model is None or data["model"] == expected_model:
                        usage = data["usage"]
                        cost = cost_micro_inr(
                            data["model"], usage["prompt_tokens"], usage["completion_tokens"]
                        )
                        text = data["choices"][0]["message"]["content"] or ""
                        return Answer(text, "", round(latency_ms, 1), cost)
                    # A fallback answered, which says nothing about the model being compared.
                    error, wait = f"{expected_model} was unavailable", 15.0
                else:
                    failure = response.json().get("error", {})
                    error = f"{response.status_code} {failure.get('code')}: {failure.get('message')}"[:500]
                    if response.status_code not in RETRY_STATUSES or failure.get("code") == "budget_exceeded":
                        break
                    wait = float(response.headers.get("Retry-After") or wait)
            if attempt < MAX_TRIES - 1:
                await asyncio.sleep(min(wait, MAX_WAIT_SECONDS))
        return Answer(error=error)


async def _create_key(team_id: int) -> tuple[int, str]:
    """Create a key for this run only: stored keys are hashed, so they cannot be reused."""
    key = generate_api_key()
    async with get_session_factory()() as session:
        prefix = key[: len(KEY_PREFIX) + 4]
        entry = await TeamRepository(session).add_key(
            ApiKey(team_id=team_id, key_hash=hash_api_key(key), key_prefix=prefix)
        )
        key_id = entry.id
        await session.commit()
    return key_id, key


async def _revoke_key(key_id: int) -> None:
    async with get_session_factory()() as session:
        entry = await session.get(ApiKey, key_id)
        if entry:
            entry.revoked_at = func.now()
            session.add(entry)
            await session.commit()
