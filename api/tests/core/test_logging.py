import json
import logging
import sys

import pytest

from app.core.logging import JsonFormatter, configure_logging


def make_record(message: str, *, with_error: bool = False) -> logging.LogRecord:
    exc_info = sys.exc_info() if with_error else None
    return logging.LogRecord("app", logging.INFO, "file.py", 1, message, None, exc_info)


def test_log_line_is_json() -> None:
    entry = json.loads(JsonFormatter().format(make_record("started")))

    assert entry["level"] == "INFO"
    assert entry["message"] == "started"


def test_exception_type_is_logged_but_not_its_text() -> None:
    # Built at runtime, because the logged stack includes this file's source lines.
    private_text = "-".join(["private", "host"])
    try:
        raise ConnectionError(private_text)
    except ConnectionError:
        line = JsonFormatter().format(make_record("failed", with_error=True))

    assert json.loads(line)["error_type"] == "ConnectionError"
    assert private_text not in line


@pytest.mark.parametrize(("level", "expected"), [("DEBUG", logging.INFO), ("ERROR", logging.ERROR)])
def test_debug_mode_does_not_log_files_or_secrets(level: str, expected: int) -> None:
    """In debug mode the S3 library logs request bodies, and Authlib the PKCE secret."""
    configure_logging(level)

    assert logging.getLogger("botocore.endpoint").getEffectiveLevel() == expected
    assert logging.getLogger("aiobotocore").getEffectiveLevel() == expected
    assert logging.getLogger("authlib.integrations").getEffectiveLevel() == expected
    for name in ("anthropic", "openai", "httpcore2.http11"):
        assert logging.getLogger(name).getEffectiveLevel() == expected


def test_addresses_of_providers_are_not_logged() -> None:
    """At INFO, httpx2 logs the whole URL, which can contain a password."""
    configure_logging("INFO")

    assert logging.getLogger("httpx2").getEffectiveLevel() == logging.WARNING


def test_access_log_leaves_out_the_query_string(capsys: pytest.CaptureFixture[str]) -> None:
    """It can contain the name of an uploaded file."""
    configure_logging("INFO")

    logging.getLogger("uvicorn.access").info(
        '%s - "%s %s HTTP/%s" %d', "127.0.0.1:1", "POST", "/documents?name=Layoffs", "1.1", 201
    )

    line = json.loads(capsys.readouterr().err)
    assert line["message"] == '127.0.0.1:1 - "POST /documents HTTP/1.1" 201'
