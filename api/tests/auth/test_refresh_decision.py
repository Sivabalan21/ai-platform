"""The rules for a presented refresh token. Needs no database."""

from datetime import UTC, datetime, timedelta

import pytest

from app.auth.refresh_decision import PresentedToken, RefreshDecision, decide_refresh

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
EARLIER = NOW - timedelta(hours=1)
LATER = NOW + timedelta(days=1)


@pytest.mark.parametrize(
    ("used_at", "revoked_at", "expires_at", "expected"),
    [
        pytest.param(None, None, LATER, RefreshDecision.ROTATE, id="valid"),
        pytest.param(EARLIER, None, LATER, RefreshDecision.REVOKE_FAMILY, id="already used"),
        pytest.param(None, EARLIER, LATER, RefreshDecision.REJECT, id="login revoked"),
        pytest.param(None, None, EARLIER, RefreshDecision.REJECT, id="login expired"),
        pytest.param(None, None, NOW, RefreshDecision.REJECT, id="expires exactly now"),
        pytest.param(EARLIER, EARLIER, LATER, RefreshDecision.REJECT, id="used and revoked"),
        pytest.param(EARLIER, None, EARLIER, RefreshDecision.REJECT, id="used and expired"),
    ],
)
def test_decision(
    used_at: datetime | None,
    revoked_at: datetime | None,
    expires_at: datetime,
    expected: RefreshDecision,
) -> None:
    token = PresentedToken(
        used_at=used_at, family_revoked_at=revoked_at, family_expires_at=expires_at
    )

    assert decide_refresh(token, NOW) is expected
