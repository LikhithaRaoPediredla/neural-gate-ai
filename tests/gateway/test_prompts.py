import pytest

from neural_gate.common.prompt_template import MissingVariablesError, find_variables, render
from neural_gate.gateway.errors import GatewayError
from neural_gate.gateway.prompts import TTL_SECONDS, LoadedPrompt, PromptStore


def message(text: str) -> list[dict]:
    return [{"role": "user", "content": text}]


def test_rendering():
    template = message("{{a}} and {{ b }} and {{a}}, not {c}")
    assert find_variables(template) == ["a", "b"]
    assert render(template, {"a": "{{b}}", "b": 2})[0]["content"] == "{{b}} and 2 and {{b}}, not {c}"
    with pytest.raises(MissingVariablesError, match="b"):
        render(template, {"a": 1})


class Registry:
    def __init__(self) -> None:
        self.live = 1
        self.loads = 0
        self.down = False

    async def __call__(self, team_id, name, version):
        self.loads += 1
        if self.down:
            raise OSError("down")
        return LoadedPrompt(version or self.live, message("hi"))


async def live_version(store, make_request) -> int:
    request = make_request(messages=[], prompt={"name": "p"})
    return (await store.apply(request, 1))[2]


async def test_promotion_is_seen_at_once_or_after_the_ttl(clock, make_request):
    registry = Registry()
    store = PromptStore(registry, clock)
    assert [await live_version(store, make_request) for _ in range(3)] == [1, 1, 1]
    assert registry.loads == 1
    registry.live = 2
    store.forget(2, "p")
    assert await live_version(store, make_request) == 1
    store.forget(1, "p")
    assert await live_version(store, make_request) == 2
    registry.live = 3
    clock.now += TTL_SECONDS + 1
    assert await live_version(store, make_request) == 3


async def test_database_outage_keeps_known_prompts_working(clock, make_request):
    registry = Registry()
    store = PromptStore(registry, clock)
    await live_version(store, make_request)
    registry.down = True
    clock.now += TTL_SECONDS + 1
    assert await live_version(store, make_request) == 1
    with pytest.raises(GatewayError) as error:
        await store.apply(make_request(prompt={"name": "new"}), 1)
    assert error.value.status_code == 503
