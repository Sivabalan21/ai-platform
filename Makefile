# Short names for everyday commands. Run `make` to list them.
COMPOSE := docker compose -f infra/docker-compose.yml
UV_RUN := uv run --directory api
PNPM := pnpm --dir web

.DEFAULT_GOAL := help
.PHONY: help up down api web test e2e lint typecheck migrate seed eval

help: ## List the available commands
	@grep -E '^[a-z0-9]+:.*## ' $(MAKEFILE_LIST) | sed 's/:.*## /\t/' | expand -t 12

up: ## Start the local services and wait until they are healthy
	$(COMPOSE) up -d --wait

down: ## Stop the local services (data is kept)
	$(COMPOSE) down

api: ## Start the API on port 8000 (needs `make migrate`)
	$(UV_RUN) uvicorn app.main:create_app --factory --reload

web: ## Start the web app on port 3001 (needs `make api`)
	$(PNPM) install --frozen-lockfile
	$(PNPM) dev

test: ## Run the tests (needs `make up`)
	$(UV_RUN) pytest -n 4
	$(PNPM) test

e2e: ## Test the web app in a browser (needs `make up`)
	$(PNPM) e2e

lint: ## Check code style and formatting
	$(UV_RUN) ruff check .
	$(UV_RUN) ruff format --check .
	$(PNPM) lint

typecheck: ## Check types
	$(UV_RUN) mypy
	$(PNPM) typecheck

migrate: ## Apply database migrations (needs `make up`)
	$(UV_RUN) alembic upgrade head

seed: ## Load sample data (needs `make migrate`)
	$(UV_RUN) python -m app.tenancy.seed

# Fails on purpose until the feature behind it exists.
eval: ## Run an evaluation, e.g. make eval SUITE=rag (not available yet)
	@echo "make eval: there are no evaluation suites yet" >&2; exit 1
