"""Routes about the people in the caller's organization."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import select

from app.auth.permissions import require_permission
from app.tenancy.dependencies import TenantSession
from app.tenancy.models import Membership, Role, User

router = APIRouter(prefix="/members", tags=["members"])


class MemberResponse(BaseModel):
    user_id: UUID
    name: str
    email: str
    role: str
    joined_at: datetime


@router.get("", dependencies=[require_permission("members:read")])
async def list_members(
    session: TenantSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> list[MemberResponse]:
    """List members by name. Row-level security keeps other organizations out."""
    rows = await session.execute(
        select(User.id, User.name, User.email, Role.name.label("role"), Membership.created_at)
        .select_from(Membership)
        .join(User, User.id == Membership.user_id)
        .join(Role, Role.id == Membership.role_id)
        .order_by(User.name, User.id)
        .limit(limit)
        .offset(offset)
    )
    return [
        MemberResponse(
            user_id=row.id,
            name=row.name,
            email=row.email,
            role=row.role,
            joined_at=row.created_at,
        )
        for row in rows
    ]
