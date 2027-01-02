"""Turns every way a call can fail into a ProviderError. The original text can quote the prompt."""

import logging
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager

import httpx2

from app.gateway.types import ErrorKind, ProviderError

logger = logging.getLogger(__name__)

# Some arrive as 429, like "slow down", but waiting does not help.
OUT_OF_CREDIT = {"insufficient_quota", "billing_error", "enforced_spend_limit_reached"}
# An error in the middle of a stream has no useful status, because the response began with 200.
KIND_BY_CODE: dict[str, ErrorKind] = {
    "rate_limit_error": "rate_limited",
    "rate_limit_exceeded": "rate_limited",
    "timeout_error": "timeout",
    "overloaded_error": "unavailable",
    "api_error": "unavailable",
    "server_error": "unavailable",
    "invalid_request_error": "invalid_request",
    "authentication_error": "authentication",
    "permission_error": "authentication",
}
KIND_BY_STATUS: dict[int, ErrorKind] = {
    401: "authentication",
    402: "out_of_credit",
    403: "authentication",
    408: "timeout",
    429: "rate_limited",
    504: "timeout",
    524: "timeout",  # from Cloudflare, which many services use
}


def error_kind(status: int | None, *codes: str | None) -> ErrorKind:
    """Codes are the provider's own names for the error, the most exact one first."""
    if OUT_OF_CREDIT.intersection(codes):
        return "out_of_credit"
    if status is not None and status >= 400:
        return KIND_BY_STATUS.get(status, "unavailable" if status >= 500 else "invalid_request")
    return next((KIND_BY_CODE[code] for code in codes if code in KIND_BY_CODE), "unknown")


def retry_after(headers: Mapping[str, str]) -> float | None:
    """Seconds to wait. The header can also hold a date, which we ignore."""
    try:
        seconds = float(headers.get("retry-after", ""))
    except ValueError:
        return None
    return seconds if 0 <= seconds < float("inf") else None


def never_sent(error: BaseException | None) -> bool:
    """True when we never had a connection, so the provider knows nothing of the call."""
    return isinstance(error, httpx2.ConnectError | httpx2.ConnectTimeout | httpx2.PoolTimeout)


def from_network(provider: str, error: Exception) -> ProviderError | None:
    if isinstance(error, httpx2.TimeoutException):
        return ProviderError(provider, "timeout", never_sent=never_sent(error))
    if isinstance(error, httpx2.RequestError):
        return ProviderError(provider, "unavailable", never_sent=never_sent(error))
    if isinstance(error, ValueError):  # an answer that we cannot read
        return ProviderError(provider, "unknown")
    return None


@contextmanager
def reading_answer(provider: str) -> Iterator[None]:
    """Use it only around code that reads fields. The SDKs do not check that an answer is complete,
    so any field can be missing or have another type."""
    try:
        yield
    except (AttributeError, TypeError) as error:
        # It can also be our own mistake, so the log says where. These texts name only types.
        logger.warning("Could not read the answer of %s", provider, exc_info=error)
        raise ProviderError(provider, "unknown") from None


@contextmanager
def only_provider_errors(
    provider: str, from_sdk: Callable[[Exception], ProviderError | None] = lambda error: None
) -> Iterator[None]:
    """Mistakes in our own code pass through unchanged, so that they are not hidden."""
    try:
        yield
    except Exception as error:
        failure = from_sdk(error) or from_network(provider, error)
        if failure is None:
            raise
        raise failure from None
