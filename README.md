# Enterprise AI Platform

A multi-tenant AI platform, built with a focus on tenant isolation, security and measurable quality.

> **Status:** early development. The features below are planned and will be marked as they ship.

## Planned features
- **Document assistant (RAG):** answers with citations, filtered by tenant and document permissions
- **LLM gateway:** one entry point for all model calls, with cost tracking, rate limits and budgets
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
