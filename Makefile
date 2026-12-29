# Short names for everyday commands. Run `make` to list them.
COMPOSE := docker compose -f infra/docker-compose.yml
UV_RUN := uv run --directory api

.DEFAULT_GOAL := help
.PHONY: help up down test lint typecheck migrate seed eval

help: ## List the available commands
	@grep -E '^[a-z]+:.*## ' $(MAKEFILE_LIST) | sed 's/:.*## /\t/' | expand -t 12

up: ## Start the local services and wait until they are healthy
	$(COMPOSE) up -d --wait

down: ## Stop the local services (data is kept)
	$(COMPOSE) down

test: ## Run the tests (needs `make up`)
	$(UV_RUN) pytest

lint: ## Check code style and formatting
	$(UV_RUN) ruff check .
	$(UV_RUN) ruff format --check .

typecheck: ## Check types
	$(UV_RUN) mypy

# These fail on purpose until the feature behind them exists.
migrate: ## Apply database migrations (not available yet)
	@echo "make migrate: there are no migrations yet" >&2; exit 1

seed: ## Load sample data (not available yet)
	@echo "make seed: there is no sample data yet" >&2; exit 1

eval: ## Run an evaluation, e.g. make eval SUITE=rag (not available yet)
	@echo "make eval: there are no evaluation suites yet" >&2; exit 1
