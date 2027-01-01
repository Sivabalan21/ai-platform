"""Gives route handlers the gateway."""

from typing import Annotated, cast

from fastapi import Depends, Request

from app.gateway.service import Gateway


def get_gateway(request: Request) -> Gateway:
    return cast(Gateway, request.app.state.gateway)


GatewayDep = Annotated[Gateway, Depends(get_gateway)]
