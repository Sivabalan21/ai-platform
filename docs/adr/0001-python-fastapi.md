# ADR 0001: Build the API with Python 3.12 and FastAPI

- Status: accepted
- Date: 2026-12-29

## Context
The API serves document search, cited answers and agents to many tenants. Most of a request's time is spent waiting
for LLM providers, Postgres and Redis, not computing. Later work adds evaluation, reranking and model fine-tuning.
The team is one backend engineer, so every extra language or service has a real cost.

## Options considered
1. **Python 3.12 + FastAPI**: async web framework with Pydantic validation and built-in dependency injection.
   - Pros: the evaluation, reranking and fine-tuning libraries we plan to use are written for Python, so one language
     covers the whole system. Pydantic validates requests, settings and, later, LLM output. `Depends` makes tenant
     sessions explicit and easy to replace in tests.
   - Cons: slower than Go for CPU-heavy work. Types are not enforced at runtime. One blocking call in an async handler
     stalls every request in that process.
2. **Node.js + TypeScript**: one language shared with the web app.
   - Pros: strong async model, good LLM SDKs, shared types with the frontend.
   - Cons: fine-tuning and most evaluation work would still need Python, so we would maintain two backends.
3. **Go**: compiled language with cheap concurrency.
   - Pros: fast, low memory use, simple deployment.
   - Cons: few libraries for evaluation and model work, so we would write more ourselves or add a Python service anyway.

## Decision
Use Python 3.12 with FastAPI. Requests mostly wait on other services, so Go's speed would help little, while Python
keeps the API, evaluation and fine-tuning in one language. We use 3.12 rather than the newest release because machine
learning libraries often support new Python versions late.

## Consequences
- Easier: one language, one set of tools, and direct use of Python AI libraries.
- Harder: we depend on strict mypy to catch type errors, and CPU-heavy work such as parsing documents must run in
  background workers, not in request handlers.
- Watch: blocking calls inside async handlers (ruff's `ASYNC` rules catch some) and memory use per process.
- Revisit if profiling shows Python itself, rather than waiting on other services, limits latency or cost. The first
  step would be moving that one component to another language, not rewriting the API.

## Evidence
None measured yet. The claim that requests mostly wait on other services should be checked against real traces once the
LLM gateway is in place.
