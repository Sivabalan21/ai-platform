# ADR 0006: The web server keeps login tokens in cookies

- Status: accepted
- Date: 2027-01-01

## Context
The API answers a login with an access token (15 minutes) and a refresh token (30 days). The web app has to
keep them somewhere. Text from documents and models will appear on our pages, so we must expect that somebody
tries to run a script there. Refresh tokens work once: using one twice ends the login, because it looks like theft.
A page sends several requests at the same time, so they must not all refresh.

## Options considered
1. **Tokens in `localStorage`**: simple, and the browser calls the API directly. Every script on the page can read
   the tokens and use them elsewhere for 30 days. It also needs CORS rules, and tabs must agree on who refreshes.
2. **The API sets cookies itself**: scripts cannot read them. But the API then has two ways to log in, needs its own
   protection against requests from other websites, and must share a domain with the web app.
3. **The Next.js server keeps the tokens in cookies and passes requests on**: scripts cannot read them, the
   browser knows only one address, and the API does not change. Every request takes one more step.

## Decision
Option 3. Cookies are `HttpOnly`, `SameSite=Strict`, and `Secure` in production. `/api/session` handles routes that
answer with tokens, and `/api/backend` passes on a fixed list of other routes. Requests with the same refresh token
share one renewal. Google returns to the web app, which passes the callback on to the API.

## Consequences
- A script on our page can still send requests while the page is open, but it cannot take the login away.
- Cookies are sent automatically, so the web server refuses changes whose `Origin` is not our own address.
- Shared renewals live in the memory of one process. A second web server needs them in Redis first.
- The API sees only the web server's address, so by default all people share one limit for logins. Behind a proxy
  that adds the address it sees at the end of `X-Forwarded-For`, set `TRUST_PROXY=true` for the web server, which
  then passes that address on. The API must accept the header only from the web server (`FORWARDED_ALLOW_IPS`).
  Without a proxy, never set it: callers could then make up a new address for every attempt.
- If the answer to a renewal gets lost, the person has to log in again.

## Evidence
`web/tests/server.test.ts` and `web/e2e/app.spec.ts`.
