"""What really leaves the gateway as a trace or a log line (needs `make up`).

Real adapters and the real database, with a fake network and traces that stay in memory.
"""

import asyncio
import base64
import json
import logging
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import aclosing, contextmanager
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from typing import Any
from uuid import UUID

import httpx2
import pytest
from opentelemetry import context, trace
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.core.config import Settings
from app.core.logging import configure_logging
from app.gateway.calls import Caller
from app.gateway.ledger import Ledger
from app.gateway.providers.ollama import OllamaProvider
from app.gateway.providers.openai import OpenAIProvider
from app.gateway.retry import Retrier
from app.gateway.service import Gateway, open_gateway
from app.gateway.types import CompletionRequest, Message, ProviderError
from app.llmops.trace_payload import TraceContentMode
from app.llmops.tracing import open_tracer
from tests.gateway.fake_guard import OpenGuard
from tests.tenancy.helpers import Tenants, query

MARKER = "private-customer-text"
REQUEST = CompletionRequest(
    model="gpt-6-luna",
    system=f"system {MARKER}",
    messages=(Message(role="user", content=f"question {MARKER}"),),
    max_tokens=10,
)
LOCAL = REQUEST.model_copy(update={"model": "llama3.2:3b"})
ANSWER = {
    "id": "c",
    "object": "chat.completion",
    "created": 1,
    "model": "gpt-exact",
    "choices": [
        {
            "index": 0,
            "finish_reason": "stop",
            "message": {"role": "assistant", "content": f"answer {MARKER}"},
        }
    ],
    "usage": {
        "prompt_tokens": 1_000,
        "completion_tokens": 500,
        "total_tokens": 1_500,
        "prompt_tokens_details": {"cached_tokens": 600, "cache_write_tokens": 300},
    },
}
LINES = [
    {"model": "llama", "message": {"content": f"answer {MARKER} "}, "done": False},
    {"model": "llama", "message": {"content": "more"}, "done": False},
    {"model": "llama", "done": True, "done_reason": "stop", "eval_count": 2},
]


def json_lines(*items: dict[str, Any]) -> httpx2.Response:
    return httpx2.Response(200, text="".join(f"{json.dumps(item)}\n" for item in items))


@pytest.fixture
def traces() -> InMemorySpanExporter:
    return InMemorySpanExporter()


@pytest.fixture
async def engine(tenants: Tenants) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(tenants.app_url, hide_parameters=True)
    yield engine
    await engine.dispose()


@pytest.fixture
def debug_logs(capsys: pytest.CaptureFixture[str]) -> Iterator[pytest.CaptureFixture[str]]:
    """Log as much as possible, the way the real app does."""
    root = logging.getLogger()
    handlers, level = root.handlers, root.level
    configure_logging("DEBUG")
    yield capsys
    root.handlers, root.level = handlers, level


@pytest.fixture
def caller(tenants: Tenants) -> Caller:
    return Caller(tenants.org_a, None, "gateway_test")


async def no_sleep(seconds: float) -> None:
    pass


def gateway_with(
    answer: httpx2.Response,
    engine: AsyncEngine,
    traces: InMemorySpanExporter,
    mode: TraceContentMode = "metadata",
) -> Gateway:
    http = httpx2.AsyncClient(transport=httpx2.MockTransport(lambda request: answer))
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(traces))
    return Gateway(
        {
            "openai": OpenAIProvider(SecretStr("test-only"), "https://llm.test/v1", http),
            "ollama": OllamaProvider("http://ollama.test", http),
        },
        Ledger(engine, mode),
        OpenGuard(),
        new_retrier=lambda: Retrier(sleep=no_sleep),
        tracer=provider.get_tracer("test"),
    )


def only_trace(traces: InMemorySpanExporter) -> ReadableSpan:
    [span] = traces.get_finished_spans()
    return span


def attribute(span: ReadableSpan, name: str) -> Any:
    return (span.attributes or {}).get(f"langfuse.observation.{name}")


async def choose(tenants: Tenants, org_id: UUID, mode: str) -> None:
    await query(
        tenants.admin_url,
        f"UPDATE organizations SET trace_content_mode = '{mode}' WHERE id = '{org_id}'",  # noqa: S608
    )


async def test_trace_has_the_facts_and_the_ledger_has_its_id(
    engine: AsyncEngine, traces: InMemorySpanExporter, caller: Caller, tenants: Tenants
) -> None:
    await gateway_with(httpx2.Response(200, json=ANSWER), engine, traces).complete(caller, REQUEST)

    span = only_trace(traces)
    assert attribute(span, "type") == "generation"
    assert attribute(span, "model.name") == "gpt-6-luna"
    assert attribute(span, "metadata.org_id") == str(caller.org_id)
    # Langfuse adds these up to 1,500, which is what OpenAI reported.
    assert json.loads(attribute(span, "usage_details")) == {
        "input": 100,
        "input_cached_tokens": 600,
        "input_cache_write_tokens": 300,
        "output": 500,
    }
    # 100 x 0.10 + 600 x 0.01 + 300 x 0.125 + 500 x 0.50 = 303.5 per million
    assert json.loads(attribute(span, "cost_details")) == {"total": 0.0003035}
    assert span.context is not None
    ids = await query(tenants.admin_url, "SELECT trace_id FROM llm_calls")
    assert ids == [f"{span.context.trace_id:032x}"]


FAILURES = {
    "refused": httpx2.Response(400, json={"error": {"message": f"Bad prompt: {MARKER}"}}),
    "no answer": httpx2.Response(200, text=MARKER, headers={"content-type": "application/json"}),
}


@pytest.mark.parametrize("name", ["answer", *FAILURES])
async def test_metadata_mode_never_writes_the_text_of_a_call(
    engine: AsyncEngine,
    traces: InMemorySpanExporter,
    caller: Caller,
    debug_logs: pytest.CaptureFixture[str],
    name: str,
) -> None:
    answer = FAILURES.get(name) or httpx2.Response(200, json=ANSWER)
    gateway = gateway_with(answer, engine, traces)
    if name == "answer":
        await gateway.complete(caller, REQUEST)
    else:
        with pytest.raises(ProviderError) as raised:
            await gateway.complete(caller, REQUEST)
        logging.getLogger("app").error("call failed", exc_info=raised.value)

    assert only_trace(traces).to_json()
    assert MARKER not in only_trace(traces).to_json()
    printed = debug_logs.readouterr()
    if name != "answer":
        assert "call failed" in printed.err  # so the logs really were captured
    assert MARKER not in printed.out + printed.err


@pytest.mark.parametrize("ending", ["complete", "error", "reader leaves"])
async def test_metadata_mode_never_writes_the_text_of_a_stream(
    engine: AsyncEngine,
    traces: InMemorySpanExporter,
    caller: Caller,
    debug_logs: pytest.CaptureFixture[str],
    ending: str,
) -> None:
    lines = [*LINES[:2], {"error": f"Crashed on {MARKER}"}] if ending == "error" else LINES
    gateway = gateway_with(json_lines(*lines), engine, traces)
    async with aclosing(gateway.stream(caller, LOCAL)) as events:
        if ending == "error":
            with pytest.raises(ProviderError):
                [event async for event in events]
        elif ending == "complete":
            assert [event async for event in events]
        else:
            await anext(events)

    span = only_trace(traces)
    expected = {"complete": "DEFAULT", "error": "ERROR", "reader leaves": "WARNING"}
    assert attribute(span, "level") == expected[ending]
    assert attribute(span, "completion_start_time") is not None
    assert MARKER not in span.to_json()
    printed = debug_logs.readouterr()
    assert MARKER not in printed.out + printed.err


async def test_full_mode_has_the_text_in_the_trace_but_not_in_the_logs(
    engine: AsyncEngine,
    traces: InMemorySpanExporter,
    caller: Caller,
    tenants: Tenants,
    debug_logs: pytest.CaptureFixture[str],
) -> None:
    await choose(tenants, caller.org_id, "full")
    gateway = gateway_with(json_lines(*LINES), engine, traces)
    assert [event async for event in gateway.stream(caller, LOCAL)]

    span = only_trace(traces)
    assert json.loads(attribute(span, "input")) == [
        {"role": "system", "content": f"system {MARKER}"},
        {"role": "user", "content": f"question {MARKER}"},
    ]
    assert attribute(span, "output") == f"answer {MARKER} more"
    printed = debug_logs.readouterr()
    assert MARKER not in printed.out + printed.err


@pytest.mark.parametrize(
    ("default", "chosen_by_a", "chosen_by_b", "has_text"),
    [
        ("full", None, None, True),
        ("full", "metadata", None, False),  # the organization wants less than the default
        ("metadata", None, "full", False),  # the choice of another one does not count
    ],
)
async def test_the_choice_of_the_organization_comes_first(
    engine: AsyncEngine,
    traces: InMemorySpanExporter,
    caller: Caller,
    tenants: Tenants,
    default: TraceContentMode,
    chosen_by_a: str | None,
    chosen_by_b: str | None,
    has_text: bool,
) -> None:
    if chosen_by_a:
        await choose(tenants, tenants.org_a, chosen_by_a)
    if chosen_by_b:
        await choose(tenants, tenants.org_b, chosen_by_b)
    gateway = gateway_with(httpx2.Response(200, json=ANSWER), engine, traces, default)
    await gateway.complete(caller, REQUEST)
    assert (MARKER in only_trace(traces).to_json()) is has_text


async def test_no_text_when_the_choice_cannot_be_read(
    traces: InMemorySpanExporter, caller: Caller
) -> None:
    nowhere = create_async_engine("postgresql+asyncpg://nobody@localhost:1/none")
    gateway = gateway_with(httpx2.Response(200, json=ANSWER), nowhere, traces, "full")
    await gateway.complete(caller, REQUEST)
    assert MARKER not in only_trace(traces).to_json()


async def test_half_of_a_character_pair_is_replaced(
    engine: AsyncEngine, traces: InMemorySpanExporter, caller: Caller
) -> None:
    """Protobuf refuses it, and then the other traces of the same batch would be lost too."""
    choice = {"index": 0, "delta": {"content": "answer \ud83d"}, "finish_reason": "stop"}
    chunk = ANSWER | {"object": "chat.completion.chunk", "choices": [choice]}
    answer = httpx2.Response(
        200, text=f"data: {json.dumps(chunk)}\n\n", headers={"content-type": "text/event-stream"}
    )
    gateway = gateway_with(answer, engine, traces, "full")
    assert [event async for event in gateway.stream(caller, REQUEST)]
    assert attribute(only_trace(traces), "output") == "answer \N{REPLACEMENT CHARACTER}"


async def test_a_cancelled_write_is_logged_and_traced_without_text(
    traces: InMemorySpanExporter,
    caller: Caller,
    engine: AsyncEngine,
    debug_logs: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writing = asyncio.Event()

    async def hang(*args: object) -> None:
        writing.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("app.gateway.ledger.set_current_org", hang)
    gateway = gateway_with(httpx2.Response(200, json=ANSWER), engine, traces, "full")
    call = asyncio.create_task(gateway.complete(caller, REQUEST))
    await asyncio.wait_for(writing.wait(), 5)
    for write in gateway.ledger.writes:
        write.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call

    assert MARKER not in only_trace(traces).to_json()
    printed = debug_logs.readouterr().err
    assert "missing from the ledger" in printed
    assert MARKER not in printed


# --- The real sender, and a small server in the place of Langfuse ---


class FakeLangfuse(ThreadingHTTPServer):
    def __init__(self, status: int = 200, hang: bool = False) -> None:
        super().__init__(("127.0.0.1", 0), FakeLangfuseHandler)
        self.status = status
        self.hang = hang
        self.stopped = Event()
        self.requests: list[tuple[str, dict[str, str], bytes]] = []


class FakeLangfuseHandler(BaseHTTPRequestHandler):
    server: FakeLangfuse

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        headers = {name.lower(): value for name, value in self.headers.items()}
        self.server.requests.append((self.path, headers, body))
        if self.server.hang:
            self.server.stopped.wait(30)
            return
        self.send_response(self.server.status)
        self.send_header("Location", "/elsewhere")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        pass


@contextmanager
def fake_langfuse(status: int = 200, hang: bool = False) -> Iterator[FakeLangfuse]:
    server = FakeLangfuse(status, hang)
    Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        yield server
    finally:
        server.stopped.set()
        server.shutdown()
        server.server_close()


def with_langfuse(settings: Settings, host: str) -> Settings:
    return settings.model_copy(
        update={
            "app_env": "test",
            "langfuse_public_key": SecretStr("public"),
            "langfuse_secret_key": SecretStr("private"),
            "langfuse_host": host,
        }
    )


def address(server: FakeLangfuse) -> str:
    return f"http://127.0.0.1:{server.server_port}"


async def test_langfuse_gets_the_right_request(
    settings: Settings,
    engine: AsyncEngine,
    redis: Redis,
    caller: Caller,
    tenants: Tenants,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await choose(tenants, caller.org_id, "full")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "x-other-service=its-login")
    monkeypatch.setenv("OTEL_SPAN_ATTRIBUTE_VALUE_LENGTH_LIMIT", "5")
    monkeypatch.setenv("OTEL_SPAN_ATTRIBUTE_COUNT_LIMIT", "2")
    http = httpx2.AsyncClient(transport=httpx2.MockTransport(lambda request: json_lines(*LINES)))
    before = time.time_ns()
    with fake_langfuse() as server:
        async with open_gateway(with_langfuse(settings, address(server)), engine, redis) as gateway:
            gateway.providers = {"ollama": OllamaProvider("http://ollama.test", http)}
            assert [event async for event in gateway.stream(caller, LOCAL)]
    after = time.time_ns()

    [(path, headers, body)] = server.requests
    assert path == "/api/public/otel/v1/traces"
    scheme, login = headers["authorization"].split()
    assert (scheme, base64.b64decode(login)) == ("Basic", b"public:private")
    assert headers["content-type"] == "application/x-protobuf"
    assert headers["x-langfuse-ingestion-version"] == "4"
    assert "x-other-service" not in headers

    [resource] = ExportTraceServiceRequest.FromString(body).resource_spans
    assert {item.key: item.value.string_value for item in resource.resource.attributes} == {
        "service.name": "ai-platform-api",
        "langfuse.environment": "test",
    }
    [span] = resource.scope_spans[0].spans
    sent = {item.key: item.value.string_value for item in span.attributes}
    assert sent["langfuse.observation.output"] == f"answer {MARKER} more"
    assert len(json.loads(sent["langfuse.observation.input"])) == 2

    [row] = await query(
        tenants.admin_url,
        "SELECT trace_id || ' ' || latency_ms || ' ' || ttft_ms FROM llm_calls",
    )
    trace_id, latency_ms, ttft_ms = str(row).split()
    assert span.trace_id.hex() == trace_id
    assert before <= span.start_time_unix_nano <= after
    assert span.end_time_unix_nano - span.start_time_unix_nano == int(latency_ms) * 1_000_000
    first_text_at = datetime.fromisoformat(sent["langfuse.observation.completion_start_time"])
    expected = span.start_time_unix_nano / 1e9 + int(ttft_ms) / 1000
    assert first_text_at.timestamp() == pytest.approx(expected, abs=0.001)


async def test_a_redirect_is_reported(settings: Settings, caplog: pytest.LogCaptureFixture) -> None:
    with fake_langfuse(status=308) as server:
        async with open_tracer(with_langfuse(settings, address(server))) as tracer:
            tracer.start_span("x").end()
    assert len(server.requests) == 1  # not followed
    assert "check LANGFUSE_HOST" in caplog.text


async def test_a_langfuse_that_hangs_does_not_hold_up_the_shutdown(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.llmops.tracing.SEND_LIMIT", 0.3)
    with fake_langfuse(hang=True) as server:
        async with open_tracer(with_langfuse(settings, address(server))) as tracer:
            for _ in range(2_000):  # four batches, which would each wait for the limit
                tracer.start_span("x").end()
            started_at = time.monotonic()
        assert time.monotonic() - started_at < 1
    assert server.requests


async def test_a_trace_id_is_never_taken_from_outside(
    engine: AsyncEngine, traces: InMemorySpanExporter, caller: Caller
) -> None:
    outside = trace.SpanContext(0xABC, 1, is_remote=True, trace_flags=trace.TraceFlags(1))
    token = context.attach(trace.set_span_in_context(trace.NonRecordingSpan(outside)))
    try:
        gateway = gateway_with(httpx2.Response(200, json=ANSWER), engine, traces)
        await gateway.complete(caller, REQUEST)
    finally:
        context.detach(token)
    span = only_trace(traces)
    assert span.parent is None
    assert span.context is not None
    assert span.context.trace_id != 0xABC


async def test_an_unreachable_langfuse_does_not_disturb_calls(
    settings: Settings,
    engine: AsyncEngine,
    redis: Redis,
    caller: Caller,
    tenants: Tenants,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.llmops.tracing.SEND_LIMIT", 0.3)
    broken = with_langfuse(settings, "http://localhost:1")
    async with open_gateway(broken, engine, redis) as gateway:
        http = httpx2.AsyncClient(
            transport=httpx2.MockTransport(lambda request: httpx2.Response(200, json=ANSWER))
        )
        gateway.providers = {"openai": OpenAIProvider(SecretStr("x"), "https://llm.test", http)}
        assert (await gateway.complete(caller, REQUEST)).text
    assert await query(tenants.admin_url, "SELECT trace_id IS NOT NULL FROM llm_calls") == [True]


async def test_without_keys_there_is_no_trace_id(
    settings: Settings, engine: AsyncEngine, redis: Redis, caller: Caller, tenants: Tenants
) -> None:
    async with open_gateway(settings, engine, redis) as gateway:
        http = httpx2.AsyncClient(
            transport=httpx2.MockTransport(lambda request: httpx2.Response(200, json=ANSWER))
        )
        gateway.providers = {"openai": OpenAIProvider(SecretStr("x"), "https://llm.test", http)}
        await gateway.complete(caller, REQUEST)
    assert await query(tenants.admin_url, "SELECT trace_id FROM llm_calls") == [None]
