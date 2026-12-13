# ci-cleanup: lint and type checks green again

Target: the commands CI runs (`make check` after `uv sync --locked` and `npm ci` in apps/web):
`ruff check .`, `ruff format --check .`, `mypy` (files and overrides from pyproject.toml),
`pytest -m "not slow"`, `npm run lint`, `npm run build`.

## What changed (no behaviour change, no script re-run, no artifact touched)
- ruff: 24 errors to 0; 8 unformatted files reformatted. Long lines wrapped, unused imports and
  unused `noqa` removed, `int(len(...))` simplified, unused loop variable dropped, a lambda turned
  into a `def`, closure loop variables bound as default arguments (the closure was already called
  inside the same iteration), `zip(..., strict=True)` where both sides are parallel by construction.
- mypy: 59 errors to 1 (the remaining one is in a file owned by a parallel task, see below).
  Real annotations (`dict[str, Any]`, `MetricRecord`, `PairSet`, `Background`), narrowing of
  `raw_score: float | None` with `assert ... is not None` where the old code would already have
  raised on `float(None)` / `x - None`, typed locals for `no-any-return`, `ComparatorConfig`
  imported from `runner.config` (where it is defined, as other scripts do), `spacy.about.__version__`
  (same value), the two formerly bare `# type: ignore[no-untyped-def]` helpers now typed.
- Stub gaps only: `scipy.stats` gets `# type: ignore[import-untyped]` (same as sklearn); the
  optional `gram2vec` imports get `# type: ignore[import-not-found, unused-ignore]` (same as the
  optional `anthropic` import). No config loosened, no file excluded.

## Known limits
- `apps/api/textstyle_api/scoring_wiring.py:171` (`no-any-return` in `max_upper`) is left for the
  task that owns that file; `make typecheck` stays red on that one line until it is fixed there.
- Web lint reports 63 warnings, 0 errors; build passes.
