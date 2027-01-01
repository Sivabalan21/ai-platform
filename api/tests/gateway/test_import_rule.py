"""Only the gateway may talk to a provider. A direct call would have no cost record or limits."""

import ast
from pathlib import Path

APP = Path(__file__).parents[2] / "app"
GATEWAY = APP / "gateway"
ADAPTERS = GATEWAY / "providers"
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


def imports_any(source: str, packages: set[str]) -> bool:
    return any(
        module == package or module.startswith(f"{package}.")
        for module in imported_modules(source)
        for package in packages
    )


def files_outside(folder: Path) -> list[Path]:
    files = [file for file in APP.rglob("*.py") if not file.is_relative_to(folder)]
    assert files
    return files


def test_only_the_adapters_import_a_provider_sdk() -> None:
    files = files_outside(ADAPTERS)
    assert [str(file) for file in files if imports_any(file.read_text(), SDKS)] == []


def test_only_the_gateway_uses_an_adapter() -> None:
    """Calling an adapter directly would skip the ledger just like the SDK would."""
    files = files_outside(GATEWAY)
    adapters = {"app.gateway.providers"}
    assert [str(file) for file in files if imports_any(file.read_text(), adapters)] == []


def test_the_rule_notices_every_way_to_import() -> None:
    for line in (
        "import openai",
        "import anthropic.types as t",
        "from openai import AsyncOpenAI",
        "from google import genai",
        "def f():\n    import anthropic",
    ):
        assert imports_any(line, SDKS), line
    own_adapter = "from app.gateway.providers.openai import OpenAIProvider"
    assert not imports_any(own_adapter, SDKS)
    assert imports_any(own_adapter, {"app.gateway.providers"})
