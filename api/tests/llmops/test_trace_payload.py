import json
from dataclasses import fields
from decimal import Decimal
from uuid import UUID

from app.gateway.calls import CallContent, Caller, FinishedCall
from app.gateway.types import Message, Usage
from app.llmops.scrubbing import REDACTED
from app.llmops.trace_payload import build_trace_payload

MARKER = "private-customer-text"
SECRET = "sk-" + "a1" * 20  # pragma: allowlist secret
CALL = FinishedCall(
    caller=Caller(UUID(int=1), UUID(int=2), "gateway_test"),
    provider="anthropic",
    model="claude-haiku-5-5",
    status="succeeded",
    error_kind=None,
    attempts=1,
    usage=Usage(input_tokens=10, cached_input_tokens=4, output_tokens=5),
    cost_usd=Decimal("0.0000001"),
    latency_ms=900,
    ttft_ms=200,
    trace_id="abc",
)
CONTENT = CallContent(
    system=f"system {MARKER}",
    messages=(Message(role="user", content=f"question {MARKER} {SECRET}"),),
    answer=f"answer {MARKER} {SECRET}",
)


def test_metadata_has_every_fact_and_no_text() -> None:
    payload = build_trace_payload(CALL, CONTENT, "metadata")

    assert MARKER not in json.dumps(payload)
    assert payload == {
        "org_id": str(UUID(int=1)),
        "user_id": str(UUID(int=2)),
        "feature": "gateway_test",
        "provider": "anthropic",
        "model": "claude-haiku-5-5",
        "status": "succeeded",
        "error_kind": None,
        "attempts": 1,
        "input_tokens": 10,
        "cached_input_tokens": 4,
        "cache_write_input_tokens": 0,
        "output_tokens": 5,
        "cost_usd": "0.0000001",  # not 1E-7
        "estimated_cost_usd": None,
        "latency_ms": 900,
        "ttft_ms": 200,
        "trace_id": "abc",
    }


def test_full_adds_the_text_without_secrets() -> None:
    payload = build_trace_payload(CALL, CONTENT, "full")

    assert payload["input"] == [
        {"role": "system", "content": f"system {MARKER}"},
        {"role": "user", "content": f"question {MARKER} {REDACTED}"},
    ]
    assert payload["output"] == f"answer {MARKER} {REDACTED}"
    facts = {key: value for key, value in payload.items() if key not in ("input", "output")}
    assert facts == build_trace_payload(CALL, CONTENT, "metadata")


def test_printing_the_content_does_not_show_it() -> None:
    assert MARKER not in repr(CONTENT)


def test_the_facts_have_no_place_for_text() -> None:
    """Somebody who adds a field to FinishedCall should think about traces first."""
    assert {field.name for field in fields(FinishedCall)} == {
        "caller",
        "provider",
        "model",
        "status",
        "error_kind",
        "attempts",
        "usage",
        "cost_usd",
        "estimated_cost_usd",
        "latency_ms",
        "ttft_ms",
        "trace_id",
    }
