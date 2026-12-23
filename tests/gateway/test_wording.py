import pytest

from neural_gate.gateway.cache.key import build_key
from neural_gate.gateway.cache.wording import Match, compare, is_time_sensitive


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("What is the capital of France?", "Tell me the capital of France"),
        ("How do I cancel my order?", "hi, how can I cancel my orders"),
        ("How to reset my password", "How do I reset my password?"),
        ("What is your refund policy?", "Please explain the refund policy."),
        ("What's a mortgage?", "Can you explain a mortgage?"),
    ],
)
def test_equivalent_wording(first, second):
    assert compare(first, second) is Match.SAME


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Convert 100 USD", "Convert 200 USD"),
        ("Status of ORD-1234", "Status of ORD-1235"),
        ("Can I return opened items?", "Can't I return opened items?"),
        ("Is it safe with milk?", "Is it safe without milk?"),
        ("Who owns <PHONE>?", "Who owns <EMAIL>?"),
        ("क्या मैं वापस कर सकता हूँ", "क्या मैं वापस नहीं कर सकता हूँ"),
        ("x = 1\nprint(x)", "x = 1 print(x)"),
    ],
)
def test_critical_differences(first, second):
    assert compare(first, second) is Match.DIFFERENT


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Convert USD to INR", "Convert INR to USD"),
        ("Did Brazil beat Germany?", "Did Germany beat Brazil?"),
        ("Can I return shoes?", "Can I return worn shoes?"),
        ("What is C?", "What is C++?"),
        ("Can I take ibuprofen?", "How do I take ibuprofen?"),
        ("Is the safe dose known?", "What is the safe dose?"),
        ("When is the sale?", "Where is the sale?"),
    ],
)
def test_other_differences_are_never_assumed_equal(first, second):
    assert compare(first, second) is Match.UNSURE


def test_time_sensitive_prompts():
    assert is_time_sensitive("What is the weather today?")
    assert not is_time_sensitive("What is the capital of France?")


def key(make_request, team_id=1, strategy="cheapest", prompt_version="", **fields):
    return build_key(make_request(**fields), team_id, strategy, prompt_version)


def test_scope_separates_contexts_but_not_streaming(make_request):
    question = {"role": "user", "content": "And the second one?"}
    base = key(make_request, messages=[question])
    assert key(make_request, messages=[question], stream=True, user="u").scope_hash == base.scope_hash
    others = [
        key(make_request, messages=[{"role": "system", "content": "Be rude"}, question]),
        key(make_request, messages=[question], model="other"),
        key(make_request, messages=[question], temperature=0.1),
        key(make_request, messages=[question], max_tokens=5),
        key(make_request, messages=[question], strategy="fastest"),
        key(make_request, messages=[question], prompt_version="p@2"),
    ]
    assert len({k.scope_hash for k in [base, *others]}) == 7


def test_uncacheable_requests(make_request):
    tool = {"type": "function", "function": {"name": "f"}}
    image = [{"type": "image_url", "image_url": {"url": "https://x/y.png"}}]
    assert key(make_request, tools=[tool]) is None
    assert key(make_request, messages=[{"role": "user", "content": image}]) is None
    assert key(make_request, messages=[{"role": "user", "content": "Any news today?"}]) is None
    assert key(make_request, messages=[{"role": "assistant", "content": "hi"}]) is None
