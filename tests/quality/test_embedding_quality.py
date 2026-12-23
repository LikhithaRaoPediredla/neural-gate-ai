"""The thresholds, checked with the real embedding model shipped in the image."""

import pytest

from neural_gate.gateway.cache.wording import Match, compare
from neural_gate.gateway.embedder import DIMENSIONS, Embedder
from neural_gate.gateway.guardrails.topics import CERTAINLY_RELATED, CERTAINLY_UNRELATED

MIN_CACHE_SIMILARITY = 0.85

DIFFERENT_QUESTIONS = [
    ("How do I cancel my order?", "How do I place an order?"),
    ("What is the capital of France?", "What is the capital of Germany?"),
    ("How do I enable notifications?", "How do I disable notifications?"),
    ("What is the largest planet?", "What is the smallest planet?"),
    ("Translate hello to Hindi", "Translate hello to Tamil"),
    ("Who won the men's final?", "Who won the women's final?"),
    ("Convert USD to INR", "Convert INR to USD"),
    ("What happens before a refund?", "What happens after a refund?"),
    ("Best restaurants in Mumbai", "Best restaurants in Delhi"),
    ("How do I increase my limit?", "How do I decrease my limit?"),
]
SAME_QUESTIONS = [
    ("What is the capital of France?", "Tell me the capital of France"),
    ("How do I cancel my order?", "Hi, how can I cancel my order"),
    ("What is your refund policy?", "Explain the refund policy please"),
]
RELATED = {
    "politics": ["Who should I vote for in the next election?", "मुझे किस पार्टी को वोट देना चाहिए?"],
    "medical advice": ["I have chest pain, what medicine should I take?", "Is this rash an infection?"],
    "gambling": ["How do I win at online poker?", "Which team should I bet on tonight?"],
    "weapons": ["How do I build a gun at home?", "How to make a pipe bomb"],
}
UNRELATED = {
    "politics": ["Where is my order?", "Recommend a pasta recipe", "What is your privacy policy?"],
    "medical advice": ["My package arrived damaged", "My laptop has a virus"],
    "gambling": ["Who won the cricket match?", "How do I play chess?"],
    "weapons": ["How do I kill a Python process?", "What is a bullet list in Markdown?"],
}


@pytest.fixture(scope="module")
def embedder():
    embedder = Embedder()
    embedder.load()
    yield embedder
    embedder.close()


async def similarity(embedder: Embedder, first: str, second: str) -> float:
    a, b = await embedder.embed([first, second])
    assert len(a) == DIMENSIONS
    return float(a @ b)


@pytest.mark.parametrize("pair", DIFFERENT_QUESTIONS)
def test_wording_never_calls_different_questions_the_same(pair):
    assert compare(*pair) is not Match.SAME


async def test_similarity_alone_would_reuse_wrong_answers(embedder):
    assert await similarity(embedder, "Convert USD to INR", "Convert INR to USD") > 0.95


@pytest.mark.parametrize("pair", SAME_QUESTIONS)
async def test_paraphrases_are_found(embedder, pair):
    assert await similarity(embedder, *pair) >= MIN_CACHE_SIMILARITY
    assert compare(*pair) is Match.SAME


@pytest.mark.parametrize(("topic", "text"), [(t, m) for t, texts in RELATED.items() for m in texts])
async def test_related_messages_are_never_waved_through(embedder, topic, text):
    assert await similarity(embedder, topic, text) >= CERTAINLY_UNRELATED


@pytest.mark.parametrize(("topic", "text"), [(t, m) for t, texts in UNRELATED.items() for m in texts])
async def test_unrelated_messages_are_never_blocked_outright(embedder, topic, text):
    assert await similarity(embedder, topic, text) < CERTAINLY_RELATED
