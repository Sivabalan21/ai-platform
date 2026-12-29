import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_missing_setting_fails_without_printing_other_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "private-value")

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    assert "redis_url" in str(error.value)
    assert "private-value" not in str(error.value)


def test_urls_are_hidden_when_settings_are_printed(settings: Settings) -> None:
    assert settings.database_url.get_secret_value() not in repr(settings)
