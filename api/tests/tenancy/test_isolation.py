"""One tenant must never see or change another tenant's rows (needs `make up`).

Every query runs as app_user. "No WHERE" means the query forgot its tenant filter.
Each test also checks that the tenant's own rows come back, because an empty result would
otherwise look like perfect isolation.
"""

import pytest

from tests.tenancy.helpers import Tenants, run_as_app, run_sql


def test_organizations_without_where(tenants: Tenants) -> None:
    query = "SELECT slug FROM organizations"

    assert run_as_app(tenants.app_url, tenants.org_a, query) == ["acme-a"]
    assert run_as_app(tenants.app_url, tenants.org_b, query) == ["acme-b"]


def test_users_without_where(tenants: Tenants) -> None:
    query = "SELECT name FROM users"

    seen_by_a = set(run_as_app(tenants.app_url, tenants.org_a, query))
    seen_by_b = set(run_as_app(tenants.app_url, tenants.org_b, query))

    assert (len(seen_by_a), len(seen_by_b)) == (8, 7)
    assert seen_by_a & seen_by_b == {"Dana"}  # the only person in both companies


def test_asking_for_another_tenant_by_name_finds_nothing(tenants: Tenants) -> None:
    organization = "SELECT slug FROM organizations WHERE slug = 'acme-b'"
    user = "SELECT name FROM users WHERE email = 'hana@acme-b.test'"

    assert run_as_app(tenants.app_url, tenants.org_a, organization) == []
    assert run_as_app(tenants.app_url, tenants.org_a, user) == []
    assert run_as_app(tenants.app_url, tenants.org_b, organization) == ["acme-b"]
    assert run_as_app(tenants.app_url, tenants.org_b, user) == ["Hana"]


@pytest.mark.usefixtures("membership_writes")
@pytest.mark.parametrize(
    "statement",
    [
        "DELETE FROM memberships",
        "UPDATE memberships SET role_id = (SELECT id FROM roles WHERE name = 'admin')",
    ],
)
def test_changes_without_where_leave_the_other_tenant_alone(
    tenants: Tenants, statement: str
) -> None:
    rows_of_b = (
        "SELECT user_id::text || role_id FROM memberships "  # noqa: S608
        f"WHERE org_id = '{tenants.org_b}' ORDER BY user_id"
    )
    before = run_sql(tenants.admin_url, rows_of_b)

    changed = run_as_app(tenants.app_url, tenants.org_a, f"{statement} RETURNING user_id")

    assert len(changed) == 8
    assert run_sql(tenants.admin_url, rows_of_b) == before


def test_memberships_without_where(tenants: Tenants) -> None:
    query = "SELECT org_id FROM memberships"

    seen_by_a = run_as_app(tenants.app_url, tenants.org_a, query)
    seen_by_b = run_as_app(tenants.app_url, tenants.org_b, query)

    assert (len(seen_by_a), len(seen_by_b)) == (8, 7)
    assert set(seen_by_a) == {tenants.org_a}
    assert set(seen_by_b) == {tenants.org_b}


def test_asking_for_another_tenants_memberships_finds_nothing(tenants: Tenants) -> None:
    query = f"SELECT org_id FROM memberships WHERE org_id = '{tenants.org_b}'"  # noqa: S608

    assert run_as_app(tenants.app_url, tenants.org_a, query) == []
    assert len(run_as_app(tenants.app_url, tenants.org_b, query)) == 7  # the rows do exist
