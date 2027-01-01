"""Sends one trace per LLM call to Langfuse, in the background."""

import asyncio
import base64
import json
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import requests
from opentelemetry.context import Context
from opentelemetry.exporter.otlp.proto.http import Compression
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanLimits, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from opentelemetry.trace import NoOpTracer, Tracer, format_trace_id
from opentelemetry.util.types import AttributeValue

from app.core.config import Settings
from app.gateway.calls import CallContent, FinishedCall
from app.gateway.types import replace_broken_characters
from app.llmops.trace_payload import Payload, TraceContentMode, build_trace_payload

LEVELS = {"succeeded": "DEFAULT", "cancelled": "WARNING", "failed": "ERROR"}
SEND_LIMIT = 3  # seconds for one batch, and for the last batches when the server stops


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
        # A streamed answer can still contain one, and it would fail the whole batch.
        attributes[f"{observation}.output"] = replace_broken_characters(output)
    return attributes


class CallTrace:
    """The trace of one call. Nothing is sent before finish()."""

    def __init__(self, tracer: Tracer) -> None:
        self.started_ns = time.time_ns()
        # The empty context makes it a trace of its own. Otherwise a caller of our API could choose
        # the trace id, as soon as web requests are traced too.
        self.span = tracer.start_span("llm_call", context=Context(), start_time=self.started_ns)

    @property
    def is_on(self) -> bool:
        return self.span.is_recording()

    @property
    def trace_id(self) -> str | None:
        """None while tracing is off."""
        context = self.span.get_span_context()
        return format_trace_id(context.trace_id) if context.is_valid else None

    def finish(self, call: FinishedCall, content: CallContent, mode: TraceContentMode) -> None:
        if not self.is_on:
            return
        payload = build_trace_payload(call, content, mode)
        self.span.set_attributes(langfuse_attributes(payload, self.started_ns))
        # When the call ended, not when we finished writing it down.
        self.span.end(self.started_ns + call.latency_ms * 1_000_000)


class LangfuseSession(requests.Session):
    """Sends our headers and no others, and treats a redirect as an error."""

    def __init__(self, login: str) -> None:
        super().__init__()
        self.trust_env = False  # no proxy or login from the environment
        self.only_headers = {
            "Authorization": f"Basic {login}",
            "Content-Type": "application/x-protobuf",
            # Without the version, new traces can take ten minutes to appear.
            "x-langfuse-ingestion-version": "4",
        }

    def request(self, *args: Any, **kwargs: Any) -> requests.Response:
        # The exporter adds headers from OTEL_* variables, which can hold the login of another
        # service.
        kwargs["headers"] = self.only_headers
        response = super().request(*args, **kwargs)
        if 300 <= response.status_code < 400:
            # The exporter does not follow it, but would count the traces as delivered.
            raise requests.HTTPError("redirected, so check LANGFUSE_HOST")
        return response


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
        session=LangfuseSession(login),
        timeout=SEND_LIMIT,
        compression=Compression.NoCompression,
    )
    provider = TracerProvider(
        sampler=ALWAYS_ON,
        resource=Resource(
            {"service.name": "ai-platform-api", "langfuse.environment": settings.app_env}
        ),
        # Set here, because OTEL_* variables could otherwise cut the prompt or drop facts.
        span_limits=SpanLimits(
            max_span_attributes=SpanLimits.UNSET, max_span_attribute_length=SpanLimits.UNSET
        ),
        shutdown_on_exit=False,  # we do it below
    )
    # Sends from its own thread. When Langfuse is down, traces are dropped and calls go on.
    provider.add_span_processor(BatchSpanProcessor(exporter))
    try:
        yield provider.get_tracer("app.llmops")
    finally:
        # Sends the rest. On its own it would try for 30 seconds, and by then Docker has killed us.
        # Closing the exporter makes it give up. A request that has started can still run out its
        # own limit.
        give_up = threading.Timer(SEND_LIMIT, exporter.shutdown)
        give_up.daemon = True
        give_up.start()
        try:
            await asyncio.to_thread(provider.shutdown)
        finally:
            give_up.cancel()
