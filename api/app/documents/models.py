"""Document tables."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Document(Base):
    """Facts about an uploaded file. storage_key() says where the file itself is."""

    __tablename__ = "documents"
    __table_args__ = (
        # No cascade: deleting the rows would leave the files behind in object storage.
        ForeignKeyConstraint(["project_id", "org_id"], ["projects.id", "projects.org_id"]),
        Index(None, "project_id", "org_id"),
        # Lets other tables point to a document and its organization together.
        UniqueConstraint("id", "org_id"),
        CheckConstraint("access IN ('organization', 'project', 'people')", name="known_access"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True)  # chosen by us, because the file needs it
    org_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[UUID]
    name: Mapped[str]
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str]
    mime_type: Mapped[str]  # what the uploader's browser said, which may be wrong or a lie
    uploaded_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    access: Mapped[str] = mapped_column(server_default="project")  # see can_read() in access.py


class DocumentReader(Base):
    """Somebody the uploader named. It counts only while the document's access is 'people'."""

    __tablename__ = "document_readers"
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_id", "org_id"], ["documents.id", "documents.org_id"], ondelete="CASCADE"
        ),
        ForeignKeyConstraint(
            ["user_id", "org_id"],
            ["memberships.user_id", "memberships.org_id"],
            ondelete="CASCADE",
        ),
        Index(None, "user_id", "org_id"),
    )

    document_id: Mapped[UUID] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(primary_key=True)
    org_id: Mapped[UUID]
