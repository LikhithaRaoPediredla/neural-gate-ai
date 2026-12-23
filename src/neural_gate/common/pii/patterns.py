"""Patterns for Indian personal data. Order matters: longer, stricter patterns run first."""

import re

# Digit runs must not be part of a longer number or an identifier such as ORD-9876543210.
_START = r"(?<![\w.+-])"
_END = r"(?![\w-])"

EMAIL = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
PAN = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{5}[0-9]{4}[A-Za-z](?![A-Za-z0-9])")
PHONE_WITH_PREFIX = re.compile(r"(?<![\w.])\+?91[\s-]{0,2}[6-9]\d{4}[\s-]?\d{5}" + _END)
AADHAAR = re.compile(_START + r"[2-9]\d{3}([\s-]?)\d{4}\1\d{4}" + _END)
PHONE = re.compile(_START + r"0?[6-9]\d{4}[\s-]?\d{5}" + _END)
PHONE_GROUPED = re.compile(_START + r"0?[6-9]\d{2}[\s-]\d{3}[\s-]\d{4}" + _END)

PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EMAIL", EMAIL),
    ("PAN", PAN),
    ("PHONE", PHONE_WITH_PREFIX),
    ("AADHAAR", AADHAAR),
    ("PHONE", PHONE),
    ("PHONE", PHONE_GROUPED),
)
