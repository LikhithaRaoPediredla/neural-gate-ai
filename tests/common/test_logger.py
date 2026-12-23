import json

import pytest

from neural_gate.common.core.logger import json_formatter, logger


@pytest.fixture
def lines():
    captured: list[str] = []
    sink = logger.add(captured.append, format=json_formatter, diagnose=False)
    yield captured
    logger.remove(sink)


def test_log_lines_are_json_and_redacted(lines):
    logger.bind(note="mail a@b.com", data={"phone": "9876543210"}).info("call 9876543210 {curly} <tag>")
    entry = json.loads(lines[0])
    assert entry["message"] == "call <PHONE> {curly} <tag>"
    assert entry["note"] == "mail <EMAIL>"
    assert entry["data"] == {"phone": "<PHONE>"}
    assert entry["log"]["level"] == "INFO"


def test_exception_text_is_redacted(lines):
    try:
        raise ValueError("bad phone 9876543210")
    except ValueError:
        logger.exception("failed")
    entry = json.loads(lines[0])
    assert entry["error"]["type"] == "ValueError"
    assert "9876543210" not in lines[0]
    assert "<PHONE>" in entry["error"]["stack"]
