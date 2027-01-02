"""The one place that decides what a trace or log may say about an LLM call."""

from typing import Literal

from app.gateway.calls import CallContent, FinishedCall
from app.llmops.scrubbing import scrub

# "metadata" records only facts. "full" adds the prompt and the answer.
TraceContentMode = Literal["full", "metadata"]
type Payload = dict[str, str | int | list[dict[str, str]] | None]


def build_trace_payload(
    call: FinishedCall, content: CallContent | None, mode: TraceContentMode
) -> Payload:
    """Every fact is listed by name. A field that somebody adds to FinishedCall later stays out
    until it is added here too, on purpose."""
    usage = call.usage
    payload: Payload = {
        "org_id": str(call.caller.org_id),
        "user_id": None if call.caller.user_id is None else str(call.caller.user_id),
        "feature": call.caller.feature,
        "provider": call.provider,
        "model": call.model,
        "status": call.status,
        "error_kind": call.error_kind,
        "attempts": call.attempts,
        "input_tokens": None if usage is None else usage.input_tokens,
        "cached_input_tokens": None if usage is None else usage.cached_input_tokens,
        "cache_write_input_tokens": None if usage is None else usage.cache_write_input_tokens,
        "output_tokens": None if usage is None else usage.output_tokens,
        "cost_usd": None if call.cost_usd is None else format(call.cost_usd, "f"),
        "estimated_cost_usd": (
            None if call.estimated_cost_usd is None else format(call.estimated_cost_usd, "f")
        ),
        "latency_ms": call.latency_ms,
        "ttft_ms": call.ttft_ms,
        "trace_id": call.trace_id,
    }
    if mode == "full" and content is not None:
        system = [] if content.system is None else [{"role": "system", "content": content.system}]
        messages = [{"role": item.role, "content": item.content} for item in content.messages]
        payload["input"] = [
            {"role": item["role"], "content": scrub(item["content"])} for item in system + messages
        ]
        payload["output"] = None if content.answer is None else scrub(content.answer)
    # The facts hold no free text today. Scrub them anyway, in case that changes.
    return {
        key: scrub(value) if isinstance(value, str) else value for key, value in payload.items()
    }
