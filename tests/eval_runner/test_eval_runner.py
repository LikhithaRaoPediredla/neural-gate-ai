import httpx
import pytest

from neural_gate.common.db.tables import EvalResult
from neural_gate.control_plane.services.eval_service import compare
from neural_gate.eval_runner import runner as runner_module
from neural_gate.eval_runner.grading import grade
from neural_gate.eval_runner.runner import EvalRunner


@pytest.mark.parametrize(
    ("check", "expected", "output", "passed"),
    [
        ("contains", "30 days", "You have 30  Days.", True),
        ("contains", "30 days", "You have 7 days.", False),
        ("exact", "yes", " yes\n", True),
        ("exact", "yes", "yes!", False),
        ("json", '{"a": 1, "b": 2}', '{"b": 2, "a": 1}', True),
        ("json", '{"a": 1}', "oops", False),
    ],
)
def test_grading(check, expected, output, passed):
    assert grade(check, expected, output) is passed


def result(version: int, passed: bool, latency: float, error: str = "") -> EvalResult:
    return EvalResult(
        run_id=1,
        version=version,
        model="m",
        case_index=0,
        passed=passed,
        output="",
        error=error,
        latency_ms=latency,
        cost_micro_inr=500_000,
    )


def test_comparison_counts_errors_as_failures_but_not_as_latency():
    rows = compare(
        [result(1, True, 100), result(1, True, 300), result(1, False, 0, "503"), result(2, True, 50)]
    )
    assert [(r.version, r.accuracy, r.errors, r.median_latency_ms) for r in rows] == [
        (1, 0.6667, 1, 200),
        (2, 1.0, 0, 50),
    ]
    assert rows[0].cost_inr == 1.5


def reply(status: int = 200, model: str = "m", code: str = "", **headers) -> httpx.Response:
    if status != 200:
        return httpx.Response(status, json={"error": {"code": code, "message": "x"}}, headers=headers)
    usage = {"prompt_tokens": 1, "completion_tokens": 1}
    choices = [{"message": {"content": "hi"}}]
    return httpx.Response(200, json={"model": model, "usage": usage, "choices": choices})


@pytest.fixture
def ask(monkeypatch):
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(runner_module.asyncio, "sleep", sleep)
    monkeypatch.setattr(runner_module, "cost_micro_inr", lambda *_: 7)

    async def _ask(*replies: httpx.Response):
        queue = list(replies)
        transport = httpx.MockTransport(lambda _: queue.pop(0))
        async with httpx.AsyncClient(transport=transport, base_url="http://gateway") as client:
            answer = await EvalRunner(client).ask("k", {}, 1, expected_model="m")
        return answer, waits, len(queue)

    return _ask


async def test_rate_limits_are_waited_out(ask):
    answer, waits, _ = await ask(reply(429, code="rate_limit_exceeded", **{"Retry-After": "9"}), reply())
    assert (answer.text, answer.error, answer.cost_micro_inr, waits) == ("hi", "", 7, [9.0])


async def test_an_answer_from_a_fallback_model_is_not_used(ask):
    answer, _, _ = await ask(*[reply(model="other")] * 4)
    assert "unavailable" in answer.error


@pytest.mark.parametrize("refusal", [(400, "blocked_topic"), (429, "budget_exceeded")])
async def test_permanent_refusals_are_not_retried(ask, refusal):
    answer, waits, left = await ask(reply(refusal[0], code=refusal[1]), reply())
    assert refusal[1] in answer.error
    assert (waits, left) == ([], 1)
