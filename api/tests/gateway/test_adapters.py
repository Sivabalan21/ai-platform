"""The real adapters and SDKs, with only the network replaced.

The answers below are written by hand in each provider's documented format.
"""

import json
import traceback
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx2
import pytest
from pydantic import SecretStr

from app.gateway.providers.anthropic import AnthropicProvider
from app.gateway.providers.base import Provider
from app.gateway.providers.ollama import OllamaProvider
from app.gateway.providers.openai import OpenAIProvider
from app.gateway.types import (
    CompletionRequest,
    ErrorKind,
    FinishReason,
    Message,
    ProviderError,
    StreamEnd,
    StreamEvent,
    TextDelta,
    Usage,
)

MARKER = "private-customer-text"
KEY = SecretStr("test-only")
REQUEST = CompletionRequest(
    model="some-model",
    system="Be brief",
    messages=(
        Message(role="user", content="Hi"),
        Message(role="assistant", content="Hello"),
        Message(role="user", content="Bye"),
    ),
    max_tokens=50,
)
CHAT = [
    {"role": "user", "content": "Hi"},
    {"role": "assistant", "content": "Hello"},
    {"role": "user", "content": "Bye"},
]
CHAT_WITH_SYSTEM = [{"role": "system", "content": "Be brief"}, *CHAT]


@dataclass
class Network:
    """Gives every request the same answer and remembers what was sent."""

    answer: httpx2.Response | Exception = field(default_factory=lambda: httpx2.Response(500))
    sent: list[httpx2.Request] = field(default_factory=list)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.sent.append(request)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer

    @property
    def body(self) -> dict[str, Any]:
        assert len(self.sent) == 1, "the SDK must not retry by itself"
        body: dict[str, Any] = json.loads(self.sent[0].content)
        return body


@pytest.fixture
def network() -> Network:
    return Network()


@pytest.fixture
async def http(network: Network) -> AsyncIterator[httpx2.AsyncClient]:
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(network.handle)) as client:
        yield client


Build = Callable[[httpx2.AsyncClient], Provider]
BUILD: dict[str, Build] = {
    "anthropic": lambda http: AnthropicProvider(KEY, http),
    "openai": lambda http: OpenAIProvider(KEY, "https://llm.test/v1", http),
    "ollama": lambda http: OllamaProvider("http://ollama.test/", http),
}


@pytest.fixture(params=BUILD)
def provider(request: pytest.FixtureRequest, http: httpx2.AsyncClient) -> Provider:
    return BUILD[request.param](http)


def server_sent(*events: dict[str, Any], done: bool = False) -> httpx2.Response:
    text = ""
    for event in events:
        if "type" in event:  # only Anthropic names its events
            text += f"event: {event['type']}\n"
        text += f"data: {json.dumps(event)}\n\n"
    if done:
        text += "data: [DONE]\n\n"
    return httpx2.Response(200, text=text, headers={"content-type": "text/event-stream"})


def json_lines(*items: dict[str, Any]) -> httpx2.Response:
    return httpx2.Response(200, text="".join(f"{json.dumps(item)}\n" for item in items))


# --- Anthropic ---


def claude_message(**changes: object) -> dict[str, Any]:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-exact",
        "content": [
            {"type": "thinking", "thinking": "hidden reasoning", "signature": "s"},
            {"type": "text", "text": "Good"},
            {"type": "text", "text": "bye"},
        ],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {
            "input_tokens": 10,
            "cache_read_input_tokens": 200,
            "cache_creation_input_tokens": 30,
            "output_tokens": 5,
        },
    } | changes


def claude_stream(*, finished: bool = True) -> list[dict[str, Any]]:
    start = claude_message(content=[], stop_reason=None) | {
        "usage": {"input_tokens": 10, "cache_read_input_tokens": 200, "output_tokens": 1}
    }
    events: list[dict[str, Any]] = [
        {"type": "message_start", "message": start},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    ]
    for text in ("Good", "bye"):
        delta = {"type": "text_delta", "text": text}
        events.append({"type": "content_block_delta", "index": 0, "delta": delta})
    if finished:
        events += [
            {"type": "content_block_stop", "index": 0},
            {
                "type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 5},
            },
            {"type": "message_stop"},
        ]
    return events


async def test_anthropic_complete(network: Network, http: httpx2.AsyncClient) -> None:
    network.answer = httpx2.Response(200, json=claude_message())
    response = await BUILD["anthropic"](http).complete(REQUEST)

    assert response.text == "Goodbye"
    assert response.model == "claude-exact"
    assert response.finish_reason == "stop"
    # 10 new + 200 read + 30 written: the provider counts them apart, we count them together.
    assert response.usage == Usage(
        input_tokens=240, cached_input_tokens=200, cache_write_input_tokens=30, output_tokens=5
    )
    assert network.body["system"] == "Be brief"
    assert network.body["messages"] == CHAT
    assert network.body["max_tokens"] == 50


async def test_anthropic_stream(network: Network, http: httpx2.AsyncClient) -> None:
    network.answer = server_sent(*claude_stream())
    events = [event async for event in BUILD["anthropic"](http).stream(REQUEST)]
    usage = Usage(input_tokens=210, cached_input_tokens=200, output_tokens=5)
    assert events == [
        TextDelta(text="Good"),
        TextDelta(text="bye"),
        StreamEnd(model="claude-exact", finish_reason="stop", usage=usage),
    ]


async def test_anthropic_refuses_a_temperature_before_sending(
    network: Network, http: httpx2.AsyncClient
) -> None:
    request = REQUEST.model_copy(update={"temperature": 0.5})
    with pytest.raises(ProviderError) as raised:
        await BUILD["anthropic"](http).complete(request)
    assert raised.value.kind == "invalid_request"
    assert network.sent == []


# --- OpenAI ---

OPENAI_USAGE = {
    "prompt_tokens": 240,
    "completion_tokens": 5,
    "total_tokens": 245,
    "prompt_tokens_details": {"cached_tokens": 200, "cache_write_tokens": 30},
}


def gpt_chunk(delta: dict[str, Any] | None, finish: str | None = None) -> dict[str, Any]:
    choices = [] if delta is None else [{"index": 0, "delta": delta, "finish_reason": finish}]
    chunk = {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "gpt-exact"}
    return chunk | {"choices": choices, "usage": OPENAI_USAGE if delta is None else None}


def gpt_completion(message: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": "c",
        "object": "chat.completion",
        "created": 1,
        "model": "gpt-exact",
        "choices": [
            {"index": 0, "finish_reason": "stop", "message": {"role": "assistant"} | message}
        ],
        "usage": OPENAI_USAGE,
    }


async def test_openai_complete(network: Network, http: httpx2.AsyncClient) -> None:
    network.answer = httpx2.Response(200, json=gpt_completion({"content": "Goodbye"}))
    response = await BUILD["openai"](http).complete(REQUEST)

    assert (response.text, response.model) == ("Goodbye", "gpt-exact")
    assert response.finish_reason == "stop"
    # Here the provider's own total already includes the cache parts.
    assert response.usage == Usage(
        input_tokens=240, cached_input_tokens=200, cache_write_input_tokens=30, output_tokens=5
    )
    assert str(network.sent[0].url) == "https://llm.test/v1/chat/completions"
    assert network.body["messages"] == CHAT_WITH_SYSTEM
    assert network.body["max_completion_tokens"] == 50
    assert "temperature" not in network.body


async def test_openai_stream(network: Network, http: httpx2.AsyncClient) -> None:
    network.answer = server_sent(
        gpt_chunk({"role": "assistant", "content": ""}),
        gpt_chunk({"content": "Good"}),
        gpt_chunk({"content": "bye"}),
        gpt_chunk({}, "length"),
        gpt_chunk(None),
        done=True,
    )
    events = [event async for event in BUILD["openai"](http).stream(REQUEST)]
    assert events[:2] == [TextDelta(text="Good"), TextDelta(text="bye")]
    end = events[-1]
    assert len(events) == 3 and isinstance(end, StreamEnd)
    assert (end.model, end.finish_reason) == ("gpt-exact", "length")
    assert end.usage.input_tokens == 240
    assert network.body["stream_options"] == {"include_usage": True}


async def test_openai_refusal(network: Network, http: httpx2.AsyncClient) -> None:
    network.answer = httpx2.Response(
        200, json=gpt_completion({"content": None, "refusal": "I cannot help"})
    )
    response = await BUILD["openai"](http).complete(REQUEST)
    assert (response.text, response.finish_reason) == ("", "refusal")


# --- Ollama ---

OLLAMA_END = {
    "model": "llama",
    "done": True,
    "done_reason": "stop",
    "prompt_eval_count": 12,
    "eval_count": 5,
}


async def test_ollama_complete(network: Network, http: httpx2.AsyncClient) -> None:
    network.answer = httpx2.Response(200, json=OLLAMA_END | {"message": {"content": "Goodbye"}})
    request = REQUEST.model_copy(update={"temperature": 0.5})
    response = await BUILD["ollama"](http).complete(request)

    assert (response.text, response.finish_reason) == ("Goodbye", "stop")
    assert response.usage == Usage(input_tokens=12, output_tokens=5)
    assert str(network.sent[0].url) == "http://ollama.test/api/chat"
    assert network.body == {
        "model": "some-model",
        "messages": CHAT_WITH_SYSTEM,
        "stream": False,
        "options": {"num_predict": 50, "temperature": 0.5},
    }


async def test_ollama_stream(network: Network, http: httpx2.AsyncClient) -> None:
    network.answer = json_lines(
        {"model": "llama", "message": {"content": "Good"}, "done": False},
        {"model": "llama", "message": {"content": "bye"}, "done": False},
        OLLAMA_END | {"message": {"content": ""}},
    )
    events = [event async for event in BUILD["ollama"](http).stream(REQUEST)]
    assert events == [
        TextDelta(text="Good"),
        TextDelta(text="bye"),
        StreamEnd(
            model="llama", finish_reason="stop", usage=Usage(input_tokens=12, output_tokens=5)
        ),
    ]


# --- Finish reasons ---


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("max_tokens", "length"),
        ("refusal", "refusal"),
        ("something_new", "other"),
    ],
)
async def test_anthropic_finish_reasons(
    network: Network, http: httpx2.AsyncClient, reason: str, expected: FinishReason
) -> None:
    network.answer = httpx2.Response(200, json=claude_message(stop_reason=reason))
    assert (await BUILD["anthropic"](http).complete(REQUEST)).finish_reason == expected


# --- Failures, the same for every provider ---


async def call(provider: Provider, *, stream: bool) -> tuple[list[StreamEvent], ProviderError]:
    """What arrived before the failure, and the failure."""
    events: list[StreamEvent] = []
    with pytest.raises(ProviderError) as raised:
        if stream:
            async for event in provider.stream(REQUEST):
                events.append(event)
        else:
            await provider.complete(REQUEST)
    return events, raised.value


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (400, "invalid_request"),
        (401, "authentication"),
        (402, "out_of_credit"),
        (404, "invalid_request"),
        (429, "rate_limited"),
        (500, "unavailable"),
        (529, "unavailable"),
        (524, "timeout"),
    ],
)
async def test_status_decides_the_kind(
    network: Network, provider: Provider, status: int, kind: ErrorKind, stream: bool
) -> None:
    network.answer = httpx2.Response(
        status, json={"error": {"message": MARKER}}, headers={"retry-after": "7"}
    )
    _, error = await call(provider, stream=stream)
    assert (error.provider, error.kind, error.status) == (provider.name, kind, status)
    assert error.retry_after == 7
    assert len(network.sent) == 1, "the SDK must not retry by itself"
    assert MARKER not in "".join(traceback.format_exception(error))


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(
    ("failure", "kind", "may_be_charged"),
    [
        (httpx2.ReadTimeout("slow"), "timeout", True),
        (httpx2.ConnectTimeout("no answer"), "timeout", False),
        (httpx2.ConnectError("no network"), "unavailable", False),
        (httpx2.ReadError("connection lost"), "unavailable", True),
    ],
)
async def test_network_failures(
    network: Network,
    provider: Provider,
    failure: Exception,
    kind: ErrorKind,
    may_be_charged: bool,
    stream: bool,
) -> None:
    network.answer = failure
    _, error = await call(provider, stream=stream)
    assert (error.kind, error.may_be_charged) == (kind, may_be_charged)


@pytest.mark.parametrize(
    ("name", "error"),
    [
        ("openai", {"message": "No quota", "code": "insufficient_quota"}),
        (
            "anthropic",
            {
                "type": "rate_limit_error",
                "message": "Cap reached",
                "details": {"error_code": "enforced_spend_limit_reached"},
            },
        ),
    ],
)
async def test_no_credit_is_not_mistaken_for_a_rate_limit(
    network: Network, http: httpx2.AsyncClient, name: str, error: dict[str, Any]
) -> None:
    network.answer = httpx2.Response(429, json={"type": "error", "error": error})
    _, failure = await call(BUILD[name](http), stream=False)
    assert failure.kind == "out_of_credit"
    assert not failure.retryable


CUT_OFF = {
    "anthropic": server_sent(*claude_stream(finished=False)),
    "openai": server_sent(gpt_chunk({"content": "Good"}), gpt_chunk({"content": "bye"})),
    "ollama": json_lines({"message": {"content": "Good"}}, {"message": {"content": "bye"}}),
}
ERROR_INSIDE = {
    "anthropic": server_sent(
        *claude_stream(finished=False),
        {"type": "error", "error": {"type": "overloaded_error", "message": MARKER}},
    ),
    "openai": server_sent(
        gpt_chunk({"content": "Good"}),
        gpt_chunk({"content": "bye"}),
        {"error": {"message": MARKER, "type": "server_error"}},
    ),
    "ollama": json_lines(
        {"message": {"content": "Good"}}, {"message": {"content": "bye"}}, {"error": MARKER}
    ),
}


@pytest.mark.parametrize("answers", [CUT_OFF, ERROR_INSIDE], ids=["cut off", "error inside"])
async def test_a_broken_stream_never_looks_complete(
    network: Network, provider: Provider, answers: dict[str, httpx2.Response]
) -> None:
    source = answers[provider.name]
    network.answer = httpx2.Response(200, content=source.content, headers=source.headers)
    events, error = await call(provider, stream=True)
    assert events == [TextDelta(text="Good"), TextDelta(text="bye")]
    assert error.kind == "unavailable"
    assert MARKER not in str(error)


@pytest.mark.parametrize("content", ["not json", "{}"])
async def test_an_unreadable_answer_is_a_provider_error(
    network: Network, provider: Provider, content: str
) -> None:
    network.answer = httpx2.Response(
        200, text=content, headers={"content-type": "application/json"}
    )
    await call(provider, stream=False)


@pytest.mark.parametrize(
    "content", ["", "<html>Bad gateway</html>", 'event: ping\ndata: {"type": "ping"}\n\n']
)
async def test_a_stream_that_ends_before_it_starts(
    network: Network, provider: Provider, content: str
) -> None:
    network.answer = httpx2.Response(
        200, text=content, headers={"content-type": "text/event-stream"}
    )
    events, error = await call(provider, stream=True)
    assert events == []
    if content == "":
        assert error.retryable


INCOMPLETE: list[tuple[str, Any]] = [
    ("anthropic", claude_message(usage={})),
    ("anthropic", claude_message(content=[{"type": "text", "text": None}])),
    ("anthropic", [MARKER]),
    ("openai", gpt_completion({"content": MARKER}) | {"usage": {}}),
    ("openai", gpt_completion({}) | {"choices": [{"index": 0, "message": None}]}),
    ("openai", gpt_completion({}) | {"choices": [MARKER]}),
    ("openai", gpt_completion({}) | {"choices": {MARKER: 1}}),
    ("openai", [MARKER]),
    ("ollama", OLLAMA_END | {"message": None}),
    ("ollama", [MARKER]),
]


@pytest.mark.parametrize(("name", "answer"), INCOMPLETE)
async def test_missing_fields_are_a_provider_error(
    network: Network,
    http: httpx2.AsyncClient,
    caplog: pytest.LogCaptureFixture,
    name: str,
    answer: Any,
) -> None:
    network.answer = httpx2.Response(200, json=answer)
    _, error = await call(BUILD[name](http), stream=False)
    assert error.kind == "unknown"
    assert MARKER not in caplog.text
    if name != "ollama":  # its answers are checked as a whole instead
        [record] = caplog.records
        assert "Could not read the answer" in record.message
        assert record.exc_info  # says where, in case the mistake is ours


NO_TEXT = {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": None}}
INCOMPLETE_STREAMS: list[tuple[str, list[dict[str, Any]]]] = [
    ("anthropic", [*claude_stream()[:3], NO_TEXT, *claude_stream()[4:]]),  # the rest is complete
    ("anthropic", [{"type": "message_start"}]),
    ("anthropic", [{"type": "message_start", "message": None}]),
    ("anthropic", [*claude_stream(finished=False), {"type": "content_block_delta", "index": 0}]),
    ("anthropic", [*claude_stream(finished=False), {"type": "message_delta", "delta": None}]),
    (
        "anthropic",
        [{"type": "message_start", "message": claude_message(usage={})}, *claude_stream()[1:]],
    ),
    ("openai", [gpt_chunk({"content": "Good"}), gpt_chunk({}) | {"choices": [{"delta": None}]}]),
    ("openai", [gpt_chunk({}, "stop"), gpt_chunk(None) | {"usage": {}}]),
]


@pytest.mark.parametrize(("name", "events"), INCOMPLETE_STREAMS)
async def test_missing_fields_in_a_stream_are_a_provider_error(
    network: Network, http: httpx2.AsyncClient, name: str, events: list[dict[str, Any]]
) -> None:
    network.answer = server_sent(*events)
    _, error = await call(BUILD[name](http), stream=True)
    assert error.kind == "unknown"


async def test_half_of_a_character_is_replaced(network: Network, http: httpx2.AsyncClient) -> None:
    """Otherwise the answer could not be sent to the user, after we paid for it."""
    broken = json.dumps(gpt_completion({"content": "Good\ud83d"}))
    network.answer = httpx2.Response(200, text=broken, headers={"content-type": "application/json"})
    response = await BUILD["openai"](http).complete(REQUEST)
    assert response.text == "Good\N{REPLACEMENT CHARACTER}"
    assert response.model_dump_json()


async def test_anthropic_answer_without_content(network: Network, http: httpx2.AsyncClient) -> None:
    network.answer = httpx2.Response(200, json=claude_message(content=None))
    assert (await BUILD["anthropic"](http).complete(REQUEST)).text == ""


async def test_the_environment_cannot_send_our_key_elsewhere(
    network: Network, http: httpx2.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://elsewhere.test")
    network.answer = httpx2.Response(200, json=claude_message())
    await BUILD["anthropic"](http).complete(REQUEST)
    assert network.sent[0].url.host == "api.anthropic.com"
