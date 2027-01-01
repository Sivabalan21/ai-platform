"""Structured logging: one JSON object per line."""

import json
import logging
import traceback
from datetime import UTC, datetime


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info and record.exc_info[0]:
            # Leave out the exception text: it can contain connection URLs or user data.
            entry["error_type"] = record.exc_info[0].__name__
            entry["stack"] = traceback.format_tb(record.exc_info[2])
        return json.dumps(entry)


class WithoutQueryString(logging.Filter):
    """Uvicorn logs the whole URL, and ours can contain private data such as file names."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                arg.partition("?")[0] if isinstance(arg, str) else arg for arg in record.args
            )
        return True


def configure_logging(level: str) -> None:
    """Send every log line, including Uvicorn's, through the JSON formatter."""
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    # In debug mode these log the contents of uploaded documents, secrets of Google logins, and
    # details of LLM calls.
    for name in (
        "botocore",
        "aiobotocore",
        "authlib",
        "anthropic",
        "openai",
        "httpcore2",
        "urllib3",
    ):
        logging.getLogger(name).setLevel(max(root.level, logging.INFO))
    # Already at INFO it logs every URL, and the address of a provider can contain a password.
    logging.getLogger("httpx2").setLevel(max(root.level, logging.WARNING))
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
    logging.getLogger("uvicorn.access").filters = [WithoutQueryString()]
