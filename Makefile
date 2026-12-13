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

.PHONY: test-slow bench-smoke verify

test-slow:
	uv run pytest -m slow

bench-smoke:
	uv run python scripts/run_benchmark.py experiments/configs/smoke_synthetic.yaml

verify:
	uv run python scripts/verify_artifacts.py artifacts/runs/*/

# T06: fresh-clone setup (needs the network once) and the offline demo (docs/DEMO.md).
.PHONY: bootstrap demo

bootstrap:
	@command -v uv >/dev/null 2>&1 || { echo "bootstrap: install uv first (https://docs.astral.sh/uv/)"; exit 1; }
	uv sync --frozen

demo:
	uv run --frozen --offline python scripts/demo_offline.py
