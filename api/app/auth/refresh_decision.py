"""Decides what to do with a refresh token that someone presents. No database, only rules."""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum, auto


class RefreshDecision(Enum):
    ROTATE = auto()  # valid: mark it used and hand out a new pair
    REVOKE_FAMILY = auto()  # already used: someone has a copy, so end the whole login
    REJECT = auto()  # the login is already over: refuse, nothing to change


@dataclass(frozen=True)
class PresentedToken:
    """What the database knows about the token and the login (family) it belongs to."""

    used_at: datetime | None
    family_revoked_at: datetime | None
    family_expires_at: datetime


def decide_refresh(token: PresentedToken, now: datetime) -> RefreshDecision:
    """Apply these rules in this order:

    1. The family is revoked, or it has expired (now is at or after family_expires_at): REJECT.
    2. The token was already used: REVOKE_FAMILY.
    3. Otherwise: ROTATE.
    """
    if token.family_revoked_at is not None or now >= token.family_expires_at:
        return RefreshDecision.REJECT
    if token.used_at is not None:
        return RefreshDecision.REVOKE_FAMILY
    return RefreshDecision.ROTATE
