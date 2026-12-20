# PULSE — developer entry points.
# Everything here works with plain `uv` and `npm`: no Docker, no brokers, no keys.

SHELL := /bin/bash
API := apps/api
WEB := apps/web
PY := .venv/bin/python
PIP := .venv/bin/pip
DB ?= pulse_dev
PGHOST ?= 127.0.0.1
PGPORT ?= 55432
PGUSER ?= $(shell whoami)
export PULSE_DATABASE_URL ?= postgresql://$(PGUSER)@$(PGHOST):$(PGPORT)/$(DB)

.DEFAULT_GOAL := help

.PHONY: help install install-api install-web db db-test migrate bench-dataset dev dev-api dev-web dev-worker \
        worker test test-api test-unit smoke lint fmt build bench benchmark load clean reset screenshot e2e

help: ## list targets
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

install: install-api install-web ## install python + node dependencies

.venv:
	uv venv --python 3.14 .venv

install-api: .venv ## install the API in editable mode with dev extras
	uv pip install --python $(PY) -e "$(API)[dev]"

install-web: ## install web dependencies
	cd $(WEB) && npm install

db: ## create the database (idempotent)
	@psql -h $(PGHOST) -p $(PGPORT) -U $(PGUSER) -d postgres -tAc \
		"SELECT 1 FROM pg_database WHERE datname='$(DB)'" | grep -q 1 \
		|| createdb -h $(PGHOST) -p $(PGPORT) -U $(PGUSER) $(DB)
	@echo "database $(DB) ready"

db-test: ## create the test database
	@psql -h $(PGHOST) -p $(PGPORT) -U $(PGUSER) -d postgres -tAc \
		"SELECT 1 FROM pg_database WHERE datname='pulse_test'" | grep -q 1 \
		|| createdb -h $(PGHOST) -p $(PGPORT) -U $(PGUSER) pulse_test
	@echo "database pulse_test ready"

migrate: db ## apply SQL migrations
	$(PY) db/migrate.py --url "$(PULSE_DATABASE_URL)"

bench-dataset: ## synthetic rows for index benchmarking only (never application data)
	$(PY) scripts/bench_dataset.py --spans $${SPANS:-1000000}

dev: ## run api + worker + web together
	@echo "api  → http://127.0.0.1:8080/docs"
	@echo "web  → http://127.0.0.1:5173"
	@$(MAKE) -j3 dev-api dev-worker dev-web

dev-api: ## run the API with reload
	cd $(API) && ../../$(PY) -m uvicorn pulse_api.main:app --host 127.0.0.1 --port 8080 --reload

dev-worker: ## run the background worker
	cd $(API) && ../../$(PY) -m pulse_api.worker

dev-web: ## run the Vite dev server
	cd $(WEB) && npm run dev

test: test-unit test-sdk ## run every automated suite

test-unit: ## pytest
	cd $(API) && ../../$(PY) -m pytest -q

lint: ## ruff + tsc
	cd $(API) && ../../.venv/bin/ruff check pulse_api tests || true
	cd $(WEB) && npm run typecheck

fmt: ## format
	cd $(API) && ../../.venv/bin/ruff format pulse_api tests

build: ## production build of the web app
	cd $(WEB) && npm run build

smoke: ## end-to-end checks against a running server
	$(PY) scripts/smoke.py --url http://127.0.0.1:8080

bench: ## prove the performance claims
	$(PY) scripts/bench.py

load: ## ingest load test (verifies against the database, not the 202s)
	$(PY) scripts/loadtest.py --spans $${SPANS:-20000} --concurrency $${CONCURRENCY:-16} --batch $${BATCH:-50}

test-sdk: ## SDK suites (python + typescript)
	cd packages/sdk-py && ../../.venv/bin/python -m pytest tests -q
	cd packages/sdk-ts && npm run build --silent && npm test --silent

e2e: ## browser end-to-end assertions against a running stack
	cd $(WEB) && node scripts/e2e.mjs

screenshot: ## capture docs screenshots from the running app
	cd $(WEB) && node scripts/screenshot.mjs

clean: ## remove build artifacts and the venv
	rm -rf $(WEB)/dist $(WEB)/node_modules .venv .pytest_cache $(API)/.pytest_cache

reset: ## drop and recreate the dev database
	dropdb -h $(PGHOST) -p $(PGPORT) -U $(PGUSER) --if-exists $(DB) && $(MAKE) migrate
