"""Base class for all database models, and the errors we expect from Postgres."""

from sqlalchemy import MetaData
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase

# Postgres error codes. Overlapping requests can cause these even after a check has passed.
FOREIGN_KEY_VIOLATION = "23503"
CHECK_VIOLATION = "23514"


def error_code(error: IntegrityError) -> str | None:
    return getattr(error.orig, "sqlstate", None)


def violated_constraint(error: IntegrityError) -> str | None:
    """Name of the constraint. The driver's own error, which has it, is the cause of orig."""
    return getattr(getattr(error.orig, "__cause__", None), "constraint_name", None)


class Base(DeclarativeBase):
    # Predictable constraint names, so a later migration can change or drop them by name.
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_name)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
            "pk": "pk_%(table_name)s",
        }
    )
