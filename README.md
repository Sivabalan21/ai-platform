# Enterprise AI Platform

A multi-tenant AI platform, built with a focus on tenant isolation, security and measurable quality.

> **Status:** early development. Working today: organizations, login, roles, documents, the LLM gateway with limits and
> budgets, and a web app for all of these.

## Architecture
```mermaid
flowchart LR
    B[Browser] -->|cookies| W[Next.js web server]
    W -->|access token| A[FastAPI]
    A --> P[(PostgreSQL<br/>row-level security)]
    A --> R[(Redis<br/>limits)]
    A --> S[(MinIO / S3<br/>files)]
    A --> G[LLM gateway]
    G --> L[Anthropic, OpenAI, Ollama]
    G -.->|traces| F[Langfuse]
```

- **Tenant isolation:** every row belongs to an organization, and PostgreSQL itself hides the rows of others.
- **One way to the models:** the gateway checks the budget and the rate limits, then records tokens and cost.
- **Login:** the web server keeps the tokens in cookies that scripts cannot read.

The reasons are in [docs/adr/](docs/adr/).

## Run it locally
You need Docker, [uv](https://docs.astral.sh/uv/), Node.js 22 or newer, and pnpm.

```bash
cp .env.example .env   # then set SECRET_KEY, and optionally a key of an LLM provider
make up                # PostgreSQL, Redis, MinIO and Langfuse
make migrate
make seed              # sample companies
make api               # http://localhost:8000/docs
make web               # in a second terminal: http://localhost:3001
```

Log in as `asha@acme-a.test` (admin) or `fatima@acme-a.test` (viewer). The password of all sample people is
`PASSWORD` in [seed.py](api/app/tenancy/seed.py).

Locally, emails are written to the log of the API instead of being sent. To confirm a signup or accept an invite, open
the link from there.

An organization gets 60 LLM requests and 100,000 tokens per minute, and $10 per month. Change the defaults in `.env`,
or set the columns `llm_requests_per_minute`, `llm_tokens_per_minute` and `monthly_budget_usd` of one organization.

Checks: `make lint`, `make typecheck`, `make test`, and `make e2e` for the browser tests. Before the first
`make e2e`, run `pnpm --dir web exec playwright install --with-deps --only-shell chromium`.

Behind a proxy or load balancer, set `TRUST_PROXY=true` for the web server and `FORWARDED_ALLOW_IPS` for the API (the
address of the web server). Otherwise all people share one limit for logins. Without a proxy, never set them.
Set both in the environment of the process: the `.env` file does not work for them.
[ADR 0006](docs/adr/0006-login-cookies-in-web-server.md) explains why.

## Planned features
- **Document assistant (RAG):** answers with citations, filtered by tenant and document permissions
- **Coding agent:** runs generated code in an isolated sandbox and opens pull requests after human approval
- **Planning agent:** works with Jira and Slack through an approval queue
- **Guardrails:** PII and secret detection, prompt-injection defences and an audit log
- **Text-to-SQL:** validated queries that run with a read-only role
- **Evaluation:** versioned datasets, confidence intervals and quality checks in CI

## Stack
Python 3.12, FastAPI, PostgreSQL 16 with pgvector, Redis, Celery, Next.js, TypeScript, Docker, Terraform and AWS.

## Project documents
- [CONTRIBUTING.md](CONTRIBUTING.md): branches, commits, releases and reviews
- [REVIEW.md](REVIEW.md): what every change is reviewed against
- [docs/adr/](docs/adr/): architecture decision records
- [evals/README.md](evals/README.md): evaluation dataset formats

## License
[Apache 2.0](LICENSE)
