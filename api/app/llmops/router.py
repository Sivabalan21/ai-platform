"""Lets an admin choose whether traces contain prompts and answers."""

from fastapi import APIRouter
from pydantic import BaseModel

from app.auth.context import AuthDep
from app.auth.fields import RequestBody
from app.auth.permissions import require_permission
from app.core.dependencies import SettingsDep
from app.llmops.trace_mode import change_trace_mode, chosen_trace_mode
from app.llmops.trace_payload import TraceContentMode
from app.tenancy.dependencies import TenantSession

router = APIRouter(
    prefix="/settings/tracing",
    tags=["settings"],
    dependencies=[require_permission("settings:manage")],
)


class TraceModeRequest(RequestBody):
    trace_content_mode: TraceContentMode | None  # null goes back to the default


class TraceModeResponse(BaseModel):
    trace_content_mode: TraceContentMode  # the one that applies
    is_default: bool


@router.get("")
async def read_trace_mode(
    auth: AuthDep, session: TenantSession, settings: SettingsDep
) -> TraceModeResponse:
    chosen = await chosen_trace_mode(session, auth)
    return TraceModeResponse(
        trace_content_mode=chosen or settings.trace_content_mode, is_default=chosen is None
    )


@router.put("")
async def set_trace_mode(
    body: TraceModeRequest, auth: AuthDep, session: TenantSession, settings: SettingsDep
) -> TraceModeResponse:
    """With "full", traces keep prompts and answers, which can contain customer documents."""
    await change_trace_mode(session, auth, body.trace_content_mode)
    return await read_trace_mode(auth, session, settings)
