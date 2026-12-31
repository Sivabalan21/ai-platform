"""Sample data for local development. Run: make seed

Creates two companies. It is safe to run again: rows that already exist are left as they are.
Everyone gets the same well-known password, so this must never run outside local development.
"""

import asyncio

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from app.auth.models import UserCredential
from app.auth.passwords import hash_password
from app.core.config import AdminSettings
from app.tenancy.models import Membership, Organization, Role, User

ORGANIZATIONS = {"acme-a": "Acme A", "acme-b": "Acme B"}

PASSWORD = "local sample password"  # noqa: S105  # pragma: allowlist secret

# Dana belongs to both companies, with a different role in each.
USERS = {
    "asha@acme-a.test": "Asha",
    "ben@acme-a.test": "Ben",
    "chen@acme-a.test": "Chen",
    "divya@acme-a.test": "Divya",
    "emil@acme-a.test": "Emil",
    "fatima@acme-a.test": "Fatima",
    "goran@acme-a.test": "Goran",
    "hana@acme-b.test": "Hana",
    "ivan@acme-b.test": "Ivan",
    "jaya@acme-b.test": "Jaya",
    "kofi@acme-b.test": "Kofi",
    "lena@acme-b.test": "Lena",
    "mateo@acme-b.test": "Mateo",
    "dana@consultant.test": "Dana",
}

# (organization, role) -> members
MEMBERS = {
    ("acme-a", "admin"): ["asha@acme-a.test"],
    ("acme-a", "engineer"): ["ben@acme-a.test", "chen@acme-a.test", "dana@consultant.test"],
    ("acme-a", "pm"): ["divya@acme-a.test"],
    ("acme-a", "analyst"): ["emil@acme-a.test"],
    ("acme-a", "viewer"): ["fatima@acme-a.test", "goran@acme-a.test"],
    ("acme-b", "admin"): ["hana@acme-b.test"],
    ("acme-b", "engineer"): ["ivan@acme-b.test", "jaya@acme-b.test"],
    ("acme-b", "pm"): ["kofi@acme-b.test"],
    ("acme-b", "analyst"): ["lena@acme-b.test"],
    ("acme-b", "viewer"): ["mateo@acme-b.test", "dana@consultant.test"],
}


async def seed(connection: AsyncConnection) -> None:
    await connection.execute(
        insert(Organization)
        .values([{"slug": slug, "name": name} for slug, name in ORGANIZATIONS.items()])
        .on_conflict_do_nothing(index_elements=["slug"])
    )
    await connection.execute(
        insert(User)
        .values([{"email": email, "name": name} for email, name in USERS.items()])
        .on_conflict_do_nothing(index_elements=["email"])
    )

    # The database generates the ids, so look them up before linking them together.
    org_rows = await connection.execute(select(Organization.slug, Organization.id))
    org_ids = {slug: org_id for slug, org_id in org_rows}
    user_rows = await connection.execute(select(User.email, User.id).where(User.email.in_(USERS)))
    user_ids = {email: user_id for email, user_id in user_rows}
    password_hash = await hash_password(SecretStr(PASSWORD))
    await connection.execute(
        insert(UserCredential)
        .values([{"user_id": id_, "password_hash": password_hash} for id_ in user_ids.values()])
        .on_conflict_do_nothing(index_elements=["user_id"])
    )
    role_rows = await connection.execute(select(Role.name, Role.id).where(Role.org_id.is_(None)))
    role_ids = {name: role_id for name, role_id in role_rows}

    await connection.execute(
        insert(Membership)
        .values(
            [
                {"org_id": org_ids[slug], "user_id": user_ids[email], "role_id": role_ids[role]}
                for (slug, role), emails in MEMBERS.items()
                for email in emails
            ]
        )
        .on_conflict_do_nothing(index_elements=["user_id", "org_id"])
    )


async def main() -> None:
    settings = AdminSettings()
    # APP_ENV defaults to local, so a server that forgot to set it must be refused as well.
    if "app_env" not in settings.model_fields_set or settings.app_env != "local":
        raise SystemExit("Sample data is only for local development (APP_ENV=local).")

    engine = create_async_engine(settings.database_admin_url.get_secret_value())
    try:
        async with engine.begin() as connection:  # all or nothing
            await seed(connection)
    finally:
        await engine.dispose()
    print(f"Sample data is ready: {', '.join(ORGANIZATIONS)}. Everyone's password: {PASSWORD}")


if __name__ == "__main__":
    asyncio.run(main())
