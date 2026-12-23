"""Replace personal data with typed placeholders such as ``<PHONE>``."""

import re
from collections import Counter
from typing import Any

from neural_gate.common.pii.patterns import PATTERNS, REPEATS, SPOKEN_DIGIT, SPOKEN_NUMBER


def redact_text(text: str) -> tuple[str, Counter[str]]:
    """Return the redacted text and how many values of each type were replaced."""
    found: Counter[str] = Counter()
    for label, pattern in PATTERNS:
        text, count = pattern.subn(f"<{label}>", text)
        if count:
            found[label] += count

    def replace_spoken(match: re.Match[str]) -> str:
        label = _spoken_label(match.group())
        if label is None:
            return match.group()
        found[label] += 1
        return f"<{label}>"

    return SPOKEN_NUMBER.sub(replace_spoken, text), found


def _spoken_label(words: str) -> str | None:
    """What a number read out digit by digit is, judged by its length and first digits."""
    digits, repeat = "", 1
    for word in re.split(r"[\s,-]+", words):
        if word in REPEATS:
            repeat = REPEATS[word]
        else:
            digits += SPOKEN_DIGIT[word] * repeat
            repeat = 1
    if re.fullmatch(r"(?:0|91)?[6-9]\d{9}", digits):
        return "PHONE"
    return "AADHAAR" if re.fullmatch(r"[2-9]\d{11}", digits) else None


def redact_value(value: Any) -> Any:
    """Redact every string inside a JSON-like value, including dictionary keys."""
    if isinstance(value, str):
        return redact_text(value)[0]
    if isinstance(value, dict):
        return {redact_value(k): redact_value(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact_value(item) for item in value]
    if value is None or isinstance(value, bool | int | float):
        return value
    return redact_text(str(value))[0]
