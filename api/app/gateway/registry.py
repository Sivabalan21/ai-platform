"""The list of models that features may use. The list itself is in models.yaml."""

from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Literal, Self

import yaml
from pydantic import Field, model_validator

from app.gateway.types import GatewayModel


class Price(GatewayModel):
    """US dollars per million tokens. Decimal, because float cannot hold 0.1 exactly."""

    up_to_input_tokens: int | None = Field(default=None, gt=0)  # None means no limit
    input: Decimal = Field(ge=0)
    cached_input: Decimal | None = Field(default=None, ge=0)
    cache_write: Decimal | None = Field(default=None, ge=0)
    output: Decimal = Field(ge=0)


class Model(GatewayModel):
    provider: Literal["anthropic", "openai", "ollama"]
    prices: tuple[Price, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def prices_cover_every_length(self) -> Self:
        """Limits must rise, and only the last price has none. Otherwise some prompts have no
        price, or the wrong one."""
        *limited, last = (price.up_to_input_tokens for price in self.prices)
        limits = [limit for limit in limited if limit is not None]
        if last is not None or len(limits) != len(limited) or limits != sorted(set(limits)):
            raise ValueError("limits must rise, and only the last price has no limit")
        return self

    def price_for(self, input_tokens: int) -> Price:
        """The first price whose limit is high enough. The last one has no limit."""
        for price in self.prices[:-1]:
            if price.up_to_input_tokens is not None and input_tokens <= price.up_to_input_tokens:
                return price
        return self.prices[-1]


class ModelFile(GatewayModel):
    models: dict[str, Model]


class UnknownModelError(Exception):
    """Not in models.yaml. Without a price, we could not record what a call costs."""


@cache
def load_models() -> dict[str, Model]:
    content = Path(__file__).with_name("models.yaml").read_text(encoding="utf-8")
    return ModelFile.model_validate(yaml.safe_load(content)).models


def get_model(name: str) -> Model:
    try:
        return load_models()[name]
    except KeyError:
        raise UnknownModelError from None
