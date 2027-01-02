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


KEYS = {
    "langfuse_host": ("langfuse_public_key", "langfuse_secret_key"),
    "openai_base_url": ("openai_api_key",),
    "ollama_base_url": (),
}


@pytest.mark.parametrize("name", KEYS)
@pytest.mark.parametrize(
    ("app_env", "url", "accepted"),
    [
        ("production", "https://service.example.test", True),
        ("production", "http://localhost:3000", True),
        ("production", "http://langfuse-web:3000", True),  # a service in Docker
        ("production", "http://host.docker.internal:11434", True),
        ("production", "http://service.example.test", False),
        ("production", "http://10.0.0.5:3000", False),
        ("production", "http://[2001:db8::1]:3000", False),
        ("production", "localhost:3000", False),
        ("local", "http://service.example.test", True),
    ],
)
def test_keys_and_prompts_leave_the_machine_only_encrypted(
    settings: Settings, name: str, app_env: str, url: str, accepted: bool
) -> None:
    values = settings.model_dump() | {"app_env": app_env, name: url}
    if KEYS[name]:
        Settings.model_validate(values)  # not in use without a key, so it does not matter

    values |= dict.fromkeys(KEYS[name], "fragment")
    if accepted:
        Settings.model_validate(values)
    else:
        with pytest.raises(ValidationError, match=f"{name.upper()} must use https") as error:
            Settings.model_validate(values)
        assert "fragment" not in str(error.value)


@pytest.mark.parametrize(
    ("app_env", "url", "accepted"),
    [
        ("production", "https://app.example.test/", True),
        ("production", "http://localhost:3001", False),  # the default, so somebody forgot it
        ("local", "http://localhost:3001", True),
    ],
)
def test_links_in_emails_need_https(
    settings: Settings, app_env: str, url: str, accepted: bool
) -> None:
    values = settings.model_dump() | {"app_env": app_env, "public_url": url}
    Settings.model_validate(values)  # without emails it does not matter

    values["email_from"] = "noreply@example.test"
    if accepted:
        assert not Settings.model_validate(values).public_url.endswith("/")
    else:
        with pytest.raises(ValidationError, match="PUBLIC_URL must use https"):
            Settings.model_validate(values)


@pytest.mark.parametrize(
    ("endpoint", "access_key", "secret_key", "accepted"),
    [
        ("http://localhost:9000", "user", "fragment", True),
        ("", "", "", True),  # Amazon S3 with the role of the server
        ("", "user", "", False),
        ("", "user", "fragment", False),  # a forgotten endpoint
        ("http://localhost:9000", "", "", False),
    ],
)
def test_storage_settings_are_complete(
    settings: Settings, endpoint: str, access_key: str, secret_key: str, accepted: bool
) -> None:
    changes = {"s3_endpoint": endpoint, "s3_access_key": access_key, "s3_secret_key": secret_key}
    values = settings.model_dump() | changes
    if accepted:
        Settings.model_validate(values)
    else:
        with pytest.raises(ValidationError, match="S3_ACCESS_KEY") as error:
            Settings.model_validate(values)
        assert "fragment" not in str(error.value)
