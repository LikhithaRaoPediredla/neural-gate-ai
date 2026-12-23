"""Decides from the wording alone whether two prompts ask the same thing.

Embeddings cannot do this: "Convert USD to INR" and "Convert INR to USD" score 0.99.
"""

import re
from collections import Counter
from enum import StrEnum

MAX_COMPARABLE_CHARS = 500

_EDGE_PUNCTUATION = "?!.,;:\"'()[]{}…।“”‘’`"  # noqa: RUF001 - typographic quotes are intended
_CONTRACTIONS = (
    (re.compile(r"\bcan['’]t\b"), "can not"),  # noqa: RUF001
    (re.compile(r"\bwon['’]t\b"), "will not"),  # noqa: RUF001
    (re.compile(r"n['’]t\b"), " not"),  # noqa: RUF001
    (re.compile(r"\b(what|how|when|where|who)['’]s\b"), r"\1 is"),  # noqa: RUF001
    (re.compile(r"\bcannot\b"), "can not"),
)
# Ways to open a question that do not change what is asked.
_OPENING = re.compile(
    r"^(?:(?:hi|hello|hey|please|kindly|so|ok|okay)\b[\s,!.]*"
    r"|(?:can|could|would|will) you (?:please )?(?=(?:tell|explain|give|help)\b)"
    r"|i (?:want|need|would like|'d like) to know\s+"
    r"|(?:please )?(?:tell me(?: about)?|explain(?: to me)?)\s+"
    r"|what (?:is|are)\s+)"
)
_HOW = re.compile(r"\bhow (?:do|can|could|would|should) (?:i|we|you|one)\b|\bhow to\b")
_IGNORED = {"a", "an", "the", "of", "please", "your", "our"}
_NEGATIONS = {"not", "no", "never", "without", "none", "neither", "nor", "except", "नहीं", "मत", "बिना"}
_NEGATIONS |= {"nahi", "nahin", "mat", "bina"}
_TIME_SENSITIVE = {"today", "now", "tonight", "yesterday", "tomorrow", "latest", "current", "currently"}
_TIME_SENSITIVE |= {"recent", "recently", "आज", "अभी", "कल", "aaj", "abhi", "kal"}


class Match(StrEnum):
    SAME = "same"
    DIFFERENT = "different"
    UNSURE = "unsure"


def compare(first: str, second: str) -> Match:
    if first == second:
        return Match.SAME
    if not is_comparable(first) or not is_comparable(second):
        return Match.DIFFERENT
    a, b = _words(first), _words(second)
    if a == b and a:
        return Match.SAME
    if _critical(a) != _critical(b):
        return Match.DIFFERENT
    return Match.UNSURE


def is_comparable(text: str) -> bool:
    """Long or multi-line prompts, such as code, are only ever matched exactly."""
    return len(text) <= MAX_COMPARABLE_CHARS and "\n" not in text.strip()


def is_time_sensitive(text: str) -> bool:
    return any(word.strip(_EDGE_PUNCTUATION) in _TIME_SENSITIVE for word in text.casefold().split())


def _critical(words: list[str]) -> Counter[str]:
    """Words that always change the answer: numbers, identifiers, placeholders and negations."""
    return Counter(w for w in words if w in _NEGATIONS or w[0] == "<" or any(c.isdigit() for c in w))


def _words(text: str) -> list[str]:
    text = " ".join(text.casefold().split())
    for pattern, replacement in _CONTRACTIONS:
        text = pattern.sub(replacement, text)
    while (shorter := _OPENING.sub("", text, count=1)) != text:
        text = shorter
    text = _HOW.sub("how", text)
    words = (word.strip(_EDGE_PUNCTUATION) for word in text.split())
    return [_singular(word) for word in words if word and word not in _IGNORED]


def _singular(word: str) -> str:
    if len(word) > 4 and word.isascii() and word.isalpha():
        if word.endswith("ies"):
            return f"{word[:-3]}y"
        if word.endswith("s") and word[-2] not in "sui":
            return word[:-1]
    return word
