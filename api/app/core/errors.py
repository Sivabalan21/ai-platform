"""Error responses shared by all routes."""

from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


async def invalid_request(request: Request, error: Exception) -> JSONResponse:
    """Say what is wrong without repeating what was sent, which may include a password."""
    assert isinstance(error, RequestValidationError)  # noqa: S101  (main.py registers only this)
    details = [{key: item[key] for key in ("type", "loc", "msg")} for item in error.errors()]
    return JSONResponse({"detail": details}, status.HTTP_422_UNPROCESSABLE_CONTENT)
