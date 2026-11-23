.PHONY: check py-check web-check lint typecheck test

check: py-check web-check

py-check: lint typecheck test

lint:
	uv run ruff check .
	uv run ruff format --check .

typecheck:
	uv run mypy

test:
	uv run pytest -m "not slow"

web-check:
	cd apps/web && npm run lint && npm run build
