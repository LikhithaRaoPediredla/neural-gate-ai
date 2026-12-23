import time

import pytest

from neural_gate.common.pii.redactor import redact_text, redact_value


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("call 9876543210 now", "call <PHONE> now"),
        ("call +91 98765 43210 now", "call <PHONE> now"),
        ("call +91-9876543210.", "call <PHONE>."),
        ("call 919876543210", "call <PHONE>"),
        ("call 098765 43210", "call <PHONE>"),
        ("call 987-654-3210", "call <PHONE>"),
        ("mail asha.rao+x@mail.example.co.in, please", "mail <EMAIL>, please"),
        ("aadhaar 2345 6789 0123", "aadhaar <AADHAAR>"),
        ("aadhaar 2345-6789-0123", "aadhaar <AADHAAR>"),
        ("aadhaar 234567890123", "aadhaar <AADHAAR>"),
        ("pan ABCDE1234F", "pan <PAN>"),
        ("pan abcde1234f", "pan <PAN>"),
    ],
)
def test_redacts_personal_data(text, expected):
    assert redact_text(text)[0] == expected


@pytest.mark.parametrize(
    "text",
    [
        "order ORD-9876543210",
        "order 1042 costs 450.50",
        "invoice 12345678901234567890",
        "paid at 2026-12-23T10:15:30",
        "transaction 9876543210123",
    ],
)
def test_leaves_other_numbers_alone(text):
    assert redact_text(text)[0] == text


def test_counts_each_type():
    _, found = redact_text("9876543210, 9123456780 and a@b.com")
    assert found == {"PHONE": 2, "EMAIL": 1}


def test_redacts_nested_values():
    value = {"a": ["9876543210", 5, None], "b@c.com": {"pan": "ABCDE1234F"}}
    assert redact_value(value) == {"a": ["<PHONE>", 5, None], "<EMAIL>": {"pan": "<PAN>"}}


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("मेरा नंबर ९८७६५४३२१० है", "मेरा नंबर <PHONE> है"),
        ("मेरा नंबर +९१ ९८७६५ ४३२१० है।", "मेरा नंबर <PHONE> है।"),
        ("9876543210पर कॉल करें", "<PHONE>पर कॉल करें"),
        ("नंबर9876543210।", "नंबर<PHONE>।"),
        ("आधार २३४५ ६७८९ ०१२३ है", "आधार <AADHAAR> है"),
        ("पैन ABCDE१२३४F है", "पैन <PAN> है"),
        ("ईमेल asha.rao@example.com। धन्यवाद", "ईमेल <EMAIL>। धन्यवाद"),
        ("ईमेल राहुल@उदाहरण.भारत पर भेजें", "ईमेल <EMAIL> पर भेजें"),
        ("मेरा ईमेल राहुल एट जीमेल डॉट कॉम है", "मेरा ईमेल <EMAIL> है"),
        ("ईमेल asha डॉट rao एट द रेट gmail डॉट com पर", "ईमेल <EMAIL> पर"),
        ("फोन नौ आठ सात छह पाँच चार तीन दो एक शून्य है", "फोन <PHONE> है"),
        ("फोन नाइन एट सेवन सिक्स फाइव फोर थ्री टू वन ज़ीरो", "फोन <PHONE>"),
        ("फोन नौ, आठ, ट्रिपल सात, डबल पांच, चार दो एक", "फोन <PHONE>"),
        ("आधार दो तीन चार पाँच छः सात आठ नौ शून्य एक दो तीन", "आधार <AADHAAR>"),
    ],
)
def test_redacts_hindi_text(text, expected):
    assert redact_text(text)[0] == expected


@pytest.mark.parametrize(
    "text",
    [
        "एक दो तीन चार पाँच छह सात आठ नौ दस",
        "मुझे दो पिज़्ज़ा और एक कोक चाहिए",
        "ऑर्डर १०४२ की कीमत ₹४५०.५० है",
        "ऑर्डर ORD-९८७६५४३२१० कहाँ है",
        "मीटिंग एट होटल में है। डॉट कॉम क्या है",
        "नौका आठवीं सातवें एकता दोस्त तीनों चारपाई छाता",
    ],
)
def test_leaves_other_hindi_text_alone(text):
    assert redact_text(text)[0] == text


HOSTILE = ["a", "a.", "a ", "%", "a@", "@", "9", "9 ", "-", " ", "अ", "अ ", "अ.", "नौ ", "नौ,", "डबल "]
HOSTILE += ["एट", "एट ", "डॉट", "डॉट ", "अ डॉट ", "a . ", "a एट a डॉट ", "a एट ", "a@a."]


@pytest.mark.parametrize("unit", HOSTILE)
def test_hostile_text_is_redacted_quickly(unit):
    started = time.perf_counter()
    redact_text(unit * (20_000 // len(unit)))
    assert time.perf_counter() - started < 0.2
