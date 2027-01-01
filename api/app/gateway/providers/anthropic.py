"""Adapter for Claude models."""

from collections.abc import AsyncGenerator

import anthropic
import httpx2
from anthropic.types import Message as ClaudeMessage
from anthropic.types import MessageParam
from pydantic import SecretStr

from app.gateway.providers.errors import error_kind, only_provider_errors, retry_after
from app.gateway.types import (
    CompletionRequest,
    CompletionResponse,
    FinishReason,
    ProviderError,
    StreamEnd,
    StreamEvent,
    TextDelta,
    Usage,
)

NAME = "anthropic"
FINISH_REASONS: dict[str | None, FinishReason] = {
    "end_turn": "stop",
    "stop_sequence": "stop",
    "max_tokens": "length",
    "model_context_window_exceeded": "length",
    "refusal": "refusal",
}


def from_sdk(error: Exception) -> ProviderError | None:
    if isinstance(error, anthropic.APIStatusError):
        return ProviderError(
            NAME,
            error_kind(error.status_code, error.error_code, error.type),
            error.status_code,
            retry_after(error.response.headers),
        )
    if isinstance(error, anthropic.APITimeoutError):
        return ProviderError(NAME, "timeout")
    if isinstance(error, anthropic.APIConnectionError):
        return ProviderError(NAME, "unavailable")
    return ProviderError(NAME, "unknown") if isinstance(error, anthropic.AnthropicError) else None


def to_usage(usage: anthropic.types.Usage | None) -> Usage:
    """Claude's input_tokens leaves out everything that touched the cache. Ours includes it."""
    if usage is None:  # the SDK does not check that the answer is complete
        raise ProviderError(NAME, "unknown")
    read = usage.cache_read_input_tokens or 0
    written = usage.cache_creation_input_tokens or 0
    return Usage(
        input_tokens=usage.input_tokens + read + written,
        cached_input_tokens=read,
        cache_write_input_tokens=written,
        output_tokens=usage.output_tokens,
    )


def to_messages(request: CompletionRequest) -> list[MessageParam]:
    if request.temperature is not None:
        # The API rejects it for every model. Fail before sending instead of ignoring it.
        raise ProviderError(NAME, "invalid_request")
    messages: list[MessageParam] = []
    for message in request.messages:
        if message.role == "user":
            messages.append({"role": "user", "content": message.content})
        else:
            messages.append({"role": "assistant", "content": message.content})
    return messages


def to_end(message: ClaudeMessage) -> StreamEnd:
    return StreamEnd(
        model=message.model,
        finish_reason=FINISH_REASONS.get(message.stop_reason, "other"),
        usage=to_usage(message.usage),
    )


class AnthropicProvider:
    name = NAME

    def __init__(self, api_key: SecretStr, http: httpx2.AsyncClient) -> None:
        self.client = anthropic.AsyncAnthropic(
            api_key=api_key.get_secret_value(),
            http_client=http,
            timeout=http.timeout,
            max_retries=0,  # the gateway retries, and counts every attempt
            open_telemetry=False,  # its own traces could record prompts behind our back
        )

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        messages = to_messages(request)
        with only_provider_errors(NAME, from_sdk):
            message = await self.client.messages.create(
                model=request.model,
                messages=messages,
                system=request.system or anthropic.omit,
                max_tokens=request.max_tokens,
            )
            end = to_end(message)
            return CompletionResponse(
                # Other blocks hold the model's reasoning, which is not part of the answer.
                text="".join(block.text for block in message.content if block.type == "text"),
                model=end.model,
                finish_reason=end.finish_reason,
                usage=end.usage,
            )

    async def stream(self, request: CompletionRequest) -> AsyncGenerator[StreamEvent]:
        messages = to_messages(request)
        with only_provider_errors(NAME, from_sdk):
            async with self.client.messages.stream(
                model=request.model,
                messages=messages,
                system=request.system or anthropic.omit,
                max_tokens=request.max_tokens,
            ) as stream:
                async for text in stream.text_stream:
                    yield TextDelta(text=text)
                message = await stream.get_final_message()
            if message.stop_reason is None:  # the connection ended too early
                raise ProviderError(NAME, "unavailable")
            yield to_end(message)
