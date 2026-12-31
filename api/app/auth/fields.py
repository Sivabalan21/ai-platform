"""Input rules shared by the account routes."""

from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    StringConstraints,
)

MIN_PASSWORD_LENGTH = 12

# No control characters: Postgres cannot store a zero byte, and names appear in logs and emails.
Name = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]
Email = Annotated[EmailStr, AfterValidator(str.lower)]
# The upper limit stops very long passwords from being used to keep the server busy.
AnyPassword = Annotated[SecretStr, Field(max_length=128)]
NewPassword = Annotated[SecretStr, Field(min_length=MIN_PASSWORD_LENGTH, max_length=128)]


class RequestBody(BaseModel):
    """Refuses unknown fields, so a misspelled one is an error instead of being ignored."""

    model_config = ConfigDict(extra="forbid")
