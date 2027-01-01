from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.gateway.registry import Model, Price, UnknownModelError, get_model, load_models


def price(limit: int | None) -> Price:
    return Price(up_to_input_tokens=limit, input=Decimal(1), output=Decimal(1))


def test_every_provider_has_a_model() -> None:
    assert {model.provider for model in load_models().values()} == {
        "anthropic",
        "openai",
        "ollama",
    }


def test_unknown_model_is_refused() -> None:
    with pytest.raises(UnknownModelError):
        get_model("not-in-the-list")


@pytest.mark.parametrize("limits", [(None,), (100, None), (100, 200, None)])
def test_limits_that_cover_every_length(limits: tuple[int | None, ...]) -> None:
    Model(provider="openai", prices=tuple(price(limit) for limit in limits))


@pytest.mark.parametrize(
    "limits", [(), (100,), (None, None), (None, 100), (200, 100, None), (100, 100, None)]
)
def test_limits_with_a_gap_or_in_the_wrong_order(limits: tuple[int | None, ...]) -> None:
    with pytest.raises(ValidationError):
        Model(provider="openai", prices=tuple(price(limit) for limit in limits))


def test_a_negative_price_is_refused() -> None:
    with pytest.raises(ValidationError):
        Price(input=Decimal(-1), output=Decimal(1))
