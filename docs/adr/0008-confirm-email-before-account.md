# ADR 0008: Create accounts only after the email is confirmed

- Status: accepted
- Date: 2027-01-02

## Context
Signup and join requests accepted any email address. Somebody could register a stranger's address, or ask to join under
a colleague's name. Approving join requests was therefore off outside local development, and so were invites, because
we could not send emails.

## Options considered
1. **Create the account at once and mark it as unverified.**
   - Pros: common, and people can look around immediately.
   - Cons: every feature must remember to check the mark. A stranger can occupy an address.
2. **Store the signup, and create the account when the link is opened.**
   - Pros: every account has a confirmed email, so nothing else has to check. Nobody can occupy an address.
   - Cons: one more table and three more database functions that skip row-level security.

Also considered: opening the link is enough, without the password. Then an attacker could sign up with a victim's
address, and the victim's click would create an account whose password the attacker knows.

## Decision
Option 2, and the link works only together with the password chosen before. Join requests work the same way: the
database function refuses to approve a new person whose email is not confirmed. People who already have an account show
its password instead. Accepting an invite needs no extra step, because its secret was sent to that address.

Emails go through Amazon SES, which accepts the role of the server, so there is no key to store. Local development
writes them to the log. Only hashes of the secrets are stored, and the secrets come after the `#` in links, which
browsers do not send to servers.

## Consequences
- Easier: code can rely on every email in `users` being confirmed. The exceptions are sample data and accounts from
  before this change, which exist only on development machines.
- Harder: nobody can sign up while emails do not work. The answer is then a clear error instead of a lost email.
- Watch: a new SES account sends only to addresses that were verified by hand, until AWS approves a request.
- Watch: SES accepting an email does not prove that it arrives. We do not handle bounces yet.
- Limits: five emails per address and 50 per organization every hour, so that strangers cannot use us to send spam.
  They count in Redis, and nothing is sent while Redis is down.
- Watch: a stranger can use up the five emails of an address, and its owner then waits up to an hour. We accept this,
  because more emails would be worse.
- Emails contain no names that somebody typed, because those could carry a message to strangers. Invites name the
  confirmed address of the person who sent them.

## Evidence
- `api/tests/auth/test_signup.py`, `test_join_requests.py` and `test_join_answers.py`: nothing exists before the link is
  used, a click without the password is refused, and unconfirmed people cannot be approved.
- `api/tests/auth/test_database_access.py`: the API cannot create an account or mark an email as confirmed directly.
