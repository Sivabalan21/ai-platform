"""Adapter for Claude models."""

from collections.abc import AsyncGenerator

import anthropic
import httpx2
from anthropic.types import MessageDeltaUsage, MessageParam
from pydantic import SecretStr

from app.gateway.providers.errors import (
    error_kind,
    never_sent,
    only_provider_errors,
    reading_answer,
    retry_after,
)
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
# Set here, or the SDK would take it from an environment variable and send our key there.
BASE_URL = "https://api.anthropic.com"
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
        return ProviderError(NAME, "timeout", never_sent=never_sent(error.__cause__))
    if isinstance(error, anthropic.APIConnectionError):
        return ProviderError(NAME, "unavailable", never_sent=never_sent(error.__cause__))
    return ProviderError(NAME, "unknown") if isinstance(error, anthropic.AnthropicError) else None


def to_usage(usage: anthropic.types.Usage | None) -> Usage:
    """Claude's input_tokens leaves out everything that touched the cache. Ours includes it."""
    if usage is None:
        raise ProviderError(NAME, "unknown")
    read = usage.cache_read_input_tokens or 0
    written = usage.cache_creation_input_tokens or 0
    return Usage(
        input_tokens=usage.input_tokens + read + written,
        cached_input_tokens=read,
        cache_write_input_tokens=written,
        output_tokens=usage.output_tokens,
    )


def add_final_counts(start: anthropic.types.Usage, end: MessageDeltaUsage) -> anthropic.types.Usage:
    """A stream reports the input at the start and the total output at the end.

    The end may repeat the input counts, and is then the one to trust.
    """
    return start.model_copy(update=end.model_dump(exclude_none=True))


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


class AnthropicProvider:
    name = NAME

    def __init__(self, api_key: SecretStr, http: httpx2.AsyncClient) -> None:
        self.client = anthropic.AsyncAnthropic(
            api_key=api_key.get_secret_value(),
            base_url=BASE_URL,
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
            with reading_answer(NAME):
                blocks = message.content or []
                return CompletionResponse(
                    # Other blocks hold the model's reasoning, which is not part of the answer.
                    text="".join(block.text for block in blocks if block.type == "text"),
                    model=message.model,
                    finish_reason=FINISH_REASONS.get(message.stop_reason, "other"),
                    usage=to_usage(message.usage),
                )

    async def stream(self, request: CompletionRequest) -> AsyncGenerator[StreamEvent]:
        """Reads the plain events. The SDK's helper crashes when a stream ends before it starts."""
        messages = to_messages(request)
        model = request.model
        usage: anthropic.types.Usage | None = None
        stop_reason: str | None = None
        with only_provider_errors(NAME, from_sdk):
            async with await self.client.messages.create(
                model=request.model,
                messages=messages,
                system=request.system or anthropic.omit,
                max_tokens=request.max_tokens,
                stream=True,
            ) as stream:
                async for event in stream:
                    text = ""
                    with reading_answer(NAME):
                        if event.type == "message_start":
                            model, usage = event.message.model, event.message.usage
                        elif event.type == "content_block_delta":
                            if event.delta.type == "text_delta":
                                text += event.delta.text  # fails for None, unlike "="
                        elif event.type == "message_delta" and usage is not None:
                            stop_reason = event.delta.stop_reason
                            usage = add_final_counts(usage, event.usage)
                    if text:
                        yield TextDelta(text=text)
            if stop_reason is None:  # the connection ended too early
                raise ProviderError(NAME, "unavailable")
            with reading_answer(NAME):
                end = StreamEnd(
                    model=model,
                    finish_reason=FINISH_REASONS.get(stop_reason, "other"),
                    usage=to_usage(usage),
                )
            yield end
