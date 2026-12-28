DASH = npm --prefix apps/dashboard
.PHONY: setup lint typecheck test test-integration test-security test-e2e dev-api dev-dashboard migrate build verify dashboard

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
	uv run --locked mypy apps/api/src apps/cli/src apps/worker/src packages/contracts/src
	$(DASH) run typecheck

test:
	bash scripts/test-python.sh -m "not integration and not e2e"
	$(DASH) run test

test-integration:
	uv run --locked pytest -q -m integration

test-security:
	uv run --locked bandit -r apps/api/src apps/cli/src apps/worker/src packages/contracts/src -lll -iii

test-e2e:
	$(DASH) run test:e2e
	bash scripts/test-installed-api.sh

# The wheel carries the built dashboard and the exact dependency versions.
dashboard:
	$(DASH) run build
	rsync -a --delete apps/dashboard/dist/ apps/api/src/forge_ci/static/
	uv export -q --locked --no-dev --no-emit-project --format requirements-txt -o apps/cli/src/forge_cli/remote/requirements.txt

build: dashboard
	rm -f dist/forge_ci-*
	uv build --wheel
	bash scripts/check-package.sh

verify: lint typecheck test test-integration test-security build test-e2e
