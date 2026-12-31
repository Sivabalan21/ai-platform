import pytest
from pydantic import ValidationError

from app.core.config import AdminSettings, Settings


def test_missing_setting_fails_without_printing_other_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("REDIS_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "private-value")

    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)

    assert "redis_url" in str(error.value)
    assert "private-value" not in str(error.value)


@pytest.mark.parametrize(
    ("name", "url"),
    [
        ("redis_url", "redis://:fragment/rest@localhost:6379/0"),
        ("database_url", "postgresql+asyncpg://u:a@b:fragment@localhost:5433/x"),
        ("database_url", "postgresql+asyncpg://u:pw@localhost:fragment/x"),
        ("database_url", "postgresql+asyncpg://u@localhost/x?port=5433;password=fragment"),
        ("database_url", "fragment://u:pw@localhost/x"),
        ("database_url", "fragment"),
    ],
)
def test_malformed_url_fails_without_printing_the_password(
    settings: Settings, name: str, url: str
) -> None:
    values = settings.model_dump() | {name: url}

    with pytest.raises(ValidationError, match="not a valid URL") as error:
        Settings.model_validate(values)

    assert "fragment" not in str(error.value)


def test_malformed_admin_url_fails_without_printing_the_password() -> None:
    with pytest.raises(ValidationError, match="not a valid URL") as error:
        AdminSettings.model_validate(
            {"database_admin_url": "postgresql+asyncpg://u:pw@localhost:fragment/x"}
        )

    assert "fragment" not in str(error.value)


def test_api_settings_never_hold_the_admin_login() -> None:
    assert "database_admin_url" not in Settings.model_fields


def test_log_level_accepts_lowercase(settings: Settings) -> None:
    assert (
        Settings.model_validate(settings.model_dump() | {"log_level": "debug"}).log_level == "DEBUG"
    )


def test_urls_are_hidden_when_settings_are_printed(settings: Settings) -> None:
    assert settings.database_url.get_secret_value() not in repr(settings)


def test_short_secret_key_fails_without_printing_it(settings: Settings) -> None:
    values = settings.model_dump() | {"secret_key": "short-fragment"}

    with pytest.raises(ValidationError, match="secret_key") as error:
        Settings.model_validate(values)

    assert "fragment" not in str(error.value)
