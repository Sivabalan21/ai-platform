"""The authenticated caller. There is no login yet, so every caller is rejected."""

from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, status


@dataclass(frozen=True)
class AuthContext:
    user_id: UUID
    org_id: UUID


def get_auth_context() -> AuthContext:
    """Placeholder until login exists. Tests replace it with a fixed caller.

    It must never read the tenant from something the caller can choose freely, like a header.
    """
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")


AuthDep = Annotated[AuthContext, Depends(get_auth_context)]
