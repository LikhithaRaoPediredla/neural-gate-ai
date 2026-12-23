import pytest

from neural_gate.gateway.errors import GatewayError
from neural_gate.gateway.guardrails.output import InvalidJsonError, JsonGuard, repair_request

SCHEMA = {
    "type": "object",
    "properties": {"city": {"type": "string"}, "people": {"type": "integer"}},
    "required": ["city", "people"],
    "additionalProperties": False,
}


def wanted(schema) -> dict:
    return {"type": "json_schema", "json_schema": {"name": "x", "schema": schema}}


@pytest.mark.parametrize(
    "text", ['{"city": "Pune", "people": 7}', '```json\n{"city": "Pune", "people": 7}\n```']
)
def test_valid_answers_lose_only_their_fences(text):
    assert JsonGuard(SCHEMA).check(text) == '{"city": "Pune", "people": 7}'


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("Here you go", "not valid JSON"),
        (None, "not valid JSON"),
        ('{"city": NaN}', "not valid JSON"),
        ('{"city": "Pune"}', "'people' is a required property"),
        ('{"city": "Pune", "people": "7"}', r"\$\.people: '7' is not of type 'integer'"),
        ('{"city": "Pune", "people": 7, "x": 1}', "Additional properties"),
    ],
)
def test_problems_are_described(text, problem):
    with pytest.raises(InvalidJsonError, match=problem):
        JsonGuard(SCHEMA).check(text)


def test_guard_follows_the_response_format(make_request):
    assert JsonGuard.for_request(make_request()) is None
    assert JsonGuard.for_request(make_request(response_format={"type": "text"})) is None
    guard = JsonGuard.for_request(make_request(response_format={"type": "json_object"}))
    with pytest.raises(InvalidJsonError):
        guard.check("[1]")


def test_bad_schemas_are_the_clients_error(make_request):
    with pytest.raises(GatewayError) as error:
        JsonGuard.for_request(make_request(response_format=wanted({"type": "nonsense"})))
    assert error.value.status_code == 400
    with pytest.raises(GatewayError) as error:
        JsonGuard({"$ref": "http://169.254.169.254/latest"}).check("{}")
    assert error.value.code == "invalid_json_schema"


def test_repair_request_shows_the_mistake(make_request):
    original = make_request()
    repaired = repair_request(original, "bad", "- $.people: missing")
    assert [m.role for m in repaired.messages] == ["user", "assistant", "user"]
    assert "$.people: missing" in repaired.messages[-1].content
    assert len(original.messages) == 1
