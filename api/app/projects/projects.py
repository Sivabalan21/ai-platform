"""Creating and changing projects, and deciding who is in them.

The queries have no org_id filter, because row-level security already hides other organizations.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import AuthContext
from app.core.database import FOREIGN_KEY_VIOLATION, error_code, violated_constraint
from app.projects.models import Project, ProjectMember


class ProjectNotFoundError(Exception):
    """No such project, or it belongs to another organization. Callers must not say which."""


class ProjectNameTakenError(Exception):
    """Another project of this organization has this name."""


class ProjectNotEmptyError(Exception):
    """The project still has documents."""


class NotInProjectError(Exception):
    """Only people in the project may change who is in it or add documents."""


class PersonNotFoundError(Exception):
    """The person is not in this organization, or not in this project."""


class LastProjectMemberError(Exception):
    """Nobody would be left who could add people to the project."""


@contextmanager
def name_must_be_free() -> Iterator[None]:
    """Leave this to the database. Looking first would miss a project created a moment ago."""
    try:
        yield
    except IntegrityError as error:
        if violated_constraint(error) == "ix_projects_org_id":
            raise ProjectNameTakenError from None
        raise


async def create_project(session: AsyncSession, auth: AuthContext, name: str) -> Project:
    """Create a project with the caller as its first member."""
    with name_must_be_free():
        project: Project | None = await session.scalar(
            insert(Project)
            .values(org_id=auth.org_id, name=name, created_by=auth.user_id)
            .returning(Project)
        )
    assert project is not None  # noqa: S101  (the statement always returns its row)
    await insert_member(session, auth.org_id, project.id, auth.user_id)
    return project


async def find_project(session: AsyncSession, project_id: UUID) -> Project:
    project = await session.scalar(select(Project).where(Project.id == project_id))
    if project is None:
        raise ProjectNotFoundError
    return project


async def rename_project(session: AsyncSession, project_id: UUID, name: str) -> Project:
    with name_must_be_free():
        project: Project | None = await session.scalar(
            update(Project).where(Project.id == project_id).values(name=name).returning(Project)
        )
    if project is None:
        raise ProjectNotFoundError
    return project


async def delete_project(session: AsyncSession, project_id: UUID) -> None:
    try:
        deleted = await session.scalar(
            delete(Project).where(Project.id == project_id).returning(Project.id)
        )
    except IntegrityError as error:
        if error_code(error) == FOREIGN_KEY_VIOLATION:
            raise ProjectNotEmptyError from None
        raise
    if deleted is None:
        raise ProjectNotFoundError


async def insert_member(
    session: AsyncSession, org_id: UUID, project_id: UUID, user_id: UUID
) -> None:
    """Adding somebody twice changes nothing."""
    try:
        await session.execute(
            insert(ProjectMember)
            .values(project_id=project_id, user_id=user_id, org_id=org_id)
            .on_conflict_do_nothing()
        )
    except IntegrityError as error:
        if error_code(error) == FOREIGN_KEY_VIOLATION:  # not a member of this organization
            raise PersonNotFoundError from None
        raise


async def refuse_outsider(session: AsyncSession, auth: AuthContext, project_id: UUID) -> None:
    """Raise NotInProjectError unless the caller is in the project. This also applies to admins."""
    own_membership = select(ProjectMember.user_id).where(
        ProjectMember.project_id == project_id, ProjectMember.user_id == auth.user_id
    )
    if await session.scalar(own_membership) is None:
        raise NotInProjectError


async def lock_own_project(session: AsyncSession, auth: AuthContext, project_id: UUID) -> None:
    """Make sure that the project exists and the caller is in it.

    Members can read the project's documents. If others could add people, they could add
    themselves. The lock makes membership changes take turns.
    """
    project = select(Project.id).where(Project.id == project_id).with_for_update()
    if await session.scalar(project) is None:
        raise ProjectNotFoundError
    await refuse_outsider(session, auth, project_id)


async def add_project_member(
    session: AsyncSession, auth: AuthContext, project_id: UUID, user_id: UUID
) -> None:
    await lock_own_project(session, auth, project_id)
    await insert_member(session, auth.org_id, project_id, user_id)


async def remove_project_member(
    session: AsyncSession, auth: AuthContext, project_id: UUID, user_id: UUID
) -> None:
    """Take somebody out of the project, or leave it. The last person has to stay."""
    await lock_own_project(session, auth, project_id)
    members = select(func.count()).where(ProjectMember.project_id == project_id)
    if user_id == auth.user_id and await session.scalar(members) == 1:
        raise LastProjectMemberError
    removed = await session.scalar(
        delete(ProjectMember)
        .where(ProjectMember.project_id == project_id, ProjectMember.user_id == user_id)
        .returning(ProjectMember.user_id)
    )
    if removed is None:
        raise PersonNotFoundError
