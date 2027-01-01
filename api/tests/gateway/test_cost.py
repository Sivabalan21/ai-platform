"""The expected costs are worked out by hand, in dollars."""

from decimal import Decimal

import pytest

from app.gateway.cost import cost_usd
from app.gateway.registry import Model, Price, get_model
from app.gateway.types import Usage

FULL_PRICE = Price(
    input=Decimal("2"),
    cached_input=Decimal("0.10"),
    cache_write=Decimal("2.50"),
    output=Decimal("10"),
)


def model_with(*prices: Price) -> Model:
    return Model(provider="anthropic", prices=prices)


def test_input_and_output_have_their_own_price() -> None:
    usage = Usage(input_tokens=1_000, output_tokens=500)
    # 1,000 x 2 + 500 x 10 = 7,000 per million
    assert cost_usd(model_with(FULL_PRICE), usage) == Decimal("0.007")


def test_cached_tokens_are_not_counted_twice() -> None:
    usage = Usage(
        input_tokens=1_000, cached_input_tokens=600, cache_write_input_tokens=300, output_tokens=0
    )
    # 100 x 2 + 600 x 0.10 + 300 x 2.50 = 200 + 60 + 750 = 1,010 per million
    assert cost_usd(model_with(FULL_PRICE), usage) == Decimal("0.00101")


def test_without_cache_prices_cached_tokens_cost_the_same_as_other_input() -> None:
    price = Price(input=Decimal("2"), cached_input=None, cache_write=None, output=Decimal("10"))
    usage = Usage(
        input_tokens=1_000, cached_input_tokens=600, cache_write_input_tokens=300, output_tokens=0
    )
    assert cost_usd(model_with(price), usage) == Decimal("0.002")


def test_a_cache_price_of_zero_is_free() -> None:
    price = FULL_PRICE.model_copy(update={"cached_input": Decimal(0)})
    usage = Usage(input_tokens=1_000, cached_input_tokens=1_000, output_tokens=0)
    assert cost_usd(model_with(price), usage) == 0


def test_no_tokens_cost_nothing() -> None:
    assert cost_usd(model_with(FULL_PRICE), Usage(input_tokens=0, output_tokens=0)) == 0


@pytest.mark.parametrize(
    ("input_tokens", "cached", "expected"),
    [
        (100, 0, "0.0011"),  # 100 x 1 + 100 x 10: exactly at the limit is still the low price
        (101, 0, "0.002202"),  # 101 x 2 + 100 x 20: one more token changes the price of all
        (101, 101, "0.002202"),  # a prompt from the cache is just as long
    ],
)
def test_a_long_prompt_changes_the_price_of_every_token(
    input_tokens: int, cached: int, expected: str
) -> None:
    low = Price(up_to_input_tokens=100, input=Decimal(1), output=Decimal(10))
    high = Price(input=Decimal(2), output=Decimal(20))
    usage = Usage(input_tokens=input_tokens, cached_input_tokens=cached, output_tokens=100)
    assert cost_usd(model_with(low, high), usage) == Decimal(expected)


def test_prices_from_the_file_stay_exact() -> None:
    """Through float, 0.1 would become 0.1000000000000000055."""
    usage = Usage(input_tokens=1_000, output_tokens=500)
    assert cost_usd(get_model("claude-haiku-5-5"), usage) == Decimal("0.00035")
