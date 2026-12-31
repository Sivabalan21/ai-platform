"""Routes about the people in the caller's organization."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import Row, select

from app.auth.context import AuthDep
from app.auth.fields import Name, RequestBody
from app.auth.members import (
    LastAdminError,
    MemberNotFoundError,
    change_member_role,
    remove_member,
)
from app.auth.permissions import require_permission
from app.auth.roles import RoleTooPowerfulError, UnknownRoleError
from app.tenancy.dependencies import TenantSession
from app.tenancy.models import Membership, Role, User

router = APIRouter(prefix="/members", tags=["members"])

MEMBERS = (
    select(User.id, User.name, User.email, Role.name.label("role"), Membership.created_at)
    .select_from(Membership)
    .join(User, User.id == Membership.user_id)
    .join(Role, Role.id == Membership.role_id)
)


class MemberResponse(BaseModel):
    user_id: UUID
    name: str
    email: str
    role: str
    joined_at: datetime


class ChangeMemberRequest(RequestBody):
    role: Name


def member_response(row: Row[UUID, str, str, str, datetime]) -> MemberResponse:
    return MemberResponse(
        user_id=row.id, name=row.name, email=row.email, role=row.role, joined_at=row.created_at
    )


@contextmanager
def member_errors() -> Iterator[None]:
    """Turn the errors of the member functions into responses."""
    try:
        yield
    except MemberNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found") from None
    except UnknownRoleError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "There is no role with this name"
        ) from None
    except RoleTooPowerfulError:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "This member or role can do more than you"
        ) from None
    except LastAdminError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This is the last admin. Make somebody else an admin first"
        ) from None


@router.get("", dependencies=[require_permission("members:read")])
async def list_members(
    session: TenantSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> list[MemberResponse]:
    """List members by name. Row-level security keeps other organizations out."""
    rows = await session.execute(MEMBERS.order_by(User.name, User.id).limit(limit).offset(offset))
    return [member_response(row) for row in rows]


@router.patch("/{user_id}", dependencies=[require_permission("members:manage")])
async def patch_member(
    user_id: UUID, body: ChangeMemberRequest, auth: AuthDep, session: TenantSession
) -> MemberResponse:
    """Give a member another role. It applies to their next request."""
    with member_errors():
        await change_member_role(session, auth, user_id, body.role)
    return member_response((await session.execute(MEMBERS.where(User.id == user_id))).one())


@router.delete(
    "/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_permission("members:manage")],
)
async def delete_member(user_id: UUID, auth: AuthDep, session: TenantSession) -> None:
    """Remove a person from this organization. Their account keeps existing."""
    with member_errors():
        await remove_member(session, auth, user_id)
