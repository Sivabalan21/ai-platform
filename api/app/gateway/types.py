"""Our own words for an LLM call, the same for every provider.

Fields that hold customer text have repr=False, so logging one of these objects cannot leak it.
"""

from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

# "length" means the answer was cut off at max_tokens. "refusal" means the model declined.
FinishReason = Literal["stop", "length", "refusal", "other"]

ErrorKind = Literal[
    "rate_limited",
    "timeout",
    "unavailable",
    "invalid_request",
    "authentication",
    "out_of_credit",
    "unknown",
]
# Trying again can help with these. The others would fail the same way, or we cannot tell.
RETRYABLE: frozenset[ErrorKind] = frozenset({"rate_limited", "timeout", "unavailable"})
# The provider refused to start, so it does not charge for the call.
REFUSED: frozenset[ErrorKind] = frozenset(
    {"rate_limited", "invalid_request", "authentication", "out_of_credit"}
)
# The provider itself says that it failed or has no room. Others, such as 502 and 524, can come from
# a proxy in between, after the model did the work.
FAILED_STATUS = frozenset({500, 503, 529})


def replace_broken_characters(text: str) -> str:
    """A model can send half of a character, such as half of an emoji. Nobody could store or send
    a text that contains one. Two halves that belong together are joined."""
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


class GatewayModel(BaseModel):
    """Read-only, strict about unknown fields, and never quotes the input in an error."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class Message(GatewayModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, repr=False)


class CompletionRequest(GatewayModel):
    """The model remembers nothing, so messages holds the whole conversation every time."""

    model: str
    messages: tuple[Message, ...] = Field(min_length=1)
    # Instructions from us, kept apart from what the user wrote.
    system: str | None = Field(default=None, repr=False)
    max_tokens: int = Field(gt=0)
    # None leaves it out of the call, because several models reject it.
    temperature: float | None = Field(default=None, ge=0)


class Usage(GatewayModel):
    """Tokens as counted by the provider. This is what we pay for."""

    # All input, including both cache parts. Providers disagree on this, so adapters convert it.
    input_tokens: int = Field(ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)  # read from a cache, usually cheaper
    cache_write_input_tokens: int = Field(default=0, ge=0)  # stored in one, sometimes dearer
    output_tokens: int = Field(ge=0)

    @model_validator(mode="after")
    def cache_parts_fit_in_input(self) -> Self:
        if self.cached_input_tokens + self.cache_write_input_tokens > self.input_tokens:
            raise ValueError("the cache parts cannot be more than input_tokens")
        return self


class CompletionResponse(GatewayModel):
    text: Annotated[str, AfterValidator(replace_broken_characters)] = Field(repr=False)
    model: str  # as reported by the provider, which can be more exact than the requested name
    finish_reason: FinishReason
    usage: Usage


class TextDelta(GatewayModel):
    """The next piece of a streamed answer. The other half of a character can be in the next one."""

    text: str = Field(repr=False)


class StreamEnd(GatewayModel):
    """Always the last event. Providers report the final usage only at the end."""

    model: str
    finish_reason: FinishReason
    usage: Usage


StreamEvent = TextDelta | StreamEnd


class ProviderError(Exception):
    """A failed call, without the provider's own message, because that can quote the prompt."""

    def __init__(
        self,
        provider: str,
        kind: ErrorKind,
        status: int | None = None,
        retry_after: float | None = None,
        *,
        never_sent: bool = False,
    ) -> None:
        super().__init__(f"{provider}: {kind} (status {status})")
        self.provider = provider
        self.kind = kind
        self.status = status
        self.retry_after = retry_after  # seconds the provider asked us to wait
        self.never_sent = never_sent  # we could not even connect

    @property
    def retryable(self) -> bool:
        return self.kind in RETRYABLE

    @property
    def may_be_charged(self) -> bool:
        """After a timeout or a lost connection, the provider may have written a whole answer."""
        free = self.never_sent or self.kind in REFUSED or self.status in FAILED_STATUS
        return not free
