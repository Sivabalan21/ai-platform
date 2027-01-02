"""A guard that lets everything through, for tests about something else."""

from app.gateway.calls import Caller
from app.gateway.guard import Reservation, estimate_usage, total_tokens
from app.gateway.registry import Model
from app.gateway.types import CompletionRequest, Usage
from app.limits.buckets import Take


class OpenGuard:
    def __init__(self) -> None:
        self.used: list[Usage] = []

    async def admit(self, caller: Caller, request: CompletionRequest, model: Model) -> Reservation:
        estimate = estimate_usage(request)
        return Reservation(estimate, Take("unused", 1_000_000, total_tokens(estimate)))

    async def settle(self, reservation: Reservation, used: Usage) -> None:
        self.used.append(used)
