"""One organization must never see or change another's costs (needs `make up`)."""

from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError, ProgrammingError

from tests.tenancy.helpers import Tenants, run_as_app, run_sql


def insert(org_id: UUID, columns: str = "", values: str = "") -> str:
    return (
        "INSERT INTO llm_calls "  # noqa: S608
        f"(org_id, feature, provider, model, status, attempts, latency_ms{columns}) "
        f"VALUES ('{org_id}', 'gateway_test', 'openai', 'm', 'failed', 1, 5{values})"
    )


@pytest.fixture
def both_called(tenants: Tenants) -> Tenants:
    run_sql(tenants.admin_url, insert(tenants.org_a), insert(tenants.org_b))
    return tenants


def test_queries_without_where_stay_in_the_organization(both_called: Tenants) -> None:
    owners = "SELECT org_id FROM llm_calls"
    assert run_as_app(both_called.app_url, both_called.org_a, owners) == [both_called.org_a]
    assert run_as_app(both_called.app_url, both_called.org_b, owners) == [both_called.org_b]
    assert run_as_app(both_called.app_url, None, owners) == []


def test_cannot_charge_another_organization(tenants: Tenants) -> None:
    with pytest.raises(ProgrammingError, match="row-level security"):
        run_as_app(tenants.app_url, tenants.org_a, insert(tenants.org_b))


@pytest.mark.parametrize(
    "statement", ["UPDATE llm_calls SET cost_usd = 0", "DELETE FROM llm_calls"]
)
def test_the_ledger_cannot_be_rewritten(both_called: Tenants, statement: str) -> None:
    with pytest.raises(ProgrammingError, match="permission denied"):
        run_as_app(both_called.app_url, both_called.org_a, statement)


def test_the_api_cannot_choose_the_date(tenants: Tenants) -> None:
    with pytest.raises(ProgrammingError, match="permission denied"):
        run_as_app(tenants.app_url, tenants.org_a, insert(tenants.org_a, ", created_at", ", now()"))


def test_a_success_needs_tokens_and_cost(tenants: Tenants) -> None:
    statement = insert(tenants.org_a).replace("'failed'", "'succeeded'")
    with pytest.raises(IntegrityError, match="success_has_a_cost"):
        run_as_app(tenants.app_url, tenants.org_a, statement)
