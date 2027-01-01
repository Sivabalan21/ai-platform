"""What one LLM call costs."""

from decimal import Decimal

from app.gateway.registry import Model
from app.gateway.types import Usage

MILLION = Decimal(1_000_000)


def cost_usd(model: Model, usage: Usage) -> Decimal:
    """Tokens times price per million, for each of the four kinds of tokens.

    The result is exact. Most calls cost far less than a cent, so rounding would lose real money.
    """
    # The whole prompt decides the price, also the part that came from a cache.
    price = model.price_for(usage.input_tokens)
    # input_tokens includes both cache parts. Take them out, or we would count them twice.
    new_input = usage.input_tokens - usage.cached_input_tokens - usage.cache_write_input_tokens
    # Without a cache price there is no discount. "or" would be wrong here: a price can be 0.
    cached_input = price.input if price.cached_input is None else price.cached_input
    cache_write = price.input if price.cache_write is None else price.cache_write
    return (
        new_input * price.input
        + usage.cached_input_tokens * cached_input
        + usage.cache_write_input_tokens * cache_write
        + usage.output_tokens * price.output
    ) / MILLION
