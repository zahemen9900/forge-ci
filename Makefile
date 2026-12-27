DASH = npm --prefix apps/dashboard
.PHONY: setup lint typecheck test test-integration test-security test-e2e dev-api dev-dashboard migrate build verify

setup:
	uv sync --locked
	$(DASH) ci
	PLAYWRIGHT_SKIP_BROWSER_GC=1 $(DASH) exec -- playwright install chromium

dev-api:
	uv run --locked python -m forge_ci

dev-dashboard:
	$(DASH) run dev

migrate:
	uv run --locked python -m forge_ci.migrations upgrade head

lint:
	uv run --locked ruff check apps packages
	$(DASH) run lint

typecheck:
	uv run --locked mypy apps/api/src apps/worker/src packages/contracts/src
	$(DASH) run typecheck

test:
	uv run --locked pytest -q -m "not integration and not e2e"
	$(DASH) run test

test-integration:
	uv run --locked pytest -q -m integration

test-security:
	uv run --locked bandit -r apps/api/src apps/worker/src packages/contracts/src -lll -iii

test-e2e:
	$(DASH) run test:e2e
	bash scripts/test-installed-api.sh

build:
	$(DASH) run build
	uv build

verify: lint typecheck test test-integration test-security build test-e2e
