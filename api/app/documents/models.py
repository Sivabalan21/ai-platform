"""Document tables."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, ForeignKey, ForeignKeyConstraint, Index, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Document(Base):
    """Facts about an uploaded file. storage_key() says where the file itself is."""

    __tablename__ = "documents"
    __table_args__ = (
        # No cascade: deleting the rows would leave the files behind in object storage.
        ForeignKeyConstraint(["project_id", "org_id"], ["projects.id", "projects.org_id"]),
        Index(None, "project_id", "org_id"),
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
