"""Sends a streamed answer to the browser as Server-Sent Events."""

import json
import logging
from collections.abc import AsyncGenerator
from contextlib import aclosing

from starlette.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from app.gateway.types import ProviderError, StreamEvent, TextDelta

logger = logging.getLogger(__name__)


def server_sent_event(name: str, data: dict[str, object]) -> str:
    """JSON writes a line break as \\n, so the text cannot end the event early."""
    return f"event: {name}\ndata: {json.dumps(data)}\n\n"


async def to_server_sent_events(
    first: StreamEvent, rest: AsyncGenerator[StreamEvent]
) -> AsyncGenerator[str]:
    """Any number of "text" events, then one "end" or one "error"."""
    event: StreamEvent | None = first
    try:
        while event is not None:
            if isinstance(event, TextDelta):
                yield server_sent_event("text", {"text": event.text})
            else:
                yield server_sent_event("end", event.model_dump(mode="json"))
            event = await anext(rest, None)
    except ProviderError as error:
        # Too late for an error status: the response began with 200.
        yield server_sent_event("error", {"kind": error.kind})
    except Exception:
        logger.exception("LLM stream failed")
        yield server_sent_event("error", {"kind": "unknown"})


class LlmStreamResponse(StreamingResponse):
    """Closes the model's stream when the browser disconnects, so that we stop paying for it.

    This starts with the first text. Somebody who leaves earlier is noticed only then.
    """

    media_type = "text/event-stream"

    def __init__(self, first: StreamEvent, rest: AsyncGenerator[StreamEvent]) -> None:
        super().__init__(
            to_server_sent_events(first, rest),
            # Nobody in between may store the answer, or hold it back until it is complete.
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )
        self.events = rest

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async with aclosing(self.events):
            await super().__call__(scope, receive, send)
