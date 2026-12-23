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
