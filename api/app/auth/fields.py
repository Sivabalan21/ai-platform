"""Input rules shared by the account routes."""

import unicodedata
from typing import Annotated

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    StringConstraints,
    validate_email,
)

MIN_PASSWORD_LENGTH = 12


def normalize_email(email: str) -> str:
    """Write an email the way signup stores it, or people could not log in with what they typed.

    Text that is not a valid email is only lowercased. Login then simply finds no account.
    """
    try:
        # Lowercasing can split an accented letter in two, so join them again afterwards.
        return unicodedata.normalize("NFC", validate_email(email)[1].lower())
    except ValueError:
        return email.lower()


def must_be_valid_text(value: SecretStr) -> SecretStr:
    """JSON can contain half of a character pair, which cannot be hashed."""
    try:
        value.get_secret_value().encode()
    except UnicodeEncodeError:
        raise ValueError("contains an invalid character") from None
    return value


# No control characters: Postgres cannot store a zero byte, and names appear in logs and emails.
Name = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f\x7f]+$"
    ),
]
Email = Annotated[EmailStr, AfterValidator(normalize_email)]
# For login: a wrong format is just a login that fails.
LoginEmail = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=320, pattern=r"^[^\x00-\x1f\x7f]+$"),
    AfterValidator(normalize_email),
]
# The upper limit stops very long passwords from being used to keep the server busy.
AnyPassword = Annotated[SecretStr, Field(max_length=128), AfterValidator(must_be_valid_text)]
NewPassword = Annotated[
    SecretStr,
    Field(min_length=MIN_PASSWORD_LENGTH, max_length=128),
    AfterValidator(must_be_valid_text),
]
SecretToken = Annotated[SecretStr, Field(max_length=200), AfterValidator(must_be_valid_text)]


class RequestBody(BaseModel):
    """Refuses unknown fields, so a misspelled one is an error instead of being ignored."""

    model_config = ConfigDict(extra="forbid")
