"""Adapter for models that run on our own machine with Ollama. It is plain HTTP, without an SDK."""

from collections.abc import AsyncGenerator

import httpx2
from pydantic import BaseModel, ConfigDict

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

NAME = "ollama"
FINISH_REASONS: dict[str | None, FinishReason] = {"stop": "stop", "length": "length"}


class Reply(BaseModel):
    """The whole answer, or one line of a stream. Unknown fields are ignored."""

    model_config = ConfigDict(hide_input_in_errors=True)

    class Text(BaseModel):
        content: str = ""

    model: str = ""
    message: Text = Text()
    done: bool = False
    done_reason: str | None = None
    # Missing counts become 0. Local models cost nothing, so that is better than losing the answer.
    prompt_eval_count: int = 0
    eval_count: int = 0
    error: str | None = None


def read_reply(data: str | bytes) -> Reply:
    reply = Reply.model_validate_json(data)
    if reply.error is not None:  # in the middle of a stream, where the status is already 200
        raise ProviderError(NAME, "unavailable")
    return reply


def check_status(response: httpx2.Response) -> None:
    if response.status_code >= 400:
        raise ProviderError(
            NAME,
            error_kind(response.status_code),
            response.status_code,
            retry_after(response.headers),
        )


def to_body(request: CompletionRequest, *, stream: bool) -> dict[str, object]:
    messages = [{"role": item.role, "content": item.content} for item in request.messages]
    if request.system:
        messages.insert(0, {"role": "system", "content": request.system})
    options: dict[str, object] = {"num_predict": request.max_tokens}
    if request.temperature is not None:
        options["temperature"] = request.temperature
    return {"model": request.model, "messages": messages, "stream": stream, "options": options}


def to_end(reply: Reply) -> StreamEnd:
    if not reply.done:  # the connection ended too early
        raise ProviderError(NAME, "unavailable")
    return StreamEnd(
        model=reply.model,
        finish_reason=FINISH_REASONS.get(reply.done_reason, "other"),
        usage=Usage(input_tokens=reply.prompt_eval_count, output_tokens=reply.eval_count),
    )


class OllamaProvider:
    name = NAME

    def __init__(self, base_url: str, http: httpx2.AsyncClient) -> None:
        self.url = f"{base_url.rstrip('/')}/api/chat"
        self.http = http

    async def complete(self, request: CompletionRequest) -> CompletionResponse:
        with only_provider_errors(NAME):
            response = await self.http.post(self.url, json=to_body(request, stream=False))
            check_status(response)
            reply = read_reply(response.content)
            end = to_end(reply)
            return CompletionResponse(
                text=reply.message.content,
                model=end.model,
                finish_reason=end.finish_reason,
                usage=end.usage,
            )

    async def stream(self, request: CompletionRequest) -> AsyncGenerator[StreamEvent]:
        """Ollama sends one JSON object per line."""
        last = Reply()
        body = to_body(request, stream=True)
        with only_provider_errors(NAME):
            async with self.http.stream("POST", self.url, json=body) as response:
                check_status(response)
                async for line in response.aiter_lines():
                    if not line:
                        continue
                    last = read_reply(line)
                    if last.message.content:
                        yield TextDelta(text=last.message.content)
            yield to_end(last)
