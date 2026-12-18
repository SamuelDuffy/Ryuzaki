"""The offline style-change protocol helpers (textstyle_eval.style_change) on synthetic scans."""

from __future__ import annotations

import pytest
from textstyle_core.schemas.style_change import StyleChangeConfig
from textstyle_core.style_change import scan
from textstyle_eval.style_change import (
    ScannedHistory,
    _components,
    _exact_upper,
    cluster_bootstrap,
    evaluate,
    fit_margin,
    fit_null,
)

from .streams import REV, SHA, profiles, selection, shift_texts, stream


def _h(hid: str, authors: tuple[str, ...], texts: list[str], true: int | None) -> ScannedHistory:
    p = scan(
        stream(texts), selection(len(texts)), importer="x", file_sha256=SHA, parse_revision=REV
    )
    return ScannedHistory(hid, authors, true, (), p)


STABLE = [_h("s0", ("w0",), profiles(192, lambda j: ("A", "harbour", 0.0)), None)]
SWITCH = _h("x", ("w0", "w1"), shift_texts(), 15)


def test_exact_upper_bound_matches_the_closed_form_at_zero() -> None:
    assert _exact_upper(0, 20) == pytest.approx(1 - 0.05 ** (1 / 20))
    assert _exact_upper(5, 5) == 1.0 and _exact_upper(0, 0) is None


def test_null_is_fitted_on_stable_histories_only_and_needs_enough_of_them() -> None:
    cfg = StyleChangeConfig()
    assert fit_null(STABLE, run_id="r", population="p", config=cfg) is None  # < 20 histories
    null = fit_null(STABLE * 20, run_id="r", population="p", config=cfg, min_histories=20)
    assert null is not None and null.strata[0].n_histories == 20
    assert null.strata[0].cutoff == STABLE[0].payload.scan_value
    with pytest.raises(ValueError, match="stable"):
        fit_null([SWITCH], run_id="r", population="p", config=cfg)


def test_margin_and_components() -> None:
    assert fit_margin([SWITCH]) == 0  # the near-peak region already holds boundary 15
    assert _components([SWITCH, STABLE[0], _h("s9", ("w9",), shift_texts(), None)]) == [0, 0, 1]
    ci = cluster_bootstrap([1.0, 0.0, 1.0], [0, 0, 1], n_resamples=50, seed=1)
    assert ci["n_clusters"] == 2 and ci["lower95"] is not None


def test_evaluate_reports_gates_as_not_met_when_nothing_is_decided() -> None:
    m = evaluate(STABLE, [SWITCH], n_resamples=20)  # no null: every scan abstains
    assert m["abstention"]["value"] == 1.0
    assert m["gates"]["all_met"] is False
    assert m["false_flag_rate"]["value"] is None
