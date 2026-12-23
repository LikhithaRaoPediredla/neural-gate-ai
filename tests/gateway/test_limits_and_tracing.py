from datetime import datetime

from redis.exceptions import ConnectionError as RedisConnectionError

from neural_gate.common.schemas.openai import Usage
from neural_gate.common.schemas.trace import RequestTrace
from neural_gate.gateway.guardrails.input import redact_request
from neural_gate.gateway.limits.budget import IST, BudgetGuard, period_of, seconds_until_next_period
from neural_gate.gateway.limits.rate_limit import RateLimiter
from neural_gate.gateway.tracing import TraceExporter


class DownRedis:
    async def eval(self, *_):
        raise RedisConnectionError("down")


def test_budget_month_follows_india_time():
    just_before = datetime(2026, 12, 31, 23, 59, 30, tzinfo=IST).timestamp()
    assert period_of(just_before) == "2026-12"
    assert period_of(just_before + 30) == "2027-01"
    assert seconds_until_next_period(just_before) == 30


async def test_limits_allow_requests_when_redis_is_down(team):
    team.rpm_limit = 1
    team.budget_micro_inr = 0
    assert await RateLimiter(DownRedis()).check(team) is None
    guard = BudgetGuard(DownRedis())
    reservation = await guard.reserve(team, Usage(1, 1), 1)
    await guard.settle(reservation, Usage(1, 1), 1)


def test_full_trace_buffer_drops_instead_of_waiting():
    exporter = TraceExporter(DownRedis(), buffer_size=2)
    for number in range(5):
        exporter.submit(RequestTrace(str(number), 1, "t", "auto", False))
    assert exporter.dropped == 3


def test_redaction_covers_parts_and_tool_calls_but_not_images(make_request):
    image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,9876543210"}}
    arguments = '{"phone": "9876543210"}'
    call = {"id": "c", "type": "function", "function": {"name": "f", "arguments": arguments}}
    original = make_request(
        messages=[
            {"role": "user", "content": [{"type": "text", "text": "pan ABCDE1234F"}, image]},
            {"role": "assistant", "tool_calls": [call]},
            {"role": "tool", "tool_call_id": "c", "content": "a@b.com"},
        ]
    )
    redacted, count = redact_request(original)
    assert count == 3
    assert redacted.messages[0].content == [{"type": "text", "text": "pan <PAN>"}, image]
    assert redacted.messages[1].tool_calls[0]["function"]["arguments"] == '{"phone": "<PHONE>"}'
    assert redacted.messages[2].content == "<EMAIL>"
    assert original.messages[1].tool_calls[0]["function"]["arguments"] == arguments
