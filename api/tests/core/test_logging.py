import json
import logging
import sys

from app.core.logging import JsonFormatter


def make_record(message: str, *, with_error: bool = False) -> logging.LogRecord:
    exc_info = sys.exc_info() if with_error else None
    return logging.LogRecord("app", logging.INFO, "file.py", 1, message, None, exc_info)


def test_log_line_is_json() -> None:
    entry = json.loads(JsonFormatter().format(make_record("started")))

    assert entry["level"] == "INFO"
    assert entry["message"] == "started"


def test_exception_type_is_logged_but_not_its_text() -> None:
    try:
        raise ConnectionError("private-host refused")
    except ConnectionError:
        line = JsonFormatter().format(make_record("failed", with_error=True))

    assert json.loads(line)["error_type"] == "ConnectionError"
    assert "private-host refused" not in json.loads(line)["message"]
