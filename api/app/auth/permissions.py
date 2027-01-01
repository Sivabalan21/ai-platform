"""Lets a route require a permission."""

from dataclasses import dataclass
from functools import cache
from pathlib import Path

import yaml
from fastapi import HTTPException, params, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AuthContext, AuthDep
from app.core.dependencies import EngineDep
from app.tenancy.dependencies import TenantSession, open_tenant_session
from app.tenancy.models import Membership, RolePermission


class PermissionFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    permissions: dict[str, str]  # name -> description
    roles: dict[str, list[str]]  # built-in role -> permission names


@cache
def load_permission_file() -> PermissionFile:
    content = Path(__file__).with_name("permissions.yaml").read_text(encoding="utf-8")
    return PermissionFile.model_validate(yaml.safe_load(content))


async def refuse_without_permission(
    session: AsyncSession, auth: AuthContext, permission: str
) -> None:
    """Look the role up on every request, so that a change applies to the next one."""
    granted = await session.scalar(
        select(RolePermission.permission)
        .join(Membership, Membership.role_id == RolePermission.role_id)
        .where(
            Membership.user_id == auth.user_id,
            Membership.org_id == auth.org_id,
            RolePermission.permission == permission,
        )
    )
    if granted is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, f"This needs the {permission} permission")


@dataclass(frozen=True)
class PermissionCheck:
    """A class instead of a function, so tests can ask each route which permission it needs."""

    permission: str

    async def __call__(self, auth: AuthDep, session: TenantSession) -> None:
        await refuse_without_permission(session, auth, self.permission)


@dataclass(frozen=True)
class BriefPermissionCheck:
    """The same check in its own short transaction, which ends before the handler starts."""

    permission: str

    async def __call__(self, auth: AuthDep, engine: EngineDep) -> None:
        async with open_tenant_session(engine, auth) as session:
            await refuse_without_permission(session, auth, self.permission)


def must_be_known(permission: str) -> str:
    if permission not in load_permission_file().permissions:
        raise ValueError(f"unknown permission: {permission}")  # a typo stops the app at startup
    return permission


def require_permission(permission: str) -> params.Depends:
    """Use as @router.get(..., dependencies=[require_permission("members:read")]).

    Ask for a permission, never for a role, so that custom roles work without changing routes.
    """
    return params.Depends(PermissionCheck(must_be_known(permission)))


def require_permission_briefly(permission: str) -> params.Depends:
    """For slow routes such as uploads, which must not hold a database connection."""
    return params.Depends(BriefPermissionCheck(must_be_known(permission)))
