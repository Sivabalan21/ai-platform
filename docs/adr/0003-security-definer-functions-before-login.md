# ADR 0003: Use narrow database functions before a tenant is known

- Status: accepted
- Date: 2026-12-30

## Context
Row-level security shows a request only the rows of its current organization (ADR 0002). Signup, login, token refresh,
accepting an invite and asking to join all start before the organization is known. Login must find a user by email while the policies
hide every user, and signup must create rows in tables that `app_user` can only read. We need a way to do these few
jobs without weakening isolation for every other request.

## Options considered
1. **Narrow `SECURITY DEFINER` functions**: a Postgres function that runs with its owner's rights and does one job.
   - Pros: `app_user` gets the right to call the function, not to use the tables. One connection pool. The exceptions
     are few, and a test lists them.
   - Cons: some logic lives in SQL migrations. A careless function would skip isolation for its callers.
2. **A second database role with its own policies**, used only by the login code.
   - Pros: all logic stays in Python.
   - Cons: a second secret and connection pool. The role could read every user, so one mistake or stolen login exposes
     the whole table.
3. **Looser policies for `app_user`**: for example, allow reading `users` when no tenant is set.
   - Pros: the least code.
   - Cons: a request that forgets its tenant would see everyone, which is the mistake RLS is there to catch.

## Decision
Use narrow `SECURITY DEFINER` functions. Each one does a single fixed job and returns only the columns that the job
needs. It has a fixed `search_path`, so a caller cannot substitute their own tables, and only `app_user` may call it.
Password hashes are in their own table, `user_credentials`, which `app_user` cannot read or write directly.

## Consequences
- Easier: normal requests keep strict policies. `app_user` still cannot write to `users` or add a membership. It can
  change a member's role or remove a member, but only within the current organization.
- Exception: approving and rejecting a request to join happen inside a known organization, but use functions too.
  Approving creates an account, and `app_user` cannot read the waiting password hash. Both functions check
  `current_org_id()` themselves, because row-level security does not limit them.
- Harder: changing one of these functions needs a migration, and its SQL needs the same review as a policy.
- Watch: the functions belong to the migration login, which has more rights than they need. They must never build SQL
  from their arguments. A separate owner with only the needed table rights would limit the damage of a mistake.
- Watch: signup tells the caller when an email already has an account. Avoiding that needs email sending. Until rate
  limits exist, the endpoint can also be used to test many emails or keep the server busy hashing.
- Revisit if the list of functions keeps growing. That would mean ordinary requests are using them.

## Evidence
- `api/tests/auth/test_database_access.py`: only the listed functions skip RLS, each is locked down, and `app_user`
  cannot touch password hashes.
- `api/tests/auth/test_join_answers.py`: one organization cannot answer the requests of another.
- `api/tests/auth/test_signup.py`: signup creates everything or nothing, and cannot take over an existing account.
