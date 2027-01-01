import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.gateway.providers.connect import open_providers

ALL_OFF = {
    "anthropic_api_key": SecretStr(""),
    "openai_api_key": SecretStr(""),
    "ollama_base_url": "",
}


@pytest.mark.parametrize(
    ("configured", "expected"),
    [
        ({}, set()),
        ({"anthropic_api_key": SecretStr("test-only")}, {"anthropic"}),
        ({"openai_api_key": SecretStr("test-only")}, {"openai"}),
        ({"ollama_base_url": "http://localhost:11434"}, {"ollama"}),
    ],
)
async def test_only_configured_providers_exist(
    settings: Settings, configured: dict[str, object], expected: set[str]
) -> None:
    async with open_providers(settings.model_copy(update=ALL_OFF | configured)) as providers:
        assert set(providers) == expected
