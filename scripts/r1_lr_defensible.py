"""R1: ELUB bounds vs the _EPS_FLOOR clip, Cllr decomposition and Tippett data for every route
of the deployed profile (docs/notes/R1-plan.md). Validation data only.

    OMP_NUM_THREADS=2 uv run python scripts/r1_lr_defensible.py [--n-resamples 1000]

Each route is refit with fit_policy (the profile's code path); its author-disjoint calibration
half gives the ELUB bounds, its evaluation half is measured. Writes
artifacts/analyses/r1_lr_defensible-<hash8>/{report.json, tippett.json, checksums.sha256}.
No message text is read or written: only scores, labels, sizes and pseudonymous author IDs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from textstyle_core.calibration import _EPS_FLOOR, cllr, cllr_min
from textstyle_eval.artifacts.compute import by_unit
from textstyle_eval.artifacts.io import canonical_json, sha256_file, write_checksums, write_json
from textstyle_eval.fusion_run import _features, _sizes, fit_policy
from textstyle_eval.metrics import PairSet, author_grouped_bootstrap, paired_bootstrap
from textstyle_eval.metrics._pairs import make_record
from textstyle_eval.r1_elub import cllr_min_exact, elub, eps_floor_bounds, tippett

RUNS = Path("artifacts/runs")
POLICY_KW: dict[str, Any] = {
    "min_questioned": 5,
    "size_features": True,
    "threshold_mode": "slice_max",
    "threshold_rank": "conformal_authors",
}
TIPPETT_GRID = np.round(np.arange(-6.0, 6.0001, 0.05), 2)


def routes(meta: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for reg, v in sorted(meta["registers"].items()):
        out.append(
            {
                "route": reg,
                "train": v["train_run"],
                "val": v["val_run"],
                "reference": v["validated_reference_run"],
                "population": v["population"],
                "min_questioned": int(v["min_questioned_messages"]),
                "known_sizes": [],
                "support": v["support_log10_lr"],
                "inconsistent": v["inconsistent_log10_lr"],
            }
        )
        for b in v["bands"]:
            out.append(
                {
                    "route": f"{reg}_band_k{b['min_known']}",
                    "train": b["train_run"],
                    "val": b["val_run"],
                    "reference": b["validated_reference_run"],
                    "population": b["population"],
                    "min_questioned": int(b["min_questioned"]),
                    "known_sizes": [int(b["min_known"])],
                    "support": b["support_log10_lr"],
                    "inconsistent": b["inconsistent_log10_lr"],
                }
            )
    return out


def _frame(fp: Any, half: pd.DataFrame) -> pd.DataFrame:
    x, _ = _features(half, fp.comparators, fp.size_features)
    llr = fp.calibrator.log10_lr(fp.fusion.score(x))
    k, q = _sizes(half)
    u = by_unit(half)
    return pd.DataFrame(
        {
            "pair_id": half.index.astype(str),
            "llr": llr,
            "label": half["label"].to_numpy(int),
            "author_a": u["author_a"].astype(str).to_numpy(),
            "author_b": u["author_b"].astype(str).to_numpy(),
            "k": k,
            "q": q,
        }
    )


def _pairs(df: pd.DataFrame, col: str, name: str) -> PairSet:
    return PairSet.from_arrays(
        df[col].to_numpy(float),
        df["label"].to_numpy(int),
        df["author_a"].to_numpy(str),
        df["author_b"].to_numpy(str),
        score_semantics="calibrated_log10_likelihood_ratio",
        slice=name,
        pair_ids=df["pair_id"].to_numpy(str),
    )


def _metric(kind: str) -> Any:
    def fn(p: PairSet) -> Any:
        y = p.labels.astype(int)
        ok = y.sum() >= 2 and (1 - y).sum() >= 2
        v = None
        if ok:
            c = cllr(p.scores, y)
            m = cllr_min_exact(p.scores, y)
            v = {"cllr": c, "cllr_min": m, "cllr_cal": c - m}[kind]
        return make_record(
            p,
            metric_id=kind,
            human_title=kind,
            direction="lower_is_better",
            defined_at="r1_lr_defensible",
            value=v,
            problems=[] if ok else ["fewer than 2 pairs per class"],
        )

    return fn


def _ci(rec: Any) -> dict[str, Any]:
    out = {
        "value": rec.value,
        "ci_lower": rec.ci_lower,
        "ci_upper": rec.ci_upper,
        "status": rec.result_status,
        "warnings": list(rec.warnings),
    }
    if rec.value is not None and rec.ci_lower is not None and rec.ci_upper is not None:
        # basic (reverse-percentile) interval: PAV refits on resamples with duplicated pairs
        # are optimistic, so the percentile interval of Cllr_min / Cllr_cal is biased
        out["basic_ci"] = [2 * rec.value - rec.ci_upper, 2 * rec.value - rec.ci_lower]
    return out


def _n_authors(df: pd.DataFrame) -> int:
    return len(set(df.author_a) | set(df.author_b))


def _decide(v: np.ndarray, sup: float, inc: float) -> np.ndarray:
    return np.where(v >= sup, "SUPPORTS", np.where(v <= inc, "INCONSISTENT", "INCONCLUSIVE"))


def analyse_route(
    r: dict[str, Any], n_res: int, seed: int
) -> tuple[dict[str, Any], dict[str, Any]]:
    fp = fit_policy(
        RUNS / r["train"],
        RUNS / r["val"],
        ["E2"],
        population=r["population"],
        known_sizes=r["known_sizes"],
        **POLICY_KW,
    )
    if (
        abs(fp.policy.support_log10_lr - r["support"]) > 1e-9
        or abs(fp.policy.inconsistent_log10_lr - r["inconsistent"]) > 1e-9
    ):
        raise SystemExit(f"{r['route']}: refit thresholds differ from the deployed profile")
    cal, ev = _frame(fp, fp.cal_half), _frame(fp, fp.eval_half)
    mq = r["min_questioned"]
    cal_g, ev_g = cal[cal.q >= mq], ev[ev.q >= mq]
    c = fp.calibrator
    eps_lo, eps_hi = eps_floor_bounds(c.n_same, c.n_diff, _EPS_FLOOR)
    pooled_b = elub(cal_g.llr, cal_g.label)
    sup, inc = r["support"], r["inconsistent"]

    # per-condition bounds, applied to the evaluation half (pooled bound where a condition is
    # missing from the calibration half)
    bounds: dict[tuple[int, int], tuple[float, float]] = {}
    for (k, q), g in cal_g.groupby(["k", "q"]):
        if g.label.sum() >= 1 and (1 - g.label).sum() >= 1:
            bounds[(int(k), int(q))] = elub(g.llr, g.label)
    lo = np.array([bounds.get((k, q), pooled_b)[0] for k, q in zip(ev_g.k, ev_g.q, strict=True)])
    hi = np.array([bounds.get((k, q), pooled_b)[1] for k, q in zip(ev_g.k, ev_g.q, strict=True)])
    ev_g = ev_g.assign(llr_elub=np.clip(ev_g.llr.to_numpy(), lo, hi))
    ev_g = ev_g.assign(llr_elub_pooled=np.clip(ev_g.llr.to_numpy(), *pooled_b))

    def block(
        name: str, cg: pd.DataFrame, eg: pd.DataFrame, b: tuple[float, float]
    ) -> dict[str, Any]:
        y = eg.label.to_numpy(int)
        raw, cap = eg.llr.to_numpy(), eg.llr_elub.to_numpy()
        both = y.sum() >= 2 and (1 - y).sum() >= 2
        pr, pc = _pairs(eg, "llr", name), _pairs(eg, "llr_elub", name)
        d_raw, d_cap = _decide(raw, sup, inc), _decide(cap, sup, inc)
        row: dict[str, Any] = {
            "condition": name,
            "calibration_half": {
                "n_pairs": len(cg),
                "n_same": int(cg.label.sum()),
                "n_diff": int((1 - cg.label).sum()),
                "n_authors": _n_authors(cg),
                "elub_log10": {"lower": b[0], "upper": b[1]},
                "max_log10_lr": float(cg.llr.max()),
                "min_log10_lr": float(cg.llr.min()),
                "n_capped_by_elub": int(((cg.llr > b[1]) | (cg.llr < b[0])).sum()),
            },
            "evaluation_half": {
                "n_pairs": len(eg),
                "n_same": int(y.sum()),
                "n_diff": int((1 - y).sum()),
                "n_authors": _n_authors(eg),
                "max_log10_lr": float(raw.max()),
                "min_log10_lr": float(raw.min()),
                "n_capped_by_elub": int((raw != cap).sum()),
                "n_capped_by_elub_upper": int((raw > cap).sum()),
                "n_capped_by_elub_lower": int((raw < cap).sum()),
                "n_capped_by_eps_floor_current_platt_path": 0,
                "n_outside_eps_floor_isotonic_range": int(((raw > eps_hi) | (raw < eps_lo)).sum()),
                "decisions_changed_by_elub": int((d_raw != d_cap).sum()),
                "decision_counts_raw": {k: int((d_raw == k).sum()) for k in np.unique(d_raw)},
                "decision_counts_elub": {k: int((d_cap == k).sum()) for k in np.unique(d_cap)},
            },
        }
        if both:
            m: dict[str, Any] = {
                k: _ci(author_grouped_bootstrap(pr, _metric(k), n_resamples=n_res, seed=seed))
                for k in ("cllr", "cllr_min", "cllr_cal")
            }
            m["cllr_min_repo_eps_clipped"] = float(cllr_min(raw, y))
            m["cllr_elub"] = float(cllr(cap, y))
            m["d_cllr_elub_minus_raw"] = _ci(
                paired_bootstrap(pc, pr, _metric("cllr"), n_resamples=n_res, seed=seed)
            )
            row["evaluation_half"]["metrics"] = m
        else:
            row["evaluation_half"]["metrics"] = None
        return row

    conds = []
    for (k, q), eg in ev_g.groupby(["k", "q"]):
        cg = cal_g[(cal_g.k == k) & (cal_g.q == q)]
        conds.append(block(f"{k}x{q}", cg, eg, bounds.get((int(k), int(q)), pooled_b)))
    pooled = block(f"pooled_q>={mq}", cal_g, ev_g, pooled_b)
    pooled["evaluation_half"]["note"] = "llr_elub uses the per-condition bounds"
    pooled["evaluation_half"]["cllr_pooled_bound"] = float(
        cllr(ev_g.llr_elub_pooled.to_numpy(), ev_g.label.to_numpy(int))
    )

    tipp = {}
    for (k, q), eg in [*ev_g.groupby(["k", "q"]), (("pooled", mq), ev_g)]:
        name = f"{k}x{q}" if k != "pooled" else f"pooled_q>={mq}"
        tipp[name] = {
            "raw": tippett(eg.llr, eg.label, TIPPETT_GRID),
            "elub": tippett(eg.llr_elub, eg.label, TIPPETT_GRID),
            "bounds": list(bounds.get((k, q), pooled_b)) if k != "pooled" else list(pooled_b),
            "n_same": int(eg.label.sum()),
            "n_diff": int((1 - eg.label).sum()),
            "n_authors": _n_authors(eg),
        }

    return (
        {
            **{k: r[k] for k in ("route", "train", "val", "reference", "population")},
            "min_questioned": mq,
            "thresholds_log10": {"support": sup, "inconsistent": inc},
            "calibrator": {
                "method": c.method,
                "n_same": c.n_same,
                "n_diff": c.n_diff,
                "eps_floor_applies": c.method == "isotonic",
                "eps_floor_isotonic_range_log10": [eps_lo, eps_hi],
            },
            "n_cal_authors": _n_authors(cal),
            "n_eval_authors": _n_authors(ev),
            "conditions": conds,
            "pooled": pooled,
        },
        tipp,
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--profile-meta", type=Path, default=Path("artifacts/models/profile-luar-1668bbdc.json")
    )
    ap.add_argument("--n-resamples", type=int, default=1000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--only", default=None)
    args = ap.parse_args()
    meta = json.loads(args.profile_meta.read_text())
    rs = [r for r in routes(meta) if args.only in (None, r["route"])]
    spec = {
        "version": "1",
        "profile_meta": str(args.profile_meta),
        "profile_meta_sha256": sha256_file(args.profile_meta),
        "routes": [r["route"] for r in rs],
        "n_resamples": args.n_resamples,
        "seed": args.seed,
        "elub": {"add_misleading": 1, "grid_step_log10": 0.01},
        "inputs": {
            r["route"]: {
                run: sha256_file(RUNS / r[run] / "predictions.parquet") for run in ("train", "val")
            }
            for r in rs
        },
    }
    aid = "r1_lr_defensible-" + hashlib.sha256(canonical_json(spec).encode()).hexdigest()[:8]
    out = Path("artifacts/analyses") / aid
    if out.exists():
        raise FileExistsError(out)
    report, tipp = {}, {}
    for r in rs:
        print(f"route {r['route']} ...", flush=True)
        report[r["route"]], tipp[r["route"]] = analyse_route(r, args.n_resamples, args.seed)
    out.mkdir(parents=True)
    write_json(out / "report.json", {"analysis_id": aid, "spec": spec, "routes": report})
    write_json(out / "tippett.json", {"analysis_id": aid, "routes": tipp})
    write_checksums(out)
    print(f"analysis: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
