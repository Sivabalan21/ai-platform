"""Routes for asking to join an organization."""

from datetime import datetime

from fastapi import APIRouter, status
from pydantic import BaseModel

from app.auth.context import AuthDep
from app.auth.join_links import get_join_link, remove_join_link, reset_join_link
from app.auth.permissions import require_permission
from app.tenancy.dependencies import TenantSession

router = APIRouter()


class JoinLinkResponse(BaseModel):
    """Without a token, the link is switched off."""

    token: str | None = None
    created_at: datetime | None = None


@router.get("/join-link", dependencies=[require_permission("members:manage")], tags=["members"])
async def read_join_link(session: TenantSession) -> JoinLinkResponse:
    link = await get_join_link(session)
    if link is None:
        return JoinLinkResponse()
    return JoinLinkResponse(token=link.token, created_at=link.created_at)


@router.post("/join-link", dependencies=[require_permission("members:manage")], tags=["members"])
async def create_join_link(auth: AuthDep, session: TenantSession) -> JoinLinkResponse:
    """Switch the link on. If it is on already, replace it, and the old one stops working."""
    link = await reset_join_link(session, auth.org_id)
    return JoinLinkResponse(token=link.token, created_at=link.created_at)


@router.delete(
    "/join-link",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_permission("members:manage")],
    tags=["members"],
)
async def delete_join_link(session: TenantSession) -> None:
    """Switch the link off. Doing it twice is not an error."""
    await remove_join_link(session)
