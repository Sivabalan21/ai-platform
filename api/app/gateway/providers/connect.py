"""Creates an adapter for every provider that is configured."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx2

from app.core.config import Settings
from app.gateway.providers.anthropic import AnthropicProvider
from app.gateway.providers.base import Provider
from app.gateway.providers.ollama import OllamaProvider
from app.gateway.providers.openai import OpenAIProvider

# The long limit is for silence, not for the whole call. Without streaming, a model is silent until
# the full answer is ready.
TIMEOUT = httpx2.Timeout(300, connect=5)


@asynccontextmanager
async def open_providers(settings: Settings) -> AsyncIterator[dict[str, Provider]]:
    """All adapters share one connection pool. Nothing connects until the first call."""
    async with httpx2.AsyncClient(timeout=TIMEOUT) as http:
        providers: list[Provider] = []
        if settings.anthropic_api_key.get_secret_value():
            providers.append(AnthropicProvider(settings.anthropic_api_key, http))
        if settings.openai_api_key.get_secret_value():
            providers.append(
                OpenAIProvider(settings.openai_api_key, settings.openai_base_url, http)
            )
        if settings.ollama_base_url:
            providers.append(OllamaProvider(settings.ollama_base_url, http))
        yield {provider.name: provider for provider in providers}
