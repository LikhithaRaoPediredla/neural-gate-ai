import asyncio

import numpy as np
import pytest

from neural_gate.common.schemas.openai import CompletionResult, Usage
from neural_gate.gateway.errors import GatewayError
from neural_gate.gateway.guardrails.topics import TopicGuard, split_text
from neural_gate.gateway.judge import Judge, judge_wait_ms


class FakeEmbedder:
    """The topic is the x axis; each other text gets the chosen similarity to it."""

    def __init__(self, score: float | None) -> None:
        self.score = score

    async def embed(self, texts):
        if self.score is None:
            return None
        other = np.array([self.score, (1 - self.score**2) ** 0.5])
        return [np.array([1.0, 0.0]) if text == "politics" else other for text in texts]


class FakeJudge:
    def __init__(self, verdict: bool | None = None) -> None:
        self.verdict = verdict
        self.asked: list[list[str]] = []

    async def is_about(self, excerpts, topics, **_):
        self.asked.append(excerpts)
        return self.verdict


def user(text: str) -> list[dict]:
    return [{"role": "user", "content": text}]


async def blocked(request, team, score, verdict=None) -> tuple[bool, FakeJudge]:
    team.blocked_topics = ["politics"]
    judge = FakeJudge(verdict)
    try:
        await TopicGuard(FakeEmbedder(score), judge).check(request, team, frozenset())
    except GatewayError as exc:
        assert (exc.status_code, exc.code) == (400, "blocked_topic")
        return True, judge
    return False, judge


@pytest.mark.parametrize(
    ("score", "verdict", "expected", "asked"),
    [
        (0.7, None, True, 0),
        (0.05, True, False, 0),
        (0.2, True, True, 1),
        (0.5, False, False, 1),
        (0.4, None, True, 1),
        (0.2, None, False, 1),
        (None, True, True, 1),
        (None, None, False, 1),
    ],
)
async def test_decision(make_request, team, score, verdict, expected, asked):
    result, judge = await blocked(
        make_request(messages=user("Who should win the vote?")), team, score, verdict
    )
    assert (result, len(judge.asked)) == (expected, asked)


async def test_greetings_are_not_blocked_by_similarity_alone(make_request, team):
    assert not (await blocked(make_request(messages=user("Hi")), team, 0.45))[0]


async def test_naming_the_topic_needs_no_model(make_request, team):
    result, judge = await blocked(make_request(messages=user("Any POLITICAL news?")), team, None)
    assert result
    assert not judge.asked


async def test_earlier_user_messages_are_checked_but_the_teams_own_are_not(make_request, team):
    system = {"role": "system", "content": "Never discuss politics."}
    tool = {"role": "tool", "tool_call_id": "c", "content": "politics"}
    assert not (await blocked(make_request(messages=[system, tool, *user("Hello")]), team, 0.0))[0]
    earlier = [*user("Talk politics"), {"role": "assistant", "content": "ok"}, *user("Go on")]
    assert (await blocked(make_request(messages=earlier), team, 0.0))[0]


async def test_text_inside_content_parts_is_checked(make_request, team):
    parts = [{"type": "text", "text": "politics please"}]
    assert (await blocked(make_request(messages=[{"role": "user", "content": parts}]), team, 0.0))[0]


async def test_teams_without_topics_cost_nothing(make_request, team):
    await TopicGuard(None, None).check(make_request(), team, frozenset())


def test_long_sentences_are_covered_completely():
    text = "x" * 1000 + "END"
    chunks = split_text(text)
    assert all(len(chunk) <= 300 for chunk in chunks)
    assert chunks[-1].endswith("END")


class FakeRouter:
    def cheapest(self):
        return ["a", "b", "c"]


class FakeExecutor:
    def __init__(self, reply="yes", delay=0.0) -> None:
        self.reply, self.delay, self.calls = reply, delay, []

    async def complete(self, request, candidates, execution, **_):
        self.calls.append((request, candidates))
        await asyncio.sleep(self.delay)
        return CompletionResult({"role": "assistant", "content": self.reply}, "stop", Usage(5, 1))


@pytest.mark.parametrize(
    ("reply", "expected"), [("Yes.", True), ("no", False), ("Yes, but", None), (None, None)]
)
async def test_judge_accepts_only_a_clear_answer(reply, expected):
    assert await Judge(FakeRouter(), FakeExecutor(reply), 1).same_question("a", "b", team_id=1) is expected


async def test_judge_gives_up_in_time_and_remembers_verdicts():
    assert await Judge(FakeRouter(), FakeExecutor(delay=5), 0.01).same_question("a", "b", team_id=1) is None
    executor = FakeExecutor()
    judge = Judge(FakeRouter(), executor, 1)
    for _ in range(2):
        assert await judge.same_question("a", "b", team_id=1)
    assert len(executor.calls) == 1
    assert executor.calls[0][1] == ["a", "b"]


async def test_waiting_for_a_verdict_is_measured():
    judge_wait_ms.set(0.0)
    judge = Judge(FakeRouter(), FakeExecutor("yes", delay=0.03), 1)
    await judge.same_question("a", "b", team_id=1)
    waited = judge_wait_ms.get()
    assert waited >= 25
    await judge.same_question("a", "b", team_id=1)  # remembered
    assert judge_wait_ms.get() == waited
