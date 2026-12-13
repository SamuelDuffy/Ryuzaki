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

# T10: the comparison-workflow gate CI runs next to `check` (docs/notes/T10.md).
# test-workflow: the API workflow on the T06 smoke profile (its fast part runs in `test`).
# e2e: every Playwright spec in Chromium, including the live-API workflow spec. Needs
# `npx playwright install chromium` once; E2E_PORT sets the app port (the API gets E2E_PORT+10).
.PHONY: test-workflow e2e workflow-gate

test-workflow:
	uv run pytest -m slow tests/w1_g_api/test_comparison_workflow.py

e2e:
	cd apps/web && npx playwright test

workflow-gate: test-workflow e2e demo
