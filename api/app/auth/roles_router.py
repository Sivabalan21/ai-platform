"""Routes for an organization's roles."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, status
from pydantic import AfterValidator, BaseModel, Field, model_validator

from app.auth.context import AuthDep
from app.auth.fields import Name, RequestBody
from app.auth.permissions import load_permission_file, require_permission
from app.auth.roles import (
    BuiltInRoleError,
    RoleInUseError,
    RoleNameTakenError,
    RoleNotFoundError,
    RoleTooPowerfulError,
    change_role,
    create_role,
    delete_role,
    list_roles,
)
from app.tenancy.dependencies import TenantSession

router = APIRouter(tags=["roles"])


def must_be_known(permission: str) -> str:
    if permission not in load_permission_file().permissions:
        raise ValueError("unknown permission, see GET /permissions")
    return permission


Permissions = Annotated[
    set[Annotated[str, Field(max_length=100), AfterValidator(must_be_known)]],
    Field(max_length=100),
]


class PermissionResponse(BaseModel):
    name: str
    description: str


class RoleResponse(BaseModel):
    id: UUID
    name: str
    built_in: bool
    permissions: list[str]


class CreateRoleRequest(RequestBody):
    name: Name
    permissions: Permissions


class ChangeRoleRequest(RequestBody):
    """Send only what should change. The list replaces all permissions of the role."""

    name: Name | None = None
    permissions: Permissions | None = None

    @model_validator(mode="after")
    def needs_a_change(self) -> "ChangeRoleRequest":
        if self.name is None and self.permissions is None:
            raise ValueError("send a name, permissions, or both")
        return self


@contextmanager
def role_errors() -> Iterator[None]:
    """Turn the errors of the role functions into responses."""
    try:
        yield
    except RoleNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Role not found") from None
    except BuiltInRoleError:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Built-in roles cannot be changed. Create a copy instead"
        ) from None
    except RoleTooPowerfulError:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "This role can do more than your own"
        ) from None
    except RoleNameTakenError:
        raise HTTPException(status.HTTP_409_CONFLICT, "This role name is already used") from None
    except RoleInUseError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "A member or an open invite still has this role"
        ) from None


@router.get("/permissions", dependencies=[require_permission("members:read")])
async def get_permissions() -> list[PermissionResponse]:
    """Everything a role can be allowed to do."""
    return [
        PermissionResponse(name=name, description=description)
        for name, description in load_permission_file().permissions.items()
    ]


@router.get("/roles", dependencies=[require_permission("members:read")])
async def get_roles(session: TenantSession) -> list[RoleResponse]:
    """The built-in roles and the organization's own."""
    return [RoleResponse(**vars(role)) for role in await list_roles(session)]


@router.post(
    "/roles",
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_permission("roles:manage")],
)
async def post_role(body: CreateRoleRequest, auth: AuthDep, session: TenantSession) -> RoleResponse:
    """Create a role. To copy one, send its permissions with a new name."""
    with role_errors():
        role = await create_role(session, auth, name=body.name, permissions=body.permissions)
    return RoleResponse(**vars(role))


@router.patch("/roles/{role_id}", dependencies=[require_permission("roles:manage")])
async def patch_role(
    role_id: UUID, body: ChangeRoleRequest, auth: AuthDep, session: TenantSession
) -> RoleResponse:
    """Rename a role or replace its permissions. Members with it are affected immediately."""
    with role_errors():
        role = await change_role(
            session, auth, role_id, name=body.name, permissions=body.permissions
        )
    return RoleResponse(**vars(role))


@router.delete(
    "/roles/{role_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_permission("roles:manage")],
)
async def remove_role(role_id: UUID, auth: AuthDep, session: TenantSession) -> None:
    """Delete a role that nobody has."""
    with role_errors():
        await delete_role(session, auth, role_id)
