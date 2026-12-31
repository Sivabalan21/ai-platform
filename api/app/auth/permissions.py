"""Lets a route require a permission."""

from dataclasses import dataclass
from functools import cache
from pathlib import Path

import yaml
from fastapi import HTTPException, params, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app.auth.context import AuthDep
from app.tenancy.dependencies import TenantSession
from app.tenancy.models import Membership, RolePermission


class PermissionFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    permissions: dict[str, str]  # name -> description
    roles: dict[str, list[str]]  # built-in role -> permission names


@cache
def load_permission_file() -> PermissionFile:
    content = Path(__file__).with_name("permissions.yaml").read_text(encoding="utf-8")
    return PermissionFile.model_validate(yaml.safe_load(content))


@dataclass(frozen=True)
class PermissionCheck:
    """A class instead of a function, so tests can ask each route which permission it needs."""

    permission: str

    async def __call__(self, auth: AuthDep, session: TenantSession) -> None:
        """Look the role up on every request, so that a change applies to the next one."""
        granted = await session.scalar(
            select(RolePermission.permission)
            .join(Membership, Membership.role_id == RolePermission.role_id)
            .where(
                Membership.user_id == auth.user_id,
                Membership.org_id == auth.org_id,
                RolePermission.permission == self.permission,
            )
        )
        if granted is None:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, f"This needs the {self.permission} permission"
            )


def require_permission(permission: str) -> params.Depends:
    """Use as @router.get(..., dependencies=[require_permission("members:read")]).

    Ask for a permission, never for a role, so that custom roles work without changing routes.
    """
    if permission not in load_permission_file().permissions:
        raise ValueError(f"unknown permission: {permission}")  # a typo stops the app at startup
    return params.Depends(PermissionCheck(permission))
