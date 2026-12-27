.PHONY: setup lint typecheck test dev-api migrate
setup:
	uv sync --locked
lint:
	uv run ruff check apps packages
typecheck:
	uv run mypy apps/api/src packages/contracts/src
test:
	uv run pytest -q
dev-api:
	uv run python -m forge_ci
migrate:
	uv run python -m forge_ci.migrations upgrade head
