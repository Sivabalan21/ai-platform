"""POST /gateway/test, with a fake provider behind the real app (needs `make up`)."""

import asyncio
import json
from collections.abc import AsyncGenerator, MutableMapping
from decimal import Decimal
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from app.gateway.retry import Retrier
from app.gateway.streaming import to_server_sent_events
from app.gateway.types import (
    CompletionResponse,
    ErrorKind,
    ProviderError,
    StreamEvent,
    TextDelta,
    Usage,
)
from tests.auth.conftest import LogInAs
from tests.gateway.fake_provider import BrokenStream, FakeProvider, Outcome
from tests.tenancy.helpers import Tenants, query

MARKER = "private-customer-text"
BODY = {"model": "claude-haiku-5-5", "prompt": MARKER}
ANSWER = CompletionResponse(
    text="Hello\n\nthere",
    model="claude-exact",
    finish_reason="stop",
    usage=Usage(input_tokens=1_000, output_tokens=500),
)
BUSY = ProviderError("anthropic", "rate_limited", 429)


async def no_sleep(seconds: float) -> None:
    pass


def use_fake(app: FastAPI, *outcomes: Outcome) -> FakeProvider:
    provider = FakeProvider(*outcomes)
    app.state.gateway.providers = {"anthropic": provider}
    app.state.gateway.new_retrier = lambda: Retrier(sleep=no_sleep)
    return provider


def read_events(text: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for block in text.strip().split("\n\n"):
        name, data = block.split("\n")
        events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


async def ledger(tenants: Tenants, column: str) -> list[str]:
    return await query(tenants.admin_url, f"SELECT {column} FROM llm_calls")  # noqa: S608


async def test_answer_with_usage_and_cost(
    app: FastAPI,
    client: AsyncClient,
    log_in_as: LogInAs,
    tenants: Tenants,
) -> None:
    provider = use_fake(app, ANSWER)
    await log_in_as("admin")
    response = await client.post("/gateway/test", json=BODY | {"system": "Be brief"})

    assert response.status_code == 200
    answer = response.json()
    assert answer["text"] == ANSWER.text
    assert answer["usage"]["input_tokens"] == 1_000
    assert Decimal(answer["cost_usd"]) == Decimal("0.00035")
    assert await ledger(tenants, "cost_usd") == [Decimal("0.00035")]
    assert await ledger(tenants, "org_id") == [tenants.org_a]
    [request] = provider.requests
    assert (request.system, request.messages[0].content) == ("Be brief", MARKER)


async def test_only_admins_may_spend_money(
    app: FastAPI,
    client: AsyncClient,
    log_in_as: LogInAs,
) -> None:
    provider = use_fake(app, ANSWER)
    for role in ("engineer", "pm", "analyst", "viewer"):
        await log_in_as(role)
        assert (await client.post("/gateway/test", json=BODY)).status_code == 403
    assert provider.requests == []


async def test_stream_arrives_as_events(
    app: FastAPI,
    client: AsyncClient,
    log_in_as: LogInAs,
    tenants: Tenants,
) -> None:
    use_fake(app, ANSWER)
    await log_in_as("admin")
    response = await client.post("/gateway/test", json=BODY | {"stream": True})

    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-store"
    *texts, (last, end) = read_events(response.text)
    assert [name for name, _ in texts] == ["text", "text"]
    assert "".join(data["text"] for _, data in texts) == ANSWER.text  # with its line breaks
    assert (last, end["finish_reason"]) == ("end", "stop")
    assert end["usage"]["output_tokens"] == 500
    assert await ledger(tenants, "ttft_ms IS NOT NULL") == [True]


async def test_an_error_before_the_first_text_has_an_error_status(
    app: FastAPI,
    client: AsyncClient,
    log_in_as: LogInAs,
) -> None:
    use_fake(app, BUSY, BUSY, BUSY)
    await log_in_as("admin")
    response = await client.post("/gateway/test", json=BODY | {"stream": True})
    assert response.status_code == 503


async def test_an_error_in_the_middle_is_an_event(
    app: FastAPI,
    client: AsyncClient,
    log_in_as: LogInAs,
    tenants: Tenants,
) -> None:
    use_fake(app, BrokenStream(("Hel",), BUSY))
    await log_in_as("admin")
    response = await client.post("/gateway/test", json=BODY | {"stream": True})
    assert read_events(response.text) == [
        ("text", {"text": "Hel"}),
        ("error", {"kind": "rate_limited"}),
    ]
    assert await ledger(tenants, "status") == ["failed"]


@pytest.mark.parametrize("version", ["2.3", "2.4"])  # servers report a disconnect in two ways
async def test_a_browser_that_leaves_ends_the_call(
    app: FastAPI,
    client: AsyncClient,
    log_in_as: LogInAs,
    tenants: Tenants,
    version: str,
) -> None:
    provider = use_fake(app, ANSWER)
    await log_in_as("admin")
    request = client.build_request("POST", "/gateway/test", json=BODY | {"stream": True})
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": version},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/gateway/test",
        "raw_path": b"/gateway/test",
        "query_string": b"",
        "headers": [(key.lower(), value) for key, value in request.headers.raw],
    }
    incoming = [{"type": "http.request", "body": request.content, "more_body": False}]

    async def receive() -> MutableMapping[str, Any]:
        return incoming.pop(0) if incoming else {"type": "http.disconnect"}

    async def send(message: MutableMapping[str, Any]) -> None:
        if message["type"] == "http.response.body":
            if version == "2.4":
                raise OSError
            await asyncio.Event().wait()  # nobody reads any more

    try:
        await app(scope, receive, send)
    except Exception as error:  # the server would log this one
        assert type(error).__name__ == "ClientDisconnect"  # noqa: PT017
    await app.state.gateway.ledger.finish()

    assert provider.closed_streams == 1
    assert await ledger(tenants, "status") == ["cancelled"]


@pytest.mark.parametrize(
    ("kind", "status"),
    [
        ("invalid_request", 422),
        ("timeout", 504),
        ("unavailable", 503),
        ("authentication", 502),
        ("out_of_credit", 502),
    ],
)
async def test_provider_errors(
    app: FastAPI,
    client: AsyncClient,
    log_in_as: LogInAs,
    kind: ErrorKind,
    status: int,
) -> None:
    use_fake(app, *[ProviderError("anthropic", kind)] * 3)
    await log_in_as("admin")
    response = await client.post("/gateway/test", json=BODY)
    assert response.status_code == status
    assert response.json() == {"detail": f"The call to anthropic failed: {kind}"}


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"model": "not-in-the-list"}, 422),
        ({"model": "gpt-6-luna"}, 503),  # its provider is off in this test
        ({"prompt": ""}, 422),
        ({"max_tokens": 1_000_000}, 422),
    ],
)
@pytest.mark.parametrize("stream", [False, True])
async def test_requests_that_never_reach_a_provider(
    app: FastAPI,
    client: AsyncClient,
    log_in_as: LogInAs,
    tenants: Tenants,
    change: dict[str, object],
    status: int,
    stream: bool,
) -> None:
    provider = use_fake(app, ANSWER)
    await log_in_as("admin")
    response = await client.post("/gateway/test", json=BODY | {"stream": stream} | change)
    assert response.status_code == status
    assert MARKER not in response.text
    assert provider.requests == []
    assert await ledger(tenants, "id") == []


async def test_a_bug_in_the_middle_still_ends_with_an_error_event() -> None:
    async def broken() -> AsyncGenerator[StreamEvent]:
        raise IndexError(MARKER)
        yield

    events = "".join(
        [part async for part in to_server_sent_events(TextDelta(text="Hel"), broken())]
    )
    assert read_events(events) == [("text", {"text": "Hel"}), ("error", {"kind": "unknown"})]


async def test_only_models_that_work_are_listed(
    app: FastAPI, client: AsyncClient, log_in_as: LogInAs
) -> None:
    use_fake(app)
    await log_in_as("admin")
    models = (await client.get("/gateway/models")).json()
    assert {"name": "claude-haiku-5-5", "provider": "anthropic"} in models
    assert {model["provider"] for model in models} == {"anthropic"}  # the others have no key
