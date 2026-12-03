COMPOSE := docker compose
RUN := $(COMPOSE) run --rm api

.DEFAULT_GOAL := help
.PHONY: help build up down restart logs ps shell clean db-bootstrap migrate migrate-platform migrate-tenants migration-platform migration-tenant platform-user

help: ## Show available commands
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}'

build: ## Build the API image
	$(COMPOSE) build

up: ## Start the API and worker in the background (uses local Postgres and Redis)
	$(COMPOSE) up --build

down: ## Stop the API
	$(COMPOSE) down

restart: ## Restart the API
	$(COMPOSE) restart

logs: ## Follow API and worker logs
	$(COMPOSE) logs -f api worker

ps: ## List running services
	$(COMPOSE) ps

shell: ## Open a shell in the API container
	$(COMPOSE) exec api bash

clean: ## Stop the API and remove its image
	$(COMPOSE) down --rmi local

db-bootstrap: ## Create the database and the migrator / API roles (needs ADMIN_DATABASE_URL)
	$(RUN) python -m app.cli bootstrap-db

migrate: ## Upgrade public, then every tenant schema
	$(RUN) python -m app.cli migrate all

migrate-platform: ## Upgrade the public schema only
	$(RUN) python -m app.cli migrate platform

migrate-tenants: ## Upgrade tenant schemas (optionally schema=tenant_x)
	$(RUN) python -m app.cli migrate tenants $(if $(schema),--schema $(schema))

migration-platform: ## New platform migration from models: make migration-platform m="add plans"
	$(RUN) alembic -n platform revision --autogenerate -m "$(m)"

migration-tenant: ## New tenant migration from models (diffs against tenant_dev): make migration-tenant m="add learners"
	$(RUN) sh -c 'alembic -n tenant -x schema=tenant_dev upgrade head && alembic -n tenant -x schema=tenant_dev revision --autogenerate -m "$(m)"'

platform-user: ## Create a platform user: make platform-user email=a@b.co name="A B" [role=support]
	$(COMPOSE) run --rm -it api python -m app.cli create-platform-user --email "$(email)" --name "$(name)" $(if $(role),--role $(role))
