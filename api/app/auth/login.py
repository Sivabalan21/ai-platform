"""Checks a password and starts a login in one organization."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.auth.passwords import hash_password, verify_password
from app.auth.tokens import TokenPair, create_access_token, start_token_family
from app.core.database import FOREIGN_KEY_VIOLATION, error_code
from app.tenancy.current_org import set_current_org

FIND_LOGIN = text("SELECT user_id, password_hash FROM find_login(:email)")
LIST_ORGANIZATIONS = text("SELECT org_id, name FROM list_user_organizations(:user_id)")


@dataclass(frozen=True)
class OrganizationChoice:
    id: UUID
    name: str


class InvalidLoginError(Exception):
    """Wrong email or wrong password. Callers must not say which."""


class NotAMemberError(Exception):
    """The person does not belong to the organization, or to any."""


class ChooseOrganizationError(Exception):
    """The person belongs to several organizations and did not pick one."""

    def __init__(self, organizations: list[OrganizationChoice]) -> None:
        super().__init__("choose an organization")
        self.organizations = organizations


async def check_password(engine: AsyncEngine, email: str, password: SecretStr) -> UUID:
    """Return the user's id, or raise InvalidLoginError."""
    async with engine.begin() as connection:
        row = (await connection.execute(FIND_LOGIN, {"email": email})).one_or_none()
    if row is None:
        # Do the same slow work, or a fast answer would reveal that the email has no account.
        await hash_password(password)
        raise InvalidLoginError
    if not await verify_password(row.password_hash, password):
        raise InvalidLoginError
    return UUID(str(row.user_id))


def pick_organization(organizations: list[OrganizationChoice], wanted: UUID | None) -> UUID:
    """Use the requested organization, or the only one there is."""
    ids = [organization.id for organization in organizations]
    if wanted is not None and wanted in ids:
        return wanted
    if wanted is not None or not ids:
        raise NotAMemberError
    if len(ids) > 1:
        raise ChooseOrganizationError(organizations)
    return ids[0]


async def log_in(
    engine: AsyncEngine,
    secret_key: SecretStr,
    *,
    email: str,
    password: SecretStr,
    org_id: UUID | None,
) -> TokenPair:
    user_id = await check_password(engine, email, password)
    return await start_login(engine, secret_key, user_id=user_id, org_id=org_id)


async def start_login(
    engine: AsyncEngine, secret_key: SecretStr, *, user_id: UUID, org_id: UUID | None
) -> TokenPair:
    """Give tokens to a person who has already proved who they are."""
    async with engine.begin() as connection:
        rows = await connection.execute(LIST_ORGANIZATIONS, {"user_id": user_id})
        organizations = [OrganizationChoice(id=row.org_id, name=row.name) for row in rows]
        chosen = pick_organization(organizations, org_id)

        # From here the tenant is known, so normal row-level security applies.
        await set_current_org(connection, chosen)
        try:
            refresh_token = await start_token_family(connection, user_id=user_id, org_id=chosen)
        except IntegrityError as error:
            if error_code(error) == FOREIGN_KEY_VIOLATION:  # removed a moment ago
                raise NotAMemberError from None
            raise
    return TokenPair(
        access_token=create_access_token(secret_key, user_id=user_id, org_id=chosen),
        refresh_token=refresh_token,
        org_id=chosen,
    )
