"""Patterns for Indian personal data in English and Hindi text. Longer, stricter patterns run first."""

import re

# Digits in Latin or Devanagari script.
_D = r"0-9\u0966-\u096f"
_D2 = r"2-9\u0968-\u096f"
_D6 = r"6-9\u096c-\u096f"

# Digit runs must not be part of a longer number or an identifier such as ORD-9876543210. Hindi
# letters may touch the number, because words are often written straight after it.
_START = rf"(?<![A-Za-z_{_D}.+-])"
_END = rf"(?![A-Za-z_{_D}-])"

# Devanagari letters and signs, without the full stops "।" and "॥".
_HINDI = "\u0900-\u0963\u0966-\u097f"

# Text is untrusted: an address may only start where a word starts and repeats are bounded, so that
# matching time grows with the length of the text and not with its square.
EMAIL = re.compile(
    rf"(?<![A-Za-z0-9._%+{_HINDI}-])[A-Za-z0-9._%+{_HINDI}-]+@[A-Za-z0-9{_HINDI}-]+"
    rf"(?:\.[A-Za-z0-9{_HINDI}-]+)*\.[A-Za-z{_HINDI}]{{2,}}"
)
PAN = re.compile(rf"(?<![A-Za-z{_D}])[A-Za-z]{{5}}[{_D}]{{4}}[A-Za-z](?![A-Za-z{_D}])")
PHONE_WITH_PREFIX = re.compile(
    rf"(?<![A-Za-z_{_D}.])\+?(?:91|९१)[\s-]{{0,2}}[{_D6}][{_D}]{{4}}[\s-]?[{_D}]{{5}}" + _END
)
AADHAAR = re.compile(_START + rf"[{_D2}][{_D}]{{3}}([\s-]?)[{_D}]{{4}}\1[{_D}]{{4}}" + _END)
PHONE = re.compile(_START + rf"[0\u0966]?[{_D6}][{_D}]{{4}}[\s-]?[{_D}]{{5}}" + _END)
PHONE_GROUPED = re.compile(_START + rf"[0\u0966]?[{_D6}][{_D}]{{2}}[\s-][{_D}]{{3}}[\s-][{_D}]{{4}}" + _END)

# An address written as it is spoken: "राहुल एट जीमेल डॉट कॉम".
_WORD = rf"[A-Za-z0-9_{_HINDI}-]+"
# The spoken dot must stand alone. If it could sit inside a word, a run of them could be split in many ways.
_DOT = r"(?:\s*\.\s*|\s+(?:डॉट|डाट)\s+)"
SPOKEN_EMAIL = re.compile(
    rf"(?<![A-Za-z0-9_{_HINDI}-]){_WORD}(?:{_DOT}{_WORD}){{0,3}}\s*(?:@|(?<=\s)(?:एट|ऐट|एट\s+द\s+रेट|ऐट\s+द\s+रेट)\s)\s*"
    rf"{_WORD}(?:{_DOT}{_WORD})?{_DOT}(?:कॉम|काम|इन|नेट|ऑर्ग|com|in|net|org)(?![A-Za-z{_HINDI}])"
)

PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EMAIL", EMAIL),
    ("EMAIL", SPOKEN_EMAIL),
    ("PAN", PAN),
    ("PHONE", PHONE_WITH_PREFIX),
    ("AADHAAR", AADHAAR),
    ("PHONE", PHONE),
    ("PHONE", PHONE_GROUPED),
)

_SPOKEN_DIGITS = {
    "0": "शून्य ज़ीरो ज़ीरो जीरो",
    "1": "एक वन",
    "2": "दो टू",
    "3": "तीन थ्री",
    "4": "चार फोर फ़ोर",
    "5": "पाँच पांच पाच फाइव फ़ाइव",
    "6": "छह छः छ: छे छै सिक्स",
    "7": "सात सेवन",
    "8": "आठ एट",
    "9": "नौ नाइन",
}
SPOKEN_DIGIT = {word: digit for digit, words in _SPOKEN_DIGITS.items() for word in words.split()}
REPEATS = {"डबल": 2, "ट्रिपल": 3}
_NUMBER_WORD = "(?:" + "|".join(sorted([*SPOKEN_DIGIT, *REPEATS], key=len, reverse=True)) + ")"
_NOT_HINDI = rf"(?![{_HINDI}])"
# Repeats make it shorter: "नौ ट्रिपल आठ" is four digits in three words.
SPOKEN_NUMBER = re.compile(
    rf"(?<![{_HINDI}]){_NUMBER_WORD}{_NOT_HINDI}(?:[\s,-]+{_NUMBER_WORD}{_NOT_HINDI}){{5,}}"
)
