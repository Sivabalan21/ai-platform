"""An organization's own roles, and the rule that nobody hands out more power than they have."""

from collections.abc import Collection
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AuthContext
from app.auth.models import Invite
from app.auth.permissions import load_permission_file
from app.tenancy.models import Membership, Role, RolePermission


class RoleNotFoundError(Exception):
    """No such role, or it belongs to another organization. Callers must not say which."""


class BuiltInRoleError(Exception):
    """Built-in roles are shared by every organization and cannot be changed."""


class RoleTooPowerfulError(Exception):
    """The role can do something that the caller cannot."""


class UnknownRoleError(Exception):
    """The organization has no role with this name."""


class RoleNameTakenError(Exception):
    """Another role of this organization, or a built-in one, has this name."""


class RoleInUseError(Exception):
    """A member or an open invite still has this role."""


@dataclass(frozen=True)
class RoleDetails:
    id: UUID
    name: str
    built_in: bool
    permissions: list[str]


async def permissions_of_role(session: AsyncSession, role_id: UUID) -> set[str]:
    rows = await session.scalars(
        select(RolePermission.permission).where(RolePermission.role_id == role_id)
    )
    return set(rows)


async def permissions_of_member(session: AsyncSession, user_id: UUID) -> set[str]:
    """What a member of the current organization may do right now."""
    rows = await session.scalars(
        select(RolePermission.permission)
        .join(Membership, Membership.role_id == RolePermission.role_id)
        .where(Membership.user_id == user_id)
    )
    return set(rows)


async def refuse_stronger(
    session: AsyncSession, user_id: UUID, permissions: Collection[str]
) -> None:
    """Raise RoleTooPowerfulError unless the member has all of these permissions."""
    if not set(permissions) <= await permissions_of_member(session, user_id):
        raise RoleTooPowerfulError


async def find_role_to_give(session: AsyncSession, giver_id: UUID, role_name: str) -> UUID:
    """Return the role's id. Nobody may give a role that can do more than their own."""
    role_ids = (await session.scalars(select(Role.id).where(Role.name == role_name))).all()
    if len(role_ids) != 1:
        raise UnknownRoleError
    [role_id] = role_ids

    await refuse_stronger(session, giver_id, await permissions_of_role(session, role_id))
    return role_id


async def list_roles(session: AsyncSession) -> list[RoleDetails]:
    """Built-in roles first, then the organization's own, each by name."""
    granted = func.array_remove(
        func.array_agg(RolePermission.permission.distinct()), None
    )  # a role without permissions gives [NULL]
    rows = await session.execute(
        select(Role.id, Role.name, Role.org_id, granted.label("permissions"))
        .outerjoin(RolePermission, RolePermission.role_id == Role.id)
        .group_by(Role.id)
        .order_by(Role.org_id.is_not(None), Role.name)
    )
    return [
        RoleDetails(row.id, row.name, row.org_id is None, sorted(row.permissions)) for row in rows
    ]


def refuse_built_in_name(name: str) -> None:
    if name.lower() in load_permission_file().roles:
        raise RoleNameTakenError


async def add_permissions(
    session: AsyncSession, role_id: UUID, permissions: Collection[str]
) -> None:
    if permissions:
        await session.execute(
            insert(RolePermission),
            [{"role_id": role_id, "permission": name} for name in sorted(permissions)],
        )


async def create_role(
    session: AsyncSession, auth: AuthContext, *, name: str, permissions: Collection[str]
) -> RoleDetails:
    refuse_built_in_name(name)
    await refuse_stronger(session, auth.user_id, permissions)
    try:
        role_id = await session.scalar(
            insert(Role).values(org_id=auth.org_id, name=name).returning(Role.id)
        )
    except IntegrityError:
        raise RoleNameTakenError from None
    assert role_id is not None  # noqa: S101  (the statement always returns its row)
    await add_permissions(session, role_id, permissions)
    return RoleDetails(role_id, name, built_in=False, permissions=sorted(permissions))


async def lock_editable_role(session: AsyncSession, auth: AuthContext, role_id: UUID) -> Role:
    """Return one of the organization's own roles that is not stronger than the caller's.

    The lock makes two people who edit the same role take turns.
    """
    role = await session.scalar(select(Role).where(Role.id == role_id))
    if role is None:
        raise RoleNotFoundError
    if role.org_id is None:
        raise BuiltInRoleError
    # Read it again with the lock, because somebody may have changed it while we waited.
    locked = await session.scalar(
        select(Role)
        .where(Role.id == role_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:  # deleted a moment ago
        raise RoleNotFoundError
    await refuse_stronger(session, auth.user_id, await permissions_of_role(session, role_id))
    return locked


async def change_role(
    session: AsyncSession,
    auth: AuthContext,
    role_id: UUID,
    *,
    name: str | None,
    permissions: Collection[str] | None,
) -> RoleDetails:
    """Change the name, the permissions, or both. It applies to every member with this role."""
    role = await lock_editable_role(session, auth, role_id)
    new_name = role.name
    if name is not None:
        refuse_built_in_name(name)
        try:
            await session.execute(update(Role).where(Role.id == role_id).values(name=name))
        except IntegrityError:
            raise RoleNameTakenError from None
        new_name = name
    if permissions is not None:
        await refuse_stronger(session, auth.user_id, permissions)
        await session.execute(delete(RolePermission).where(RolePermission.role_id == role_id))
        await add_permissions(session, role_id, permissions)
    current = await permissions_of_role(session, role_id)
    return RoleDetails(role_id, new_name, built_in=False, permissions=sorted(current))


async def delete_role(session: AsyncSession, auth: AuthContext, role_id: UUID) -> None:
    await lock_editable_role(session, auth, role_id)
    member = select(Membership.user_id).where(Membership.role_id == role_id).limit(1)
    invite = select(Invite.id).where(Invite.role_id == role_id, Invite.accepted_at.is_(None))
    if await session.scalar(member) or await session.scalar(invite.limit(1)):
        raise RoleInUseError
    try:
        await session.execute(delete(Role).where(Role.id == role_id))
    except IntegrityError:  # given to somebody since the check above
        raise RoleInUseError from None
