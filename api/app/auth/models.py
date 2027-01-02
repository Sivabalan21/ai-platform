"""Login tables."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class UserCredential(Base):
    """A password hash, kept apart from users because the API can read that table.

    The API has no access to this one. Only SECURITY DEFINER functions use it.
    """

    __tablename__ = "user_credentials"

    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    password_hash: Mapped[str]
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GoogleAccount(Base):
    """Which user a Google account logs in as. The API has no access, as for UserCredential."""

    __tablename__ = "google_accounts"

    subject: Mapped[str] = mapped_column(primary_key=True)  # Google's permanent id for the account
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RefreshTokenFamily(Base):
    """One login. Every refresh token that descends from it points here."""

    __tablename__ = "refresh_token_families"
    __table_args__ = (
        UniqueConstraint("id", "org_id"),
        ForeignKeyConstraint(
            ["user_id", "org_id"],
            ["memberships.user_id", "memberships.org_id"],
            ondelete="CASCADE",
        ),
        Index(None, "user_id", "org_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID]
    user_id: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RefreshToken(Base):
    """Only the hash is stored, so a copy of this table cannot be used to log in."""

    __tablename__ = "refresh_tokens"
    __table_args__ = (
        ForeignKeyConstraint(
            ["family_id", "org_id"],
            ["refresh_token_families.id", "refresh_token_families.org_id"],
            ondelete="CASCADE",
        ),
        Index(None, "family_id", "org_id"),
    )

    token_hash: Mapped[str] = mapped_column(primary_key=True)
    org_id: Mapped[UUID]
    family_id: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Invite(Base):
    """An offer to join one organization with one role. It works once, and only until it expires."""

    __tablename__ = "invites"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        CheckConstraint("role_id IS NOT NULL OR accepted_at IS NOT NULL", name="open_has_role"),
        ForeignKeyConstraint(
            ["invited_by", "org_id"],
            ["memberships.user_id", "memberships.org_id"],
            ondelete="CASCADE",
        ),
        Index(None, "org_id", "email", unique=True, postgresql_where=text("accepted_at IS NULL")),
        Index(None, "invited_by", "org_id"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    org_id: Mapped[UUID]
    email: Mapped[str]
    # Empty only when the invite was accepted and its role has been deleted since.
    role_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("roles.id", ondelete="SET NULL"), index=True
    )
    token_hash: Mapped[str] = mapped_column(unique=True)
    invited_by: Mapped[UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class JoinLink(Base):
    """The link for asking to join. No row means that the organization has it switched off."""

    __tablename__ = "join_links"

    org_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), primary_key=True
    )
    token: Mapped[str] = mapped_column(unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SignupRequest(Base):
    """A signup whose email is not confirmed yet. It becomes an organization with its admin.

    It belongs to no tenant, because none exists yet. The API has no access, as for UserCredential.
    """

    __tablename__ = "signup_requests"
    __table_args__ = (CheckConstraint("email = lower(email)", name="email_lowercase"),)

    token_hash: Mapped[str] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(index=True)
    slug: Mapped[str]
    org_name: Mapped[str]
    user_name: Mapped[str]
    password_hash: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class JoinRequest(Base):
    """Somebody asking to join. It gives no access until a member approves it.

    The API may not read the two hashes, so select single columns and never the whole row.
    """

    __tablename__ = "join_requests"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        CheckConstraint("status IN ('pending', 'approved', 'rejected')", name="known_status"),
        CheckConstraint(
            "status <> 'pending' OR (user_id IS NULL) <> (password_hash IS NULL)", name="one_proof"
        ),
        CheckConstraint(
            "status = 'pending' OR password_hash IS NULL", name="no_hash_after_decision"
        ),
        Index(None, "org_id", "email", unique=True, postgresql_where=text("status = 'pending'")),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, server_default=func.gen_random_uuid())
    org_id: Mapped[UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"))
    email: Mapped[str]
    name: Mapped[str]  # what the person typed, also when they have an account
    # Exactly one of these two is set while the request is open.
    user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    password_hash: Mapped[str | None]
    # The secret we emailed. Empty for somebody with an account, and once it was used.
    email_token_hash: Mapped[str | None] = mapped_column(unique=True)
    # Only confirm_join_email() in the database can set this.
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(server_default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
