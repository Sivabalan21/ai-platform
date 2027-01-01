"""Routes for projects and their members."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from app.auth.context import AuthDep
from app.auth.fields import Name, RequestBody
from app.auth.permissions import require_permission
from app.projects.models import Project, ProjectMember
from app.projects.projects import (
    LastProjectMemberError,
    NotInProjectError,
    PersonNotFoundError,
    ProjectNameTakenError,
    ProjectNotEmptyError,
    ProjectNotFoundError,
    add_project_member,
    create_project,
    delete_project,
    find_project,
    remove_project_member,
    rename_project,
)
from app.tenancy.dependencies import TenantSession
from app.tenancy.models import User

router = APIRouter(prefix="/projects", tags=["projects"])

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=1_000_000)]


class ProjectRequest(RequestBody):
    name: Name


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    created_by: UUID | None  # empty when that account was deleted
    created_at: datetime


class ProjectMemberResponse(BaseModel):
    user_id: UUID
    name: str
    email: str


@contextmanager
def project_errors() -> Iterator[None]:
    """Turn the errors of the project functions into responses."""
    try:
        yield
    except ProjectNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Project not found") from None
    except PersonNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found") from None
    except NotInProjectError:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Only people in this project can change its members"
        ) from None
    except ProjectNameTakenError:
        raise HTTPException(status.HTTP_409_CONFLICT, "This project name is already used") from None
    except ProjectNotEmptyError:
        raise HTTPException(status.HTTP_409_CONFLICT, "This project still has documents") from None
    except LastProjectMemberError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "You are the last person in this project. Add somebody first"
        ) from None


@router.get("", dependencies=[require_permission("projects:read")])
async def get_projects(
    session: TenantSession, limit: Limit = 50, offset: Offset = 0
) -> list[ProjectResponse]:
    """List the organization's projects by name, including those the caller is not in."""
    rows = await session.scalars(
        select(Project).order_by(func.lower(Project.name)).limit(limit).offset(offset)
    )
    return [ProjectResponse.model_validate(project) for project in rows]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    dependencies=[require_permission("projects:write")],
)
async def post_project(
    body: ProjectRequest, auth: AuthDep, session: TenantSession
) -> ProjectResponse:
    """Create a project. The caller becomes its first member."""
    with project_errors():
        project = await create_project(session, auth, body.name)
    return ProjectResponse.model_validate(project)


@router.get("/{project_id}", dependencies=[require_permission("projects:read")])
async def get_project(project_id: UUID, session: TenantSession) -> ProjectResponse:
    with project_errors():
        project = await find_project(session, project_id)
    return ProjectResponse.model_validate(project)


@router.patch("/{project_id}", dependencies=[require_permission("projects:write")])
async def patch_project(
    project_id: UUID, body: ProjectRequest, session: TenantSession
) -> ProjectResponse:
    """Rename a project."""
    with project_errors():
        project = await rename_project(session, project_id, body.name)
    return ProjectResponse.model_validate(project)


@router.delete(
    "/{project_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_permission("projects:write")],
)
async def remove_project(project_id: UUID, session: TenantSession) -> None:
    """Delete a project that has no documents."""
    with project_errors():
        await delete_project(session, project_id)


@router.get(
    "/{project_id}/members",
    dependencies=[require_permission("projects:read"), require_permission("members:read")],
)
async def get_project_members(
    project_id: UUID, session: TenantSession, limit: Limit = 50, offset: Offset = 0
) -> list[ProjectMemberResponse]:
    """List the people in a project by name."""
    with project_errors():
        await find_project(session, project_id)
    rows = await session.execute(
        select(User.id, User.name, User.email)
        .join(ProjectMember, ProjectMember.user_id == User.id)
        .where(ProjectMember.project_id == project_id)
        .order_by(User.name, User.id)
        .limit(limit)
        .offset(offset)
    )
    return [ProjectMemberResponse(user_id=row.id, name=row.name, email=row.email) for row in rows]


@router.put(
    "/{project_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_permission("projects:write")],
)
async def put_project_member(
    project_id: UUID, user_id: UUID, auth: AuthDep, session: TenantSession
) -> None:
    """Add somebody from the organization. The caller must be in the project."""
    with project_errors():
        await add_project_member(session, auth, project_id, user_id)


@router.delete(
    "/{project_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[require_permission("projects:write")],
)
async def delete_project_member(
    project_id: UUID, user_id: UUID, auth: AuthDep, session: TenantSession
) -> None:
    """Remove somebody, or leave. The caller must be in the project."""
    with project_errors():
        await remove_project_member(session, auth, project_id, user_id)
