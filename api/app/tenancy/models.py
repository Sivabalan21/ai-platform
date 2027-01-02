"""Tenancy tables.

An organization is a tenant. A membership links one user to one organization with one role.
Built-in roles and the list of permissions are shared by all tenants. A custom role belongs to one.
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Organization(Base):
    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint(
            "trace_content_mode IN ('full', 'metadata')", name="known_trace_content_mode"
        ),
        CheckConstraint(
            "llm_requests_per_minute > 0 AND llm_tokens_per_minute > 0", name="positive_llm_limits"
        ),
        CheckConstraint("monthly_budget_usd >= 0", name="budget_not_negative"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    slug: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    # Whether traces of LLM calls contain text. Empty means the default of the server.
    trace_content_mode: Mapped[str | None]
    # Empty means the default of the server. The API can only read these, because we pay the
    # provider: an admin of the organization must not be able to raise them.
    llm_requests_per_minute: Mapped[int | None]
    llm_tokens_per_minute: Mapped[int | None]
    monthly_budget_usd: Mapped[Decimal | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Base):
    """A person. There is no org_id, because one person can belong to several organizations."""

    __tablename__ = "users"
    # Without this, Asha@x.com and asha@x.com could become two accounts.
    __table_args__ = (CheckConstraint("email = lower(email)", name="email_lowercase"),)

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    email: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Role(Base):
    """A built-in role has no org_id and every organization can use it."""

    __tablename__ = "roles"
    __table_args__ = (
        # Names ignore case. Two built-in roles without org_id count as the same organization.
        Index(
            "ix_roles_org_id",
            "org_id",
            text("lower(name)"),
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "org_id IS NULL OR lower(name) NOT IN ('admin', 'engineer', 'pm', 'analyst', 'viewer')",
            name="name_not_built_in",
        ),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    org_id: Mapped[UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    name: Mapped[str]


class Permission(Base):
    __tablename__ = "permissions"

    name: Mapped[str] = mapped_column(primary_key=True)


class RolePermission(Base):
    __tablename__ = "role_permissions"

    role_id: Mapped[UUID] = mapped_column(
        ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True
    )
    permission: Mapped[str] = mapped_column(
        ForeignKey("permissions.name", ondelete="CASCADE"), primary_key=True
    )


class Membership(Base):
    """The primary key allows one role per user per organization, and any number of users."""

    __tablename__ = "memberships"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # Indexed on its own: the primary key starts with user_id, so it cannot find an org's members.
    org_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    # A database trigger rejects a role that belongs to another organization.
    role_id: Mapped[UUID] = mapped_column(ForeignKey("roles.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
