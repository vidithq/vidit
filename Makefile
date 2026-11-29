# Vidit: Makefile for local development

COMPOSE := $(shell docker compose version >/dev/null 2>&1 && echo "docker compose" || echo "docker-compose")

.PHONY: help init db-up db-down migrate seed dev dev-backend dev-frontend dev-worker test gen-api-types hygiene clean

help:
	@echo "Available commands:"
	@echo "  make init           Install dependencies, create env files, start DB, and migrate"
	@echo "  make db-up          Start the PostgreSQL + PostGIS container"
	@echo "  make db-down        Stop the database container"
	@echo "  make migrate        Apply database migrations via Alembic"
	@echo "  make seed           Create mock admin and load synthetic archive detections"
	@echo "  make dev            Run both backend and frontend in parallel"
	@echo "  make dev-backend    Run FastAPI dev server (port 8000)"
	@echo "  make dev-frontend   Run Next.js dev server (port 3000)"
	@echo "  make dev-worker     Run the background worker (email queues, archive imports, bot webhooks)"
	@echo "  make test           Run backend test suite (pytest)"
	@echo "  make gen-api-types  Regenerate frontend API types and constants from the backend"
	@echo "  make hygiene        Run duplication, dead-code, palette, and doc byte-budget checks"
	@echo "  make clean          Stop containers and purge local storage, cache, and builds"

init:
	cd backend && uv sync --all-extras
	cd frontend && npm install
	@if [ ! -f backend/.env ]; then cp backend/.env.example backend/.env && echo "Created backend/.env"; fi
	@if [ ! -f frontend/.env.local ]; then cp frontend/.env.local.example frontend/.env.local && echo "Created frontend/.env.local"; fi
	$(MAKE) db-up migrate
	@echo "Initialization complete. Run 'make dev' to start."

db-up:
	$(COMPOSE) up -d
	@echo "Waiting for database to be ready..."
	@sleep 3

db-down:
	$(COMPOSE) down

migrate:
	cd backend && uv run alembic upgrade head

seed:
	cd backend && uv run python scripts/mock_admin.py
	cd backend && uv run python scripts/seed_detections.py
	@echo "Done. admin@vidit.app exists and synthetic archive detections are loaded."

dev:
	@echo "Starting development servers (Backend :8000, Frontend :3000)..."
	($(MAKE) dev-backend) & ($(MAKE) dev-frontend) & wait

dev-backend:
	cd backend && uv run uvicorn app.main:app --reload --port 8000

dev-frontend:
	cd frontend && npm run dev

dev-worker:
	cd backend && uv run python scripts/run_import_worker.py

test:
	cd backend && uv run pytest -n auto --dist worksteal

# Generate the frontend's API types from the backend OpenAPI spec, and the
# frontend constants from the backend values. The dumped spec
# (frontend/openapi.json) is a gitignored intermediate; the generated
# src/lib/api-types.ts and src/lib/api-constants.ts ARE committed. CI re-runs
# this and `git diff --exit-code`s the result, so a backend change that wasn't
# regenerated fails the build.
gen-api-types:
	cd backend && uv run --no-sync python scripts/dump_openapi.py ../frontend/openapi.json ../frontend/src/lib/api-constants.ts
	cd frontend && npx openapi-typescript openapi.json -o src/lib/api-types.ts

hygiene:
	npx --yes jscpd@4.2.5 --threshold 1 --min-tokens 60 --gitignore --ignore "**/api-types.ts,**/alembic/versions/**" --reporters console backend/app backend/tests frontend/src frontend/e2e
	cd backend && uv run vulture
	cd frontend && npm run knip && npm run palette:check
	@for spec in docs/design.md:80000 docs/api.md:40000 docs/data-model.md:45000 docs/engineering.md:45000; do \
	  file=$${spec%%:*}; limit=$${spec##*:}; \
	  size=$$(wc -c < "$$file" | tr -d ' '); \
	  if [ "$$size" -gt "$$limit" ]; then \
	    echo "::error file=$$file::$$file is $$size bytes, over its budget of $$limit."; \
	    exit 1; \
	  fi; \
	done

clean:
	$(COMPOSE) down -v
	rm -rf backend/.local-storage
	rm -rf backend/.pytest_cache
	rm -rf frontend/.next
	rm -rf frontend/node_modules
	rm -rf backend/.venv
