# ADR 0002: Isolate tenants with shared tables and row-level security

- Status: accepted
- Date: 2026-12-29

## Context
Many organizations (tenants) use one deployment, and none may ever see another's data. The risk is higher than in an
ordinary web app: retrieved documents are placed in LLM prompts, so one missing filter could put one customer's text in
another customer's answer. We expect many small tenants at first, and the team is one backend engineer, so migrations,
backups and connection pools must stay simple.

## Options considered
1. **Shared tables with `org_id` and Postgres row-level security (RLS)**: every tenant uses the same tables, and a
   policy in the database filters each query by the current tenant.
   - Pros: one migration, one backup and one connection pool for all tenants. Adding a tenant is one insert. A query
     that forgets its tenant filter still returns only that tenant's rows.
   - Cons: depends on correct policies and a correct tenant setting on every request. A busy tenant can slow others.
     Restoring or moving one tenant's data takes custom work.
2. **Shared tables with filters only in application code**: the same tables, with `WHERE org_id = ...` in each query.
   - Pros: simplest to start, and works on any database.
   - Cons: one forgotten filter leaks data, and nothing else stops it.
3. **A schema per tenant**: one database with a copy of the tables for each tenant.
   - Pros: clearer separation, and one tenant can be exported alone.
   - Cons: every migration runs once per tenant and can fail halfway through the list. A wrong `search_path` on a
     pooled connection leaks data in the same way as a wrong tenant setting.
4. **A database per tenant**: separate databases, possibly on separate servers.
   - Pros: strongest isolation, with separate backups, restores and, on separate servers, performance.
   - Cons: migrations, monitoring, backups and connection pools multiply with every customer.

## Decision
Use shared tables with `org_id` and RLS. It costs about as much to run as application filters, but one forgotten filter
no longer leaks data. The rules that make it safe:

- The API connects as `app_user`, which is not a superuser, does not own the tables and cannot bypass RLS. Migrations
  use a separate admin login that the API never loads.
- Every tenant table has RLS enabled and forced, so the policy also applies to a table owner who is not a superuser.
- Each request runs in one transaction that sets `app.current_org` for that transaction only, so the value cannot
  carry over to the next request on a pooled connection.
- If no tenant is set, policies match no rows.

## Consequences
- Easier: adding tenants, running migrations, and searching documents in the same database under the same policies.
- Harder: every new tenant table needs a policy, grants and isolation tests. Background jobs must set the tenant
  themselves, because they have no request to take it from. The migration login must be a superuser or have
  `BYPASSRLS`; otherwise forced RLS hides rows from data migrations, and an update can change nothing without an error.
- Not covered by RLS: caches, logs, traces, queues and object storage. Each needs its own tenant scoping and tests.
  Unique constraints also check all rows, so an error such as "email already exists" can reveal another tenant's data.
- Not a defense against SQL injection: anyone who can run their own SQL as `app_user` can change `app.current_org`.
  Queries must use bound parameters, and generated SQL must never run as `app_user`.
- Watch: the `memberships` policy checks the organization, not the user, so code that adds or edits members must verify
  that the person was invited. `app_user` can change a role and remove a member, but only the functions in ADR 0003
  can add one.
- Watch: query time as tables grow, and vector search. Postgres may apply the tenant filter after the approximate index
  search, which can return too few results for small tenants.
- Revisit for a customer that is very large, or whose contract or regulator requires separate storage, encryption keys
  or restores. The first step would be moving that one customer to its own database, not changing the model for
  everyone.

## Evidence
- `api/tests/tenancy/test_isolation.py`: queries without a tenant filter return only the current tenant's rows.
- `api/tests/tenancy/test_dependencies.py`: the tenant does not carry over on a reused connection.
- `api/tests/tenancy/test_row_level_security.py`: every tenant table has forced RLS, no tenant means no rows,
  `app_user` has only the listed write grants, and rows cannot be added to or moved into another organization.

Performance has not been measured yet.
