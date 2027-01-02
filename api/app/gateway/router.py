"""Lets an admin try a prompt against any configured model."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from app.auth.context import AuthDep
from app.auth.fields import RequestBody
from app.auth.permissions import require_permission, require_permission_briefly
from app.gateway.budget import BudgetExceededError, NoBudgetError
from app.gateway.calls import Caller
from app.gateway.cost import cost_usd
from app.gateway.dependencies import GatewayDep
from app.gateway.registry import UnknownModelError, get_model, load_models
from app.gateway.service import ProviderOffError
from app.gateway.streaming import LlmStreamResponse
from app.gateway.types import (
    CompletionRequest,
    ErrorKind,
    FinishReason,
    Message,
    ProviderError,
    Usage,
)
from app.limits.buckets import LimitsUnavailableError, RateLimitedError, TooLargeForLimitError
from app.limits.dependencies import too_many_requests

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/gateway", tags=["gateway"])

STATUS_BY_KIND: dict[ErrorKind, int] = {
    "invalid_request": status.HTTP_422_UNPROCESSABLE_CONTENT,
    "rate_limited": status.HTTP_503_SERVICE_UNAVAILABLE,
    "unavailable": status.HTTP_503_SERVICE_UNAVAILABLE,
    "timeout": status.HTTP_504_GATEWAY_TIMEOUT,
}


class PromptRequest(RequestBody):
    model: Annotated[str, Field(max_length=100)]
    prompt: Annotated[str, Field(min_length=1, max_length=10_000)]
    system: Annotated[str | None, Field(max_length=10_000)] = None
    # Includes the model's own reasoning, so a very low limit can give an empty answer.
    max_tokens: Annotated[int, Field(ge=1, le=4_096)] = 1_024
    temperature: Annotated[float | None, Field(ge=0, le=2)] = None
    stream: bool = False


class PromptResponse(BaseModel):
    text: str
    model: str
    finish_reason: FinishReason
    usage: Usage
    cost_usd: Decimal


@contextmanager
def gateway_errors() -> Iterator[None]:
    try:
        yield
    except UnknownModelError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown model") from None
    except ProviderOffError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "The provider of this model is not configured"
        ) from None
    except NoBudgetError:
        raise HTTPException(
            status.HTTP_402_PAYMENT_REQUIRED,
            "Paid AI models are not switched on for your organization yet",
        ) from None
    except BudgetExceededError as error:
        # Not 429: clients retry that, and waiting a minute does not help here.
        raise HTTPException(
            status.HTTP_402_PAYMENT_REQUIRED,
            "Your organization has used up its AI budget for this month. "
            f"It starts again on {error.resets_at:%Y-%m-%d}",
        ) from None
    except RateLimitedError as error:
        raise too_many_requests(error) from None
    except TooLargeForLimitError:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            "The prompt and max_tokens are more than your organization may use in a minute",
        ) from None
    except LimitsUnavailableError:
        # Without limits nothing would stop the spending, so we do not go on.
        logger.exception("LLM call refused, because the limits are not available")
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "AI is not available, try again later"
        ) from None
    except ProviderError as error:
        raise HTTPException(
            # The rest, such as a wrong key, is our problem and not the caller's.
            STATUS_BY_KIND.get(error.kind, status.HTTP_502_BAD_GATEWAY),
            f"The call to {error.provider} failed: {error.kind}",
        ) from None


class ModelResponse(BaseModel):
    name: str
    provider: str


@router.get("/models", dependencies=[require_permission("gateway:test")])
async def get_models(gateway: GatewayDep) -> list[ModelResponse]:
    """The models that work right now, because their provider is set up."""
    return [
        ModelResponse(name=name, provider=model.provider)
        for name, model in load_models().items()
        if model.provider in gateway.providers
    ]


@router.post(
    "/test",
    response_model=PromptResponse,
    dependencies=[require_permission_briefly("gateway:test")],
    responses={200: {"content": {"text/event-stream": {}}}},
)
async def try_prompt(body: PromptRequest, auth: AuthDep, gateway: GatewayDep) -> object:
    """With stream, the answer arrives as Server-Sent Events: text, then end or error."""
    caller = Caller(auth.org_id, auth.user_id, "gateway_test")
    request = CompletionRequest(
        model=body.model,
        messages=(Message(role="user", content=body.prompt),),
        system=body.system,
        max_tokens=body.max_tokens,
        temperature=body.temperature,
    )
    with gateway_errors():
        if body.stream:
            events = gateway.stream(caller, request)
            # Wait for the first event, because an error status is only possible before we answer.
            return LlmStreamResponse(await anext(events), events)
        response = await gateway.complete(caller, request)
    return PromptResponse(
        text=response.text,
        model=response.model,
        finish_reason=response.finish_reason,
        usage=response.usage,
        cost_usd=cost_usd(get_model(body.model), response.usage),
    )
