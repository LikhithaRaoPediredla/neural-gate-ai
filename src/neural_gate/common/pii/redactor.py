"""Replace personal data with typed placeholders such as ``<PHONE>``."""

from collections import Counter
from typing import Any

from neural_gate.common.pii.patterns import PATTERNS


def redact_text(text: str) -> tuple[str, Counter[str]]:
    """Return the redacted text and how many values of each type were replaced."""
    found: Counter[str] = Counter()
    for label, pattern in PATTERNS:
        text, count = pattern.subn(f"<{label}>", text)
        if count:
            found[label] += count
    return text, found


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
