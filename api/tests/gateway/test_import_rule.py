"""Only the gateway may talk to a provider. A direct call would have no cost record or limits."""

import ast
from pathlib import Path

APP = Path(__file__).parents[2] / "app"
ADAPTERS = APP / "gateway" / "providers"
SDKS = {"anthropic", "openai", "ollama", "groq", "google.genai", "litellm", "langchain"}


def imported_modules(source: str) -> set[str]:
    modules: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            modules.update(name.name for name in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            modules.add(node.module)
            modules.update(f"{node.module}.{name.name}" for name in node.names)
    return modules


def uses_sdk(source: str) -> bool:
    return any(
        module == sdk or module.startswith(f"{sdk}.")
        for module in imported_modules(source)
        for sdk in SDKS
    )


def test_only_the_adapters_import_a_provider_sdk() -> None:
    files = [file for file in APP.rglob("*.py") if not file.is_relative_to(ADAPTERS)]
    assert files
    assert [str(file) for file in files if uses_sdk(file.read_text())] == []


def test_the_rule_notices_every_way_to_import() -> None:
    for line in (
        "import openai",
        "import anthropic.types as t",
        "from openai import AsyncOpenAI",
        "from google import genai",
        "def f():\n    import anthropic",
    ):
        assert uses_sdk(line), line
    assert not uses_sdk("from app.gateway.providers.openai import OpenAIProvider")
