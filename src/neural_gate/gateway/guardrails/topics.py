"""Refuses requests about topics the team has blocked."""

import re

import numpy as np

from neural_gate.common.core.logger import logger
from neural_gate.common.schemas.openai import ChatCompletionRequest
from neural_gate.common.schemas.policy import TeamContext
from neural_gate.gateway.embedder import Embedder
from neural_gate.gateway.errors import GatewayError
from neural_gate.gateway.judge import Judge

# Measured in tests/quality: related and unrelated messages overlap between these limits,
# so only the extremes are decided locally and the small model settles the rest.
CERTAINLY_RELATED = 0.60
CERTAINLY_UNRELATED = 0.12
RELATED_WITHOUT_JUDGE = 0.35
MIN_CHARS_WITHOUT_JUDGE = 15  # "Hi" scores 0.43 against politics

MAX_CHUNK_CHARS = 300  # the embedding model reads about 128 tokens
MAX_EMBEDDED_CHUNKS = 64
MAX_JUDGED_CHUNKS = 5

_SENTENCE_END = re.compile(r"(?<=[.!?।])\s+|\n+")
_WORD = re.compile(r"[^\W_]+")
_SUFFIX = re.compile(r"(?:ies|ing|al|s|y)$")


class TopicGuard:
    """Checks every user message, because clients control the whole conversation they send.

    System prompts and tool results are written by the team, so they are not checked.
    """

    def __init__(self, embedder: Embedder, judge: Judge) -> None:
        self._embedder = embedder
        self._judge = judge

    async def check(self, request: ChatCompletionRequest, team: TeamContext, chaos: frozenset[str]) -> None:
        topics = [topic.strip() for topic in team.blocked_topics if topic.strip()]
        if not topics:
            return
        texts = [message.text for message in request.messages if message.role == "user"]
        chunks = [chunk for text in reversed(texts) for chunk in split_text(text)]
        if not chunks:
            return
        topic = _named_topic(chunks, topics) or await self._related_topic(chunks, topics, team, chaos)
        if topic:
            raise GatewayError(
                400,
                f"This request is about a topic that is blocked for your team: {topic}.",
                error_type="invalid_request_error",
                code="blocked_topic",
                param="messages",
            )

    async def _related_topic(
        self, chunks: list[str], topics: list[str], team: TeamContext, chaos: frozenset[str]
    ) -> str | None:
        chunks = chunks[:MAX_EMBEDDED_CHUNKS]
        vectors = await self._embedder.embed(topics + chunks)
        if vectors is None:
            verdict = await self._ask(chunks[:MAX_JUDGED_CHUNKS], topics, team, chaos)
            return topics[0] if verdict else None
        scores = np.stack(vectors[len(topics) :]) @ np.stack(vectors[: len(topics)]).T
        best = float(scores.max())
        closest = topics[int(scores.max(axis=0).argmax())]
        if best >= CERTAINLY_RELATED:
            return closest
        if best < CERTAINLY_UNRELATED:
            return None
        ranked = np.argsort(-scores.max(axis=1))[:MAX_JUDGED_CHUNKS]
        verdict = await self._ask([chunks[i] for i in sorted(ranked)], topics, team, chaos)
        if verdict is None:
            long_enough = [len(chunk) >= MIN_CHARS_WITHOUT_JUDGE for chunk in chunks]
            verdict = bool((scores.max(axis=1)[long_enough] >= RELATED_WITHOUT_JUDGE).any())
            logger.bind(team_id=team.team_id, score=round(best, 3)).info("Topic decided by similarity alone")
        return closest if verdict else None

    async def _ask(
        self, chunks: list[str], topics: list[str], team: TeamContext, chaos: frozenset[str]
    ) -> bool | None:
        return await self._judge.is_about(chunks, topics, chaos=chaos, team_id=team.team_id)


def split_text(text: str) -> list[str]:
    """Split into sentences, and long sentences into overlapping pieces."""
    step = MAX_CHUNK_CHARS - 50
    chunks: list[str] = []
    for sentence in _SENTENCE_END.split(text):
        sentence = sentence.strip()
        if len(sentence) <= MAX_CHUNK_CHARS:
            chunks += [sentence] if sentence else []
        else:
            chunks += [sentence[i : i + MAX_CHUNK_CHARS] for i in range(0, len(sentence) - 50, step)]
    return chunks


def _named_topic(chunks: list[str], topics: list[str]) -> str | None:
    """Find a topic whose every word appears in one sentence."""
    sentences = [_stems(chunk) for chunk in chunks]
    for topic in topics:
        words = _stems(topic)
        if words and any(words <= sentence for sentence in sentences):
            return topic
    return None


def _stems(text: str) -> set[str]:
    """Join related forms, such as politics and political."""
    stems = set()
    for word in _WORD.findall(text.casefold()):
        while len(word) > 5 and (shorter := _SUFFIX.sub("", word)) != word:
            word = shorter
        stems.add(word)
    return stems
