"""Adapter for OpenAI, and for other services that offer the same Chat Completions API."""

from collections.abc import AsyncGenerator

import httpx2
import openai
from openai.types import CompletionUsage
from openai.types.chat import ChatCompletionMessageParam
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

NAME = "openai"
FINISH_REASONS: dict[str | None, FinishReason] = {
    "stop": "stop",
    "length": "length",
    "content_filter": "refusal",
}


def from_sdk(error: Exception) -> ProviderError | None:
    if isinstance(error, openai.APIStatusError):
        return ProviderError(
            NAME,
            error_kind(error.status_code, error.code, error.type),
            error.status_code,
            retry_after(error.response.headers),
        )
    if isinstance(error, openai.APITimeoutError):
        return ProviderError(NAME, "timeout", never_sent=never_sent(error.__cause__))
    if isinstance(error, openai.APIConnectionError):
        return ProviderError(NAME, "unavailable", never_sent=never_sent(error.__cause__))
    if isinstance(error, openai.APIError):  # in the middle of a stream
        return ProviderError(NAME, error_kind(None, error.code, error.type))
    return ProviderError(NAME, "unknown") if isinstance(error, openai.OpenAIError) else None


def to_usage(usage: CompletionUsage | None) -> Usage:
    """OpenAI's prompt_tokens already includes the cached part, like ours."""
    if usage is None:
        raise ProviderError(NAME, "unknown")  # without it we cannot record the cost
    details = usage.prompt_tokens_details
    cached = (details.cached_tokens if details else None) or 0
    written = (details.cache_write_tokens if details else None) or 0
    return Usage(
        input_tokens=usage.prompt_tokens,
        cached_input_tokens=cached,
        # Documented as "unadjusted", so it may overlap with the cached part.
        cache_write_input_tokens=min(written, max(usage.prompt_tokens - cached, 0)),
        output_tokens=usage.completion_tokens,
    )


def to_messages(request: CompletionRequest) -> list[ChatCompletionMessageParam]:
    """OpenAI has no separate field for the system prompt. It is the first message."""
    messages: list[ChatCompletionMessageParam] = []
    if request.system:
        messages.append({"role": "system", "content": request.system})
    for message in request.messages:
        if message.role == "user":
            messages.append({"role": "user", "content": message.content})
        else:
            messages.append({"role": "assistant", "content": message.content})
    return messages


class OpenAIProvider:
    name = NAME

    def __init__(self, api_key: SecretStr, base_url: str, http: httpx2.AsyncClient) -> None:
        self.client = openai.AsyncOpenAI(
            api_key=api_key.get_secret_value(),
            base_url=base_url,
            http_client=http,
            timeout=http.timeout,
            max_retries=0,  # the gateway retries, and counts every attempt
        )

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        with only_provider_errors(NAME, from_sdk):
            completion = await self.client.chat.completions.create(
                model=request.model,
                messages=to_messages(request),
                max_completion_tokens=request.max_tokens,
                temperature=openai.omit if request.temperature is None else request.temperature,
            )
            with reading_answer(NAME):
                if not completion.choices:
                    raise ProviderError(NAME, "unknown")
                choice = next(iter(completion.choices))
                return CompletionResponse(
                    text=choice.message.content or "",
                    model=completion.model,
                    finish_reason="refusal"
                    if choice.message.refusal
                    else FINISH_REASONS.get(choice.finish_reason, "other"),
                    usage=to_usage(completion.usage),
                )

    async def stream(self, request: CompletionRequest) -> AsyncGenerator[StreamEvent]:
        finish_reason: FinishReason | None = None
        refused = False
        usage: CompletionUsage | None = None
        model = request.model
        with only_provider_errors(NAME, from_sdk):
            async with await self.client.chat.completions.create(
                model=request.model,
                messages=to_messages(request),
                max_completion_tokens=request.max_tokens,
                temperature=openai.omit if request.temperature is None else request.temperature,
                stream=True,
                stream_options={"include_usage": True},  # off by default
            ) as stream:
                async for chunk in stream:
                    text = ""
                    with reading_answer(NAME):
                        model = chunk.model or model
                        usage = chunk.usage or usage
                        for choice in chunk.choices or []:  # empty in the chunk with the usage
                            refused = refused or bool(choice.delta.refusal)
                            text += choice.delta.content or ""
                            if choice.finish_reason:
                                finish_reason = FINISH_REASONS.get(choice.finish_reason, "other")
                    if text:
                        yield TextDelta(text=text)
            if finish_reason is None:  # the connection ended too early
                raise ProviderError(NAME, "unavailable")
            with reading_answer(NAME):
                end = StreamEnd(
                    model=model,
                    finish_reason="refusal" if refused else finish_reason,
                    usage=to_usage(usage),
                )
            yield end
