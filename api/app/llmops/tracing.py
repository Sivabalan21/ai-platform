"""Sends one trace per LLM call to Langfuse, in the background."""

import asyncio
import base64
import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from opentelemetry.trace import NoOpTracer, Tracer, format_trace_id
from opentelemetry.util.types import AttributeValue

from app.core.config import Settings
from app.gateway.calls import CallContent, FinishedCall
from app.llmops.trace_payload import Payload, TraceContentMode, build_trace_payload

LEVELS = {"succeeded": "DEFAULT", "cancelled": "WARNING", "failed": "ERROR"}


def number(payload: Payload, key: str) -> int:
    value = payload[key]
    return value if isinstance(value, int) else 0


def langfuse_attributes(payload: Payload, started_ns: int) -> dict[str, AttributeValue]:
    """Translate into the names that Langfuse reads.

    It gets only the payload and never the call itself, so it cannot add anything that
    build_trace_payload() left out.
    """
    observation = "langfuse.observation"
    attributes: dict[str, AttributeValue] = {
        f"{observation}.type": "generation",
        f"{observation}.model.name": str(payload["model"]),
        f"{observation}.level": LEVELS[str(payload["status"])],
        "langfuse.trace.name": str(payload["feature"]),
    }
    # Everything is also searchable by its own name.
    for key, value in payload.items():
        if value is not None and key not in ("input", "output"):
            attributes[f"{observation}.metadata.{key}"] = str(value)
    if payload["user_id"] is not None:
        attributes["langfuse.user.id"] = str(payload["user_id"])
    if payload["error_kind"] is not None:
        attributes[f"{observation}.status_message"] = str(payload["error_kind"])
    if payload["input_tokens"] is not None:
        cached = number(payload, "cached_input_tokens")
        written = number(payload, "cache_write_input_tokens")
        # Langfuse adds these up, so unlike ours, its input must leave out the cache parts.
        usage = {
            "input": number(payload, "input_tokens") - cached - written,
            "input_cached_tokens": cached,
            "input_cache_write_tokens": written,
            "output": number(payload, "output_tokens"),
        }
        attributes[f"{observation}.usage_details"] = json.dumps(usage)
    if isinstance(payload["cost_usd"], str):
        # Our own cost, so that Langfuse does not guess one from its price list.
        cost = {"total": float(payload["cost_usd"])}
        attributes[f"{observation}.cost_details"] = json.dumps(cost)
    if payload["ttft_ms"] is not None:
        first_text_at = started_ns / 1e9 + number(payload, "ttft_ms") / 1000
        attributes[f"{observation}.completion_start_time"] = datetime.fromtimestamp(
            first_text_at, UTC
        ).isoformat()
    if "input" in payload:
        attributes[f"{observation}.input"] = json.dumps(payload["input"])
    if isinstance(output := payload.get("output"), str):
        # A model can send half of a character pair. One of those would fail the whole batch.
        attributes[f"{observation}.output"] = output.encode(errors="replace").decode()
    return attributes


class CallTrace:
    """The trace of one call. Nothing is sent before finish()."""

    def __init__(self, tracer: Tracer) -> None:
        self.started_ns = time.time_ns()
        self.span = tracer.start_span("llm_call", start_time=self.started_ns)

    @property
    def trace_id(self) -> str | None:
        """None while tracing is off."""
        context = self.span.get_span_context()
        return format_trace_id(context.trace_id) if context.is_valid else None

    def finish(self, call: FinishedCall, content: CallContent, mode: TraceContentMode) -> None:
        if not self.span.is_recording():
            return
        payload = build_trace_payload(call, content, mode)
        self.span.set_attributes(langfuse_attributes(payload, self.started_ns))
        # When the call ended, not when we finished writing it down.
        self.span.end(self.started_ns + call.latency_ms * 1_000_000)


@asynccontextmanager
async def open_tracer(settings: Settings) -> AsyncIterator[Tracer]:
    """Off while the Langfuse keys are empty.

    The tracer is ours alone. As the global one, libraries would use it too, and could trace
    prompts without build_trace_payload().
    """
    public_key = settings.langfuse_public_key.get_secret_value()
    secret_key = settings.langfuse_secret_key.get_secret_value()
    if not (public_key and secret_key):
        yield NoOpTracer()
        return
    login = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode()
    exporter = OTLPSpanExporter(
        endpoint=f"{settings.langfuse_host.rstrip('/')}/api/public/otel/v1/traces",
        # Without the version, new traces can take ten minutes to appear.
        headers={"Authorization": f"Basic {login}", "x-langfuse-ingestion-version": "4"},
    )
    provider = TracerProvider(
        sampler=ALWAYS_ON,
        resource=Resource(
            {"service.name": "ai-platform-api", "langfuse.environment": settings.app_env}
        ),
        shutdown_on_exit=False,  # we do it below
    )
    # Sends from its own thread. When Langfuse is down, traces are dropped and calls go on.
    provider.add_span_processor(BatchSpanProcessor(exporter))
    try:
        yield provider.get_tracer("app.llmops")
    finally:
        await asyncio.to_thread(provider.shutdown)  # sends the rest, and may take seconds
