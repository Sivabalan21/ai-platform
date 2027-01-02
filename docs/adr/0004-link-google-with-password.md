# ADR 0004: Link Google to an existing account only with its password

- Status: accepted
- Date: 2027-01-01

## Context
People can log in with a password or with Google. When somebody uses Google for the first time and their email already
has an account, we must decide whether both belong to the same person. Google confirms that the person owns the email.
Our own signup does not: it accepts any address, because emails are not verified yet.

So an attacker could sign up with a victim's email and wait. If a Google login were then linked by email alone, the
victim would start working in an account whose password the attacker still knows.

## Options considered
1. **Link when the verified emails match.**
   - Pros: no extra step.
   - Cons: allows the attack above.
2. **Ask for the account's password once, then link.**
   - Pros: proves that the same person controls both. The password is needed only the first time.
   - Cons: an extra step. Somebody who forgot their password cannot link, because there is no password reset yet.
3. **Link by email, and delete the old password and its logins.**
   - Pros: no extra step, and the attacker loses access to the account.
   - Cons: the victim still ends up in an organization that the attacker prepared. It also removes the password of
     every honest person, without asking.

## Decision
Ask for the password once. Afterwards we recognize the person by Google's permanent account id (`sub`), never by email,
because an email can later belong to somebody else. A person without an account needs an invite link, and the invite
must have been sent to the email that Google confirms. Their new account has no password. Once an account is linked,
invites are compared with the email stored in our account.

## Consequences
- Easier: a Google login can never open an account that its owner did not connect.
- Harder: if an attacker has already registered somebody's email, that person cannot use Google or an invite with it.
  They are blocked, but nothing of theirs is exposed.
- Watch: people who join with Google have no password, so losing the Google account means losing access. A new Google
  account with the same email does not help, because it has another id.
- Watch: people without a password cannot use a join link. Their request can be sent but not approved, and an admin has
  to invite them instead. The public route does not explain this, because that would reveal that the account exists.
- Watch: three more database functions skip row-level security (see ADR 0003).
- Update (ADR 0008): signup now confirms emails, so an attacker can no longer register somebody else's address. We
  still ask for the password once. Linking by email alone is possible now, but is a separate decision.

## Evidence
- `api/tests/auth/test_google_login.py`: the password is needed once, a changed email does not change who is logged in,
  and tokens that are forged, expired or made for another app are refused.
- `api/tests/auth/test_database_access.py`: the API cannot read or write the links directly.
